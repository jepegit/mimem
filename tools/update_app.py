"""Update the Docker app, and move its data to a folder that ``mimem quiz`` can read too.

    git pull
    uv run python tools/update_app.py            # preview: says what it would do, changes nothing
    uv run python tools/update_app.py --apply    # does it

It does the steps under "Share answers with `mimem quiz`" in docs/listening/app.md, with a check
after each. Run it again whenever you want to update: once the data is in a folder it only
rebuilds the app, and lists the papers that are worth building again.

**The old data is never changed.** The volume is only read, and no Docker command here can delete
one. A file already in the folder is never replaced by a different one: the run stops instead.

The app keeps running while its new image is built, which is the long step and the likeliest to
fail. If the copy fails the app starts again on the volume, as it was.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

from dotenv import dotenv_values

from mimem.assistant.review import ReviewLog
from mimem.assistant.workspace import DEFAULT_WORKSPACE, WORKSPACE_ENV
from mimem.ir import script
from mimem.quiz import RECALL_DB_NAME
from mimem.schedule import REVIEWS_NAME

REPO = Path(__file__).resolve().parents[1]
SERVICE = "mimem"
DATA_ENV = "MIMEM_DOCKER_DATA"

#: The round of improvements a paper built with this code gets. It is raised in
#: ``mimem.ir.script`` when a change is only worth having in a rebuilt paper, so there is nothing
#: to change here. Code from before editions were recorded is the first round.
EDITION: int = getattr(script, "CARD_EDITION", 1)

#: The small files whose contents are needed. Everything else is only hashed.
READ_WHOLE = {REVIEWS_NAME, "programme.json", "job.json", "cards.json"}

#: The end of a file's name while it is being copied. A leftover one is overwritten next time.
PART = ".update-app-part"

#: Run inside the new container, so it also shows that the app can read the folder.
COUNT_IN_APP = """
import json
import os
from pathlib import Path
from mimem.assistant.workspace import Workspace
from mimem.schedule import REVIEWS_NAME, load_history, study_reviews
data = Path("/data")
history = load_history(data)
print(json.dumps({
    "papers": len(Workspace.open(data).list()),
    "answers": len(study_reviews(data / REVIEWS_NAME)),
    "quiz_answers": history.quiz_answers,
    "quiz_problem": history.quiz_problem,
    "writable": all(
        os.access(path, os.W_OK)
        for path in (data, data / "programmes", data / REVIEWS_NAME)
        if path.exists()
    ),
}))
"""


class StopError(Exception):
    """A reason not to go on, in words for the person running this."""


# -- what the app holds --------------------------------------------------------------------------


@dataclass(frozen=True)
class Counts:
    papers: int
    answers: int  # given on the Study page
    quiz_answers: int = 0
    quiz_problem: str | None = None  # why the app cannot read the quiz's log, if it cannot
    writable: bool = True  # whether the app can save a new paper or answer

    def __str__(self) -> str:
        return f"{plural(self.papers, 'paper')}, {plural(self.answers, 'Study page answer')}"


@dataclass
class Snapshot:
    """The app's data at one moment: a hash of every file, and the contents of a few."""

    hashes: dict[str, str] = field(default_factory=dict)
    contents: dict[str, bytes] = field(default_factory=dict)
    size: int = 0

    def records(self, name: str) -> dict[str, dict[str, Any]]:
        """Every ``programmes/<id>/<name>``, by id."""
        found = {}
        for path, data in self.contents.items():
            parts = PurePosixPath(path).parts
            if len(parts) == 3 and parts[0] == "programmes" and parts[2] == name:
                found[parts[1]] = json.loads(data)
        return found


class App(Protocol):
    """The app's container. The tests use one that needs no Docker."""

    def check(self) -> None: ...
    def mount_type(self) -> str: ...
    @contextmanager
    def open_data(self) -> Iterator[tarfile.TarFile]: ...
    def build(self) -> None: ...
    def stop(self) -> None: ...
    def start(self) -> None: ...
    def up(self) -> None: ...
    def counts(self) -> Counts: ...


