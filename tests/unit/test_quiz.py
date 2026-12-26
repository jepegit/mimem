"""`mimem quiz` and the recall log (PLAN §8, layer 3)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from mimem.cli import app
from mimem.quiz import (
    SCHEMA_VERSION,
    Attempt,
    Grade,
    QuizError,
    RecallLog,
    StopQuiz,
    load_programme,
    parse_heard,
    run_quiz,
)

runner = CliRunner()
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


def _write_programme(directory: Path, n_cards: int = 3, doc_id: str = "d_test") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    cards = [
        {
            "id": f"k_{i}",
            "concept_id": f"c_{i}" if i else None,
            "subject": f"subject {i}",
            "prompt": f"What is {i}?",
            "answer": f"It is {i}.",
            "prompt_type": "recall",
            "difficulty": 0.1 * i,
            "section_id": "sec_1",
        }
        for i in range(n_cards)
    ]
    (directory / "cards.json").write_text(
        json.dumps({"schema_version": 1, "doc_id": doc_id, "profile": "study", "cards": cards}),
        encoding="utf-8",
    )
    (directory / "manifest.json").write_text(
        json.dumps({"doc_id": doc_id, "listener": "me", "source": {"title": "A test paper"}}),
        encoding="utf-8",
    )
    return directory


def _ticking_clock(start: datetime = NOW) -> Iterator[datetime]:
    moment = start
    while True:
        yield moment
        moment += timedelta(seconds=10)


def _always(grade: Grade) -> Any:
    def ask(card: dict[str, Any], number: int, total: int) -> Attempt:
        return Attempt(response=f"guess {number}", response_seconds=4.0, grade=grade)

    return ask


@pytest.fixture
def log(tmp_path: Path) -> Iterator[RecallLog]:
    with RecallLog(tmp_path / "recall.sqlite") as opened:
        yield opened


def test_every_graded_answer_is_logged_with_what_a_scheduler_needs(
    tmp_path: Path, log: RecallLog
) -> None:
    programme = load_programme(_write_programme(tmp_path / "p"))
    clock = _ticking_clock()
    result = run_quiz(
        programme,
        log,
        _always(Grade.PARTIAL),
        heard_at=NOW - timedelta(days=1),
        clock=lambda: next(clock),
    )

    assert len(result.answers) == 3
    rows = log.connection.execute("SELECT * FROM answers ORDER BY id").fetchall()
    assert [r["card_id"] for r in rows] == ["k_0", "k_1", "k_2"]
    first = rows[0]
    assert first["grade"] == "partial"
    assert first["response"] == "guess 1"
    assert first["response_seconds"] == 4.0
    assert first["doc_id"] == "d_test"
    assert first["prompt_type"] == "recall"
    # Card 1 is shown 10 s after the session starts, which is one day after hearing.
    assert first["seconds_since_heard"] == pytest.approx(86400 + 10)
    session = log.connection.execute("SELECT * FROM sessions").fetchone()
    assert session["profile"] == "study"
    assert session["listener"] == "me"
    assert len(session["cards_sha256"]) == 64


def test_an_unknown_listening_time_is_stored_as_unknown_not_zero(
    tmp_path: Path, log: RecallLog
) -> None:
    programme = load_programme(_write_programme(tmp_path / "p"))
    result = run_quiz(programme, log, _always(Grade.RIGHT))
    assert result.heard_at is None
    values = log.connection.execute("SELECT seconds_since_heard FROM answers").fetchall()
    assert [v[0] for v in values] == [None, None, None]


def test_a_recorded_listen_is_used_by_the_next_quiz_on_the_same_paper(
    tmp_path: Path, log: RecallLog
) -> None:
    """The 7-day quiz should not need --heard again after the 1-day quiz recorded it."""
    programme = load_programme(_write_programme(tmp_path / "p"))
    heard = NOW - timedelta(days=1)
    run_quiz(programme, log, _always(Grade.RIGHT), heard_at=heard, clock=lambda: NOW)

    week_later = NOW + timedelta(days=6)
    result = run_quiz(programme, log, _always(Grade.WRONG), clock=lambda: week_later)
    assert result.heard_at == heard
    assert result.answers[0].seconds_since_heard == pytest.approx(7 * 86400)


def test_skips_are_not_logged_and_quitting_keeps_what_was_answered(
    tmp_path: Path, log: RecallLog
) -> None:
    programme = load_programme(_write_programme(tmp_path / "p", n_cards=4))
    script: list[Attempt | type[StopQuiz] | None] = [
        Attempt("a", 1.0, Grade.RIGHT),
        None,
        Attempt("", 2.0, Grade.WRONG),
        StopQuiz,
    ]

    def ask(card: dict[str, Any], number: int, total: int) -> Attempt | None:
        step = script[number - 1]
        if step is StopQuiz:
            raise StopQuiz
        assert not isinstance(step, type)
        return step

    result = run_quiz(programme, log, ask)
    assert result.stopped_early
    assert result.skipped == 1
    assert [a.card_id for a in result.answers] == ["k_0", "k_2"]
    assert log.connection.execute("SELECT COUNT(*) FROM answers").fetchone()[0] == 2


def test_count_asks_only_the_first_cards(tmp_path: Path, log: RecallLog) -> None:
    programme = load_programme(_write_programme(tmp_path / "p", n_cards=5))
    result = run_quiz(programme, log, _always(Grade.RIGHT), count=2)
    assert [a.card_id for a in result.answers] == ["k_0", "k_1"]


def test_summary_groups_by_delay_and_keeps_unknown_delays(tmp_path: Path, log: RecallLog) -> None:
    programme = load_programme(_write_programme(tmp_path / "p", n_cards=2))
    run_quiz(programme, log, _always(Grade.RIGHT))  # no listen known yet
    run_quiz(
        programme,
        log,
        _always(Grade.WRONG),
        heard_at=NOW - timedelta(days=1),
        clock=lambda: NOW,
    )
    by_delay = {row["delay"]: row for row in log.summary()}
    assert by_delay["unknown"]["answers"] == 2
    assert by_delay["unknown"]["right_count"] == 2
    assert by_delay["about a day"]["answers"] == 2
    assert by_delay["about a day"]["right_count"] == 0


def test_the_log_refuses_a_schema_from_a_newer_mimem(tmp_path: Path) -> None:
    path = tmp_path / "recall.sqlite"
    connection = sqlite3.connect(path)
    connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    connection.close()
    with pytest.raises(QuizError, match="newer mimem"):
        RecallLog(path)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("now", NOW),
        ("30m", NOW - timedelta(minutes=30)),
        ("3h", NOW - timedelta(hours=3)),
        ("1d", NOW - timedelta(days=1)),
        ("2 w ago", NOW - timedelta(weeks=2)),
        ("2026-12-23T08:00+00:00", datetime(2026, 12, 23, 8, 0, tzinfo=UTC)),
    ],
)
def test_heard_accepts_ages_and_dates(text: str, expected: datetime) -> None:
    assert parse_heard(text, NOW) == expected


@pytest.mark.parametrize("text", ["yesterday", "3 fortnights", "2027-01-01T00:00+00:00"])
def test_heard_refuses_what_it_cannot_read_or_the_future(text: str) -> None:
    with pytest.raises(QuizError):
        parse_heard(text, NOW)


def test_a_directory_without_cards_is_a_clear_error(tmp_path: Path) -> None:
    with pytest.raises(QuizError, match=r"no cards\.json"):
        load_programme(tmp_path)


# -- the command ---------------------------------------------------------------------------------


def test_quiz_command_asks_reveals_grades_and_logs(tmp_path: Path) -> None:
    programme = _write_programme(tmp_path / "p", n_cards=2)
    db = tmp_path / "recall.sqlite"
    # Card 1: type an answer, grade right. Card 2: an unknown key first, then partly.
    keys = "my answer\nr\n\nx\np\n"
    result = runner.invoke(
        app, ["quiz", str(programme), "--db", str(db), "--heard", "1d"], input=keys
    )
    assert result.exit_code == 0, result.stdout
    assert "What is 0?" in result.stdout
    assert "It is 1." in result.stdout
    assert "1 right, 1 partly, 0 wrong of 2 graded" in result.stdout
    assert "heard 24.0 hours before this quiz" in result.stdout

    with RecallLog(db) as log:
        rows = log.connection.execute("SELECT response, grade FROM answers ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [("my answer", "right"), ("", "partial")]


def test_quiz_command_shows_the_written_answer(tmp_path: Path) -> None:
    programme = _write_programme(tmp_path / "p", n_cards=1)
    path = programme / "cards.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["cards"][0].update(
        answer="Here's the answer about drift. It is zero point five.",
        written_answer="It is 0.5 [3].",
    )
    path.write_text(json.dumps(payload), encoding="utf-8")
    result = runner.invoke(
        app, ["quiz", str(programme), "--db", str(tmp_path / "r.sqlite")], input="\nr\n"
    )
    assert result.exit_code == 0, result.stdout
    assert "It is 0.5 [3]." in result.stdout
    assert "zero point five" not in result.stdout


def test_quiz_command_warns_when_the_delay_is_unknown(tmp_path: Path) -> None:
    programme = _write_programme(tmp_path / "p", n_cards=1)
    result = runner.invoke(
        app, ["quiz", str(programme), "--db", str(tmp_path / "r.sqlite")], input="\nw\n"
    )
    assert result.exit_code == 0, result.stdout
    assert "delay unknown" in result.stdout


def test_quiz_command_quits_early(tmp_path: Path) -> None:
    programme = _write_programme(tmp_path / "p", n_cards=3)
    result = runner.invoke(
        app, ["quiz", str(programme), "--db", str(tmp_path / "r.sqlite")], input="\nr\n\nq\n"
    )
    assert result.exit_code == 0, result.stdout
    assert "of 1 graded (stopped early)" in result.stdout


def test_quiz_summary_and_errors(tmp_path: Path) -> None:
    db = tmp_path / "r.sqlite"
    empty = runner.invoke(app, ["quiz", "--summary", "--db", str(db)])
    assert empty.exit_code == 0
    assert "no answers recorded yet" in empty.stdout

    programme = _write_programme(tmp_path / "p", n_cards=1)
    runner.invoke(app, ["quiz", str(programme), "--db", str(db), "--heard", "now"], input="\nr\n")
    table = runner.invoke(app, ["quiz", "--summary", "--db", str(db)])
    assert table.exit_code == 0
    assert load_programme(programme).title in table.stdout
    assert "same day" in table.stdout

    assert runner.invoke(app, ["quiz", "--db", str(db)]).exit_code == 1
    assert runner.invoke(app, ["quiz", str(tmp_path / "nope"), "--db", str(db)]).exit_code == 1
    bad = runner.invoke(app, ["quiz", str(programme), "--db", str(db), "--heard", "soon"])
    assert bad.exit_code == 1


def test_quiz_runs_on_a_real_build(paper_pdf: Path, tmp_path: Path) -> None:
    out = tmp_path / "programme"
    assert runner.invoke(app, ["build", str(paper_pdf), "--out", str(out)]).exit_code == 0
    result = runner.invoke(
        app,
        ["quiz", str(out), "--db", str(tmp_path / "r.sqlite"), "-n", "2", "--heard", "2h"],
        input="\nr\n\nw\n",
    )
    assert result.exit_code == 0, result.stdout
    assert "1 right, 0 partly, 1 wrong of 2 graded" in result.stdout


def test_the_summary_names_the_paper(tmp_path: Path) -> None:
    db = tmp_path / "r.sqlite"
    programme = _write_programme(tmp_path / "p", n_cards=1)
    title = load_programme(programme).title
    runner.invoke(app, ["quiz", str(programme), "--db", str(db), "--heard", "now"], input="\nr\n")
    with RecallLog(db) as log:
        assert log.title_of("d_test") == title
        assert log.title_of("d_never_quizzed") is None


def test_a_directory_that_now_holds_another_paper_does_not_lend_its_title(tmp_path: Path) -> None:
    db = tmp_path / "r.sqlite"
    programme = _write_programme(tmp_path / "p", n_cards=1)
    runner.invoke(app, ["quiz", str(programme), "--db", str(db), "--heard", "now"], input="\nr\n")
    _write_programme(tmp_path / "p", n_cards=1, doc_id="d_other")
    with RecallLog(db) as log:
        assert log.title_of("d_test") is None
    table = runner.invoke(app, ["quiz", "--summary", "--db", str(db)])
    assert "d_test" in table.stdout
