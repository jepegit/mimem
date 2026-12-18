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
from mimem.ir import Document, Script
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
    if "audio.mp3" in names and "audio.wav" in names:
        names.remove("audio.wav")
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
    path = directory / TIMINGS_FILE
    if not path.is_file():
        return []
    starts = {
        str(chunk["id"]): float(chunk["start"])
        for chunk in json.loads(path.read_text(encoding="utf-8")).get("chunks", [])
    }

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
