"""The per-stage progress hook, and the shared speak and explain functions the front ends use."""

from __future__ import annotations

from pathlib import Path

import pytest

from mimem.config import load_profile
from mimem.explain import explain_beat, inspect_document
from mimem.pipeline import STAGES, build_all
from mimem.speak import SilentEngine, check_format, speak_programme


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory, paper_pdf_path: Path) -> tuple:
    out = tmp_path_factory.mktemp("stages")
    seen: list[tuple[str, str]] = []
    result = build_all(
        paper_pdf_path,
        out,
        load_profile("study"),
        on_stage=lambda name, outcome: seen.append((name, outcome)),
    )
    return result, seen


@pytest.fixture(scope="module")
def paper_pdf_path() -> Path:
    return Path(__file__).resolve().parents[1] / "fixtures" / "docs" / "synthetic-paper.pdf"


def test_every_stage_is_reported_once(built: tuple) -> None:
    _, seen = built
    assert sorted(name for name, _ in seen) == sorted(STAGES)


def test_local_mode_reports_elaboration_as_skipped_not_absent(built: tuple) -> None:
    _, seen = built
    assert ("elaborate", "skipped") in seen
    assert all(outcome == "done" for name, outcome in seen if name != "elaborate")


def test_explain_matches_the_script(built: tuple) -> None:
    result, _ = built
    beat = next(b for b in result.script.beats() if b.spans)
    explained = explain_beat(result.script, beat.id, result.doc)
    assert explained.rules == list(beat.rules)
    assert explained.sources and explained.sources[0].text


def test_explain_without_the_ir_says_the_text_is_unavailable(built: tuple) -> None:
    result, _ = built
    beat = next(b for b in result.script.beats() if b.spans)
    explained = explain_beat(result.script, beat.id, None)
    assert explained.sources[0].text is None
    assert explained.sources[0].missing


def test_explain_refuses_an_unknown_beat(built: tuple) -> None:
    result, _ = built
    with pytest.raises(KeyError):
        explain_beat(result.script, "t_nope", result.doc)


def test_inspection_counts_the_blocks(built: tuple) -> None:
    result, _ = built
    found = inspect_document(result.doc, load_profile("study"), show=2)
    assert sum(n for _, n in found.kinds) == len(result.doc.blocks)
    assert found.outline
    assert len(found.sample) == 2


def test_an_unknown_format_is_refused_before_synthesis() -> None:
    with pytest.raises(ValueError, match="unknown format"):
        check_format("flac")


def test_speak_programme_writes_the_wav_and_the_timing_map(built: tuple, tmp_path: Path) -> None:
    result, _ = built
    spoken = speak_programme(result.script, SilentEngine(), tmp_path, audio_format="wav")
    assert spoken.wav.exists() and spoken.written[1].name == "timings.json"
    assert spoken.mp3 is None and spoken.mp3_error is None
    assert spoken.synthesis.seconds > 0
