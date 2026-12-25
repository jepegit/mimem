"""Which cards are due, from both logs of your answers (`mimem quiz --due`).

There are two logs, for good reasons. ``mimem quiz`` writes SQLite, because its answers are a
dataset to query (:mod:`mimem.quiz`). The Study page and the assistant write JSON lines, because
that log should open in a text editor (:mod:`mimem.assistant.review`). Your memory is one thing
though, so a card you answered in either place has been reviewed.

**The logs are joined when they are read, and neither is changed.** Every answer from both is put
in time order and replayed. Nothing is copied, so there is nothing to keep in step, no answer can
be counted twice, and no history can be lost in a migration.

**The intervals are the Study page's.** A day after the first answer, then ``DEFAULT_RATIO``
longer after each right one (:func:`mimem.assistant.review.next_interval`; the shape of rule
``SPC-02``). The knowledge base (section 1.2) finds little between interval schemes, so there is
nothing to gain from a cleverer one before there are answers to fit it to. The replay adds the two
cases the Study page never meets:

- *Partly right* keeps the interval it had. Half an answer is not evidence that the gap could
  have been longer, and sending it back to a day would make it the same as wrong.
- *Right before the card was due* also keeps it. A plain ``mimem quiz`` asks every card whenever
  you run it, and three runs in one afternoon would otherwise put a card off for a week on
  evidence that it lasts an hour.

These are choices, not findings: no design rule covers them.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from mimem.assistant.review import (
    FIRST_INTERVAL_DAYS,
    CardState,
    ReviewLog,
    next_interval,
    select,
)
from mimem.quiz import Grade, Programme, QuizError, RecallLog

#: The other log's file name, looked for beside the recall log unless ``--reviews`` says otherwise.
REVIEWS_NAME = "reviews.jsonl"

#: How many cards ``--due`` asks at most, unless ``--count`` says otherwise.
DEFAULT_DUE_COUNT = 10


@dataclass(frozen=True)
class Review:
    """One graded answer, whichever log it came from."""

    card_id: str
    at: datetime
    grade: Grade


def quiz_reviews(log: RecallLog) -> list[Review]:
    """The answers given to ``mimem quiz``."""
    rows = log.connection.execute("SELECT card_id, shown_at, grade FROM answers ORDER BY id")
    return [
        Review(str(row["card_id"]), datetime.fromisoformat(row["shown_at"]), Grade(row["grade"]))
        for row in rows
    ]


def study_reviews(path: Path) -> list[Review]:
    """The answers given on the Study page or to the assistant. Only reads the file."""
    return [
        Review(answer.card_id, answer.at, Grade.RIGHT if answer.correct else Grade.WRONG)
        for answer in ReviewLog(path).answers()
    ]


def replay(reviews: Iterable[Review]) -> dict[str, CardState]:
    """Where every card stands after these answers, in whatever order they are given."""
    states: dict[str, CardState] = {}
    for review in sorted(reviews, key=lambda r: r.at):
        previous = states.get(review.card_id)
        states[review.card_id] = CardState(
            card_id=review.card_id,
            reviews=(previous.reviews if previous else 0) + 1,
            correct=(previous.correct if previous else 0) + int(review.grade is Grade.RIGHT),
            last_at=review.at,
            interval_days=_interval_after(review, previous),
        )
    return states


def _interval_after(review: Review, previous: CardState | None) -> float:
    if previous is None or review.grade is Grade.WRONG:
        return FIRST_INTERVAL_DAYS
    if review.grade is Grade.PARTIAL or not previous.is_due(review.at):
        return previous.interval_days
    # Rounded as reviews.jsonl rounds it, or a card answered the moment the Study page called it
    # due could count here as answered early.
    return round(next_interval(previous.interval_days, correct=True), 3)


@dataclass(frozen=True)
class DueCards:
    """What to ask now, and what that was worked out from."""

    programme: Programme  # with only the chosen cards, in the order to ask them
    due: int  # all that are due, which may be more than were chosen
    new: int  # all never answered, in either log
    next_due_at: datetime | None  # the first card to come back, of those not due yet
    quiz_answers: int  # answers to this programme's cards, by log
    study_answers: int
    reviews_path: Path
    reviews_found: bool  # False: there was no such file, which is not the same as no answers


def due_cards(
    programme: Programme,
    log: RecallLog,
    *,
    now: datetime | None = None,
    reviews_path: Path | None = None,
    count: int | None = None,
) -> DueCards:
    """Pick the programme's due cards, longest overdue first, then a few new ones."""
    now = now or datetime.now(UTC)
    path = reviews_path or log.path.parent / REVIEWS_NAME
    if reviews_path is not None and not path.is_file():
        raise QuizError(f"no review log at {path}")

    ids = {str(card["id"]) for card in programme.cards}
    from_quiz = [r for r in quiz_reviews(log) if r.card_id in ids]
    from_study = [r for r in study_reviews(path) if r.card_id in ids]
    states = replay([*from_quiz, *from_study])

    chosen, counts = select(programme.cards, states, count=count or DEFAULT_DUE_COUNT, now=now)
    waiting = [state.due_at for state in states.values() if not state.is_due(now)]
    return DueCards(
        programme=replace(programme, cards=chosen),
        due=counts["due"],
        new=counts["new"],
        next_due_at=min(waiting, default=None),
        quiz_answers=len(from_quiz),
        study_answers=len(from_study),
        reviews_path=path,
        reviews_found=path.is_file(),
    )
