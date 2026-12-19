"""Keys a person adds on the settings page, so that nobody has to edit a ``.env`` file.

They are kept in one file in the data directory, readable only by the account the app runs as
where the system supports that. The file is plain text, as ``.env`` is: the app has to read the
keys unattended, so encrypting them would mean keeping the password beside them.

**A key saved here wins over the environment**, the opposite of :mod:`mimem.env`. There, a file
edited last month must not beat what somebody just typed in their shell. Here, the page is what
somebody just typed, and saving a key that then did nothing would be the afternoon nobody enjoys.

**A value never goes back to the browser.** The page gets :attr:`KeyState.ending` and no more.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("mimem.web")

CLAUDE = "CLAUDE_CODE_OAUTH_TOKEN"
ELEVENLABS = "ELEVENLABS_API_KEY"

#: The file in the data directory.
KEYS_FILE = "keys.json"

#: Shorter is a slip of the clipboard, and its last four characters would be too much of it.
MIN_LENGTH = 20
MAX_LENGTH = 1000


class KeyRefusedError(ValueError):
    """What was pasted cannot be this key. The message is for the page and never quotes it."""


@dataclass(frozen=True)
class KeyKind:
    """A key this app uses. One it does not use is not offered: saving it would do nothing."""

    name: str
    label: str
    does: str


KINDS = (
    KeyKind(CLAUDE, "Claude token", "Turns AI on, using your Claude subscription."),
    KeyKind(ELEVENLABS, "ElevenLabs API key", "Adds the voices on your ElevenLabs account."),
)


@dataclass(frozen=True)
class KeyState:
    kind: KeyKind
    #: ``saved`` (on the settings page), ``environment`` or ``none``.
    source: str
    ending: str = ""
    #: Whether the environment has one too, which is what removing the saved one goes back to.
    in_environment: bool = False


def tidy(name: str, pasted: str) -> str:
    """The key in what was pasted, or :class:`KeyRefusedError` saying what is wrong with it."""
    # All white space, not just the ends: `claude setup-token` prints a token longer than a
    # terminal line, and copying it brings the line break along.
    value = "".join(pasted.split())
    if not value:
        raise KeyRefusedError("Paste a key first.")
    if not MIN_LENGTH <= len(value) <= MAX_LENGTH or not (value.isascii() and value.isprintable()):
        raise KeyRefusedError("That does not look like a key. Copy it again, and only the key.")
    if name == CLAUDE and value.startswith("sk-ant-api"):
        raise KeyRefusedError(
            "That is an Anthropic API key, which is billed per use. The app uses a subscription "
            "token instead: run `claude setup-token` and paste what it prints."
        )
    if name == ELEVENLABS and value.startswith("sk-ant-"):
        raise KeyRefusedError("That is a Claude key. This box is for an ElevenLabs key.")
    return value


class KeyStore:
    """The saved keys over the environment's. Read on every use, so a change needs no restart."""

    def __init__(self, path: Path, environ: Mapping[str, str] | None = None) -> None:
        self.path = path
        self._environ = os.environ if environ is None else environ
        self._lock = threading.Lock()

    def get(self, name: str) -> str | None:
        return self._saved().get(name) or self._environ.get(name) or None

    def environ(self) -> dict[str, str]:
        """The environment with the saved keys in it, for a program the app starts."""
        return {**self._environ, **self._saved()}

    def states(self) -> list[KeyState]:
        saved = self._saved()
        out = []
        for kind in KINDS:
            outside = self._environ.get(kind.name) or ""
            value = saved.get(kind.name) or outside
            source = "saved" if kind.name in saved else "environment" if outside else "none"
            ending = value[-4:] if len(value) >= MIN_LENGTH else ""
            out.append(KeyState(kind, source, ending, bool(outside)))
        return out

    def save(self, name: str, value: str) -> None:
        with self._lock:
            self._write({**self._saved(), name: value})

    def remove(self, name: str) -> None:
        with self._lock:
            self._write({k: v for k, v in self._saved().items() if k != name})

    def _saved(self) -> dict[str, str]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            # The type only: a JSON error can quote the line it failed on.
            log.warning("cannot read %s (%s); using no saved keys", self.path, type(exc).__name__)
            return {}
        known = {kind.name for kind in KINDS}
        items = raw.items() if isinstance(raw, dict) else ()
        return {k: v for k, v in items if k in known and isinstance(v, str) and v}

    def _write(self, keys: dict[str, str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # mkstemp makes the file 0600 from the start, so there is no moment when others can read
        # it, and the rename means a crash leaves the old file rather than half of the new one.
        handle, temporary = tempfile.mkstemp(dir=self.path.parent, prefix=".keys-")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                json.dump(keys, out)
            Path(temporary).replace(self.path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
