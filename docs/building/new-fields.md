---
icon: lucide/microscope
---

# Supporting a new field

The deterministic stages were tuned on a few fields: battery electrochemistry first, then
materials science and some medicine. A paper from somewhere else (genomics, astrophysics,
economics, law) usually builds without errors and still comes out spoken wrongly in places:
`Gb` read as "gigabar", `10^-8` as "ten minus eight", `H₀` as "henries to the power zero".
Someone who is not from the field cannot hear the mistake.

The fix is **not** to have a model write rules or schemas while the build runs. Numbers and
notation are code on purpose, so that they can be tested (see [AGENTS.md][agents]); stage 6 is
the only model stage. The fix is a small, tested change to the deterministic stage that got it
wrong. The **field report** turns a build into a list of those changes.

## Get a field report

```bash
uv run mimem build paper.pdf --out out/paper
uv run mimem field-report out/paper
```

This writes `out/paper/field-report.md` (for people) and `field-report.json` (the same data,
for the web app's result page and for comparing runs). The web app writes both after every build
and offers the Markdown under **Paper from an unfamiliar field?**. The code is in
`src/mimem/fieldreport.py`; the public entry point is `field_report(out_dir) -> FieldReport`.

The report quotes sentences from the paper. Check it before you share it publicly or paste it
into an issue.

## Read it

The top line is either **Looks fine** or **N likely problems**. Each finding has:

- a **severity**. *likely-problem* means there is evidence that something *was* spoken wrongly
  (a symbol left in the audio, a lint error). *worth-a-look* means a person from the field
  should check it (a unit reading that is right in physics but maybe not here).
- a **count**, which is the number of distinct sentences affected.
- up to five **examples**. Each one gives the sentence, what exactly is wrong (often with the
  current reading, such as `10^-8 → "ten minus eight"`), and the **beat** and **source block** it
  came from. `uv run mimem explain out/paper --beat <beat id>` shows the beat, the rules that
  made it and the source sentence behind it.
- **Handled in**: the module to change.

Anything the report could not check, such as lint when `study.md` is missing, is listed under
**Not checked**. It is never reported as zero findings.

The Markdown ends with **Brief for a coding agent**, a block you can paste into an agent opened
in this repository. It contains the steps below and every field-specific example inline.

## Which module handles what

| Category in the report | What it means | Change | Design rule |
| --- | --- | --- | --- |
| `symbols` | a character such as ⊙, λ or ∝ reached the audio unchanged | `GREEK`, `OPERATORS` or `DROP_CHARS` in `src/mimem/verbalize/symbols.py` | SYM-01, TTS-01 |
| `latex` | TeX markup was spoken: "frac", a backslash command | `src/mimem/verbalize/symbols.py` (`SUB_SUPER_RE`, `verbalize_indices`) or a new pass in `src/mimem/verbalize/__init__.py` | TTS-01 |
| `exponents` | `10^-8`, `σ^2` or `10⁻⁸` lost "to the power" | the scientific pass in `src/mimem/verbalize/numbers.py` | NUM-01, NUM-02 |
| `unit-powers` | `km s⁻¹ Mpc⁻¹` came out as "kilometres per second Mpc minus one" | `BASE_UNITS` in `src/mimem/verbalize/units.py`, or `_spaced_units` in `numbers.py` | NUM-03 |
| `unknown-units` | a number is followed by a unit the lexicon does not know (`nM`, `bp`) | `BASE_UNITS` or `COMPOUND_UNITS` in `src/mimem/verbalize/units.py` | NUM-03 |
| `unit-readings` | a symbol was expanded to a unit that may be wrong for this field (`kb` → "kilobar") | `src/mimem/verbalize/units.py`; a reading that differs between fields belongs in the listener lexicon | NUM-03, SYM-03 |
| `designations` | a name with digits is read character by character (`p53` → "p five three") | the designation pass in `src/mimem/verbalize/numbers.py`; one paper's names go in the listener lexicon | SYM-03 |
| `citations` | "et al", "doi" or a bracket survived | `src/mimem/verbalize/citations.py` | CIT-01 |
| `placeholders` | "There is an equation here. It is in the written notes." | `src/mimem/verbalize/__init__.py`, `src/mimem/triage/rules.py`; figures and tables are described by stage 6 when AI is on | MTH-04, COH-04 |
| `lint:<RULE>` | a lint rule fired | the module listed with it; the fix goes in the stage that produced the text, not in the rule | the rule's own ID |
| `retention`, `dominant-drop` | triage kept little of the paper, or one drop reason removed a lot | `src/mimem/triage/rules.py`; read `drop-report.md` first | COH-01, COH-05 |
| `structure`, `section-titles` | no headings were recognised, or a "heading" is a paragraph | `src/mimem/clean/headings.py`, `src/mimem/clean/sections.py` | STR-04 |
| `degraded` | stage 6 tasks fell back (AI on only) | usually not a field problem; see [Using a model](../ai/index.md) | GRD-02 |

For a reading that is right in one field and wrong in another (is `kb` kilobases or kilobar?),
do not change the default for everybody. Put it in the listener's lexicon
(`listener.example.yaml`, rule SYM-03), which wins over every default. Change the default only
when it is wrong everywhere, as `M_⊙` is.

## The loop: test first

For each example in the report:

1. **Write a failing test from the example sentence.** For a verbalizer this is one assertion in
   `tests/unit/test_verbalize.py`. For a lint finding it is a fixture pair, as in
   [Adding a lint rule](extending.md#a-new-lint-rule). Use the field's real sentence, shortened.
2. **Fix the deterministic stage** named under *Handled in*. Put the design rule ID in a comment
   next to the change, and say what broke, not what the code does. If no rule covers it, say so
   rather than inventing an ID.
3. **Leave thresholds and guards alone** unless you have read the comment above them. Most of
   them exist because a real paper broke. Your fix must not undo another field's reading, and
   the existing tests are how you find out.
4. **Run the four commands**:

   ```bash
   uv run pytest && uv run ruff check . && uv run ruff format --check . && uv run mypy
   ```

5. **Rebuild and run the report again.** The examples you fixed should be gone.

## A worked example

`tests/fixtures/fields/unfamiliar-field-paper.md` is a short made-up paper written in genomics
and astrophysics notation. (It is outside `tests/fixtures/docs/`, which is the evaluation corpus
and must build with no lint errors; this one is meant to fail.) Its report starts like this:

```text
6 likely problems (3 things worth a look).
  [likely-problem] Units with exponents read as letters (5)
  [likely-problem] Exponents written in plain text (4)
  [likely-problem] Units the lexicon does not know (3)
  [likely-problem] Symbols left in the spoken text (2)
  [likely-problem] Lint TTS-01 (errors) (2)
```

Take the second finding. Its first example is:

> **10^-8 → "ten minus eight"**: "We report a non-coding variant upstream of BRCA1 that is
> associated with early-onset disease (p < 10^-8) in a cohort of 41 233 carriers."

**Why it happens.** The scientific-notation pass in `numbers.py` matches `2.5 × 10^-3`, a
mantissa followed by `× 10`. A bare `10^-8` has no mantissa, so the plain number pass reads
"ten". Then the symbol sweep drops `^` as a character with no spoken form (`DROP_CHARS` in
`symbols.py`), and "-8" is read as a second number, "minus eight". A listener hears a different
quantity.

**The test, written first:**

```python
def test_a_bare_power_of_ten_keeps_its_exponent(profile: Profile) -> None:
    """NUM-01: genomics writes p-values as 10^-8, with no mantissa, and the value must survive."""
    spoken = verbalize_text("significant at p < 10^-8 in the cohort", profile)
    assert "ten to the power minus eight" in spoken
```

Today it fails, because `verbalize_text` returns "significant at p less than ten minus eight in
the cohort".

**The fix** is a new pass in `NumberVerbalizer`, placed before `plain`, that matches `10` followed
by a caret or superscript exponent and reuses `_scientific_words` for the spoken form. A comment
above it records the genomics p-value that needed it. Then rerun the four commands, rebuild, and
check that the example has gone from `field-report.md`. The `σ^2` example in the same finding
needs a different fix, a caret after a letter in `symbols.py`. That makes it a second test and a
second change.

## Why the report is built this way

- **Evidence, not guesses.** Every finding quotes the sentence it came from and points at the
  beat or block. A finding nobody can find again cannot be turned into a test.
- **Few false positives.** Each detector has a negative test on prose from the fields it was
  tuned on (`tests/unit/test_fieldreport.py`). Long sentences and long segments are left out of
  the coding-agent brief, because they are about the build in general, not the field.
- **No network and no model.** The report reads files that are already on disk. It never opens
  an issue or sends the paper anywhere. What happens to the report is up to you.

To add a detector, write a `find_*` function in `src/mimem/fieldreport.py` that takes
`Passage`s and returns a `Finding` or `None`. Give it a positive and a negative test, and call it
from `field_report`. If it reports evidence that something was spoken wrongly, make it
*likely-problem*; if it only reports something to check, make it *worth-a-look*.

To find out which gaps hit the most papers, run the field report over a whole folder at once:
see [Improving mimem from a folder of papers](corpus.md).

[agents]: https://github.com/jepegit/mimem/blob/main/AGENTS.md
