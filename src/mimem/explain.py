"""What ``mimem explain`` and ``mimem inspect`` show, as data rather than as terminal output.

Both commands used to compute and print in one breath, which left anything else that wanted the
same answer -- the web app's "click a line to see why it exists" and its "inspect ingestion"
panel -- to copy the computation. Two copies of "which blocks would plausibly be spoken" would
disagree the first time one of them was fixed, and the disagreement would show up as the app and
the CLI giving different straight-read times for the same document.

So the facts are gathered here and the front ends only format them.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from mimem.config import Profile
from mimem.ir import NON_CONTENT_ROLES, Block, BlockKind, BlockRole, Document, Script

# -- explain ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class ConceptNote:
    canonical: str
    difficulty: float
    importance: float


@dataclass(frozen=True)
class SourceQuote:
    """One span a beat came from, and its text when the IR is available to read it from."""

    where: str
    #: ``None`` when the text could not be read -- no sibling IR, or the block is not in it.
    #: Never an empty string standing in for "unknown".
    text: str | None
    #: Why ``text`` is missing, when it is.
    missing: str = ""


@dataclass(frozen=True)
class BeatExplanation:
    """Why one beat exists: the rules, the cost, the concepts, and the source behind it."""

    id: str
    type: str
    rules: list[str]
    est_seconds: float
    pause_after: float
    generated: bool
    written_by: str | None
    section: str | None
    concepts: list[ConceptNote]
    text: str
    sources: list[SourceQuote]


def explain_beat(script: Script, beat_id: str, doc: Document | None = None) -> BeatExplanation:
    """Explain one beat. Raises :class:`KeyError` if the script has no such beat.

    ``doc`` is the build's ``doc.ir.json``; without it the source spans are located but their
    text is reported as unavailable rather than silently left out.
    """
    found = script.beat(beat_id)
    section = script.section_of(found.id)
    concepts = [
        ConceptNote(concept.canonical, concept.difficulty, concept.importance)
        for concept_id in found.concept_ids
        if (concept := script.registry.get(concept_id)) is not None
    ]
    sources: list[SourceQuote] = []
    for span in found.spans:
        where = f"p{span.page}" if span.page else span.block_id[:10]
        if doc is None:
            sources.append(SourceQuote(where, None, "no doc.ir.json beside the script"))
            continue
        try:
            sources.append(SourceQuote(where, doc.text_of(span).strip()))
        except KeyError:
            sources.append(SourceQuote(where, None, "block not in the sibling IR"))
    return BeatExplanation(
        id=found.id,
        type=found.type.value,
        rules=list(found.rules),
        est_seconds=found.est_seconds,
        pause_after=found.pause_after,
        generated=found.generated,
        written_by=found.provenance.generator if found.provenance else None,
        section=section.title if section else None,
        concepts=concepts,
        text=found.text,
        sources=sources,
    )


# -- inspect ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Heading:
    text: str
    level: int
    #: The heading's role when it is not ordinary body text (e.g. ``references``), else ``None``.
    role: str | None
    page: int | None


@dataclass(frozen=True)
class DiagnosticNote:
    stage: str
    code: str
    message: str
    level: str
    page: int | None


@dataclass
class Inspection:
    """What ingestion actually produced: read this before trusting a build."""

    title: str
    meta: list[tuple[str, str]]
    straight_read_minutes: float
    wpm: float
    kinds: list[tuple[str, int]]
    roles: list[tuple[str, int]]
    outline: list[Heading]
    sample: list[tuple[str, str]] = field(default_factory=list)
    diagnostics: list[DiagnosticNote] = field(default_factory=list)


def spoken_candidates(doc: Document) -> list[Block]:
    """Blocks that would plausibly reach the narration, for a rough duration estimate."""
    skip_kinds = {BlockKind.PAGE_ARTIFACT, BlockKind.REFERENCE, BlockKind.FIGURE}
    return [
        b
        for b in doc.blocks
        if b.kind not in skip_kinds and b.role not in NON_CONTENT_ROLES and b.text.strip()
    ]


def inspect_document(doc: Document, profile: Profile, *, show: int = 0) -> Inspection:
    """Gather what ``mimem inspect`` prints. ``show`` is how many body blocks to quote."""
    src = doc.source
    meta = [
        ("format", str(src.format)),
        ("adapter", f"{src.adapter}/{src.adapter_version}"),
        ("pages", str(src.n_pages or "-")),
        ("blocks", str(len(doc.blocks))),
        ("words", str(doc.word_count)),
        ("stages", ">".join(doc.stages) or "-"),
    ]
    if src.doi:
        meta.append(("doi", src.doi))

    candidates = spoken_candidates(doc)
    seconds = profile.seconds_for(" ".join(b.text for b in candidates))

    outline = [
        Heading(
            text=h.text.strip()[:80],
            level=h.level or 1,
            role=None if h.role in {BlockRole.BODY, BlockRole.UNKNOWN} else h.role.value,
            page=h.page,
        )
        for h in doc.blocks
        if h.kind is BlockKind.HEADING
    ]

    sample: list[tuple[str, str]] = []
    for b in candidates:
        if len(sample) >= show:
            break
        if b.kind is BlockKind.HEADING:
            continue
        sample.append((f"{b.role.value}/{b.kind.value}", b.text[:400]))

    diagnostics = [
        DiagnosticNote(d.stage, d.code, d.message, d.level.value, d.page) for d in doc.diagnostics
    ]

    return Inspection(
        title=src.title or "(untitled)",
        meta=meta,
        straight_read_minutes=seconds / 60,
        wpm=profile.wpm,
        kinds=Counter(b.kind.value for b in doc.blocks).most_common(),
        roles=Counter(b.role.value for b in doc.blocks).most_common(),
        outline=outline,
        sample=sample,
        diagnostics=diagnostics,
    )
