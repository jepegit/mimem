"""A script to a playable file on disk, the way every front end does it.

``mimem speak``, ``mimem build --speak`` and the web app all do the same three things: synthesise,
write the WAV and its timing map, and optionally convert to MP3. ``speak`` and ``build`` had
already drifted once over the last step (``build`` had no ``--format`` until M12), so the
sequence lives here and the callers differ only in how they report it.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from mimem.ir import Script
from mimem.speak.assemble import Progress, Synthesis, synthesize
from mimem.speak.encode import ConversionError, OutputFormat, to_mp3
from mimem.speak.engine import Engine


@dataclass(slots=True)
class SpokenProgramme:
    """What was written, and whether the MP3 the caller asked for exists."""

    synthesis: Synthesis
    #: The WAV and the timing map, in that order.
    written: list[Path]
    #: The MP3, when one was asked for and made.
    mp3: Path | None = None
    #: Why an MP3 that was asked for is missing. A missing ffmpeg is a smaller result, never a
    #: failed run: the WAV is already on disk and is what ``timings.json`` describes.
    mp3_error: str | None = None

    @property
    def wav(self) -> Path:
        return self.written[0]

    @property
    def playable(self) -> Path:
        """The smallest file a player can be given."""
        return self.mp3 or self.wav


def check_format(audio_format: str) -> OutputFormat:
    """The container a caller asked for, or a ``ValueError`` naming the ones that exist."""
    try:
        return OutputFormat(audio_format)
    except ValueError:
        raise ValueError(f"unknown format {audio_format!r}; use wav or mp3") from None


def speak_programme(
    script: Script,
    engine: Engine,
    out_dir: Path,
    *,
    audio_format: str = "wav",
    use_cache: bool = True,
    progress: Progress | None = None,
) -> SpokenProgramme:
    """Synthesise ``script`` into ``out_dir`` and, for ``audio_format="mp3"``, convert it.

    Raises :class:`ValueError` for an unknown format -- before synthesising, so a typo does not
    cost a full synthesis first -- and lets the engine's and the assembler's own errors through.
    """
    container = check_format(audio_format)
    synthesis = synthesize(script, engine, out_dir=out_dir, use_cache=use_cache, progress=progress)
    written = synthesis.write(out_dir)
    spoken = SpokenProgramme(synthesis=synthesis, written=written)
    if container is OutputFormat.MP3:
        try:
            spoken.mp3 = to_mp3(spoken.wav)
        except ConversionError as exc:
            spoken.mp3_error = str(exc)
    return spoken
