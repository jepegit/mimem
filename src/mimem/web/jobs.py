"""Builds, one at a time, in a background thread, with their progress on disk.

**One worker.** A build is CPU-bound and stage 6 spends Claude usage; two at once would halve the
speed of both and double the rate at which a plan's usage limit is reached. Uploads queue.

**Everything is on disk.** Each programme's ``job.json`` is the only record of its state, written
after every stage, so the job page reads the file rather than asking the thread, and a restarted
server finds exactly what the last one left (definition-of-done check 9). A build that was running
when the process died cannot be resumed -- the stages hold their state in memory between files --
so it is marked failed with that reason rather than left showing "running" forever.

Nothing in here decides how a document becomes a programme. That is :func:`mimem.pipeline.build_all`
and :func:`mimem.speak.speak_programme`, called exactly as ``mimem build --speak`` calls them.
"""

from __future__ import annotations

import json
import logging
import queue
import re
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mimem.assistant.workspace import Workspace, slugify
from mimem.config import Expertise, Listener, Profile, Settings, load_listener, load_profile
from mimem.elaborate import plan_requests
from mimem.fieldreport import write_field_report
from mimem.llm import Cached, Client
from mimem.llm.cost import BudgetExceededError
from mimem.llm.providers import make_live_client
from mimem.pipeline import STAGES, BuildResult, build_all
from mimem.recap import RECAP_DIR, BriefError, write_recap
from mimem.speak import EngineOptions, SpeechChunk, create, speak_programme, speech_chunks
from mimem.web.keys import ELEVENLABS
from mimem.web.settings import WebSettings

log = logging.getLogger("mimem.web")

JOB_FILE = "job.json"
#: The record :class:`~mimem.assistant.workspace.Workspace` lists. Written only for a build that
#: succeeded, so the study page (and the MCP assistant, pointed at the same directory) never
#: quizzes from a programme that failed its lint.
PROGRAMME_FILE = "programme.json"

#: The step after the nine stages, when audio was asked for.
SPEAK_STAGE = "speak"

#: The provider the app uses when AI is on. The only route that needs no API key.
PROVIDER = "claude-code"

#: What a programme id may look like. Ids appear in URLs; anything else is refused before it is
#: joined to a path.
ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")

#: Why a job that was running when the server stopped is now failed.
INTERRUPTED = (
    "the server stopped while this build was running, so it did not finish. Upload the file "
    "again to rebuild it."
)


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass
class JobOptions:
    profile: str = "study"
    expertise: str = Expertise.FAMILIAR.value
    known_terms: list[str] = field(default_factory=list)
    ai: bool = False
    budget: int = 60
    speak: bool = True
    #: The voice chosen on the form. ``None`` is the server's default, as in every ``job.json``
    #: written before there was a choice.
    engine: str | None = None
    voice: str | None = None
    voice_name: str | None = None
    #: Experimental: let Claude describe each figure aloud. Off unless the listener asks, because
    #: a misread plot is a mistake nobody can hear.
    describe_figures: bool = False


@dataclass
class Recap:
    """The short recap of a finished programme, made when somebody asks for it."""

    status: str = "queued"  # queued | running | done | failed
    doing: str = ""
    error: str | None = None
    minutes: float | None = None
    audio_error: str | None = None

    @property
    def working(self) -> bool:
        return self.status in {"queued", "running"}


