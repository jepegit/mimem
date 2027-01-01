"""The four artefacts.

The interesting property is not that each renderer produces text -- it is that ``audio.md`` and
``study.md`` are *different*, in the specific ways the knowledge base (§4.6) and rules ``NUM-06``
and ``GRD-04`` require. The audio track drops what cannot be spoken; the written track keeps it,
with a page number, so nothing exact is ever destroyed by the act of saying it out loud.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mimem.ir import Beat, BeatType, Card, Script, SourceMeta
from mimem.lint import lint
from mimem.render import (
    answer_on_screen,
    render,
    render_audio,
    render_cards,
    render_manifest,
    render_study,
)


def test_the_audio_track_is_only_what_gets_said(interphase_script: Script) -> None:
    audio = render_audio(interphase_script)
    assert "<sub>" not in audio
    assert "p1" not in audio.split()
    for beat in interphase_script.beats():
        if beat.text.strip():
            assert beat.text.strip() in audio


def test_the_audio_track_passes_the_speakability_rules(interphase_script: Script) -> None:
    """The whole point of stage 5 and of the scaffolding templates going through it."""
    report = lint(render_audio(interphase_script))
    assert report.ok, report.summary()


def test_the_written_track_keeps_what_the_audio_dropped(interphase_script: Script) -> None:
    """Rules NUM-06 and GRD-04: the exact source, and a page to open."""
    study = render_study(interphase_script)
    source_sentence = next(
        b.written_text
        for b in interphase_script.beats()
        if b.type is BeatType.EXPOSITION and b.written_text
    )
    assert source_sentence.split(".")[0] in study
    assert "<sub>p" in study  # a locator on the grounded beats


def test_the_two_tracks_are_not_the_same_document(interphase_script: Script) -> None:
    assert render_audio(interphase_script) != render_study(interphase_script)


def test_the_written_track_marks_who_wrote_each_beat(interphase_script: Script) -> None:
    """Rule VOI-02: a reader is never in doubt about whose claim they are reading."""
    study = render_study(interphase_script)
    assert "*orientation:*" in study
    assert "**Q.**" in study and "**A.**" in study


def test_cards_carry_everything_part_two_needs(interphase_script: Script) -> None:
    payload = json.loads(render_cards(interphase_script))
    assert payload["cards"]
    for card in payload["cards"]:
        assert card["prompt"] and card["answer"]
        assert card["concept_id"]
        assert card["prompt_type"] in {
            "definition",
            "mechanism",
            "distinction",
            "value",
            "recall",
        }
        assert card["spans"]  # rule RET-05: the source of the answer


def test_cards_json_carries_both_forms_of_the_answer(interphase_script: Script) -> None:
    for card in json.loads(render_cards(interphase_script))["cards"]:
        assert card["answer"].startswith("Here's the answer about")
        assert card["written_answer"]
        assert not card["written_answer"].startswith("Here's the answer about")


def test_the_screen_gets_the_written_answer() -> None:
    card = {"answer": "It fell by five percent.", "written_answer": "It fell by 5 %."}
    assert answer_on_screen(card) == "It fell by 5 %."


@pytest.mark.parametrize("written", [{}, {"written_answer": None}, {"written_answer": ""}])
def test_a_card_from_an_older_build_still_shows_its_answer(written: dict[str, str | None]) -> None:
    """Programmes built before ``written_answer`` existed are still on people's disks."""
    card = {"answer": "It fell by five percent.", **written}
    assert answer_on_screen(card) == "It fell by five percent."


def _asked(**written: str) -> Script:
    """A programme of one question: held open at the start, then asked and answered."""
    card = Card(
        id="k_1",
        subject="TP53",
        prompt="What did they report for TP five three?",
        answer="Here's the answer about TP five three. It fell by five percent.",
        **written,
    )
    return Script(
        doc_id="d",
        source=SourceMeta(),
        cards=[card],
        opening=[
            Beat(id="t_0", type=BeatType.PREQUESTION, text=f"First. {card.prompt}", card_id="k_1")
        ],
        review=[
            Beat(
                id="t_1",
                type=BeatType.PROMPT,
                text=f"{card.prompt} Take a few seconds.",
                card_id="k_1",
            ),
            Beat(id="t_2", type=BeatType.ANSWER, text=card.answer, card_id="k_1"),
        ],
    )


