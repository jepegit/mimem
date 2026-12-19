---
icon: lucide/folder-search
---

# Improving mimem from a folder of papers

A [field report](new-fields.md) says where *one* paper was spoken wrongly. The corpus run says
what to fix *next*: it builds every paper in a folder, runs the field report on each, and merges
the findings into one list, ranked by how many papers each one hits. The same symbol mis-spoken
in six papers from three fields outranks a one-off.

The loop is:

1. Put papers in a folder.
2. `uv run mimem corpus` builds them all and writes a ranked report.
3. Fix the top findings, one pull request each, test first.
4. Run it again. The report says which findings are gone, which persist and which are new.

## The folder

Papers go in `local/corpus/` in the repository clone, subfolders allowed (`local/corpus/genomics/`,
`local/corpus/astro/`). Runs are written to `local/corpus-runs/`. Everything under `local/` is in
`.gitignore`: the papers are copyrighted, and the reports quote them. Neither belongs in the
repository, an issue or a pull request.

PDF, EPUB, Markdown and text files are read. Anything else is ignored.

## Run it

```bash
uv run mimem corpus                     # local/corpus -> local/corpus-runs
uv run mimem corpus ~/papers --out ~/papers-runs --top 5
```

Each paper is rebuilt every time, in local mode (stage 6 off, no model calls, no cost). A local
build takes seconds; reusing an old build would hide exactly what a run exists to show, that a
fix made a finding go away.

It writes:

| File | What it is |
|---|---|
| `corpus-report.md` | The ranked findings, a table of papers, details with examples, and a brief for the fixing step. |
| `corpus-report.json` | The same data, for tools. |
| `history/<time>.json` | One copy per run. The next run compares against the newest. |
| `builds/<paper>-<hash>/` | Each paper's full build, with its own `field-report.md`. |

## Read it

Findings are merged by **category** (`unit-powers`, `symbols`, `lint:TTS-01`, ...), so the same
gap in two papers is one row. The rank is the number of papers it appears in, with a
*likely-problem* weighted 2.5 times a *worth-a-look*. Papers that fail to build are always first:
nothing else in the report covers them.

**Since last run** is *new* or *persisting*. Findings the previous run had and this one does not
are listed under **Gone since the last run**, but only if the papers that had them were built
again: taking a paper out of the folder is not a fix.

The report stays deliberately narrow. Findings that are about the build in general rather than
the field (a long segment, beats cut to fit the time budget) are in the table but left out of the
brief.

## Fix the top findings

The end of `corpus-report.md` is a brief for a coding agent, or for you. The rules in it matter
more than usual here:

- **Tests from invented sentences, never quotes.** Write a short sentence that shows the same
  notation (`H₀ = 70 km s⁻¹ Mpc⁻¹` is notation, not prose) and assert how a listener from that
  field expects it spoken. The paper's own sentences stay on your machine.
- **Fix the stage, not the paper.** The verbalizers, the unit lexicon or the triage rules, as
  [the module table](new-fields.md#which-module-handles-what) says. No model calls, no special
  case keyed on a title.
- **One finding per pull request.** Put the before and after counts from the two corpus runs in
  the description, without quotes.
- **Do not break the fields that already work.** `uv run mimem eval` must not regress.

## Running it from the project assistant

When the papers are on another machine (for example a Windows PC running mimem in Docker), the
assistant can do the loop on request: it copies the papers from that machine's `local/corpus/`,
runs `mimem corpus` in a clone of the repository, opens a pull request per top finding, and
copies `history/` back so the next run can compare. Nothing runs on a schedule; the run happens
when someone asks for it.
