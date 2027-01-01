"""``tools/update_app.py``: what it refuses, what it copies, and which papers it lists.

Docker is replaced by :class:`FakeDocker`, which keeps the app's data in memory and hands it over
as the tar stream ``docker cp`` gives, so the same tests run on Windows. The real commands were
run against the real image by hand; nothing here shows that Docker Desktop behaves the same.
"""

from __future__ import annotations

import importlib.util
import io
import json
import sys
import tarfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("update_app", ROOT / "tools" / "update_app.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["update_app"] = module  # dataclasses look their module up here
    spec.loader.exec_module(module)
    return module


tool = _load_tool()

ANSWER = {"card_id": "k_1", "correct": True, "at": "2026-12-20T10:00:00+00:00"}


def paper(
    name: str, *, current: bool, profile: str = "study", pdf: bytes = b""
) -> dict[str, bytes]:
    """The files of one finished paper, as the app leaves them."""
    card: dict[str, Any] = {"id": "k_1", "prompt": "What?", "answer": "ten"}
    if current:
        card |= {"written_prompt": "What?", "edition": tool.EDITION}
    record = {"id": name, "source": "paper.pdf", "profile": profile, "title": f"About {name}"}
    job = {"id": name, "status": "done", "options": {"profile": profile, "ai": True}}
    folder = f"programmes/{name}"
    return {
        f"{folder}/paper.pdf": pdf or name.encode(),
        f"{folder}/programme.json": json.dumps(record).encode(),
        f"{folder}/job.json": json.dumps(job).encode(),
        f"{folder}/cards.json": json.dumps({"cards": [card]}).encode(),
    }


def answers(count: int) -> dict[str, bytes]:
    return {"reviews.jsonl": (json.dumps(ANSWER) + "\n").encode() * count}


class FakeDocker:
    """The app's container: on a volume until it starts with ``MIMEM_DOCKER_DATA`` in ``.env``."""

    def __init__(self, repo: Path, files: dict[str, bytes]) -> None:
        self.repo = repo
        self.files = files
        self.mount = "volume"
        self.calls: list[str] = []
        self.lost_answers = 0
        self.writable = True
        self.break_copy = False
        self.reads_since_stop = 0

    def check(self) -> None:
        pass

    def mount_type(self) -> str:
        return self.mount

    @contextmanager
    def open_data(self) -> Iterator[tarfile.TarFile]:
        self.reads_since_stop += 1
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w") as tar:
            for name, data in self.files.items():
                member = tarfile.TarInfo(f"./{name}")
                member.size, member.mode = len(data), 0o600
                tar.addfile(member, io.BytesIO(data))
        data = buffer.getvalue()
        if self.break_copy and "stop" in self.calls and self.reads_since_stop == 2:
            # The first read lists the files, the second copies them.
            data = data[:2100]  # two of the files
        with tarfile.open(fileobj=io.BytesIO(data), mode="r|") as tar:
            yield tar

    def build(self) -> None:
        self.calls.append("build")

    def stop(self) -> None:
        self.calls.append("stop")
        self.reads_since_stop = 0

    def start(self) -> None:
        self.calls.append("start")

    def up(self) -> None:
        self.calls.append("up")
        if dotenv_values(self.repo / ".env").get("MIMEM_DOCKER_DATA"):
            self.mount = "bind"

    def counts(self) -> Any:
        found = tool.count(tool.take_snapshot(self))
        return tool.Counts(found.papers, found.answers - self.lost_answers, writable=self.writable)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    folder = tmp_path / "repo"
    folder.mkdir()
    return folder


@pytest.fixture
def home(tmp_path: Path) -> Path:
    folder = tmp_path / "home"
    folder.mkdir()
    return folder


def run(docker: FakeDocker, home: Path, *, apply: bool = False, folder: Path | None = None) -> None:
    tool.run(docker, docker.repo, folder or home / "mimem", home / "mimem", apply=apply)


def files_under(folder: Path) -> dict[str, bytes]:
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in folder.rglob("*")
        if path.is_file()
    }


# -- preview -------------------------------------------------------------------------------------


