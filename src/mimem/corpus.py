"""The corpus run: build a folder of real papers, and rank what went wrong across all of them.

A field report (:mod:`mimem.fieldreport`) says where *one* paper defeated the deterministic
stages. That is the right unit for "is this programme safe to listen to", and the wrong one for
"what should be fixed next": a symbol mis-spoken in one paper is a curiosity, the same symbol
mis-spoken in six papers from three fields is the next pull request.

So this module builds every paper in a folder, runs the field report on each, and merges the
findings by category into one ranked list, ordered by how many papers each one hits. It also
keeps the previous run, so the report says which findings are new, which persist and which are
gone -- the last of those is how a fix is confirmed on the papers that motivated it.

**The papers are not ours.** The folder lives outside version control (``local/`` is in
``.gitignore``) and so does everything written from it, because the report quotes sentences.
The brief at the end of the report tells the fixing agent to write tests from invented
sentences that show the same notation, never from quotes. See ``docs/building/corpus.md``.

**A missing check never looks like a passed check.** A paper that fails to build is a finding
of its own, at the top, not a paper quietly left out of the counts.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from mimem import __version__
from mimem.config import Profile
from mimem.fieldreport import LIKELY, MAX_QUOTE, PRIVACY_NOTE, FieldReport, write_field_report
from mimem.pipeline import build_all

#: Where the papers go, and where the runs are written, relative to the repository root. Both
#: are under ``local/``, which is gitignored: the papers are copyrighted and the reports quote
#: them.
DEFAULT_FOLDER = Path("local/corpus")
DEFAULT_OUT = Path("local/corpus-runs")

SUPPORTED: Final = frozenset({".pdf", ".md", ".txt", ".epub"})

REPORT_MD = "corpus-report.md"
REPORT_JSON = "corpus-report.json"
#: One JSON file per run, so the next run has something to compare against.
HISTORY_DIR = "history"
BUILDS_DIR = "builds"

#: A likely problem in one paper outranks a worth-a-look in two. Not three: something a person
#: from the field "should glance at" in three papers is probably real.
LIKELY_WEIGHT = 2.5
#: Examples kept per finding, and per paper within a finding. Two papers' worth of the same
#: symbol is enough to write a test; five quotes from one paper is not more evidence.
MAX_EXAMPLES = 6
MAX_EXAMPLES_PER_PAPER = 2
#: Findings in the brief for the fixing step. One pull request each; more than this in one
#: sitting and the later ones get less care.
BRIEF_TOP = 3

BUILD_FAILED: Final = "build-failed"


@dataclass
class CorpusExample:
    """One piece of evidence, and the paper it came from."""

    paper: str
    text: str
    detail: str = ""
    beat_id: str | None = None
    block_id: str | None = None


@dataclass
class CorpusFinding:
    """One finding category, merged across every paper it appeared in."""

    category: str
    title: str
    severity: str
    #: File names of the papers it appeared in, sorted.
    papers: list[str]
    #: Occurrences summed over those papers.
    count: int
    explanation: str
    code: list[str] = field(default_factory=list)
    docs: str = ""
    field_specific: bool = True
    examples: list[CorpusExample] = field(default_factory=list)
    #: ``new``, ``persisting`` or ``None`` when there is no previous run to compare with.
    status: str | None = None

    @property
    def score(self) -> float:
        weight = LIKELY_WEIGHT if self.severity == LIKELY else 1.0
        return weight * len(self.papers)


@dataclass
class PaperResult:
    paper: str
    #: The first 12 hex digits of the file's SHA-256: says whether a paper changed between runs
    #: without naming anything about it.
    sha256: str
    build_dir: str | None = None
    summary: str | None = None
    likely: int = 0
    look: int = 0
    lint_errors: int | None = None
    words_retained_pct: int | None = None
    error: str | None = None


@dataclass
class GoneFinding:
    """A finding in the previous run that this run no longer has."""

    category: str
    title: str
    papers: int


@dataclass
class CorpusReport:
    started: str
    mimem_version: str
    profile: str
    papers: list[PaperResult] = field(default_factory=list)
    findings: list[CorpusFinding] = field(default_factory=list)
    gone: list[GoneFinding] = field(default_factory=list)
    #: When the previous run was, or ``None`` if this is the first.
    previous: str | None = None

    @property
    def failed(self) -> list[PaperResult]:
        return [p for p in self.papers if p.error is not None]

    def summary(self) -> str:
        n = len(self.papers)
        likely = sum(1 for f in self.findings if f.severity == LIKELY)
        line = (
            f"{n} paper{'s' if n != 1 else ''}, {len(self.findings)} finding categories "
            f"({likely} likely problems)"
        )
        if self.failed:
            line += f", {len(self.failed)} failed to build"
        if self.previous is not None:
            new = sum(1 for f in self.findings if f.status == "new")
            line += f"; since the last run: {new} new, {len(self.gone)} gone"
        return line + "."

    def to_json(self) -> str:
        payload = asdict(self)
        payload["summary"] = self.summary()
        return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"

    @classmethod
    def from_json(cls, data: str | bytes) -> CorpusReport:
        raw: dict[str, Any] = json.loads(data)
        raw.pop("summary", None)
        papers = [PaperResult(**p) for p in raw.pop("papers", [])]
        findings = [
            CorpusFinding(**{**f, "examples": [CorpusExample(**e) for e in f.get("examples", [])]})
            for f in raw.pop("findings", [])
        ]
        gone = [GoneFinding(**g) for g in raw.pop("gone", [])]
        return cls(**raw, papers=papers, findings=findings, gone=gone)

    def to_markdown(self, top: int = BRIEF_TOP) -> str:
        return _markdown(self, top)


# -- running ---------------------------------------------------------------------------------


def discover(folder: Path, exclude: Path | None = None) -> list[Path]:
    """Every paper under ``folder``, subfolders included, in a stable order.

    ``exclude`` is skipped so that a run directory placed inside the corpus folder is not read
    back as papers (its ``audio.md`` and ``study.md`` would otherwise count).
    """
    skip = exclude.resolve() if exclude is not None else None
    found = []
    for path in sorted(folder.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in SUPPORTED:
            continue
        if path.name.startswith("."):
            continue
        if skip is not None and path.resolve().is_relative_to(skip):
            continue
        found.append(path)
    return found


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


def _label(path: Path, folder: Path) -> str:
    """The paper's path inside the folder, with forward slashes on every platform."""
    return path.relative_to(folder).as_posix()


