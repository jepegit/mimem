"""`mimem quiz`: ask yourself a programme's cards, and keep what you answered (PLAN §8, layer 3).

Layers 1 and 2 of the evaluation measure the programme. This one measures the listener, which is
the only measurement that can falsify the project: over a few dozen papers it relates the profile
a programme was built with to your own recall a day and a week later.

**SQLite, not another JSON file.** Everything else in mimem is Markdown and JSON so it can be read
and diffed (PLAN §10, decision 3); the recall log is the one exception the plan names, because it
is a dataset that will be queried -- "accuracy by profile at seven days" is one line of SQL and a
page of Python over JSON lines. The file is still a single file under the workspace, readable with
any SQLite browser.

**The log records more than anything here uses.** :mod:`mimem.schedule` reads only the card, the
time and the grade. The log keeps what an
FSRS- or SM-2-style scheduler needs (card, timestamp, a graded answer, how long the answer took,
how long since you heard the programme) and what the N-of-1 comparison needs (profile, listener,
concept, prompt type, difficulty), so that a scheduler can be fitted to real answers later rather
than guessed at now. That is the same commitment the assistant's ``reviews.jsonl`` makes
(:mod:`mimem.assistant.review`); the two stay separate files, and :mod:`mimem.schedule` joins them
when it reads them.

**An unknown delay is stored as unknown.** The delay since listening is the variable the whole
comparison turns on, and mimem cannot know when you listened unless you say. Without ``--heard``
(and with no earlier listen recorded for the paper) the delay column is NULL, never zero, and the
command says so -- a missing measurement must not look like an immediate test.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any

#: Where the log lives unless ``--db`` says otherwise: beside the assistant's workspace, so that
#: everything personal mimem keeps is in one directory. The names are those of
#: :mod:`mimem.assistant.workspace`, repeated here so that importing this module does not import
#: the pipeline.
WORKSPACE_ENV = "MIMEM_WORKSPACE"
DEFAULT_WORKSPACE = Path.home() / "mimem"
RECALL_DB_NAME = "recall.sqlite"

#: Bumped when a table changes. Stored in SQLite's own ``user_version``.
SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS listens (
    id          INTEGER PRIMARY KEY,
    doc_id      TEXT NOT NULL,
    profile     TEXT,
    programme   TEXT NOT NULL,   -- the build directory, as given
    heard_at    TEXT NOT NULL,   -- ISO 8601, UTC
    recorded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id            INTEGER PRIMARY KEY,
    doc_id        TEXT NOT NULL,
    profile       TEXT,
    listener      TEXT,
    programme     TEXT NOT NULL,
    cards_sha256  TEXT NOT NULL,  -- which version of cards.json was asked
    started_at    TEXT NOT NULL,
    heard_at      TEXT            -- NULL: nobody said when the programme was heard
);
CREATE TABLE IF NOT EXISTS answers (
    id                 INTEGER PRIMARY KEY,
    session_id         INTEGER NOT NULL REFERENCES sessions(id),
    doc_id             TEXT NOT NULL,
    card_id            TEXT NOT NULL,
    concept_id         TEXT,
    subject            TEXT,
    prompt_type        TEXT,
    difficulty         REAL,
    section_id         TEXT,
    shown_at           TEXT NOT NULL,
    response           TEXT NOT NULL,  -- what you typed; may be empty
    response_seconds   REAL NOT NULL,  -- from the question appearing to pressing Enter
    grade              TEXT NOT NULL CHECK (grade IN ('wrong', 'partial', 'right')),
    seconds_since_heard REAL           -- NULL when heard_at is unknown
);
CREATE INDEX IF NOT EXISTS answers_card ON answers(card_id);
CREATE INDEX IF NOT EXISTS answers_doc ON answers(doc_id);
"""


class QuizError(ValueError):
    """The programme cannot be quizzed, or an option could not be read."""


class Grade(StrEnum):
    """Your own verdict on your answer.

    Three levels rather than right/wrong because "I had half of it" is the commonest honest
    answer to a recall question about a paper, and forcing it to either side loses the
    information a scheduler would most like to have. Three also maps onto FSRS's again / hard /
    good without pretending to a fourth level nobody grades consistently.
    """

    WRONG = "wrong"
    PARTIAL = "partial"
    RIGHT = "right"


# -- reading a programme -------------------------------------------------------------------------


@dataclass(frozen=True)
class Programme:
    """What the quiz needs from a build directory."""

    directory: Path
    doc_id: str
    profile: str | None
    listener: str | None
    title: str
    cards: list[dict[str, Any]]
    cards_sha256: str


