"""Gather the rows of symbol lists and tables that a PDF gives as loose paragraphs.

A PDF has no tables, only text in places. A page of symbols or parameters arrives as a caption and
a few paragraphs of names, numbers and units, and those were handled in the two worst ways. Rows
with too few ordinary words were dropped, so "it's in the written notes" was untrue. Rows with
enough of them passed for prose, and one list of model parameters was read aloud for four and a
half minutes.

So the rows become one table block. What follows is already there: the caption speaks for it, or
one sentence does, and ``study.md`` prints the rows (rules COH-04, COH-05).
"""

from __future__ import annotations

import re

from mimem.clean.figures import LABEL_RE
from mimem.ir import Block, BlockKind, Document
from mimem.ir.models import BBox
from mimem.verbalize.units import is_unit

_STAGE = "clean"

#: The headings authors put over a list of symbols.
SYMBOL_LIST_HEADING = re.compile(
    r"^\s*(?:\d+(?:\.\d+)*\.?\s*)?(?:"
    r"nomenclature|glossary|notations?|abbreviations?(?:\s+and\s+\w+)?|acronyms?"
    r"|(?:list|table)\s+of\s+(?:symbols|abbreviations|acronyms|variables|parameters)\b.*"
    r"|symbols(?:\s+(?:and|used)\b.*)?"
    r")\s*:?\s*$",
    re.I,
)

#: The top row of such a list: "Symbol Unit Description".
_COLUMN = r"(?:symbols?|units?|description|meaning|definition|parameters?|quantity|values?|source|abbreviation|acronym)"
_HEADER_ROW = re.compile(rf"^\s*{_COLUMN}(?:\s*[,/|]?\s+{_COLUMN})+\b", re.I)

#: A sentence that ends inside or at the end of the text. "[3] 2.5 m; 40 mm" has none.
_SENTENCE = re.compile(r"[a-z)\]%]{2}[.!?](?:\s+[A-Z]|\s*$)")

#: A row is mostly names, or mostly numbers and units.
MAX_ROW_FUNCTION_SHARE = 0.2
MIN_QUANTITY_SHARE = 0.3

#: More words than this to a full stop, on average, is not prose.
MAX_SENTENCE_WORDS = 100

_LOOSE_KINDS = frozenset({BlockKind.PARAGRAPH, BlockKind.LIST_ITEM, BlockKind.UNKNOWN})


def gather_tables(doc: Document) -> Document:
    """Turn each run of table rows into one table block."""
    out: list[Block] = []
    gathered = 0
    blocks = doc.blocks
    i = 0
    while i < len(blocks):
        block = blocks[i]
        opener = _opener(out)
        rows: list[Block] = []
        following = i
        if opener is not None or (block.kind in _LOOSE_KINDS and _HEADER_ROW.match(block.text)):
            rows, following = _run(blocks, i)
        if rows:
            out.append(_table(rows, symbols=opener == "symbols"))
            # A page number between two rows is kept, after the table.
            out.extend(b for b in blocks[i:following] if b.kind is BlockKind.PAGE_ARTIFACT)
            gathered += 1
            i = following
            continue
        out.append(block)
        i += 1
    if gathered:
        doc.blocks = out
        doc.renumber()
        doc.note(_STAGE, f"gathered the rows of {gathered} tables and symbol lists", stage="clean")
    return doc


def _opener(before: list[Block]) -> str | None:
    """What announces the blocks that come next: a table's caption, a symbol heading, nothing."""
    previous = next((b for b in reversed(before) if b.kind is not BlockKind.PAGE_ARTIFACT), None)
    if previous is None:
        return None
    if previous.kind is BlockKind.HEADING and SYMBOL_LIST_HEADING.match(previous.text):
        return "symbols"
    label = LABEL_RE.match(previous.text) if previous.kind is BlockKind.CAPTION else None
    return "table" if label and label.group("label").lower() == "table" else None


def _run(blocks: list[Block], start: int) -> tuple[list[Block], int]:
    """The rows from ``start`` on, and the index after the last of them."""
    rows: list[Block] = []
    end = start
    for index in range(start, len(blocks)):
        block = blocks[index]
        if block.kind is BlockKind.PAGE_ARTIFACT and rows:
            continue
        if block.kind not in _LOOSE_KINDS or not is_row(block.text):
            break
        rows.append(block)
        end = index + 1
    return rows, end


def is_row(text: str) -> bool:
    """Is this rows of a table, given that a caption, a heading or a header row promised one?

    The promise is what makes it safe. A list of what an electrode is made of has as many numbers
    and as few ordinary words as a table has, and it is prose.
    """
    # Here because triage imports from this package.
    from mimem.triage.rules import MIN_NOT_PROSE_WORDS, function_share, reads_as_prose

    if _HEADER_ROW.match(text):
        return True
    if len(text.split()) >= MIN_NOT_PROSE_WORDS and not reads_as_prose(text):
        return True
    names_or_numbers = (
        function_share(text) < MAX_ROW_FUNCTION_SHARE or quantity_share(text) >= MIN_QUANTITY_SHARE
    )
    return names_or_numbers and (
        not _SENTENCE.search(text)
        # A long run of rows has an abbreviation with a stop in it somewhere.
        or len(text.split()) > MAX_SENTENCE_WORDS * len(_SENTENCE.findall(text))
    )


def quantity_share(text: str) -> float:
    """How much of a text is numbers, units and single symbols."""
    words = [w.strip(".,;:()[]") for w in text.split()]
    found = sum(
        not w or any(c.isdigit() for c in w) or is_unit(w) or (len(w) == 1 and w not in "aAI")
        for w in words
    )
    return found / max(len(words), 1)


def _table(rows: list[Block], *, symbols: bool) -> Block:
    first = rows[0]
    boxes = [r.bbox for r in rows if r.bbox is not None and r.page == first.page]
    return first.model_copy(
        update={
            "kind": BlockKind.TABLE,
            "text": "\n".join(row.text.strip() for row in rows),
            "bbox": _around(boxes) if boxes else None,
            "attrs": {
                **first.attrs,
                "gathered_from": [row.id for row in rows],
                **({"listing": "symbols"} if symbols else {}),
            },
        }
    )


def _around(boxes: list[BBox]) -> BBox:
    return BBox(
        x0=min(b.x0 for b in boxes),
        y0=min(b.y0 for b in boxes),
        x1=max(b.x1 for b in boxes),
        y1=max(b.y1 for b in boxes),
    )