class DockerApp:
    """The same through the ``docker`` command, run in the repository folder."""

    def __init__(self, repo: Path) -> None:
        self.repo = repo

    def check(self) -> None:
        """Docker answers, and the app has a container to copy from."""
        if shutil.which("docker") is None:
            raise StopError("The docker command was not found. Install or start Docker Desktop.")
        self._read("info", problem="Docker does not answer. Start Docker Desktop and try again.")
        self._container()

    def _container(self) -> str:
        found = self._read("compose", "ps", "--all", "--quiet", SERVICE).split()
        if not found:
            raise StopError(
                "The app has no container. Run `docker compose up -d` once, then try again."
            )
        return found[0]

    def mount_type(self) -> str:
        """``volume`` or ``bind`` (a folder), from the container itself: ``.env`` may be newer."""
        mounts = json.loads(
            self._read("inspect", "--format", "{{json .Mounts}}", self._container())
        )
        return next((str(m["Type"]) for m in mounts if m["Destination"] == "/data"), "none")

    @contextmanager
    def open_data(self) -> Iterator[tarfile.TarFile]:
        """All of ``/data`` as a tar stream. Works whether the app is running or stopped."""
        command = ["docker", "cp", f"{self._container()}:/data/.", "-"]
        with subprocess.Popen(command, cwd=self.repo, stdout=subprocess.PIPE) as process:
            assert process.stdout is not None
            with tarfile.open(fileobj=process.stdout, mode="r|") as tar:
                yield tar
            process.stdout.read()  # padding after the last file; docker fails if it is not read
        if process.returncode:
            raise StopError("Docker stopped part way through reading the app's data.")

    def build(self) -> None:
        self._run("compose", "build", SERVICE)

    def stop(self) -> None:
        self._run("compose", "stop", SERVICE)

    def start(self) -> None:
        self._run("compose", "start", SERVICE)

    def up(self) -> None:
        """Start the new image and wait until its health check passes."""
        self._run("compose", "up", "--detach", "--no-build", "--wait", "--wait-timeout", "120")

    def counts(self) -> Counts:
        said = self._read("compose", "exec", "-T", SERVICE, "python", "-c", COUNT_IN_APP)
        return Counts(**json.loads(said))

    def _run(self, *args: str) -> None:
        """A command whose output is worth watching."""
        if subprocess.run(["docker", *args], cwd=self.repo).returncode:
            raise StopError(f"This command failed: docker {' '.join(args)}")

    def _read(self, *args: str, problem: str | None = None) -> str:
        """A command whose output is an answer."""
        done = subprocess.run(
            ["docker", *args], cwd=self.repo, capture_output=True, encoding="utf-8"
        )
        if done.returncode:
            raise StopError(problem or f"docker {args[0]} failed: {done.stderr.strip()}")
        return done.stdout


def files_in(tar: tarfile.TarFile) -> Iterator[tuple[str, tarfile.TarInfo]]:
    """Each file in the stream, by its path in the data directory."""
    for member in tar:
        if member.isdir():
            continue
        name = PurePosixPath(member.name).as_posix()
        if not member.isfile():
            raise StopError(f"{name} is a link, which this cannot copy. Follow the steps by hand.")
        yield name, member


def take_snapshot(app: App) -> Snapshot:
    snapshot = Snapshot()
    with app.open_data() as tar:
        for name, member in files_in(tar):
            handle = tar.extractfile(member)
            assert handle is not None  # it is a regular file
            if PurePosixPath(name).name in READ_WHOLE:
                data = handle.read()
                snapshot.contents[name] = data
                snapshot.hashes[name] = hashlib.sha256(data).hexdigest()
            else:
                snapshot.hashes[name] = hash_of(handle)
            snapshot.size += member.size
    return snapshot


def hash_of(handle: Any) -> str:
    digest = hashlib.sha256()
    while chunk := handle.read(1 << 20):
        digest.update(chunk)
    return digest.hexdigest()


