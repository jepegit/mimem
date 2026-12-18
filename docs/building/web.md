---
icon: lucide/layout-template
---

# The web app

`mimem serve` is a FastAPI app with server-rendered Jinja templates and
[htmx](https://htmx.org/) for the one thing that needs to update live: the job page's progress.
There is no JavaScript build step. The only hand-written JavaScript is a few lines on the result
page that make chapter links seek the audio player.

For using it, see [Run the app](../listening/app.md).

## The rule: a thin layer

The web package holds **no pipeline logic**. Every page reads files a build wrote, or calls a
public function the CLI also calls:

| Page or step | Calls | Shared with |
| --- | --- | --- |
| A build | `mimem.pipeline.build_all(..., on_stage=...)` | `mimem build`, the MCP server |
| Audio | `mimem.speak.speak_programme` | `mimem speak`, `mimem build --speak` |
| Click a line | `mimem.explain.explain_beat` | `mimem explain` |
| Inspect panel | `mimem.explain.inspect_document` | `mimem inspect` |
| Field report | `mimem.fieldreport.write_field_report` (job), `FieldReport.from_json` (page) | `mimem field-report` |
| Study page | `mimem.assistant.review.study_session`, `grade_card`, `review_status` | the MCP tools of the same names |
| AI on | `mimem.llm.providers.make_live_client("claude-code")`, wrapped in `Cached` | `mimem build --llm` |
| AI status | `mimem.llm.claude_code.status()` | `mimem doctor` |
| Settings page | `mimem.llm.reach.survey()` | `mimem doctor` |

`tests/unit/test_web_boundary.py` enforces it. It parses every module under `src/mimem/web/` and
fails if one imports a `mimem` module that is not on its `ALLOWED` list — so a page that reached
into `mimem.clean` or `mimem.plan` to do a stage's work itself fails the build. If a page needs
something the CLI computes inline, **move that computation into the library first** and have the
CLI call it too, then add the module to `ALLOWED` with the reason. That is how `mimem.explain` and
`speak_programme` came to exist.

The point is byte-identity: `audio.md` from the app is the same file as `mimem build` writes for
the same input and options (definition-of-done check 4), and a test asserts it.

## Module layout

```
src/mimem/web/
  __init__.py     create_app, WebSettings
  settings.py     WebSettings: data dir, engine, Piper voice, upload cap, Claude status probe
  app.py          create_app(settings) -> FastAPI: every route
  jobs.py         Job (job.json), JobStore (the programmes directory), JobRunner (the worker)
  results.py      reading a finished build back: downloads whitelist, zip, chapters, script lines
  templates/      Jinja: base.html, one file per page, _partials for HTMX fragments
  static/         style.css, htmx.min.js (vendored; see NOTICE.md)
```

`mimem serve` in `cli.py` imports FastAPI and uvicorn inside the command, so a base install
without the `web` extra still runs every other command, and `serve` prints how to install the
extra.

## Data on disk

`MIMEM_DATA` (default `./mimem-data`) is a [`Workspace`](https://github.com/jepegit/mimem/blob/main/src/mimem/assistant/workspace.py),
the same layout the MCP assistant uses:

```
mimem-data/
  reviews.jsonl               the review log (assistant.review.ReviewLog)
  cache/llm/                  Claude answers, so a rebuild does not spend the plan twice
  programmes/<id>/
    paper.pdf                 the upload, under its own (sanitised) name
    job.json                  status, stages done, options, lint counts, provider, errors
    programme.json            written only for a successful build: what the study page lists
    audio.md audio.txt study.md cards.json manifest.json ...   the build, as `mimem build` writes it
    audio.wav timings.json audio.mp3                            the speech, as `mimem speak` writes it
    field-report.md field-report.json                          as `mimem field-report` writes them
```

Nothing lives only in memory. Point a second app at the same directory and it sees everything
(check 9).

## Jobs and progress

`POST /upload` validates the file, writes it and a `job.json` with status `queued`, puts the id on
a queue, and redirects to `/jobs/<id>`.

**One worker thread** takes ids off the queue and builds them one at a time: a build is CPU-bound
and stage 6 spends Claude usage, so two at once would only be slower and costlier.

`build_all` calls `on_stage(name, outcome)` as each of the nine stages in `pipeline.STAGES`
finishes. Elaborate is reported as `skipped` in local mode rather than left out. Verbalize is not
a separate call — the verbalizers run inside the planner — so it is reported when planning ends.
After the nine, the worker adds `speak` when it synthesises. Each call appends to `job.stages`
and rewrites `job.json` atomically.

The job page includes `_progress.html`, which carries `hx-get="/jobs/<id>/progress"
hx-trigger="every 1s" hx-swap="outerHTML"` while the job is running. Each poll returns the same
fragment re-rendered from `job.json`; once the job is done the fragment no longer has the
trigger, so polling stops. Without JavaScript, a `<noscript>` refresh does the same job.

On start-up `JobStore.recover()` marks any job still `running` as failed — a build cannot resume
half way, since the stages hold state in memory between files — and re-queues anything `queued`.

A build with lint errors is marked `failed`, not synthesised, and still shows its files and its
errors on the result page (check 5).

## Running the tests

The unit tests use FastAPI's `TestClient`, the `silent` engine, a fake Claude status and no
network. They build in the test's own thread (`WebSettings(background=False)` plus
`runner.run_pending()`), so nothing races an assertion. A base install skips them.

```bash
uv sync --all-extras
uv run pytest tests/unit/test_web_app.py tests/unit/test_web_study.py tests/unit/test_web_boundary.py
```

The end-to-end test drives a real browser against a real server through definition-of-done
checks 1 to 6. It needs the `e2e` extra and a Chromium, and skips unless `MIMEM_E2E_URL` is set:

```bash
uv sync --all-extras
uv run playwright install chromium          # once, unless you have a Chromium already
MIMEM_ENGINE=silent uv run mimem serve --port 8765 --data /tmp/mimem-e2e &
MIMEM_E2E_URL=http://127.0.0.1:8765 uv run pytest tests/e2e -v
kill %1
```

With a Chromium already installed elsewhere, point at it with
`MIMEM_E2E_CHROMIUM=/path/to/chrome` instead of `playwright install`.

## Adding a page

1. If the page needs data the CLI computes, make that a public library function first (see the
   rule above) and have the CLI use it.
2. Add the route in `create_app` in `app.py`. Render with `page(request, "name.html", **context)`,
   which also passes the engine name to the layout.
3. Add `templates/name.html` extending `base.html`. Use semantic HTML and a `<label>` for every
   input; the page must work without JavaScript. For a live part, put it in a `_partial.html`
   and fetch it with `hx-get`; return the partial when the request has an `HX-Request` header
   and the full page otherwise (as `/programmes/<id>/explain/<beat>` does).
4. Link it from the `<nav>` in `base.html` if it is a top-level page.
5. Test it in `tests/unit/test_web_*.py` with `web_support.client(tmp_path)`.
6. Any file you serve by name goes through a whitelist (`results.DOWNLOADS`) and ids through
   `JobStore.directory()`, which refuses anything that is not a programme id. Never join a
   request value to a path directly.