@dataclass
class Job:
    """One upload and what became of it. Serialised as ``job.json``."""

    id: str
    source: str
    created: str
    options: JobOptions
    status: str = "queued"  # queued | running | done | failed
    stages: list[dict[str, str]] = field(default_factory=list)
    #: What stage 6 is doing right now, for the job page. Cleared when that stage ends: it used to
    #: stay until the build did, so the page showed Claude's last task all through the speech.
    activity: str = ""
    #: Lines read aloud so far, and how many there are. The total is 0 until speech starts. With
    #: a hosted voice this is the longest step, and the page looked stuck without a count.
    spoken: int = 0
    to_speak: int = 0
    error: str | None = None
    finished: str | None = None
    title: str | None = None
    minutes: float | None = None
    #: ``None`` until lint has run: an unlinted build never shows as "0 errors".
    lint_errors: int | None = None
    lint_warnings: int | None = None
    lint_examples: list[str] = field(default_factory=list)
    #: The provider stage 6 used, or ``None`` when it ran in local mode.
    provider: str | None = None
    #: When AI was asked for or available but not used: why, and the fix.
    ai_off_reason: str | None = None
    ai_fix: str | None = None
    #: In local mode, the stage 6 tasks a model would have run, by task. Local mode writes no
    #: elaboration section to the manifest, so without this the result page could only say
    #: "AI was off", not what that cost.
    ai_skipped: dict[str, int] = field(default_factory=dict)
    engine: str | None = None
    audio: str | None = None
    audio_error: str | None = None
    #: Why ``field-report.md`` could not be written, when it could not. The report is a
    #: diagnostic; failing to write it never fails a build, but it is not silently absent.
    field_report_error: str | None = None
    recap: Recap | None = None

    @property
    def done(self) -> bool:
        return self.status in {"done", "failed"}

    def stage(self, name: str) -> str | None:
        """The outcome of ``name``, or ``None`` if it has not finished."""
        return next((s["outcome"] for s in self.stages if s["name"] == name), None)

    def fail_current_stage(self) -> None:
        """Mark the pipeline stage that was running when the build stopped.

        Stages report only when they finish, so the one that raised had said nothing and the page
        showed a failed build with every step merely pending.
        """
        current = next((name for name in STAGES if self.stage(name) is None), None)
        if current is not None:
            self.stages.append({"name": current, "outcome": "failed", "at": now()})

    @property
    def has_result(self) -> bool:
        """Whether the build got as far as a script, so that there is a result to open."""
        return self.minutes is not None

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2, ensure_ascii=False) + "\n"

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Job:
        known = set(cls.__dataclass_fields__)
        data = {k: v for k, v in raw.items() if k in known}
        data["options"] = JobOptions(**raw.get("options", {}))
        if data.get("recap"):
            data["recap"] = Recap(**data["recap"])
        return cls(**data)


