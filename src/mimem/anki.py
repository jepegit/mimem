"""`mimem anki`: a programme's cards as a text file that Anki imports.

For people who already have a review habit in Anki. No design rule asks for this; it is an exit
from mimem, and it changes no other file.

**Plain text, not an ``.apkg``.** Anki reads tab-separated text with its own ``#`` header lines
(Anki 2.1.54 and later), which the standard library can write and a person can read. An ``.apkg``
is a database in Anki's internal schema and would need a dependency to follow it.

**Each note carries its card id as Anki's GUID.** Without one, Anki takes the question to be what
makes a note unique, and "What does capacity mean?" from two papers overwrote each other. With
one, both stay, and importing a rebuilt programme updates the text of a note while its review
history is kept.
"""

from __future__ import annotations

import csv
import html
import io
from dataclasses import dataclass
from pathlib import Path

from mimem.quiz import Programme
from mimem.render import answer_on_screen, prompt_on_screen

ANKI_FILE = "anki.txt"
ROOT_DECK = "mimem"
TAG = "mimem"


@dataclass(frozen=True)
class AnkiExport:
    """What went into the file, and what did not."""

    path: Path
    deck: str
    exported: int
    no_answer: int
    repeated_id: int


def export_anki(programme: Programme, out: Path, *, deck: str | None = None) -> AnkiExport:
    """Write the programme's cards to ``out``. With nothing to export, no file is written."""
    title = _one_line(programme.title)
    # ``::`` separates a deck from its subdeck, so a title that has it would make two.
    deck_name = _one_line(deck) if deck else f"{ROOT_DECK}::{title.replace('::', ':')}"
    source = f"<br><br><small>{_as_html(title)}</small>"

    rows: list[list[str]] = []
    seen: set[str] = set()
    no_answer = repeated_id = 0
    for card in programme.cards:
        card_id = str(card["id"])
        answer = answer_on_screen(card).strip()
        if not answer:
            no_answer += 1
        elif card_id in seen:
            # Builds from before December 2026 could give two cards one id. Anki keeps one note
            # per GUID, so the second would disappear on import without a word.
            repeated_id += 1
        else:
            seen.add(card_id)
            question = _as_html(prompt_on_screen(card)) + source
            rows.append([question, _as_html(answer), TAG, card_id])

    if rows:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(_render(rows, deck_name), encoding="utf-8", newline="\n")
    return AnkiExport(out, deck_name, len(rows), no_answer, repeated_id)


def _render(rows: list[list[str]], deck: str) -> str:
    buffer = io.StringIO()
    # No ``#columns`` line: with one, Anki matches fields by name, and in a Norwegian Anki, whose
    # fields are Forside and Bakside, every answer was dropped. Without it they match by position.
    buffer.write(
        "#separator:tab\n"
        "#html:true\n"
        "#notetype:Basic\n"
        f"#deck:{deck}\n"
        "#tags column:3\n"
        "#guid column:4\n"
    )
    # Quote everything: Anki skips an unquoted line that starts with ``#`` as a comment.
    csv.writer(buffer, delimiter="\t", quoting=csv.QUOTE_ALL, lineterminator="\n").writerows(rows)
    return buffer.getvalue()


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _as_html(text: str) -> str:
    return html.escape(text.strip(), quote=False).replace("\n", "<br>")
