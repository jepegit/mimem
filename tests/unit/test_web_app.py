"""The web app, end to end in-process: upload, build, result, downloads, persistence.

Engine ``silent``, Claude reported unavailable, no network. The build runs in the test's own
thread (``background=False`` plus ``run_pending``) so nothing races an assertion.
"""

from __future__ import annotations

import io
import json
import shutil
import zipfile
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")

from web_support import PAPER, build, client, upload

from mimem.config import Settings, load_listener, load_profile
from mimem.pipeline import STAGES, build_all
from mimem.web import jobs
from mimem.web.jobs import Job, JobOptions, JobStore


@pytest.fixture(scope="module")
def data_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("mimem-data")


@pytest.fixture(scope="module")
def built(data_dir: Path) -> str:
    return build(client(data_dir))


# -- the basics ----------------------------------------------------------------------------------


def test_health(tmp_path: Path) -> None:
    response = client(tmp_path).get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_upload_page_greys_out_ai_with_the_reason_and_the_fix(tmp_path: Path) -> None:
    page = client(tmp_path).get("/").text
    assert 'id="ai-on" name="ai" value="on" disabled' in page
    assert "not on PATH" in page
    assert "npm install -g @anthropic-ai/claude-code" in page
    for profile in ("skim", "study", "drill"):
        assert f'value="{profile}"' in page


def test_upload_page_offers_ai_when_claude_is_ready(tmp_path: Path) -> None:
    from mimem.llm.reach import Check, State

    ready = Check("text generation", "claude-code", State.CONFIGURED, "logged in")
    page = client(tmp_path, claude_status=lambda: ready).get("/").text
    assert 'id="ai-on" name="ai" value="on">' in page


# -- refusals ------------------------------------------------------------------------------------


def test_a_file_that_is_not_a_document_is_refused_with_a_reason(tmp_path: Path) -> None:
    bogus = tmp_path / "setup.exe"
    bogus.write_bytes(b"MZ not a paper")
    response = upload(client(tmp_path / "data"), bogus)
    assert response.status_code == 400
    assert "setup.exe" in response.text and "was refused" in response.text
    assert not list((tmp_path / "data" / "programmes").iterdir()), "nothing was stored"


def test_a_file_over_the_limit_is_refused(tmp_path: Path) -> None:
    response = upload(client(tmp_path, max_upload_bytes=1024), PAPER)
    assert response.status_code == 413
    assert "larger than" in response.text


def test_an_empty_file_is_refused(tmp_path: Path) -> None:
    empty = tmp_path / "empty.txt"
    empty.write_bytes(b"")
    assert upload(client(tmp_path / "data"), empty).status_code == 400


def test_an_unknown_profile_is_refused(tmp_path: Path) -> None:
    response = upload(client(tmp_path), PAPER, profile="nope")
    assert response.status_code == 400


# -- a full build --------------------------------------------------------------------------------


def test_every_stage_is_recorded_and_the_job_is_done(data_dir: Path, built: str) -> None:
    job = JobStore(data_dir).load(built)
    assert job.status == "done", job.error
    names = [s["name"] for s in job.stages]
    assert sorted(names) == sorted([*STAGES, "speak"])
    assert job.stage("elaborate") == "skipped"
    assert job.lint_errors == 0
    assert job.lint_warnings is not None
    assert job.provider is None and job.ai_off_reason


def test_the_job_page_lists_every_stage(data_dir: Path, built: str) -> None:
    page = client(data_dir).get(f"/jobs/{built}").text
    for stage in STAGES:
        assert f'data-stage="{stage}"' in page
    assert f'href="/programmes/{built}"' in page
    fragment = client(data_dir).get(f"/jobs/{built}/progress").text
    assert "hx-trigger" not in fragment, "a finished job stops polling"


def test_audio_md_is_byte_identical_to_the_library_build(
    data_dir: Path, built: str, tmp_path: Path
) -> None:
    """Check 4: the app adds nothing to, and takes nothing from, what `mimem build` writes."""
    direct = tmp_path / "direct"
    build_all(PAPER, direct, load_profile("study"), load_listener(settings=Settings()))
    served = client(data_dir).get(f"/programmes/{built}/download/audio.md")
    assert served.status_code == 200
    assert served.content == (direct / "audio.md").read_bytes()


def test_every_download_is_served(data_dir: Path, built: str) -> None:
    c = client(data_dir)
    for name in ("audio.txt", "audio.md", "study.md", "cards.json", "manifest.json"):
        response = c.get(f"/programmes/{built}/download/{name}")
        assert response.status_code == 200, name
        assert response.content
        assert "attachment" in response.headers["content-disposition"]


def test_the_zip_holds_the_files(data_dir: Path, built: str) -> None:
    response = client(data_dir).get(f"/programmes/{built}/zip")
    assert response.status_code == 200
    names = zipfile.ZipFile(io.BytesIO(response.content)).namelist()
    for name in ("audio.txt", "audio.md", "study.md", "cards.json"):
        assert f"{built}/{name}" in names