class JobStore:
    """The programmes directory, read and written as jobs."""

    def __init__(self, data_dir: Path) -> None:
        self.workspace = Workspace.open(data_dir)
        self._lock = threading.Lock()

    @property
    def root(self) -> Path:
        return self.workspace.root

    def directory(self, job_id: str) -> Path:
        """The programme directory for ``job_id``; ``KeyError`` for anything that is not one."""
        if not ID_PATTERN.match(job_id):
            raise KeyError(job_id)
        return self.workspace.directory(job_id)

    def create(self, filename: str, data: bytes, options: JobOptions) -> Job:
        safe = safe_filename(filename)
        stem = slugify(Path(safe).stem)[:40].strip("-") or "programme"
        job_id = f"{stem}-{secrets.token_hex(3)}"
        directory = self.directory(job_id)
        directory.mkdir(parents=True)
        (directory / safe).write_bytes(data)
        job = Job(id=job_id, source=safe, created=now(), options=options)
        self.save(job)
        return job

    def save(self, job: Job) -> None:
        path = self.directory(job.id) / JOB_FILE
        temporary = path.with_suffix(".json.tmp")
        with self._lock:
            temporary.write_text(job.to_json(), encoding="utf-8")
            # Atomic, so a page polling every second never reads half a file. On Windows the
            # replace fails while another thread has the target open for reading; that read
            # takes milliseconds, so a short retry is enough.
            for attempt in range(20):
                try:
                    temporary.replace(path)
                    break
                except PermissionError:
                    if attempt == 19:
                        raise
                    time.sleep(0.05)

    def load(self, job_id: str) -> Job:
        """The job, or ``KeyError`` if there is none by that id."""
        path = self.directory(job_id) / JOB_FILE
        try:
            return Job.from_dict(json.loads(path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            raise KeyError(job_id) from None

    def all(self) -> list[Job]:
        """Every job on disk, newest first. An unreadable ``job.json`` is logged, not hidden."""
        jobs: list[Job] = []
        for path in self.workspace.programmes.glob(f"*/{JOB_FILE}"):
            try:
                jobs.append(Job.from_dict(json.loads(path.read_text(encoding="utf-8"))))
            except (OSError, ValueError, TypeError) as exc:
                log.warning("skipping unreadable %s: %s", path, exc)
        return sorted(jobs, key=lambda j: j.created, reverse=True)

    def recover(self) -> list[str]:
        """After a restart: fail what was running, and return what is still queued."""
        pending: list[str] = []
        for job in self.all():
            if job.status == "running":
                job.status, job.error, job.activity = "failed", INTERRUPTED, ""
                job.finished = now()
                self.save(job)
            elif job.status == "queued":
                pending.append(job.id)
        # Oldest first, so they run in the order they were uploaded.
        return list(reversed(pending))

    def recover_recaps(self) -> list[str]:
        """The same for recaps, which are asked for long after their programme was built."""
        pending: list[str] = []
        for job in self.all():
            if job.recap is None or not job.recap.working:
                continue
            if job.recap.status == "queued":
                pending.append(job.id)
                continue
            job.recap = Recap(status="failed", error="the server stopped while it was being made")
            self.save(job)
        return pending


def safe_filename(name: str) -> str:
    """The uploaded file's own name, minus anything that could act as a path."""
    base = Path(name.replace("\\", "/")).name
    cleaned = re.sub(r"[^A-Za-z0-9._ -]", "_", base).strip(" .")
    return cleaned or "upload"


def listener_for(options: JobOptions) -> Listener:
    """The listener the CLI would use, changed only where the form changed it.

    Starting from ``load_listener()`` rather than a blank :class:`Listener` is what keeps an
    untouched form byte-identical to ``mimem build`` with no ``--listener`` (check 4).
    """
    listener = load_listener(settings=Settings())
    update: dict[str, Any] = {}
    if options.expertise != listener.default_expertise.value:
        update["default_expertise"] = Expertise(options.expertise)
    if options.known_terms:
        update["known_terms"] = [*listener.known_terms, *options.known_terms]
    return listener.model_copy(update=update) if update else listener


def _with_figures(profile: Profile, describe: bool) -> Profile:
    """The profile with figure descriptions switched on or off, as the form asked."""
    wanted = profile.model_copy(deep=True)
    wanted.elaboration.modes["figure"] = "prefer" if describe else "off"
    wanted.elaboration.keep_described_figures = describe
    return wanted


#: The two things the worker makes. A recap's is the name of its folder.
BUILD = "build"

#: A recap takes one call, or two if a point has to be corrected.
RECAP_CALLS = 2.0


class JobRunner:
    """The single worker. ``submit`` queues; the thread (or ``run_pending``) builds."""

    def __init__(self, store: JobStore, settings: WebSettings) -> None:
        self.store = store
        self.settings = settings
        #: What to make, and for which programme.
        self._queue: queue.Queue[tuple[str, str]] = queue.Queue()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        for job_id in self.store.recover():
            self.submit(job_id)
        for job_id in self.store.recover_recaps():
            self._queue.put((RECAP_DIR, job_id))
        if self.settings.background and self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="mimem-builds", daemon=True)
            self._thread.start()

    def submit(self, job_id: str) -> None:
        self._queue.put((BUILD, job_id))

    def submit_recap(self, job: Job) -> None:
        """Queue a recap of a finished programme, unless there is one or one is on its way."""
        if job.recap is not None and job.recap.status != "failed":
            return
        job.recap = Recap()
        self.store.save(job)
        self._queue.put((RECAP_DIR, job.id))

    def run_pending(self) -> None:
        """Build everything queued, in this thread. For tests and for ``background=False``."""
        while True:
            try:
                kind, job_id = self._queue.get_nowait()
            except queue.Empty:
                return
            self._make(kind, job_id)

    def _loop(self) -> None:
        while True:
            kind, job_id = self._queue.get()
            try:
                self._make(kind, job_id)
            except Exception:  # pragma: no cover - both record their own failures
                log.exception("job %s crashed the worker", job_id)

    def _make(self, kind: str, job_id: str) -> None:
        if kind == RECAP_DIR:
            self.process_recap(job_id)
        else:
            self.process(job_id)

    def process_recap(self, job_id: str) -> None:
        job = self.store.load(job_id)
        recap = job.recap = Recap(status="running")
        self.store.save(job)
        try:
            self._recap(job, recap)
            recap.status = "done"
        except BudgetExceededError as exc:  # pragma: no cover - the cap is above two calls
            recap.status, recap.error = "failed", str(exc)
        except BriefError as exc:
            recap.status, recap.error = "failed", str(exc)
        except Exception as exc:
            log.exception("recap of %s failed", job.id)
            recap.status, recap.error = "failed", f"{type(exc).__name__}: {exc}"
        recap.doing = ""
        self.store.save(job)

    def _recap(self, job: Job, recap: Recap) -> None:
        check = self.settings.claude_status()
        if not check.ok:
            raise BriefError(f"Claude writes the recap, and it is unavailable: {check.detail}")

        def doing(what: str) -> None:
            recap.doing = what
            self.store.save(job)

        doing("Claude is writing it")
        result = write_recap(
            self.store.directory(job.id),
            self._claude(),
            listener_for(job.options),
            budget=RECAP_CALLS,
            progress=lambda _, subject: doing(f"Claude is {subject} it"),
        )
        recap.minutes = round(result.script.est_seconds / 60, 1)
        if not result.lint.ok:
            first = result.lint.errors[0]
            raise BriefError(f"it broke a design rule, {first.rule}: {first.message}")
        doing("making the audio")
        name = job.engine or job.options.engine or self.settings.engine
        try:
            engine = create(name, self._engine_options(name, job.options.voice))
            spoken = speak_programme(result.script, engine, result.out_dir, audio_format="mp3")
            recap.audio_error = spoken.mp3_error
        except Exception as exc:
            # As for a programme: the text is good, and the page shows it.
            log.exception("no audio for the recap of %s", job.id)
            recap.audio_error = f"{type(exc).__name__}: {exc}"

    def process(self, job_id: str) -> None:
        job = self.store.load(job_id)
        job.status = "running"
        self.store.save(job)
        try:
            self._build(job)
        except BudgetExceededError as exc:
            # Stage 6 stops the whole build at the cap rather than degrading -- the CLI's
            # `--budget` behaves the same way -- so say which knob to turn.
            job.status = "failed"
            job.fail_current_stage()
            job.error = (
                f"the Claude call cap was reached ({exc}). Upload again with a higher "
                "“Most Claude calls”, or with AI off."
            )
        except Exception as exc:
            log.exception("build %s failed", job.id)
            job.status = "failed"
            job.fail_current_stage()
            job.error = f"{type(exc).__name__}: {exc}"
        job.activity = ""
        job.finished = now()
        self.store.save(job)

    def _client(self, job: Job) -> Client | None:
        """Stage 6's client, or ``None`` for local mode -- with the reason recorded either way."""
        check = self.settings.claude_status()
        if not job.options.ai:
            if check.ok:
                job.ai_off_reason = "You chose AI off for this build."
                job.ai_fix = "choose “AI on” when you upload."
            else:
                job.ai_off_reason = (
                    f"You chose AI off, and Claude is unavailable here: {check.detail}."
                )
                job.ai_fix = check.fix or "run `mimem doctor` to see what is missing"
            return None
        if not check.ok:
            job.ai_off_reason = f"AI was asked for, but Claude is unavailable: {check.detail}."
            job.ai_fix = check.fix or "run `mimem doctor` to see what is missing"
            return None
        job.provider = PROVIDER
        return self._claude()

    def _claude(self) -> Client:
        # Cached like the CLI's client, so rebuilding the same paper does not spend the plan's
        # usage on answers it already has.
        client = make_live_client(PROVIDER, environ=self.settings.keys.environ())
        return Cached(inner=client, directory=self.store.root / "cache" / "llm")

    def _build(self, job: Job) -> None:
        directory = self.store.directory(job.id)
        profile = _with_figures(
            load_profile(job.options.profile, Settings()), job.options.describe_figures
        )
        listener = listener_for(job.options)
        client = self._client(job)
        self.store.save(job)

        def on_stage(name: str, outcome: str) -> None:
            job.stages.append({"name": name, "outcome": outcome, "at": now()})
            job.activity = ""
            self.store.save(job)

        def progress(task: str, subject: str) -> None:
            job.activity = f"{task}: {subject}"
            self.store.save(job)

        result = build_all(
            directory / job.source,
            directory,
            profile,
            listener,
            client=client,
            budget=float(job.options.budget) if client is not None else None,
            progress=progress if client is not None else None,
            on_stage=on_stage,
        )
        self._record_build(job, result)
        self._field_report(job, directory)
        if client is None:
            job.ai_skipped = plan_requests(result.doc, result.registry, profile, listener).by_task

        if not result.lint.ok:
            # Marked failed, never hidden (check 5). The files are on disk and the result page
            # still shows them, with the errors.
            job.status = "failed"
            job.error = (
                f"the script broke {len(result.lint.errors)} design rule(s), so it was not "
                "synthesised. The files are below with the lint report."
            )
            if job.options.speak:
                on_stage(SPEAK_STAGE, "skipped")
            return

        if job.options.speak:
            self._speak(job, result, on_stage)
        self._register(job, result, directory)
        job.status = "done"

    def _record_build(self, job: Job, result: BuildResult) -> None:
        job.title = result.doc.source.title or None
        job.minutes = round(result.minutes, 1)
        job.lint_errors = len(result.lint.errors)
        job.lint_warnings = len(result.lint.warnings)
        job.lint_examples = [
            f"{v.rule}: {v.message} ({v.excerpt})" for v in result.lint.errors[:10]
        ]

    def _field_report(self, job: Job, directory: Path) -> None:
        """Write ``field-report.md`` beside the programme, as ``mimem field-report`` would.

        Before the lint verdict, deliberately: a build that failed its lint is exactly the one
        whose field report a developer needs.
        """
        try:
            write_field_report(directory)
        except Exception as exc:
            log.exception("field report for %s failed", job.id)
            job.field_report_error = f"{type(exc).__name__}: {exc}"

    def _engine_options(self, engine: str, voice: str | None) -> EngineOptions:
        # Per engine, because "model" means different things: the Piper voice's path used to be
        # passed to every engine, so ElevenLabs was asked for a model called /opt/…/lessac.onnx.
        if engine == "piper":
            return EngineOptions(model=voice or self.settings.piper_voice)
        if engine == "elevenlabs":
            return EngineOptions(
                voice=voice,
                model=self.settings.elevenlabs_model,
                api_key=self.settings.keys.get(ELEVENLABS),
            )
        return EngineOptions(voice=voice)

    def _speak(self, job: Job, result: BuildResult, on_stage: Callable[[str, str], None]) -> None:
        job.engine = job.options.engine or self.settings.engine

        def progress(index: int, total: int, chunk: SpeechChunk, reused: bool) -> None:
            job.spoken, job.to_speak = index + 1, total
            self.store.save(job)

        job.to_speak = len(speech_chunks(result.script))
        self.store.save(job)
        try:
            engine = create(job.engine, self._engine_options(job.engine, job.options.voice))
            spoken = speak_programme(
                result.script, engine, result.out_dir, audio_format="mp3", progress=progress
            )
        except Exception as exc:
            # The script and its downloads are good; only the audio is missing. Say so on the
            # result page rather than failing a build whose text a listener can still use.
            job.audio_error = f"{type(exc).__name__}: {exc}"
            on_stage(SPEAK_STAGE, "failed")
            return
        job.audio = spoken.playable.name
        if spoken.mp3_error:
            job.audio_error = f"no MP3, so the player uses the WAV: {spoken.mp3_error}"
        on_stage(SPEAK_STAGE, "done")

    def _register(self, job: Job, result: BuildResult, directory: Path) -> None:
        """Write the record the review store reads, the same shape the assistant writes."""
        record: dict[str, object] = {
            "id": job.id,
            "built_at": now(),
            "source": job.source,
            "arrived_as": "upload",
            "profile": job.options.profile,
            "listener": listener_for(job.options).name,
            **result.summary(),
        }
        (directory / PROGRAMME_FILE).write_text(
            json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8"
        )
