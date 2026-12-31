---
icon: lucide/terminal
---

# Commands

Every stage is a file-to-file transform, so you can stop after any of them, edit the JSON by
hand, and resume. `mimem build` is all of them at once.

All commands are shown with `uv run`; drop it if you have activated the environment.

## `build`

The whole pipeline, source document to checkable programme.

```bash
uv run mimem build paper.pdf --out out/paper --listener listener.yaml
```

| Option | |
|---|---|
| `--out`, `-o` | Output directory. Default `out`. |
| `--profile`, `-p` | `skim`, `study` (default), `drill`, or `brief`, which needs `--llm`. |
| `--listener` | Your `listener.yaml`. The single biggest quality lever. |
| `--llm` / `--local` | Call a model for stage 6, or skip it. Default `--local`. |
| `--provider` | With `--llm`: `anthropic` (default), `openai`, `local` or `claude-code` ([your subscription](../ai/claude-code.md)). |
| `--base-url` | For `--provider openai` or `local`; any compatible server. |
| `--speak` | Also synthesise audio, with the named engine. |
| `--voice` | The engine's own voice name. |
| `--format` | With `--speak`: `wav` (default) or `mp3`, if `ffmpeg` is installed. |
| `--fixtures` | Replay recorded elaborations from a directory instead of calling anything. |
| `--budget` | Hard cap in US dollars, checked before each call (a number of calls with `--provider claude-code`). |

Writes `audio.md`, `audio.txt`, `study.md`, `cards.json`, `manifest.json`, plus `doc.ir.json`,
`registry.json`, `script.json` and `drop-report.md` so that every intermediate stage is on disk.
**Exits non-zero if the result breaks a design rule.**

## `inspect`

What ingestion actually produced. Read this before trusting a build.

```bash
uv run mimem inspect paper.ir.json --outline --show 3
```

Prints the title and metadata, block and role counts, the section outline, the estimated straight
read time, and every diagnostic the pipeline raised. This is how you find out that ingestion
quietly ate the methods section.

## `explain`

Why does this beat exist?

```bash
uv run mimem explain out/paper --beat t_4e4756d5592f
```

Prints the beat's type, the design rules that produced it, its cost in seconds, whether it is the
source's or ours, the concept it serves with its scores, and the source sentence behind it. Beat
IDs come from `manifest.json`.

Without this, tuning the system is guesswork — which is why it exists from the first version
rather than as a debugging afterthought.

## `field-report`

Where a paper from an unfamiliar field may have been spoken wrongly.

```bash
uv run mimem field-report out/paper
```

Reads a finished build directory and writes `field-report.md` and `field-report.json` into it,
then prints the one-line summary and the top findings. Each finding has a severity
(`likely-problem` or `worth-a-look`), a count, up to five example sentences with the beat and
source block they came from (so `mimem explain` can find them), the module that handles that
kind of notation, and the page that explains how to extend it. The Markdown ends with a brief to
paste into a coding agent. The report quotes the paper, so check it before sharing it publicly.
It changes nothing else in the build. How to act on one: [Supporting a new
field](../building/new-fields.md).

## `corpus`

Build every paper in a folder and rank what went wrong across all of them.

```bash
uv run mimem corpus                       # local/corpus -> local/corpus-runs
uv run mimem corpus papers/ --out runs/ --top 5
```

Builds each PDF, EPUB, Markdown or text file under the folder (subfolders included) in local
mode, writes its field report, and merges the findings by category into `corpus-report.md` and
`corpus-report.json`, ranked by how many papers each one hits. Papers that fail to build are a
finding of their own. Each run is also saved under `history/`, and the next run marks every
finding *new* or *persisting* and lists the ones that are gone. `--top` sets how many findings go
in the brief for the fixing step. Both default folders are under the gitignored `local/`,
because the papers are copyrighted and the report quotes them. The loop around it:
[Improving mimem from a folder of papers](../building/corpus.md).

## The stages, individually

### `ingest`

```bash
uv run mimem ingest paper.pdf -o paper.ir.json
```

Reads the source into the canonical IR and cleans it. `--no-clean` stops after stage 1, so you
can run `clean` separately and compare.

### `triage`

```bash
uv run mimem triage paper.ir.json --report drop-report.md
```

Decides what reaches the narration and records why. The drop report is worth skimming: it is
where you notice that a whole section was classified as boilerplate.

### `concepts`

```bash
uv run mimem concepts paper.ir.json --listener listener.yaml --top 20
```

Extracts and scores the concepts, and writes `registry.json`. Prints a table of the top concepts
with their difficulty, importance and budget, and says whether concreteness came from measured
norms or a morphological guess.