def test_the_programme_has_playable_audio(data_dir: Path, built: str) -> None:
    directory = data_dir / "programmes" / built
    timings = json.loads((directory / "timings.json").read_text(encoding="utf-8"))
    assert timings["seconds"] > 0
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg is not installed, so there is a WAV and no MP3 to check")
    assert (directory / "audio.mp3").stat().st_size > 0
    played = client(data_dir).get(f"/programmes/{built}/play", headers={"Range": "bytes=0-99"})
    assert played.status_code == 206, "the player can only seek if ranges are answered"
    assert played.headers["content-type"] == "audio/mpeg"


def test_the_result_page_shows_what_the_goal_asks_for(data_dir: Path, built: str) -> None:
    page = client(data_dir).get(f"/programmes/{built}").text
    assert '<audio id="player"' in page
    assert 'class="chapter"' in page
    assert '<span id="lint-errors">0</span>' in page
    assert 'id="ai-off"' in page and "not on PATH" in page
    assert "What was cut, and why" in page
    assert 'id="inspect"' in page
    assert f'hx-get="/programmes/{built}/explain/' in page


def test_a_line_can_be_explained(data_dir: Path, built: str) -> None:
    script = json.loads((data_dir / "programmes" / built / "script.json").read_text("utf-8"))
    beat = script["opening"][0]["id"]
    c = client(data_dir)
    fragment = c.get(f"/programmes/{built}/explain/{beat}", headers={"HX-Request": "true"})
    assert fragment.status_code == 200
    assert "Rules" in fragment.text and "<html" not in fragment.text
    full = c.get(f"/programmes/{built}/explain/{beat}")
    assert "<html" in full.text, "without JavaScript the link opens a page of its own"
    assert c.get(f"/programmes/{built}/explain/t_nope").status_code == 404


@pytest.mark.parametrize(
    "path",
    [
        "/programmes/{id}/download/..%2F..%2Freviews.jsonl",
        "/programmes/{id}/download/job.json",
        "/programmes/{id}/download/script.json",
        "/programmes/..%2F..%2Fetc/download/audio.md",
        "/programmes/{id}/download/%2E%2E",
        "/jobs/..%2Fprogrammes",
    ],
)
def test_path_traversal_is_refused(data_dir: Path, built: str, path: str) -> None:
    response = client(data_dir).get(path.format(id=built))
    assert response.status_code == 404


def test_the_library_survives_a_new_app_on_the_same_data(data_dir: Path, built: str) -> None:
    """Check 9: nothing lives only in memory."""
    page = client(data_dir).get("/library").text
    assert f"/programmes/{built}" in page
    assert "Interphase repair" in page


class _UsageLimited:
    """A Claude that is logged in and refuses every call, as when the plan's limit is reached."""

    def complete(self, request: object) -> object:
        from mimem.llm.client import LLMUnavailableError

        raise LLMUnavailableError("usage limit reached")


def test_ai_on_uses_claude_code_and_lists_degraded_tasks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check 7's shape without a login: the provider is recorded and every fallback is shown."""
    from mimem.llm.reach import Check, State
    from mimem.web import jobs

    asked: list[str] = []

    def fake_client(provider: str, **_: object) -> _UsageLimited:
        asked.append(provider)
        return _UsageLimited()

    monkeypatch.setattr(jobs, "make_live_client", fake_client)
    ready = Check("text generation", "claude-code", State.CONFIGURED, "logged in")
    c = client(tmp_path, claude_status=lambda: ready)
    job_id = build(c, ai="on", budget="40")

    assert asked == ["claude-code"]
    job = JobStore(tmp_path).load(job_id)
    assert job.status == "done", job.error
    assert job.provider == "claude-code"
    assert job.stage("elaborate") == "done"
    manifest = json.loads((tmp_path / "programmes" / job_id / "manifest.json").read_text("utf-8"))
    assert manifest["elaboration"]["degraded"], "every refused task is recorded"
    page = c.get(f"/programmes/{job_id}").text
    assert 'id="degraded"' in page and "usage limit reached" in page


def test_ai_asked_for_while_claude_is_unavailable_runs_locally_and_says_why(
    tmp_path: Path,
) -> None:
    c = client(tmp_path)
    job_id = build(c, ai="on")
    job = JobStore(tmp_path).load(job_id)
    assert job.status == "done"
    assert job.provider is None
    assert job.ai_off_reason and "unavailable" in job.ai_off_reason
    assert job.ai_skipped, "the tasks a model would have done are listed"


def test_a_build_interrupted_by_a_restart_is_marked_failed(tmp_path: Path) -> None:
    store = JobStore(tmp_path)
    job = store.create("paper.md", b"# A paper\n\nSome text.\n", JobOptions())
    job.status = "running"
    store.save(job)
    client(tmp_path)  # a new app on the same directory, as after a restart
    recovered = JobStore(tmp_path).load(job.id)
    assert recovered.status == "failed"
    assert recovered.error and "stopped" in recovered.error


