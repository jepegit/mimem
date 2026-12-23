"""Adding keys on the settings page. Every key here is made up, and nothing reaches the network."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")

from web_support import build, client

from mimem.llm.claude_code import ClaudeCodeClient
from mimem.llm.providers import make_live_client
from mimem.llm.reach import Check, State
from mimem.speak import EngineError, SilentEngine, Voice
from mimem.web import WebSettings, create_app, jobs
from mimem.web import app as web_app
from mimem.web import settings as web_settings
from mimem.web.keys import (
    CLAUDE,
    CONTACT_EMAIL,
    ELEVENLABS,
    KEYS_FILE,
    OPENALEX,
    SEMANTIC_SCHOLAR,
    KeyRefusedError,
    KeyStore,
    tidy,
)

TOKEN = "sk-ant-oat01-made-up-for-a-test-WXYZ"
ELEVEN = "sk_made_up_for_a_test_0123456789"
ALICE = Voice(id="alice-id", name="Alice")


def _save(app: Any, name: str, value: str, **headers: str) -> Any:
    return app.post(
        f"/settings/keys/{name}", data={"value": value}, headers=headers, follow_redirects=False
    )


# -- the store ---------------------------------------------------------------------------------


def test_a_saved_key_wins_and_removing_it_goes_back_to_the_environment(tmp_path: Path) -> None:
    keys = KeyStore(tmp_path / KEYS_FILE, {CLAUDE: "from-the-environment-1234"})
    keys.save(CLAUDE, TOKEN)
    assert keys.get(CLAUDE) == keys.environ()[CLAUDE] == TOKEN
    assert KeyStore(tmp_path / KEYS_FILE, {}).get(CLAUDE) == TOKEN, "it survives a restart"
    keys.remove(CLAUDE)
    assert keys.get(CLAUDE) == "from-the-environment-1234"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such permission bits")
def test_only_the_owner_can_read_the_file(tmp_path: Path) -> None:
    KeyStore(tmp_path / KEYS_FILE, {}).save(CLAUDE, TOKEN)
    assert (tmp_path / KEYS_FILE).stat().st_mode & 0o777 == 0o600


def test_a_damaged_file_is_no_keys_rather_than_a_broken_app(tmp_path: Path) -> None:
    (tmp_path / KEYS_FILE).write_text('{"half', encoding="utf-8")
    assert KeyStore(tmp_path / KEYS_FILE, {}).get(CLAUDE) is None


def test_a_token_copied_with_its_line_break_is_mended() -> None:
    assert tidy(CLAUDE, f" {TOKEN[:20]}\r\n{TOKEN[20:]}\n") == TOKEN


@pytest.mark.parametrize(
    ("name", "pasted", "why"),
    [
        (CLAUDE, "  ", "Paste a key"),
        (CLAUDE, "short", "look like a key"),
        (CLAUDE, "nøkkel-som-ikke-er-en-nøkkel", "look like a key"),
        (CLAUDE, "sk-ant-api03-made-up-for-a-test", "billed per use"),
        (ELEVENLABS, TOKEN, "Claude key"),
        (SEMANTIC_SCHOLAR, TOKEN, "Semantic Scholar API key"),
        (OPENALEX, "too-short", "look like a key"),
        (CONTACT_EMAIL, " ", "Type your email"),
        (CONTACT_EMAIL, "me at example.org", "email address"),
        (CONTACT_EMAIL, "me@localhost", "email address"),
        (CONTACT_EMAIL, "a@b@example.org", "email address"),
    ],
)
def test_what_cannot_be_the_key_is_refused(name: str, pasted: str, why: str) -> None:
    with pytest.raises(KeyRefusedError, match=why):
        tidy(name, pasted)


# -- the page ----------------------------------------------------------------------------------


def test_the_value_never_comes_back(tmp_path: Path) -> None:
    app = client(tmp_path)
    assert "Not set." in app.get("/settings").text
    assert _save(app, CLAUDE, TOKEN).status_code == 303
    page = app.get("/settings").text
    assert TOKEN not in page and "ending in <code>WXYZ</code>" in page
    assert "Not tested yet." in page
    refused = _save(app, CLAUDE, "sk-ant-api03-do-not-repeat-this")
    assert refused.status_code == 400
    assert "billed per use" in refused.text and "do-not-repeat-this" not in refused.text
    assert json.loads((tmp_path / KEYS_FILE).read_text(encoding="utf-8")) == {CLAUDE: TOKEN}
    app.post(f"/settings/keys/{CLAUDE}/remove")
    assert "WXYZ" not in app.get("/settings").text


def test_the_find_papers_settings_are_accepted() -> None:
    assert tidy(CONTACT_EMAIL, " me@example.org\n") == "me@example.org"
    assert tidy(OPENALEX, "openalex-made-up1") == "openalex-made-up1", "16 characters will do"
    assert tidy(SEMANTIC_SCHOLAR, ELEVEN) == ELEVEN


def test_the_contact_email_is_shown_whole_and_keys_are_not(tmp_path: Path) -> None:
    app = client(tmp_path)
    page = app.get("/settings").text
    assert "For Find papers" in page and 'type="email"' in page
    _save(app, CONTACT_EMAIL, "me@example.org")
    _save(app, SEMANTIC_SCHOLAR, ELEVEN)
    page = app.get("/settings").text
    assert "Saved here</strong>: <code>me@example.org</code>" in page
    assert ELEVEN not in page and "ending in <code>6789</code>" in page
    # The search page reports an index that refuses a key, so these have no Test button.
    assert f'formaction="/settings/keys/{CONTACT_EMAIL}/test"' not in page
    assert f'formaction="/settings/keys/{SEMANTIC_SCHOLAR}/test"' not in page
    assert app.post(f"/settings/keys/{SEMANTIC_SCHOLAR}/test").status_code == 404
    assert json.loads((tmp_path / KEYS_FILE).read_text(encoding="utf-8")) == {
        CONTACT_EMAIL: "me@example.org",
        SEMANTIC_SCHOLAR: ELEVEN,
    }


def test_another_website_cannot_change_or_test_a_key(tmp_path: Path) -> None:
    app = client(tmp_path)
    for origin in ("https://evil.example", "null"):
        assert _save(app, ELEVENLABS, ELEVEN, origin=origin).status_code == 403
        for action in ("test", "remove"):
            url = f"/settings/keys/{ELEVENLABS}/{action}"
            assert app.post(url, headers={"origin": origin}).status_code == 403
    assert not (tmp_path / KEYS_FILE).exists()
    assert _save(app, ELEVENLABS, ELEVEN, origin="http://testserver").status_code == 303


def test_a_key_the_app_does_not_use_is_not_accepted(tmp_path: Path) -> None:
    assert _save(client(tmp_path), "PATH", "/somewhere/else/entirely").status_code == 404


# -- taking effect -----------------------------------------------------------------------------


def test_a_saved_key_is_used_without_a_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    used: list[str | None] = []

    class Eleven(SilentEngine):
        def voices(self) -> list[Voice]:
            return [ALICE]

    def fake_create(name: str, options: Any = None) -> Any:
        used.append(options.api_key if name == "elevenlabs" else None)
        return Eleven()

    monkeypatch.setattr(web_settings, "create", fake_create)
    monkeypatch.setattr(jobs, "create", fake_create)
    real = WebSettings.from_env({"MIMEM_ENGINE": "silent"}, data_dir=tmp_path)
    app = client(tmp_path, keys=real.keys, elevenlabs_voices=real.elevenlabs_voices)
    assert "Alice" not in app.get("/").text  # and the empty list is now cached
    _save(app, ELEVENLABS, ELEVEN)
    assert "Alice" in app.get("/").text
    build(app, voice="elevenlabs:alice-id")
    assert used and set(used) == {ELEVEN}


def test_the_token_reaches_claude_and_no_api_key_does(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("mimem.llm.claude_code.shutil.which", lambda _: "claude")
    settings = WebSettings.from_env({"ANTHROPIC_API_KEY": "not-this"}, data_dir=tmp_path)
    settings.keys.save(CLAUDE, TOKEN)
    assert settings.claude_status().state is State.CONFIGURED
    made = make_live_client("claude-code", environ=settings.keys.environ())
    assert isinstance(made, ClaudeCodeClient)
    assert made._environ is not None and made._environ[CLAUDE] == TOKEN
    assert create_app(settings) is not None


# -- the test button ---------------------------------------------------------------------------


def test_testing_the_claude_token_asks_claude(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ready = Check("text generation", "claude-code", State.CONFIGURED, "token configured")
    asked: list[str] = []

    def probe(check: Check, *, environ: Any) -> Check:
        asked.append(environ[CLAUDE])
        return Check(check.group, check.name, State.NOT_LOGGED_IN, f"401 for {environ[CLAUDE]}")

    monkeypatch.setattr(web_app, "probe", probe)
    app = client(tmp_path, claude_status=lambda: ready)
    _save(app, CLAUDE, TOKEN)
    url = f"/settings/keys/{CLAUDE}/test"
    fragment = app.post(url, headers={"HX-Request": "true"}).text
    assert asked == [TOKEN]
    assert fragment.lstrip().startswith("<section") and "Does not work: 401" in fragment
    assert TOKEN not in fragment, "an error message that quotes the key must not show it"
    _save(app, CLAUDE, TOKEN + "2")
    assert "Not tested yet." in app.get("/settings").text, "that result was for the old one"


def test_testing_the_elevenlabs_key_lists_the_voices(tmp_path: Path) -> None:
    answers: list[Any] = [[ALICE]]

    def voices() -> Any:
        if isinstance(answers[0], Exception):
            raise answers[0]
        return answers[0]

    app = client(tmp_path, elevenlabs_voices=voices)
    url = f"/settings/keys/{ELEVENLABS}/test"
    assert app.post(url).status_code == 409, "there is nothing to test yet"
    _save(app, ELEVENLABS, ELEVEN)
    assert "Works: it can list 1 voice" in app.post(url).text
    answers[0] = EngineError('elevenlabs rejected the key (401): {"detail": "no"}')
    assert "Does not work: elevenlabs rejected the key (401)</span>" in app.post(url).text
