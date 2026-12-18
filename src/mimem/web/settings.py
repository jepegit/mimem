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

from mimem.llm.reach import Check

#: Where programmes, uploads and the review log live.
DATA_ENV = "MIMEM_DATA"
DEFAULT_DATA = Path("mimem-data")

#: Which speech engine makes the MP3: ``piper``, ``silent``, or any other ``mimem speak`` engine.
ENGINE_ENV = "MIMEM_ENGINE"

#: The Piper voice model (``.onnx``). Piper's voice *is* its model file.
PIPER_VOICE_ENV = "MIMEM_PIPER_VOICE"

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

    @classmethod
    def from_env(
        cls, environ: Mapping[str, str] | None = None, *, data_dir: Path | None = None
    ) -> WebSettings:
        env = os.environ if environ is None else environ
        return cls(
            data_dir=(data_dir or Path(env.get(DATA_ENV) or DEFAULT_DATA)).expanduser(),
            engine=env.get(ENGINE_ENV) or default_engine(),
            piper_voice=env.get(PIPER_VOICE_ENV) or None,
        )
