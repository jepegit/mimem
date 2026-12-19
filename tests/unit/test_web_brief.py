"""The brief in the app: offered only with Claude, and refused before a build starts without it."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from web_support import client, upload

from mimem.llm.reach import Check, State

READY = Check("text generation", "claude-code", State.CONFIGURED, "logged in")


def _choice(page: str) -> str:
    return page.split('id="profile-brief"', 1)[1].split(">", 1)[0]


def test_the_brief_can_be_chosen_only_when_claude_can_write_it(tmp_path: Path) -> None:
    ready = client(tmp_path, claude_status=lambda: READY).get("/").text
    assert "data-needs-ai" in _choice(ready) and "disabled" not in _choice(ready)
    assert "disabled" in _choice(client(tmp_path).get("/").text)


def test_a_brief_with_ai_off_is_refused_with_the_fix(tmp_path: Path) -> None:
    app = client(tmp_path, claude_status=lambda: READY)
    response = upload(app, profile="brief", ai="off")
    assert response.status_code == 400
    assert "choose AI on" in response.text
    assert upload(app, profile="brief", ai="on").status_code == 303
