"""``audio.txt``: the narration as plain text for any outside text-to-speech app.

The golden file is the worked example (``docs/examples/sample-output.md``) planned under the
``drill`` profile with the scripted elaboration answers, the same programme that
``test_elaborate.py`` checks against the document. Regenerate it deliberately, after reading
the diff: ``MIMEM_UPDATE_GOLDEN=1 uv run pytest tests/unit/test_audio_txt.py``.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
from worked_example import ANSWERS  # type: ignore[import-not-found]

from mimem.concepts import build as build_registry
from mimem.config import Listener, Profile, load_profile
from mimem.elaborate import elaborate
from mimem.ir import BeatType, Document, Script
from mimem.llm import ScriptedClient
from mimem.plan import plan
from mimem.render import AUDIO_TXT_FILE, render, render_audio
from mimem.speak.chunks import speech_chunks

GOLDEN = Path(__file__).parent.parent / "fixtures" / "golden" / "worked-example.audio.txt"


@pytest.fixture
def worked_script(sample_doc: Document) -> tuple[Script, Document]:
    drill: Profile = load_profile("drill")
    registry = build_registry(sample_doc, Listener())
    elaborate(
        sample_doc,
        registry,
        drill,
        Listener(),
        ScriptedClient(dict(ANSWERS)),  # type: ignore[arg-type]
    )
    return plan(sample_doc, registry, drill, Listener()), sample_doc


def test_the_worked_example_matches_the_golden_file(worked_script: tuple[Script, Document]) -> None:
    script, doc = worked_script
    actual = render(script, doc).audio_txt
    if os.environ.get("MIMEM_UPDATE_GOLDEN"):
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN.write_text(actual, encoding="utf-8", newline="\n")
    assert actual == GOLDEN.read_text(encoding="utf-8")


def test_audio_txt_is_plain_text(worked_script: tuple[Script, Document]) -> None:
    script, doc = worked_script
    text = render(script, doc).audio_txt
    assert not re.search(r"[#*\[\]\d]", text)
    assert text.endswith("\n") and not text.endswith("\n\n")
    assert "\r" not in text


def test_audio_txt_says_what_the_engines_say(worked_script: tuple[Script, Document]) -> None:
    """Same words as the chunks ``mimem speak`` voices, and as ``audio.md``."""
    script, _ = worked_script
    voiced = " ".join(" ".join(c.text for c in speech_chunks(script)).split())
    assert " ".join(render(script).audio_txt.split()) == voiced
    assert " ".join(render_audio(script).split()) == voiced


def test_pauses_and_titles_are_paragraph_breaks(worked_script: tuple[Script, Document]) -> None:
    script, _ = worked_script
    paragraphs = render(script).audio_txt.strip().split("\n\n")
    assert all(p.strip() for p in paragraphs)
    assert len(paragraphs) >= sum(1 for c in speech_chunks(script) if c.has_pause)
    # every section title (the position beat) opens or is a paragraph of its own
    for beat in script.beats():
        if beat.type is BeatType.POSITION:
            assert any(
                p.startswith(beat.text.strip()) or p == beat.text.strip() for p in paragraphs
            )


def test_write_puts_audio_txt_beside_audio_md(
    worked_script: tuple[Script, Document], tmp_path: Path
) -> None:
    script, doc = worked_script
    written = render(script, doc).write(tmp_path)
    assert tmp_path / AUDIO_TXT_FILE in written
    assert (tmp_path / "audio.md").exists()
    assert b"\r" not in (tmp_path / AUDIO_TXT_FILE).read_bytes()