def load_programme(directory: Path) -> Programme:
    """Read ``cards.json`` (required) and ``manifest.json`` (optional) from a build directory."""
    cards_path = directory / "cards.json"
    if not cards_path.is_file():
        raise QuizError(f"{directory} has no cards.json; is it a directory `mimem build` wrote?")
    raw = cards_path.read_bytes()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise QuizError(f"{cards_path} is not valid JSON: {exc}") from exc
    cards = [c for c in payload.get("cards", []) if c.get("id") and c.get("prompt")]
    if not cards:
        raise QuizError(f"{cards_path} has no cards to ask")

    manifest: dict[str, Any] = {}
    manifest_path = directory / "manifest.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            # The manifest only supplies the title and the listener; a quiz without them is
            # still a quiz.
            manifest = {}
    source = manifest.get("source") or {}

    return Programme(
        directory=directory,
        doc_id=str(payload.get("doc_id") or manifest.get("doc_id") or directory.name),
        profile=payload.get("profile") or manifest.get("profile"),
        listener=manifest.get("listener"),
        title=str(source.get("title") or directory.name),
        cards=cards,
        cards_sha256=hashlib.sha256(raw).hexdigest(),
    )


# -- "--heard 2h" --------------------------------------------------------------------------------

_AGO = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([mhdw])\s*(?:ago)?\s*$", re.IGNORECASE)
_UNIT = {"m": "minutes", "h": "hours", "d": "days", "w": "weeks"}


def parse_heard(text: str, now: datetime) -> datetime:
    """When you heard the programme: ``now``, an age (``30m``, ``3h``, ``1d``, ``2w``) or a date.

    A date or time without a zone is taken as local time, since that is what a person types.
    """
    value = text.strip()
    if value.lower() == "now":
        return now
    match = _AGO.match(value)
    if match:
        amount, unit = float(match.group(1)), match.group(2).lower()
        return now - timedelta(**{_UNIT[unit]: amount})
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise QuizError(
            f"cannot read --heard {text!r}: use now, an age such as 30m, 3h, 1d or 2w, "
            "or a date such as 2026-12-24T08:30"
        ) from exc
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()  # naive means local
    parsed = parsed.astimezone(UTC)
    if parsed > now:
        raise QuizError(f"--heard {text!r} is in the future")
    return parsed


# -- the log -------------------------------------------------------------------------------------


def default_db_path() -> Path:
    root = Path(os.environ.get(WORKSPACE_ENV) or DEFAULT_WORKSPACE).expanduser()
    return root / RECALL_DB_NAME


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="seconds")


@dataclass(frozen=True)
class Recorded:
    """One answer as it went into the log."""

    card_id: str
    grade: Grade
    response_seconds: float
    seconds_since_heard: float | None


