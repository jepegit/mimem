"""`mimem anki`: a programme's cards as a text file Anki imports."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from mimem.anki import ANKI_FILE, export_anki
from mimem.cli import app
from mimem.quiz import load_programme

runner = CliRunner()


def _card(number: int = 1, **changes: Any) -> dict[str, Any]:
    return {
        "id": f"k_{number}",
        "prompt": f"What did kettle number {number} reach?",
        "answer": "Here's the answer about the kettle. It reached ninety degrees.",
        "written_answer": "It reached 90 °C.",
    } | changes


def _programme(directory: Path, *cards: dict[str, Any], title: str = "Kettles at rest") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "cards.json").write_text(
        json.dumps({"doc_id": "d_test", "profile": "study", "cards": cards}), encoding="utf-8"
    )
    (directory / "manifest.json").write_text(
        json.dumps({"source": {"title": title}}), encoding="utf-8"
    )
    return directory


def _read(path: Path) -> tuple[list[str], list[list[str]]]:
    """The header lines, and the rows as Anki's own CSV reader splits them."""
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    headers = [line.rstrip("\n") for line in lines if line.startswith("#")]
    rows = list(csv.reader(lines[len(headers) :], delimiter="\t"))
    return headers, rows


def _export(directory: Path, deck: str | None = None) -> tuple[list[str], list[list[str]]]:
    out = directory / ANKI_FILE
    export_anki(load_programme(directory), out, deck=deck)
    return _read(out)


def test_the_headers_tell_anki_how_to_read_the_file(tmp_path: Path) -> None:
    headers, _ = _export(_programme(tmp_path, _card()))
    assert headers == [
        "#separator:tab",
        "#html:true",
        "#notetype:Basic",
        "#deck:mimem::Kettles at rest",
        "#tags column:3",
        "#guid column:4",
    ]


def test_a_card_becomes_a_note_with_its_written_forms_its_paper_and_its_id(tmp_path: Path) -> None:
    card = _card(written_prompt="What did kettle 1 reach?")
    _, rows = _export(_programme(tmp_path, card))
    front = "What did kettle 1 reach?<br><br><small>Kettles at rest</small>"
    assert rows == [[front, "It reached 90 °C.", "mimem", "k_1"]]


def test_a_card_from_an_older_build_falls_back_to_the_spoken_forms(tmp_path: Path) -> None:
    _, rows = _export(_programme(tmp_path, _card(written_answer=None)))
    assert rows[0][0].startswith("What did kettle number 1 reach?")
    assert rows[0][1] == "Here's the answer about the kettle. It reached ninety degrees."


def test_symbols_tabs_quotes_and_line_breaks_survive(tmp_path: Path) -> None:
    card = _card(prompt='#1: was "x\ty" <5 & rising?', written_answer="Yes.\nIt was < 5.")
    path = _programme(tmp_path, card, title="Heat & <steam>")
    _, rows = _export(path)
    assert len(rows) == 1
    assert rows[0][0] == (
        '#1: was "x\ty" &lt;5 &amp; rising?<br><br><small>Heat &amp; &lt;steam&gt;</small>'
    )
    assert rows[0][1] == "Yes.<br>It was &lt; 5."


def test_a_question_that_starts_with_a_hash_is_not_a_comment_line(tmp_path: Path) -> None:
    """Anki skips a line whose first character is #, so every field is quoted."""
    path = _programme(tmp_path, _card(prompt="#1 or #2?"))
    export_anki(load_programme(path), path / ANKI_FILE)
    assert path.joinpath(ANKI_FILE).read_text(encoding="utf-8").splitlines()[6].startswith('"#1')


@pytest.mark.parametrize(
    ("title", "deck"),
    [
        ("Ions:: a\n second look", "mimem::Ions: a second look"),
        ("Kettles: at rest", "mimem::Kettles: at rest"),
    ],
)
def test_a_title_makes_one_deck_on_one_line(tmp_path: Path, title: str, deck: str) -> None:
    """``::`` starts a subdeck in Anki, and a line break would end the header."""
    headers, _ = _export(_programme(tmp_path, _card(), title=title))
    assert f"#deck:{deck}" in headers


def test_the_deck_can_be_chosen_subdecks_included(tmp_path: Path) -> None:
    headers, _ = _export(_programme(tmp_path, _card()), deck="Reading::Kettles")
    assert "#deck:Reading::Kettles" in headers


def test_cards_anki_would_lose_are_left_out_and_counted(tmp_path: Path) -> None:
    """Anki keeps one note per id, so a second card with the same id would vanish on import."""
    blank = _card(2, answer="", written_answer=None)
    path = _programme(tmp_path, _card(), blank, _card(1, prompt="Another?"), _card(3))
    result = export_anki(load_programme(path), path / ANKI_FILE)
    assert (result.exported, result.no_answer, result.repeated_id) == (2, 1, 1)
    _, rows = _read(path / ANKI_FILE)
    assert [row[3] for row in rows] == ["k_1", "k_3"]


# -- the command ---------------------------------------------------------------------------------


def test_the_command_writes_beside_the_cards_by_default(tmp_path: Path) -> None:
    path = _programme(tmp_path / "paper", _card(), _card(2))
    result = runner.invoke(app, ["anki", str(path)])
    assert result.exit_code == 0, result.output
    assert "2 cards" in result.output
    assert len(_read(path / ANKI_FILE)[1]) == 2


def test_the_command_takes_a_file_and_a_deck(tmp_path: Path) -> None:
    path = _programme(tmp_path / "paper", _card())
    out = tmp_path / "new" / "kettles.txt"
    result = runner.invoke(app, ["anki", str(path), "--out", str(out), "--deck", "Kettles"])
    assert result.exit_code == 0, result.output
    assert "#deck:Kettles" in _read(out)[0]
    assert not (path / ANKI_FILE).exists()


def test_the_command_says_what_it_left_out(tmp_path: Path) -> None:
    path = _programme(tmp_path, _card(), _card(), _card(2, answer="", written_answer=None))
    output = " ".join(runner.invoke(app, ["anki", str(path)]).output.split())
    assert "1 left out: no answer" in output
    assert "1 left out: same id as an earlier card" in output


def test_nothing_to_export_is_an_error_and_writes_no_file(tmp_path: Path) -> None:
    path = _programme(tmp_path, _card(answer="", written_answer=None))
    assert runner.invoke(app, ["anki", str(path)]).exit_code == 1
    assert not (path / ANKI_FILE).exists()


def test_a_directory_without_cards_is_an_error(tmp_path: Path) -> None:
    result = runner.invoke(app, ["anki", str(tmp_path)])
    assert result.exit_code == 1
    assert "cards.json" in result.output
