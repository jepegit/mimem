"""What the web app reads from its environment, read once at start-up.

Everything here is a plain value so a test can build a :class:`WebSettings` by hand, pointed at a
temporary directory, with a fake Claude status, and never touch the real environment.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from mimem.literature import Fetch, SearchConfig, http_get
from mimem.llm.reach import Check
from mimem.speak import PIPER_VOICE_ENV, EngineError, Voice, create

#: Where programmes, uploads and the review log live.
DATA_ENV = "MIMEM_DATA"
DEFAULT_DATA = Path("mimem-data")

#: Which speech engine makes the MP3: ``piper``, ``silent``, or any other ``mimem speak`` engine.
ENGINE_ENV = "MIMEM_ENGINE"

#: The ElevenLabs account to offer voices from, and the model that reads with them.
ELEVENLABS_KEY_ENV = "ELEVENLABS_API_KEY"
ELEVENLABS_MODEL_ENV = "MIMEM_ELEVENLABS_MODEL"

#: Flash rather than the engine's own default: a programme is tens of thousands of characters,
#: and Flash costs half as many credits for each.
DEFAULT_ELEVENLABS_MODEL = "eleven_flash_v2_5"

#: The upload cap from the goal's definition of done (check 2).
MAX_UPLOAD_BYTES = 50 * 1024 * 1024

#: What the upload form accepts. Matches the ingest adapters; EPUB also needs the ``epub`` extra,
#: and a build without it fails with the adapter's own message rather than being refused here.
ACCEPTED_EXTENSIONS = (".pdf", ".epub", ".md", ".markdown", ".txt")

#: A modest default cap on Claude calls per build. A paper's elaboration is dozens of calls and on
#: a subscription each one counts against the plan's usage limits (PLAN-app, "Usage limits").
DEFAULT_CALL_BUDGET = 60


def default_engine() -> str:
    """Piper when it is installed, otherwise silence of the right length.

    Silence rather than an error: the silent engine still produces a programme with the true
    structure and timing, so the player and its chapter links work, and the settings page says
    why there is no voice.
    """
    return "piper" if shutil.which("piper") else "silent"


def _claude_status() -> Check:
    # Imported when asked, not at module scope: the status check runs a subprocess, and nothing
    # should happen at import time.
    from mimem.llm.claude_code import status

    return status()


def _elevenlabs_voices() -> list[Voice] | None:
    """The voices on the account, or ``None`` without a key. Raises ``EngineError`` otherwise."""
    if not os.environ.get(ELEVENLABS_KEY_ENV):
        return None
    try:
        return create("elevenlabs").voices()
    except (OSError, ValueError) as exc:
        # A read timeout or a proxy's HTML page instead of JSON: the upload page must still load.
        raise EngineError(f"could not list the ElevenLabs voices: {exc}") from exc


@dataclass(frozen=True)
class WebSettings:
    data_dir: Path
    engine: str
    piper_voice: str | None = None
    max_upload_bytes: int = MAX_UPLOAD_BYTES
    default_budget: int = DEFAULT_CALL_BUDGET
    #: Whether the job worker runs in a background thread. Tests turn it off and drive the
    #: queue themselves, so a build finishes before the assertion rather than racing it.
    background: bool = True
    #: Is Claude usable? Injected so tests never run the real ``claude`` binary.
    claude_status: Callable[[], Check] = field(default=_claude_status)
    elevenlabs_model: str = DEFAULT_ELEVENLABS_MODEL
    #: Injected for the same reason: tests never reach the network.
    elevenlabs_voices: Callable[[], list[Voice] | None] = field(default=_elevenlabs_voices)
    #: The paper search page: optional contact email and keys, and the HTTP call, which tests
    #: replace so that no search reaches the network.
    search_config: SearchConfig = field(default_factory=SearchConfig)
    literature_fetch: Fetch = field(default=http_get)

    @classmethod
    def from_env(
        cls, environ: Mapping[str, str] | None = None, *, data_dir: Path | None = None
    ) -> WebSettings:
        env = os.environ if environ is None else environ
        return cls(
            data_dir=(data_dir or Path(env.get(DATA_ENV) or DEFAULT_DATA)).expanduser(),
            engine=env.get(ENGINE_ENV) or default_engine(),
            piper_voice=env.get(PIPER_VOICE_ENV) or None,
            elevenlabs_model=env.get(ELEVENLABS_MODEL_ENV) or DEFAULT_ELEVENLABS_MODEL,
            search_config=SearchConfig.from_env(env),
        )
