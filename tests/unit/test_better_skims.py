"""Shorter skims and questions worth asking: what Jan Petter chose after the arXiv papers.

Every sentence is invented.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from mimem.clean import clean
from mimem.clean.tables import gather_tables, is_row
from mimem.concepts.extract import extract
from mimem.config import Settings, load_profile
from mimem.ir import Block, BlockKind, BlockRole, Document, SourceMeta
from mimem.pipeline import BuildResult, build_all
from mimem.plan.budget import budget_seconds
from mimem.plan.subject import is_about
from mimem.plan.supplementary import supplementary_blocks

BINDERS = ("starch", "gum", "resin", "wax", "clay", "glue", "tar", "pitch")


def _doc(*parts: tuple[BlockKind, BlockRole, str]) -> Document:
    blocks = [
        Block(id=f"b_{i}", kind=kind, role=role, text=text, order=i)
        for i, (kind, role, text) in enumerate(parts)
    ]
    return Document(id="d_1", source=SourceMeta(format="md"), blocks=blocks)


def _paper(sections: int, *, after: str = "") -> str:
    parts = ["# Binders for wooden batteries\n"]
    for n in range(1, sections + 1):
        binder = BINDERS[n % len(BINDERS)]
        parts.append(f"## {n}. Cells with {binder} {n}\n")
        for k in range(6):
            parts.append(
                f"The {binder} binder lowered the cell resistance by {n}{k} % in run {k}. "
                f"We measured the cell resistance of {n + k + 3} cells with the {binder} binder, "
                f"and the spread between the cells stayed below {k + 1} % for all of run {n}{k}. "
                f"The cells in batch {n}{k} were then opened and weighed one by one on the bench.\n"
            )
    parts.append("## References\n\n1. Berg, A. J. Invented Chem. 2020, 1, 1.\n")
    return "\n".join(parts) + after


def _build(tmp_path: Path, text: str, profile: str = "skim") -> BuildResult:
    source = tmp_path / "paper.md"
    source.write_text(text, encoding="utf-8")
    return build_all(source, tmp_path / "out", load_profile(profile, Settings()))


# -- supplementary information ----------------------------------------------------------------

EXTRA = (
    "\n## Supporting Information\n\n### Extra weighing\n\n"
    "The spare cells were kept in a tin box and weighed again after one more year of rest.\n"
)


def test_a_skim_leaves_out_the_supplementary_information_and_says_so(tmp_path: Path) -> None:
    result = _build(tmp_path, _paper(3, after=EXTRA))
    assert "tin box" not in result.artefacts.audio_txt
    [passage] = [p for p in result.script.left_out if p.supplementary]
    assert "tin box" in passage.text
    study = (tmp_path / "out/study.md").read_text(encoding="utf-8")
    assert "tin box" in study.split("supplementary information or an appendix")[1]
    drops = (tmp_path / "out/drop-report.md").read_text(encoding="utf-8")
    assert "Supplementary information and appendices — 1 passage(s)" in drops


def test_a_study_programme_still_reads_it(tmp_path: Path) -> None:
    result = _build(tmp_path, _paper(3, after=EXTRA), "study")
    assert "tin box" in result.artefacts.audio_txt
    assert result.script.left_out == []


def test_the_back_matter_note_does_not_open_the_supplement() -> None:
    """Many papers say "Supporting Information" once before the references, over one line."""
    heading, text = BlockKind.HEADING, BlockKind.PARAGRAPH
    doc = _doc(
        (heading, BlockRole.ETHICS, "Supporting Information"),
        (text, BlockRole.ETHICS, "More weights are online."),
        (heading, BlockRole.CONCLUSION, "Conclusions"),
        (text, BlockRole.CONCLUSION, "The binder held."),
        (heading, BlockRole.REFERENCES, "References"),
        (text, BlockRole.REFERENCES, "Berg, A."),
        (text, BlockRole.REFERENCES, "Supporting Information for wooden batteries"),
        (text, BlockRole.BODY, "The spare cells were kept."),
    )
    assert [b.id for b in supplementary_blocks(doc)] == ["b_6", "b_7"]


def test_an_appendix_ends_where_the_paper_starts_again() -> None:
    heading, text = BlockKind.HEADING, BlockKind.PARAGRAPH
    doc = _doc(
        (heading, BlockRole.APPENDIX, "Appendix A: weights"),
        (text, BlockRole.APPENDIX, "Every weight is here."),
        (heading, BlockRole.CONCLUSION, "Conclusions"),
        (text, BlockRole.CONCLUSION, "Appendix A has the weights."),
    )
    assert [b.id for b in supplementary_blocks(doc)] == ["b_0", "b_1"]


# -- the cap ------------------------------------------------------------------------------------


def test_the_cap_holds_whatever_the_length_of_the_paper() -> None:
    assert budget_seconds(10_000, 0.5, 300, 2400) == 2400
    assert budget_seconds(1_000, 0.5, 300, 2400) == 500
    assert budget_seconds(10_000, 1.4) == 14_000


def test_a_skim_of_a_long_paper_stays_under_the_cap_and_lists_what_it_cut(tmp_path: Path) -> None:
    source = tmp_path / "paper.md"
    source.write_text(_paper(10), encoding="utf-8")
    profile = load_profile("skim", Settings())
    assert profile.duration_cap_seconds == 2400
    short = profile.model_copy(update={"duration_cap_seconds": 400.0})
    script = build_all(source, tmp_path / "out", short).script
    assert script.budget_seconds == 400
    assert script.est_seconds <= 400
    assert script.left_out
    assert not any(p.supplementary for p in script.left_out)


# -- lists of symbols -------------------------------------------------------------------------

SYMBOLS = "R Ω resistance of the cell m g mass of a disc t h time at rest T K temperature w m width"


def test_a_list_of_symbols_is_announced_once_and_printed_in_the_notes(tmp_path: Path) -> None:
    text = _paper(3).replace("## 1.", f"## Nomenclature\n\n{SYMBOLS}\n\nd m depth\n\n## 1.", 1)
    result = _build(tmp_path, text, "study")
    audio = result.artefacts.audio_txt
    assert audio.count("There is a table of symbols here. It is in the written notes.") == 1
    assert "mass of a disc" not in audio
    study = (tmp_path / "out/study.md").read_text(encoding="utf-8")
    assert "mass of a disc" in study and "depth" in study
    assert result.lint.errors == []


def test_the_rows_under_a_table_caption_are_kept_with_it() -> None:
    doc = clean(
        _doc(
            (BlockKind.CAPTION, BlockRole.BODY, "Table 1: Parameters of the cell."),
            (BlockKind.PARAGRAPH, BlockRole.BODY, "Disc thickness; width 4.5 mm; 20 mm [3]"),
            (BlockKind.PARAGRAPH, BlockRole.BODY, "mass of the disc with the binder 1.5 g"),
            (BlockKind.PARAGRAPH, BlockRole.BODY, "The discs were weighed on the bench."),
        )
    )
    caption, table, after = doc.blocks
    assert table.kind is BlockKind.TABLE and table.parent_id == caption.id
    assert "1.5 g" in caption.attrs["caption"]["content"]
    assert after.kind is BlockKind.PARAGRAPH


def test_a_recipe_full_of_numbers_is_not_a_table() -> None:
    recipe = "The slurry had 80 wt% wood, 10 wt% starch and 10 wt% ash in 5 mL water at 20 °C."
    doc = gather_tables(_doc((BlockKind.PARAGRAPH, BlockRole.METHODS, recipe)))
    assert doc.blocks[0].kind is BlockKind.PARAGRAPH
    assert not is_row("The discs were weighed on the bench before the cells were built.")


# -- questions ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "sentence",
    [
        "The cell resistance was 3 Ω after a year.",
        "However, the average cell resistance (3 Ω) fell.",
        "We measured the cell resistance of every disc.",
        "The results show that the cell resistance fell at night.",
        "For the cell resistance, the binder made no difference.",
        "A dry binder leads to a lower cell resistance.",
        "The cell resistance doubled at night.",
    ],
)
def test_a_sentence_about_the_subject_may_answer(sentence: str) -> None:
    assert is_about(sentence, re.compile("cell resistance"))


@pytest.mark.parametrize(
    "sentence",
    [
        "The starch lowered the mass and the cell resistance.",
        "While the cell resistance fell, the foil was weighed.",
        "The change in mass as a function of cell resistance is small.",
        "The mass (and the cell resistance) was low.",
        "Regarding the cell resistance, the mass of batch B was 3 g.",
    ],
)
def test_a_sentence_that_only_mentions_it_may_not(sentence: str) -> None:
    assert not is_about(sentence, re.compile("cell resistance"))


def test_no_card_is_answered_by_a_sentence_about_something_else(tmp_path: Path) -> None:
    text = _paper(4).replace(
        "The cells in batch", "The mass was 3 g at a low storage humidity. The cells in batch"
    )
    result = _build(tmp_path, text, "study")
    cards = json.loads((tmp_path / "out/cards.json").read_text(encoding="utf-8"))["cards"]
    assert cards
    assert "storage humidity" in " ".join(c.canonical for c in result.registry.concepts.values())
    assert not any("storage humidity" in card["subject"] for card in cards)


@pytest.mark.parametrize("junk", ["voltage after", "temperature during", "entered no step"])
def test_a_phrase_cut_at_a_preposition_is_not_a_subject(junk: str) -> None:
    text = f"The {junk} the rest was noted in the book."
    doc = _doc(*[(BlockKind.PARAGRAPH, BlockRole.BODY, text)] * 6)
    assert junk not in {c.canonical.lower() for c in extract(doc)}
