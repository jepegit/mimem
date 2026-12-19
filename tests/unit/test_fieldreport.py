"""The field report: each detector with a positive and a negative case, then whole builds.

The negatives matter as much as the positives. A report that flags every paper is a report
nobody reads, so each detector is tested against ordinary prose from a field it was tuned on
(the battery papers) as well as against the notation it exists to catch.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from mimem.cli import app
from mimem.config import Settings, load_listener, load_profile
from mimem.fieldreport import (
    LIKELY,
    LOOK,
    PRIVACY_NOTE,
    REPORT_JSON,
    REPORT_MD,
    FieldReport,
    Passage,
    field_report,
    find_citation_remnants,
    find_designations,
    find_exponents,
    find_latex,
    find_placeholders,
    find_symbols,
    find_unexpanded_unit_powers,
    find_unit_readings,
    find_unknown_units,
    lint_findings,
    triage_findings,
    write_field_report,
)
from mimem.ir import Block, BlockKind, BlockRole, Document, SourceMeta, TriageAction
from mimem.ir.models import TriageDecision
from mimem.lint import LintReport, Severity, Violation, lint_directory
from mimem.pipeline import BuildResult, build_all
from mimem.verbalize import verbalize_block

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "docs"
#: Not in fixtures/docs: that directory is the eval corpus, held to zero lint errors, and this
#: paper exists to fail them.
UNFAMILIAR = FIXTURES.parent / "fields" / "unfamiliar-field-paper.md"

#: Ordinary prose from the field the verbalizers were tuned on, already spoken. Every spoken
#: detector must stay silent on it.
SPOKEN_BATTERY = [
    Passage(
        "Cells cycled five hundred times at zero point five C retained eighty two point one "
        "percent of their capacity, a loss of zero point zero eight percent per cycle.",
        "t_1",
        "b_1",
    ),
    Passage("Smith and colleagues measured it at twenty five degrees Celsius.", "t_2", "b_2"),
    Passage("The fit gave plus or minus one point four, and n minus one degrees.", "t_3"),
    Passage("Schrödinger’s equation – “in brief” – is not needed here…", "t_4"),
]

#: Source prose from the same field. Every source detector must stay silent on it.
SOURCE_BATTERY = [
    Passage("Cells cycled 500 times at 0.5 C retained 82.1 % of their capacity.", None, "b_1"),
    Passage("The electrolyte was 1 M LiPF6 in EC/DMC at 25 °C for 3 h.", None, "b_2"),
    Passage("A capacity of 3579 mAh g-1 at 2.5 × 10^3 cycles and 5 mm electrodes.", None, "b_3"),
    Passage("We used 5 of the 12 cells, as in the 2nd series and Table S1.", None, "b_4"),
]


def _categories(report: FieldReport) -> set[str]:
    return {f.category for f in report.findings}


# -- spoken-text detectors -------------------------------------------------------------------


def test_symbols_are_found_and_named() -> None:
    found = find_symbols([Passage("a mass of ten M ⊙ and alpha", "t_9", "b_9")])
    assert found is not None and found.severity == LIKELY
    assert found.examples[0].detail.startswith("⊙ (CIRCLED DOT OPERATOR)")
    assert found.examples[0].beat_id == "t_9" and found.examples[0].block_id == "b_9"
    assert "src/mimem/verbalize/symbols.py" in found.code


def test_greek_letters_count_as_symbols() -> None:
    found = find_symbols([Passage("the rate λ was high")])
    assert found is not None and "GREEK" in found.examples[0].detail


def test_symbols_ignore_accents_and_typographic_punctuation() -> None:
    assert find_symbols(SPOKEN_BATTERY) is None


def test_latex_remnants_are_found() -> None:
    found = find_latex([Passage("alpha equals frac k sub on k sub off")])
    assert found is not None and found.examples[0].detail == "frac"
    assert find_latex([Passage(r"we set \alpha to one")]) is not None


def test_latex_ignores_english_words_that_are_also_commands() -> None:
    prose = [Passage("Turn left, then right; the sum is at the end of the bar.")]
    assert find_latex(prose) is None
    assert find_latex(SPOKEN_BATTERY) is None


def test_unit_powers_read_as_letters_are_found() -> None:
    found = find_unexpanded_unit_powers(
        [Passage("minus twelve kilojoules mol minus one and seventy kilometres s minus one")]
    )
    assert found is not None
    assert {e.detail for e in found.examples} == {"mol minus one", "s minus one"}


def test_unit_powers_ignore_formulas_and_plus_or_minus() -> None:
    assert find_unexpanded_unit_powers(SPOKEN_BATTERY) is None
    assert find_unexpanded_unit_powers([Passage("ten minus eight, and n minus one")]) is None


def test_citation_remnants_are_found() -> None:
    found = find_citation_remnants([Passage("as Smith et al showed, see doi ten point")])
    assert found is not None and found.count == 1
    assert {e.detail for e in found.examples} == {"et al", "doi"}


def test_citations_spoken_properly_are_not_remnants() -> None:
    assert find_citation_remnants(SPOKEN_BATTERY) is None


def test_placeholders_are_counted_from_what_verbalize_block_really_says() -> None:
    """Built through ``verbalize_block`` so a reworded placeholder fails here, not silently."""
    profile = load_profile("study")
    equation = Block(id="b_eq", kind=BlockKind.EQUATION, text="E = mc^2")
    spoken = verbalize_block(equation, profile)
    found = find_placeholders([Passage(spoken, "t_1", "b_eq"), Passage(spoken, "t_2", "b_eq")])
    assert found is not None and found.severity == LOOK
    assert found.count == 2 and "an equation" in found.explanation


def test_no_placeholders_in_ordinary_prose() -> None:
    assert find_placeholders(SPOKEN_BATTERY) is None


# -- source detectors ------------------------------------------------------------------------


def test_plain_text_exponents_are_found_with_their_current_reading() -> None:
    found = find_exponents([Passage("significant at p < 10^-8 and scaling as σ^2")])
    assert found is not None and found.count == 1
    details = [e.detail for e in found.examples]
    assert details[0].startswith("10^-8 → ") and "ten minus eight" in details[0]
    assert details[1].startswith("σ^2 → ")


def test_superscript_power_without_a_mantissa_is_found() -> None:
    assert find_exponents([Passage("a threshold of 10⁻⁸ was used")]) is not None


def test_scientific_notation_is_not_an_exponent_finding() -> None:
    assert find_exponents(SOURCE_BATTERY) is None
    assert find_exponents([Passage("3 × 10⁻³ per cycle")]) is None


def test_unknown_units_are_found() -> None:
    found = find_unknown_units([Passage("50 nM protein, 10 µM DNA and 150 bp reads")])
    assert found is not None
    tokens = [e.detail.split(" → ")[0] for e in found.examples]
    assert tokens == ["50 nM", "10 µM", "150 bp"]


def test_ordinary_words_after_numbers_are_not_units() -> None:
    assert find_unknown_units(SOURCE_BATTERY) is None
    assert find_unknown_units([Passage("41 233 carriers in 12 of 20 cohorts")]) is None


def test_unit_readings_outside_the_core_are_shown_for_confirmation() -> None:
    found = find_unit_readings([Passage("1.2 Gb per sample within 250 kb")])
    assert found is not None and found.severity == LOOK
    assert "Gb → “gigabar”" in found.explanation and "kb → “kilobar”" in found.explanation


def test_a_symbol_with_a_subscript_is_a_name_and_not_a_unit() -> None:
    """The Hubble constant, H₀, folds to H0 and was spoken "henries to the power zero"."""
    passages = [Passage("the expansion rate H₀ = 70")]
    assert find_unit_readings(passages) is None
    found = find_designations(passages)
    assert found is not None and found.examples[0].detail == "H0 → “H zero”"


def test_core_units_need_no_confirmation() -> None:
    assert find_unit_readings(SOURCE_BATTERY) is None
    assert find_unit_readings([Passage("12 kJ and 70 km at 5 mL and 3 µm")]) is None


def test_names_with_digits_are_listed_with_their_reading() -> None:
    found = find_designations([Passage("BRCA1 and p53 and rs80357906")])
    assert found is not None and found.severity == LOOK
    details = [e.detail for e in found.examples]
    assert details[0] == "BRCA1 → “BRCA one”"
    assert details[1].startswith("p53 → ")


def test_formulas_units_ordinals_and_labels_are_not_names() -> None:
    passages = [Passage("CO₂ and H2O in LiPF6, the 2nd run, Table S1, a 3D map")]
    assert find_designations(passages) is None


# -- lint, triage and structure --------------------------------------------------------------


def test_lint_errors_are_likely_problems_and_long_sentences_are_left_out() -> None:
    report = LintReport(
        violations=[
            Violation("TTS-01", "unspeakable character '⊙'", "M ⊙ and", Severity.ERROR, 3),
            Violation("SENT-01", "49 words", "a long one", Severity.WARNING, 4),
            Violation("SYM-02", "'TP' is never expanded", "the TP five", Severity.WARNING, 5),
        ]
    )
    found = {f.category: f for f in lint_findings(report)}
    assert found["lint:TTS-01"].severity == LIKELY
    assert "src/mimem/lint/rules.py" in found["lint:TTS-01"].code
    assert found["lint:SYM-02"].severity == LOOK
    assert "lint:SENT-01" not in found, "a long sentence is not a field problem"


def test_a_clean_lint_report_has_no_findings() -> None:
    assert lint_findings(LintReport()) == []


def _doc(blocks: list[tuple[str, BlockKind, BlockRole, TriageAction, str]]) -> Document:
    return Document(
        id="d_test",
        source=SourceMeta(title="t"),
        blocks=[
            Block(
                id=f"b_{n}",
                kind=kind,
                role=role,
                text=text,
                order=n,
                triage=TriageDecision(action=action, rule="COH-01", reason=reason),
            )
            for n, (reason, kind, role, action, text) in enumerate(blocks)
        ],
    )


def test_low_retention_and_a_dominant_drop_rule_are_flagged() -> None:
    words = "word " * 40
    doc = _doc(
        [
            ("carries the argument", BlockKind.PARAGRAPH, BlockRole.BODY, TriageAction.KEEP, words),
            ("fragment", BlockKind.PARAGRAPH, BlockRole.BODY, TriageAction.DROP, words),
            ("fragment", BlockKind.PARAGRAPH, BlockRole.BODY, TriageAction.DROP, words),
        ]
    )
    pct, found = triage_findings(doc)
    assert pct == 33
    categories = {f.category: f for f in found}
    assert categories["retention"].severity == LIKELY
    assert categories["dominant-drop"].severity == LIKELY
    assert categories["dominant-drop"].examples[0].block_id == "b_1"


def test_dropping_references_is_expected_not_a_finding() -> None:
    words = "word " * 40
    doc = _doc(
        [
            ("carries the argument", BlockKind.PARAGRAPH, BlockRole.BODY, TriageAction.KEEP, words),
            ("carries the argument", BlockKind.PARAGRAPH, BlockRole.BODY, TriageAction.KEEP, words),
            ("reference", BlockKind.REFERENCE, BlockRole.REFERENCES, TriageAction.DROP, words),
        ]
    )
    pct, found = triage_findings(doc)
    assert pct == 67 and found == []


# -- whole builds ----------------------------------------------------------------------------


@pytest.fixture(scope="module")
def synthetic_result(tmp_path_factory: pytest.TempPathFactory) -> BuildResult:
    return build_all(
        FIXTURES / "synthetic-paper.pdf",
        tmp_path_factory.mktemp("synthetic"),
        load_profile("study"),
        load_listener(settings=Settings()),
    )


@pytest.fixture(scope="module")
def synthetic_build(synthetic_result: BuildResult) -> Path:
    return synthetic_result.out_dir


@pytest.fixture(scope="module")
def unfamiliar_build(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("unfamiliar")
    build_all(UNFAMILIAR, out, load_profile("study"), load_listener(settings=Settings()))
    return out


def test_the_synthetic_paper_report_is_consistent(synthetic_result: BuildResult) -> None:
    report = field_report(synthetic_result.out_dir)
    summary = synthetic_result.summary()
    assert report.sections == summary["sections"]
    assert report.words_retained_pct == summary["words_retained_pct"]
    assert report.lint_errors == summary["lint_errors"] == len(synthetic_result.lint.errors)
    assert report.lint_warnings == summary["lint_warnings"]
    assert report.not_checked == []
    # The paper the stages were tuned on: nothing should look broken.
    assert report.likely == [], [f.title for f in report.likely]
    assert report.summary().startswith("Looks fine")
    assert len(report.findings) == len(report.likely) + len(report.look)


def test_the_unfamiliar_paper_report_finds_the_real_problems(unfamiliar_build: Path) -> None:
    report = field_report(unfamiliar_build)
    assert report.summary().startswith(f"{len(report.likely)} likely problem")
    found = _categories(report)
    for category in ("symbols", "latex", "unit-powers", "exponents", "unknown-units"):
        assert category in found, category
    assert {"unit-readings", "designations"} <= found
    # Every example is locatable: by beat for spoken evidence, by block for source evidence.
    for finding in report.findings:
        if finding.category in {"symbols", "latex", "unit-powers", "exponents"}:
            assert all(e.beat_id or e.block_id for e in finding.examples)


def test_markdown_has_the_summary_the_privacy_note_and_the_brief(unfamiliar_build: Path) -> None:
    report, written = write_field_report(unfamiliar_build)
    assert [p.name for p in written] == [REPORT_MD, REPORT_JSON]
    text = (unfamiliar_build / REPORT_MD).read_text(encoding="utf-8")
    assert PRIVACY_NOTE in text.split("\n## ")[0], "the privacy note is at the top"
    assert report.summary() in text
    brief = text.split("## Brief for a coding agent", 1)[1]
    assert "AGENTS.md" in brief and "docs/building/extending.md" in brief
    assert "failing unit test" in brief
    assert "uv run pytest && uv run ruff check . && uv run ruff format --check . && " in brief
    assert "10^-8" in brief, "the examples are inline in the brief"


def test_json_round_trips(unfamiliar_build: Path) -> None:
    report, _ = write_field_report(unfamiliar_build)
    raw = (unfamiliar_build / REPORT_JSON).read_text(encoding="utf-8")
    assert json.loads(raw)["summary"] == report.summary()
    again = FieldReport.from_json(raw)
    assert again == report


def test_a_directory_without_a_build_is_refused(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="not a build directory"):
        field_report(tmp_path)


def test_a_build_without_study_md_says_lint_was_not_checked(
    synthetic_build: Path, tmp_path: Path
) -> None:
    partial = tmp_path / "partial"
    partial.mkdir()
    for name in ("script.json", "doc.ir.json", "manifest.json"):
        (partial / name).write_bytes((synthetic_build / name).read_bytes())
    report = field_report(partial)
    assert report.lint_errors is None, "an unlinted build never reads as 0 errors"
    assert any("lint" in item for item in report.not_checked)
    assert "Not checked: lint" in report.summary()


# -- the CLI ---------------------------------------------------------------------------------

runner = CliRunner()


def test_cli_writes_the_report_and_prints_the_summary(unfamiliar_build: Path) -> None:
    result = runner.invoke(app, ["field-report", str(unfamiliar_build)])
    assert result.exit_code == 0, result.output
    assert "likely problem" in result.output
    assert "[likely-problem]" in result.output
    assert (unfamiliar_build / REPORT_MD).is_file()
    assert (unfamiliar_build / REPORT_JSON).is_file()


def test_cli_refuses_a_directory_that_is_not_a_build(tmp_path: Path) -> None:
    result = runner.invoke(app, ["field-report", str(tmp_path)])
    assert result.exit_code == 1
    assert "not a build directory" in " ".join(result.output.split())


def test_lint_directory_is_what_mimem_lint_reports(synthetic_build: Path) -> None:
    result = runner.invoke(app, ["lint", str(synthetic_build)])
    assert result.exit_code == 0, result.output
    expected = lint_directory(synthetic_build).summary()
    assert " ".join(expected.split()) in " ".join(result.output.split())
