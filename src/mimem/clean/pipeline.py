"""Stage 2: turn an adapter's output into a clean, corpus-level document.

Order matters and is not negotiable:

0. **extraction artifacts** -- control characters and math placeholders, before anything
   tries to read the text as language.
1. **line numbers** -- must run early, while the line structure still exists. A manuscript
   line number sitting between ``recov-`` and ``ery`` defeats dehyphenation completely.
2. **stacked headings** -- must run while the extractor's line breaks are still there; a
   section heading and its first subsection arrive as one block, and once the lines are joined
   there is nothing left to split on.
3. **dehyphenate** -- must run before anything reads words, or terms are split in half.
4. **page artifacts** -- needs page geometry, which later steps do not preserve.
5. **merge** -- needs artifacts already removed, or a running head glues two paragraphs
   together; and must run before sections, because merging rewrites block IDs.
6. **sections** -- assigns the IDs that everything downstream references.
7. **tables** -- rows that arrived as paragraphs become one table block, before the captions
   look for what they speak for.
8. **figures** -- pairs captions with the fragments they speak for; needs page geometry, which
   survives this far, and section IDs, which it records against.
9. **sentences** -- last, so it segments final text.
"""

from __future__ import annotations

from mimem.clean.artifacts import strip_page_artifacts
from mimem.clean.back_matter import split_back_matter
from mimem.clean.dehyphenate import dehyphenate
from mimem.clean.extraction import (
    repair_dash_as_e,
    repair_math_font,
    strip_extraction_artifacts,
)
from mimem.clean.figures import link_figures
from mimem.clean.headings import (
    demote_repeated_labels,
    split_run_in_headings,
    split_stacked_headings,
)
from mimem.clean.line_numbers import strip_line_numbers
from mimem.clean.merge import merge_continuations
from mimem.clean.sections import assign_sections
from mimem.clean.sentences import split_sentences
from mimem.clean.tables import gather_tables
from mimem.ir import BlockKind, Document

_STAGE = "clean"


def clean(doc: Document, *, drop_empty: bool = True) -> Document:
    """Run the full cleanup pipeline. Idempotent: running it twice changes nothing."""
    if _STAGE in doc.stages:
        return doc

    strip_extraction_artifacts(doc)
    repair_math_font(doc)
    strip_line_numbers(doc)
    split_stacked_headings(doc)
    split_run_in_headings(doc)
    dehyphenate(doc)
    strip_page_artifacts(doc)
    demote_repeated_labels(doc)
    if drop_empty:
        _drop_empty(doc)
    merge_continuations(doc)
    # After the merge, not before it: a range split across a column break is two fragments
    # at this point, and "2.7e4" + ".2 V" matches nothing. The thorn repair above is
    # per-character and does not care, but this one needs both ends of the number.
    repair_dash_as_e(doc)
    # Also after the merge, and for the opposite reason: merging is what puts the back matter
    # on the end of the conclusion in the first place, so cutting it off earlier would only
    # have to be done again.
    split_back_matter(doc)
    assign_sections(doc)
    gather_tables(doc)
    link_figures(doc)
    split_sentences(doc)

    doc.renumber()
    doc.stages.append(_STAGE)
    return doc


def _drop_empty(doc: Document) -> None:
    """Remove blocks with no text, keeping the ones whose payload is not text."""
    keep_kinds = {BlockKind.FIGURE, BlockKind.TABLE}
    before = len(doc.blocks)
    doc.blocks = [b for b in doc.blocks if b.text.strip() or b.kind in keep_kinds]
    removed = before - len(doc.blocks)
    if removed:
        doc.note("dropped_empty", f"removed {removed} empty blocks", stage=_STAGE)
