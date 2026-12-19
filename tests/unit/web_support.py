"""Shared set-up for the web app tests: an app on a temporary data directory, no network.

Not a conftest, so the base install (without the ``web`` extra) never imports FastAPI: each web
test module calls ``pytest.importorskip("fastapi")`` before importing this.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from mimem.llm.reach import Check, State

try:
    from fastapi.testclient import TestClient
except (ImportError, RuntimeError):  # pragma: no cover - the test client needs httpx2
    pytest.skip("the FastAPI test client is not installed", allow_module_level=True)

from mimem.web import WebSettings, create_app
from mimem.web.keys import KEYS_FILE, KeyStore

PAPER = Path(__file__).resolve().parents[1] / "fixtures" / "docs" / "synthetic-paper.pdf"

#: What `claude_code.status()` says on a machine without the CLI. Injected so no test ever runs
#: the real binary, whatever is on the PATH of the machine running the suite.
UNAVAILABLE = Check(
    "text generation",
    "claude-code",
    State.NOT_INSTALLED,
    "the `claude` command is not on PATH",
    "npm install -g @anthropic-ai/claude-code",
)


def settings(data_dir: Path, **overrides: Any) -> WebSettings:
    values: dict[str, Any] = {
        "data_dir": data_dir,
        "engine": "silent",
        "background": False,
        # No environment, so a key on the machine running the suite is never read or used.
        "keys": KeyStore(data_dir / KEYS_FILE, {}),
        "claude_status": lambda: UNAVAILABLE,
        "elevenlabs_voices": lambda: None,
    }
    values.update(overrides)
    return WebSettings(**values)


def client(data_dir: Path, **overrides: Any) -> TestClient:
    return TestClient(create_app(settings(data_dir, **overrides)))


def upload(
    test_client: TestClient, path: Path = PAPER, name: str | None = None, **form: str
) -> Any:
    with path.open("rb") as handle:
        return test_client.post(
            "/upload",
            files={"file": (name or path.name, handle, "application/octet-stream")},
            data={"profile": "study", **form},
            follow_redirects=False,
        )


def build(test_client: TestClient, path: Path = PAPER, **form: str) -> str:
    """Upload and run the queued build in this thread. Returns the programme id."""
    response = upload(test_client, path, **form)
    assert response.status_code == 303, response.text
    job_id = str(response.headers["location"]).rsplit("/", 1)[-1]
    test_client.app.state.runner.run_pending()  # type: ignore[attr-defined]
    return job_id
