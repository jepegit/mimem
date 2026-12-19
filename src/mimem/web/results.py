"""Reading a finished programme back off disk, for the result page.

Display only: every number here was computed by the pipeline and written to the build directory.
The functions turn those files into the shapes a template wants -- a chapter list from the timing
map, the cuts from the manifest -- and add nothing of their own.
"""

from __future__ import annotations

import io
import json
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mimem.fieldreport import REPORT_JSON, REPORT_MD, FieldReport
from mimem.ir import BeatType, Document, Script
from mimem.recap import RECAP_DIR
from mimem.render import AUDIO_TXT_FILE
from mimem.speak import TIMINGS_FILE

#: Everything the download route will serve, and the label it is offered under. A name not in
#: here is refused before it is joined to a path, which is what makes ``../`` harmless.
DOWNLOADS: dict[str, str] = {
    AUDIO_TXT_FILE: "Plain text for any text-to-speech app",
    "audio.md": "The narration script, as mimem's own engines read it",
    "study.md": "The written companion: sources, pages, exact numbers",
    "cards.json": "Question cards for review",
    "manifest.json": "The audit trail: concepts, spacing, cuts, stage 6",
    "drop-report.md": "Everything triage left out, and the rule for each",
    "audio.mp3": "The narrated programme (MP3)",
    "audio.wav": "The narrated programme (WAV)",
    TIMINGS_FILE: "Where every beat starts in the audio",
    REPORT_MD: "Field report: what may be spoken wrongly, with a brief for a coding agent",
}

#: Where the build writes figure crops, relative to the programme.
FIGURE_DIR = "figures"

#: What the player can be given, smallest first.
PLAYABLE = ("audio.mp3", "audio.wav")

MEDIA_TYPES = {
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".json": "application/json",
    ".md": "text/markdown; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
}


def available_downloads(directory: Path) -> list[tuple[str, str]]:
    """The whitelisted files that exist, in the order they are offered."""
    return [(name, label) for name, label in DOWNLOADS.items() if (directory / name).is_file()]


def zip_bytes(directory: Path, prefix: str) -> bytes:
    """Every available download in one zip, under a folder named for the programme.

    The WAV is left out when there is an MP3: it is the same audio at four times the size.
    """
    names = [name for name, _ in available_downloads(directory)]
    # study.md links these, and its links were broken in every zip that left them out.
    names += [f"{FIGURE_DIR}/{name}" for name in figure_files(directory)]
    if "audio.mp3" in names and "audio.wav" in names:
        names.remove("audio.wav")
    recap = directory / RECAP_DIR
    if (audio := playable(recap)) is not None:
        names += [f"{RECAP_DIR}/{name}" for name in (audio, "study.md")]
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in names:
            archive.write(directory / name, f"{prefix}/{name}")
    return buffer.getvalue()


def playable(directory: Path) -> str | None:
    return next((name for name in PLAYABLE if (directory / name).is_file()), None)


def read_script(directory: Path) -> Script | None:
    path = directory / "script.json"
    return Script.from_json(path.read_bytes()) if path.is_file() else None


def read_document(directory: Path) -> Document | None:
    path = directory / "doc.ir.json"
    return Document.from_json(path.read_bytes()) if path.is_file() else None


def read_manifest(directory: Path) -> dict[str, Any]:
    path = directory / "manifest.json"
    if not path.is_file():
        return {}
    loaded: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return loaded


def read_text(directory: Path, name: str) -> str | None:
    path = directory / name
    return path.read_text(encoding="utf-8") if path.is_file() else None


def _starts(directory: Path) -> dict[str, float]:
    """The second each beat starts at in the audio. Empty when there is none."""
    path = directory / TIMINGS_FILE
    if not path.is_file():
        return {}
    return {
        str(chunk["id"]): float(chunk["start"])
        for chunk in json.loads(path.read_text(encoding="utf-8")).get("chunks", [])
    }


@dataclass(frozen=True)
class Chapter:
    title: str
    start: float


def chapters(script: Script, directory: Path) -> list[Chapter]:
    """One chapter per segment, at the second its first spoken beat starts in the real audio.

    Read from ``timings.json``, which records where each beat *actually* landed, not from the
    script's word-count estimate: on Piper the two differ by tens of seconds over a programme,
    and a chapter link that lands mid-sentence is worse than none.
    """
    starts = _starts(directory)

    def first(beat_ids: list[str]) -> float | None:
        return next((starts[b] for b in beat_ids if b in starts), None)

    groups: list[tuple[str, list[str]]] = [("Opening", [b.id for b in script.opening])]
    for section in script.sections:
        many = len(section.segments) > 1
        for n, segment in enumerate(section.segments, start=1):
            title = f"{section.title} (part {n})" if many else section.title
            groups.append((title, [b.id for b in segment.beats]))
    groups.append(("Review", [b.id for b in script.review]))

    out: list[Chapter] = []
    for title, ids in groups:
        start = first(ids)
        if start is not None:
            out.append(Chapter(title=title, start=start))
    return out