def count(snapshot: Snapshot) -> Counts:
    """Papers and answers, counted by the app's own code."""
    with tempfile.TemporaryDirectory() as folder:
        log = Path(folder) / REVIEWS_NAME
        log.write_bytes(snapshot.contents.get(REVIEWS_NAME, b""))
        answers = len(ReviewLog(log).answers())
    return Counts(papers=len(snapshot.records("programme.json")), answers=answers)


# -- which papers to build again -----------------------------------------------------------------


@dataclass(frozen=True)
class Paper:
    id: str
    title: str
    source: str
    profile: str
    ai: bool


def edition_of(card: dict[str, Any]) -> int:
    """The round of improvements this card was built with; 0 for all before PR 76."""
    return int(card.get("edition") or ("written_prompt" in card))


def papers_to_rebuild(snapshot: Snapshot) -> list[Paper]:
    """Papers built before the newest improvement, unless a newer build of the same one exists.

    A paper with no cards has nothing to tell its age by, so it is listed. One built several times
    is listed once, with the choices of its newest build.
    """
    cards = snapshot.records("cards.json")
    jobs = snapshot.records("job.json")
    old: dict[tuple[str | None, str], Paper] = {}
    current: set[tuple[str | None, str]] = set()
    records = snapshot.records("programme.json")
    for paper_id in sorted(records, key=lambda i: (str(jobs.get(i, {}).get("created", "")), i)):
        record = records[paper_id]
        paper = Paper(
            id=paper_id,
            title=str(record.get("title") or paper_id),
            source=str(record.get("source", "")),
            profile=str(record.get("profile", "")),
            ai=bool(jobs.get(paper_id, {}).get("options", {}).get("ai")),
        )
        document = snapshot.hashes.get(f"programmes/{paper_id}/{paper.source}", paper_id)
        same_paper = (document, paper.profile)
        if any(edition_of(card) >= EDITION for card in cards.get(paper_id, {}).get("cards", [])):
            current.add(same_paper)
        else:
            old[same_paper] = paper
    return [paper for same_paper, paper in old.items() if same_paper not in current]


def failed_builds(snapshot: Snapshot) -> list[Paper]:
    """Builds that failed and were never done again. A newer version often manages them."""

    def key(paper_id: str, source: str, profile: str) -> tuple[str | None, str]:
        return snapshot.hashes.get(f"programmes/{paper_id}/{source}", paper_id), profile

    seen = {
        key(paper_id, str(record.get("source", "")), str(record.get("profile", "")))
        for paper_id, record in snapshot.records("programme.json").items()
    }
    failed = []
    for job_id, job in sorted(snapshot.records("job.json").items()):
        if job.get("status") != "failed":
            continue
        options = job.get("options", {})
        source, profile = str(job.get("source", "")), str(options.get("profile", ""))
        this = key(job_id, source, profile)
        if this not in seen:
            seen.add(this)
            title = str(job.get("title") or source or job_id)
            failed.append(Paper(job_id, title, source, profile, ai=bool(options.get("ai"))))
    return failed


def print_papers(snapshot: Snapshot, folder: Path) -> None:
    papers = papers_to_rebuild(snapshot)
    if papers:
        print(
            f"\n{plural(len(papers), 'paper')} to build again after the update, to get the newest"
        )
        print("improvements. Upload each file on the app's first page, with the same choices:")
        list_papers(papers, folder)
    else:
        print("\nNo paper needs to be built again.")
    failed = failed_builds(snapshot)
    if failed:
        print(
            f"\n{plural(len(failed), 'build')} that failed before, and may work in the new version:"
        )
        list_papers(failed, folder)


def list_papers(papers: list[Paper], folder: Path) -> None:
    for paper in papers:
        print(f"  - {paper.title}")
        print(f"    {paper.profile}, AI {'on' if paper.ai else 'off'}")
        print(f"    {folder / 'programmes' / paper.id / paper.source}")


# -- what stands in the way ----------------------------------------------------------------------


def check_no_build_running(snapshot: Snapshot) -> None:
    for job_id, job in snapshot.records("job.json").items():
        recap = job.get("recap") or {}
        if {"queued", "running"} & {job.get("status"), recap.get("status")}:
            raise StopError(
                f"The app is still building {job_id}. Wait until it is done, then try again."
            )


