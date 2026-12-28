"""Which cards are due, from the quiz's log and the Study page's together."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st
from typer.testing import CliRunner

from mimem.assistant.review import ReviewLog, grade_card, review_status, study_session
from mimem.assistant.workspace import Workspace
from mimem.cli import app
from mimem.quiz import Attempt, Grade, QuizError, RecallLog, load_programme, run_quiz
from mimem.schedule import Review, _read_quiz_reviews, due_cards, quiz_reviews, replay

runner = CliRunner()
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
DAY = timedelta(days=1)


def _write_programme(directory: Path, n_cards: int = 3) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    cards = [
        {"id": f"k_{i}", "prompt": f"What is {i}?", "answer": f"It is {i}.", "difficulty": 0.1 * i}
        for i in range(n_cards)
    ]
    (directory / "cards.json").write_text(
        json.dumps({"doc_id": "d_test", "profile": "study", "cards": cards}), encoding="utf-8"
    )
    return directory


def _answer(log: RecallLog, directory: Path, card_id: str, grade: Grade, at: datetime) -> None:
    """One card answered in `mimem quiz` at a given time."""

    def ask(card: dict[str, Any], number: int, total: int) -> Attempt | None:
        return Attempt("", 1.0, grade) if card["id"] == card_id else None

    run_quiz(load_programme(directory), log, ask, clock=lambda: at)


@pytest.fixture
def log(tmp_path: Path) -> Iterator[RecallLog]:
    with RecallLog(tmp_path / "recall.sqlite") as opened:
        yield opened


def _interval(*answers: tuple[float, Grade]) -> float:
    """The interval after answering one card on these days."""
    return replay(Review("k", NOW + day * DAY, grade) for day, grade in answers)["k"].interval_days


# -- the intervals -------------------------------------------------------------------------------


def test_right_answers_when_due_grow_the_interval_and_a_wrong_one_resets_it() -> None:
    right, wrong = Grade.RIGHT, Grade.WRONG
    assert _interval((0, right)) == 1.0
    assert _interval((0, right), (1, right)) == 2.5
    assert _interval((0, right), (1, right), (3.5, right)) == 6.25
    assert _interval((0, right), (1, right), (3.5, wrong)) == 1.0


def test_partly_right_keeps_the_interval() -> None:
    assert _interval((0, Grade.PARTIAL)) == 1.0
    assert _interval((0, Grade.RIGHT), (1, Grade.RIGHT), (3.5, Grade.PARTIAL)) == 2.5


def test_answering_again_the_same_afternoon_does_not_put_a_card_off() -> None:
    assert _interval((0, Grade.RIGHT), (0.05, Grade.RIGHT), (0.1, Grade.RIGHT)) == 1.0


@given(st.lists(st.tuples(st.booleans(), st.integers(0, 10**6)), min_size=1, max_size=12))
def test_agrees_with_the_study_page_on_cards_answered_when_due(
    tmp_path_factory: pytest.TempPathFactory, answers: list[tuple[bool, int]]
) -> None:
    """The Study page only asks what is due, so its own history must mean the same here."""
    study = ReviewLog(tmp_path_factory.mktemp("log") / "reviews.jsonl")
    at = NOW
    for correct, seconds_late in answers:
        study.record("k", "p", correct, now=at)
        # Reopened, because the interval is rounded on its way to the file.
        study = ReviewLog(study.path)
        due_at = study.state()["k"].due_at
        at = due_at.replace(microsecond=0) + timedelta(seconds=1 + seconds_late)
    reviews = [
        Review(a.card_id, a.at, Grade.RIGHT if a.correct else Grade.WRONG) for a in study.answers()
    ]
    assert replay(reviews) == study.state()


# -- joining the logs ----------------------------------------------------------------------------


def test_an_answer_in_either_log_counts(tmp_path: Path, log: RecallLog) -> None:
    directory = _write_programme(tmp_path / "p")
    _answer(log, directory, "k_0", Grade.RIGHT, NOW - 2 * DAY)
    study = ReviewLog.open(tmp_path)
    study.record("k_1", "p", True, now=NOW - 3 * DAY)

    picked = due_cards(load_programme(directory), log, now=NOW)
    # Longest overdue first, then the one neither log has seen.
    assert [c["id"] for c in picked.programme.cards] == ["k_1", "k_0", "k_2"]
    assert (picked.due, picked.new) == (2, 1)
    assert (picked.quiz_answers, picked.study_answers) == (1, 1)


def test_the_logs_are_replayed_in_time_order(tmp_path: Path, log: RecallLog) -> None:
    """Wrong on the Study page yesterday, after right in the quiz the day before: due now."""
    directory = _write_programme(tmp_path / "p", n_cards=1)
    _answer(log, directory, "k_0", Grade.RIGHT, NOW - 4 * DAY)
    _answer(log, directory, "k_0", Grade.RIGHT, NOW - 2 * DAY)
    programme = load_programme(directory)
    assert due_cards(programme, log, now=NOW).due == 0

    ReviewLog.open(tmp_path).record("k_0", "p", False, now=NOW - DAY)
    assert due_cards(programme, log, now=NOW).due == 1


def test_picking_changes_neither_log(tmp_path: Path, log: RecallLog) -> None:
    directory = _write_programme(tmp_path / "p")
    _answer(log, directory, "k_0", Grade.RIGHT, NOW - 2 * DAY)
    ReviewLog.open(tmp_path).record("k_1", "p", True, now=NOW)
    before = (tmp_path / "reviews.jsonl").read_bytes(), list(log.connection.iterdump())
    due_cards(load_programme(directory), log, now=NOW)
    assert ((tmp_path / "reviews.jsonl").read_bytes(), list(log.connection.iterdump())) == before


def test_no_study_log_is_reported_and_not_created(tmp_path: Path, log: RecallLog) -> None:
    programme = load_programme(_write_programme(tmp_path / "p"))
    picked = due_cards(programme, log, now=NOW)
    assert not picked.reviews_found
    assert not picked.reviews_path.exists()
    with pytest.raises(QuizError, match="no review log"):
        due_cards(programme, log, now=NOW, reviews_path=tmp_path / "typo.jsonl")


def test_a_new_programme_is_introduced_a_few_cards_at_a_time(
    tmp_path: Path, log: RecallLog
) -> None:
    programme = load_programme(_write_programme(tmp_path / "p", n_cards=20))
    picked = due_cards(programme, log, now=NOW)
    assert len(picked.programme.cards) == 6
    assert picked.new == 20


def test_nothing_due_says_when_the_next_card_is(tmp_path: Path, log: RecallLog) -> None:
    directory = _write_programme(tmp_path / "p", n_cards=1)
    _answer(log, directory, "k_0", Grade.RIGHT, NOW - timedelta(hours=1))
    picked = due_cards(load_programme(directory), log, now=NOW)
    assert picked.programme.cards == []
    assert picked.next_due_at == NOW + timedelta(hours=23)


# -- the Study page and the assistant ------------------------------------------------------------


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    """A workspace holding one programme, `p`, with one card."""
    opened = Workspace.open(tmp_path)
    directory = _write_programme(opened.programmes / "p", n_cards=1)
    (directory / "programme.json").write_text(json.dumps({"id": "p"}), encoding="utf-8")
    return opened


def test_the_study_page_counts_answers_given_to_the_quiz(
    workspace: Workspace, log: RecallLog
) -> None:
    now = datetime.now(UTC)
    directory = workspace.directory("p")
    _answer(log, directory, "k_0", Grade.RIGHT, now - 5 * DAY)
    _answer(log, directory, "k_0", Grade.PARTIAL, now - 2 * DAY)

    [question] = study_session(workspace)["questions"]
    assert question["seen_before"] is True
    status = review_status(workspace)
    assert (status["answers_recorded"], status["from_quiz"], status["due_now"]) == (2, 2, 1)
    assert status["accuracy"] == 0.5

    # Third answer, right when due: a day grows to 2.5, in the reply and in the file.
    graded = grade_card(workspace, "k_0", "p", True)
    assert (graded["reviews"], graded["interval_days"]) == (3, 2.5)
    assert ReviewLog.open(workspace.root).answers()[0].interval_days == 2.5
    assert study_session(workspace)["questions"] == []


def test_studying_without_a_quiz_log_does_not_create_one(workspace: Workspace) -> None:
    study_session(workspace)
    assert review_status(workspace)["quiz_log_problem"] is None
    assert not (workspace.root / "recall.sqlite").exists()


def test_an_unreadable_quiz_log_is_reported_and_studying_goes_on(workspace: Workspace) -> None:
    (workspace.root / "recall.sqlite").write_bytes(b"not a database" * 100)
    grade_card(workspace, "k_0", "p", True)
    status = review_status(workspace)
    assert status["answers_recorded"] == 1
    assert "recall.sqlite" in status["quiz_log_problem"]


def test_a_quiz_log_that_cannot_be_locked_is_still_read(tmp_path: Path, log: RecallLog) -> None:
    """As in Docker, on a folder shared with the host, where SQLite may never get its lock."""
    _answer(log, _write_programme(tmp_path / "p"), "k_0", Grade.RIGHT, NOW)
    log.connection.execute("BEGIN EXCLUSIVE")
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        _read_quiz_reviews(f"{log.path.as_uri()}?mode=ro")

    assert [r.card_id for r in quiz_reviews(log.path)] == ["k_0"]


def test_the_quiz_log_does_not_use_write_ahead_logging(log: RecallLog) -> None:
    """The app in Docker could not read it: that needs memory shared with the host's processes."""
    assert log.connection.execute("PRAGMA journal_mode").fetchone()[0] == "delete"