def _build_one(path: Path, label: str, build_dir: Path, profile: Profile) -> FieldReport:
    build_dir.mkdir(parents=True, exist_ok=True)
    # Local mode, always: the corpus run is about the deterministic stages, and a run that
    # spends money on every paper every week is one that stops being run.
    build_all(path, build_dir, profile)
    report, _ = write_field_report(build_dir)
    report.source = label
    return report


def run_corpus(
    folder: Path,
    out_dir: Path,
    profile: Profile,
    *,
    on_paper: Callable[[str], None] | None = None,
) -> CorpusReport:
    """Build every paper in ``folder`` into ``out_dir``, and merge their field reports.

    Each paper is rebuilt every time. A local build takes seconds, and reusing an old build
    would hide exactly the change a run exists to show: that a fix made a finding go away.
    """
    if not folder.is_dir():
        raise FileNotFoundError(f"no such folder: {folder}")
    paths = discover(folder, exclude=out_dir)
    report = CorpusReport(
        started=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        mimem_version=__version__,
        profile=profile.name,
    )
    per_paper: list[FieldReport] = []
    for path in paths:
        label = _label(path, folder)
        if on_paper is not None:
            on_paper(label)
        sha = _digest(path)
        build_dir = out_dir / BUILDS_DIR / f"{path.stem}-{sha[:8]}"
        result = PaperResult(paper=label, sha256=sha, build_dir=build_dir.as_posix())
        try:
            fr = _build_one(path, label, build_dir, profile)
        except Exception as exc:  # a paper that breaks the build is a finding, not a crash
            # The paper's name inside the folder, not its absolute path: a path names the
            # user's machine and folders, and this report is meant to be passed on.
            message = str(exc).replace(str(path.resolve()), label).replace(str(path), label)
            result.error = f"{type(exc).__name__}: {message[:MAX_QUOTE]}"
        else:
            per_paper.append(fr)
            result.summary = fr.summary()
            result.likely = len(fr.likely)
            result.look = len(fr.look)
            result.lint_errors = fr.lint_errors
            result.words_retained_pct = fr.words_retained_pct
        report.papers.append(result)

    report.findings = merge(per_paper, report.failed)
    previous = load_previous(out_dir)
    if previous is not None:
        compare(report, previous)
    return report


# -- merging ---------------------------------------------------------------------------------


