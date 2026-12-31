"""What five open battery papers from arXiv broke, one test each.

Most of them were preprints from a word processor, not typeset journal pages: double-spaced, with
one block per line, a template's title in the metadata and the reference numbers set as
superscripts. No other paper mimem had been tried on looked like that. Every sentence below is
invented; the papers are not quoted.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

import pytest
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from mimem.clean import clean
from mimem.clean.headings import demote_repeated_labels, split_run_in_headings
from mimem.clean.sentences import sentence_spans
from mimem.config import load_profile
from mimem.ingest import load
from mimem.ir import Block, BlockKind, BlockRole, Document, SourceMeta
from mimem.ir.script import CARD_EDITION
from mimem.pipeline import build_all
from mimem.plan.support import is_fragment
from mimem.triage.rules import reads_as_prose
from mimem.verbalize import verbalize_text

BODY = 12.0
LEFT = 72.0

#: One paragraph as it is broken on the page: one line opens with an acronym, one with a quantity.
INTRO_LINES = [
    "Silicon anodes swell when they take up lithium and the crust on them cracks. The cells",
    "with a dry binder lasted longer than the ones that were made with the more usual kind of",
    "PVDF binder and the wet ones failed first in every batch that we opened. We stirred it with",
    "12 wt% binder and let it rest at night before the foil was coated by hand on the old bench",
    "and dried. The discs were weighed one by one.",
]
INTRO = " ".join(INTRO_LINES)

#: A line is a list of (text, font, size, rise) runs.
Line = list[tuple[str, str, float, float]]


def _plain(text: str, size: float = BODY, font: str = "Times-Roman") -> Line:
    return [(text, font, size, 0.0)]


def _manuscript(
    path: Path, lines: Iterable[Line], *, title: str = "", author: str = "", gap: float = 26
) -> Path:
    """One page, one block per line: the shape of a double-spaced manuscript."""
    page = canvas.Canvas(str(path), pagesize=A4)
    page.setTitle(title)
    page.setAuthor(author)
    y = A4[1] - 80
    for line in lines:
        text = page.beginText(LEFT, y)
        for words, font, size, rise in line:
            text.setFont(font, size)
            text.setRise(rise)
            text.textOut(words)
        page.drawText(text)
        y -= gap
    page.save()
    return path


PARAGRAPH = [_plain(line) for line in INTRO_LINES]


def _headings(doc: Document) -> list[str]:
    return [b.text for b in doc.blocks if b.kind is BlockKind.HEADING]


def _paragraph(text: str, i: int = 0, kind: BlockKind = BlockKind.PARAGRAPH) -> Block:
    level = 1 if kind is BlockKind.HEADING else None
    return Block(id=f"b_{i}", kind=kind, text=text, order=i, level=level)


def _document(*blocks: Block) -> Document:
    return Document(id="d_1", source=SourceMeta(format="md"), blocks=list(blocks))


# -- a manuscript with one block per line -------------------------------------------------------


@pytest.fixture(scope="module")
def manuscript(tmp_path_factory: pytest.TempPathFactory) -> Document:
    path = _manuscript(
        tmp_path_factory.mktemp("manuscript") / "paper.pdf",
        [
            _plain("Dry binders for silicon anodes", 18, "Times-Bold"),
            _plain("Anna Berg and Ola Lund", BODY),
            _plain("1. Introduction", BODY, "Times-Bold"),
            *PARAGRAPH,
        ],
        title="Microsoft Word - draft_v7_final",
        author="aberg",
    )
    return clean(load(path))


def test_a_paragraph_with_one_block_per_line_is_one_paragraph(manuscript: Document) -> None:
    """A line that opened with an acronym or a number started a new paragraph, and the halves
    became quiz answers."""
    whole = [b.text for b in manuscript.blocks if b.text.startswith("Silicon anodes swell")]
    assert whole == [INTRO]


def test_a_quantity_at_the_start_of_a_line_is_not_a_heading(manuscript: Document) -> None:
    assert [h for h in _headings(manuscript) if "wt%" in h] == []
    assert any("Introduction" in h for h in _headings(manuscript))


def test_a_title_the_paper_does_not_print_is_ignored(manuscript: Document) -> None:
    assert manuscript.source.title == "Dry binders for silicon anodes"
    assert manuscript.source.authors == []


def test_a_short_last_line_still_ends_its_paragraph(tmp_path: Path) -> None:
    lines = [*PARAGRAPH, _plain("Sample B, not opened"), *PARAGRAPH]
    doc = clean(load(_manuscript(tmp_path / "p.pdf", lines)))
    assert sum(b.text.startswith("Silicon anodes swell") for b in doc.blocks) == 2


def test_a_title_on_several_lines_is_one_title(tmp_path: Path) -> None:
    title = [
        "Dry binders for silicon anodes that",
        "are cycled in the cold and stored",
        "for a year",
    ]
    lines = [_plain(line, 18, "Times-Bold") for line in title]
    doc = clean(load(_manuscript(tmp_path / "p.pdf", [*lines, *PARAGRAPH], gap=44)))
    assert doc.source.title == " ".join(title)


def test_the_arxiv_stamp_is_not_the_title(tmp_path: Path) -> None:
    lines = [
        _plain("arXiv:2601.00000v1 [cond-mat.mtrl-sci] 1 Jan 2026", 20),
        _plain("Dry binders for silicon anodes", 16, "Times-Bold"),
        *PARAGRAPH,
    ]
    doc = clean(load(_manuscript(tmp_path / "p.pdf", lines)))
    assert doc.source.title == "Dry binders for silicon anodes"


def test_small_bold_labels_in_a_figure_are_not_headings(tmp_path: Path) -> None:
    lines = [*PARAGRAPH, _plain("Pore width (nm)", 7, "Times-Bold"), *PARAGRAPH]
    assert _headings(load(_manuscript(tmp_path / "p.pdf", lines))) == []


def test_a_superscript_reference_after_a_stop_is_not_a_decimal(tmp_path: Path) -> None:
    """ "60%.19" was read as a number, because the font was all that told them apart."""
    marked: Line = [
        ("The cells kept 60%.", "Times-Roman", BODY, 0.0),
        ("19", "Times-Roman", 7, 5.0),
        (" The rest had failed by then.", "Times-Roman", BODY, 0.0),
    ]
    doc = clean(load(_manuscript(tmp_path / "p.pdf", [*PARAGRAPH, marked])))
    text = next(b.text for b in doc.blocks if "kept 60%" in b.text)
    assert "60%.¹⁹ The rest" in text
    spoken = verbalize_text(text, load_profile("study"))
    assert "sixty percent. The rest" in spoken and "nineteen" not in spoken


# -- cleaning -----------------------------------------------------------------------------------


def test_a_reference_marker_stays_with_the_sentence_it_follows() -> None:
    text = "The foil was dried overnight.⁴⁴ It was then cut into small discs."
    assert [text[a:b] for a, b in sentence_spans(text)] == [
        "The foil was dried overnight.⁴⁴",
        "It was then cut into small discs.",
    ]


def test_a_heading_on_the_line_of_its_paragraph_is_split_off() -> None:
    line = "3.2. Slurry mixing. Every batch was stirred for an hour before use."
    doc = split_run_in_headings(_document(_paragraph(line, kind=BlockKind.HEADING)))
    assert [(b.kind, b.text) for b in doc.blocks] == [
        (BlockKind.HEADING, "3.2. Slurry mixing."),
        (BlockKind.PARAGRAPH, "Every batch was stirred for an hour before use."),
    ]


def test_a_table_header_repeated_on_every_page_is_not_a_heading() -> None:
    names = ["Binder", "Results", "Binder", "Results", "Binder", "Results", "Outlook"]
    blocks = [_paragraph(name, i, BlockKind.HEADING) for i, name in enumerate(names)]
    doc = demote_repeated_labels(_document(*blocks))
    assert _headings(doc) == ["Results", "Results", "Results", "Outlook"]


def test_a_reference_list_that_starts_on_its_heading_line_is_references() -> None:
    doc = clean(
        _document(
            _paragraph("Methods", 0, BlockKind.HEADING),
            _paragraph("The discs were weighed on a balance before the cells were built.", 1),
            _paragraph("REFERENCES (1) Berg, A.; Lund, O. J. Invented Chem. 2020, 1, 1.", 2),
            _paragraph("(2) Lund, O.; Berg, A. J. Invented Chem. 2021, 2, 9.", 3),
        )
    )
    assert [b.role for b in doc.blocks[-2:]] == [BlockRole.REFERENCES] * 2


def test_the_rows_of_a_table_are_not_prose() -> None:
    rows = "Cell Mass (g) Width a (mm) " + " ".join(f"B{i} {i}.25 {i}.75" for i in range(1, 30))
    assert not reads_as_prose(rows)
    assert not reads_as_prose(rows + " Table 9. The mass of each of the cells in the batch.")
    assert reads_as_prose(INTRO)
    assert reads_as_prose("The cells failed.")


# -- the quiz -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "piece",
    [
        "(c) for the coated and the bare foil of the second batch",
        "foil was then dried and cut into discs by hand.",
        "The discs were dried at night, with an",
    ],
)
def test_half_a_sentence_is_never_an_answer(piece: str) -> None:
    assert is_fragment(piece)


@pytest.mark.parametrize("sentence", ["pH was held at seven.", "The discs were dried at night."])
def test_a_whole_sentence_may_be_an_answer(sentence: str) -> None:
    assert not is_fragment(sentence)


def test_every_card_says_which_round_of_improvements_it_had(
    tmp_path: Path, paper_pdf: Path
) -> None:
    result = build_all(paper_pdf, tmp_path / "out", load_profile("skim"))
    assert result.script.cards
    assert {card.edition for card in result.script.cards} == {CARD_EDITION}


def test_naming_folded_sections_keeps_a_segment_within_bounds(
    tmp_path: Path, paper_pdf: Path
) -> None:
    """The names go in after segments are sized, and took the fixture's skim to 102 seconds."""
    profile = load_profile("skim")
    result = build_all(paper_pdf, tmp_path / "out", profile)
    seconds = [s.est_seconds for section in result.script.sections for s in section.segments]
    assert max(seconds) <= profile.segments.hard_max
    assert result.lint.errors == []