def test_due_now_leaves_out_cards_this_workspace_cannot_ask(
    workspace: Workspace, log: RecallLog, tmp_path: Path
) -> None:
    elsewhere = _write_programme(tmp_path / "elsewhere", n_cards=2)
    _answer(log, elsewhere, "k_1", Grade.WRONG, datetime.now(UTC) - 9 * DAY)
    assert review_status(workspace)["due_now"] == 0


# -- the command ---------------------------------------------------------------------------------


def test_quiz_due_asks_then_has_nothing_left(tmp_path: Path) -> None:
    programme = _write_programme(tmp_path / "p", n_cards=2)
    args = ["quiz", str(programme), "--due", "--db", str(tmp_path / "recall.sqlite")]
    first = runner.invoke(app, args, input="\nr\n\nw\n")
    assert first.exit_code == 0, first.stdout
    assert "0 due, 2 new" in first.stdout
    assert "none found at" in first.stdout
    assert "of 2 graded" in first.stdout

    second = runner.invoke(app, args)
    assert second.exit_code == 0, second.stdout
    assert "nothing is due" in second.stdout
    assert "What is" not in second.stdout


def test_quiz_due_reads_the_study_log_it_is_pointed_at(tmp_path: Path) -> None:
    programme = _write_programme(tmp_path / "p", n_cards=1)
    study = ReviewLog.open(tmp_path / "elsewhere")
    study.record("k_0", "p", True)
    args = ["quiz", str(programme), "--db", str(tmp_path / "recall.sqlite")]
    result = runner.invoke(app, [*args, "--due", "--reviews", str(study.path)])
    assert result.exit_code == 0, result.stdout
    assert "nothing is due" in result.stdout

    missing = runner.invoke(app, [*args, "--due", "--reviews", str(tmp_path / "typo.jsonl")])
    assert missing.exit_code == 1
    # On its own it would silently do nothing.
    assert runner.invoke(app, [*args, "--reviews", str(study.path)]).exit_code == 1


def test_quiz_due_still_records_when_you_listened(tmp_path: Path) -> None:
    """Even with nothing to ask: the next quiz needs it, and you will not type it again."""
    programme = _write_programme(tmp_path / "p", n_cards=1)
    db = tmp_path / "recall.sqlite"
    args = ["quiz", str(programme), "--due", "--db", str(db)]
    runner.invoke(app, args, input="\nr\n")
    assert runner.invoke(app, [*args, "--heard", "1d"]).exit_code == 0
    with RecallLog(db) as log:
        assert log.connection.execute("SELECT COUNT(*) FROM listens").fetchone()[0] == 1
