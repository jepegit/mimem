"""What six open papers from outside battery research broke, one test each.

They came from neuroscience, astronomy, machine learning, political economy, mathematical ecology
and cloud physics. Most were typeset with LaTeX, one was exported from Google Docs, and they cite,
number and abbreviate in ways the battery papers do not. Every sentence below is invented; the
papers are not quoted.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from mimem.clean import clean
from mimem.clean.artifacts import strip_page_artifacts
from mimem.clean.dehyphenate import dehyphenate
from mimem.clean.sections import assign_sections
from mimem.clean.sentences import sentence_spans
from mimem.config import load_profile
from mimem.ingest import load
from mimem.ingest.pdf import _join_superscripts, _mark_superscript
from mimem.ir import BBox, Block, BlockKind, BlockRole, Document, SourceMeta
from mimem.triage.rules import BOILERPLATE_PATTERNS, reads_as_prose
from mimem.verbalize import verbalize_text

LEFT = 72.0
PROSE = [
    "The tide in the narrow bay turned later than the one at the harbour, and the boats that",
    "waited for it lay side by side until the evening. We counted them from the hill each hour",
    "and wrote the number down in a book that was kept in the hut by the path to the beach.",
]


def _say(text: str) -> str:
    return verbalize_text(text, load_profile("study"))


def _page(path: Path, items: list[tuple[str, str, float]], ticks: int = 0) -> Path:
    """One page of ``(text, font, size)`` blocks, and as many small tick labels in a corner."""
    page = canvas.Canvas(str(path), pagesize=A4)
    y = A4[1] - 80
    for text, font, size in items:
        page.setFont(font, size)
        for line in text.split("\n"):
            page.drawString(LEFT, y, line)
            y -= size * 1.2
        y -= 20
    page.setFont("Helvetica", 5)
    for i in range(ticks):
        page.drawString(LEFT + 60 * (i % 8), 40 + 20 * (i // 8), str(i * 10))
    page.save()
    return path


def _headings(doc: Document) -> list[str]:
    return [" ".join(b.text.split()) for b in doc.blocks if b.kind is BlockKind.HEADING]


def _document(*blocks: Block) -> Document:
    source = SourceMeta(path="p.pdf", format="pdf", sha256="0" * 64)
    return Document(id="d", source=source, blocks=list(blocks))


def _block(i: int, text: str, kind: BlockKind = BlockKind.PARAGRAPH, page: int = 1) -> Block:
    level = 1 if kind is BlockKind.HEADING else None
    return Block(id=f"b_{i}", kind=kind, text=text, order=i, level=level, page=page)


# -- the page ---------------------------------------------------------------------------------


def test_the_body_size_is_that_of_most_text_not_of_most_blocks(tmp_path: Path) -> None:
    body = "\n".join(PROSE)
    items = [(body, "Times-Roman", 11.0), ("Boats came in late.", "Times-Roman", 11.0)]
    doc = load(_page(tmp_path / "p.pdf", items, ticks=40))
    assert _headings(doc) == []


def test_a_plain_line_in_capitals_that_names_a_section_is_a_heading(tmp_path: Path) -> None:
    items = [("\n".join(PROSE), "Times-Roman", 11.0), ("REFERENCES", "Times-Roman", 11.0)]
    assert _headings(load(_page(tmp_path / "p.pdf", items))) == ["REFERENCES"]


@pytest.mark.parametrize(
    "line", ["24. G. D. Berg, H. Dahl, The Quiet Bay", "4 Berg et al., ionic-", "5 Berg et"]
)
def test_a_numbered_line_with_authors_in_it_is_not_a_heading(tmp_path: Path, line: str) -> None:
    items = [("\n".join(PROSE), "Times-Roman", 11.0), (line, "Times-Roman", 11.0)]
    assert _headings(load(_page(tmp_path / "p.pdf", items))) == []


def test_a_numbered_heading_in_plain_type_still_is_one(tmp_path: Path) -> None:
    items = [("\n".join(PROSE), "Times-Roman", 11.0), ("3 Tides and boats", "Times-Roman", 11.0)]
    assert _headings(load(_page(tmp_path / "p.pdf", items))) == ["3 Tides and boats"]


def _span(text: str, *, raised: bool = False, italic: bool = False) -> dict[str, object]:
    return {"text": text, "flags": int(raised) | int(italic) << 1, "size": 7.0 if raised else 10.0}


def test_an_exponent_whose_minus_is_in_another_font_stays_whole() -> None:
    spans = _join_superscripts([_span("10"), _span("\u2212", raised=True), _span("5", raised=True)])
    assert [s["text"] for s in spans] == ["10", "\u22125"]
    assert _mark_superscript("\u22125", spans[1], "10", spans[0]) == "^\u22125"


@pytest.mark.parametrize("before", ["r", "πr", "2 r"])
def test_the_square_of_an_italic_variable_is_kept(before: str) -> None:
    marked = _mark_superscript("2", _span("2", raised=True), before, _span(before, italic=True))
    assert marked == "^2 "


def test_a_mark_after_upright_text_is_not_a_power() -> None:
    assert "^" not in _mark_superscript("2", _span("2", raised=True), "plan b", _span("plan b"))


def test_zero_width_characters_are_dropped(tmp_path: Path) -> None:
    doc = _document(_block(0, "\u200bThe tide turned\u200b late.\ufeff"))
    assert clean(doc).blocks[0].text == "The tide turned late."


def test_a_running_head_is_found_whatever_its_page_number() -> None:
    blocks = []
    for page in range(8, 14):
        head = _block(2 * page, f"Tides in a narrow bay {page}", page=page)
        head.bbox = BBox(x0=72, y0=40, x1=300, y1=52)
        text = _block(2 * page + 1, " ".join(PROSE), page=page)
        # A page of its own words, so that only the heads repeat.
        text.text = f"{text.text} {'x' * page}."
        text.bbox = BBox(x0=72, y0=100, x1=500, y1=780)
        blocks += [head, text]
    # Two heads by signature, "...bay" and "...bay10", were on too few pages each.
    doc = strip_page_artifacts(_document(*blocks))
    assert {b.kind for b in doc.blocks[::2]} == {BlockKind.PAGE_ARTIFACT}


# -- the reference list -----------------------------------------------------------------------


def test_a_short_entry_does_not_end_the_reference_list() -> None:
    doc = assign_sections(
        _document(
            _block(0, "1. Introduction", BlockKind.HEADING),
            _block(1, " ".join(PROSE)),
            _block(2, "References", BlockKind.HEADING),
            _block(3, "1. A. Berg, The Quiet Bay (2015)."),
            _block(4, "2. Harbour Collaborators, Global tides", BlockKind.HEADING),
            _block(5, "3. C. Dahl, On Boats (2016)."),
        )
    )
    assert {b.role for b in doc.blocks[2:]} == {BlockRole.REFERENCES}


def test_the_references_of_the_supporting_information_are_references() -> None:
    doc = assign_sections(
        _document(
            _block(0, "1. Introduction", BlockKind.HEADING),
            _block(1, " ".join(PROSE)),
            _block(2, "References", BlockKind.HEADING),
            _block(3, "Supporting Information", BlockKind.HEADING),
            _block(4, "SUPPORTING INFORMATION REFERENCES", BlockKind.HEADING),
            _block(5, "A. Berg, The Quiet Bay (2015)."),
        )
    )
    assert doc.blocks[3].role is BlockRole.APPENDIX
    assert doc.blocks[5].role is BlockRole.REFERENCES


# -- words and sentences ----------------------------------------------------------------------


def test_the_paper_decides_whether_a_broken_word_has_a_hyphen() -> None:
    doc = _document(
        _block(0, "It is an institutional rule and the large-drop case is rare here."),
        _block(1, "Every in-\nstitutional rule and each large-\ndrop case was read."),
    )
    text = " ".join(dehyphenate(doc).blocks[1].text.split())
    assert text == "Every institutional rule and each large-drop case was read."


def test_a_minus_before_a_symbol_is_not_a_hyphen() -> None:
    doc = dehyphenate(_document(_block(0, "on (\u2212∞, 0) the Li\u2212S cell gave 3 cm\u22122")))
    assert doc.blocks[0].text == "on (\u2212∞, 0) the Li-S cell gave 3 cm-2"


def test_a_sentence_does_not_end_after_fig() -> None:
    text = "It closes the cap (Fig. 1(b)), which is flat. The rest is open."
    assert [text[a:b].strip() for a, b in sentence_spans(text)] == [
        "It closes the cap (Fig. 1(b)), which is flat.",
        "The rest is open.",
    ]


# -- what is left out -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        "MSC 2020: 34C25, 92D25",
        "JEL codes: D72, O33",
        "A Journal of Tides\nTypeset using LATEX default style in AASTeX9.1",
    ],
)
def test_a_line_for_the_printer_or_the_librarian_is_boilerplate(line: str) -> None:
    assert any(pattern.search(line) for _, pattern in BOILERPLATE_PATTERNS)


def test_an_axis_is_not_prose() -> None:
    assert not reads_as_prose("0 30 60 90 120 150 Angle of the boat")
    assert reads_as_prose("We counted 30 boats, 12 rafts and 4 ships.")


# -- how it is said ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("written", "spoken"),
    [
        ("Tides turn late [Berg et al., 2024].", "Tides turn late."),
        ("Tides turn late (D. J. Berg et al. 2015b,c).", "Tides turn late."),
        ("Berg et al. (2015b, c) saw it.", "Berg and colleagues saw it."),
        ("It holds (a known result, cf. [12]).", "It holds, a known result."),
        ("Sections 3 and 4 prove it.", "Other parts of the paper prove it."),
        ("The boats were counted twice (Appendix C.3).", "The boats were counted twice."),
        ("See C.3 for the rest.", "See C three for the rest."),
    ],
)
def test_pointers_are_said_or_dropped_whole(written: str, spoken: str) -> None:
    assert _say(written) == spoken


@pytest.mark.parametrize(
    ("written", "spoken"),
    [
        ("39/45 trials", "thirty nine over forty five trials"),
        ("a period of T/2", "a period of T over two"),
        ("a gap of 3 arcsec", "a gap of three arcseconds"),
        (
            "a layer of 893 Ωcm2",
            "a layer of eight hundred and ninety three ohms square centimetres",
        ),
        ("the area πr^2 is", "the area pi r squared is"),
        ("x \u2209 A \u222a B", "x not in A union B"),
    ],
)
def test_the_notation_of_other_fields_is_said(written: str, spoken: str) -> None:
    assert _say(written) == spoken


def test_proportions_and_years_are_not_fractions() -> None:
    assert "over" not in _say("a 50/50 split in 2013/14")


def test_a_version_number_is_not_a_citation_mark() -> None:
    spoken = _say("We ran Tidemodel3.8-27B on it, then the small one.")
    assert re.search(r"three point eight", spoken)


def test_the_index_of_a_variable_is_not_a_citation_mark() -> None:
    assert _say("Here x1 = 2 x2, y1 = y2 and z1 = z2.").count("two") >= 3
