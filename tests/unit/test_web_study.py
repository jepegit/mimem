"""The study page and the settings page."""

from __future__ import annotations

import html
import json
import re
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from web_support import PAPER, build, client

from mimem.assistant.workspace import Workspace
from mimem.assistant.workspace import build as assistant_build
from mimem.config import load_profile
from mimem.quiz import Attempt, Grade, RecallLog, load_programme, run_quiz


def _hidden(page: str, name: str) -> str:
    found = re.search(rf'name="{name}" value="([^"]*)"', page)
    assert found, f"no {name} on the page"
    return found.group(1)


def test_study_with_nothing_built_says_so(tmp_path: Path) -> None:
    page = client(tmp_path).get("/study").text
    assert 'id="nothing-due"' in page
    assert "no answers yet" in page


def test_grading_a_card_updates_the_status_and_survives_a_restart(tmp_path: Path) -> None:
    """G5's acceptance: an answer on the study page shows in review status, after a restart."""
    c = client(tmp_path)
    build(c)

    page = c.get("/study").text
    assert 'id="prompt"' in page and 'id="answer"' in page
    card_id = _hidden(page, "card_id")
    form = {
        "card_id": card_id,
        "programme_id": _hidden(page, "programme_id"),
        "concept_id": _hidden(page, "concept_id"),
        "correct": "yes",
    }
    graded = c.post("/study/grade", data=form, follow_redirects=False)
    assert graded.status_code == 303

    after = client(tmp_path).get("/study").text  # a new app on the same data directory
    assert '<dd id="answers-recorded">1</dd>' in after
    assert '<dd id="accuracy">100%</dd>' in after
    assert f'value="{card_id}"' not in after, "an answered card is not asked again today"
    assert (tmp_path / "reviews.jsonl").exists(), "the review log lives in the data directory"


def test_a_card_from_a_programme_the_assistant_built_can_be_graded(tmp_path: Path) -> None:
    """The page asked it, then answering gave a 404: only the app's own builds have a job."""
    assistant_build(Workspace.open(tmp_path), load_profile("study"), path=str(PAPER))
    c = client(tmp_path)

    page = c.get("/study").text
    card_id = _hidden(page, "card_id")
    form = {
        "card_id": card_id,
        "programme_id": _hidden(page, "programme_id"),
        "concept_id": _hidden(page, "concept_id"),
        "correct": "yes",
    }
    graded = c.post("/study/grade", data=form, follow_redirects=False)
    assert graded.status_code == 303, graded.text

    after = c.get("/study").text
    assert '<dd id="answers-recorded">1</dd>' in after
    assert f'value="{card_id}"' not in after


def test_the_study_page_shows_the_written_answer(tmp_path: Path) -> None:
    c = client(tmp_path)
    programme_id = build(c)
    path = Workspace(tmp_path).directory(programme_id) / "cards.json"
    cards = {k["id"]: k for k in json.loads(path.read_text(encoding="utf-8"))["cards"]}

    page = c.get("/study").text
    shown = re.search(r'id="answer">([^<]*)<', page)
    assert shown
    card = cards[_hidden(page, "card_id")]
    assert html.unescape(shown.group(1)) == card["written_answer"]
    assert card["written_answer"] != card["answer"]


def test_the_study_page_says_what_came_from_the_quiz(tmp_path: Path) -> None:
    c = client(tmp_path)
    build(c)
    page = c.get("/study").text
    assert 'id="from-quiz"' not in page
    directory = tmp_path / "programmes" / _hidden(page, "programme_id")
    with RecallLog(tmp_path / "recall.sqlite") as log:
        run_quiz(load_programme(directory), log, lambda *_: Attempt("", 1.0, Grade.RIGHT), count=1)
    assert "1 of the answers were given in <code>mimem quiz</code>" in c.get("/study").text

    (tmp_path / "recall.sqlite").write_bytes(b"not a database" * 100)
    assert 'id="quiz-log-problem"' in c.get("/study").text


def test_grading_a_card_of_an_unknown_programme_is_refused(tmp_path: Path) -> None:
    response = client(tmp_path).post(
        "/study/grade",
        data={"card_id": "c1", "programme_id": "nope-000000", "correct": "yes"},
    )
    assert response.status_code == 404
    assert not (tmp_path / "reviews.jsonl").exists(), "a refused answer is not recorded"


def test_settings_page_shows_claude_unavailable_with_the_fix(tmp_path: Path) -> None:
    page = client(tmp_path).get("/settings").text
    assert 'id="check-claude-code"' in page
    assert "npm install -g @anthropic-ai/claude-code" in page
    assert 'id="check-piper"' in page and 'id="check-ffmpeg"' in page
    assert "silent" in page
