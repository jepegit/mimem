"""The routes. Each one reads from disk or calls a public mimem function, and renders a template.

The rule this module is held to (and :mod:`tests.unit.test_web_boundary` checks): no pipeline logic
here. If a page needs something the CLI computes inline, the computation moves into the library
first -- that is how :mod:`mimem.explain` and :func:`mimem.speak.speak_programme` came to exist --
so the app and the CLI cannot drift into giving different answers about the same programme.
"""

from __future__ import annotations

import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Annotated, Any, Generic, TypeVar
from urllib.parse import urlsplit

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from mimem import __version__, literature
from mimem.assistant import review
from mimem.config import Expertise, Settings, load_profile
from mimem.explain import explain_beat, inspect_document
from mimem.llm.reach import Check, State, probe, survey
from mimem.pipeline import STAGES
from mimem.recap import RECAP_DIR
from mimem.speak import EngineError
from mimem.web import results
from mimem.web.jobs import SPEAK_STAGE, Job, JobOptions, JobRunner, JobStore
from mimem.web.keys import CLAUDE, KINDS_BY_NAME, KeyRefusedError, tidy
from mimem.web.settings import ACCEPTED_EXTENSIONS, WebSettings
from mimem.web.voices import DEFAULT, list_voices

HERE = Path(__file__).resolve().parent

T = TypeVar("T")

#: How long a Claude status answer is reused. ``claude auth status`` is a subprocess; the upload
#: page should not start one on every load, and a login does not change within half a minute.
#: The voice list is reused as long, because it is a request to ElevenLabs.
STATUS_TTL_SECONDS = 30.0

#: Upload bodies are read in pieces this size, so an oversized file is refused after reading at
#: most one piece past the cap rather than after reading all of it.
READ_CHUNK = 1 << 20

#: How many search results the app remembers, so "Build this" can name a result by a token
#: rather than take a URL from the form. A URL from the form would let any page that can post to
#: this app make it fetch an address of that page's choosing.
OFFERED_PAPERS = 1000


class _Cached(Generic[T]):
    def __init__(self, probe: Callable[[], T]) -> None:
        self._probe = probe
        self._lock = threading.Lock()
        self._value: T | None = None
        self._at = 0.0

    def get(self) -> T:
        with self._lock:
            if self._value is None or time.monotonic() - self._at > STATUS_TTL_SECONDS:
                self._value = self._probe()
                self._at = time.monotonic()
            return self._value

    def clear(self) -> None:
        """Ask again next time, because something it depends on has changed."""
        with self._lock:
            self._value = None


