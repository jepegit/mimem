"""Rejoin paragraphs that the page split.

A paragraph interrupted by a column break, a page break or a floating figure arrives as two or
more blocks. Left alone, the seam becomes a sentence boundary that was never there -- and in
audio, a full stop in the middle of a clause is audible and confusing.

Merging is conservative: it happens only where the text itself says it was interrupted (no
terminal punctuation before, and either a lowercase continuation after or a last line that runs to
the right margin), and the merged block keeps a record of what it was made from.
"""

from __future__ import annotations

import re

from mimem.ir import Block, BlockKind, DiagnosticLevel, Document, block_id

MERGEABLE = frozenset({BlockKind.PARAGRAPH})

#: Blocks that may sit *between* two halves of one paragraph without ending it.
#:
#: This is the whole reason the module exists and it was the one thing it did not do. A page
#: break puts a running head and a folio between the two halves, so they are never adjacent, so
#: they were never merged -- and the seam became a sentence boundary that was never there. On a
#: ninety-eight page review that left thirty-one beats opening mid-clause: "voltage and
#: temperature signals, achieving eight to thirteen minutes advanced warning", spoken as if it
#: were a sentence.
#:
#: A textless figure is here for the same reason and is named in the docstring above: artwork
#: floating in the middle of a column interrupts the text around it without ending it.
TRANSPARENT = frozenset({BlockKind.PAGE_ARTIFACT, BlockKind.FIGURE})


def _transparent(block: Block) -> bool:
    return block.kind in TRANSPARENT and not (block.kind is BlockKind.FIGURE and block.text.strip())


#: Something that plausibly ends a paragraph. A lone reference marker or a hyphen does not.
#: One reference marker may follow the stop: "of the pellet.⁸", or ".8" where the font flag
#: was missing.
_TERMINAL = re.compile(
    r"(?:[.!?:;]['\")\]]?|(?<=[A-Za-z)%])[.!?][\d⁰¹²³⁴⁵⁶⁷⁸⁹][\d⁰¹²³⁴⁵⁶⁷⁸⁹,–-]*)\s*$"
)
_ENDS_OPEN = re.compile(r"[-,(\[]\s*$")
_STARTS_LOWER = re.compile(r"^\s*[a-z(\[]")
_ABBREV_END = re.compile(r"\b(?:e\.g|i\.e|cf|vs|et al|Fig|Eq|Ref|approx|ca)\.\s*$", re.IGNORECASE)


#: How far short of the right margin a full line may stop, as a fraction of the line's width.
#: Ragged-right text leaves room for the long word that did not fit.
MARGIN_SLACK = 0.12

#: Type sizes closer than this, in points, are one size.
SAME_SIZE = 0.6

#: A list item or a label starts something new however full the line above it is.
_STARTS_NEW = re.compile(
    r"^\s*(?:[-•·▪]\s|\(?\d{1,2}[.)]\s|(?:key\s*words?|abstract|corresponding author)\b)", re.I
)


def _margins(blocks: list[Block]) -> dict[tuple[int | None, int | None], float]:
    """The right edge of the text in each column of each page."""
    margins: dict[tuple[int | None, int | None], float] = {}
    for block in blocks:
        if block.kind in MERGEABLE and block.bbox is not None and len(block.text.split()) >= 6:
            key = (block.page, block.column)
            margins[key] = max(margins.get(key, 0.0), block.bbox.x1)
    return margins


def _runs_on(prev: Block, nxt: Block, margins: dict[tuple[int | None, int | None], float]) -> bool:
    """Was the line above still going when it ran out of page?

    A lowercase start is the easy evidence, and it is missing whenever the next line opens with an
    acronym, a formula or a number. A double-spaced manuscript has one block per line, so there it
    left "lasted longer than the ones with a" and "PVDF binder" as two paragraphs, over a
    hundred times in one paper, and the halves became the answers to the quiz questions.

    So ask the page. The last line of a paragraph rarely reaches the margin, and one that reaches
    it without a full stop has not ended.
    """
    right_edge = prev.attrs.get("last_line_right")
    margin = margins.get((prev.attrs.get("last_line_page", prev.page), prev.column))
    if right_edge is None or margin is None or prev.bbox is None:
        return False
    if margin - float(right_edge) > MARGIN_SLACK * (margin - prev.bbox.x0):
        return False
    sizes = [float(b.attrs.get("font_size") or 0.0) for b in (prev, nxt)]
    if abs(sizes[0] - sizes[1]) > SAME_SIZE or _STARTS_NEW.match(nxt.text):
        return False
    # Prose only: a full line of a table or of an address has no stop either.
    tail = prev.text.split()[-12:]
    return len(tail) >= 6 and sum(w[:1].islower() for w in tail) >= 0.4 * len(tail)


def _continues(
    prev: Block, nxt: Block, margins: dict[tuple[int | None, int | None], float]
) -> bool:
    if prev.kind not in MERGEABLE or nxt.kind not in MERGEABLE:
        return False
    left, right = prev.text.rstrip(), nxt.text.lstrip()
    if not left or not right:
        return False
    if _ENDS_OPEN.search(left):
        return True
    if _ABBREV_END.search(left):
        return True  # "... e.g." never ends a paragraph
    if _TERMINAL.search(left):
        return False
    return bool(_STARTS_LOWER.match(right)) or _runs_on(prev, nxt, margins)


def _last_mergeable(blocks: list[Block]) -> Block | None:
    """The most recent block a paragraph could continue from, looking past page furniture."""
    for block in reversed(blocks):
        if _transparent(block):
            continue
        return block
    return None


def merge_continuations(doc: Document) -> Document:
    """Merge paragraph blocks that are really one paragraph, across the page furniture between."""
    merged_blocks: list[Block] = []
    merges = 0
    margins = _margins(doc.blocks)

    for block in doc.blocks:
        prev = _last_mergeable(merged_blocks)
        if prev is not None and _continues(prev, block, margins):
            sources = list(prev.attrs.get("merged_from") or [prev.id])
            sources.append(block.id)
            joiner = "" if prev.text.rstrip().endswith("-") else " "
            prev.text = f"{prev.text.rstrip()}{joiner}{block.text.lstrip()}"
            prev.attrs["merged_from"] = sources
            prev.attrs["last_line_right"] = block.attrs.get("last_line_right")
            prev.attrs["last_line_page"] = block.page
            # The ID is content-derived, so it has to follow the content.
            prev.id = block_id(prev.kind.value, prev.page, prev.order, prev.text)
            if block.page is not None and block.page != prev.page:
                prev.attrs["spans_pages"] = True
            merges += 1
            continue
        merged_blocks.append(block)

    doc.blocks = merged_blocks
    doc.renumber()
    if merges:
        doc.note(
            "merged_paragraphs",
            f"rejoined {merges} paragraph fragments split by column or page breaks",
            stage="clean",
            level=DiagnosticLevel.INFO,
        )
    return doc
