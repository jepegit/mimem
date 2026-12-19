"""Choosing a voice in the app. No network: the ElevenLabs listing and engine are stand-ins."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")

from web_support import build, client, settings, upload

from mimem.speak import EngineError, EngineOptions, SilentEngine, Voice
from mimem.web import WebSettings, jobs
from mimem.web import settings as web_settings
from mimem.web.voices import list_voices

ALICE = Voice(id="alice-id", name="Alice", locale="british")


def test_the_upload_page_lists_the_accounts_voices(tmp_path: Path) -> None:
    page = client(tmp_path, elevenlabs_voices=lambda: [ALICE]).get("/").text
    assert '<option value="elevenlabs:alice-id">Alice (british)</option>' in page
    assert "uses your credits" in page


def test_no_key_and_a_refused_key_look_different(tmp_path: Path) -> None:
    def refused() -> list[Voice]:
        raise EngineError("elevenlabs rejected the key (401)")

    assert "To choose from your ElevenLabs voices, add your key" in client(tmp_path).get("/").text
    broken = client(tmp_path, elevenlabs_voices=refused)
    assert "rejected the key (401)" in broken.get("/").text
    assert "rejected the key (401)" in broken.get("/settings").text


def test_a_listing_that_times_out_is_reported_not_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Slow:
        def voices(self) -> list[Voice]:
            raise TimeoutError("timed out")

    monkeypatch.setattr(web_settings, "create", lambda *_: Slow())
    made = WebSettings.from_env({"ELEVENLABS_API_KEY": "test-key"}, data_dir=tmp_path)
    with pytest.raises(EngineError, match="timed out"):
        made.elevenlabs_voices()


def test_piper_voices_beside_the_configured_one_are_offered(tmp_path: Path) -> None:
    for name in ("amy.onnx", "lessac.onnx", "lessac.onnx.json"):
        (tmp_path / name).touch()
    found = list_voices(
        settings(tmp_path, engine="piper", piper_voice=str(tmp_path / "lessac.onnx"))
    )
    assert [(c.value, c.label) for c in found.choices] == [
        ("default", "lessac"),
        ("piper:amy", "amy"),
    ]
    assert found.choices[1].voice == str(tmp_path / "amy.onnx")


def test_the_chosen_voice_is_the_one_that_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[tuple[str, EngineOptions]] = []

    def fake_create(name: str, options: EngineOptions) -> Any:
        asked.append((name, options))
        return SilentEngine()

    monkeypatch.setattr(jobs, "create", fake_create)
    # With a Piper voice configured, because its path used to be sent as the ElevenLabs model.
    app = client(tmp_path, elevenlabs_voices=lambda: [ALICE], piper_voice="/voices/lessac.onnx")
    job_id = build(app, voice="elevenlabs:alice-id")

    ((name, options),) = asked
    assert (name, options.voice, options.model) == ("elevenlabs", "alice-id", "eleven_flash_v2_5")
    assert "voice: Alice (british), elevenlabs" in app.get(f"/programmes/{job_id}").text


@pytest.mark.parametrize("voice", ["elevenlabs:gone", "piper:../../etc/passwd"])
def test_a_voice_that_is_not_listed_is_refused(tmp_path: Path, voice: str) -> None:
    app = client(tmp_path, elevenlabs_voices=lambda: [ALICE])
    response = upload(app, voice=voice)
    assert response.status_code == 400
    assert "That voice is not available" in response.text
    assert not list((tmp_path / "programmes").glob("*/job.json"))


def test_a_job_from_before_voices_still_loads(tmp_path: Path) -> None:
    raw = {"id": "a", "source": "a.pdf", "created": "x", "options": {"profile": "study"}}
    job = jobs.Job.from_dict(json.loads(json.dumps(raw)))
    assert job.options.engine is None and job.options.voice is None


def test_the_model_can_be_set_from_the_environment() -> None:
    assert WebSettings.from_env({"MIMEM_ELEVENLABS_MODEL": ""}).elevenlabs_model == (
        "eleven_flash_v2_5"
    )
    chosen = WebSettings.from_env({"MIMEM_ELEVENLABS_MODEL": "eleven_multilingual_v2"})
    assert chosen.elevenlabs_model == "eleven_multilingual_v2"