# -- how things are said ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("written", "spoken"),
    [
        ("cycled at C/3 and 1C", "cycled at C over three and one C"),
        ("the (003) peak moved", "the zero zero three peak moved"),
        ("in batch 7 as well as", "in batch seven as well as"),
        ("a film of 9.1 mΩat rest", "a film of nine point one milliohms at rest"),
        ("it held 0.35 A h", "it held zero point three five amp hours"),
        ("20 mmol g\u20131", "twenty millimoles per gram"),
        ("5 mM of salt", "five millimolar of salt"),
        ("p < 10⁻⁸", "p less than ten to the power minus eight"),
        ("p < 10^-8", "p less than ten to the power minus eight"),
        ("a C=O group", "a C double bond O group"),
        ("cells 1…10", "cells one to ten"),
        ("6.2 kg vs. only 1.5 kg", "six point two kilograms versus only one point five kilograms"),
    ],
)
def test_notation_is_said_as_a_person_would(written: str, spoken: str) -> None:
    assert verbalize_text(written, load_profile("study")) == spoken


@pytest.mark.parametrize("written", ["R/3 of the group (120) stayed", "at 100 K", "10^12 cells"])
def test_what_only_looks_like_that_notation_is_left_alone(written: str) -> None:
    spoken = verbalize_text(written, load_profile("study"))
    assert "C over" not in spoken and "one two zero" not in spoken and "ten twelve" not in spoken
