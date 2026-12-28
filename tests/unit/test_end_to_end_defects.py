"""What building made-up battery papers found, after the quiz, skim and Study page were merged.

Each of these passed its own tests and was still wrong once a paper with ordinary battery units,
or a title with square brackets in it, went all the way through.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from mimem.assistant.review import grade_card, study_session
from mimem.assistant.workspace import Workspace
from mimem.cli import app
from mimem.concepts.extract import extract
from mimem.config import load_profile
from mimem.ir import Block, BlockKind, Document, SourceMeta
from mimem.verbalize import verbalize_text


@pytest.mark.parametrize(
    ("written", "spoken"),
    [
        ("820 mAh g-1.", "eight hundred and twenty milliamp hours per gram."),
        ("820 mAh g\u22121", "eight hundred and twenty milliamp hours per gram"),
        ("2 A g⁻¹", "two amps per gram"),
        ("1 mA cm-2 before", "one milliamp per square centimetre before"),
        ("10 W m-2 K-1", "ten watts per square metre per kelvin"),
        ("120 m2 g-1", "one hundred and twenty square metres per gram"),
        ("5 x 10-3 S cm-1", "five times ten to the power minus three siemens per centimetre"),
        ("9.8 m s-2", "nine point eight metres per square second"),
        ("15 wt% salt", "fifteen weight percent salt"),
        ("15 wt.% salt", "fifteen weight percent salt"),
        ("5 at% Si and 3 vol% FEC", "five atomic percent Si and three volume percent FEC"),
    ],
)
def test_units_set_apart_by_spaces_are_said(written: str, spoken: str) -> None:
    assert verbalize_text(written, load_profile("study")) == spoken


@pytest.mark.parametrize("name", ["after 5 h A-1 failed", "sample g-1", "the 5 cells in s-1"])
def test_a_name_after_a_number_is_not_a_unit(name: str) -> None:
    assert " per " not in verbalize_text(name, load_profile("study"))


def test_a_unit_is_not_a_concept() -> None:
    texts = ["We ran symmetric cells at 1 mA cm-2 and at 2 mA cm-2.", "We studied the T-2 toxin."]
    blocks = [Block(id=f"b_{i}", kind=BlockKind.PARAGRAPH, text=texts[i % 2]) for i in range(8)]
    doc = Document(id="d_1", source=SourceMeta(format="md"), blocks=blocks)
    found = {c.canonical.lower() for c in extract(doc)}
    assert "t-2 toxin" in found and any("symmetric cells" in name for name in found)
    assert not any("cm-2" in name for name in found)


def _programme(directory: Path, title: str = "A paper") -> None:
    directory.mkdir(parents=True)
    card = {"id": "k_1", "prompt": "How long?", "answer": "ten hours", "written_answer": "10 h"}
    (directory / "cards.json").write_text(
        json.dumps({"doc_id": "d_1", "cards": [card]}), encoding="utf-8"
    )
    (directory / "manifest.json").write_text(
        json.dumps({"source": {"title": title}}), encoding="utf-8"
    )
    (directory / "programme.json").write_text(json.dumps({"id": directory.name}), encoding="utf-8")


@pytest.mark.parametrize("title", ["Zinc in [bmim][OTf] water", "Odd [/] title"])
def test_the_quiz_prints_the_whole_title(tmp_path: Path, title: str) -> None:
    """Rich read "[bmim]" as a style and dropped it, and "[/]" as one to close."""
    _programme(tmp_path / "p", title)
    result = CliRunner().invoke(
        app, ["quiz", str(tmp_path / "p"), "--db", str(tmp_path / "r.sqlite")], input="\nr\n"
    )
    assert result.exit_code == 0, result.output
    assert title in result.output


def test_a_paper_built_twice_is_asked_once(tmp_path: Path) -> None:
    workspace = Workspace(tmp_path)
    _programme(workspace.programmes / "skim")
    _programme(workspace.programmes / "study")

    session = study_session(workspace)
    assert session["total_cards"] == 1 and session["counts"]["new"] == 1
    assert len(session["questions"]) == 1

    grade_card(workspace, "k_1", str(session["questions"][0]["programme_id"]), True)
    assert study_session(workspace)["questions"] == []
