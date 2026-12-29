"""The recap: two or three minutes on a paper that has already been heard.

It asks before it tells. Somebody who listened last week gets more from trying to remember than
from hearing it again (knowledge base 1.1), so the questions come first, each with its pause and
its answer, and the rest of what is worth keeping follows.

A recap is written from a finished programme's document, beside that programme, and is checked
exactly as :mod:`mimem.brief` checks a brief: it is the same machinery with a different request.
The programme's own question cards are not used. Their answers are the paper's sentences, twenty
seconds each when spoken, and three of those would be half the recap.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from mimem.brief import (
    BriefError,
    Draft,
    checked_draft,
    empty_part,
    numbered,
    opening_beat,
    point_beat,
    script_notes,
    source_of,
    span_of,
)
from mimem.config import Listener, Profile, SegmentBudget
from mimem.elaborate.run import ElaborationReport
from mimem.ir import Beat, Block, Card, Document, Script, Section, Segment, beat_id
from mimem.ir.script import CARD_EDITION, BeatType
from mimem.lint import Bundle, LintReport, lint_all
from mimem.llm import tasks
from mimem.llm.client import Client
from mimem.llm.schemas import RecapQuestion
from mimem.plan.beats import BeatFactory, position_beat, prompt_beats
from mimem.render import render

__all__ = ["PROFILE", "RECAP_DIR", "BriefError", "RecapResult", "write_recap"]

#: Where a recap lives, inside the programme it belongs to.
RECAP_DIR = "recap"

PARTS = (("questions", "What you remember"), ("points", "What else to keep"))

#: Not a file in ``profiles/``: that is the list of ways to build a paper, and a recap is made
#: from one that is already built.
PROFILE = Profile(
    name="recap",
    brief_minutes=2.5,
    segments=SegmentBudget(target_min=10, target_max=150, hard_max=240),
)


@dataclass
class RecapResult:
    """What was written, and whether it may be spoken."""

    out_dir: Path
    script: Script
    lint: LintReport
    elaboration: ElaborationReport


def write_recap(
    programme: Path,
    client: Client | None,
    listener: Listener | None = None,
    *,
    budget: float | None = None,
    model: str | None = None,
    progress: Callable[[str, str], None] | None = None,
) -> RecapResult:
    """Write ``programme/recap/`` from a finished build. Raises :class:`BriefError` if it cannot."""
    source = programme / "doc.ir.json"
    if not source.is_file():
        raise BriefError(f"{programme} is not a finished programme: no {source.name}")
    doc = Document.from_json(source.read_bytes())
    text, paragraphs = numbered(doc)
    words = round((PROFILE.brief_minutes or 0.0) * PROFILE.wpm)
    draft, report = checked_draft(
        client,
        tasks.recap(text, words, listener),
        paragraphs,
        parts=[part for part, _ in PARTS],
        required="points",
        budget=budget,
        model=model,
        progress=progress,
    )
    script = _script(doc, listener, draft, paragraphs)
    artefacts = render(script, doc, report)
    out_dir = programme / RECAP_DIR
    artefacts.write(out_dir)
    (out_dir / "script.json").write_text(script.to_json(), encoding="utf-8")
    lint = lint_all(
        Bundle(script, doc, artefacts.audio, artefacts.study, artefacts.audio_txt), PROFILE
    )
    return RecapResult(out_dir, script, lint, report)


def _script(
    doc: Document, listener: Listener | None, draft: Draft, paragraphs: dict[int, Block]
) -> Script:
    factory = BeatFactory(PROFILE, listener)
    script = Script(
        doc_id=doc.id,
        source=doc.source,
        profile=PROFILE.name,
        listener=listener.name if listener else None,
        brief=True,
        budget_seconds=(PROFILE.brief_minutes or 0.0) * 60,
        opening=[opening_beat(doc, factory, "recap")],
    )
    for index, (part, title) in enumerate(PARTS, start=1):
        section = Section(id=f"recap-{part}", title=title, order=index)
        beats = [position_beat(factory, title, index, len(PARTS))]
        for point in draft.good[part]:
            if isinstance(point, RecapQuestion):
                card = _card(factory, point, section.id, paragraphs)
                script.cards.append(card)
                beats += _question_beats(factory, point, card, paragraphs)
            else:
                beats.append(point_beat(factory, point, paragraphs))
        if not draft.good[part]:
            beats.append(empty_part(factory, failed=draft.failed(part)))
        beats[-1].pause_after = PROFILE.pauses.section_boundary
        section.segments = [Segment(id=f"{section.id}-1", section_id=section.id, beats=beats)]
        script.sections.append(section)
    script.notes = script_notes(doc, draft, paragraphs)
    return script


def _card(
    factory: BeatFactory, point: RecapQuestion, section_id: str, paragraphs: dict[int, Block]
) -> Card:
    return Card(
        id="k_" + beat_id(BeatType.PROMPT, point.question, point.text)[2:],
        subject=point.question,
        prompt=factory.speak(point.question),
        written_prompt=point.question,
        edition=CARD_EDITION,
        answer=factory.speak(point.text),
        written_answer=point.text,
        section_id=section_id,
        spans=[span_of(paragraphs[n]) for n in point.sources],
    )


def _question_beats(
    factory: BeatFactory, point: RecapQuestion, card: Card, paragraphs: dict[int, Block]
) -> list[Beat]:
    """The question, its pause, and the answer, which says in the audit trail who wrote it."""
    prompt, answer = prompt_beats(factory, card)
    written = point_beat(factory, point, paragraphs)
    answer.provenance = written.provenance
    answer.written_text = source_of(point, paragraphs)
    answer.attrs["point"] = point.text
    # A breath before the next question, or it lands on the end of this answer.
    answer.pause_after = PROFILE.pauses.segment_boundary
    return [prompt, answer]
