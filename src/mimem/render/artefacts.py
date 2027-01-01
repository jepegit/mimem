"""Stage 8: the four files.

One script, four views of it, and the differences between them are the point.

``audio.md`` is what the engine reads and nothing else: no numbers, no brackets, no markup, no
page references, no citations. ``study.md`` is the same programme with everything the audio track
had to leave behind -- the exact source sentence behind every beat, its page, the numbers before
verbalization (rule ``NUM-06``), and a locator for every claim (rule ``GRD-04``). The knowledge
base is explicit that these should not be the same text (§4.6): a written companion that is a
transcript of the audio is a worse document than either.

``cards.json`` is the retrieval pool, the seed for part two. ``manifest.json`` is the audit
trail: every concept with its scores and its exposure log, the spacing hand-off, everything the
budget dropped, and one chunk per beat so that part two can re-synthesise only what changed
(rule ``TTS-03``).

Pauses live in the manifest, not in the audio text. A break marker inside ``audio.md`` would be
either unspeakable characters (``TTS-01``) or words the engine would read aloud; the durations
belong in the chunk list, where the engine adapter (``TTS-05``) can turn them into whatever that
engine understands. What the *listener* gets in the audio track is the spoken cue -- "take a few
seconds" -- which works even on an engine that ignores breaks entirely.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mimem.ir import Beat, BeatType, BlockKind, Document, Script, text_sha256
from mimem.speak.chunks import speech_chunks

#: The plain-text track for outside text-to-speech apps, written beside ``audio.md``.
AUDIO_TXT_FILE = "audio.txt"

#: Beat types whose text is ours rather than the source's, marked in study.md so a reader can
#: always tell (rule VOI-02).
_SCAFFOLDING_LABEL = {
    BeatType.ORIENTATION: "orientation",
    BeatType.PREQUESTION: "prequestion",
    BeatType.PREQUESTION_CLOSE: "closes a prequestion",
    BeatType.PRELOAD: "term pre-load",
    BeatType.POSITION: "where we are",
    BeatType.TRANSITION: "transition",
    BeatType.EMPHASIS: "emphasis",
    BeatType.RECAP: "recap",
    BeatType.PROMPT: "prompt",
    BeatType.REVIEW: "review",
}


@dataclass
class Artefacts:
    """The rendered outputs, in memory."""

    audio: str
    study: str
    cards: str
    manifest: str
    #: ``audio.txt``. Defaulted so a caller that builds ``Artefacts`` by hand keeps working.
    audio_txt: str = ""

    def write(self, out_dir: Path) -> list[Path]:
        out_dir.mkdir(parents=True, exist_ok=True)
        written = []
        for name, content in (
            ("audio.md", self.audio),
            (AUDIO_TXT_FILE, self.audio_txt),
            ("study.md", self.study),
            ("cards.json", self.cards),
            ("manifest.json", self.manifest),
        ):
            path = out_dir / name
            # newline="\n": audio.txt promises LF line endings on every platform.
            with path.open("w", encoding="utf-8", newline="\n") as handle:
                handle.write(content)
            written.append(path)
        return written


def render(
    script: Script,
    doc: Document | None = None,
    elaboration: object | None = None,
) -> Artefacts:
    """Render every artefact from one script.

    ``doc`` is optional and only ``study.md`` uses it, for the one thing the written track owes
    the reader that the script does not contain: the equations nobody narrated (rule MTH-04).

    ``elaboration`` is stage 6's report. It was not a parameter at all until the first live run,
    and :mod:`mimem.elaborate` had been promising in its own docstring that "the manifest always
    says what happened" for five milestones. It did not. The report was computed and dropped,
    and nothing noticed because with no model configured there is nothing in it to miss.
    """
    return Artefacts(
        audio=render_audio(script),
        audio_txt=render_audio_txt(script),
        study=render_study(script, doc),
        cards=render_cards(script),
        manifest=render_manifest(script, doc, elaboration),
    )


# -- audio ---------------------------------------------------------------------------------


def render_audio(script: Script) -> str:
    """The narration track: speakable text, one paragraph per beat."""
    lines = [beat.text.strip() for beat in script.beats() if beat.text.strip()]
    return "\n\n".join(lines) + "\n"


def render_audio_txt(script: Script) -> str:
    """The narration for any outside text-to-speech app: plain paragraphs, no markup.

    It is the text the engines voice, taken from :func:`~mimem.speak.chunks.speech_chunks`
    rather than re-derived, so ``mimem speak`` and a pasted ``audio.txt`` say the same words.
    What an outside app cannot be given is the silences, so a beat that owes one ends its
    paragraph and the blank line stands in for it; beats that run on without a pause share a
    paragraph. The planner speaks each section title as the position beat that opens the
    section ("Part two of three. Results."), so that beat is the title: it gets a paragraph of
    its own, rather than a second heading that would say every title twice. (Segments carry no
    title of their own.)
    """
    titles = {b.id for b in script.beats() if b.type is BeatType.POSITION}
    paragraphs: list[str] = []
    current: list[str] = []
    for chunk in speech_chunks(script):
        is_title = chunk.id in titles
        if is_title and current:
            paragraphs.append(" ".join(current))
            current = []
        if chunk.text:
            current.append(chunk.text)
        if (chunk.has_pause or is_title) and current:
            paragraphs.append(" ".join(current))
            current = []
    if current:
        paragraphs.append(" ".join(current))
    # Beat text is single-spaced prose but a source sentence can carry a stray line break.
    return "\n\n".join(" ".join(p.split()) for p in paragraphs) + "\n" if paragraphs else ""


# -- study ---------------------------------------------------------------------------------


def render_study(script: Script, doc: Document | None = None) -> str:
    """The written companion: the source, its locators, and what the audio track dropped."""
    out: list[str] = [f"# {script.source.title or 'Untitled'}\n"]
    if script.source.authors:
        out.append(f"*{', '.join(script.source.authors[:6])}*\n")
    out.append(
        f"Programme: {script.est_seconds / 60:.0f} minutes, profile `{script.profile}`"
        + (f", listener `{script.listener}`" if script.listener else "")
        + ".\n"
    )

    if script.brief:
        out.extend(_study_brief(script))
        out.extend(_equation_appendix(script, doc, "\n".join(out)))
        return "\n".join(out).strip() + "\n"

    images = _figure_images(doc)

    out.append("\n## Before you start\n")
    out.extend(_study_beat(script, b, images) for b in script.opening)

    for section in script.sections:
        out.append(f"\n## {section.title}\n")
        for segment in section.segments:
            for beat in segment.beats:
                out.append(_study_beat(script, beat, images))

    if script.review:
        out.append("\n## Review\n")
        out.extend(_study_beat(script, b, images) for b in script.review)

    if script.left_out:
        out.append("\n## Left out of this programme\n")
        for rule, why in (
            (
                "DUR-02",
                "The paper says these too. They were ranked least important and left out to keep "
                "the programme to its length (rules DUR-02, COH-05).\n",
            ),
            (
                "COH-01",
                "\nThese are from the supplementary information or an appendix. A `study` "
                "programme reads them (rules COH-01, COH-05).\n",
            ),
            (
                "COH-06",
                "\nThe PDF has lost the spaces between the words here, so they cannot be followed by "
                "ear. Look them up in the paper (rules COH-05, COH-06).\n",
            ),
        ):
            passages = [p for p in script.left_out if p.rule == rule]
            if not passages:
                continue
            out.append(why)
            for passage in passages:
                page = f" (p{passage.page})" if passage.page else ""
                where = f"*{passage.section}*{page}: " if passage.section else ""
                out.append(f"- {where}{' '.join(passage.text.split())}")

    if script.dropped:
        out.append("\n## Cut to fit the duration budget\n")
        out.append(
            "Nothing here was in the source; these are beats mimem generated and then cut "
            "(rules DUR-02, COH-05).\n"
        )
        for record in script.dropped:
            out.append(f"- *{record.beat_type.value}* ({record.rule}): {record.text}")

    if script.notes:
        out.append("\n## Notes from the planner\n")
        out.extend(f"- {note}" for note in script.notes)

    out.extend(_equation_appendix(script, doc, "\n".join(out)))
    return "\n".join(out).strip() + "\n"


def _study_brief(script: Script) -> list[str]:
    """A brief in writing: each point with its exact digits, then every paragraph it rests on.

    The paragraphs are here so that a reader can check the brief without opening the PDF. Each is
    printed once, however many points cite it (rules GRD-01, NUM-06).
    """
    number: dict[str, int] = {}
    quoted: list[str] = []
    out = [
        "\nAn AI wrote this from the paper. The numbers in brackets are the paragraphs at the end.\n"
    ]
    for section in script.sections:
        out.append(f"\n## {section.title}\n")
        for beat in section.beats():
            if beat.type is BeatType.POSITION:
                continue
            texts = (beat.written_text or "").split("\n")
            for span, text in zip(beat.spans, texts, strict=False):
                if span.block_id not in number:
                    number[span.block_id] = len(number) + 1
                    page = f" (p{span.page})" if span.page else ""
                    quoted.append(f"[{number[span.block_id]}]{page} {text}\n")
            cited = "".join(f"[{number[span.block_id]}]" for span in beat.spans)
            out.append(
                f"{beat.attrs.get('point') or script.as_written(beat)} {cited}".rstrip() + "\n"
            )
    if script.notes:
        out.append("\n## Notes\n")
        out.extend(f"- {note}" for note in script.notes)
    return [*out, "\n## What it was written from\n", *quoted]


def _equation_appendix(script: Script, doc: Document | None, sofar: str) -> list[str]:
    """Rule MTH-04: every equation reaches the written track, narrated or not.

    An equation that lost the budget vote is still the shortest true statement of what a section
    is about, and speech was never going to carry it. Listing the ones the programme did not
    speak costs a line each and is the difference between "compressed" and "lost".
    """
    if doc is None:
        return []
    written = " ".join(sofar.split())
    missing = [
        block
        for block in doc.by_kind(BlockKind.EQUATION)
        if block.text.strip() and " ".join(block.text.split()) not in written
    ]
    if not missing:
        return []
    out = [
        "\n## Equations not in the programme\n",
        "Kept here because an equation is the most compressed form of the thing it states, "
        "and speech cannot carry one (rule MTH-04).\n",
    ]
    for block in missing:
        page = f"  <sub>p{block.page}</sub>" if block.page else ""
        out.append(f"- `{' '.join(block.text.split())}`{page}")
    return out


def _study_beat(
    script: Script, beat: Beat, images: dict[str, tuple[str, str]] | None = None
) -> str:
    """One beat in the written track: the source sentence, its page, and who wrote it."""
    label = _SCAFFOLDING_LABEL.get(beat.type)
    body = script.as_written(beat).strip()

    if beat.type is BeatType.PROMPT:
        return f"\n**Q.** {body}\n"
    if beat.type is BeatType.ANSWER:
        return f"**A.** {body}  <sub>{_locator(beat)}</sub>\n"

    picture = _picture(beat, images or {})
    if beat.generated:
        return f"\n*{label or 'generated'}:* {body}\n{picture}"
    return f"\n{body}  <sub>{_locator(beat)}</sub>\n{picture}"


def _picture(beat: Beat, images: dict[str, tuple[str, str]]) -> str:
    """The figure itself, for the one track that can show it.

    The audio track can only ever say that a figure exists. Telling a reader the same thing and
    then sending them back to the PDF to look at it is the written companion failing at the one
    job the spoken one cannot do.

    The alt text is the caption's subject, not the beat's own words. A beat says "there's a
    figure here showing X, it's in the written notes" -- true when spoken, nonsense as the alt
    text of an image *in* the written notes.
    """
    for span in beat.spans:
        found = images.get(span.block_id)
        if found:
            path, alt = found
            return f"\n![{alt or 'figure'}]({path})\n"
    return ""


def _figure_images(doc: Document | None) -> dict[str, tuple[str, str]]:
    """Block ID to crop path and alt text, for the figures stage B managed to render."""
    if doc is None:
        return {}
    captions = {b.id: b for b in doc.by_kind(BlockKind.CAPTION)}
    out: dict[str, tuple[str, str]] = {}
    for asset in doc.assets:
        if not asset.path or not asset.block_id:
            continue
        meta = (
            captions[asset.block_id].attrs.get("caption", {}) if asset.block_id in captions else {}
        )
        out[asset.block_id] = (asset.path, str(meta.get("subject", "")))
    return out


def _figure_manifest(doc: Document | None) -> list[dict[str, object]]:
    """Every figure the build rendered: where it came from and what was written.

    In the manifest rather than only on disk because a crop is a *claim about a region of a
    page*, and a wrong region is the failure mode this stage has. Recording the page and the
    rectangle makes a bad crop something a reader can check rather than something they have to
    notice.
    """
    if doc is None:
        return []
    captions = {b.id: b for b in doc.by_kind(BlockKind.CAPTION)}
    out: list[dict[str, object]] = []
    for asset in doc.assets:
        if not asset.path:
            continue
        meta = (
            captions[asset.block_id].attrs.get("caption", {}) if asset.block_id in captions else {}
        )
        out.append(
            {
                "id": asset.id,
                "block_id": asset.block_id,
                "label": meta.get("label", "figure"),
                "number": meta.get("number", ""),
                "subject": meta.get("subject", ""),
                "page": asset.page,
                "region": asset.bbox.model_dump() if asset.bbox else None,
                "path": asset.path,
                "references": meta.get("references", []),
                **{
                    k: v for k, v in asset.attrs.items() if k in {"width", "height", "dpi", "bytes"}
                },
            }
        )
    return out


def _locator(beat: Beat) -> str:
    """Rule GRD-04: every claim points back at a page you can open."""
    if not beat.spans:
        return "generated"
    pages = sorted({s.page for s in beat.spans if s.page})
    if pages:
        return "p" + ", p".join(str(p) for p in pages)
    return beat.spans[0].block_id[:10]


# -- cards ---------------------------------------------------------------------------------


def render_cards(script: Script) -> str:
    """The retrieval pool (rule RET-05), the hand-off to part two."""
    payload = {
        "schema_version": script.schema_version,
        "doc_id": script.doc_id,
        "profile": script.profile,
        "cards": [c.model_dump(mode="json") for c in script.cards],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def prompt_on_screen(card: Mapping[str, Any]) -> str:
    """The form of a ``cards.json`` question to show a reader, as :func:`answer_on_screen` is."""
    return str(card.get("written_prompt") or card.get("prompt") or "")


def answer_on_screen(card: Mapping[str, Any]) -> str:
    """The form of a ``cards.json`` answer to show a reader (rule NUM-06).

    A card built before ``written_answer`` existed has only the spoken form, and that is shown
    rather than nothing: rebuilding a paper should not be the price of being quizzed on it.
    """
    return str(card.get("written_answer") or card.get("answer") or "")


# -- manifest ------------------------------------------------------------------------------


def render_manifest(
    script: Script,
    doc: Document | None = None,
    elaboration: object | None = None,
) -> str:
    """The audit trail: scores, exposures, spacing, drops, one chunk per beat, and stage 6."""
    chunks = [
        {
            "id": beat.id,
            "type": beat.type.value,
            "at_seconds": round(at, 1),
            "est_seconds": round(beat.est_seconds, 1),
            "pause_after": round(beat.pause_after, 1),
            "sha256": text_sha256(beat.text),
            "generated": beat.generated,
            "rules": beat.rules,
        }
        for beat, at in script.timeline()
        if beat.spoken
    ]
    payload = {
        "schema_version": script.schema_version,
        "doc_id": script.doc_id,
        "generated_at": script.generated_at.isoformat(),
        "source": script.source.model_dump(mode="json"),
        "profile": script.profile,
        "listener": script.listener,
        "duration": {
            "estimated_seconds": round(script.est_seconds, 1),
            "budget_seconds": round(script.budget_seconds, 1),
            "within_budget": script.est_seconds <= script.budget_seconds,
        },
        "structure": {
            "sections": [
                {
                    "id": s.id,
                    "title": s.title,
                    "segments": len(s.segments),
                    "est_seconds": round(s.est_seconds, 1),
                }
                for s in script.sections
            ],
            "beats": len(script.beats()),
            "cards": len(script.cards),
        },
        "concepts": {
            cid: {
                "canonical": c.canonical,
                "difficulty": round(c.difficulty, 3),
                "importance": round(c.importance, 3),
                "budget": round(c.budget, 3),
                "signals": c.signals,
                "exposures": [e.model_dump(mode="json") for e in c.exposures],
            }
            for cid, c in script.registry.items()
            if c.exposures
        },
        "figures": _figure_manifest(doc),
        "schedule": [s.model_dump(mode="json") for s in script.schedule],
        "dropped": [d.model_dump(mode="json") for d in script.dropped],
        "left_out": [p.model_dump(mode="json") for p in script.left_out],
        "notes": script.notes,
        "chunks": chunks,
    }
    if elaboration is not None:
        payload["elaboration"] = _elaboration_manifest(elaboration)
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def _elaboration_manifest(report: object) -> dict[str, Any]:
    """What stage 6 asked for, what it got, and what it cost.

    Typed loosely on purpose: :mod:`mimem.render` is stage 8 and importing stage 6 to name a
    dataclass would tie the renderer to the layer it is meant to be independent of. The fields
    read here are the ones :class:`~mimem.elaborate.ElaborationReport` documents.

    The degradation entries carry their ``kind`` -- not configured, unreachable, refused,
    rejected, over budget -- because that is the whole point of M9 having four of them, and it
    was unreachable from the artefacts until now.
    """
    ledger = getattr(report, "ledger", None)
    degraded = getattr(report, "degraded", []) or []
    rejected = getattr(report, "rejected", []) or []
    return {
        "no_provider": bool(getattr(report, "no_provider", False)),
        "attempted": dict(getattr(report, "attempted", {}) or {}),
        "succeeded": dict(getattr(report, "succeeded", {}) or {}),
        "deterministic": dict(getattr(report, "deterministic", {}) or {}),
        "degraded": [
            {
                "task": d.task,
                "concept": d.concept,
                "kind": getattr(d.kind, "value", str(d.kind)),
                "reason": d.reason,
                "fallback": d.fallback,
            }
            for d in degraded
        ],
        "absences": {
            getattr(k, "value", str(k)): v
            for k, v in (getattr(report, "absences", dict)() or {}).items()
        },
        "rejected": [{"kind": f.kind, "value": f.value, "message": f.message} for f in rejected],
        "cost": {
            "dollars": round(getattr(ledger, "spent", 0.0), 6),
            "calls": getattr(ledger, "calls", 0),
            "cached_reads": getattr(ledger, "cached_reads", 0),
            # What --budget was counting. "calls" means a subscription provider: there is no
            # dollar figure, and `by_task` is the account of what the run used.
            "unit": getattr(ledger, "unit", "dollars"),
            "by_task": dict(getattr(ledger, "by_task", {}) or {}),
        },
    }