def create_app(settings: WebSettings | None = None) -> FastAPI:
    """The app, bound to one data directory. Build a second one on the same directory and it
    sees everything the first one wrote: nothing lives only in memory."""
    settings = settings or WebSettings.from_env()
    store = JobStore(settings.data_dir)
    claude = _Cached[Check](settings.claude_status)
    voices = _Cached(lambda: list_voices(settings))
    #: What the last test of each key said. Only for the key it tested, so a change drops it.
    tested: dict[str, Check] = {}
    runner = JobRunner(store, settings)
    templates = Jinja2Templates(directory=str(HERE / "templates"))

    app = FastAPI(title="mimem", version=__version__, docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.store = store
    app.state.runner = runner
    app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")
    # Started here rather than in a lifespan handler: TestClient without a `with` block never
    # runs the lifespan, and a test that forgot it would see jobs stay queued for no reason.
    runner.start()

    def page(request: Request, name: str, status_code: int = 200, **context: Any) -> HTMLResponse:
        context.setdefault("engine", settings.engine)
        return templates.TemplateResponse(request, name, context, status_code=status_code)

    def job_or_404(job_id: str) -> Job:
        try:
            return store.load(job_id)
        except KeyError:
            raise HTTPException(404, f"no programme {job_id!r}") from None

    def profile_names() -> list[tuple[str, str, bool]]:
        """Name, description, and whether only Claude can write it."""
        config = Settings()
        out = []
        for path in sorted(config.profiles_dir.glob("*.yaml")):
            profile = load_profile(path.stem, config)
            needs_ai = profile.brief_minutes is not None
            out.append((profile.name, " ".join(profile.description.split()), needs_ai))
        return out

    def upload_page(
        request: Request, *, status_code: int = 200, refusal: str | None = None
    ) -> HTMLResponse:
        return page(
            request,
            "index.html",
            status_code=status_code,
            refusal=refusal,
            profiles=profile_names(),
            expertise=[e.value for e in Expertise],
            claude=claude.get(),
            accepted=ACCEPTED_EXTENSIONS,
            max_mb=settings.max_upload_bytes // (1024 * 1024),
            default_budget=settings.default_budget,
            voices=voices.get(),
        )

    offered: OrderedDict[str, literature.Paper] = OrderedDict()
    offered_lock = threading.Lock()

    def offer(paper: literature.Paper) -> str:
        token = secrets.token_urlsafe(9)
        with offered_lock:
            offered[token] = paper
            while len(offered) > OFFERED_PAPERS:
                offered.popitem(last=False)
        return token

    def offered_paper(token: str) -> literature.Paper:
        with offered_lock:
            paper = offered.get(token)
        if paper is None:
            # Forgotten on restart or pushed out by newer searches. Not an error worth a 500.
            raise HTTPException(404, "That search result has expired. Search again.")
        return paper

    def paper_page(
        request: Request, token: str, *, error: str | None = None, status_code: int = 200
    ) -> HTMLResponse:
        template = "_paper_actions.html" if request.headers.get("HX-Request") else "paper.html"
        return page(
            request,
            template,
            status_code=status_code,
            paper=offered_paper(token),
            token=token,
            error=error,
            unpaywall=settings.search_config.can_ask_unpaywall,
        )

    # -- pages -------------------------------------------------------------------------------

    @app.get("/health")
    def health() -> JSONResponse:
        return JSONResponse({"status": "ok", "version": __version__})

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request) -> HTMLResponse:
        return upload_page(request)

    @app.post("/upload", response_model=None)
    async def upload(
        request: Request,
        file: Annotated[UploadFile, File()],
        profile: Annotated[str, Form()] = "study",
        expertise: Annotated[str, Form()] = Expertise.FAMILIAR.value,
        known_terms: Annotated[str, Form()] = "",
        ai: Annotated[str, Form()] = "off",
        budget: Annotated[int, Form(ge=1, le=1000)] = 60,
        voice: Annotated[str, Form()] = DEFAULT,
        describe_figures: Annotated[str, Form()] = "off",
    ) -> Response:
        # Off the event loop: an expired list means a request to ElevenLabs, and a slow one
        # would otherwise stop every other page while it ran.
        chosen = (await run_in_threadpool(voices.get)).find(voice)
        name = file.filename or ""
        if not name:
            return upload_page(request, status_code=400, refusal="Choose a file to upload.")
        suffix = Path(name).suffix.lower()
        if suffix not in ACCEPTED_EXTENSIONS:
            return upload_page(
                request,
                status_code=400,
                refusal=(
                    f"“{name}” was refused: {suffix or 'files without an extension'} cannot be "
                    f"read. Upload a PDF, EPUB, Markdown or text file "
                    f"({', '.join(ACCEPTED_EXTENSIONS)})."
                ),
            )
        data = bytearray()
        while chunk := await file.read(READ_CHUNK):
            data.extend(chunk)
            if len(data) > settings.max_upload_bytes:
                return upload_page(
                    request,
                    status_code=413,
                    refusal=(
                        f"“{name}” was refused: it is larger than the "
                        f"{settings.max_upload_bytes // (1024 * 1024)} MB limit."
                    ),
                )
        if not data:
            return upload_page(request, status_code=400, refusal=f"“{name}” is empty.")
        known = {p: needs_ai for p, _, needs_ai in profile_names()}
        if profile not in known:
            return upload_page(request, status_code=400, refusal=f"No profile {profile!r}.")
        if known[profile] and ai != "on":
            # Every other profile builds without Claude. This one cannot, so it is refused here
            # rather than failing after the paper has been read.
            return upload_page(
                request,
                status_code=400,
                refusal=f"Claude writes the {profile} profile, so choose AI on and upload again.",
            )
        if expertise not in {e.value for e in Expertise}:
            return upload_page(request, status_code=400, refusal=f"No expertise {expertise!r}.")
        if chosen is None:
            # Not swapped for the default: someone who picked a voice should not find out from
            # the finished audio that they got another one.
            return upload_page(
                request,
                status_code=400,
                refusal="That voice is not available any more. Choose another and upload again.",
            )

        options = JobOptions(
            profile=profile,
            expertise=expertise,
            known_terms=[t.strip() for t in known_terms.replace("\n", ",").split(",") if t.strip()],
            # Asking for AI when Claude is unavailable is not refused: the build runs in local
            # mode and the result page says why. The form greys the choice out anyway.
            ai=ai == "on",
            budget=budget,
            engine=chosen.engine,
            voice=chosen.voice,
            voice_name=chosen.label,
            describe_figures=describe_figures == "on",
        )
        job = store.create(name, bytes(data), options)
        runner.submit(job.id)
        return RedirectResponse(f"/jobs/{job.id}", status_code=303)

    @app.get("/jobs/{job_id}", response_class=HTMLResponse)
    def job_page(request: Request, job_id: str) -> HTMLResponse:
        return page(request, "job.html", **_progress(job_or_404(job_id)))

    @app.get("/jobs/{job_id}/progress", response_class=HTMLResponse)
    def job_progress(request: Request, job_id: str) -> HTMLResponse:
        return page(request, "_progress.html", **_progress(job_or_404(job_id)))

    @app.get("/programmes/{job_id}", response_model=None)
    def result_page(request: Request, job_id: str) -> Response:
        job = job_or_404(job_id)
        if not job.done:
            return RedirectResponse(f"/jobs/{job_id}", status_code=303)
        directory = store.directory(job_id)
        script = results.read_script(directory)
        manifest = results.read_manifest(directory)
        doc = results.read_document(directory)
        inspection = (
            inspect_document(doc, load_profile(job.options.profile, Settings()), show=0)
            if doc is not None
            else None
        )
        return page(
            request,
            "result.html",
            downloads=results.available_downloads(directory),
            playable=results.playable(directory),
            chapters=results.chapters(script, directory) if script else [],
            figures=results.figures(directory, script, doc),
            lines=results.script_lines(script) if script else [],
            dropped=manifest.get("dropped", []),
            left_out=manifest.get("left_out", []),
            notes=manifest.get("notes", []),
            degraded=results.degraded(manifest),
            elaboration=manifest.get("elaboration"),
            drop_report=results.read_text(directory, "drop-report.md"),
            inspection=inspection,
            field_report=results.read_field_report(directory),
            **_recap(job),
        )

    def _recap(job: Job) -> dict[str, Any]:
        directory = store.directory(job.id) / RECAP_DIR
        ready = job.recap is not None and job.recap.status == "done"
        script = results.read_script(directory) if ready else None
        return {
            "job": job,
            "claude": claude.get(),
            "recap_playable": results.playable(directory) if ready else None,
            "recap_lines": [b.text for b in script.beats() if b.text.strip()] if script else [],
        }

    @app.get("/programmes/{job_id}/recap", response_class=HTMLResponse)
    def recap(request: Request, job_id: str) -> HTMLResponse:
        return page(request, "_recap.html", **_recap(job_or_404(job_id)))

    @app.post("/programmes/{job_id}/recap")
    def make_recap(job_id: str) -> RedirectResponse:
        job = job_or_404(job_id)
        if job.status != "done":
            raise HTTPException(409, "only a finished programme can have a recap")
        runner.submit_recap(job)
        return RedirectResponse(f"/programmes/{job_id}#recap", status_code=303)

    @app.get("/programmes/{job_id}/recap/play")
    def play_recap(job_id: str) -> FileResponse:
        job_or_404(job_id)
        return _inline_audio(store.directory(job_id) / RECAP_DIR)

    @app.get("/programmes/{job_id}/download/{name}")
    def download(job_id: str, name: str) -> FileResponse:
        job_or_404(job_id)
        if name not in results.DOWNLOADS:
            raise HTTPException(404, f"{name!r} is not something a programme offers")
        path = store.directory(job_id) / name
        if not path.is_file():
            raise HTTPException(404, f"this programme has no {name}")
        return FileResponse(
            path, media_type=results.MEDIA_TYPES.get(path.suffix), filename=f"{job_id}-{name}"
        )

    @app.get("/programmes/{job_id}/figures/{name}")
    def figure(job_id: str, name: str) -> FileResponse:
        job_or_404(job_id)
        directory = store.directory(job_id)
        if name not in results.figure_files(directory):
            raise HTTPException(404, f"this programme has no figure {name!r}")
        return FileResponse(directory / results.FIGURE_DIR / name, media_type="image/png")

    @app.get("/programmes/{job_id}/play")
    def play(job_id: str) -> FileResponse:
        """The audio inline, for the player. FileResponse answers range requests, which is
        what lets the browser seek -- and so what makes the chapter links work at all."""
        job_or_404(job_id)
        return _inline_audio(store.directory(job_id))

    @app.get("/programmes/{job_id}/zip")
    def download_zip(job_id: str) -> Response:
        job_or_404(job_id)
        data = results.zip_bytes(store.directory(job_id), job_id)
        return Response(
            data,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{job_id}.zip"'},
        )

    @app.get("/programmes/{job_id}/explain/{beat_id}", response_class=HTMLResponse)
    def explain(request: Request, job_id: str, beat_id: str) -> HTMLResponse:
        job_or_404(job_id)
        directory = store.directory(job_id)
        script = results.read_script(directory)
        if script is None:
            raise HTTPException(404, "this programme has no script")
        try:
            found = explain_beat(script, beat_id, results.read_document(directory))
        except KeyError:
            raise HTTPException(404, f"no beat {beat_id!r} in this programme") from None
        # The same fragment serves HTMX (swapped into the panel) and a plain link (a page of
        # its own), so click-to-explain works with JavaScript off.
        template = "_explain.html" if request.headers.get("HX-Request") else "explain.html"
        return page(request, template, job_id=job_id, beat=found)

    @app.get("/library", response_class=HTMLResponse)
    def library(request: Request) -> HTMLResponse:
        return page(request, "library.html", jobs=store.all())

    @app.get("/study", response_class=HTMLResponse)
    def study(request: Request, graded: str | None = None) -> HTMLResponse:
        session = review.study_session(
            store.workspace, count=1, new_per_day=review.NEW_CARDS_PER_DAY
        )
        return page(
            request,
            "study.html",
            question=session["questions"][0] if session["questions"] else None,
            counts=session["counts"],
            total_cards=session["total_cards"],
            status=review.review_status(store.workspace),
            graded=graded,
            new_per_day=review.NEW_CARDS_PER_DAY,
        )

    @app.post("/study/grade")
    def grade(
        card_id: Annotated[str, Form()],
        programme_id: Annotated[str, Form()],
        correct: Annotated[str, Form()],
        concept_id: Annotated[str, Form()] = "",
    ) -> RedirectResponse:
        # Checked against what /study asks from, not the jobs: a programme the assistant built has
        # no job.json, and answering one of its cards was a 404.
        if programme_id not in {str(p["id"]) for p in store.workspace.list()}:
            raise HTTPException(404, f"no programme {programme_id!r}")
        result = review.grade_card(
            store.workspace,
            card_id,
            programme_id,
            correct == "yes",
            concept_id=concept_id or None,
        )
        return RedirectResponse(f"/study?graded={result['next_review']}", status_code=303)

    @app.get("/search", response_class=HTMLResponse)
    def search_page(
        request: Request,
        q: str = "",
        source: Annotated[list[str] | None, Query()] = None,
    ) -> HTMLResponse:
        # A plain `def`, so FastAPI runs it in a worker thread: three indexes can take seconds.
        chosen = [s for s in (source or literature.SOURCES) if s in literature.SOURCES]
        config = settings.search_config
        result = (
            literature.search(q, chosen, config=config, fetch=settings.literature_fetch)
            if q.strip()
            else None
        )
        return page(
            request,
            "search.html",
            query=q,
            chosen=chosen or list(literature.SOURCES),
            sources=literature.SOURCE_NAMES,
            result=result,
            results=[(offer(p), p) for p in result.papers] if result else [],
            unpaywall=config.can_ask_unpaywall,
        )

    @app.post("/search/unpaywall", response_class=HTMLResponse)
    def search_unpaywall(request: Request, token: Annotated[str, Form()]) -> HTMLResponse:
        paper = offered_paper(token)
        if paper.doi is None:
            return paper_page(request, token, error="This paper has no DOI to look up.")
        try:
            found = literature.unpaywall_pdf(
                paper.doi, settings.search_config, settings.literature_fetch
            )
        except literature.LiteratureError as exc:
            return paper_page(request, token, error=str(exc))
        if found is None:
            return paper_page(request, token, error="Unpaywall knows of no free copy.")
        with offered_lock:
            offered[token] = replace(paper, pdf_url=found)
        return paper_page(request, token)

    @app.post("/search/build", response_model=None)
    def search_build(request: Request, token: Annotated[str, Form()]) -> Response:
        paper = offered_paper(token)
        if paper.pdf_url is None:
            return paper_page(
                request, token, status_code=400, error="There is no free PDF of this paper."
            )
        try:
            data = literature.download_pdf(
                paper.pdf_url, settings.literature_fetch, settings.max_upload_bytes
            )
        except literature.LiteratureError as exc:
            return paper_page(request, token, status_code=502, error=f"Not built: {exc}")
        # The upload form's defaults. Someone who wants other choices downloads the PDF and
        # uploads it, which the page says beside the button.
        job = store.create(literature.pdf_filename(paper), data, JobOptions())
        runner.submit(job.id)
        return RedirectResponse(f"/jobs/{job.id}", status_code=303)

    @app.get("/settings", response_class=HTMLResponse)
    def settings_page(
        request: Request, status_code: int = 200, refused: dict[str, str] | None = None
    ) -> HTMLResponse:
        wanted = {("speech", "piper"), ("tools", "ffmpeg")}
        checks = [claude.get(), *(c for c in survey() if (c.group, c.name) in wanted)]
        voice = settings.piper_voice
        return page(
            request,
            "settings.html",
            status_code=status_code,
            **_keys(refused),
            checks=checks,
            data_dir=settings.data_dir.resolve(),
            piper_voice=voice,
            piper_voice_found=Path(voice).is_file() if voice else None,
            voices=voices.get(),
            elevenlabs_model=settings.elevenlabs_model,
        )

    def _keys(refused: dict[str, str] | None = None) -> dict[str, Any]:
        return {"keys": settings.keys.states(), "tested": tested, "refused": refused or {}}

    def _key_changed(name: str) -> RedirectResponse:
        tested.pop(name, None)
        claude.clear()
        voices.clear()
        return RedirectResponse(f"/settings#key-{name}", status_code=303)

    @app.post("/settings/keys/{name}", response_model=None)
    def save_key(request: Request, name: str, value: Annotated[str, Form()] = "") -> Response:
        _check_key_request(request, name)
        try:
            settings.keys.save(name, tidy(name, value))
        except KeyRefusedError as exc:
            return settings_page(request, 400, {name: str(exc)})
        return _key_changed(name)

    @app.post("/settings/keys/{name}/remove")
    def remove_key(request: Request, name: str) -> RedirectResponse:
        _check_key_request(request, name)
        settings.keys.remove(name)
        return _key_changed(name)

    @app.post("/settings/keys/{name}/test", response_model=None)
    def test_key(request: Request, name: str) -> Response:
        _check_key_request(request, name)
        if not KINDS_BY_NAME[name].testable:
            raise HTTPException(404, "the app has no test for this one")
        key = settings.keys.get(name)
        if key is None:
            raise HTTPException(409, "there is no key to test")
        if name == CLAUDE:
            check = probe(settings.claude_status(), environ=settings.keys.environ())
        else:
            check = _test_elevenlabs(settings)
        # A service's error can quote the request back, and this goes on a page.
        check = replace(check, detail=check.detail.replace(key, "(the key)"))
        if settings.keys.get(name) == key:  # it may have been replaced while this ran
            tested[name] = check
        if "hx-request" in request.headers:
            return page(request, "_keys.html", **_keys())
        return RedirectResponse(f"/settings#key-{name}", status_code=303)

    return app


