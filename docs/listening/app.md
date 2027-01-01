---
icon: lucide/app-window
---

# Run the app

The app is mimem in a browser: upload a paper, download a script you can give to any
text-to-speech app, play the narrated programme in the page, and come back later to be quizzed on
it. It runs on your own machine, needs no API key, and uses Claude only through the Claude Code
CLI on your own subscription — and works without Claude too.

## With Docker

You need [Docker](https://docs.docker.com/get-started/get-docker/) (Docker Desktop on Windows and
macOS) and a copy of the repository. Then, from the repository folder:

```bash
docker compose up
```

The first run builds the image, which takes a few minutes and downloads about 650 MB (Python,
ffmpeg, Node, Claude Code, Piper and one English voice). Later starts take seconds. Open
<http://localhost:8000> when the log says `Uvicorn running`.

**Check it works:** <http://localhost:8000/health> answers `{"status":"ok",...}`, and the
**Settings** page shows Piper and ffmpeg as ready.

Stop it with ++ctrl+c++, or `docker compose down` if you started it with `docker compose up -d`.
Your programmes and review answers live in a Docker volume called `mimem-data`, so they survive
`docker compose down` and a rebuild. `docker compose down -v` deletes them. To let
[`mimem quiz`](../reference/cli.md#quiz) on the same computer count your answers too, keep them in
[a folder both can see](#share-answers-with-mimem-quiz) instead.

Speech works with no network once the image is built: the voice is inside it.

### Update the app

From the repository folder, in PowerShell or any other terminal ([uv](https://docs.astral.sh/uv/)
is needed for this):

```bash
git pull
uv run python tools/update_app.py
```

This is a preview, and changes nothing. It says what the app holds, what the update would do, and
which papers are worth building again. To go ahead:

```bash
uv run python tools/update_app.py --apply
```

It builds the new version while the old one runs, starts it, and checks that no paper or answer is
missing. **The first time, it also moves the app's data** out of the Docker volume into `mimem` in
your home folder, so that [`mimem quiz` counts your answers](#share-answers-with-mimem-quiz). It
copies, compares every file with the original, and never changes the volume. If the folder already
holds other mimem data, or anything else is in the way, it stops and says so.

**Papers to build again.** A finished paper does not change when the app does. The list gives each
paper's file, to upload again with the same choices. Builds that failed in the old version are
listed too, because the new one may manage them. The old copy stays in the Library. To take it
out, move its folder out of `programmes`: your answers are not in there.

### Turning on Claude in Docker

The container cannot see the Claude login on your computer, so it uses a subscription token
instead. This is not an API key and is not billed per token; it counts against your plan's usage.

1. On your own machine, with Claude Code installed and logged in, run `claude setup-token` and copy
   the token it prints.
2. In the app, open **Settings**, paste it under **Claude token** and choose **Save**.
3. Choose **Test** to check that it works. The upload page now offers "AI on".

No token means the app runs in local mode: every page works, the programme is built without
Claude's glosses and analogies, and the result page says which tasks were skipped.

**If Claude fails with `401 Invalid bearer token`:** some people have reported this with
`setup-token` tokens. The fallback is the `uv` route below, which uses your normal Claude login
on the host. The error message in the app tells the two cases apart.

### Using ElevenLabs voices

The app reads with Piper unless you choose another voice, and Piper is free and offline. To use
the voices on your [ElevenLabs](https://elevenlabs.io) account:

1. Create an API key there with **Text to Speech** and **Voices (read)** allowed.
2. In the app, open **Settings**, paste it under **ElevenLabs API key** and choose **Save**.
   The **Voice** list on the upload page now includes your voices.

Choosing one sends the script's text to ElevenLabs and spends credits. An hour of audio is about
55,000 characters. A build that fails its lint check is never sent.

### Where keys are kept

A key you save in **Settings** takes effect at once and stays after a restart or a rebuild. It is
in `keys.json` in the data directory (in Docker the `mimem-data` volume, or [your own
folder](#share-answers-with-mimem-quiz)), as plain text that only the app's own account can read on
Linux and macOS. In a Windows folder, the file has the folder's usual permissions. The page shows only a key's last four characters. The contact email
for **Find papers** is kept in the same file and shown in full, since it is not a secret.

You can also set `CLAUDE_CODE_OAUTH_TOKEN`, `ELEVENLABS_API_KEY` and the **Find papers**
settings below in a `.env` file: copy
`.env.example` to `.env`, fill it in, and run `docker compose up -d`. If a key is in both places,
the app uses the one from **Settings**. Commands you run yourself, such as `mimem build`, read only
the environment and `.env`.

### Share answers with `mimem quiz`

The app keeps your answers in `reviews.jsonl`, and [`mimem quiz`](../reference/cli.md#quiz) keeps
its own in `recall.sqlite`. Each reads the other's file to decide what is due, if both files are in
one folder. In a Docker volume the app's file is out of the quiz's reach, so give the app a folder
on your computer. The one to use is `mimem` in your home folder, where the quiz already looks.

**If the app has no programmes yet**, create that folder, add this line to the `.env` file beside
`compose.yaml` (copy `.env.example` if there is none) with your own user name, and run
`docker compose up -d`:

```bash
MIMEM_DOCKER_DATA=C:/Users/you/mimem
```

**If it has**, move them first. [`tools/update_app.py`](#update-the-app) does it for you, with a
check after each step.

**To move them by hand**, follow the steps below. They copy, so the volume keeps everything as it was.
They are for Windows PowerShell, in the repository folder. On macOS and Linux, use `ls` for
`Get-ChildItem` and `mkdir -p` for `New-Item`, and the same `docker` commands.

1. Look at what the folder holds now. "Cannot find path" is fine: there is no such folder yet.

    ```powershell
    Get-ChildItem "$HOME\mimem"
    ```

    If it lists `reviews.jsonl` or `programmes`, the [assistant](assistant.md) keeps its data
    there, and copying over it could overwrite its answers. Use another folder, such as
    `mimem-app`, in every step below, and see [Another folder](#another-folder).

2. Wait for any build to finish, then stop the app and copy its data out.

    ```powershell
    docker compose stop
    New-Item -ItemType Directory -Force "$HOME\mimem"
    docker compose cp mimem:/data/. "$HOME\mimem"
    ```

3. Check that the copy is there: `programmes` has a folder for each paper, and `reviews.jsonl`
   is present if you have answered anything on the Study page.

    ```powershell
    Get-ChildItem "$HOME\mimem", "$HOME\mimem\programmes"
    ```

4. Add the `MIMEM_DOCKER_DATA` line above to `.env`, and start the app.

    ```powershell
    docker compose up -d --build
    ```

**Check it works:** the Library lists your papers, and the Study page shows as many answers as
before. Then quiz yourself on one of the folders step 3 listed. The quiz says how many Study page
answers it counted, and the Study page then says how many answers came from `mimem quiz`.

```powershell
uv run mimem quiz "$HOME\mimem\programmes\the-paper" --due
```

**To go back**, remove the line from `.env` and run `docker compose up -d`. The app uses the volume
again, as it was when you copied it: answers given since then stay in the folder. Keep the volume
until you are sure. `docker volume prune -a` deletes it, and so does `docker compose down -v` once
the line is gone.

Good to know:

- An empty app after this usually means a mistyped path: Docker creates a missing folder without
  asking. Nothing is lost. Correct the line and run `docker compose up -d` again.
- Keys saved in **Settings** move too, so `keys.json` is then in that folder as plain text.
- Use a folder on this computer's own disk, not one that OneDrive or a network drive syncs.
- Run the quiz on your computer, not in the container, and don't run `mimem serve` on the folder
  while the Docker app uses it. File locks do not reliably work between Windows and a container,
  so it matters that only the quiz writes its file. The app only reads it. If it cannot, the Study
  page says so and goes on with its own answers.
- On Linux, the folder must be writable by user id 1000, which the app runs as.

#### Another folder

`mimem quiz` looks in `~/mimem` unless `MIMEM_WORKSPACE` says otherwise, so with another folder
`.env` needs two lines:

```bash
MIMEM_DOCKER_DATA=C:/Users/you/mimem-app
MIMEM_WORKSPACE=C:/Users/you/mimem-app
```

If you have used `mimem quiz` before, copy its answers along before you quiz again:

```powershell
Copy-Item "$HOME\mimem\recall.sqlite" "$HOME\mimem-app"
```

The quiz reads `.env` when you run it from the repository folder. The assistant keeps its own
answers in `~/mimem`, and they are not counted in the app.

### Commands in the container

Every `mimem` command also runs in the container, for example:

```bash
docker compose run --rm mimem mimem doctor
docker compose run --rm mimem mimem profiles
```

### Behind a company proxy

If the build fails with certificate errors, your network inspects TLS with its own certificate.
Ask IT for the certificate file and build with it (it is used during the build only):

```bash
docker build --secret id=ca,src=/path/to/company-ca.crt -t mimem:local .
docker compose up --no-build
```

## With `uv`

You need the repository and [uv](https://docs.astral.sh/uv/) ([getting it running](install.md)
covers both). Then, from the repository folder:

```bash
uv sync --extra web --extra epub
uv run mimem serve
```

Open <http://127.0.0.1:8000>. Stop the app with ++ctrl+c++.

**Check it works:** <http://127.0.0.1:8000/health> answers `{"status":"ok",...}`.

Your programmes and review answers are kept in `./mimem-data` (or wherever `MIMEM_DATA` points),
so they are still there after you stop and restart the app.

| Setting | What it does | Default |
| --- | --- | --- |
| `--port` | Port to listen on | `8000` |
| `--host` | Address to listen on. Keep `127.0.0.1` unless you know why: the app has no login, and anyone who can reach it can use your Claude plan. | `127.0.0.1` |
| `--data` or `MIMEM_DATA` | Where programmes and review answers live | `./mimem-data` |
| `MIMEM_ENGINE` | Speech engine: `piper`, or `silent` for correctly timed silence | `piper` if installed, else `silent` |
| `MIMEM_PIPER_VOICE` | Path to a Piper voice (`.onnx`). Other voices in the same folder are offered on the upload page too. | none |
| `ELEVENLABS_API_KEY` | Offers the voices on your ElevenLabs account. You can save it in **Settings** instead. | none |
| `MIMEM_ELEVENLABS_MODEL` | The ElevenLabs model that reads | `eleven_flash_v2_5` |
| `MIMEM_CONTACT_EMAIL` | Lets **Find papers** ask Unpaywall for free copies, and is sent to OpenAlex as its polite-pool `mailto`. Never sent unless you set it. You can save it in **Settings** instead. | none |
| `OPENALEX_API_KEY`, `SEMANTIC_SCHOLAR_API_KEY` | Higher limits for **Find papers**. OpenAlex allows only a small daily amount without a key. You can save both in **Settings** instead. | none |

For example, on macOS or Linux:

```bash
MIMEM_PIPER_VOICE=~/voices/en_US-lessac-medium.onnx uv run mimem serve --port 8080
```

On Windows PowerShell:

```powershell
$env:MIMEM_PIPER_VOICE = "C:\voices\en_US-lessac-medium.onnx"; uv run mimem serve
```

**AI uses your Claude login.** If `claude` is installed and logged in on this machine
([set it up](../ai/claude-code.md)), the upload page offers "AI on". If not, it says why and what
to type. You never need an API key; the app removes `ANTHROPIC_API_KEY` from Claude's environment
so a key cannot be billed by accident.

## A tour of the pages

**Upload** (`/`). Choose a PDF, EPUB, Markdown or text file of up to 50 MB. Anything else is
refused with the reason. Pick a profile (`brief`, `skim`, `study` or `drill` — [what they
change](tuning.md)), say how familiar the field is and which terms you already know, and choose
AI on or off. "AI on" is greyed out, with the reason and the fix, when Claude is not available.
With AI on, "Most Claude calls" caps how much of your plan one build may use. **Describe
the figures aloud** is experimental and off by default: Claude looks at each figure in a PDF and
says what it shows. It can misread a plot, so the result page puts its words beside the picture for
you to check, and no question card is ever taken from them. **Voice** chooses
who reads the programme: Piper, or a voice from your ElevenLabs account.

**Job** (`/jobs/…`). Builds run one at a time. The page lists the nine stages — ingest, clean,
triage, concepts, verbalize, elaborate, plan, render, lint — and ticks each one as it finishes,
then *speak* for the audio. *Speak* is often the longest step, so it counts the lines as they are
read. *Elaborate* shows as *skipped* when AI is off. When the build ends, the page says **Ready to
play**, with a button that opens the result. If it failed, the reason is shown here.

**Result** (`/programmes/…`):

- **Listen**: the programme in an audio player, with a chapter list. Selecting a chapter jumps
  the player to it.
- **Figures**: every figure cut from a PDF, with its caption and page. While the programme plays,
  the figure it has reached also appears under the player, and the link by a figure jumps the
  player to it. A programme that doesn't mention a figure aloud (`skim` mentions none) shows it at
  the nearest passage instead, and the link says so.
- **Recap**: **Make a recap** asks Claude for two or three minutes to come back to once you have
  heard the paper: a few questions with time to answer, then what else to keep. It is separate
  audio in the programme's voice, and the zip includes it.
- **Download**: `audio.txt` is the one to give an outside text-to-speech app (plain paragraphs,
  no markup, no digits). `audio.md` is mimem's own script, `study.md` the written companion,
  `cards.json` the questions, the MP3, and a zip of everything, with the figures. [What each file
  is](../reference/artefacts.md).
- **Lint**: the number of errors and warnings. A build with errors is marked *failed* and not
  synthesised; warnings are normal and mean "this sentence is long".
- **What was cut, and why**: anything the time budget removed, and the triage report of what was
  left out of the source, with the rule for each.
- **AI was off**: when the build ran without Claude, a banner says so, why, how to turn it on,
  and which tasks a model would have done.
- **Inspect ingestion**: open it to see what mimem actually read — the outline, block counts and
  any warnings. If a section is missing from the programme, look here first.
- **The script**: every line of the narration. Select a line to see which design rules produced
  it and the source sentence behind it.

**Find papers** (`/search`). Search OpenAlex, Semantic Scholar and arXiv for a title, topic,
author or DOI. Each result shows its authors, year, venue, citation count (arXiv does not count
citations, and says so) and abstract. The same paper found in two indexes is shown once. If an
index does not answer, a banner names it, so a short list never looks complete when it is not.

A paper with a legal open-access PDF has **Build this**, which fetches that PDF and starts a build
with the upload page's defaults (study profile, AI off, the default voice). For other choices,
open the free PDF, save it and upload it. A paper with no free copy gets a link to the publisher:
if you have access there, save the PDF and upload it. mimem fetches only the links the indexes
list as open access, never a publisher page, and refuses a link that gives a web page instead of a
PDF rather than looking for a download button on it. With a contact email set (in **Settings**, or
as `MIMEM_CONTACT_EMAIL`), a paywalled
paper also gets **Ask Unpaywall for a free copy**, which finds legal copies the indexes missed,
such as an author's repository version.

Your search words go to the indexes you tick. No email, account or key is sent unless you set one.

**Library** (`/library`). Every programme in the data directory, newest first, with its status,
length and lint result.

**Study** (`/study`). One question at a time from all your programmes: due cards first, then
new ones, at most six new cards a day (cards first answered in `mimem quiz` count). Answer in your head, reveal the answer, then say whether you had it. A right answer
pushes the card further out; a wrong one brings it back tomorrow. The top of the page shows your
totals, accuracy and what is due today. Answers are kept in `reviews.jsonl` in the data
directory, in the same format as the [assistant](assistant.md)'s log. The terminal command
[`mimem quiz`](../reference/cli.md#quiz) keeps its own log. Answers there count here too when
that log is in the data directory. In Docker, that takes [one setting](#share-answers-with-mimem-quiz);
without Docker, pass `--db`.

**Settings** (`/settings`). The same checks as `mimem doctor`: Claude, Piper and ffmpeg, each with
the exact fix if it is missing, plus the engine, voice and data directory in use. Under **Keys** you
can save or remove the Claude token, the ElevenLabs key, and the **Find papers** keys and contact
email ([where they are kept](#where-keys-are-kept)).

## Troubleshooting

**"AI on" is greyed out.** The reason is printed under it. The usual ones:

| Reason | Fix |
| --- | --- |
| the `claude` command is not on PATH | `npm install -g @anthropic-ai/claude-code`, then restart the app |
| installed, but not logged in | `claude auth login`, then reload the page (the status is re-checked every 30 seconds) |

Builds still work with AI off: you get the complete programme without the explanations and
analogies Claude would add, and the result page says which tasks were skipped. If Claude refuses
or is unreachable part way through a build with AI on (a usage limit, an expired login), the
affected tasks fall back to the local versions and the result page lists each one from the
manifest. Reaching the "Most Claude calls" cap stops the build instead, as `--budget` does on the
command line; the job page says so, and you can upload again with a higher cap or AI off. [More
on Claude problems](../ai/claude-code.md#when-it-fails).

**The audio is silent.** The engine is `silent`, which happens when Piper is not installed. The
programme still has its true length and chapters, so the player works — there is just no voice.
Install [Piper](https://github.com/rhasspy/piper), download a voice (an `.onnx` file and its
`.json`), and restart with `MIMEM_PIPER_VOICE` pointing at the `.onnx` file. The Settings page
shows whether Piper and the voice file were found.

**"piper failed" on the result page.** Usually the voice file is missing or wrong. Check
`MIMEM_PIPER_VOICE` on the Settings page. The scripts and downloads are fine either way; only the
audio is missing.

**My ElevenLabs voices are not in the list.** The reason is printed under the list. The usual
ones are that no key is set, or that the key lacks the **Voices (read)** permission. Restart the
app after changing `.env`.

**There is a WAV but no MP3.** ffmpeg is not installed. The player uses the WAV instead. Install
ffmpeg for files a quarter of the size.

**A build says "the server stopped while this build was running".** The app was stopped during a
build. Builds cannot resume half way; upload the file again.

**"was refused".** Only `.pdf`, `.epub`, `.md`, `.markdown` and `.txt` files up to 50 MB are
accepted. EPUB also needs `--extra epub` in the `uv sync` command above.

**"the web app needs the `web` extra".** Run `uv sync --extra web` and try again.

## Papers from other fields

mimem's handling of numbers, units and symbols was tuned on a few fields, so a paper from
somewhere else (genomics, astrophysics, economics, law) can come out with notation spoken
wrongly: “Gb” read as “gigabar”, “10^{12}” as “ten twelve”, a “⊙” left in the audio.

After every build the result page has a section **Paper from an unfamiliar field?** with a
one-line verdict (“Looks fine” or “N likely problems”) and the main findings. Download
`field-report.md` from there and give it to a developer, or paste its last section, “Brief for a
coding agent”, into a coding agent such as Claude Code opened in the mimem repository. The report
quotes sentences from your paper, so read it before sharing it publicly.

From the command line: `uv run mimem field-report <build-dir>`. For developers:
[Supporting a new field](../building/new-fields.md).
