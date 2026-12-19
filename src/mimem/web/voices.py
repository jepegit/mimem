"""The voices the upload form offers: the server's own, other Piper voices, and ElevenLabs.

The form sends back a short value and :meth:`VoiceList.find` looks it up here, so an engine name
or a file path from a request never reaches an engine. Listing is all this does; making speech is
still :func:`mimem.speak.speak_programme`.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

from mimem.speak import EngineError
from mimem.web.settings import WebSettings

#: The form value for "whatever this server is set up with".
DEFAULT = "default"


@dataclass(frozen=True)
class VoiceChoice:
    value: str
    label: str
    #: The ``<optgroup>`` it is listed under.
    group: str
    engine: str
    #: What the engine is given: a path for Piper, an id for ElevenLabs. ``None`` is its default.
    voice: str | None = None


@dataclass(frozen=True)
class VoiceList:
    choices: list[VoiceChoice] = field(default_factory=list)
    #: ``ready``, ``no key`` or ``failed``. A key that was refused must not look like no key.
    elevenlabs: str = "no key"
    elevenlabs_error: str | None = None

    def find(self, value: str) -> VoiceChoice | None:
        return next((c for c in self.choices if c.value == value), None)

    @property
    def groups(self) -> list[tuple[str, list[VoiceChoice]]]:
        names = dict.fromkeys(c.group for c in self.choices)
        return [(name, [c for c in self.choices if c.group == name]) for name in names]


def list_voices(settings: WebSettings) -> VoiceList:
    """Every voice this server can use now. Asks ElevenLabs, so callers should cache it."""
    choices = [_default(settings), *_other_piper_voices(settings)]
    try:
        found = settings.elevenlabs_voices()
    except EngineError as exc:
        return VoiceList(choices, "failed", str(exc))
    if found is None:
        return VoiceList(choices)
    for voice in sorted(found, key=lambda v: v.name.lower()):
        label = voice.name or voice.id
        if voice.locale:
            label += f" ({voice.locale})"
        choices.append(
            VoiceChoice(f"elevenlabs:{voice.id}", label, "ElevenLabs", "elevenlabs", voice.id)
        )
    return VoiceList(choices, "ready")


def _default(settings: WebSettings) -> VoiceChoice:
    if settings.engine == "piper":
        label = Path(settings.piper_voice).stem if settings.piper_voice else "Piper's default"
        return VoiceChoice(DEFAULT, label, "Piper (on this machine)", "piper", settings.piper_voice)
    label = "Silence of the right length" if settings.engine == "silent" else "Default voice"
    return VoiceChoice(DEFAULT, label, f"Server default ({settings.engine})", settings.engine)


def _other_piper_voices(settings: WebSettings) -> list[VoiceChoice]:
    """Piper voices in the same folder as the configured one, so adding a voice is a download."""
    if not settings.piper_voice or (settings.engine != "piper" and not shutil.which("piper")):
        return []
    configured = Path(settings.piper_voice)
    return [
        VoiceChoice(f"piper:{path.stem}", path.stem, "Piper (on this machine)", "piper", str(path))
        for path in sorted(configured.parent.glob("*.onnx"))
        if settings.engine != "piper" or path != configured
    ]
