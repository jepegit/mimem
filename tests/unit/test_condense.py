"""A skim keeps its promised length by leaving passages out, and says which (rule DUR-02)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mimem.config import Profile, Settings, load_profile
from mimem.ir import Block, BlockKind, BlockRole, Concept, ConceptRegistry, Document, SourceMeta
from mimem.pipeline import BuildResult, build_all, replan
from mimem.plan import plan
from mimem.plan.condense import least_worth_first
from mimem.triage import triage

PAPER = Path(__file__).resolve().parents[1] / "fixtures" / "docs" / "synthetic-sensor-paper.md"


@pytest.fixture(scope="module")
def skimmed(tmp_path_factory: pytest.TempPathFactory) -> BuildResult:
    return build_all(PAPER, tmp_path_factory.mktemp("skim"), load_profile("skim", Settings()))


def _document(*parts: tuple[BlockKind, BlockRole, str]) -> Document:
    blocks = [
        Block(id=f"b_{i}", kind=kind, role=role, text=text, order=i)
        for i, (kind, role, text) in enumerate(parts)
    ]
    return triage(Document(id="d_1", source=SourceMeta(title="T"), blocks=blocks))


def test_a_skim_fits_its_budget(skimmed: BuildResult) -> None:
    assert skimmed.script.left_out
    assert skimmed.script.est_seconds <= skimmed.script.budget_seconds
    assert skimmed.lint.ok


def test_every_passage_is_either_narrated_or_listed_as_left_out(skimmed: BuildResult) -> None:
    left = {block_id for p in skimmed.script.left_out for block_id in p.block_ids}
    narrated = {
        span.block_id
        for section in skimmed.script.sections
        for beat in section.beats()
        for span in beat.spans
    }
    prose = {
        b.id
        for b in skimmed.doc.blocks
        if b.kind is BlockKind.PARAGRAPH and b.triage and b.triage.action.value != "drop"
    }
    assert not left & narrated
    assert prose <= left | narrated


def test_what_was_left_out_is_in_every_written_record(skimmed: BuildResult) -> None:
    text = " ".join(skimmed.script.left_out[0].text.split())
    study = (skimmed.out_dir / "study.md").read_text(encoding="utf-8")
    report = (skimmed.out_dir / "drop-report.md").read_text(encoding="utf-8")
    manifest = json.loads((skimmed.out_dir / "manifest.json").read_text(encoding="utf-8"))
    assert text in study
    assert text[:100] in report
    assert len(manifest["left_out"]) == len(skimmed.script.left_out)


def test_a_skim_can_be_planned_again_as_a_whole_programme(tmp_path: Path) -> None:
    """The saved document must still hold everything the skim left out."""
    build_all(PAPER, tmp_path, load_profile("skim", Settings()))
    again = replan(tmp_path, load_profile("study", Settings()))
    assert not again.script.left_out
    assert "Left out to fit" not in (tmp_path / "drop-report.md").read_text(encoding="utf-8")


def test_a_profile_that_did_not_ask_keeps_every_passage(skimmed: BuildResult) -> None:
    squeezed = Profile(name="study", duration_multiplier=0.1, duration_floor_seconds=0)
    script = plan(skimmed.doc, skimmed.registry, squeezed)
    assert not script.left_out
    assert script.est_seconds > script.budget_seconds


def test_the_findings_outlast_the_methods_and_the_appendix() -> None:
    body = "The cells were cycled at a constant rate and the voltage was recorded throughout."
    doc = _document(
        (BlockKind.HEADING, BlockRole.APPENDIX, "Appendix"),
        (BlockKind.PARAGRAPH, BlockRole.APPENDIX, body),
        (BlockKind.HEADING, BlockRole.METHODS, "Methods"),
        (BlockKind.PARAGRAPH, BlockRole.METHODS, body),
        (BlockKind.HEADING, BlockRole.CONCLUSION, "Conclusion"),
        (BlockKind.PARAGRAPH, BlockRole.CONCLUSION, "We found that the crust consumes lithium."),
    )
    order = [p.section for p in least_worth_first(doc, ConceptRegistry(doc_id="d_1"))]
    assert order == ["Appendix", "Methods", "Conclusion"]


def test_each_section_keeps_one_passage_until_the_others_are_gone() -> None:
    dull = "The cells were cycled at a constant rate and the voltage was recorded throughout."
    doc = _document(
        (BlockKind.HEADING, BlockRole.METHODS, "Methods"),
        (BlockKind.PARAGRAPH, BlockRole.METHODS, dull),
        (BlockKind.HEADING, BlockRole.CONCLUSION, "Conclusion"),
        (BlockKind.PARAGRAPH, BlockRole.CONCLUSION, "We found that the crust consumes lithium."),
        (BlockKind.PARAGRAPH, BlockRole.CONCLUSION, "The anode was the part that lost it first."),
    )
    assert least_worth_first(doc, ConceptRegistry(doc_id="d_1"))[0].section == "Conclusion"


def test_a_sentence_split_across_blocks_is_kept_or_left_out_whole() -> None:
    """From a real paper: a page break cut "the voltage profile of" from "Si electrodes"."""
    doc = _document(
        (BlockKind.HEADING, BlockRole.RESULTS, "Results"),
        (BlockKind.PARAGRAPH, BlockRole.RESULTS, "It relates to the shape of the profile of"),
        (BlockKind.PARAGRAPH, BlockRole.RESULTS, "Si electrodes, and to how the overhang fills."),
        (BlockKind.EQUATION, BlockRole.RESULTS, "E = mc^2"),
        (BlockKind.PARAGRAPH, BlockRole.RESULTS, "where m is the mass of the electrode."),
        (BlockKind.PARAGRAPH, BlockRole.RESULTS, "The loss was the same in every cell.12,13"),
        (BlockKind.PARAGRAPH, BlockRole.RESULTS, "Aging was faster in the cells with silicon."),
    )
    sizes = sorted(len(p.blocks) for p in least_worth_first(doc, ConceptRegistry(doc_id="d_1")))
    assert sizes == [1, 1, 4]


def test_a_paragraph_about_the_papers_concepts_outlasts_one_that_is_not() -> None:
    concept = Concept(id="c_1", canonical="thermal drift", difficulty=0.8, importance=0.9)
    doc = _document(
        (BlockKind.HEADING, BlockRole.RESULTS, "Results"),
        (BlockKind.PARAGRAPH, BlockRole.RESULTS, "The bench was wiped down before the cells."),
        (BlockKind.PARAGRAPH, BlockRole.RESULTS, "The thermal drift fell in all of the sensors."),
    )
    first, _ = least_worth_first(doc, ConceptRegistry(doc_id="d_1", concepts={"c_1": concept}))
    assert "bench" in first.text