def merge(
    reports: Iterable[FieldReport], failed: Iterable[PaperResult] = ()
) -> list[CorpusFinding]:
    """Merge per-paper findings by category, ranked by how many papers each one hits.

    The category is the key, not the title: a lint finding's title changes with its count, and
    the same gap in two papers must land in one row.
    """
    merged: dict[str, CorpusFinding] = {}
    for fr in reports:
        for f in fr.findings:
            row = merged.get(f.category)
            if row is None:
                row = merged[f.category] = CorpusFinding(
                    category=f.category,
                    title=f.title,
                    severity=f.severity,
                    papers=[],
                    count=0,
                    explanation=f.explanation,
                    code=list(f.code),
                    docs=f.docs,
                    field_specific=f.field_specific,
                )
            if f.severity == LIKELY:
                row.severity = LIKELY  # likely anywhere is likely
            row.field_specific = row.field_specific or f.field_specific
            row.code = list(dict.fromkeys([*row.code, *f.code]))
            if fr.source not in row.papers:
                row.papers.append(fr.source)
            row.count += f.count
            for e in f.examples[:MAX_EXAMPLES_PER_PAPER]:
                if len(row.examples) >= MAX_EXAMPLES:
                    break
                row.examples.append(
                    CorpusExample(
                        paper=fr.source,
                        text=e.text,
                        detail=e.detail,
                        beat_id=e.beat_id,
                        block_id=e.block_id,
                    )
                )
    failures = list(failed)
    if failures:
        merged[BUILD_FAILED] = CorpusFinding(
            category=BUILD_FAILED,
            title="Papers that failed to build",
            severity=LIKELY,
            papers=sorted(p.paper for p in failures),
            count=len(failures),
            explanation=(
                "The pipeline raised an exception on these papers, so nothing else in this "
                "report covers them. Reproduce with `uv run mimem build <paper>` and fix the "
                "stage that raised; ingest is the usual one."
            ),
            code=["src/mimem/ingest/"],
            docs="docs/building/stages.md",
            examples=[CorpusExample(paper=p.paper, text=p.error or "") for p in failures][
                :MAX_EXAMPLES
            ],
        )
    rows = list(merged.values())
    for row in rows:
        row.papers.sort()
    # Build failures first: they hide everything else about a paper.
    return sorted(rows, key=lambda r: (r.category != BUILD_FAILED, -r.score, -r.count, r.category))


# -- history ---------------------------------------------------------------------------------


def load_previous(out_dir: Path) -> CorpusReport | None:
    """The most recent run in ``out_dir/history``, or ``None`` if there is none."""
    history = out_dir / HISTORY_DIR
    runs = sorted(history.glob("*.json")) if history.is_dir() else []
    if not runs:
        return None
    return CorpusReport.from_json(runs[-1].read_bytes())


def compare(report: CorpusReport, previous: CorpusReport) -> None:
    """Mark each finding new or persisting, and list what the previous run had and this lacks.

    "Gone" only counts if the papers that had it were in this run too: taking a paper out of
    the folder is not a fix.
    """
    report.previous = previous.started
    before = {f.category: f for f in previous.findings}
    now = {f.category for f in report.findings}
    present = {p.paper for p in report.papers if p.error is None}
    for f in report.findings:
        f.status = "persisting" if f.category in before else "new"
    report.gone = [
        GoneFinding(category=f.category, title=f.title, papers=len(f.papers))
        for f in previous.findings
        if f.category not in now and set(f.papers) <= present
    ]


def write_corpus_report(report: CorpusReport, out_dir: Path, top: int = BRIEF_TOP) -> list[Path]:
    """Write the report beside the builds, and a copy into the history for the next run."""
    out_dir.mkdir(parents=True, exist_ok=True)
    md, js = out_dir / REPORT_MD, out_dir / REPORT_JSON
    md.write_text(report.to_markdown(top), encoding="utf-8")
    payload = report.to_json()
    js.write_text(payload, encoding="utf-8")
    history = out_dir / HISTORY_DIR
    history.mkdir(exist_ok=True)
    stamp = report.started.replace(":", "").replace("-", "")
    snapshot = history / f"{stamp}.json"
    snapshot.write_text(payload, encoding="utf-8")
    return [md, js, snapshot]


# -- markdown --------------------------------------------------------------------------------


def _locator(e: CorpusExample) -> str:
    parts = [e.paper]
    if e.beat_id:
        parts.append(f"beat {e.beat_id}")
    if e.block_id:
        parts.append(f"block {e.block_id}")
    return ", ".join(parts)


def _example_line(e: CorpusExample) -> str:
    detail = f"{e.detail}: " if e.detail else ""
    return f"- {detail}“{e.text}” ({_locator(e)})"


