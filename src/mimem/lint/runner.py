"""Run the lint rules and summarise the result.

Three entry points, because there are three kinds of rule. :func:`lint` reads narration text and
is what ``mimem narrate`` uses. :func:`lint_script` reads the plan as well, so one report covers
"would this be unspeakable" and "would this be unmemorable". :func:`lint_all` adds the source
document and the written track, and is the real acceptance test -- only it can check that the
*differences between the artefacts* are the ones the design asks for.

A report always names the rules it did not run. ``lint_script`` cannot check ``NUM-06``, because
``NUM-06`` is a statement about two files and it has one; the report says so rather than
counting to a smaller number and calling it clean.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from mimem.config import Profile
from mimem.ir import Document, Script
from mimem.lint.artefact_rules import Bundle, artefact_rules
from mimem.lint.rules import DEFAULT_RULES, LintRule, Severity, Violation
from mimem.lint.script_rules import ScriptRule, script_rules

#: Why a rule with ``needs_questions`` did not run.
NO_QUESTIONS = "a brief or a recap does not ask one per section"


@dataclass
class LintReport:
    violations: list[Violation] = field(default_factory=list)
    checked_rules: list[str] = field(default_factory=list)
    #: Rules this run could not check, and why. Empty for a full build.
    skipped: list[str] = field(default_factory=list)

    @property
    def errors(self) -> list[Violation]:
        return [v for v in self.violations if v.severity is Severity.ERROR]

    @property
    def warnings(self) -> list[Violation]:
        return [v for v in self.violations if v.severity is Severity.WARNING]

    @property
    def ok(self) -> bool:
        return not self.errors

    def counts(self) -> Counter[str]:
        return Counter(v.rule for v in self.violations)

    def summary(self) -> str:
        tail = f" ({len(self.skipped)} not checked here)" if self.skipped else ""
        if not self.violations:
            return f"clean: {len(self.checked_rules)} rules, no violations{tail}"
        parts = [f"{rule} x{n}" for rule, n in self.counts().most_common()]
        return (
            f"{len(self.errors)} error(s), {len(self.warnings)} warning(s): "
            f"{', '.join(parts)}{tail}"
        )


def lint(text: str, rules: tuple[LintRule, ...] = DEFAULT_RULES) -> LintReport:
    """Check narration text against the design rules."""
    report = LintReport(checked_rules=[r.id for r in rules])
    for rule in rules:
        report.violations.extend(rule.check(text))
    _sort(report)
    return report


def lint_script(
    script: Script,
    audio: str | None = None,
    profile: Profile | None = None,
    rules: tuple[ScriptRule, ...] | None = None,
) -> LintReport:
    """Check a plan, and the narration it renders to, against the design rules."""
    from mimem.render import render_audio

    structural = rules if rules is not None else script_rules(profile)
    exempt = [rule for rule in structural if script.brief and rule.needs_questions]
    structural = tuple(rule for rule in structural if rule not in exempt)
    report = LintReport(checked_rules=[r.id for r in structural])
    for rule in structural:
        report.violations.extend(rule.check(script))

    text_report = lint(audio if audio is not None else render_audio(script))
    report.violations.extend(text_report.violations)
    report.checked_rules.extend(text_report.checked_rules)
    report.skipped = [
        f"{rule.id}: needs the source document and the written track" for rule in artefact_rules()
    ]
    report.skipped += [f"{rule.id}: {NO_QUESTIONS}" for rule in exempt]
    _sort(report)
    return report


def lint_all(bundle: Bundle, profile: Profile | None = None) -> LintReport:
    """Every rule there is: the plan, the narration, and the differences between the artefacts.

    This is what ``mimem build`` runs and what CI enforces. Nothing is skipped, so ``clean``
    from here means clean -- except on a brief or a recap, whose report says so.
    """
    report = lint_script(bundle.script, bundle.audio, profile)
    report.skipped = [reason for reason in report.skipped if reason.endswith(NO_QUESTIONS)]
    for rule in artefact_rules(profile):
        report.violations.extend(rule.check(bundle))
        report.checked_rules.append(rule.id)
    _sort(report)
    return report


def lint_directory(directory: Path, profile: Profile | None = None) -> LintReport:
    """:func:`lint_all` over a finished build directory, exactly as ``mimem lint <dir>`` runs it.

    Public so that anything else reading a build back -- the field report, which must quote the
    same violations the CLI prints -- assembles the bundle the same way. Raises
    :class:`FileNotFoundError` when the directory lacks ``script.json``, ``doc.ir.json`` or
    ``study.md``: a partial build cannot answer the cross-artefact rules, and a report that
    quietly ran fewer of them would read as cleaner than it is.
    """
    from mimem.render import render_audio

    needed = [directory / name for name in ("script.json", "doc.ir.json", "study.md")]
    missing = [path.name for path in needed if not path.is_file()]
    if missing:
        raise FileNotFoundError(f"{directory} has no {', '.join(missing)}")
    script = Script.from_json(needed[0].read_bytes())
    doc = Document.from_json(needed[1].read_bytes())
    audio_file, txt_file = directory / "audio.md", directory / "audio.txt"
    audio = audio_file.read_text(encoding="utf-8") if audio_file.is_file() else render_audio(script)
    return lint_all(
        Bundle(
            script,
            doc,
            audio,
            needed[2].read_text(encoding="utf-8"),
            txt_file.read_text(encoding="utf-8") if txt_file.is_file() else None,
        ),
        profile,
    )


def _sort(report: LintReport) -> None:
    report.violations.sort(key=lambda v: (v.severity is Severity.WARNING, v.rule, v.line or 0))