def check_folder(snapshot: Snapshot, folder: Path) -> None:
    """Refuse a folder where the copy would replace something, or mix with someone else's data."""
    if any("onedrive" in part.lower() for part in folder.parts):
        raise StopError(
            f"{folder} is in OneDrive, which can break the app's files. Use another folder."
        )
    if folder.exists() and not folder.is_dir():
        raise StopError(f"{folder} is a file, not a folder.")
    different = [
        name
        for name, digest in snapshot.hashes.items()
        if (folder / name).exists() and hash_file(folder / name) != digest
    ]
    not_ours = [
        name
        for path in [folder / REVIEWS_NAME, *folder.glob("programmes/**/*")]
        if path.is_file()
        and (name := path.relative_to(folder).as_posix()) not in snapshot.hashes
        and not name.endswith(PART)
    ]
    if different or not_ours:
        raise StopError(
            f"{folder} already has other mimem data, such as {(different + not_ours)[0]}. The "
            "assistant keeps its own there, and so does an app that used the folder before.\n"
            f'Nothing was changed. Choose another folder, such as --folder "{folder}-app"'
        )


def hash_file(path: Path) -> str:
    with path.open("rb") as handle:
        return hash_of(handle)


def missing_env_lines(repo: Path, folder: Path, quiz_folder: Path) -> dict[str, str]:
    """What ``.env`` still needs, or :class:`StopError` if it already names another folder."""
    wanted = [DATA_ENV]
    present = dotenv_values(repo / ".env")
    if folder != quiz_folder or present.get(WORKSPACE_ENV):
        wanted.append(WORKSPACE_ENV)  # `mimem quiz` looks in its own default folder otherwise
    missing = {}
    for name in wanted:
        value = present.get(name)
        if not value:
            missing[name] = folder.as_posix()
        elif Path(value).expanduser().resolve() != folder:
            raise StopError(
                f"{repo / '.env'} already has {name}={value}. Remove that line, or give the same "
                "folder with --folder."
            )
    return missing


# -- the steps -----------------------------------------------------------------------------------


def copy_data(app: App, folder: Path) -> None:
    """Copy every file that is not there yet. Each appears under its name only when complete."""
    folder.mkdir(parents=True, exist_ok=True)
    with app.open_data() as tar:
        for name, member in files_in(tar):
            tarfile.data_filter(member, str(folder))  # refuses a path outside the folder
            target = folder / name
            if target.exists():
                continue  # check_folder has seen that it is the same
            target.parent.mkdir(parents=True, exist_ok=True)
            part = target.with_name(target.name + PART)
            source = tar.extractfile(member)
            assert source is not None
            part.touch(mode=0o600)  # before anything is in it: one of the files holds keys
            with part.open("wb") as handle:
                shutil.copyfileobj(source, handle)
            part.chmod(member.mode & 0o777)
            part.replace(target)


def check_copy(snapshot: Snapshot, folder: Path) -> None:
    for name, digest in snapshot.hashes.items():
        if not (folder / name).is_file() or hash_file(folder / name) != digest:
            raise StopError(f"{folder / name} is not the same as in the app.")


def add_to_env(repo: Path, lines: dict[str, str]) -> None:
    """Append, so that everything already in the file stays as it is."""
    if not lines:
        return
    path = repo / ".env"
    before = path.read_text(encoding="utf-8") if path.exists() else ""
    with path.open("a", encoding="utf-8") as handle:
        if before and not before.endswith("\n"):
            handle.write("\n")
        handle.writelines(f"{env_line(name, value)}\n" for name, value in lines.items())


def env_line(name: str, value: str) -> str:
    return f"{name}='{value}'" if set(value) & set(" #$") else f"{name}={value}"