**The registry is meant to be edited.** Anything under a concept's `overrides` key survives every
future run.

### `elaborate`

```bash
uv run mimem elaborate paper.ir.json --dry-run
```

Stage 6. `--dry-run` prints the planned calls and an estimate without making any:

```
29 call(s) to claude-opus-5: 3 x analogy, 4 x anchor, 11 x gloss, 11 x why
  estimated $1.67 -- an estimate, not a quote
```

| Option | |
|---|---|
| `--llm` / `--local` | Call a model, or run deterministic-only. Default `--local`. |
| `--provider` | `anthropic` (default), `openai`, `local` or `claude-code` ([your subscription](../ai/claude-code.md)). |
| `--base-url` | For `--provider openai` or `local`. |
| `--dry-run` | Print the calls and the estimate, make none. |
| `--fixtures` | Replay recorded answers from a directory. |
| `--budget` | Hard cap in US dollars, checked before each call (a number of calls with `--provider claude-code`). |
| `--model` | Override the model. |
| `--no-cache` | Skip the content-addressed cache. |

### `plan`

```bash
uv run mimem plan paper.ir.json --registry registry.json -o script.json
```

Stage 7: beats, segments, prompts, spacing, the review block. Builds the registry first if there
is not one.

### `render`

```bash
uv run mimem render script.json -o out/paper
```

Stage 8: the five artefacts, then lints the result.

### `lint`

```bash
uv run mimem lint out/paper
```

Given a build directory it checks both halves — the narration text against the speakability
rules, and the plan against the structure, retrieval and spacing rules. Given a bare `audio.md`
it can only do the first, and says so. Exits non-zero on any error.

### `eval`

```bash
uv run mimem eval
```

Builds every document in `tests/fixtures/docs`, measures the result, and compares it against the
committed baseline in `tests/fixtures/eval/baseline.json`. Exits non-zero on a regression.

This is the check the linter cannot do. Nothing in mimem breaks loudly: a concept scorer drifts,
the spacing scheduler finds one fewer slot, a triage rule eats an extra paragraph — and every one
of those produces a programme that lints perfectly clean and teaches less. The metrics are the
handful of quantities the design is a claim about, so a design that stopped being true shows up
as a number that moved.

| Column | What it is |
|---|---|
| `used` | programme length as a fraction of its duration budget |
| `q/min` | retrieval prompts per minute |
| `gloss` | concepts the listener was given a definition for |
| `spaced` | concepts met more than once in the body |
| `expand` | of the concepts met three times or more, those whose gaps never shrink |
| `ground` | beats that can point at a page, of those required to |
| `values` | source values that reached `study.md` |
| `kept` | words of the source that survived triage |

```bash
uv run mimem eval --update
```

Writes the current numbers down as the new baseline. This is the only way to make a real
regression pass, and it is a separate command on purpose: it puts the worse number in the diff
where a reviewer has to look at it.

`--corpus DIR` measures your own documents instead, which is the fastest way to find out whether
mimem falls over on a field it has never seen. `--json` prints the metrics rather than the table.

### `speak`

```bash
uv run mimem speak out/paper --engine sapi --voice "Microsoft Zira Desktop"
```

Stage 9: the script as a playable WAV, with the retrieval pauses written into it as real
silence. Takes a script JSON or a directory containing one.

| | |
|---|---|
| `--engine` / `-e` | `silent`, `sapi`, `piper`, `openai` or `elevenlabs`. Default `silent`. |
| `--voice` | The engine's own voice name. For `piper`, the `.onnx` file. |
| `--model` | Piper voice file, or the TTS model for `openai`. |
| `--base-url` | For `--engine openai`; any compatible server. |
| `--rate` | SAPI speaking rate, -10 to 10. |
| `--cache` / `--no-cache` | Reuse audio for unchanged beats. Default on. |
| `--format` | `wav` (default) or `mp3`, when `ffmpeg` is installed. |
| `--api-key` | For `--engine openai` or `elevenlabs`. |

Writes `audio.wav` and `timings.json`. See [Turning it into audio](../listening/audio.md).

### `voices`

```bash
uv run mimem voices --engine sapi
```

What an engine can sound like. Engines that cannot enumerate their voices say so.

### `narrate`

```bash
uv run mimem narrate paper.ir.json -o out/plain
```

A straight reading: the retained content, verbalized, with no prequestions, retrieval or spacing.
Useful for seeing what the structural layer actually adds, and as a fallback when a document
defeats the planner.

## `rules`

```bash
uv run mimem rules
uv run mimem rules --check
```

