"""Keys a person adds on the settings page, so that nobody has to edit a ``.env`` file.

They are kept in one file in the data directory, readable only by the account the app runs as
where the system supports that. The file is plain text, as ``.env`` is: the app has to read the
keys unattended, so encrypting them would mean keeping the password beside them.

**A key saved here wins over the environment**, the opposite of :mod:`mimem.env`. There, a file
edited last month must not beat what somebody just typed in their shell. Here, the page is what
somebody just typed, and saving a key that then did nothing would be the afternoon nobody enjoys.

**A key never goes back to the browser.** The page gets :attr:`KeyState.ending` and no more.
The contact email for Find papers is kept the same way but is no secret, so the page shows it
whole, where a typo can be seen.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from mimem.literature import CONTACT_EMAIL_ENV, OPENALEX_KEY_ENV, SEMANTIC_SCHOLAR_KEY_ENV

log = logging.getLogger("mimem.web")

CLAUDE = "CLAUDE_CODE_OAUTH_TOKEN"
ELEVENLABS = "ELEVENLABS_API_KEY"
OPENALEX = OPENALEX_KEY_ENV
SEMANTIC_SCHOLAR = SEMANTIC_SCHOLAR_KEY_ENV
CONTACT_EMAIL = CONTACT_EMAIL_ENV

#: The file in the data directory.
KEYS_FILE = "keys.json"

#: Shorter is a slip of the clipboard, and its last four characters would be too much of it.
MIN_LENGTH = 20
MAX_LENGTH = 1000

#: Enough to catch a slip, not a full check: the address is only ever passed on to Unpaywall
#: and OpenAlex, and a wrong one shows as Unpaywall refusing it.
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
MAX_EMAIL_LENGTH = 254


class KeyRefusedError(ValueError):
    """What was pasted cannot be this key. The message is for the page and never quotes it."""


@dataclass(frozen=True)
class KeyKind:
    """A key this app uses. One it does not use is not offered: saving it would do nothing."""

    name: str
    label: str
    does: str
    #: A secret is shown only by its last four characters. The contact email is not one.
    secret: bool = True
    #: Whether the settings page has a Test button for it.
    testable: bool = True
    #: Shorter is refused. OpenAlex does not say how long its keys are, so it is trusted more.
    min_length: int = MIN_LENGTH


KINDS = (
    KeyKind(CLAUDE, "Claude token", "Turns AI on, using your Claude subscription."),
    KeyKind(ELEVENLABS, "ElevenLabs API key", "Adds the voices on your ElevenLabs account."),
    # Find papers. Searching works without these, and the search page reports an index that
    # refuses a key, so they have no Test button of their own.
    KeyKind(
        OPENALEX,
        "OpenAlex API key",
        "Lets Find papers search OpenAlex beyond its small daily allowance without a key.",
        testable=False,
        min_length=16,
    ),
    KeyKind(
        SEMANTIC_SCHOLAR,
        "Semantic Scholar API key",
        "Gives Find papers a higher rate limit with Semantic Scholar.",
        testable=False,
    ),
    KeyKind(
        CONTACT_EMAIL,
        "Contact email",
        "Lets Find papers ask Unpaywall for free copies of paywalled papers. It is also sent to "
        "OpenAlex as a contact address. It is sent nowhere else.",
        secret=False,
        testable=False,
    ),
)
KINDS_BY_NAME = {kind.name: kind for kind in KINDS}


@dataclass(frozen=True)
class KeyState:
    kind: KeyKind
    #: ``saved`` (on the settings page), ``environment`` or ``none``.
    source: str
    ending: str = ""
    #: The whole value, only for a kind that is not a secret.
    shown: str = ""
    #: Whether the environment has one too, which is what removing the saved one goes back to.
    in_environment: bool = False


def tidy(name: str, pasted: str) -> str:
    """The key in what was pasted, or :class:`KeyRefusedError` saying what is wrong with it."""
    # All white space, not just the ends: `claude setup-token` prints a token longer than a
    # terminal line, and copying it brings the line break along.
    value = "".join(pasted.split())
    if name == CONTACT_EMAIL:
        if not value:
            raise KeyRefusedError("Type your email first.")
        if len(value) > MAX_EMAIL_LENGTH or not _EMAIL.fullmatch(value):
            raise KeyRefusedError("That does not look like an email address.")
        return value
    if not value:
        raise KeyRefusedError("Paste a key first.")
    shortest = KINDS_BY_NAME[name].min_length if name in KINDS_BY_NAME else MIN_LENGTH
    if not shortest <= len(value) <= MAX_LENGTH or not (value.isascii() and value.isprintable()):
        raise KeyRefusedError("That does not look like a key. Copy it again, and only the key.")
    if name == CLAUDE and value.startswith("sk-ant-api"):
        raise KeyRefusedError(
            "That is an Anthropic API key, which is billed per use. The app uses a subscription "
            "token instead: run `claude setup-token` and paste what it prints."
        )
    if name != CLAUDE and value.startswith("sk-ant-"):
        label = KINDS_BY_NAME[name].label if name in KINDS_BY_NAME else "another key"
        raise KeyRefusedError(f"That is a Claude key. This box is for the {label}.")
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
            if kind.secret:
                ending = value[-4:] if len(value) >= kind.min_length else ""
                out.append(KeyState(kind, source, ending, "", bool(outside)))
            else:
                out.append(KeyState(kind, source, "", value, bool(outside)))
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
