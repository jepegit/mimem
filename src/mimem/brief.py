"""The brief: what a paper says, in about five minutes, for somebody without an hour.

Every other profile reads the paper's own sentences aloud, so none of them can be short: a
"half-length" skim of a real paper ran for an hour. A brief is *written* instead, by a model, and
that makes it the one programme whose content is not the source's own words. No design rule asks
for it -- the knowledge base is about remembering, and this is for deciding what to read -- so
what follows is the existing grounding rules applied to a new kind of text, not a new rule:

* Every point names the paragraphs it was written from, and carries them as spans (GRD-01).
* Its numbers, years and directions are looked up in *those* paragraphs (GRD-03), not in the
  whole paper, where a figure from the wrong experiment would pass.
* A point that fails is sent back once, then left out and recorded. It is never spoken.

What the check cannot see is a fluent sentence that draws the wrong conclusion from the right
numbers, so the opening says who wrote it.

There is no local fallback. The paper's first sentences are not a summary of it, and calling them
one would be a missing check that looks like a passed one.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from mimem.config import Listener, Profile
from mimem.elaborate.reconcile import Absence, classify
from mimem.elaborate.run import GROUNDING_KINDS, Degradation, ElaborationReport
from mimem.ir import (
    Beat,
    BeatType,
    Block,
    BlockKind,
    Document,
    Provenance,
    Script,
    Section,
    Segment,
    Span,
)
from mimem.llm import tasks
from mimem.llm.client import Client, LLMRefusedError, LLMUnavailableError, NullClient, Request
from mimem.llm.cost import BudgetExceededError, Ledger, budget_unit
from mimem.llm.schemas import BriefOut, BriefPoint
from mimem.plan.beats import BeatFactory, position_beat
from mimem.triage.rules import retained
from mimem.verify import Finding, Severity, check

#: The parts, in speaking order: the field of :class:`BriefOut`, and the title it is given.
PARTS = (
    ("problem", "The problem"),
    ("method", "What they did"),
    ("results", "What they found"),
    ("limits", "The limits"),
)

#: How much of the document is sent. Stage 6's own cap is 60,000 characters, which is fine for
#: explaining a term and wrong here: it would cut off a long paper's conclusions.
MAX_CHARS = 400_000

#: Words asked for, as a share of what the minutes hold at the profile's pace. The rest goes on
#: pauses and on numbers, which are several words each once spoken.
WORD_SHARE = 0.85

#: A number spelled out cannot be looked up, so "fourteen" would pass where "14" is checked.
#: Small ones are left alone: "two inputs" is ordinary English far more often than a result.
_SPELLED = re.compile(
    r"\b(?:eleven|twelve|(?:thir|four|fif|six|seven|eigh|nine)teen"
    r"|(?:twen|thir|for|fif|six|seven|eigh|nine)ty|hundred|thousand|million|billion)\b",
    re.IGNORECASE,
)


class BriefError(ValueError):
    """A brief could not be written. There is nothing to fall back to, so the build stops."""


@dataclass
class _Draft:
    """One answer, sorted into what may be spoken and what may not."""

    good: dict[str, list[BriefPoint]] = field(default_factory=dict)
    bad: list[tuple[str, BriefPoint, list[Finding]]] = field(default_factory=list)


def write_brief(
    doc: Document,
    profile: Profile,
    listener: Listener | None,
    client: Client | None,
    *,
    budget: float | None = None,
    model: str | None = None,
    progress: Callable[[str, str], None] | None = None,
) -> tuple[Script, ElaborationReport]:
    """Stages 6 and 7 for a profile with ``brief_minutes`` set."""
    if client is None or isinstance(client, NullClient):
        raise BriefError(
            "a brief is written by a model, so it needs one: turn AI on in the app, or add "
            "`--llm` on the command line"
        )
    _, paragraphs = _numbered(doc)
    if not paragraphs:
        raise BriefError("there is no text in this document to write a brief from")

    report = ElaborationReport(ledger=Ledger(cap=budget, unit=budget_unit(client)))
    request = brief_request(doc, profile, listener)
    if model:
        request = replace(request, model=model)

    try:
        draft = _ask(client, request, paragraphs, report, progress, "writing")
    except (LLMUnavailableError, LLMRefusedError) as exc:
        raise BriefError(f"the brief could not be written: {exc}") from exc
    if draft.bad:
        draft = _second_try(client, request, draft, paragraphs, report, progress)

    for part, point, findings in draft.bad:
        report.rejected.extend(findings)
        reason = "; ".join(str(f) for f in findings[:3])
        report.degraded.append(
            Degradation("brief", point.text, reason, f"left out of {part}", Absence.REJECTED)
        )
    if not draft.good["results"]:
        raise BriefError(
            "none of the results the model wrote could be checked against the paper, so there "
            "is no brief to play: " + "; ".join(d.reason for d in report.degraded[:3])
        )
    report.succeeded["brief"] = 1
    return _script(doc, profile, listener, draft, paragraphs), report


def brief_request(doc: Document, profile: Profile, listener: Listener | None) -> Request:
    """The one call a brief makes, or two if a point has to be sent back."""
    text, _ = _numbered(doc)
    words = round((profile.brief_minutes or 0.0) * profile.wpm * WORD_SHARE)
    return tasks.brief(text, words, listener)


def _numbered(doc: Document) -> tuple[str, dict[int, Block]]:
    """The document as it is sent, and its paragraphs by the number the model sees."""
    lines: list[str] = []
    numbered: dict[int, Block] = {}
    size = 0
    for block in retained(doc):
        text = " ".join(block.text.split())
        size += len(text)
        if size > MAX_CHARS:
            break
        if block.kind is BlockKind.HEADING:
            lines.append(f"## {text}")
            continue
        number = len(numbered) + 1
        numbered[number] = block
        lines.append(f"[{number}] {text}")
    return "\n\n".join(lines), numbered


def _ask(
    client: Client,
    request: Request,
    paragraphs: dict[int, Block],
    report: ElaborationReport,
    progress: Callable[[str, str], None] | None,
    doing: str,
) -> _Draft:
    if progress is not None:
        progress("brief", doing)
    report.ledger.check(report.ledger.upcoming(request))
    report.attempted["brief"] = report.attempted.get("brief", 0) + 1
    response = client.complete(request)
    report.ledger.record(response, "brief")
    out = response.data
    if not isinstance(out, BriefOut):
        raise LLMRefusedError(f"the answer was a {type(out).__name__}, not a brief")

    draft = _Draft(good={part: [] for part, _ in PARTS})
    for part, _ in PARTS:
        for point in getattr(out, part):
            findings = inspect_point(point, paragraphs)
            if findings:
                draft.bad.append((part, point, findings))
            else:
                draft.good[part].append(point)
    return draft


def _second_try(
    client: Client,
    request: Request,
    first: _Draft,
    paragraphs: dict[int, Block],
    report: ElaborationReport,
    progress: Callable[[str, str], None] | None,
) -> _Draft:
    """Send the failures back once. The first answer stands if that does not help."""
    complaints = "\n".join(
        f'- "{point.text}": {"; ".join(str(f) for f in findings)}'
        for _, point, findings in first.bad
    )
    again = replace(
        request,
        instruction=f"{request.instruction}\n"
        "You wrote this brief once already, and these points failed the check against the "
        f"paragraphs they cited:\n{complaints}\n"
        "Write the whole brief again. Cite the paragraph that really says it, use the "
        "paper's own wording for which way something went, or leave the point out.\n",
    )
    try:
        second = _ask(client, again, paragraphs, report, progress, "correcting")
    except (BudgetExceededError, LLMUnavailableError, LLMRefusedError) as exc:
        # The first answer is paid for and most of it passed, so it is used, and the manifest
        # says the correction never happened.
        kind = Absence.REJECTED if isinstance(exc, BudgetExceededError) else classify(exc)
        report.degraded.append(
            Degradation("brief", "the correction", str(exc), "the first answer", kind)
        )
        return first
    return second if len(second.bad) < len(first.bad) and second.good["results"] else first


def inspect_point(point: BriefPoint, paragraphs: dict[int, Block]) -> list[Finding]:
    """What in this point its own cited paragraphs do not support (rules GRD-01, GRD-03)."""
    unknown = [n for n in point.sources if n not in paragraphs]
    if unknown:
        return [Finding("source", str(n), "is not a paragraph of this paper") for n in unknown]
    source = _source(point, paragraphs)
    findings = [
        f
        for f in check(point.text, source)
        if f.kind in GROUNDING_KINDS["brief"] and f.severity is Severity.ERROR
    ]
    said = source.lower()
    findings += [
        Finding("number", word, "is spelled out, so it cannot be checked; write digits")
        for word in dict.fromkeys(w.lower() for w in _SPELLED.findall(point.text))
        if word not in said
    ]
    return findings


def _source(point: BriefPoint, paragraphs: dict[int, Block]) -> str:
    """The cited paragraphs, one to a line."""
    return "\n".join(" ".join(paragraphs[n].text.split()) for n in point.sources)


# -- the script --------------------------------------------------------------------------------


def _script(
    doc: Document,
    profile: Profile,
    listener: Listener | None,
    draft: _Draft,
    paragraphs: dict[int, Block],
) -> Script:
    factory = BeatFactory(profile, listener)
    script = Script(
        doc_id=doc.id,
        source=doc.source,
        profile=profile.name,
        listener=listener.name if listener else None,
        brief=True,
        budget_seconds=(profile.brief_minutes or 0.0) * 60,
    )
    script.opening = [_opening(doc, factory)]
    for index, (part, title) in enumerate(PARTS, start=1):
        beats = [position_beat(factory, title, index, len(PARTS))]
        beats += [_point_beat(factory, point, paragraphs) for point in draft.good[part]]
        if not draft.good[part]:
            failed = any(where == part for where, _, _ in draft.bad)
            beats.append(_empty_part(factory, failed=failed))
        beats[-1].pause_after = profile.pauses.section_boundary
        section = Section(id=f"brief-{part}", title=title, order=index)
        section.segments = [Segment(id=f"{section.id}-1", section_id=section.id, beats=beats)]
        script.sections.append(section)

    total = sum(1 for b in retained(doc) if b.kind is not BlockKind.HEADING)
    if len(paragraphs) < total:
        script.notes.append(
            f"Only the first {len(paragraphs)} of {total} paragraphs fitted in the request, so "
            "the brief says nothing about the rest."
        )
    script.notes += [
        "Left out, because the check against the paper failed "
        f"({'; '.join(str(f) for f in findings)}): {point.text}"
        for _, point, findings in draft.bad
    ]
    return script


def _point_beat(factory: BeatFactory, point: BriefPoint, paragraphs: dict[int, Block]) -> Beat:
    beat = factory.make(
        BeatType.ELABORATION,
        point.text,
        spans=[_span(paragraphs[n]) for n in point.sources],
        rules=["GRD-01", "GRD-03"],
        # The paragraphs, not the point: the linter checks the spoken text against this, and
        # checked against itself it would always pass.
        written_text=_source(point, paragraphs),
        provenance=Provenance(generator="brief", verified=True),
    )
    beat.attrs["point"] = point.text
    return beat


def _empty_part(factory: BeatFactory, *, failed: bool) -> Beat:
    """Say that a part is missing, and which of the two reasons it is."""
    return factory.make(
        BeatType.TRANSITION,
        "What was written here could not be checked against the paper, so it was left out."
        if failed
        else "Nothing was found in the paper for this part.",
        generator="template:brief",
    )


def _opening(doc: Document, factory: BeatFactory) -> Beat:
    title = (doc.source.title or "an untitled document").rstrip(".")
    parts = [f"This is a short brief of {title}."]
    if doc.source.authors:
        others = " and colleagues" if doc.source.authors[1:] else ""
        parts.append(f"It's by {doc.source.authors[0]}{others}.")
    parts.append("An AI wrote this from the paper, and most of the paper is left out.")
    return factory.make(
        BeatType.ORIENTATION,
        " ".join(parts),
        rules=["STR-01"],
        generated=True,
        generator="template:brief",
        pause_after=factory.profile.pauses.segment_boundary,
    )


def _span(block: Block) -> Span:
    return Span(block_id=block.id, char_start=0, char_end=len(block.text), page=block.page)