Every rule the linter runs, what it reads, and its severity. `--check` exits non-zero if a rule
is *defined but never registered* — a rule the linter never calls is a rule that does not exist,
and enumerating classes and enumerating the registry are different questions.

For the harder question — whether a *test* would fail if a rule silently stopped working — run
`tools/mutate_rules.py`, which answers it by breaking each rule in turn.

## `compare`

```bash
uv run mimem compare paper.pdf --fixtures fixtures/paper
```

Builds one document twice, deterministic and model-assisted, and diffs the metrics. The
deterministic build is the control; the difference is what the model was worth.

| | |
|---|---|
| `--out` / `-o` | Where both builds go. Default `out/compare`. |
| `--fixtures` | Compare against a recorded run, so the comparison is free. |
| `--provider`, `--model`, `--base-url` | As for `build`. |
| `--budget` | Hard cap in US dollars, checked before each call (a number of calls with `--provider claude-code`). |
| `--json` | Print the comparison as JSON. |

Writes `<out>/local/` and `<out>/with-model/`, so both programmes are there to read.

## `doctor`

```bash
uv run mimem doctor
uv run mimem doctor --live
```

What AI is reachable from this machine, and the exact next thing to type for whatever is not.
Run it first, and run it when something stops working.

| | |
|---|---|
| `--live` | Send one tiny structured request to each configured provider. |
| `--model` | The model to use for `--live`. |

Without `--live` it reads configuration only and makes no network call, so it is free and
instant. With it, it proves the credentials work rather than merely existing. See [Using a
model](../ai/index.md).

## `serve`

```bash
uv sync --extra web          # once: the web app is an optional extra
uv run mimem serve
```

Runs the web app at <http://127.0.0.1:8000>: upload a document, watch the stages run, download
`audio.txt` for any text-to-speech app, play the programme, study its cards. See [Run the
app](../listening/app.md).

| | |
|---|---|
| `--host` | Address to listen on. Default `127.0.0.1` (this machine only; the app has no login). |
| `--port` | Default `8000`. |
| `--data` | Where programmes and review answers live. Default `$MIMEM_DATA`, else `./mimem-data`. |

Without the `web` extra it stops with the command that installs it; every other command still
works on a base install.

## `record`

```bash
uv run mimem record paper.pdf --out fixtures/paper --provider openai
```

Runs stage 6 against a live model once and keeps every answer as a fixture, so that

```bash
uv run mimem build paper.pdf --fixtures fixtures/paper
```

is free and identical for ever after.

| | |
|---|---|
| `--out` / `-o` | Where the fixtures go. Default `fixtures/`. |
| `--provider` | `anthropic`, `openai` or `local`. |
| `--model`, `--base-url` | As for `build`. |
| `--budget` | Hard cap in US dollars, checked before each call (a number of calls with `--provider claude-code`). |

**This is the one command that always bills**, which is why it is separate from `build` rather
than a flag on it.

## `recap`

```bash
uv run mimem recap out/paper --provider claude-code --speak piper
```

Writes two or three minutes about a programme you have already built, for when you have heard it: a
few questions with time to answer, then what else is worth keeping. A model writes it, and its
numbers and directions are checked against the paper, as for the [`brief`
profile](../listening/tuning.md). The result goes in `recap/` inside the programme. `--provider`,
`--model`, `--base-url`, `--budget`, `--speak`, `--voice` and `--format` work as for `build`.

## `quiz`

```bash
uv run mimem quiz out/paper --heard 1d
uv run mimem quiz out/paper --due
uv run mimem quiz --summary
```

Asks you a programme's cards in the terminal after you have listened: type your answer (or just
press Enter), see the reference answer, then grade yourself `r`ight, `p`artly or `w`rong (`s` skips
a card, `q` stops and keeps what you answered). This is layer 3 of the evaluation in the plan: over
many papers, it shows your own recall a day and a week after listening, by profile.

Every graded answer goes into a local SQLite file, `recall.sqlite` in `$MIMEM_WORKSPACE` (default
`~/mimem`), with the card, your answer, how long you took to answer, your grade, the profile the
programme was built with, and the time since you listened.

`--due` asks only the cards that are due for review, longest overdue first, then up to six you have
never answered. A card comes back a day after its first answer. Each right answer once it is due
makes the wait 2.5 times longer, a partly right one keeps it as it was, and a wrong one brings it
back to a day. Being right before a card is due does not make the wait longer.

