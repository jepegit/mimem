# Goal: mimem as a runnable app

Drafted 18 Dec 2026 for Jan Petter Mæhlen. Copied from the goal document so agents can read it in the repository.

## Goal and constraints

**Goal.** From a clean clone, one command (`docker compose up`) starts a local web app at http://localhost:8000 where I can upload a paper, download a TTS-ready script of it, and play the narrated audio in the browser. It uses every user-facing mimem feature, needs no API key, and uses Claude only through the Claude Code CLI on my own subscription.

The repo already has the pipeline (`mimem build`, `lint`, `speak`, `explain`, `inspect`, `doctor`), the review store and the MCP assistant (as of `cb365c1`). What is missing is a model route that runs on a subscription, offline speech inside a container, and a UI. This goal adds those three and packages them.

Constraints every subgoal must respect:

- **No API keys.** No `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` or `ELEVENLABS_API_KEY` anywhere. Model calls go through `claude -p` (Claude Code CLI) with subscription login. Speech uses Piper, locally.
- **No key billing by accident.** The Claude subprocess runs with `ANTHROPIC_API_KEY` removed from its environment, because the CLI prefers a key over the subscription login when both exist.
- **The app works without Claude too.** If the CLI is missing or logged out, builds run in `--local` mode, the manifest records what was skipped (existing degradation rules), and the UI says so with the fix.
- **Thin web layer.** The web module calls `mimem.pipeline`, `mimem.speak` and `mimem.assistant.review`. It holds no pipeline logic of its own.
- **Existing bar holds.** `pytest`, `ruff check`, `ruff format --check` and `mypy --strict` stay green on Ubuntu and Windows, Python 3.11 and 3.13. New code follows the AGENTS.md conventions (rule IDs, nothing vanishes silently, `None` means unverified).

## Definition of done

The goal is met when every check below passes on a clean clone, with no API key variables set. Checks 1 to 6 become one Playwright end-to-end test; 7 to 9 are run by hand once and recorded in the PR.

| # | Check | Pass condition |
| --- | --- | --- |
| 1 | Start | `docker compose up` serves http://localhost:8000; `/health` returns 200 within 60 s of container start |
| 2 | Upload | A PDF, EPUB, Markdown or text file up to 50 MB is accepted; anything else is refused with a reason |
| 3 | Build | The repo’s test paper finishes in local mode; job page shows each of the nine stages as it completes |
| 4 | Script download | `audio.md` and a plain `audio.txt` download; `audio.md` is byte-identical to `mimem build` on the CLI with the same input and options |
| 5 | Lint | Result page shows 0 lint errors and the warning count; a build with errors is marked failed, not hidden |
| 6 | Play | An MP3 made by Piper plays in the page’s audio player; duration is above 0 and chapter links jump to each segment |
| 7 | Claude route | With Claude logged in: manifest names `claude-code` as provider, at least one elaboration accepted, 0 number-check failures shipped |
| 8 | No Claude | Without login: the same flow completes, a banner says AI is off and how to turn it on, manifest lists each degraded task |
| 9 | Persistence | Programmes and review answers survive `docker compose down && up` |
| 10 | CI | CI builds the image and runs checks 1 to 6 with the `silent` engine and no Claude, on Ubuntu |

## Subgoals

Six subgoals, one pull request each, in this order. Each is done when its acceptance criteria pass and the existing CI bar holds.

### G1. Claude through the subscription: a `claude-code` provider

A new client in `src/mimem/llm/` that implements the existing client protocol by running `claude -p --output-format json --json-schema <schema>` as a subprocess. It plugs in as `--provider claude-code` for `build`, `elaborate`, `compare` and `record`.

- Structured output uses `--json-schema`. If the CLI rejects it or returns invalid JSON, fall back to ladder step 3 in PLAN-ai §4 (prompted JSON, pydantic validation, one retry), then degrade.
- The subprocess environment has `ANTHROPIC_API_KEY` removed. A test asserts it.
- `--budget` caps the number of calls, since there is no dollar cost. The manifest records calls, seconds and schema retries per task.
- `mimem doctor` gains a row: CLI missing, not logged in, or ready (with `--live`, one real call).
- **Acceptance:** unit tests run against a fake `claude` script on PATH, no network. One live run on the test paper, recorded with `mimem record` so the fixtures are replayable in CI.

### G2. Offline speech in the container

Piper and one English voice are installed in the image, so `--speak piper` works with no network after the image is built.

- The voice file comes from a pinned URL with a checked SHA-256 at image build time, never at run time (the PiperEngine docstring forbids silent downloads).
- MP3 by default, through ffmpeg, which the image also carries.
- **Acceptance:** inside the container, `mimem build paper.pdf --speak piper --format mp3` produces an MP3 whose duration is within 10% of the timing map’s total. Container started with `--network none` still passes.

### G3. A TTS-ready download

`audio.md` is the script for mimem’s own engines. Outside TTS apps want plain text, so add `audio.txt` beside it.

- No markdown syntax, no digits or brackets (the existing spoken-text lint rules apply), segment titles as their own paragraphs, pauses as paragraph breaks.
- Written by `mimem render`, so the CLI and the app share it.
- **Acceptance:** a lint rule fails the build if `audio.txt` contains `#`, `*`, `[`, `]` or a digit. A golden-file test covers the worked example.

