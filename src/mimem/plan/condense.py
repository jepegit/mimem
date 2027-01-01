"""Leaving passages of the paper out, for a profile that has promised a length (rule DUR-02).

:mod:`mimem.plan.budget` never touches exposition, and for ``study`` that is right: a programme
that quietly deleted the paper to hit a time would be a worse one, and nobody could tell. For
``skim`` it made the promise of "half length" untrue. Three real battery papers ran 57 to 74
minutes against budgets of 25 to 32, because everything that may be cut from a programme is
scaffolding, and scaffolding was never where a skim's time went.

So a profile can opt in, with ``fit_to_budget``. What makes it honest is the other half: every
passage left out is on ``Script.left_out``, and from there in ``manifest.json``, ``study.md`` and
``drop-report.md`` (rule COH-05). Leaving out is allowed; doing it silently is not.

The ranking is a judgement about what a listener deciding whether to read the paper needs first.
It uses what the pipeline already knows -- the section's role, the concepts scored in stage 4,
where a paragraph sits -- and is **not** traced to a finding in the knowledge base.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from mimem.ir import Block, BlockKind, BlockRole, ConceptRegistry, Document, LeftOut
from mimem.plan.support import MIN_SECTION_WORDS, concept_pattern
from mimem.triage.rules import retained
from mimem.verbalize.cohesion import unresolved_opening

#: What each part of a paper is worth to someone deciding whether to read it. Not the weights in
#: :mod:`mimem.plan.support`, which rank sentences as *answers*: there an unlabelled paragraph and
#: an appendix are the same, and here an appendix is the first thing to go.
_ROLE_WORTH = {
    BlockRole.ABSTRACT: 1.0,
    BlockRole.CONCLUSION: 1.0,
    BlockRole.DISCUSSION: 0.6,
    BlockRole.RESULTS: 0.6,
    BlockRole.INTRODUCTION: 0.5,
    BlockRole.METHODS: 0.2,
    BlockRole.APPENDIX: 0.0,
}
_DEFAULT_WORTH = 0.4

#: The paper saying outright that this is a finding.
_CLAIM = re.compile(
    r"\b(?:we|our\s+(?:results|findings|data|work|study))\s+(?:\w+\s+)?"
    r"(?:show|find|found|demonstrate|conclude|report|reveal|suggest|propose|observe)\w*\b"
    r"|\b(?:in\s+(?:summary|conclusion)|these\s+results|this\s+(?:shows|demonstrates|suggests))\b",
    re.IGNORECASE,
)

#: A finished sentence, allowing for a closing bracket and a superscript citation after the stop.
_FINISHED = re.compile(
    r"[.!?:][)\]\"'\u201d\u2019]*\s*(?:[\d⁰¹²³⁴⁵⁶⁷⁸⁹][\d⁰¹²³⁴⁵⁶⁷⁸⁹,\s\u2013-]*)?$"
)

#: Kinds that are read out as the paper's prose, and so can stand or fall on their own.
_PROSE = frozenset({BlockKind.PARAGRAPH, BlockKind.LIST_ITEM, BlockKind.UNKNOWN})

#: Kinds that only make sense beside the prose that introduced them. "There is an equation here"
#: with its paragraph gone is a pointer from nowhere. Figures are not here: the budget already
#: cuts them first, and one a model has described stands on its own.
_ATTACHED = frozenset({BlockKind.EQUATION, BlockKind.TABLE, BlockKind.CODE})


@dataclass
class Passage:
    """A paragraph and whatever cannot be said without it."""

    blocks: list[Block]
    section: str = ""
    section_id: str = ""
    worth: float = 0.0
    keeps_section: bool = field(default=False)

    @property
    def text(self) -> str:
        return " ".join(b.text for b in self.blocks)


def least_worth_first(doc: Document, registry: ConceptRegistry) -> list[Passage]:
    """Every passage that could be left out, in the order they should go.

    The best passage of each section goes after everything else, whatever its score: a skim that
    kept the three densest sections and lost the rest would not say what the paper covers.
    """
    passages = _passages(doc)
    _score(passages, registry)
    by_section: dict[str, list[Passage]] = defaultdict(list)
    for passage in passages:
        by_section[passage.section_id].append(passage)
    for members in by_section.values():
        if all(p.blocks[0].role is BlockRole.APPENDIX for p in members):
            continue  # COH-01 has an appendix narrated only when something retained needs it
        # One long enough to be a section on its own, where there is one. A shorter one is folded
        # into the section above it, and is then heard under the wrong heading.
        long_enough = [p for p in members if len(p.text.split()) >= MIN_SECTION_WORDS]
        max(long_enough or members, key=lambda p: p.worth).keeps_section = True
    # Python's sort is stable, so passages of equal worth go in reading order.
    return sorted(passages, key=lambda p: (p.keeps_section, p.worth))


def without(doc: Document, passages: list[Passage]) -> Document:
    """``doc`` as the planner should see it. The document itself is not changed: the same IR has
    to be plannable again with a profile that reads all of it."""
    return without_blocks(doc, [block for passage in passages for block in passage.blocks])


def without_blocks(doc: Document, blocks: list[Block]) -> Document:
    """``doc`` without these blocks. The document itself is not changed."""
    gone = {block.id for block in blocks}
    return doc.model_copy(update={"blocks": [b for b in doc.blocks if b.id not in gone]})


def records(doc: Document, passages: list[Passage], budget: float) -> list[LeftOut]:
    """What to write down about each passage that was left out, in reading order."""
    order = {block.id: i for i, block in enumerate(doc.blocks)}
    reason = f"among the least important passages, over the {budget / 60:.0f} minute budget"
    return [
        LeftOut(
            block_ids=[b.id for b in p.blocks],
            section=p.section,
            page=p.blocks[0].page,
            rule="DUR-02",
            reason=reason,
            text=p.text,
        )
        for p in sorted(passages, key=lambda p: order[p.blocks[0].id])
    ]


def _passages(doc: Document) -> list[Passage]:
    out: list[Passage] = []
    section, section_id = "", ""
    open_passage: Passage | None = None
    for block in retained(doc):
        if block.kind is BlockKind.HEADING:
            section, section_id, open_passage = block.text.strip(), block.id, None
            continue
        if block.role is BlockRole.TITLE:
            continue
        if open_passage is not None and (
            block.kind in _ATTACHED or _continues(open_passage.blocks[-1], block)
        ):
            open_passage.blocks.append(block)
        elif block.kind in _PROSE:
            open_passage = Passage([block], section=section, section_id=section_id)
            out.append(open_passage)
    return out


def _continues(previous: Block, block: Block) -> bool:
    """Is this the rest of the paragraph above: "where x is the layer thickness"?

    Also when the one above stops without finishing its sentence. PDF extraction splits paragraphs
    at a page or a figure: "the shape of the voltage profile of" / "Si electrodes (Figure 1), and
    to ..." arrived as two, and leaving out either one leaves half a sentence to be read aloud.
    """
    if block.kind not in _PROSE:
        return False
    unfinished = previous.kind in _PROSE and not _FINISHED.search(previous.text)
    return unfinished or block.text.lstrip()[:1].islower()


def _score(passages: list[Passage], registry: ConceptRegistry) -> None:
    patterns = [(concept_pattern(c), c.budget) for c in registry.concepts.values()]
    density = []
    for passage in passages:
        named = sum(budget for pattern, budget in patterns if pattern.search(passage.text))
        # Per root of the length: per word would favour one-line paragraphs, and an undivided sum
        # would favour whichever paragraph is longest.
        density.append(named / max(len(passage.text.split()), 1) ** 0.5)
    ranked = sorted(density)
    first: set[str] = set()
    for passage, value in zip(passages, density, strict=True):
        # A rank, not the value: concept scores are relative to the paper (AGENTS.md).
        rank = ranked.index(value) / max(len(ranked) - 1, 1)
        worth = _ROLE_WORTH.get(passage.blocks[0].role, _DEFAULT_WORTH) + 0.6 * rank
        if passage.section_id not in first:
            first.add(passage.section_id)
            worth += 0.2
        if _CLAIM.search(passage.text):
            worth += 0.3
        if unresolved_opening(passage.text):
            # It leans on the paragraph before it, which may be the one that goes.
            worth -= 0.2
        passage.worth = worth