It counts your answers on the app's Study page and to the assistant too, by reading their
`reviews.jsonl`, and changes neither log. It looks for that file beside `recall.sqlite` and says if
there is none. The Study page and the assistant count answers given here too, when
`recall.sqlite` is in the directory they keep their own log in. For the assistant it is by default;
for the app, pass `--db` with a file in that directory. The app in Docker keeps its log inside a
volume, where neither sees the other, until you [give it a folder on your
computer](../listening/app.md#share-answers-with-mimem-quiz).

| | |
|---|---|
| `--heard` | When you listened: `now`, an age such as `30m`, `3h`, `1d`, `2w`, or a date such as `2026-12-24T08:30` (local time). It is remembered, so a later quiz on the same paper does not need it again. Without it, and with no earlier listen recorded, the delay is logged as unknown, and the command says so. |
| `--count` / `-n` | Ask only the first N cards. With `--due`, at most N (default 10). |
| `--due` | Ask only the cards due for review now, then a few new ones. |
| `--reviews` | With `--due`: where the Study page's `reviews.jsonl` is, if not beside the recall log. |
| `--db` | Use another recall log file. |
| `--summary` | Show the share graded right by paper, profile and time since listening, and ask nothing. |

## `anki`

```bash
uv run mimem anki out/paper
```

Writes a programme's cards to `anki.txt` in the build directory, for reviewing them in
[Anki](https://apps.ankiweb.net) instead of with `mimem quiz` or the Study page. In Anki on your
computer (2.1.54 or later), choose **File > Import**, pick the file, and press **Import**.

Each card has the question and the paper's title on the front, and the answer as the paper wrote it
on the back. The cards go in a deck named after the paper, under `mimem`, with the tag `mimem`.

You can build a paper again, export it and import the file again. A question that is unchanged and
comes from the same sentence updates the card you have and keeps its review history. A changed one
arrives as a new card, and the old one stays until you delete it. The import replaces text and tags
you edited on these cards in Anki, but leaves them in whatever deck you moved them to.

The file asks for Anki's **Basic** note type, which has another name when Anki is not in English.
Anki then suggests a note type itself. Check in the import window that it is the plain one with a
front and a back (**Grunnleggende** in Norwegian).

Reviews in Anki stay in Anki: `mimem quiz` and the Study page do not see them. Cards that have no
answer, or the same id as an earlier card, are left out, and the command says how many.

| | |
|---|---|
| `--out` / `-o` | Write to another file. |
| `--deck` | Use another deck, with `::` before a subdeck: `--deck "Reading::Batteries"`. |

## `profiles`

```bash
uv run mimem profiles
```

Lists the available profiles with their headline settings, and which listener file is currently
loaded.

## `version`

```bash
uv run mimem version
```

Version, and the file formats this build can read.

## Environment

| Variable | |
|---|---|
| `MIMEM_LISTENER_FILE` | Default listener file, so you can stop passing `--listener`. |
| `MIMEM_CONCRETENESS_FILE` | Your copy of the Brysbaert norms. |
| `MIMEM_PROFILES_DIR` | Where to look for profiles. |
| `MIMEM_CACHE_DIR` | Where model answers are cached. Default `.mimem-cache`. |
| `ANTHROPIC_API_KEY` | Only read with `--llm --provider anthropic`. |
| `OPENAI_API_KEY` | Only read with `--llm --provider openai`, and by the `openai` speech engine. |
| `ELEVENLABS_API_KEY` | Read by `--engine elevenlabs`, and by `mimem serve`. |
| `CLAUDE_CODE_OAUTH_TOKEN` | Signs in Claude Code where `claude auth login` has not been run, such as in Docker. Read with `--llm --provider claude-code` and by `mimem serve`. |
| `MIMEM_WORKSPACE` | Where `mimem quiz` keeps `recall.sqlite`, and the assistant its programmes and reviews. Default `~/mimem`. |
| `MIMEM_DATA` | `mimem serve`: the data directory. Default `./mimem-data`. |
| `MIMEM_DOCKER_DATA` | Read by `compose.yaml` only: a folder on your computer for the app's data, instead of the `mimem-data` volume. See [Share answers with `mimem quiz`](../listening/app.md#share-answers-with-mimem-quiz). |
| `MIMEM_ENGINE` | `mimem serve`: the speech engine. Default `piper` if it is on PATH, else `silent`. |
| `MIMEM_PIPER_VOICE` | `mimem serve`: the Piper voice model (`.onnx`). |
| `MIMEM_ELEVENLABS_MODEL` | `mimem serve`: the ElevenLabs model. Default `eleven_flash_v2_5`. |
| `OPENALEX_API_KEY`, `SEMANTIC_SCHOLAR_API_KEY` | `mimem serve`: higher limits for **Find papers**. |
| `MIMEM_CONTACT_EMAIL` | `mimem serve`: lets **Find papers** ask Unpaywall, and is sent to OpenAlex. |
