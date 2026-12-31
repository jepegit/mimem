"""Running heads, folios and other page furniture.

These are the purest case of rule COH-01: text that exists for the printed page and carries no
information for a listener. "J. Power Sources 512 (2021) 230512" narrated forty times is the
kind of thing that makes people give up on audio.

Detection is by repetition and position rather than by pattern matching, so it works for
journals we have never seen.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict

from mimem.ir import BlockKind, DiagnosticLevel, Document

#: How far from the top/bottom edge of the page's text area a block must sit to be furniture.
EDGE_BAND = 0.12

#: A candidate must repeat on at least this many pages, and on this fraction of them. Two pages
#: is the floor: a short paper still has a running head, and one repetition is enough evidence
#: when the block also sits in the edge band.
MIN_REPEATS = 2
MIN_FRACTION = 0.30

_DIGITS = re.compile(r"\d+")
_WS = re.compile(r"\s+")

#: A page label: one character, alone. ACS articles awaiting an issue number are paginated
#: A, B, C..., and the footer carries that letter beside the citation line -- so every page had a
#: different signature, none of them repeated, and a seven-page paper narrated its footer seven
#: times. Because the footer sits between two halves of a column, it did so *inside* a sentence:
#: "the yolk-shell structure is much higher dx.doi.org Nano Lett."
#:
#: Matched both as its own line and at either end of one, because :func:`dehyphenate` runs first
#: and may already have joined the label onto the line below it.
#:
#: A page number is a label too, however many digits it has. "A Paper About Tides 9" lost its
#: number and "A Paper About Tides 11" kept it, so a head on every other page was two heads, neither
#: of them common enough, and both were narrated as sections.
_PAGE_LABEL_LINE = re.compile(r"^\s*(?:[A-Za-z]|\d{1,4})\s*$")
_EDGE_LABEL = re.compile(r"^(?:[A-Za-z]|\d{1,4})(?=\s)\s*|\s+(?:[A-Za-z]|\d{1,4})$")

#: A repeated signature has to be at least this long before another block is called furniture
#: for containing it. Short enough to be a coincidence is short enough to be prose.
MIN_CONTAINED = 24

#: A block that repeats on this fraction of the pages is furniture *wherever* it sits.
#:
#: Position is the usual evidence and the right evidence for a running head, but it is not the
#: only kind. ACS stamps "Downloaded by UNIV OF TEXAS AT AUSTIN on August 27, 2015 |
#: http://pubs.acs.org" down the side of the page, rotated, vertically centred -- as far from
#: the top and bottom as a block can get -- on all twelve pages of one corpus paper, and it was
#: narrated as prose because the edge band never looked there.
#:
#: Set high, and with a floor of three pages, because this is repetition standing on its own
#: without position to corroborate it. Two pages that happen to end on the same sentence are a
#: coincidence; nine pages out of ten carrying the same eighty characters are a stamp.
EVERYWHERE_FRACTION = 0.9
MIN_EVERYWHERE_REPEATS = 3


def _signature(text: str) -> str:
    """Normalise away the parts that change from page to page (the page number, mostly).

    Whitespace goes entirely rather than being collapsed, because the same footer is extracted
    as "| Nano Lett." on one page and "|Nano Lett." on the next, and a signature that cannot
    survive that is not a signature.
    """
    lines = [line for line in text.strip().splitlines() if not _PAGE_LABEL_LINE.match(line)]
    joined = _EDGE_LABEL.sub("", " ".join(lines).strip())
    return _WS.sub("", _DIGITS.sub("#", joined.lower()))[:120]


def strip_page_artifacts(doc: Document) -> Document:
    """Mark repeated header/footer blocks as :attr:`BlockKind.PAGE_ARTIFACT`."""
    pages = {b.page for b in doc.blocks if b.page is not None}
    if len(pages) < 2:
        return doc

    bounds: dict[int, tuple[float, float]] = {}
    for page in pages:
        ys = [b.bbox for b in doc.blocks if b.page == page and b.bbox is not None]
        if ys:
            bounds[page] = (min(b.y0 for b in ys), max(b.y1 for b in ys))

    candidates: dict[str, set[int]] = defaultdict(set)
    edge_blocks: dict[str, list[str]] = defaultdict(list)
    anywhere: dict[str, set[int]] = defaultdict(set)
    anywhere_blocks: dict[str, list[str]] = defaultdict(list)
    for block in doc.blocks:
        if block.page is None or block.bbox is None or not block.text.strip():
            continue
        if block.kind in {BlockKind.FIGURE, BlockKind.TABLE}:
            continue
        if len(block.text) > 200:
            continue
        sig = _signature(block.text)
        anywhere[sig].add(block.page)
        anywhere_blocks[sig].append(block.id)

        top, bottom = bounds.get(block.page, (0.0, 0.0))
        height = max(bottom - top, 1.0)
        rel_top = (block.bbox.y0 - top) / height
        rel_bottom = (bottom - block.bbox.y1) / height
        if min(rel_top, rel_bottom) > EDGE_BAND:
            continue
        candidates[sig].add(block.page)
        edge_blocks[sig].append(block.id)

    threshold = max(MIN_REPEATS, math.ceil(MIN_FRACTION * len(pages)))
    marked = 0
    repeated = {sig for sig, seen in candidates.items() if len(seen) >= threshold}

    first_page = min(pages)

    def mark(block_id: str, reason: str) -> bool:
        block = doc.block(block_id)
        if block.kind is BlockKind.PAGE_ARTIFACT:
            return False
        if block.page == first_page and float(block.attrs.get("bold_ratio") or 0.0) > 0.6:
            # A running head is often the title, or the start of it. The title itself is bold on
            # page one, and marking it left the paper without a name.
            return False
        block.kind = BlockKind.PAGE_ARTIFACT
        block.attrs["artifact_reason"] = reason
        return True

    for sig in repeated:
        for block_id in edge_blocks[sig]:
            marked += mark(block_id, f"repeats on {len(candidates[sig])} pages")

    # Repetition without position: a stamp down the side of the page, or anywhere else a block
    # can sit and still be on every page of the document.
    everywhere = max(MIN_EVERYWHERE_REPEATS, math.ceil(EVERYWHERE_FRACTION * len(pages)))
    for sig, seen in anywhere.items():
        if len(seen) < everywhere:
            continue
        for block_id in anywhere_blocks[sig]:
            marked += mark(block_id, f"repeats on {len(seen)} of {len(pages)} pages")

    # The first page's footer is the running footer with something else stuck to it -- the
    # copyright line, or the received-and-revised dates. It is the same furniture and it is read
    # out in the same place, but it appears once, so repetition alone never reaches it.
    long_enough = [sig for sig in repeated if len(sig) >= MIN_CONTAINED]
    for sig, block_ids in edge_blocks.items():
        if sig in repeated:
            continue
        if not any(other in sig for other in long_enough):
            continue
        for block_id in block_ids:
            marked += mark(block_id, "contains a footer that repeats on other pages")

    if marked:
        doc.note(
            "page_artifacts",
            f"marked {marked} repeated header/footer blocks across {len(pages)} pages",
            stage="clean",
            level=DiagnosticLevel.INFO,
        )
    return doc
