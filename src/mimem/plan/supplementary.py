"""Where a paper stops and its supplementary information starts.

A preprint often has the supporting information in the same file, and an appendix or two. A skim
is for deciding whether to read the paper, so it leaves them out (``Profile.supplementary``). They
stay in ``study``, and what was left out is listed like every other passage (rule COH-05).
"""

from __future__ import annotations

import re

from mimem.clean.sections import SUPPLEMENTARY
from mimem.ir import Block, BlockKind, BlockRole, Document, LeftOut
from mimem.triage.rules import retained

_APPENDIX = re.compile(r"^\s*appendi(?:x|ces)\b", re.I)
#: The line that opens either is short. A sentence that starts with "Supporting information" is not.
_MAX_OPENING_WORDS = 15

#: The parts of the paper proper that can come after an appendix.
_PAPER_ROLES = frozenset(
    {
        BlockRole.ABSTRACT,
        BlockRole.INTRODUCTION,
        BlockRole.METHODS,
        BlockRole.RESULTS,
        BlockRole.DISCUSSION,
        BlockRole.CONCLUSION,
    }
)

REASON = "supplementary information or an appendix, which a skim leaves out"


def supplementary_blocks(doc: Document) -> list[Block]:
    """Everything that is not the paper itself, in reading order.

    "Supporting Information" is also a heading in the back matter, over one paragraph saying that
    there is some. Only one that comes after the reference list opens the real thing, and then it
    runs to the end of the file. An appendix can come before the references, and ends where a part
    of the paper starts again.
    """
    out: list[Block] = []
    past_references = in_supplement = in_appendix = False
    for block in doc.blocks:
        opening = len(block.text.split()) <= _MAX_OPENING_WORDS
        if block.kind is BlockKind.HEADING:
            if _APPENDIX.match(block.text):
                in_appendix = True
            elif block.role in _PAPER_ROLES and not past_references:
                in_appendix = False
        if past_references and opening and SUPPLEMENTARY.match(block.text):
            in_supplement = True
        if block.role is BlockRole.REFERENCES:
            past_references = True
        if in_supplement or in_appendix:
            out.append(block)
    return out


def records(doc: Document, blocks: list[Block]) -> list[LeftOut]:
    """One record per passage that would otherwise have been narrated."""
    kept = {b.id for b in retained(doc)}
    return left_out(doc, [b for b in blocks if b.id in kept], rule="COH-01", reason=REASON)


def left_out(doc: Document, blocks: list[Block], *, rule: str, reason: str) -> list[LeftOut]:
    """A record of each of these blocks, with the section it stands in."""
    wanted = {b.id for b in blocks}
    out: list[LeftOut] = []
    section = ""
    for block in doc.blocks:
        if block.kind is BlockKind.HEADING:
            section = block.text.strip()
        elif block.id in wanted:
            out.append(
                LeftOut(
                    block_ids=[block.id],
                    section=section,
                    page=block.page,
                    rule=rule,
                    reason=reason,
                    text=block.text,
                )
            )
    return out
