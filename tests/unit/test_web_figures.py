"""Figures in the app: the gallery, the image route, the zip, and when each one is shown."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")

from web_support import build, client

from mimem.config import Profile
from mimem.ir import Beat, BeatType, Document, Provenance, Script, Section, Segment, Span
from mimem.llm.reach import Check, State
from mimem.pipeline import build_all
from mimem.web import jobs, results

PNG = b"\x89PNG\r\n\x1a\n not a real picture"


def _write(directory: Path, entries: list[dict[str, object]]) -> None:
    (directory / "figures").mkdir(exist_ok=True)
    for entry in entries:
        (directory / str(entry["path"])).write_bytes(PNG)
    path = directory / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    manifest["figures"] = entries
    path.write_text(json.dumps(manifest), encoding="utf-8")


def _entry(number: str, block_id: str, references: list[str] | None = None) -> dict[str, object]:
    return {
        "path": f"figures/figure-{number}.png",
        "block_id": block_id,
        "label": "figure",
        "number": number,
        "subject": f"subject {number}",
        "page": 3,
        "references": references or [],
    }


@pytest.fixture
def programme(tmp_path: Path) -> tuple[Path, str, Document]:
    """A real build of the test paper, which has no figures of its own, given one."""
    job_id = build(client(tmp_path))
    directory = tmp_path / "programmes" / job_id
    doc = Document.from_json((directory / "doc.ir.json").read_bytes())
    _write(directory, [_entry("1", doc.blocks[len(doc.blocks) // 2].id)])
    return tmp_path, job_id, doc


def test_the_result_page_shows_the_figure_and_when_to_play_it(
    programme: tuple[Path, str, Document],
) -> None:
    data, job_id, _ = programme
    page = client(data).get(f"/programmes/{job_id}").text
    assert f'<img src="/programmes/{job_id}/figures/figure-1.png" alt="subject 1"' in page
    assert 'id="now-showing"' in page and "data-at=" in page
    # The announcement was never spoken, so the page must not claim that it was.
    assert "Play the nearest passage" in page and "Play from" not in page


def test_only_recorded_figures_are_served(programme: tuple[Path, str, Document]) -> None:
    data, job_id, _ = programme
    (data / "programmes" / job_id / "figures" / "stray.png").write_bytes(PNG)
    app = client(data)
    served = app.get(f"/programmes/{job_id}/figures/figure-1.png")
    assert served.content == PNG and served.headers["content-type"] == "image/png"
    for name in ("stray.png", "..%2Fjob.json", "figure-2.png"):
        assert app.get(f"/programmes/{job_id}/figures/{name}").status_code == 404


def test_the_zip_holds_the_pictures_study_md_links(programme: tuple[Path, str, Document]) -> None:
    data, job_id, _ = programme
    content = client(data).get(f"/programmes/{job_id}/zip").content
    assert f"{job_id}/figures/figure-1.png" in zipfile.ZipFile(io.BytesIO(content)).namelist()


def test_a_programme_without_figures_has_no_gallery(tmp_path: Path) -> None:
    app = client(tmp_path)
    page = app.get(f"/programmes/{build(app)}").text
    assert 'id="figures-h"' not in page and 'id="now-showing"' not in page


# -- when a figure is shown ------------------------------------------------------------------------


def _timed(tmp_path: Path, doc: Document, beats: list[tuple[BeatType, str]]) -> Script:
    """A script with one beat per ``(type, source block)``, ten seconds apart."""
    made = [
        Beat(id=f"b{n}", type=kind, text="x", spans=[Span(block_id=b, char_start=0, char_end=1)])
        for n, (kind, b) in enumerate(beats)
    ]
    (tmp_path / "timings.json").write_text(
        json.dumps({"chunks": [{"id": b.id, "start": n * 10.0} for n, b in enumerate(made)]}),
        encoding="utf-8",
    )
    segment = Segment(id="g", section_id="s", beats=made)
    return Script(
        doc_id=doc.id,
        source=doc.source,
        # Quoted at the start, from next to the figure: not where the figure belongs.
        opening=[b.model_copy() for b in made[:1]],
        sections=[Section(id="s", title="S", segments=[segment])],
    )


@pytest.mark.parametrize(
    ("beats", "references", "expected"),
    [
        # Announced: there, even though a reference comes first.
        ([("exposition", 1), ("exposition", 5), ("figure", 4)], [1], (20.0, True)),
        # Not announced: at the sentence that refers to it.
        ([("exposition", 4), ("exposition", 1)], [1], (10.0, False)),
        # A gloss borrows its evidence from elsewhere, so it says nothing about where this goes.
        ([("gloss", 1), ("exposition", 1)], [1], (10.0, False)),
        # Nor referred to: at whatever sits closest to the caption in the paper.
        ([("exposition", 0), ("exposition", 3), ("exposition", 8)], [], (10.0, False)),
        ([], [], (None, False)),
    ],
)
def test_when_a_figure_is_shown(
    programme: tuple[Path, str, Document],
    tmp_path: Path,
    beats: list[tuple[str, int]],
    references: list[int],
    expected: tuple[float | None, bool],
) -> None:
    _, _, doc = programme
    ids = [b.id for b in doc.blocks]
    here = tmp_path / "timed"
    here.mkdir()
    _write(here, [_entry("1", ids[4], [ids[r] for r in references])])
    script = _timed(here, doc, [(BeatType(kind), ids[n]) for kind, n in beats] or [])
    (figure,) = results.figures(here, script, doc)
    assert (figure.start, figure.mentioned) == expected


def test_two_captions_for_one_old_file_show_the_one_in_the_picture(tmp_path: Path) -> None:
    _write(tmp_path, [_entry("1", "first"), {**_entry("1", "second"), "subject": "the last one"}])
    assert [f.alt for f in results.figures(tmp_path, None, None)] == ["the last one"]


# -- Claude's descriptions, which are experimental ------------------------------------------------


@pytest.mark.parametrize(("form", "mode"), [({}, "off"), ({"describe_figures": "on"}, "prefer")])
def test_figures_are_described_only_when_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, form: dict[str, str], mode: str
) -> None:
    used: list[Profile] = []

    def recording(source: Path, out: Path, profile: Profile, *args: Any, **kwargs: Any) -> Any:
        used.append(profile)
        return build_all(source, out, profile, *args, **kwargs)

    monkeypatch.setattr(jobs, "build_all", recording)
    build(client(tmp_path), **form)
    assert used[0].elaboration.mode_for("figure") == mode
    assert used[0].elaboration.keep_described_figures == (mode == "prefer")


def test_the_setting_is_offered_unticked_and_only_with_claude(tmp_path: Path) -> None:
    ready = Check("text generation", "claude-code", State.CONFIGURED, "logged in")
    page = client(tmp_path, claude_status=lambda: ready).get("/").text
    box = page.split('id="describe_figures"', 1)[1].split(">", 1)[0]
    assert "experimental" in page and "checked" not in box
    assert 'id="describe_figures"' not in client(tmp_path).get("/").text


def test_a_description_is_shown_beside_its_picture(
    programme: tuple[Path, str, Document], tmp_path: Path
) -> None:
    _, _, doc = programme
    block = doc.blocks[4].id
    here = tmp_path / "described"
    here.mkdir()
    _write(here, [_entry("1", block)])
    script = _timed(here, doc, [(BeatType.FIGURE, block)])
    assert results.figures(here, script, doc)[0].described is None  # only announced
    beat = script.sections[0].segments[0].beats[0]
    beat.provenance = Provenance(generator="figure", verified=True)
    beat.text = "Here's what the figure shows."
    assert results.figures(here, script, doc)[0].described == "Here's what the figure shows."
