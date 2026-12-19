"""Definition-of-done checks 1 to 6 (docs/PLAN-app.md), in a real browser, against a real server.

Not part of the ordinary suite: it needs a running ``mimem serve`` and a Chromium. Point it at
the server with ``MIMEM_E2E_URL`` (and at a browser binary with ``MIMEM_E2E_CHROMIUM`` if
Playwright's own download is not installed). Without the URL, or without the ``e2e`` extra, the
module skips. See docs/building/web.md for the exact command.

Run the server with ``MIMEM_ENGINE=silent`` and no Claude login, as CI does (check 10): the
checks are about the app, not about the voice or the model.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

BASE_URL = os.environ.get("MIMEM_E2E_URL", "").rstrip("/")
if not BASE_URL:
    pytest.skip("MIMEM_E2E_URL is not set; start `mimem serve` and set it", allow_module_level=True)
playwright_api = pytest.importorskip("playwright.sync_api", reason="needs the `e2e` extra")

PAPER = Path(__file__).resolve().parents[1] / "fixtures" / "docs" / "synthetic-paper.pdf"
STAGES = (
    "ingest",
    "clean",
    "triage",
    "concepts",
    "verbalize",
    "elaborate",
    "plan",
    "render",
    "lint",
)
BUILD_TIMEOUT_MS = 120_000


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    with playwright_api.sync_playwright() as pw:
        executable = os.environ.get("MIMEM_E2E_CHROMIUM") or None
        launched = pw.chromium.launch(executable_path=executable)
        yield launched
        launched.close()


@pytest.fixture(scope="module")
def context(browser: Any) -> Iterator[Any]:
    ctx = browser.new_context(base_url=BASE_URL, accept_downloads=True)
    yield ctx
    ctx.close()


@pytest.fixture(scope="module")
def result_url(context: Any) -> str:
    """Check 2 and 3: upload the test paper and watch every stage complete."""
    page = context.new_page()
    page.goto("/")
    page.set_input_files("#file", str(PAPER))
    page.click("button[type=submit]")
    page.wait_for_url(re.compile(r"/jobs/[a-z0-9-]+$"))

    seen: list[str] = []
    for stage in STAGES:
        item = page.locator(f'li[data-stage="{stage}"]')
        item.and_(page.locator(".done, .skipped")).wait_for(timeout=BUILD_TIMEOUT_MS)
        seen.append(stage)
    assert seen == list(STAGES)

    link = page.locator("#result-link")
    link.wait_for(timeout=BUILD_TIMEOUT_MS)
    status = page.locator("#job-status").inner_text()
    assert "done" in status, f"the build did not succeed: {page.locator('#progress').inner_text()}"
    link.click()
    page.wait_for_url(re.compile(r"/programmes/[a-z0-9-]+$"))
    url: str = page.url
    page.close()
    return url


def test_1_health(context: Any) -> None:
    response = context.request.get("/health")
    assert response.status == 200
    assert response.json()["status"] == "ok"


def test_2_a_non_document_is_refused_with_a_reason(context: Any, tmp_path: Path) -> None:
    bogus = tmp_path / "installer.exe"
    bogus.write_bytes(b"MZ\x90\x00 not a paper")
    page = context.new_page()
    page.goto("/")
    page.set_input_files("#file", str(bogus))
    with page.expect_response(re.compile(r"/upload$")) as answer:
        page.click("button[type=submit]")
    assert answer.value.status == 400
    refusal = page.locator("#refusal").inner_text()
    assert "installer.exe" in refusal and "refused" in refusal
    page.close()


def test_3_every_stage_completes(result_url: str) -> None:
    assert "/programmes/" in result_url


def test_4_the_scripts_download(context: Any, result_url: str, tmp_path: Path) -> None:
    page = context.new_page()
    page.goto(result_url)
    saved: dict[str, bytes] = {}
    for name in ("audio.txt", "audio.md"):
        with page.expect_download() as download:
            page.click(f'a[href$="/download/{name}"]')
        target = tmp_path / name
        download.value.save_as(target)
        saved[name] = target.read_bytes()
        assert saved[name].strip(), f"{name} is empty"
    text = saved["audio.txt"].decode("utf-8")
    assert not re.search(r"[#*\[\]0-9]", text), "audio.txt must be plain speakable text"

    # Byte-identical to `mimem build` with the same input and default options, when this
    # machine can build (it can whenever the test runs from the repository's environment).
    try:
        from mimem.config import Settings, load_listener, load_profile
        from mimem.pipeline import build_all
    except ImportError:  # pragma: no cover - running against a remote server only
        pytest.skip("mimem is not importable here, so there is no CLI build to compare with")
    direct = tmp_path / "direct"
    build_all(PAPER, direct, load_profile("study"), load_listener(settings=Settings()))
    assert saved["audio.md"] == (direct / "audio.md").read_bytes()
    page.close()


def test_5_lint_shows_no_errors_and_the_warning_count(context: Any, result_url: str) -> None:
    page = context.new_page()
    page.goto(result_url)
    assert page.locator("#lint-errors").inner_text() == "0"
    assert page.locator("#lint-warnings").inner_text().isdigit()
    assert page.locator("#failed").count() == 0
    page.close()


def test_6_the_audio_plays_and_chapters_seek(context: Any, result_url: str) -> None:
    page = context.new_page()
    page.goto(result_url)
    page.wait_for_function(
        "() => { const p = document.getElementById('player'); "
        "return p && isFinite(p.duration) && p.duration > 0; }",
        timeout=30_000,
    )
    duration = page.evaluate("document.getElementById('player').duration")
    assert duration > 0

    chapters = page.locator("a.chapter")
    assert chapters.count() >= 2
    # A chapter that does not start at zero, so a seek is distinguishable from no seek.
    target = chapters.nth(chapters.count() - 1)
    start = float(target.get_attribute("data-start") or "0")
    assert start > 0
    target.click()
    page.wait_for_function(
        f"() => Math.abs(document.getElementById('player').currentTime - {start}) < 1.5",
        timeout=10_000,
    )
    page.close()