@dataclass(frozen=True)
class Figure:
    """One cropped figure, and when to show it."""

    file: str
    label: str
    caption: str
    alt: str
    page: int | None
    width: int | None
    height: int | None
    #: Second in the audio to show it at. ``None`` without audio, or with nothing to match it to.
    start: float | None
    #: Whether the narration mentions it there. ``False`` means ``start`` is only the passage
    #: nearest the figure in the paper, and the page says so rather than implying a mention.
    mentioned: bool
    #: What Claude said about it, word for word as it is read aloud.
    described: str | None = None


def figure_files(directory: Path) -> list[str]:
    """The image files this build recorded and wrote, which are the only ones ever served."""
    names = [Path(str(f.get("path", ""))).name for f in read_manifest(directory).get("figures", [])]
    return [n for n in dict.fromkeys(names) if n and (directory / FIGURE_DIR / n).is_file()]


def figures(directory: Path, script: Script | None, doc: Document | None) -> list[Figure]:
    """Every figure in the paper's order, each with the moment the player should show it."""
    available = set(figure_files(directory))
    order = {block.id: n for n, block in enumerate(doc.blocks)} if doc else {}
    captions = {block.id: block.text for block in doc.blocks} if doc else {}
    beats = _timed_beats(script, directory) if script else []
    described = _descriptions(script) if script else {}

    # Keyed by file: before crops had unique names, two captions could claim one, and the last
    # one written is the one in the picture.
    found: dict[str, Figure] = {}
    for entry in read_manifest(directory).get("figures", []):
        file = Path(str(entry.get("path", ""))).name
        if file not in available:
            continue
        block_id = str(entry.get("block_id", ""))
        start, mentioned = _moment(block_id, entry.get("references", []), beats, order)
        label = f"{str(entry.get('label') or 'figure').title()} {entry.get('number') or ''}".strip()
        found.pop(file, None)
        found[file] = Figure(
            file=file,
            label=label,
            caption=captions.get(block_id) or str(entry.get("subject") or ""),
            alt=str(entry.get("subject") or "") or label,
            page=entry.get("page"),
            width=entry.get("width"),
            height=entry.get("height"),
            start=start,
            mentioned=mentioned,
            described=described.get(block_id),
        )
    return list(found.values())


def _descriptions(script: Script) -> dict[str, str]:
    """Caption block to the spoken description, for the figures a model described."""
    return {
        span.block_id: beat.text
        for beat in script.beats()
        if beat.type is BeatType.FIGURE and beat.provenance is not None
        for span in beat.spans
    }


def _timed_beats(script: Script, directory: Path) -> list[tuple[float, set[str], bool]]:
    """``(start, source blocks, announces a figure)`` for the narration, in spoken order.

    Only the beats that follow the paper. The opening, the review and the glosses take their
    evidence from anywhere in it: a gloss in the introduction cited a sentence about figure 5,
    and the figure came up before figure 1.
    """
    announcing = {BeatType.FIGURE, BeatType.TABLE}
    starts = _starts(directory)
    return [
        (
            starts[beat.id],
            {span.block_id for span in beat.spans},
            beat.type in announcing,
        )
        for section in script.sections
        for segment in section.segments
        for beat in segment.beats
        if beat.id in starts and beat.type in {BeatType.EXPOSITION, *announcing}
    ]


def _moment(
    block_id: str,
    references: list[str],
    beats: list[tuple[float, set[str], bool]],
    order: dict[str, int],
) -> tuple[float | None, bool]:
    """When to show a figure: where it is announced, else its nearest passage."""
    for start, blocks, announces in beats:
        if announces and block_id in blocks:
            return start, True
    # A skim programme announces no figures, so fall back on the paper: the sentence that refers
    # to the figure if one was kept, otherwise whatever is closest to its caption.
    for start, blocks, _ in beats:
        if blocks.intersection(references):
            return start, False
    if block_id not in order:
        return None, False
    here = order[block_id]
    near = [
        (min(abs(order[b] - here) for b in blocks if b in order), start)
        for start, blocks, _ in beats
        if any(b in order for b in blocks)
    ]
    return (min(near)[1], False) if near else (None, False)


@dataclass(frozen=True)
class Line:
    beat_id: str
    type: str
    text: str


def script_lines(script: Script) -> list[Line]:
    """The spoken beats in order: the text of ``audio.md``, one clickable line per beat."""
    return [Line(b.id, b.type.value, b.text.strip()) for b in script.beats() if b.text.strip()]


def degraded(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    """Stage 6's degraded tasks, as the manifest records them (empty in local mode)."""
    section = manifest.get("elaboration") or {}
    found: list[dict[str, Any]] = section.get("degraded", [])
    return found


def read_field_report(directory: Path) -> FieldReport | None:
    """The field report the job wrote, or ``None`` if there is none (or it cannot be read)."""
    path = directory / REPORT_JSON
    if not path.is_file():
        return None
    try:
        return FieldReport.from_json(path.read_bytes())
    except (ValueError, TypeError):
        # Written by an older version with a different shape. The .md is still offered.
        return None
