"""What a question may be about, and passages whose words have run together.

Both came from building six open papers from other fields. Jan Petter chose what to do about them.
Every sentence below is invented.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from mimem.concepts.extract import extract
from mimem.config import load_profile
from mimem.ir import Block, BlockKind, Document, SourceMeta, TriageAction
from mimem.pipeline import BuildResult, build_all
from mimem.triage.report import drop_report
from mimem.triage.rules import is_run_together, triage


def _subjects(*sentences: str) -> set[str]:
    blocks = [
        Block(id=f"b_{i}", kind=BlockKind.PARAGRAPH, text=text, order=i)
        for i, text in enumerate(sentences)
    ]
    source = SourceMeta(path="p.md", format="md", sha256="0" * 64)
    found = extract(Document(id="d", source=source, blocks=blocks))
    return {c.canonical.lower() for c in found}


@pytest.mark.parametrize(
    ("phrase", "sentences"),
    [
        ("attitudes toward", ["We asked about attitudes toward {}."]),
        ("berg et al", ["Berg et al. counted {} by hand."]),
        ("harbour crew's", ["The harbour crew's {} was old."]),
        ("boat attempted", ["The boat attempted to reach {}."]),
        ("continued from previous", ["Continued from previous page {}."]),
    ],
)
def test_a_cut_off_phrase_or_a_name_is_not_a_subject(phrase: str, sentences: list[str]) -> None:
    things = ["tides", "rafts", "sails", "ropes", "nets"]
    assert phrase not in _subjects(*(s.format(t) for s in sentences for t in things))


def test_the_front_half_of_a_longer_term_is_not_a_subject() -> None:
    found = _subjects(
        "Narrow tidal basins fill late.",
        "We mapped narrow tidal basins here.",
        "The narrow tidal basin was dry.",
        "Few narrow tidal inlets are deep.",
        "All narrow tidal basins silt up.",
    )
    assert "narrow tidal" not in found


def test_a_term_that_often_stands_before_a_noun_is_still_a_subject() -> None:
    found = _subjects(
        "Tide prediction models are slow.",
        "We need tide prediction.",
        "Good tide prediction is rare.",
        "The tide prediction errors were small.",
        "They teach tide prediction at sea.",
    )
    assert "tide prediction" in found


def test_a_noun_and_its_verb_are_not_a_subject() -> None:
    found = _subjects(
        *(f"The pilots miss the {x} at night." for x in ("buoy", "pier", "rock", "bar"))
    )
    assert "pilots miss" not in found


WELDED = "Turnitoffwhenthetideisout.Canyoumovetheboatabitcloser? Yes, thenwecanallgohomebeforedark."


@pytest.mark.parametrize(
    "text",
    [
        "We used bis(trifluoromethanesulfonyl)imide in the cell and dried it before the test.",
        "Lithium trifluoromethanesulfonate.",
        "The boats came home and the crew slept.",
    ],
)
def test_long_words_are_not_run_together_text(text: str) -> None:
    assert not is_run_together(text)
    assert is_run_together(WELDED)


@pytest.fixture(scope="module", params=["skim", "study"])
def built(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[BuildResult]:
    tmp: Path = tmp_path_factory.mktemp(request.param)
    source = tmp / "paper.md"
    prose = "The tide in the bay turned late, and the boats waited for it until the evening. "
    source.write_text(
        f"# Boats\n\n## Introduction\n\n{prose * 4}\n\n## Results\n\n{prose * 3}\n\n{WELDED}\n",
        encoding="utf-8",
    )
    yield build_all(source, tmp / "out", load_profile(request.param))


def test_run_together_text_is_not_spoken_but_is_listed(built: BuildResult) -> None:
    welded = "Turnitoffwhenthetideisout"
    [record] = [p for p in built.script.left_out if p.rule == "COH-06"]
    assert record.section == "Results" and welded in record.text
    assert not any(welded in beat.text for s in built.script.sections for beat in s.beats())
    study = (built.out_dir / "study.md").read_text(encoding="utf-8")
    assert "lost the spaces between the words" in study and welded in study
    assert drop_report(built.doc, built.script).count(welded) == 1


def test_triage_says_why() -> None:
    source = SourceMeta(path="p.md", format="md", sha256="0" * 64)
    block = Block(id="b_0", kind=BlockKind.PARAGRAPH, text=WELDED, order=0)
    decision = triage(Document(id="d", source=source, blocks=[block])).blocks[0].triage
    assert decision is not None
    assert (decision.action, decision.rule) == (TriageAction.DROP, "COH-06")
