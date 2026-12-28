"""Remembering what you answered, so that tomorrow's session is not today's.

This is the first piece of Part 2, and it deliberately crosses a Part 1 non-goal ("no
cross-session scheduling"). The reason is simple: spacing is the largest effect in the knowledge
base and the whole justification for the project, and a study session that forgets you is not a
study session.

Two commitments, both about being able to change my mind later.

**The log is append-only and richer than the scheduler.** One JSON line per answer, in a file you
can open in a text editor. State is *derived* by replaying it, so a better scheduler can be
fitted to real answers later instead of guessed at now — and switching schedulers costs nothing,
because nothing was ever overwritten.

**The scheduler is deliberately dull.** Get it right when it is due and the interval grows by a
fixed ratio; get it wrong and it goes back to a day. It is not SM-2, does not model difficulty, does
not pretend to. Rule ``SPC-02``'s geometric intervals are the same idea at document scale, and
using the same shape across sessions is the least surprising thing to do until there is data
saying otherwise.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from mimem.render import answer_on_screen, prompt_on_screen

if TYPE_CHECKING:
    from mimem.assistant.workspace import Workspace

#: The first interval after a correct answer, and the floor after a wrong one.
FIRST_INTERVAL_DAYS = 1.0

#: What a correct answer multiplies the interval by. The same ratio rule SPC-02 uses inside a
#: document, for the same reason: the forgetting between exposures is what makes the next one
#: work, so each gap should be longer than the last.
DEFAULT_RATIO = 2.5

#: No interval grows past this. Beyond a year, a review is a new introduction anyway.
MAX_INTERVAL_DAYS = 365.0


#: New cards the Study page starts in one day. The page asks one card at a time and so never met
#: ``select``'s ``max_new``: sitting down once could start every card, all due again tomorrow.
#: A choice, like ``max_new`` itself, and not a finding.
NEW_CARDS_PER_DAY = 6


@dataclass(frozen=True)
class Answer:
    """One recorded attempt. This is the line that goes in the file."""

    card_id: str
    programme_id: str
    correct: bool
    at: datetime
    interval_days: float  # the interval this answer *earned*, for the next time
    concept_id: str | None = None
    note: str = ""

    def to_json(self) -> str:
        payload: dict[str, Any] = {
            "card_id": self.card_id,
            "programme_id": self.programme_id,
            "concept_id": self.concept_id,
            "correct": self.correct,
            "at": self.at.isoformat(timespec="seconds"),
            "interval_days": round(self.interval_days, 3),
            "note": self.note,
        }
        return json.dumps(payload, ensure_ascii=False)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Answer:
        return cls(
            card_id=str(raw["card_id"]),
            programme_id=str(raw.get("programme_id", "")),
            concept_id=raw.get("concept_id"),
            correct=bool(raw.get("correct")),
            at=datetime.fromisoformat(str(raw["at"])),
            interval_days=float(raw.get("interval_days", FIRST_INTERVAL_DAYS)),
            note=str(raw.get("note", "")),
        )


@dataclass(frozen=True)
class CardState:
    """Where one card stands, derived from its answers."""

    card_id: str
    reviews: int
    correct: int
    last_at: datetime
    interval_days: float

    @property
    def due_at(self) -> datetime:
        return self.last_at + timedelta(days=self.interval_days)

    def is_due(self, now: datetime) -> bool:
        return now >= self.due_at


def next_interval(previous_days: float, correct: bool, ratio: float = DEFAULT_RATIO) -> float:
    """How long to wait before asking again."""
    if not correct:
        return FIRST_INTERVAL_DAYS
    if previous_days <= 0:
        return FIRST_INTERVAL_DAYS
    return min(previous_days * ratio, MAX_INTERVAL_DAYS)


@dataclass
class ReviewLog:
    """The append-only record of every answer, and the state derived from it."""

    path: Path
    _answers: list[Answer] = field(default_factory=list)
    _loaded: bool = False

    @classmethod
    def open(cls, root: Path) -> ReviewLog:
        return cls(path=root / "reviews.jsonl")

    def _load(self) -> list[Answer]:
        if self._loaded:
            return self._answers
        answers: list[Answer] = []
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    answers.append(Answer.from_dict(json.loads(line)))
                except (json.JSONDecodeError, KeyError, ValueError):
                    # A corrupt line loses one answer, not the history. Skipping beats
                    # refusing to start.
                    continue
        answers.sort(key=lambda a: a.at)
        self._answers, self._loaded = answers, True
        return answers

    def record(
        self,
        card_id: str,
        programme_id: str,
        correct: bool,
        *,
        concept_id: str | None = None,
        note: str = "",
        ratio: float = DEFAULT_RATIO,
        now: datetime | None = None,
        interval_days: float | None = None,
    ) -> Answer:
        """Append one answer and return it, with the interval it earned.

        ``interval_days`` is that interval when the caller knows more than this log does, as
        :func:`grade_card` does: it has seen the answers given to ``mimem quiz`` too.
        """
        now = now or datetime.now(UTC)
        interval = interval_days
        if interval is None:
            state = self.state().get(card_id)
            interval = next_interval(state.interval_days if state else 0.0, correct, ratio)
        answer = Answer(
            card_id=card_id,
            programme_id=programme_id,
            concept_id=concept_id,
            correct=correct,
            at=now,
            interval_days=interval,
            note=note,
        )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(answer.to_json() + "\n")
        self._load().append(answer)
        return answer

    def state(self) -> dict[str, CardState]:
        """Replay the log. Never stored, so the scheduler can change without a migration."""
        out: dict[str, CardState] = {}
        for answer in self._load():
            previous = out.get(answer.card_id)
            out[answer.card_id] = CardState(
                card_id=answer.card_id,
                reviews=(previous.reviews if previous else 0) + 1,
                correct=(previous.correct if previous else 0) + int(answer.correct),
                last_at=answer.at,
                interval_days=answer.interval_days,
            )
        return out

    def answers(self) -> list[Answer]:
        return list(self._load())


#: New cards offered in one session at most. See :func:`select`.
MAX_NEW = 6


def select(
    cards: list[dict[str, Any]],
    state: dict[str, CardState],
    *,
    count: int = 10,
    now: datetime | None = None,
    max_new: int = MAX_NEW,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """What to ask next: everything overdue, then a few new ones.

    Due cards come first because a card you are about to forget is worth more than a card you
    have never seen — and ``max_new`` exists because a freshly built programme has sixty cards
    and starting all of them at once produces sixty cards all due tomorrow.
    """
    now = now or datetime.now(UTC)
    due: list[dict[str, Any]] = []
    fresh: list[dict[str, Any]] = []

    for card in cards:
        card_state = state.get(str(card.get("id")))
        if card_state is None:
            fresh.append(card)
        elif card_state.is_due(now):
            due.append(card)

    due.sort(key=lambda c: state[str(c["id"])].due_at)
    fresh.sort(key=lambda c: -float(c.get("difficulty") or 0.0))

    chosen = due[:count]
    chosen += fresh[: max(0, min(max_new, count - len(chosen)))]
    return chosen, {"due": len(due), "new": len(fresh), "returned": len(chosen)}


# -- sessions over a workspace -------------------------------------------------------------------
#
# These were the bodies of the MCP tools of the same names. The web app's study page needs exactly
# the same answers, and the MCP server cannot be imported without the `mcp` extra, so they live
# here and both front ends call them: one notion of "due", whichever door the answer came in by.
# That includes `mimem quiz`, whose own log is read beside this one. `mimem.schedule` does the
# joining and builds on this module, so it is imported inside the functions.


def study_session(
    workspace: Workspace,
    programme_id: str | None = None,
    count: int = 8,
    *,
    new_per_day: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """What is due across every programme in ``workspace`` (or one), and a few new cards.

    ``new_per_day`` caps the cards started in one day, by the clock of the machine this runs on.
    Cards started in `mimem quiz` count towards it, because they come due like any other. Cards
    due for review are never held back.
    """
    from mimem.schedule import load_history

    now = now or datetime.now(UTC)
    history = load_history(workspace.root)
    state = history.states
    max_new = MAX_NEW
    if new_per_day is not None:
        max_new = min(max_new, max(0, new_per_day - history.started_on(now)))

    cards: list[dict[str, Any]] = []
    # A paper built twice, as a skim and then to study, gives the same cards in both. One answer
    # counts for both, so listing them twice asked the same question twice in one session.
    listed: set[str] = set()
    ids = [programme_id] if programme_id else [str(p["id"]) for p in workspace.list()]
    for pid in ids:
        for card in _cards(workspace, pid):
            if str(card.get("id")) in listed:
                continue
            listed.add(str(card.get("id")))
            card["programme_id"] = pid
            cards.append(card)

    chosen, counts = select(cards, state, count=count, now=now, max_new=max_new)
    return {
        "counts": counts,
        "total_cards": len(cards),
        "questions": [
            {
                "card_id": c.get("id"),
                "programme_id": c.get("programme_id"),
                "concept_id": c.get("concept_id"),
                "subject": c.get("subject"),
                "prompt": prompt_on_screen(c),
                "answer": answer_on_screen(c),
                "seen_before": str(c.get("id")) in state,
            }
            for c in chosen
        ],
    }


def grade_card(
    workspace: Workspace,
    card_id: str,
    programme_id: str,
    correct: bool,
    *,
    concept_id: str | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Record one answer in the workspace's log and say when the card comes back."""
    from mimem.quiz import Grade
    from mimem.schedule import Review, interval_after, load_history

    now = datetime.now(UTC)
    previous = load_history(workspace.root).states.get(card_id)
    grade = Grade.RIGHT if correct else Grade.WRONG
    interval = interval_after(Review(card_id, now, grade), previous)
    ReviewLog.open(workspace.root).record(
        card_id,
        programme_id,
        correct,
        concept_id=concept_id,
        note=note,
        now=now,
        interval_days=interval,
    )
    return {
        "card_id": card_id,
        "correct": correct,
        "reviews": (previous.reviews if previous else 0) + 1,
        "next_review": (now + timedelta(days=interval)).date().isoformat(),
        "interval_days": round(interval, 1),
    }


