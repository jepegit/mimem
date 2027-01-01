"""The recap: a few questions, then what else to keep, written beside a finished programme."""

from __future__ import annotations

from pathlib import Path

import pytest

from mimem.brief import BriefError
from mimem.config import load_profile
from mimem.ir import BeatType
from mimem.llm.client import BaseClient, Request, Response
from mimem.llm.schemas import BriefPoint, RecapOut, RecapQuestion
from mimem.pipeline import build_all
from mimem.recap import write_recap

PAPER = """# Heat and cells

## Methods

We stored 24 cells at 45 °C for 300 days and measured each one every month.

## Results

Capacity decreased by 12.5% in the warm cells. The cold cells lost 3.1% in the same time.

## Limitations

Only one cell chemistry was tested, so the rates may not carry over to others.
"""

QUESTION = RecapQuestion(
    question="What did warm storage do to the cells?",
    text="Capacity in the warm cells decreased by 12.5%.",
    sources=[2],
)
LIMIT = BriefPoint(text="Only one cell chemistry was tested.", sources=[3])
GOOD = RecapOut(questions=[QUESTION], points=[LIMIT])


class _Writer(BaseClient):
    def __init__(self, *answers: RecapOut) -> None:
        self.answers = list(answers)

    def complete(self, request: Request) -> Response:
        return Response(data=self.answers.pop(0), model="fake")


@pytest.fixture
def programme(tmp_path: Path) -> Path:
    source = tmp_path / "paper.md"
    source.write_text(PAPER, encoding="utf-8")
    build_all(source, tmp_path / "out", load_profile("skim"))
    return tmp_path / "out"


def test_it_asks_before_it_tells(programme: Path) -> None:
    result = write_recap(programme, _Writer(GOOD))
    assert result.lint.ok, result.lint.errors
    asked, kept = result.script.sections
    kinds = [b.type for b in asked.beats()]
    assert kinds == [BeatType.POSITION, BeatType.PROMPT, BeatType.ANSWER]
    prompt, answer = asked.beats()[1:]
    assert prompt.pause_after >= 2.0, "a question with no time to answer is a sentence"
    assert answer.provenance is not None and answer.provenance.generator == "brief"
    assert kept.beats()[1].attrs["point"] == LIMIT.text
    assert result.script.cards[0].written_answer == QUESTION.text


def test_the_programme_it_belongs_to_is_not_touched(programme: Path) -> None:
    before = {p.name: p.read_bytes() for p in programme.iterdir() if p.is_file()}
    write_recap(programme, _Writer(GOOD))
    assert {p.name: p.read_bytes() for p in programme.iterdir() if p.is_file()} == before
    study = (programme / "recap" / "study.md").read_text(encoding="utf-8")
    assert "decreased by 12.5%. [1]" in study and "The cold cells lost 3.1%" in study
    assert f"{QUESTION.question}\n" in study, "a question to read needs no spoken cue"


def test_a_number_in_the_question_is_checked_too(programme: Path) -> None:
    invented = RecapQuestion(
        question="What made capacity fall by 40%?", text=QUESTION.text, sources=[2]
    )
    answer = RecapOut(questions=[invented], points=[LIMIT])
    result = write_recap(programme, _Writer(answer, answer))
    assert "could not be checked" in result.script.sections[0].beats()[-1].text
    assert "40%" in result.script.notes[0]


def test_it_needs_a_programme_and_a_model(programme: Path, tmp_path: Path) -> None:
    with pytest.raises(BriefError, match="not a finished programme"):
        write_recap(tmp_path, _Writer(GOOD))
    with pytest.raises(BriefError, match="written by a model"):
        write_recap(programme, None)
