"""Short skims, the sections folded inside them, questions on screen, and the daily limit."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from mimem.assistant.review import ReviewLog, study_session
from mimem.assistant.workspace import Workspace
from mimem.config import Settings, load_profile
from mimem.ir import BeatType, BlockKind
from mimem.pipeline import BuildResult, build_all
from mimem.render import prompt_on_screen

PAPER = Path(__file__).parents[1] / "fixtures/docs/synthetic-sensor-paper.md"

TOPICS = ("sputtered films", "etched beams", "NMC811 powders", "bonded wires", "sealed lids")


@pytest.fixture(scope="module")
def skim(tmp_path_factory: pytest.TempPathFactory) -> BuildResult:
    """A paper of many short sections, so that what a skim keeps of them has to be folded."""
    parts = ["# A made-up paper on resonators\n"]
    for n, topic in enumerate(TOPICS, start=1):
        parts.append(f"## {n}. {topic.capitalize() if topic.islower() else topic}\n")
        for k in range(4):
            parts.append(
                f"We found that {topic} lowered the resonant drift by {n}{k} % in test {k}. "
                f"The resonant drift of {topic} was measured on {n + k + 3} devices, and the "
                f"spread between devices stayed below {k + 1} % for the whole of run {n}{k}.\n"
            )
    root = tmp_path_factory.mktemp("folded")
    source = root / "paper.md"
    source.write_text("\n".join(parts), encoding="utf-8")
    profile = load_profile("skim", Settings()).model_copy(update={"duration_floor_seconds": 150.0})
    return build_all(source, root / "out", profile)


def test_a_short_paper_is_skimmed_to_about_half(tmp_path: Path) -> None:
    script = build_all(PAPER, tmp_path, load_profile("skim", Settings())).script
    assert 300 <= script.budget_seconds < 600
    assert script.est_seconds <= script.budget_seconds


def test_every_paragraph_is_read_under_its_own_section(skim: BuildResult) -> None:
    """The last section named before a paragraph is the one the paragraph is from (ORI-01)."""
    heading, home = "", {}
    for block in skim.doc.blocks:
        if block.kind is BlockKind.HEADING:
            heading = block.text.split(". ")[-1].lower()
        home[block.id] = heading

    said, changes = "", 0
    for section in skim.script.sections:
        for beat in section.beats():
            if beat.type is BeatType.POSITION or beat.text.startswith("Now the part on"):
                said = beat.text.lower()
                changes += beat.text.startswith("Now the part on")
            elif beat.type is BeatType.EXPOSITION:
                name = home[beat.spans[0].block_id].replace("nmc811", "nmc eight one one")
                assert name in said
            elif beat.type is BeatType.RECAP and beat.text.startswith("That was"):
                assert beat.text.removeprefix("That was ").lower() in said
    assert changes, "nothing was folded, so this tested nothing"


def test_the_question_on_screen_has_digits(tmp_path: Path) -> None:
    source = tmp_path / "paper.md"
    text = "NMC811 is a layered oxide that stores lithium. Every cell in the study used NMC811.\n"
    source.write_text("# Cathodes\n\n" + f"{text}\n" * 6, encoding="utf-8")
    build_all(source, tmp_path / "out", load_profile("study", Settings()))
    cards = json.loads((tmp_path / "out/cards.json").read_text(encoding="utf-8"))["cards"]
    card = next(c for c in cards if "NMC811" in c["subject"])
    assert "NMC811" not in card["prompt"]
    assert "NMC811" in prompt_on_screen(card)


def test_a_card_from_an_older_build_shows_its_spoken_question() -> None:
    assert prompt_on_screen({"prompt": "What is it?"}) == "What is it?"


def test_the_study_page_starts_a_few_cards_a_day(tmp_path: Path) -> None:
    workspace = Workspace(tmp_path)
    directory = workspace.programmes / "paper"
    directory.mkdir(parents=True)
    cards = [{"id": f"k_{n}", "prompt": "?", "answer": "!"} for n in range(5)]
    (directory / "cards.json").write_text(json.dumps({"cards": cards}), encoding="utf-8")
    (directory / "programme.json").write_text('{"id": "paper"}', encoding="utf-8")
    now = datetime(2026, 12, 28, 12, tzinfo=UTC)

    def asked(at: datetime) -> list[str]:
        session = study_session(workspace, count=1, new_per_day=2, now=at)
        return [str(q["card_id"]) for q in session["questions"]]

    for card_id in ("k_0", "k_1"):
        assert asked(now) == [card_id]
        ReviewLog.open(tmp_path).record(card_id, "paper", True, now=now)
    assert asked(now) == []

    # Tomorrow the two come back, and answering them does not use up the day's new cards.
    tomorrow = now + timedelta(days=1, hours=1)
    for card_id in ("k_0", "k_1", "k_2", "k_3"):
        assert asked(tomorrow) == [card_id]
        ReviewLog.open(tmp_path).record(card_id, "paper", True, now=tomorrow)
    assert asked(tomorrow) == []