def review_status(workspace: Workspace, *, now: datetime | None = None) -> dict[str, Any]:
    """Totals, accuracy and what is due. ``accuracy`` is ``None`` before the first answer.

    Partly right, which only ``mimem quiz`` records, does not count as right.
    """
    from mimem.schedule import load_history

    history = load_history(workspace.root)
    answered = len(history.reviews)
    right = sum(state.correct for state in history.states.values())
    # Only cards that can be asked here: `mimem quiz` also runs on programmes built elsewhere.
    askable = {str(c.get("id")) for p in workspace.list() for c in _cards(workspace, str(p["id"]))}
    now = now or datetime.now(UTC)
    due = [s for s in history.states.values() if s.card_id in askable and s.is_due(now)]
    return {
        "answers_recorded": answered,
        "from_quiz": history.quiz_answers,
        "cards_started": len(history.states),
        "accuracy": round(right / answered, 2) if answered else None,
        "due_now": len(due),
        "log": str(ReviewLog.open(workspace.root).path),
        "quiz_log_problem": history.quiz_problem,
    }


def _cards(workspace: Workspace, programme_id: str) -> list[dict[str, Any]]:
    """A programme's cards, or none if its ``cards.json`` is gone."""
    path = workspace.directory(programme_id) / "cards.json"
    if not path.exists():
        return []
    cards: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8")).get("cards", [])
    return cards