def move(app: App, repo: Path, folder: Path, quiz_folder: Path) -> None:
    """Stop the app, copy its data, and point ``.env`` at the copy. The caller starts it."""
    app.stop()
    try:
        snapshot = take_snapshot(app)  # again: you may have answered a card since the preview
        check_folder(snapshot, folder)
        copy_data(app, folder)
        check_copy(snapshot, folder)
        quiz_log = quiz_folder / RECALL_DB_NAME
        if quiz_log.is_file() and not (folder / RECALL_DB_NAME).exists():
            shutil.copy2(quiz_log, folder / RECALL_DB_NAME)
    except BaseException:  # Ctrl+C too
        print("\nThe copy did not finish. Starting the app again on its old data.")
        app.start()
        raise
    print(f"Copied and checked {plural(len(snapshot.hashes), 'file')}.")
    add_to_env(repo, missing_env_lines(repo, folder, quiz_folder))


def check_app(app: App, before: Counts) -> None:
    """The new app is on a folder, and has everything the old one had."""
    if app.mount_type() != "bind":
        raise StopError(
            f"The app is still on its Docker volume. Is {DATA_ENV} also set in this terminal? "
            "That would win over .env."
        )
    after = app.counts()
    if after.papers < before.papers or after.answers < before.answers:
        raise StopError(
            f"The app had {before}, and now has {after}. The old data is unchanged. To go back, "
            f"remove {DATA_ENV} from .env and run `docker compose up -d`."
        )
    if not after.writable:
        raise StopError(
            "The app can read the folder but not write to it. On Linux, the folder and everything "
            "in it must belong to user id 1000."
        )
    print(f"\nDone. The app has {after}, as before.")
    if after.quiz_problem:
        print(f"It could not read the answers from `mimem quiz`: {after.quiz_problem}")
    else:
        print(f"It also counts {plural(after.quiz_answers, 'answer')} from `mimem quiz`.")


def run(app: App, repo: Path, folder: Path, quiz_folder: Path, *, apply: bool) -> None:
    folder, quiz_folder = folder.resolve(), quiz_folder.resolve()
    app.check()
    moving = app.mount_type() != "bind"
    snapshot = take_snapshot(app)
    lines: dict[str, str] = {}
    if moving:
        check_folder(snapshot, folder)
        lines = missing_env_lines(repo, folder, quiz_folder)
    else:
        folder = Path(dotenv_values(repo / ".env").get(DATA_ENV) or folder)

    print(f"The app now has {count(snapshot)}.\n")
    print("Steps:" if apply else "This is a preview. Nothing is changed. The steps would be:")
    steps = ["Build the new app from this repository folder. The old one keeps running."]
    if moving:
        steps += [
            f"Stop the app and copy {plural(len(snapshot.hashes), 'file')} "
            f"({snapshot.size / 1e6:.1f} MB) to {folder}. The Docker volume keeps the original.",
            "Compare every copied file with the original.",
            *[f"Add this line to .env: {env_line(*line)}" for line in lines.items()],
        ]
    steps.append("Start the new app, and check that no paper or answer is missing.")
    for number, step in enumerate(steps, start=1):
        print(f"  {number}. {step}")

    if apply:
        check_no_build_running(snapshot)
        app.build()
        snapshot = take_snapshot(app)  # the build takes minutes, and the app was in use
        check_no_build_running(snapshot)
        if moving:
            move(app, repo, folder, quiz_folder)
        app.up()
        check_app(app, count(snapshot))
    print_papers(snapshot, folder)
    if not apply:
        print("\nTo do this, run the same command with --apply.")


def plural(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Update the Docker app and move its data to a folder. Only previews by default."
    )
    parser.add_argument("--apply", action="store_true", help="do it, instead of only previewing")
    parser.add_argument(
        "--folder",
        type=Path,
        default=DEFAULT_WORKSPACE,
        help="where the app's data goes the first time (default: %(default)s)",
    )
    args = parser.parse_args()
    # A paper's title can hold a letter that a Windows console cannot show.
    sys.stdout.reconfigure(errors="replace", line_buffering=True)  # type: ignore[union-attr]
    try:
        run(DockerApp(REPO), REPO, args.folder.expanduser(), DEFAULT_WORKSPACE, apply=args.apply)
    except (StopError, OSError, tarfile.TarError) as problem:
        print(f"\nStopped: {problem}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
