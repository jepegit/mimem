"""The corpus run: merging field reports across papers, ranking them, and comparing runs.

The merge and the comparison are tested on hand-made field reports, because what matters is the
arithmetic (one row per category, ranked by papers, "gone" only when the paper was rebuilt). One
end-to-end run builds the fixture papers to show the pieces fit, including a paper that fails.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from typer.testing import CliRunner

from mimem.cli import app
from mimem.config import Profile
from mimem.corpus import (
    BUILD_FAILED,
    HISTORY_DIR,
    REPORT_JSON,
    REPORT_MD,
    CorpusReport,
    PaperResult,
    compare,
    discover,
    load_previous,
    merge,
    run_corpus,
    write_corpus_report,
)
from mimem.fieldreport import LIKELY, LOOK, Example, FieldReport, Finding

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
UNFAMILIAR = FIXTURES / "fields" / "unfamiliar-field-paper.md"
SENSOR = FIXTURES / "docs" / "synthetic-sensor-paper.md"


def _finding(category: str, severity: str = LOOK, count: int = 1, n_examples: int = 1) -> Finding:
    return Finding(
        category=category,
        title=f"title {category} ({count})",
        severity=severity,  # type: ignore[arg-type]
        count=count,
        explanation="why",
        examples=[Example(text=f"{category} sentence {i}") for i in range(n_examples)],
        code=[f"src/{category}.py"],
    )


def _report(source: str, *findings: Finding) -> FieldReport:
    return FieldReport(title=source, source=source, findings=list(findings))


# -- merge -----------------------------------------------------------------------------------


def test_one_row_per_category_with_papers_and_counts_summed() -> None:
    rows = merge(
        [
            _report("a.pdf", _finding("symbols", count=2)),
            _report("b.pdf", _finding("symbols", count=3)),
        ]
    )
    assert len(rows) == 1
    assert rows[0].papers == ["a.pdf", "b.pdf"]
    assert rows[0].count == 5


def test_ranked_by_papers_hit_not_by_occurrences() -> None:
    rows = merge(
        [
            _report("a.pdf", _finding("one-paper", count=50), _finding("spread")),
            _report("b.pdf", _finding("spread")),
            _report("c.pdf", _finding("spread")),
        ]
    )
    assert [r.category for r in rows] == ["spread", "one-paper"]


def test_a_likely_problem_outranks_a_look_in_two_papers_but_not_three() -> None:
    likely = _report("a.pdf", _finding("likely", LIKELY))
    two = [_report(p, _finding("look")) for p in ("b.pdf", "c.pdf")]
    assert merge([likely, *two])[0].category == "likely"
    three = [_report(p, _finding("look")) for p in ("b.pdf", "c.pdf", "d.pdf")]
    assert merge([likely, *three])[0].category == "look"


def test_likely_in_any_paper_makes_the_row_likely() -> None:
    rows = merge([_report("a.pdf", _finding("x", LOOK)), _report("b.pdf", _finding("x", LIKELY))])
    assert rows[0].severity == LIKELY


def test_examples_are_capped_per_paper_and_tagged_with_it() -> None:
    rows = merge(
        [_report(p, _finding("x", n_examples=5)) for p in ("a.pdf", "b.pdf", "c.pdf", "d")]
    )
    papers = [e.paper for e in rows[0].examples]
    assert papers.count("a.pdf") == 2
    assert len(papers) == 6


def test_build_failures_come_first_and_count_as_likely() -> None:
    failed = PaperResult(paper="bad.pdf", sha256="0", error="IngestError: nope")
    rows = merge([_report("a.pdf", _finding("x", LIKELY)) for _ in range(3)], [failed])
    assert rows[0].category == BUILD_FAILED
    assert rows[0].severity == LIKELY
    assert rows[0].papers == ["bad.pdf"]


# -- comparing runs --------------------------------------------------------------------------


def _corpus(papers: list[str], *reports: FieldReport) -> CorpusReport:
    return CorpusReport(
        started="2026-01-01T00:00:00Z",
        mimem_version="0",
        profile="study",
        papers=[PaperResult(paper=p, sha256="0") for p in papers],
        findings=merge(reports),
    )


def test_new_persisting_and_gone() -> None:
    before = _corpus(["a.pdf"], _report("a.pdf", _finding("fixed"), _finding("stays")))
    now = _corpus(["a.pdf"], _report("a.pdf", _finding("stays"), _finding("fresh")))
    compare(now, before)
    status = {f.category: f.status for f in now.findings}
    assert status == {"stays": "persisting", "fresh": "new"}
    assert [g.category for g in now.gone] == ["fixed"]


def test_removing_a_paper_is_not_a_fix() -> None:
    before = _corpus(["a.pdf", "b.pdf"], _report("b.pdf", _finding("only-in-b")))
    now = _corpus(["a.pdf"])
    compare(now, before)
    assert now.gone == []


def test_history_round_trips_and_the_newest_run_is_the_baseline(tmp_path: Path) -> None:
    first = _corpus(["a.pdf"], _report("a.pdf", _finding("x")))
    write_corpus_report(first, tmp_path)
    second = _corpus(["a.pdf"], _report("a.pdf", _finding("y")))
    second.started = "2026-02-01T00:00:00Z"
    write_corpus_report(second, tmp_path)
    previous = load_previous(tmp_path)
    assert previous is not None
    assert previous.started == second.started
    assert previous.findings[0].category == "y"
    assert len(list((tmp_path / HISTORY_DIR).glob("*.json"))) == 2


def test_no_history_means_no_comparison(tmp_path: Path) -> None:
    assert load_previous(tmp_path) is None


# -- discovery -------------------------------------------------------------------------------


def test_discover_reads_subfolders_and_skips_the_run_directory(tmp_path: Path) -> None:
    (tmp_path / "astro").mkdir()
    (tmp_path / "a.pdf").write_bytes(b"")
    (tmp_path / "astro" / "b.md").write_text("x")
    (tmp_path / "notes.docx").write_text("x")
    (tmp_path / ".hidden.md").write_text("x")
    runs = tmp_path / "runs"
    (runs / "builds" / "a").mkdir(parents=True)
    (runs / "builds" / "a" / "audio.md").write_text("x")
    found = [p.relative_to(tmp_path).as_posix() for p in discover(tmp_path, exclude=runs)]
    assert found == ["a.pdf", "astro/b.md"]


# -- end to end ------------------------------------------------------------------------------


def _folder(tmp_path: Path) -> Path:
    folder = tmp_path / "corpus"
    (folder / "field").mkdir(parents=True)
    shutil.copy(UNFAMILIAR, folder / "field" / UNFAMILIAR.name)
    shutil.copy(SENSOR, folder / SENSOR.name)
    (folder / "broken.pdf").write_bytes(b"not a pdf")
    return folder


def test_a_run_builds_every_paper_and_reports_the_one_that_failed(tmp_path: Path) -> None:
    folder, out = _folder(tmp_path), tmp_path / "runs"
    report = run_corpus(folder, out, Profile(name="study"))
    assert sorted(p.paper for p in report.papers) == [
        "broken.pdf",
        "field/unfamiliar-field-paper.md",
        SENSOR.name,
    ]
    assert report.findings[0].category == BUILD_FAILED
    failed = report.failed[0]
    assert failed.error is not None
    # The machine's folders stay out of a report that is meant to be passed on.
    assert str(tmp_path) not in failed.error
    # The unfamiliar paper exists to trip the detectors.
    assert any("field/unfamiliar-field-paper.md" in f.papers for f in report.findings[1:])
    assert report.previous is None


def test_cli_writes_the_report_and_compares_the_second_run(tmp_path: Path) -> None:
    folder, out = _folder(tmp_path), tmp_path / "runs"
    runner = CliRunner()
    first = runner.invoke(app, ["corpus", str(folder), "--out", str(out)])
    assert first.exit_code == 0, first.output
    assert (out / REPORT_MD).is_file()
    assert (out / REPORT_JSON).is_file()
    second = runner.invoke(app, ["corpus", str(folder), "--out", str(out)])
    assert second.exit_code == 0, second.output
    report = CorpusReport.from_json((out / REPORT_JSON).read_bytes())
    assert report.previous is not None
    assert {f.status for f in report.findings} == {"persisting"}
    md = (out / REPORT_MD).read_text(encoding="utf-8")
    assert "Brief for the fixing step" in md
    assert "do NOT copy" in md


def test_cli_refuses_an_empty_folder(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["corpus", str(tmp_path), "--out", str(tmp_path / "o")])
    assert result.exit_code != 0
    assert "no papers" in result.output