def _check_key_request(request: Request, name: str) -> None:
    """Only this app's own pages may touch a key.

    The app has no login, and a browser will post a form from any website to localhost. Without
    this, a page open in another tab could put in its owner's ElevenLabs key, and every paper
    read afterwards would be sent to that account. A browser always sends ``Origin`` with a post.
    """
    origin = request.headers.get("origin")
    if origin is not None and urlsplit(origin).netloc != request.headers.get("host"):
        raise HTTPException(403, "keys can only be changed from the app's own settings page")
    if name not in KINDS_BY_NAME:
        raise HTTPException(404, "the app does not use a key by that name")


def _test_elevenlabs(settings: WebSettings) -> Check:
    try:
        found = settings.elevenlabs_voices() or []
    except EngineError as exc:
        # Without the JSON the service sent after it, which says the same thing less clearly.
        return Check("speech", "elevenlabs", State.FAILED, str(exc).split(": {")[0])
    count = f"{len(found)} voice{'' if len(found) == 1 else 's'}"
    return Check("speech", "elevenlabs", State.READY, f"it can list {count}")


def _inline_audio(directory: Path) -> FileResponse:
    name = results.playable(directory)
    if name is None:
        raise HTTPException(404, "there is no audio here")
    return FileResponse(
        directory / name,
        media_type=results.MEDIA_TYPES[Path(name).suffix],
        content_disposition_type="inline",
        filename=name,
    )


def _progress(job: Job) -> dict[str, Any]:
    """The nine stages in documented order, each with its outcome so far, then speech."""
    steps = list(STAGES) + ([SPEAK_STAGE] if job.options.speak else [])
    return {"job": job, "steps": [(name, job.stage(name)) for name in steps]}
