"""The brief: a model writes it, and only what its own cited paragraphs support is spoken."""

from __future__ import annotations

from pathlib import Path

import pytest

from mimem.brief import BriefError, inspect_point
from mimem.config import Profile, load_profile
from mimem.ir import Block, BlockKind, Script
from mimem.lint.runner import lint_directory
from mimem.llm.client import BaseClient, LLMUnavailableError, Request, Response
from mimem.llm.schemas import BriefOut, BriefPoint
from mimem.pipeline import BuildResult, build_all

PAPER = """# Heat and cells

## Introduction

Batteries lose capacity when they are stored warm, and nobody had measured how fast.

## Methods

We stored 24 cells at 45 °C for 300 days and measured each one every month.

## Results

Capacity decreased by 12.5% in the warm cells. The cold cells lost 3.1% in the same time.

## Limitations

Only one cell chemistry was tested, so the rates may not carry over to others.
"""


def _point(text: str, *sources: int) -> BriefPoint:
    return BriefPoint(text=text, sources=list(sources))


def _brief(*results: BriefPoint, limits: list[BriefPoint] | None = None) -> BriefOut:
    return BriefOut(
        problem=[_point("Warm storage costs batteries capacity, at an unknown rate.", 1)],
        method=[_point("The authors stored 24 cells at 45 °C for 300 days.", 2)],
        results=list(results),
        limits=[_point("Only one cell chemistry was tested.", 4)] if limits is None else limits,
    )


GOOD = _point("Capacity in the warm cells decreased by 12.5%.", 3)
INVENTED = _point("Capacity in the warm cells decreased by 40%.", 3)


class _Writer(BaseClient):
    """Gives the prepared answers in turn, and keeps what it was asked."""

    def __init__(self, *answers: BriefOut | Exception) -> None:
        self.answers = list(answers)
        self.asked: list[Request] = []

    def complete(self, request: Request) -> Response:
        self.asked.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return Response(data=answer, model="fake")


def _build(
    tmp_path: Path, writer: _Writer | None, budget: float | None = None
) -> tuple[BuildResult, Path]:
    source = tmp_path / "paper.md"
    source.write_text(PAPER, encoding="utf-8")
    out = tmp_path / "out"
    return build_all(source, out, load_profile("brief"), client=writer, budget=budget), out


def test_a_brief_is_short_passes_the_linter_and_says_who_wrote_it(tmp_path: Path) -> None:
    writer = _Writer(_brief(GOOD))
    result, out = _build(tmp_path, writer)
    assert result.lint.ok, result.lint.errors
    assert len(writer.asked) == 1
    assert "[3] Capacity decreased by 12.5%" in writer.asked[0].document
    titles = [s.title for s in result.script.sections]
    assert titles == ["The problem", "What they did", "What they found", "The limits"]
    audio = (out / "audio.txt").read_text(encoding="utf-8")
    assert "An AI wrote this" in audio and "twelve point five percent" in audio
    assert "measured each one every month" not in audio, "the paper itself is not read out"


def test_the_written_track_shows_each_point_and_the_paragraphs_behind_it(tmp_path: Path) -> None:
    _, out = _build(tmp_path, _Writer(_brief(GOOD)))
    study = (out / "study.md").read_text(encoding="utf-8")
    assert "decreased by 12.5%. [3]" in study
    assert "[3] Capacity decreased by 12.5% in the warm cells. The cold cells lost 3.1%" in study


def test_question_rules_are_reported_as_not_checked(tmp_path: Path) -> None:
    """A brief asks nothing, and "passed" would say that its questions had been looked at."""
    result, out = _build(tmp_path, _Writer(_brief(GOOD)))
    assert {reason.split(":")[0] for reason in result.lint.skipped} == {"STR-02", "STR-06"}
    assert "STR-06" not in result.lint.checked_rules
    again = lint_directory(out, load_profile("brief"))
    assert again.skipped == result.lint.skipped and again.ok


def test_a_point_that_fails_is_sent_back_and_the_corrected_brief_is_used(tmp_path: Path) -> None:
    writer = _Writer(_brief(GOOD, INVENTED), _brief(GOOD))
    result, _ = _build(tmp_path, writer)
    assert len(writer.asked) == 2
    assert INVENTED.text in writer.asked[1].instruction
    assert result.script.notes == []


def test_a_point_that_fails_twice_is_left_out_and_recorded(tmp_path: Path) -> None:
    again = _brief(GOOD, INVENTED)
    result, out = _build(tmp_path, _Writer(again, again))
    assert "forty percent" not in (out / "audio.txt").read_text(encoding="utf-8")
    assert INVENTED.text in result.script.notes[0]
    assert result.elaboration is not None
    assert [d.concept for d in result.elaboration.degraded] == [INVENTED.text]


@pytest.mark.parametrize("budget", [None, 1.0])
def test_a_correction_that_cannot_happen_keeps_what_passed(
    tmp_path: Path, budget: float | None
) -> None:
    writer = _Writer(_brief(GOOD, INVENTED), LLMUnavailableError("offline"))
    writer.budget_unit = "calls"  # type: ignore[attr-defined]
    result, _ = _build(tmp_path, writer, budget)
    assert result.elaboration is not None
    assert "the correction" in [d.concept for d in result.elaboration.degraded]
    assert any(GOOD.text == b.attrs.get("point") for b in result.script.beats())


def test_nothing_checkable_is_a_failure_and_not_an_empty_brief(tmp_path: Path) -> None:
    with pytest.raises(BriefError, match="none of the results"):
        _build(tmp_path, _Writer(_brief(INVENTED), _brief(INVENTED)))


def test_without_a_model_there_is_no_brief(tmp_path: Path) -> None:
    with pytest.raises(BriefError, match="AI on"):
        _build(tmp_path, None)


@pytest.mark.parametrize(
    ("limits", "said"),
    [
        ([], "Nothing was found in the paper"),
        ([_point("The authors tested only 9 chemistries.", 4)], "could not be checked"),
    ],
)
def test_an_empty_part_says_which_kind_of_empty_it_is(
    tmp_path: Path, limits: list[BriefPoint], said: str
) -> None:
    answer = _brief(GOOD, limits=limits)
    result, _ = _build(tmp_path, _Writer(answer, answer))
    assert said in result.script.sections[-1].beats()[-1].text


@pytest.mark.parametrize(
    ("text", "sources", "kind"),
    [
        ("Capacity decreased by 12.5%.", (1,), None),
        ("Capacity decreased by 12.5%.", (2,), "number"),  # true, but not in what it cites
        ("Capacity increased by 12.5%.", (1,), "direction"),
        ("Capacity decreased by forty percent.", (1,), "number"),
        ("Capacity decreased.", (9,), "source"),
    ],
)
def test_each_point_is_checked_against_its_own_paragraphs(
    text: str, sources: tuple[int, ...], kind: str | None
) -> None:
    paragraphs = {
        1: Block(id="a", kind=BlockKind.PARAGRAPH, text="Capacity decreased by 12.5%.", order=0),
        2: Block(id="b", kind=BlockKind.PARAGRAPH, text="We stored 24 cells.", order=1),
    }
    found = inspect_point(_point(text, *sources), paragraphs)
    assert [f.kind for f in found] == ([kind] if kind else [])


def test_old_scripts_still_load_as_programmes() -> None:
    assert Script.model_fields["brief"].default is False
    assert Profile(name="study").brief_minutes is None