def _brief(report: CorpusReport, top: int) -> list[str]:
    chosen = [f for f in report.findings if f.field_specific][:top]
    lines = [
        "## Brief for the fixing step",
        "",
        "Paste the block below into a coding agent opened in a clone of the mimem repository, "
        "or follow it yourself.",
        "",
        "````text",
        f"A corpus run over {len(report.papers)} real papers found the gaps below, ranked by "
        "how many papers each one hits. Fix the stages, not the papers.",
        "",
        "1. Read AGENTS.md, docs/building/corpus.md and docs/building/new-fields.md first.",
        "2. One finding per branch and pull request, in the order given.",
        "3. Test first. The papers are copyrighted and not in the repository, so do NOT copy",
        "   their sentences into tests or fixtures. Write a short invented sentence that shows",
        "   the same notation (same symbol, unit or pattern) and assert the spoken form a",
        "   listener from that field expects. Then fix the deterministic stage named for it.",
        "   No model calls, no special case for one paper.",
        "4. Keep rule IDs traceable: cite the design rule beside the change, or say plainly",
        "   that none covers it. If the fix needs a new finding in docs/knowledge-base/, say so",
        "   in the pull request rather than inventing one.",
        "5. Run: uv run pytest && uv run ruff check . && uv run ruff format --check . && "
        "uv run mypy && uv run mimem eval",
        "6. Run `uv run mimem corpus` again. The finding should be gone or smaller, and no new",
        "   finding should appear. Put the before and after counts (not the quotes) in the PR.",
        "",
    ]
    if not chosen:
        lines.append("No field-specific findings: nothing to fix from this run.")
    for n, f in enumerate(chosen, 1):
        lines.append(
            f"{n}. [{f.severity}] {f.title} — {len(f.papers)} paper(s), {f.count} occurrence(s)"
        )
        lines.append(f"   category: {f.category}; fix in: {', '.join(f.code) or '-'}")
        lines.extend("   " + _example_line(e) for e in f.examples)
        lines.append("")
    lines += ["````", ""]
    return lines


def _markdown(report: CorpusReport, top: int) -> str:
    lines = [
        "# Corpus report",
        "",
        f"> **Privacy:** {PRIVACY_NOTE} Keep it, and the papers, out of the repository.",
        "",
        f"**{report.summary()}**",
        "",
        f"Run {report.started} with mimem {report.mimem_version}, profile "
        f"`{report.profile}`, stage 6 off."
        + (f" Compared with the run of {report.previous}." if report.previous else ""),
        "",
        "## Ranked findings",
        "",
        "| # | Finding | Severity | Papers | Count | Since last run |",
        "|---|---|---|---|---|---|",
    ]
    for n, f in enumerate(report.findings, 1):
        title = f.title.replace("|", "\\|")
        lines.append(
            f"| {n} | {title} | {f.severity} | {len(f.papers)} | {f.count} | {f.status or '-'} |"
        )
    if not report.findings:
        lines.append("| | None | | | | |")
    lines.append("")
    if report.gone:
        lines += ["## Gone since the last run", ""]
        lines += [f"- {g.title} (`{g.category}`, was in {g.papers} paper(s))" for g in report.gone]
        lines.append("")
    lines += ["## Papers", "", "| Paper | Result | Lint errors | Words kept |", "|---|---|---|---|"]
    for p in report.papers:
        result = f"failed: {p.error}" if p.error else (p.summary or "")
        kept = "-" if p.words_retained_pct is None else f"{p.words_retained_pct}%"
        errors = "-" if p.lint_errors is None else str(p.lint_errors)
        lines.append(f"| {p.paper} | {result.replace('|', '/')} | {errors} | {kept} |")
    lines += ["", "## Details", ""]
    for n, f in enumerate(report.findings, 1):
        lines += [
            f"### {n}. {f.title}",
            "",
            f"*{f.severity}* · {len(f.papers)} paper(s) · {f.count} occurrence(s) · "
            f"category `{f.category}`",
            "",
            f.explanation,
            "",
            f"- Papers: {', '.join(f.papers)}",
            f"- Handled in: {', '.join(f'`{c}`' for c in f.code) or '-'}",
            f"- How to extend it: `{f.docs or '-'}`",
            "",
        ]
        if f.examples:
            lines += ["Examples:", ""]
            lines += [_example_line(e) for e in f.examples]
            lines.append("")
    lines += [
        "Each paper's own field report is in its build directory, and "
        "`uv run mimem explain <build-dir> --beat <id>` shows the source behind a beat.",
        "",
    ]
    lines += _brief(report, top)
    return "\n".join(lines).rstrip() + "\n"