def test_a_preview_changes_nothing_and_says_what_it_found(
    repo: Path, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    docker = FakeDocker(repo, paper("a", current=False) | answers(3))
    run(docker, home)
    said = capsys.readouterr().out
    assert docker.calls == []
    assert files_under(repo) == {} and files_under(home) == {}
    assert "1 paper, 3 Study page answers" in said
    assert "MIMEM_DOCKER_DATA=" in said and "--apply" in said


# -- the move ------------------------------------------------------------------------------------


def test_the_move_copies_every_file_and_leaves_the_app_on_the_folder(
    repo: Path, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    files = paper("a", current=False) | answers(3) | {"keys.json": b"{}"}
    docker = FakeDocker(repo, files)
    (repo / ".env").write_text("ELEVENLABS_API_KEY=secret", encoding="utf-8")  # no final newline
    run(docker, home, apply=True)

    assert docker.calls == ["build", "stop", "up"]
    assert files_under(home / "mimem") == files
    env = dotenv_values(repo / ".env")
    assert env["ELEVENLABS_API_KEY"] == "secret"
    assert env["MIMEM_DOCKER_DATA"] == (home / "mimem").as_posix()
    assert "MIMEM_WORKSPACE" not in env
    said = capsys.readouterr().out
    assert "3 Study page answers, as before" in said
    assert "secret" not in said


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such permissions")
def test_the_copy_of_the_keys_stays_private(repo: Path, home: Path) -> None:
    run(FakeDocker(repo, {"keys.json": b"{}"}), home, apply=True)
    assert (home / "mimem" / "keys.json").stat().st_mode & 0o077 == 0


def test_a_failed_copy_starts_the_app_again_and_leaves_env_alone(repo: Path, home: Path) -> None:
    docker = FakeDocker(repo, paper("a", current=False) | answers(3))
    docker.break_copy = True
    with pytest.raises((tool.StopError, tarfile.TarError)):
        run(docker, home, apply=True)
    assert docker.calls[-1] == "start" and "up" not in docker.calls
    assert not (repo / ".env").exists()

    docker.break_copy = False
    run(docker, home, apply=True)  # picks up where the copy stopped
    assert files_under(home / "mimem") == docker.files


def test_fewer_answers_after_the_move_is_reported_as_a_failure(repo: Path, home: Path) -> None:
    docker = FakeDocker(repo, answers(3))
    docker.lost_answers = 1
    with pytest.raises(tool.StopError, match=r"3 .* 2 .*"):
        run(docker, home, apply=True)


def test_a_folder_the_app_cannot_write_to_is_reported(repo: Path, home: Path) -> None:
    docker = FakeDocker(repo, answers(1))
    docker.writable = False
    with pytest.raises(tool.StopError, match="not write"):
        run(docker, home, apply=True)


def test_the_quiz_log_already_in_the_folder_is_kept(repo: Path, home: Path) -> None:
    (home / "mimem").mkdir()
    (home / "mimem" / "recall.sqlite").write_bytes(b"quiz")
    run(FakeDocker(repo, answers(1)), home, apply=True)
    assert (home / "mimem" / "recall.sqlite").read_bytes() == b"quiz"


def test_another_folder_also_moves_the_quiz_there(repo: Path, home: Path) -> None:
    (home / "mimem").mkdir()
    (home / "mimem" / "recall.sqlite").write_bytes(b"quiz")
    other = home / "mimem app"
    run(FakeDocker(repo, answers(1)), home, apply=True, folder=other)
    env = dotenv_values(repo / ".env")
    assert env["MIMEM_DOCKER_DATA"] == env["MIMEM_WORKSPACE"] == other.as_posix()
    assert (other / "recall.sqlite").read_bytes() == b"quiz"
    assert (home / "mimem" / "recall.sqlite").read_bytes() == b"quiz"


def test_an_app_already_on_a_folder_is_only_updated(repo: Path, home: Path) -> None:
    docker = FakeDocker(repo, answers(2))
    docker.mount = "bind"
    (repo / ".env").write_text("MIMEM_DOCKER_DATA=C:/elsewhere\n", encoding="utf-8")
    run(docker, home, apply=True)
    assert docker.calls == ["build", "up"]
    assert files_under(home) == {}


# -- what it refuses -----------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["reviews.jsonl", "programmes/other/programme.json"])
def test_a_folder_with_other_answers_or_papers_is_refused(
    repo: Path, home: Path, name: str
) -> None:
    theirs = home / "mimem" / name
    theirs.parent.mkdir(parents=True)
    theirs.write_bytes(b"the assistant's")
    docker = FakeDocker(repo, answers(1))
    with pytest.raises(tool.StopError, match="--folder"):
        run(docker, home, apply=True)
    assert docker.calls == []
    assert theirs.read_bytes() == b"the assistant's"


def test_a_build_in_progress_is_not_interrupted(repo: Path, home: Path) -> None:
    job = json.dumps({"id": "a", "status": "running"}).encode()
    docker = FakeDocker(repo, {"programmes/a/job.json": job})
    with pytest.raises(tool.StopError, match="still building"):
        run(docker, home, apply=True)
    assert docker.calls == []


@pytest.mark.parametrize("name", ["MIMEM_DOCKER_DATA", "MIMEM_WORKSPACE"])
def test_an_env_file_that_names_another_folder_is_refused(
    repo: Path, home: Path, name: str
) -> None:
    before = f"{name}={(home / 'elsewhere').as_posix()}\n"
    (repo / ".env").write_text(before, encoding="utf-8")
    docker = FakeDocker(repo, answers(1))
    with pytest.raises(tool.StopError, match=name):
        run(docker, home, apply=True)
    assert docker.calls == []
    assert (repo / ".env").read_text(encoding="utf-8") == before


def test_a_onedrive_folder_is_refused(repo: Path, home: Path) -> None:
    with pytest.raises(tool.StopError, match="OneDrive"):
        run(FakeDocker(repo, {}), home, folder=home / "OneDrive - IFE" / "mimem")


# -- which papers need a rebuild -----------------------------------------------------------------


def _listed(files: dict[str, bytes], tmp_path: Path) -> list[str]:
    return [p.id for p in tool.papers_to_rebuild(tool.take_snapshot(FakeDocker(tmp_path, files)))]


def test_only_papers_from_before_the_improvements_are_listed(tmp_path: Path) -> None:
    files = paper("old", current=False) | paper("new", current=True)
    assert _listed(files, tmp_path) == ["old"]


def test_a_new_round_of_improvements_lists_the_papers_from_the_round_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = paper("before", current=True)
    monkeypatch.setattr(tool, "EDITION", tool.EDITION + 1)
    files |= paper("after", current=True)
    assert _listed(files, tmp_path) == ["before"]


def test_cards_from_before_editions_were_recorded_count_as_the_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = paper("a", current=True)
    files["programmes/a/cards.json"] = b'{"cards": [{"id": "k_1", "written_prompt": "What?"}]}'
    monkeypatch.setattr(tool, "EDITION", 1)
    assert _listed(files, tmp_path) == []
    monkeypatch.setattr(tool, "EDITION", 2)
    assert _listed(files, tmp_path) == ["a"]


def test_a_paper_already_rebuilt_is_not_listed_again(tmp_path: Path) -> None:
    files = (
        paper("old", current=False, pdf=b"same")
        | paper("rebuilt", current=True, pdf=b"same")
        | paper("old-skim", current=False, pdf=b"same", profile="skim")
    )
    assert _listed(files, tmp_path) == ["old-skim"]


def test_a_paper_built_several_times_is_listed_once(tmp_path: Path) -> None:
    """The old copy stays in the Library, so each round of rebuilding added a line per paper."""
    files = paper("b-first", current=False, pdf=b"same") | paper(
        "a-newest", current=False, pdf=b"same"
    )
    for name, day in (("b-first", "2026-12-19"), ("a-newest", "2026-12-30")):
        path = f"programmes/{name}/job.json"
        files[path] = json.dumps(json.loads(files[path]) | {"created": day}).encode()
    assert _listed(files, tmp_path) == ["a-newest"]


def test_a_failed_build_is_listed_until_the_paper_has_been_built(
    repo: Path, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Rehearsed 2027-01-01: both papers that failed in the old app were built by the new one."""
    job = b'{"status": "failed", "source": "a.pdf", "title": "Tides", "options": {"profile": "%s"}}'
    files = {
        "programmes/a/job.json": job % b"study",
        "programmes/a/a.pdf": b"same",
        "programmes/again/job.json": job % b"study",
        "programmes/again/a.pdf": b"same",
    }
    run(FakeDocker(repo, files), home)
    said = capsys.readouterr().out
    assert "1 build that failed before" in said and "Tides" in said
    assert str(home / "mimem" / "programmes" / "a" / "a.pdf") in said

    run(FakeDocker(repo, files | paper("b", current=True, pdf=b"same")), home)
    assert "failed before" not in capsys.readouterr().out


def test_a_paper_without_cards_is_listed_because_nothing_shows_its_age(tmp_path: Path) -> None:
    files = paper("a", current=True)
    files["programmes/a/cards.json"] = b'{"cards": []}'
    assert _listed(files, tmp_path) == ["a"]


def test_a_real_build_carries_the_mark_the_list_looks_for(tmp_path: Path) -> None:
    """Fails if a card's fields are renamed, which would list every paper for ever."""
    pytest.importorskip("fastapi")
    from web_support import build, client

    build(client(tmp_path))
    files = files_under(tmp_path)
    assert tool.count(tool.take_snapshot(FakeDocker(tmp_path, files))).papers == 1
    assert _listed(files, tmp_path) == []