def test_an_unreadable_document_fails_with_the_reason(tmp_path: Path) -> None:
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"%PDF-1.4 this is not really a pdf")
    c = client(tmp_path / "data")
    job_id = build(c, broken)
    job = JobStore(tmp_path / "data").load(job_id)
    assert job.status == "failed"
    assert job.error
    assert "Failed." in c.get(f"/jobs/{job_id}").text


def test_a_failed_build_shows_which_step_failed_and_offers_no_result(tmp_path: Path) -> None:
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"%PDF-1.4 this is not really a pdf")
    c = client(tmp_path / "data")
    job_id = build(c, broken)
    job = JobStore(tmp_path / "data").load(job_id)
    assert job.stage("ingest") == "failed"
    assert job.stage("clean") is None
    page = c.get(f"/jobs/{job_id}").text
    assert "Open the result" not in page
    assert 'id="retry-link"' in page
    assert "The programme is complete" not in c.get(f"/programmes/{job_id}").text


# -- the field report ----------------------------------------------------------------------------


def test_the_result_page_offers_the_field_report(data_dir: Path, built: str) -> None:
    page = client(data_dir).get(f"/programmes/{built}").text
    assert "Paper from an unfamiliar field?" in page
    assert 'id="field-summary"' in page and "Looks fine" in page
    assert f'href="/programmes/{built}/download/field-report.md"' in page
    assert "Claude Code" in page and "check it before sharing" in page


def test_the_field_report_is_served_and_zipped(data_dir: Path, built: str) -> None:
    c = client(data_dir)
    response = c.get(f"/programmes/{built}/download/field-report.md")
    assert response.status_code == 200
    assert "Brief for a coding agent" in response.text
    names = zipfile.ZipFile(io.BytesIO(c.get(f"/programmes/{built}/zip").content)).namelist()
    assert f"{built}/field-report.md" in names
    assert f"{built}/field-report.json" not in names, "the JSON is for the page, not the user"


def test_an_unfamiliar_paper_shows_its_likely_problems(tmp_path: Path) -> None:
    source = PAPER.parents[1] / "fields" / "unfamiliar-field-paper.md"
    c = client(tmp_path)
    job_id = build(c, source)
    page = c.get(f"/programmes/{job_id}").text
    assert "likely problem" in page
    assert "Exponents written in plain text" in page


# -- the job page while the audio is made --------------------------------------------------------


def _running_job(data_dir: Path, **fields: object) -> str:
    store = JobStore(data_dir)
    job = store.create("paper.pdf", b"x", JobOptions())
    job.status = "running"
    for name, value in fields.items():
        setattr(job, name, value)
    store.save(job)
    return job.id


def test_the_job_page_counts_the_lines_read(tmp_path: Path) -> None:
    app = client(tmp_path)
    job_id = _running_job(tmp_path, spoken=42, to_speak=228)
    page = app.get(f"/jobs/{job_id}/progress").text
    assert "42 of 228 lines" in page
    assert "Ready to play" not in page
    job_id = _running_job(tmp_path, spoken=228, to_speak=228)
    assert "putting them together" in app.get(f"/jobs/{job_id}/progress").text


def test_speech_progress_is_saved_and_claudes_last_task_is_not_left_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The page showed "Claude: split: …" for minutes after Claude had finished."""
    saved: list[tuple[int, int, str]] = []
    current: list[Job] = []
    original = JobStore.save

    def recording(self: JobStore, job: Job) -> None:
        saved.append((job.spoken, job.to_speak, job.activity))
        current[:] = [job]
        original(self, job)

    def noisy_build(*args: Any, on_stage: Any, **kwargs: Any) -> Any:
        def staged(name: str, outcome: str) -> None:
            if name == "elaborate":
                current[0].activity = "split: a long sentence"
            on_stage(name, outcome)

        return build_all(*args, on_stage=staged, **kwargs)

    monkeypatch.setattr(JobStore, "save", recording)
    monkeypatch.setattr(jobs, "build_all", noisy_build)
    app = client(tmp_path)
    job_id = build(app)

    speech = [s for s in saved if s[1]]
    total = speech[0][1]
    assert speech[0] == (0, total, "")  # announced before the first line, which can be slow
    assert {s[0] for s in speech} == set(range(total + 1))
    assert all(activity == "" for _, _, activity in saved)
    page = app.get(f"/jobs/{job_id}").text
    assert "Ready to play" in page and "Play the programme" in page


def test_a_build_without_audio_does_not_say_ready_to_play(tmp_path: Path) -> None:
    app = client(tmp_path)
    job_id = _running_job(tmp_path, status="done", audio_error="EngineError: no voice")
    page = app.get(f"/jobs/{job_id}").text
    assert "Finished, but without audio" in page and "no voice" in page
    assert "Ready to play" not in page


def test_a_skims_page_lists_what_was_left_out(tmp_path: Path) -> None:
    app = client(tmp_path)
    long_enough = PAPER.with_name("synthetic-sensor-paper.md")
    page = app.get(f"/programmes/{build(app, long_enough, profile='skim')}").text
    assert 'id="left-out"' in page
    assert "Nothing was cut" not in page
