"""Making a recap in the app: asked for on the result page, made by the same worker."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")

from web_support import build, client

from mimem.ir import Document
from mimem.llm.client import BaseClient, Request, Response
from mimem.llm.reach import Check, State
from mimem.llm.schemas import BriefPoint, RecapOut, RecapQuestion
from mimem.web import jobs
from mimem.web.jobs import JobStore, Recap

READY = Check("text generation", "claude-code", State.CONFIGURED, "logged in")


class _Writer(BaseClient):
    """Repeats the paper's first paragraph, which is always grounded."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.asked = 0

    def complete(self, request: Request) -> Response:
        self.asked += 1
        question = RecapQuestion(question="What was done?", text=self.text, sources=[1])
        point = BriefPoint(text="The authors did the work.", sources=[1])
        return Response(data=RecapOut(questions=[question], points=[point]), model="fake")


@pytest.fixture
def made(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, str, _Writer]:
    app = client(tmp_path, claude_status=lambda: READY)
    programme = build(app)
    writer = _Writer("The authors ran an experiment.")
    monkeypatch.setattr(jobs, "make_live_client", lambda *_, **__: writer)
    return app, programme, writer


def test_a_recap_is_made_once_and_can_be_played(made: tuple[Any, str, _Writer]) -> None:
    app, programme, writer = made
    url = f"/programmes/{programme}"
    assert "Make a recap" in app.get(url).text
    assert app.get(f"{url}/recap/play").status_code == 404
    for _ in range(2):  # a double click makes one
        assert app.post(f"{url}/recap", follow_redirects=False).status_code == 303
    assert "hx-trigger" in app.get(f"{url}/recap").text, "the page follows it while it is made"
    app.app.state.runner.run_pending()
    assert writer.asked == 1
    fragment = app.get(f"{url}/recap").text
    assert "recap-player" in fragment and "hx-trigger" not in fragment
    assert app.get(f"{url}/recap/play").headers["content-type"].startswith("audio/")
    names = zipfile.ZipFile(io.BytesIO(app.get(f"{url}/zip").content)).namelist()
    assert f"{programme}/recap/study.md" in names


def test_a_failed_recap_says_why_and_leaves_the_programme_alone(
    made: tuple[Any, str, _Writer], tmp_path: Path
) -> None:
    app, programme, writer = made
    writer.text = "The authors measured 987654 things."
    app.post(f"/programmes/{programme}/recap")
    (tmp_path / "programmes" / programme / "doc.ir.json").write_text(
        Document.model_validate_json(
            (tmp_path / "programmes" / programme / "doc.ir.json").read_bytes()
        )
        .model_copy(update={"blocks": []})
        .to_json(),
        encoding="utf-8",
    )
    app.app.state.runner.run_pending()
    job = JobStore(tmp_path).load(programme)
    assert job.status == "done" and job.recap is not None and job.recap.status == "failed"
    page = app.get(f"/programmes/{programme}/recap").text
    assert "The recap failed" in page and "Try again" in page


def test_a_restart_fails_a_running_recap_and_keeps_a_queued_one(
    made: tuple[Any, str, _Writer], tmp_path: Path
) -> None:
    _, programme, _ = made
    store = JobStore(tmp_path)
    job = store.load(programme)
    for status, pending in (("queued", [programme]), ("running", []), ("done", [])):
        job.recap = Recap(status=status)
        store.save(job)
        assert store.recover_recaps() == pending
    job.recap = Recap(status="running")
    store.save(job)
    store.recover_recaps()
    after = store.load(programme).recap
    assert after is not None and after.status == "failed"


def test_without_claude_the_page_says_so(tmp_path: Path) -> None:
    app = client(tmp_path)
    programme = build(app)
    page = app.get(f"/programmes/{programme}").text
    assert "Make a recap" not in page and "Claude writes the recap" in page