### G4. The web app: `mimem serve`

FastAPI with server-rendered Jinja templates and HTMX for progress. No JavaScript build step. New optional extra `web`.

- **Upload** page: file, profile, AI on or off (greyed out with the reason when Claude is unavailable), voice.
- **Job** page: builds run one at a time in a background worker; each finished stage appears as it completes.
- **Result** page: download `audio.txt`, `audio.md`, `study.md`, `cards.json`, the MP3, or a zip of all; an HTML5 player with a chapter list from the timing map; the lint summary; what was cut and why, from the manifest.
- **Library** page: every programme on the data volume, newest first.
- **Acceptance:** Playwright test for definition-of-done checks 1 to 6. The web package imports nothing from pipeline internals beyond the public functions the CLI uses (checked by a test).

### G5. The rest of mimem in the app

“All the features” means every user-facing command gets a page or a panel. Developer tools stay on the CLI, reachable with `docker compose run mimem mimem <command>`.

| Feature | In the app as | Source |
| --- | --- | --- |
| Study and quiz | Study page: due cards, answer, grade, next | `assistant.review` (study\_session, grade\_card) |
| Review status | Totals, accuracy, due today | `review_status` |
| Explain a beat | Click any line in the script to see its rule and source span | `mimem explain` |
| Inspect ingestion | Collapsible panel on the result page | `mimem inspect` |
| Doctor | Settings page showing Claude and Piper status, and the fix | `mimem doctor` |
| Profiles and listener | Choices on the upload page | `mimem profiles` |
| Figures | Figure explanations when Claude is on (stretch goal) | `PLAN-figures` |
| eval, compare, record, rules | CLI only | unchanged |

- **Acceptance:** answering a card on the study page updates review status, and survives a restart (check 9).

### G6. Packaging and docs

- `Dockerfile` (Python 3.13 slim, uv, `mimem[epub,web,mcp]`, ffmpeg, Piper, Node and the Claude Code CLI) and `compose.yaml` with a named volume for programmes and the review log.
- **Claude login in Docker:** run `claude setup-token` once on the host and put the result in `.env` as `CLAUDE_CODE_OAUTH_TOKEN`. This is a subscription token, not an API key. No token means local mode.
- **Without Docker:** `uv run mimem serve` uses the host’s existing `claude` login.
- A docs page “Run the app” that meets the PLAN-ai §4 documentation requirement (install, verify, what fails and the fix), plus one line in the README quickstart.
- **Acceptance:** CI job builds the image and runs the end-to-end test (check 10). Image size is reported in the PR.

## Handing it to a coding agent

Give the agent this doc and the brief below. G1, G2 and G3 do not depend on each other and can run in parallel; G4 needs G3; G5 needs G4; G6 closes it.

1. G1 `claude-code` provider
2. G2 Piper in the image
3. G3 `audio.txt`
4. G4 `mimem serve`
5. G5 study, explain, inspect, doctor pages
6. G6 Docker, compose, CI job, docs

```markdown
Read docs/PLAN-app.md (this goal), AGENTS.md and CONTRIBUTING.md.
Implement the subgoals in order, one PR per subgoal, on a branch named app/<subgoal>.
A subgoal is done only when its acceptance criteria pass and
`uv run pytest && uv run ruff check . && uv run ruff format --check . && uv run mypy` is clean.
Do not add or read any API key. Do not change existing pipeline behaviour except where a subgoal says so.
In each PR, list the acceptance criteria and show the command output that proves each one.
If a criterion cannot be met, stop and say why rather than weakening it.
```

## Decisions and risks

Three choices are set to a default; change any before handing this over.

| Decision | Default | Alternative |
| --- | --- | --- |
| Web stack | FastAPI + Jinja + HTMX, all Python | Streamlit: less code, harder to test and to keep thin |
| Piper voice | One English voice baked into the image (about 60 MB) | Download into the volume on first run, with a consent prompt |
| Norwegian | Out of scope (English first, per PLAN-part1 §10) | Add a Norwegian Piper voice now; the text pipeline is still English-only |

Risks:

- **Subscription token in Docker.** `claude setup-token` exists for headless use, but users have reported `401 Invalid bearer token` with it ([issue report](https://claudeissues.com/issue/65320-setup-token-oauth-token-returns-401-invalid-bearer-token-with-claude-p-on-max-su)). Fallback: run `uv run mimem serve` on the host, which uses the normal login. G1’s doctor row must tell these two cases apart.
- **Usage limits.** A paper’s elaboration is dozens of calls. On a subscription they count against the plan’s usage limits, not dollars, so `--budget` caps calls and the manifest says when a limit stopped the run.
- **Speed.** `claude -p` starts a process per call. Measure on the test paper in G1; if it is slow, batch several tasks per call rather than add concurrency first.
- **Terms.** The app is for your own use on your own subscription. Check the current Claude Code terms before letting anyone else use it, and keep the token in a local `.env` that is git-ignored.

## Sources

- [Claude Code authentication docs](https://code.claude.com/docs/en/authentication)
- [Docker sandbox page for Claude Code](https://docs.docker.com/ai/sandboxes/agents/claude-code/)
- Repository `jepegit/mimem` at `cb365c1`: `src/mimem/llm/client.py`, `src/mimem/speak/engine.py`, `src/mimem/assistant/`, `docs/PLAN-ai.md` §4