def test_the_written_track_shows_questions_and_answers_as_written() -> None:
    """Rule NUM-06. study.md printed "five percent" beside a card that held "5 %"."""
    script = _asked(
        written_prompt="What did they report for TP53?", written_answer="It fell by 5 %."
    )
    study = render_study(script)
    assert "First. What did they report for TP53?" in study
    assert "**Q.** What did they report for TP53?\n" in study
    assert "**A.** It fell by 5 %." in study
    assert "five" not in study
    assert "five percent" in render_audio(script), "what is heard does not change"


def test_an_older_programme_keeps_its_spoken_questions_and_answers() -> None:
    study = render_study(_asked())
    assert "**Q.** What did they report for TP five three? Take a few seconds." in study
    assert "**A.** Here's the answer about TP five three. It fell by five percent." in study


def test_the_manifest_is_the_audit_trail(interphase_script: Script) -> None:
    payload = json.loads(render_manifest(interphase_script))
    assert payload["duration"]["estimated_seconds"] > 0
    assert payload["concepts"]
    first = next(iter(payload["concepts"].values()))
    assert "signals" in first  # rule DIF-01: the scores are auditable
    assert first["exposures"]  # rule SPC-03
    assert payload["schedule"]


def test_every_chunk_is_addressable_and_timed(interphase_script: Script) -> None:
    """Rule TTS-03: part two re-synthesises only the beats that changed."""
    chunks = json.loads(render_manifest(interphase_script))["chunks"]
    assert chunks
    ids = [c["id"] for c in chunks]
    assert len(ids) == len(set(ids))
    assert all(len(c["sha256"]) == 64 for c in chunks)
    assert chunks == sorted(chunks, key=lambda c: c["at_seconds"])


def test_pauses_live_in_the_manifest_not_in_the_audio(interphase_script: Script) -> None:
    """A break marker inside audio.md is either unspeakable or spoken aloud (rules TTS-01/02)."""
    chunks = json.loads(render_manifest(interphase_script))["chunks"]
    assert any(c["pause_after"] > 0 for c in chunks)
    assert "break" not in render_audio(interphase_script).lower()


def test_writing_produces_the_five_files(interphase_script: Script, tmp_path: Path) -> None:
    written = render(interphase_script).write(tmp_path)
    assert {p.name for p in written} == {
        "audio.md",
        "audio.txt",
        "study.md",
        "cards.json",
        "manifest.json",
    }
    assert all(p.read_text(encoding="utf-8").strip() for p in written)


def test_the_cut_beats_are_listed_where_a_reader_will_find_them(
    interphase_script: Script,
) -> None:
    """Rule COH-05: nothing vanishes silently, including our own scaffolding."""
    from mimem.plan.budget import enforce

    enforce(interphase_script, budget=1.0)
    study = render_study(interphase_script)
    assert "Cut to fit the duration budget" in study


def test_the_manifest_records_what_stage_six_did(interphase_script: Script) -> None:
    """`mimem.elaborate` promised this in its own docstring for five milestones.

    "Every task has a degradation path ... the manifest always says what happened." It did not:
    the report was computed and dropped, and nothing noticed because with no model configured
    there is nothing in it to miss. The first live run made it visible.
    """
    from mimem.elaborate import Absence
    from mimem.elaborate.run import Degradation, ElaborationReport

    report = ElaborationReport()
    report.attempted["gloss"] = 2
    report.succeeded["gloss"] = 1
    report.degraded.append(
        Degradation("gloss", "drift", "no key", "the source's own sentence", Absence.NOT_CONFIGURED)
    )

    manifest = json.loads(render_manifest(interphase_script, None, report))

    section = manifest["elaboration"]
    assert section["attempted"] == {"gloss": 2}
    assert section["succeeded"] == {"gloss": 1}
    assert section["degraded"][0]["kind"] == "not configured"
    assert section["absences"] == {"not configured": 1}
    assert "dollars" in section["cost"]


def test_a_manifest_without_a_report_has_no_elaboration_section(
    interphase_script: Script,
) -> None:
    """`replan` re-runs stages 7 to 9, so there is nothing new to record and it says nothing."""
    assert "elaboration" not in json.loads(render_manifest(interphase_script))