class RecallLog:
    """The SQLite file. Append-only in use: nothing here updates or deletes a row.

    Only ``mimem quiz`` writes it. The app reads it, perhaps from a container through a shared
    folder, so it stays in SQLite's default rollback-journal mode: write-ahead logging needs
    memory shared between every process that has the file open, which that boundary does not give.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path)
        self.connection.row_factory = sqlite3.Row
        version = self.connection.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            self.connection.close()
            raise QuizError(
                f"{path} was written by a newer mimem (schema {version}, this one knows "
                f"{SCHEMA_VERSION}); upgrade mimem rather than risk the log"
            )
        with self.connection:
            self.connection.executescript(_SCHEMA)
            self.connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> RecallLog:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def record_listen(self, programme: Programme, heard_at: datetime, now: datetime) -> None:
        with self.connection:
            self.connection.execute(
                "INSERT INTO listens (doc_id, profile, programme, heard_at, recorded_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    programme.doc_id,
                    programme.profile,
                    str(programme.directory),
                    _iso(heard_at),
                    _iso(now),
                ),
            )

    def last_heard(self, doc_id: str, before: datetime) -> datetime | None:
        """The most recent listen to this paper at or before ``before``."""
        row = self.connection.execute(
            "SELECT MAX(heard_at) FROM listens WHERE doc_id = ? AND heard_at <= ?",
            (doc_id, _iso(before)),
        ).fetchone()
        return datetime.fromisoformat(row[0]) if row and row[0] else None

    def start_session(
        self, programme: Programme, started_at: datetime, heard_at: datetime | None
    ) -> int:
        with self.connection:
            cursor = self.connection.execute(
                "INSERT INTO sessions (doc_id, profile, listener, programme, cards_sha256, "
                "started_at, heard_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    programme.doc_id,
                    programme.profile,
                    programme.listener,
                    str(programme.directory),
                    programme.cards_sha256,
                    _iso(started_at),
                    _iso(heard_at) if heard_at else None,
                ),
            )
        assert cursor.lastrowid is not None
        return cursor.lastrowid

    def record_answer(
        self,
        session_id: int,
        doc_id: str,
        card: dict[str, Any],
        *,
        shown_at: datetime,
        response: str,
        response_seconds: float,
        grade: Grade,
        heard_at: datetime | None,
    ) -> Recorded:
        since = (shown_at - heard_at).total_seconds() if heard_at else None
        # One transaction per answer, so quitting half-way (or a crash) keeps what was answered.
        with self.connection:
            self.connection.execute(
                "INSERT INTO answers (session_id, doc_id, card_id, concept_id, subject, "
                "prompt_type, difficulty, section_id, shown_at, response, response_seconds, "
                "grade, seconds_since_heard) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    session_id,
                    doc_id,
                    str(card["id"]),
                    card.get("concept_id"),
                    card.get("subject"),
                    card.get("prompt_type"),
                    card.get("difficulty"),
                    card.get("section_id"),
                    _iso(shown_at),
                    response,
                    round(response_seconds, 2),
                    grade.value,
                    round(since, 1) if since is not None else None,
                ),
            )
        return Recorded(str(card["id"]), grade, response_seconds, since)

    def title_of(self, doc_id: str) -> str | None:
        """The paper's title, read from the build directory it was last quizzed from.

        Looked up rather than logged, so that logs written before this existed get titles too.
        ``None`` if that directory has gone, or now holds a different paper: directories get
        rebuilt into, and a wrong title is worse than an id.
        """
        row = self.connection.execute(
            "SELECT programme FROM sessions WHERE doc_id = ? ORDER BY id DESC LIMIT 1", (doc_id,)
        ).fetchone()
        if row is None:
            return None
        try:
            programme = load_programme(Path(row["programme"]))
        except (OSError, QuizError):
            return None
        return programme.title if programme.doc_id == doc_id else None

    def summary(self) -> list[dict[str, Any]]:
        """Answers per paper, profile and delay, with the share graded right.

        The delay buckets are the ones the plan names (24 hours and 7 days) plus "same day" for
        a quiz straight after listening, and "unknown" for answers with no listen recorded --
        kept as a row of its own rather than dropped, so the count adds up.
        """
        rows = self.connection.execute(
            """
            SELECT answers.doc_id AS doc_id, sessions.profile AS profile,
                   CASE
                     WHEN seconds_since_heard IS NULL THEN 'unknown'
                     WHEN seconds_since_heard < 12 * 3600 THEN 'same day'
                     WHEN seconds_since_heard < 3 * 86400 THEN 'about a day'
                     WHEN seconds_since_heard < 14 * 86400 THEN 'about a week'
                     ELSE 'longer'
                   END AS delay,
                   COUNT(*) AS answers,
                   SUM(grade = 'right') AS right_count,
                   SUM(grade = 'partial') AS partial_count
            FROM answers JOIN sessions ON sessions.id = answers.session_id
            GROUP BY answers.doc_id, sessions.profile, delay
            ORDER BY answers.doc_id, sessions.profile, MIN(COALESCE(seconds_since_heard, 1e18))
            """
        ).fetchall()
        return [dict(row) for row in rows]


# -- the session ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Attempt:
    """What the person did with one card."""

    response: str  # what they typed before seeing the answer; may be empty
    response_seconds: float  # question shown to Enter pressed, so grading time is not in it
    grade: Grade


#: Asks one card (given with its number and the total), and returns the attempt, or ``None`` to
#: skip it. Raising :class:`StopQuiz` ends the session, keeping what was already answered.
Ask = Callable[[dict[str, Any], int, int], "Attempt | None"]


class StopQuiz(Exception):  # noqa: N818 -- a signal, not an error
    """The person asked to stop."""


@dataclass
class QuizResult:
    session_id: int
    heard_at: datetime | None
    asked: int
    skipped: int
    stopped_early: bool
    answers: list[Recorded]

    def count(self, grade: Grade) -> int:
        return sum(1 for a in self.answers if a.grade is grade)


def run_quiz(
    programme: Programme,
    log: RecallLog,
    ask: Ask,
    *,
    heard_at: datetime | None = None,
    count: int | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> QuizResult:
    """Ask the cards in ``cards.json`` order and record every graded answer.

    The order is the file's on purpose: it follows the programme, and a fixed order means two
    quizzes on the same paper ask the same thing first. ``heard_at``, if given, is recorded as a
    listen; otherwise the last recorded listen to the same paper is used, if there is one.
    """
    started = clock()
    if heard_at is not None:
        log.record_listen(programme, heard_at, started)
    heard = log.last_heard(programme.doc_id, started)
    session_id = log.start_session(programme, started, heard)

    cards = programme.cards[:count] if count else programme.cards
    answers: list[Recorded] = []
    skipped = 0
    stopped = False
    for number, card in enumerate(cards, start=1):
        shown_at = clock()
        try:
            outcome = ask(card, number, len(cards))
        except StopQuiz:
            stopped = True
            break
        if outcome is None:
            skipped += 1
            continue
        answers.append(
            log.record_answer(
                session_id,
                programme.doc_id,
                card,
                shown_at=shown_at,
                response=outcome.response,
                response_seconds=outcome.response_seconds,
                grade=outcome.grade,
                heard_at=heard,
            )
        )
    return QuizResult(
        session_id=session_id,
        heard_at=heard,
        asked=len(answers) + skipped,
        skipped=skipped,
        stopped_early=stopped,
        answers=answers,
    )


def describe_delay(seconds: float) -> str:
    """``3.2 hours``, ``1.0 days``: for the line that says how long ago you listened."""
    if seconds < 3600:
        return f"{seconds / 60:.0f} minutes"
    if seconds < 2 * 86400:
        return f"{seconds / 3600:.1f} hours"
    return f"{seconds / 86400:.1f} days"
