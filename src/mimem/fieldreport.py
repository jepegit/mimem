"""The field report: where a paper from an unfamiliar field defeated the deterministic stages.

The verbalizers, the unit lexicon and the triage rules were tuned on a handful of fields --
battery electrochemistry first, then materials and a little medicine. A genomics paper brings
gene names with digits in them, an astrophysics paper brings ``M_⊙`` and ``km s⁻¹ Mpc⁻¹``, an
economics paper brings pages of equations. None of that fails the build. It just comes out
spoken wrongly -- ``Gb`` as "gigabar", ``10^{12}`` as "ten twelve", ``H₀`` as "henries to the
power zero" -- and a listener who does not know the field cannot tell.

Generating code or schemas on the fly with a model would be the wrong fix: numbers and notation
are deterministic on purpose, and stage 6 is the only model stage. So this module does the other
half: it reads a finished build, collects concrete evidence of each gap with the sentence it came
from, and writes it up as a work order a developer (or their coding agent) can act on test-first.
See ``docs/building/new-fields.md``.

**False positives are the cost to watch.** A report that cries wolf on every paper teaches
people to stop reading it. Each detector is narrow, has a negative test beside its positive one,
and reports counts plus a few examples rather than every match. Severity is split accordingly:
``likely-problem`` is reserved for evidence that something *was* spoken wrongly; ``worth-a-look``
is for things a person from the field should glance at.

**None means unverified.** If lint could not run, the report says so under "Not checked" rather
than reporting zero lint findings.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Final, Literal

from mimem.config import Profile, Settings, load_profile
from mimem.ir import NON_CONTENT_ROLES, BlockKind, BlockRole, Document, Script
from mimem.lint import (
    DEFAULT_RULES,
    LintReport,
    Severity,
    Violation,
    artefact_rules,
    lint_directory,
    script_rules,
)
from mimem.pipeline import words_retained_pct
from mimem.triage import dropped, retained
from mimem.verbalize import normalize, spoken_formula, spoken_unit, verbalize_text
from mimem.verbalize.formulas import element_groups
from mimem.verbalize.units import PREFIXES, UNIT_TOKEN

REPORT_MD = "field-report.md"
REPORT_JSON = "field-report.json"

LIKELY: Final = "likely-problem"
LOOK: Final = "worth-a-look"
SeverityName = Literal["likely-problem", "worth-a-look"]

#: Examples kept per finding. Enough to write tests from, few enough to read.
MAX_EXAMPLES = 5
#: Characters of a quoted sentence. A whole paragraph is not an example.
MAX_QUOTE = 300

NEW_FIELDS_DOC = "docs/building/new-fields.md"
EXTENDING_DOC = "docs/building/extending.md"
#: The table in the new-fields page that maps each category to its module and design rule.
MODULE_TABLE = f"{NEW_FIELDS_DOC}#which-module-handles-what"

PRIVACY_NOTE = "This report quotes sentences from the paper. Check it before sharing it publicly."


# -- the data --------------------------------------------------------------------------------


@dataclass
class Example:
    """One piece of evidence, located well enough for ``mimem explain`` to find it."""

    text: str
    #: What exactly is wrong in ``text``: a token and how it is read, or a character's name.
    detail: str = ""
    #: The beat that speaks it (``mimem explain <dir> --beat <id>``), when one does.
    beat_id: str | None = None
    #: The source block in ``doc.ir.json``, when the evidence came from the source.
    block_id: str | None = None


@dataclass
class Finding:
    category: str
    title: str
    severity: SeverityName
    count: int
    explanation: str
    examples: list[Example] = field(default_factory=list)
    #: Where the behaviour lives, relative to the repository root.
    code: list[str] = field(default_factory=list)
    #: The page that explains how to extend it.
    docs: str = NEW_FIELDS_DOC
    #: False for findings that are about the build generally (a long segment) rather than
    #: about the field. Those stay in the report but are left out of the coding-agent brief.
    field_specific: bool = True


@dataclass
class FieldReport:
    title: str
    source: str
    findings: list[Finding] = field(default_factory=list)
    words_retained_pct: int | None = None
    headings: int = 0
    sections: int = 0
    figures: int = 0
    tables: int = 0
    equations: int = 0
    lint_errors: int | None = None
    lint_warnings: int | None = None
    lint_summary: str | None = None
    #: The stage 6 provider recorded in the manifest, or ``None`` when AI was off.
    ai: str | None = None
    #: What this report could not check, and why. Shown, never dropped.
    not_checked: list[str] = field(default_factory=list)

    @property
    def likely(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == LIKELY]

    @property
    def look(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == LOOK]

    def summary(self) -> str:
        """One line: "Looks fine" or "N likely problems", and what was not checked."""
        n, m = len(self.likely), len(self.look)
        looks = f"{m} thing{'s' if m != 1 else ''} worth a look"
        if n == 0:
            line = f"Looks fine: no likely problems found ({looks})."
        else:
            line = f"{n} likely problem{'s' if n != 1 else ''} ({looks})."
        if self.not_checked:
            line += " Not checked: " + "; ".join(self.not_checked) + "."
        return line

    def top(self, n: int = 5) -> list[Finding]:
        """The findings to show first: likely problems, then the rest, biggest first."""
        return sorted(self.findings, key=lambda f: (f.severity != LIKELY, -f.count))[:n]

    # -- persistence ---------------------------------------------------------------------

    def to_json(self) -> str:
        payload = asdict(self)
        payload["summary"] = self.summary()
        return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"

    @classmethod
    def from_json(cls, data: str | bytes) -> FieldReport:
        raw: dict[str, Any] = json.loads(data)
        raw.pop("summary", None)
        findings = [
            Finding(**{**f, "examples": [Example(**e) for e in f.get("examples", [])]})
            for f in raw.pop("findings", [])
        ]
        return cls(**raw, findings=findings)

    def to_markdown(self) -> str:
        return _markdown(self)


# -- what the detectors read -----------------------------------------------------------------


@dataclass(frozen=True)
class Passage:
    """A sentence, and where it came from."""

    text: str
    beat_id: str | None = None
    block_id: str | None = None


_SENTENCE_END = re.compile(r"(?<=[.?!])\s+(?=[A-Z0-9\"'“(])")


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_END.split(text) if s.strip()]


def spoken_passages(script: Script) -> list[Passage]:
    """Every distinct spoken sentence, with its beat and the first source block behind it.

    De-duplicated on the text: a section's answer beat repeats a sentence from its exposition,
    and the review repeats the answer, so one unhandled symbol would otherwise count three times.
    """
    seen: set[str] = set()
    out: list[Passage] = []
    for beat in script.beats():
        block = beat.spans[0].block_id if beat.spans else None
        for sentence in _sentences(beat.text):
            if sentence in seen:
                continue
            seen.add(sentence)
            out.append(Passage(sentence, beat.id, block))
    return out


#: Block kinds whose text is read out as prose. Tables, figures and equations are replaced by a
#: placeholder (or a stage 6 description) and never read character by character.
_PROSE_KINDS = frozenset(
    {BlockKind.PARAGRAPH, BlockKind.LIST_ITEM, BlockKind.HEADING, BlockKind.UNKNOWN}
)


def source_passages(doc: Document, script: Script | None = None) -> list[Passage]:
    """Every retained prose sentence of the source, with the first beat that speaks its block."""
    speaker: dict[str, str] = {}
    if script is not None:
        for beat in script.beats():
            for span in beat.spans:
                speaker.setdefault(span.block_id, beat.id)
    out: list[Passage] = []
    for block in retained(doc):
        if block.kind not in _PROSE_KINDS:
            continue
        texts = block.sentence_texts() or [block.text]
        for text in texts:
            if text.strip():
                out.append(Passage(" ".join(text.split()), speaker.get(block.id), block.id))
    return out


def _quote(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= MAX_QUOTE else text[: MAX_QUOTE - 1] + "…"


def _collect(
    hits: Iterable[tuple[Passage, str]],
) -> tuple[int, list[Example], Counter[str]]:
    """Count hits by sentence, keep a few examples, preferring ones that show a new detail."""
    hits = list(hits)
    examples: list[Example] = []
    details: Counter[str] = Counter(detail for _, detail in hits)
    shown: set[str] = set()
    for passage, detail in hits:
        if len(examples) >= MAX_EXAMPLES:
            break
        if detail in shown:
            continue
        shown.add(detail)
        examples.append(Example(_quote(passage.text), detail, passage.beat_id, passage.block_id))
    sentences = {p.text for p, _ in hits}
    return len(sentences), examples, details


def _speak(fragment: str, profile: Profile | None) -> str:
    """How the deterministic verbalizer reads a fragment on its own, for an example's detail."""
    return verbalize_text(fragment, profile or Profile(name="field-report")).strip()


# -- detectors over the spoken text ----------------------------------------------------------

#: Typographic characters that a TTS engine says correctly or ignores. Accented Latin letters
#: are allowed separately, by decomposition, so that "Schrödinger" is not a finding.
_SPEAKABLE_PUNCTUATION = frozenset("‘’“”–—…\u00a0\u2009\u202f")


def _unspeakable(char: str) -> bool:
    if ord(char) < 128 or char in _SPEAKABLE_PUNCTUATION:
        return False
    if unicodedata.category(char).startswith("L"):
        base = unicodedata.normalize("NFKD", char).encode("ascii", "ignore")
        return not base  # é decomposes to e; α and ⊙ do not
    return True


def find_symbols(passages: Iterable[Passage]) -> Finding | None:
    """Non-ASCII symbols, Greek letters and operators still in the spoken text."""
    hits: list[tuple[Passage, str]] = []
    for p in passages:
        for char in dict.fromkeys(c for c in p.text if _unspeakable(c)):
            name = unicodedata.name(char, f"U+{ord(char):04X}")
            hits.append((p, f"{char} ({name})"))
    if not hits:
        return None
    count, examples, details = _collect(hits)
    chars = ", ".join(d.split(" ")[0] for d, _ in details.most_common(10))
    return Finding(
        category="symbols",
        title="Symbols left in the spoken text",
        severity=LIKELY,
        count=count,
        explanation=(
            f"These characters reached the narration unchanged ({chars}). A TTS engine skips "
            "them, spells them out or stops. Lint rule TTS-01 reports the same characters; "
            "the fix is a spoken form in the symbol table (rule SYM-01)."
        ),
        examples=examples,
        code=["src/mimem/verbalize/symbols.py"],
        docs=MODULE_TABLE,
    )


#: LaTeX that survived into speech: a backslash command, maths delimiters, or a command name
#: whose backslash was dropped by the symbol sweep ("frac k sub on"). Only names that are never
#: English words -- "left", "sum" and "bar" would match ordinary prose.
_LATEX_SPOKEN = re.compile(
    r"\\[A-Za-z]+|\$|[\^_{}]"
    r"|\b(?:frac|dfrac|tfrac|mathrm|mathbf|mathit|mathcal|mathbb|sqrt|cdot|cdots|ldots"
    r"|textrm|textit|textbf|operatorname|displaystyle|leq|geq|neq|infty|langle|rangle)\b"
)


def find_latex(passages: Iterable[Passage]) -> Finding | None:
    hits = [(p, m.group(0)) for p in passages for m in _LATEX_SPOKEN.finditer(p.text)]
    if not hits:
        return None
    count, examples, _ = _collect(hits)
    return Finding(
        category="latex",
        title="LaTeX left in the spoken text",
        severity=LIKELY,
        count=count,
        explanation=(
            "Markup from inline mathematics reached the narration, so the listener hears "
            "command names such as “frac”. The source wrote maths in TeX, which the "
            "verbalizers do not parse."
        ),
        examples=examples,
        code=["src/mimem/verbalize/symbols.py", "src/mimem/verbalize/__init__.py"],
        docs=MODULE_TABLE,
    )


_NUMBER_WORDS = frozenset(
    {
        "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
        "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen",
        "nineteen", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety",
        "hundred", "thousand", "million", "billion", "point",
    }
)  # fmt: skip
#: Words that are followed by "minus one" in ordinary narration: "plus or minus one".
_NOT_UNITS = frozenset(
    {
        "or", "and", "to", "the", "is", "of", "at", "be", "by", "as", "in", "plus", "equals",
        "power", "times", "than", "from", "was", "were", "are", "minus", "approximately",
    }
)  # fmt: skip
_UNIT_MINUS = re.compile(
    r"\b(?P<unit>[A-Za-zµμ]{1,6}) (?:to the power )?minus (?:one|two|three|four)\b"
)


def find_unexpanded_unit_powers(passages: Iterable[Passage]) -> Finding | None:
    """A unit with a negative exponent read as letters: "kilojoules mol minus one".

    The unit verbalizer attaches a unit to the number before it, so in a compound such as
    ``kJ mol⁻¹`` only the first factor is expanded and the rest are read as letters with the
    superscript as "minus one". A lone letter is only reported when it is a unit symbol, so that
    "n minus one" in a formula is not a finding.
    """
    hits: list[tuple[Passage, str]] = []
    for p in passages:
        for m in _UNIT_MINUS.finditer(p.text):
            unit = m["unit"]
            if unit.lower() in _NUMBER_WORDS or unit.lower() in _NOT_UNITS:
                continue
            if len(unit) == 1 and spoken_unit(unit) is None:
                continue
            hits.append((p, m.group(0)))
    if not hits:
        return None
    count, examples, _ = _collect(hits)
    return Finding(
        category="unit-powers",
        title="Units with exponents read as letters",
        severity=LIKELY,
        count=count,
        explanation=(
            "A unit such as “mol⁻¹” or “Mpc⁻¹” was read as its letters followed by "
            "“minus one” instead of “per mole”. Usually a unit missing from the lexicon, "
            "after another unit and a space (rule NUM-03)."
        ),
        examples=examples,
        code=["src/mimem/verbalize/units.py", "src/mimem/verbalize/numbers.py"],
        docs=MODULE_TABLE,
    )


_CITATION_REMNANT = re.compile(
    r"\bet al\b|\bibid\b|\bop\. cit\b|\bdoi\b|https?:|www\.|\brefs?\.\s|\[[^\]]*\]",
    re.IGNORECASE,
)


def find_citation_remnants(passages: Iterable[Passage]) -> Finding | None:
    hits = [(p, m.group(0)) for p in passages for m in _CITATION_REMNANT.finditer(p.text)]
    if not hits:
        return None
    count, examples, _ = _collect(hits)
    return Finding(
        category="citations",
        title="Citation remnants in the spoken text",
        severity=LIKELY,
        count=count,
        explanation=(
            "Pieces of a citation reached the narration. This field may cite in a style the "
            "citation verbalizer does not recognise (rule CIT-01)."
        ),
        examples=examples,
        code=["src/mimem/verbalize/citations.py"],
        docs=MODULE_TABLE,
    )


#: The placeholders ``mimem.verbalize.verbalize_block`` speaks for content it cannot read. A
#: test builds them through ``verbalize_block`` itself, so a reworded placeholder fails there.
_PLACEHOLDER = re.compile(
    r"There (?:is|are) (?P<what>an equation|a formula|several formulas|a passage of mathematics"
    r"|a table|a figure|a code listing) here\. (?:It is|They are) in the written notes\."
)


def find_placeholders(passages: Iterable[Passage]) -> Finding | None:
    hits = [(p, m["what"]) for p in passages for m in _PLACEHOLDER.finditer(p.text)]
    # Every repeat counts here: each placeholder is a separate gap in the audio.
    if not hits:
        return None
    _, examples, details = _collect(hits)
    parts = ", ".join(f"{n} × {what}" for what, n in details.most_common())
    return Finding(
        category="placeholders",
        title="Content replaced by “it is in the written notes”",
        severity=LOOK,
        count=len(hits),
        explanation=(
            f"The listener hears a placeholder instead of the content ({parts}). Expected for "
            "tables and figures without AI; for a maths-heavy field it may be most of the "
            "argument. With AI on, stage 6 describes figures and tables."
        ),
        examples=examples,
        code=["src/mimem/verbalize/__init__.py", "src/mimem/triage/rules.py"],
        docs=MODULE_TABLE,
    )


# -- detectors over the source ---------------------------------------------------------------

#: Plain-text exponents: ``10^{12}``, ``10^10.6``. The symbol sweep drops the caret, so "10^{12}"
#: is spoken "ten twelve". ``10^-8`` and ``σ^2`` are said as powers, and are not reported.
_CARET = re.compile(r"[\w.)\]]+\^\{?[-−+]?[\w.]+\}?")
#: A power of ten written with superscripts and no mantissa: ``10⁻⁸``. The number verbalizer's
#: patterns read this as "ten to the power"; it is kept for whatever shape they still miss.
_BARE_POWER = re.compile(r"(?<![\d.])10[⁻⁺]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+")
_TIMES_BEFORE = re.compile(r"[×x·]\s*$")


def find_exponents(passages: Iterable[Passage], profile: Profile | None = None) -> Finding | None:
    hits: list[tuple[Passage, str]] = []
    for p in passages:
        for pattern in (_CARET, _BARE_POWER):
            for m in pattern.finditer(p.text):
                # "2.5 × 10^5" is scientific notation, which the number verbalizer handles.
                if _TIMES_BEFORE.search(p.text[: m.start()]):
                    continue
                token = m.group(0)
                spoken = _speak(token, profile)
                if "to the power" in spoken:
                    continue
                hits.append((p, f"{token} → “{spoken}”"))
    if not hits:
        return None
    count, examples, _ = _collect(hits)
    return Finding(
        category="exponents",
        title="Exponents written in plain text",
        severity=LIKELY,
        count=count,
        explanation=(
            "Powers written as “10^{12}” or “10^10.6” lose the “to the power” when spoken: "
            "the caret is dropped as a symbol and the exponent is read as a second number. "
            "Each example shows how it is read now (rule NUM-01: the value must survive)."
        ),
        examples=examples,
        code=["src/mimem/verbalize/numbers.py", "src/mimem/verbalize/symbols.py"],
        docs=MODULE_TABLE,
    )


#: A number and the token after it, which the unit verbalizer decides on.
_NUMBER_UNIT = re.compile(
    r"(?<![\w.])(?P<num>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>" + UNIT_TOKEN.pattern + r")"
)
#: Two-letter words that follow a number in ordinary prose. Anything else two letters long and
#: lower case after a number is unit-shaped: "150 bp".
#: "st", "nd", "rd" and "th" are here because the "2nd" in "the 2nd series" is an ordinal, not
#: two of a unit.
_SHORT_WORDS = frozenset(
    {
        "of", "to", "in", "at", "on", "by", "or", "an", "as", "is", "it", "we", "be", "vs",
        "up", "no", "so", "do", "if", "us", "he", "st", "nd", "rd", "th",
    }
)  # fmt: skip


def _unit_shaped(token: str) -> bool:
    """Could this token be a unit the lexicon does not know? Narrow on purpose."""
    if token in {"M", "C", "T", "S", "F", "H", "B"}:
        return False  # left as the letter on purpose: see units.AMBIGUOUS_BARE
    if token[0] in "µμ" and len(token) <= 5:
        return True  # "10 µM"
    if len(token) <= 4 and token[0].islower() and any(c.isupper() for c in token[1:]):
        return True  # "50 nM", "150 mM"
    if re.search(r"[⁻^][0-9⁰¹²³⁴⁵⁶⁷⁸⁹]", token):
        return True  # "3 Mpc⁻³"
    return len(token) == 2 and token.isalpha() and token.islower() and token not in _SHORT_WORDS


def find_unknown_units(
    passages: Iterable[Passage], profile: Profile | None = None
) -> Finding | None:
    hits: list[tuple[Passage, str]] = []
    for p in passages:
        for m in _NUMBER_UNIT.finditer(p.text):
            unit = m["unit"].rstrip(".,;:")
            if not unit or spoken_unit(unit) is not None or not _unit_shaped(unit):
                continue
            fragment = f"{m['num']} {unit}"
            hits.append((p, f"{fragment} → “{_speak(fragment, profile)}”"))
    if not hits:
        return None
    count, examples, _ = _collect(hits)
    return Finding(
        category="unknown-units",
        title="Units the lexicon does not know",
        severity=LIKELY,
        count=count,
        explanation=(
            "A number is followed by something that looks like a unit but is not in the unit "
            "lexicon, so it is read as letters (rule NUM-03: a value without its unit is not "
            "a fact)."
        ),
        examples=examples,
        code=["src/mimem/verbalize/units.py"],
        docs=MODULE_TABLE,
    )


#: Unit words that read the same in every field. A recognised unit whose reading contains any
#: other word -- "gigabar" for a genome's ``Gb``, "henries" -- is shown for a person from the
#: field to confirm, because a plausible-sounding wrong unit is the worst kind.
_CORE_UNIT_WORDS = frozenset(
    {
        "metre", "metres", "gram", "grams", "second", "seconds", "litre", "litres", "volt", "volts",
        "amp", "amps", "watt", "watts", "joule", "joules", "kelvin", "hertz", "pascal", "pascals",
        "mole", "moles", "newton", "newtons", "percent", "degree", "degrees", "celsius",
        "fahrenheit", "hour", "hours", "minute", "minutes", "per", "square", "cubic", "electron",
        "angstrom", "angstroms", "ohm", "ohms", "weight", "atomic", "volume", "part", "parts",
        "million", "billion", "revolution", "revolutions", "to", "the", "power",
    }
)  # fmt: skip
_PREFIX_WORDS = sorted(set(PREFIXES.values()), key=len, reverse=True)


def _core_reading(reading: str) -> bool:
    def core(word: str) -> bool:
        word = word.lower()
        if word in _CORE_UNIT_WORDS:
            return True
        return any(word.startswith(p) and word[len(p) :] in _CORE_UNIT_WORDS for p in _PREFIX_WORDS)

    return all(core(w) for w in reading.split())


_NUMBER_BEFORE = re.compile(r"\d[\d,.]*\s*$")


def find_unit_readings(passages: Iterable[Passage]) -> Finding | None:
    hits: list[tuple[Passage, str]] = []
    for p in passages:
        for m in _NUMBER_UNIT.finditer(p.text):
            unit = m["unit"].rstrip(".,;:")
            reading = spoken_unit(unit) if unit else None
            if reading is None or _core_reading(reading):
                continue
            hits.append((p, f"{unit} → “{reading}”"))
        # A bare letters-and-digits token the number verbalizer claims as a unit, with no
        # number in front: the Hubble constant "H₀" folds to "H0" and was spoken "henries to
        # the power zero" until units.py learned that a 0 or 1 is never an exponent. Read on the
        # normalized text, as the verbalizer reads it.
        folded = normalize(p.text)
        for m in _DESIGNATION.finditer(folded):
            token = m.group(0)
            reading = spoken_unit(token)
            if reading is None or _core_reading(reading) or _LABEL.match(token):
                continue
            if _NUMBER_BEFORE.search(folded[: m.start()]):
                continue
            hits.append((p, f"{token} → “{reading}”"))
    if not hits:
        return None
    count, examples, details = _collect(hits)
    readings = "; ".join(d for d, _ in details.most_common(8))
    return Finding(
        category="unit-readings",
        title="Unit readings to confirm",
        severity=LOOK,
        count=count,
        explanation=(
            f"These symbols were recognised as units and expanded: {readings}. They are right "
            "in physics or chemistry but may mean something else in this field (in genomics "
            "“kb” is kilobases, not kilobar). Confirm each with someone from the field."
        ),
        examples=examples,
        code=["src/mimem/verbalize/units.py"],
        docs=MODULE_TABLE,
    )


#: Letters and digits in one token: gene names (BRCA1, p53), variants (rs80357906, G12D),
#: histone marks (H3K27ac), products. The same shape as the number verbalizer's "designation"
#: pass, which reads them digit by digit.
_DESIGNATION = re.compile(r"(?<![\w.])(?=\w*[A-Za-z])(?=\w*\d)[A-Za-z0-9]+(?![\w])")
_ORDINAL = re.compile(r"^\d+(?:st|nd|rd|th)$")
#: Labels that point at the paper's own furniture (Table S1, Fig 2a) or are everyday shorthand.
_LABEL = re.compile(r"^(?:[SA]\d{1,2}[a-z]?|\d{1,2}[a-z]|\d[dD]|[1-9]x)$")


def find_designations(
    passages: Iterable[Passage], profile: Profile | None = None
) -> Finding | None:
    hits: list[tuple[Passage, str]] = []
    for p in passages:
        # Normalized first, as the verbalizer does: "CO₂" is a formula once its subscript
        # is a digit, and must not be reported as a name.
        for m in _DESIGNATION.finditer(normalize(p.text)):
            token = m.group(0)
            if _ORDINAL.match(token) or _LABEL.match(token):
                continue
            # Units ("cm2") and chemical formulas have their own verbalizers. "CO2" read as
            # "CO two" is the reading formulas.py chose on purpose, so a token made wholly of
            # element symbols is not reported.
            if spoken_unit(token) is not None or spoken_formula(token) is not None:
                continue
            if element_groups(token) >= 2:
                continue
            hits.append((p, f"{token} → “{_speak(token, profile)}”"))
    if not hits:
        return None
    count, examples, details = _collect(hits)
    tokens = ", ".join(d.split(" ")[0] for d, _ in details.most_common(12))
    return Finding(
        category="designations",
        title="Names with digits, read character by character",
        severity=LOOK,
        count=count,
        explanation=(
            f"Tokens mixing letters and digits ({tokens}) are read letter by letter and digit "
            "by digit, which is right for a product code but may not be how the field says "
            "them (“p53” is usually “p fifty-three”). A listener lexicon entry (rule SYM-03) "
            "fixes one paper; a verbalizer rule fixes the field."
        ),
        examples=examples,
        code=["src/mimem/verbalize/numbers.py", "src/mimem/verbalize/formulas.py"],
        docs=MODULE_TABLE,
    )


# -- lint ------------------------------------------------------------------------------------

#: Rules whose violations usually mean the field brought something new, and where the fix
#: usually goes. Lint rules say what is wrong; these say where to change it.
_LINT_FIX: dict[str, list[str]] = {
    "TTS-01": ["src/mimem/verbalize/symbols.py"],
    "SENT-04": ["src/mimem/verbalize/symbols.py"],
    "TTS-06": ["src/mimem/verbalize/symbols.py", "src/mimem/render/artefacts.py"],
    "NUM-02": ["src/mimem/verbalize/numbers.py", "src/mimem/verbalize/units.py"],
    "NUM-06": ["src/mimem/verbalize/numbers.py", "src/mimem/render/artefacts.py"],
    "CIT-01": ["src/mimem/verbalize/citations.py"],
    "STR-08": ["src/mimem/verbalize/citations.py"],
    "SENT-03": ["src/mimem/verbalize/parens.py"],
    "SYM-02": ["src/mimem/concepts/definitions.py", "src/mimem/verbalize/symbols.py"],
    "MTH-04": ["src/mimem/render/artefacts.py"],
    "COH-01": ["src/mimem/triage/rules.py"],
}


def _rule_modules(profile: Profile | None) -> dict[str, str]:
    """Rule ID -> the source file that defines it, from the registered rules themselves."""
    rules: list[Any] = [*DEFAULT_RULES, *script_rules(profile), *artefact_rules(profile)]
    out: dict[str, str] = {}
    for rule in rules:
        module = type(rule).__module__
        out[rule.id] = "src/" + module.replace(".", "/") + ".py"
    return out


def _lint_example(v: Violation) -> Example:
    where = f"line {v.line} of audio.md" if v.line else ""
    detail = f"{v.message}" + (f" ({where})" if where else "")
    return Example(_quote(v.excerpt or v.message), detail, v.beat_id, None)


def lint_findings(report: LintReport, profile: Profile | None = None) -> list[Finding]:
    """Every lint error, by rule, and the warnings from rules that point at the field."""
    modules = _rule_modules(profile)
    by_rule: dict[str, list[Violation]] = defaultdict(list)
    for v in report.violations:
        by_rule[v.rule].append(v)
    findings: list[Finding] = []
    for rule, found in sorted(by_rule.items(), key=lambda kv: -len(kv[1])):
        error = any(v.severity is Severity.ERROR for v in found)
        field_rule = rule in _LINT_FIX
        if not error and not field_rule:
            continue  # "this sentence is long" is the build's business, not the field's
        examples: list[Example] = []
        seen: set[str] = set()
        for v in found:
            if v.excerpt in seen:
                continue
            seen.add(v.excerpt)
            examples.append(_lint_example(v))
            if len(examples) >= MAX_EXAMPLES:
                break
        rule_file = modules.get(rule)
        code = [*_LINT_FIX.get(rule, []), *([rule_file] if rule_file else [])]
        findings.append(
            Finding(
                category=f"lint:{rule}",
                title=f"Lint {rule}: {found[0].message.split(';')[0][:80]}"
                if len(found) == 1
                else f"Lint {rule} ({'errors' if error else 'warnings'})",
                severity=LIKELY if error else LOOK,
                count=len(found),
                explanation=(
                    f"Rule {rule} fired {len(found)} time(s)"
                    + (", which fails the build." if error else ".")
                    + " The rule is in "
                    + (f"`{rule_file}`" if rule_file else "the lint package")
                    + "; the fix usually belongs in the stage that produced the text, "
                    "not in the rule."
                ),
                examples=examples,
                code=list(dict.fromkeys(code)),
                docs=EXTENDING_DOC if not field_rule else MODULE_TABLE,
                field_specific=field_rule or error,
            )
        )
    return findings


# -- triage and structure --------------------------------------------------------------------

#: Below this share of words retained, triage has probably misread the paper. Calibrated on the
#: synthetic paper (82%) and the corpus papers, which keep roughly 55-80%: references alone
#: are often a fifth of a PDF's words, so a low-looking number is not automatically wrong.
RETENTION_LIKELY = 40
RETENTION_LOOK = 55
#: One drop reason taking this share of the document's words is worth a look; double it is
#: likely a rule misfiring on this field's layout.
DOMINANT_DROP_SHARE = 0.15

_EXPECTED_DROP_KINDS = frozenset({BlockKind.PAGE_ARTIFACT, BlockKind.REFERENCE})
_EXPECTED_DROP_ROLES = NON_CONTENT_ROLES | {BlockRole.TITLE, BlockRole.AUTHORS}


def triage_findings(doc: Document) -> tuple[int, list[Finding]]:
    """Retention, and any single drop reason that removed a large share of the paper."""
    pct = words_retained_pct(doc)
    findings: list[Finding] = []
    total = doc.word_count or 1
    if pct < RETENTION_LOOK:
        findings.append(
            Finding(
                category="retention",
                title=f"Only {pct}% of the words were kept",
                severity=LIKELY if pct < RETENTION_LIKELY else LOOK,
                count=pct,
                explanation=(
                    "Triage kept an unusually small share of the paper. Read drop-report.md: "
                    "a layout this field uses (a methods box, numbered paragraphs, a long "
                    "supplement) may have been taken for boilerplate (rule COH-05: nothing "
                    "disappears without a trace)."
                ),
                code=["src/mimem/triage/rules.py", "src/mimem/clean/"],
                docs=MODULE_TABLE,
            )
        )

    groups: dict[tuple[str, str], list[Any]] = defaultdict(list)
    for block in dropped(doc):
        if block.kind in _EXPECTED_DROP_KINDS or block.role in _EXPECTED_DROP_ROLES:
            continue
        assert block.triage is not None
        groups[(block.triage.rule, block.triage.reason)].append(block)
    for (rule, reason), blocks in groups.items():
        words = sum(len(b.text.split()) for b in blocks)
        share = words / total
        if share < DOMINANT_DROP_SHARE:
            continue
        findings.append(
            Finding(
                category="dominant-drop",
                title=f"One triage rule dropped {share:.0%} of the paper",
                severity=LIKELY if share >= 2 * DOMINANT_DROP_SHARE else LOOK,
                count=len(blocks),
                explanation=(
                    f"{len(blocks)} block(s), {words} words, were dropped for “{reason}” "
                    f"({rule}). Check whether this field writes something real in that shape."
                ),
                examples=[
                    Example(_quote(b.text), reason, None, b.id) for b in blocks[:MAX_EXAMPLES]
                ],
                code=["src/mimem/triage/rules.py"],
                docs=MODULE_TABLE,
            )
        )
    return pct, findings


#: Words in the source above which a paper with no recognised headings is a problem: a short
#: note may genuinely have none.
FLAT_WORDS = 800
#: A "heading" longer than this is a paragraph the heading detector took for one.
LONG_HEADING_WORDS = 15


def structure_findings(doc: Document, script: Script, manifest: dict[str, Any]) -> list[Finding]:
    findings: list[Finding] = []
    headings = [b for b in retained(doc) if b.kind is BlockKind.HEADING]
    if not headings and doc.word_count > FLAT_WORDS:
        findings.append(
            Finding(
                category="structure",
                title="No section headings recognised",
                severity=LIKELY,
                count=0,
                explanation=(
                    "The whole paper became one undivided part, so there are no section "
                    "questions and no chapters. This field's headings may be styled in a way "
                    "the heading detector does not recognise (run `mimem inspect` on "
                    "doc.ir.json with --outline)."
                ),
                code=["src/mimem/clean/headings.py", "src/mimem/clean/sections.py"],
                docs=MODULE_TABLE,
            )
        )
    long = [h for h in headings if len(h.text.split()) > LONG_HEADING_WORDS]
    generic = [s for s in script.sections if s.title.strip() in {"", "Opening"}]
    if long or generic:
        examples = [Example(_quote(h.text), "very long heading", None, h.id) for h in long]
        examples += [
            Example(s.title or "(empty)", "section with no heading of its own", None, None)
            for s in generic
        ]
        findings.append(
            Finding(
                category="section-titles",
                title="Sections with generic or doubtful titles",
                severity=LOOK,
                count=len(long) + len(generic),
                explanation=(
                    "A section titled “Opening” is text before the first heading; a very long "
                    "heading is usually a paragraph the heading detector misread."
                ),
                examples=examples[:MAX_EXAMPLES],
                code=["src/mimem/clean/headings.py", "src/mimem/plan/planner.py"],
                docs=MODULE_TABLE,
            )
        )
    # Errors only. Several stages file their routine tallies as warnings ("paired 0 figures
    # with their captions"), and quoting those on every paper is the noise that teaches
    # people to skip the report.
    warnings = [d for d in doc.diagnostics if d.level.value == "error"]
    if warnings:
        findings.append(
            Finding(
                category="diagnostics",
                title="Ingestion and cleaning reported errors",
                severity=LOOK,
                count=len(warnings),
                explanation="What the reading stages noticed and could not fix.",
                examples=[
                    Example(_quote(d.message), f"[{d.stage}] {d.code}", None, d.block_id)
                    for d in warnings[:MAX_EXAMPLES]
                ],
                code=["src/mimem/ingest/", "src/mimem/clean/"],
                docs=MODULE_TABLE,
                field_specific=False,
            )
        )
    cut = manifest.get("dropped") or []
    if cut:
        findings.append(
            Finding(
                category="cut",
                title="Beats cut to fit the time budget",
                severity=LOOK,
                count=len(cut),
                explanation=(
                    "The planner cut these to fit the profile's length. Not a field problem "
                    "on its own, but a paper that needs many cuts may be denser than the "
                    "profile expects."
                ),
                examples=[
                    Example(
                        _quote(d.get("text") or d.get("reason", "")),
                        f"{d.get('rule')}",
                        d.get("beat_id"),
                        None,
                    )
                    for d in cut[:MAX_EXAMPLES]
                ],
                code=["src/mimem/plan/budget.py"],
                docs=EXTENDING_DOC,
                field_specific=False,
            )
        )
    return findings


def degraded_findings(manifest: dict[str, Any]) -> list[Finding]:
    degraded = (manifest.get("elaboration") or {}).get("degraded") or []
    if not degraded:
        return []
    kinds = Counter(str(d.get("kind")) for d in degraded)
    return [
        Finding(
            category="degraded",
            title="AI tasks that were degraded",
            severity=LOOK,
            count=len(degraded),
            explanation=(
                "Stage 6 could not complete these and fell back ("
                + ", ".join(f"{n} × {k}" for k, n in kinds.most_common())
                + "). Failed grounding checks on many tasks can mean the model misread the "
                "field's notation."
            ),
            examples=[
                Example(
                    f"{d.get('task')} — {d.get('concept')}: {d.get('reason')}",
                    f"{d.get('kind')}; instead: {d.get('fallback')}",
                )
                for d in degraded[:MAX_EXAMPLES]
            ],
            code=["src/mimem/elaborate/run.py", "src/mimem/verify/grounding.py"],
            docs="docs/ai/index.md",
            field_specific=False,
        )
    ]


# -- the whole report ------------------------------------------------------------------------


def _profile(manifest: dict[str, Any], not_checked: list[str]) -> Profile | None:
    name = str(manifest.get("profile") or "study")
    try:
        return load_profile(name, Settings())
    except FileNotFoundError:
        not_checked.append(f"the build's profile “{name}” was not found, so lint used defaults")
        return None


def field_report(out_dir: Path) -> FieldReport:
    """Read a finished build directory and collect evidence of field-specific gaps.

    Raises :class:`FileNotFoundError` if ``out_dir`` has no ``script.json`` or ``doc.ir.json``:
    without both there is nothing to report on, and an empty report would read as "fine".
    """
    script_file, doc_file = out_dir / "script.json", out_dir / "doc.ir.json"
    for path in (script_file, doc_file):
        if not path.is_file():
            raise FileNotFoundError(f"{out_dir} is not a build directory: no {path.name}")
    script = Script.from_json(script_file.read_bytes())
    doc = Document.from_json(doc_file.read_bytes())
    manifest_file = out_dir / "manifest.json"
    manifest: dict[str, Any] = (
        json.loads(manifest_file.read_text(encoding="utf-8")) if manifest_file.is_file() else {}
    )
    not_checked: list[str] = []
    if not manifest:
        not_checked.append("manifest.json is missing, so cuts and AI tasks were not read")
    profile = _profile(manifest, not_checked)

    lint: LintReport | None
    try:
        lint = lint_directory(out_dir, profile)
    except FileNotFoundError as exc:
        lint = None
        not_checked.append(f"lint ({exc})")

    spoken = spoken_passages(script)
    source = source_passages(doc, script)
    detected = [
        find_symbols(spoken),
        find_latex(spoken),
        find_unexpanded_unit_powers(spoken),
        find_citation_remnants(spoken),
        find_exponents(source, profile),
        find_unknown_units(source, profile),
        find_unit_readings(source),
        find_designations(source, profile),
        find_placeholders(spoken),
    ]
    findings = [f for f in detected if f is not None]
    if lint is not None:
        findings += lint_findings(lint, profile)
    pct, triaged = triage_findings(doc)
    findings += triaged
    findings += structure_findings(doc, script, manifest)
    findings += degraded_findings(manifest)
    findings.sort(key=lambda f: (f.severity != LIKELY, -f.count))

    elaboration = manifest.get("elaboration") or {}
    return FieldReport(
        title=doc.source.title or "untitled",
        # The file name only: an absolute path names the user's machine and folders.
        source=Path(doc.source.path or "").name or "unknown",
        findings=findings,
        words_retained_pct=pct,
        headings=sum(1 for b in retained(doc) if b.kind is BlockKind.HEADING),
        sections=len(script.sections),
        figures=len(doc.by_kind(BlockKind.FIGURE)),
        tables=len(doc.by_kind(BlockKind.TABLE)),
        equations=len(doc.by_kind(BlockKind.EQUATION)),
        lint_errors=len(lint.errors) if lint is not None else None,
        lint_warnings=len(lint.warnings) if lint is not None else None,
        lint_summary=lint.summary() if lint is not None else None,
        ai=f"on ({(elaboration.get('cost') or {}).get('calls', 0)} calls)" if elaboration else None,
        not_checked=not_checked,
    )


def write_field_report(out_dir: Path) -> tuple[FieldReport, list[Path]]:
    """Compute the report and write ``field-report.md`` and ``field-report.json`` beside it."""
    report = field_report(out_dir)
    md, js = out_dir / REPORT_MD, out_dir / REPORT_JSON
    md.write_text(report.to_markdown(), encoding="utf-8")
    js.write_text(report.to_json(), encoding="utf-8")
    return report, [md, js]


# -- markdown --------------------------------------------------------------------------------


def _locator(e: Example) -> str:
    parts = []
    if e.beat_id:
        parts.append(f"beat `{e.beat_id}`")
    if e.block_id:
        parts.append(f"block `{e.block_id}`")
    return f" ({', '.join(parts)})" if parts else ""


def _finding_md(n: int, f: Finding) -> list[str]:
    lines = [
        f"### {n}. {f.title}",
        "",
        f"*{f.severity}* · {f.count} occurrence(s) · category `{f.category}`",
        "",
        f.explanation,
        "",
        f"- Handled in: {', '.join(f'`{c}`' for c in f.code) or '-'}",
        f"- How to extend it: `{f.docs}`",
        "",
    ]
    if f.examples:
        lines.append("Examples:")
        lines.append("")
        for e in f.examples:
            detail = f"**{e.detail}** — " if e.detail else ""
            lines.append(f"- {detail}“{e.text}”{_locator(e)}")
        lines.append("")
    return lines


def _brief(report: FieldReport) -> list[str]:
    actionable = [f for f in report.findings if f.field_specific]
    lines = [
        "## Brief for a coding agent",
        "",
        "Paste everything in the block below into a coding agent (for example Claude Code) "
        "opened in a clone of the mimem repository.",
        "",
        "````text",
        f"mimem spoke parts of the paper “{report.title}” wrongly. It comes from a field the "
        "deterministic stages were not tuned on. Fix the stages, not this paper.",
        "",
        "1. Read AGENTS.md, docs/building/extending.md and docs/building/new-fields.md first.",
        "2. For each example below, FIRST write a failing unit test from the example sentence:",
        "   a verbalizer test (tests/unit/test_verbalize.py) asserting the spoken form a",
        "   listener from this field expects, or a lint fixture pair for a lint finding.",
        "   Then fix the deterministic stage named for it. Do not call a model to do it and",
        "   do not special-case this paper.",
        "3. Keep rule IDs traceable: cite the design rule (e.g. NUM-03 for units, SYM-01 for",
        "   symbols) in a comment beside the change. If no rule covers it, say so explicitly",
        "   rather than inventing an ID.",
        "4. Do not change a threshold or a guard without reading the comment above it; most",
        "   exist because a specific real paper broke. Make sure existing tests still pass:",
        "   a reading right for this field must not break another field.",
        "5. Run: uv run pytest && uv run ruff check . && uv run ruff format --check . && "
        "uv run mypy",
        "6. Rebuild the paper, run `uv run mimem field-report <build-dir>`, and check that",
        "   the examples you fixed are gone.",
        "",
    ]
    if not actionable:
        lines.append("No field-specific findings: nothing to fix from this report.")
    for f in actionable:
        lines.append(f"[{f.severity}] {f.title} ({f.count}) — fix in: {', '.join(f.code)}")
        for e in f.examples:
            detail = f"{e.detail}: " if e.detail else ""
            lines.append(f"  - {detail}“{e.text}”{_locator(e).replace('`', '')}")
        lines.append("")
    lines += ["````", ""]
    return lines


def _markdown(report: FieldReport) -> str:
    def shown(value: object) -> str:
        return "not checked" if value is None else str(value)

    lint = (
        "not checked"
        if report.lint_errors is None
        else f"{report.lint_errors} error(s), {report.lint_warnings} warning(s)"
    )
    lines = [
        f"# Field report — {report.title}",
        "",
        f"> **Privacy:** {PRIVACY_NOTE}",
        "",
        f"**{report.summary()}**",
        "",
        "Made by `mimem field-report` from the build of "
        f"`{report.source}`. It lists where the deterministic stages may have spoken this "
        "paper wrongly. Give it to a developer, or paste the brief at the end into a coding "
        "agent.",
        "",
        "| | |",
        "|---|---|",
        f"| Words kept by triage | {shown(report.words_retained_pct)}% |",
        f"| Headings recognised | {report.headings} |",
        f"| Sections spoken | {report.sections} |",
        f"| Figures / tables / equations | {report.figures} / {report.tables} / "
        f"{report.equations} |",
        f"| Lint | {lint} |",
        f"| AI (stage 6) | {report.ai or 'off'} |",
        "",
    ]
    if report.lint_summary:
        lines += [f"Lint in full: {report.lint_summary}", ""]
    n = 0
    for heading, group in (("Likely problems", report.likely), ("Worth a look", report.look)):
        lines += [f"## {heading}", ""]
        if not group:
            lines += ["None.", ""]
        for f in group:
            n += 1
            lines += _finding_md(n, f)
    if report.not_checked:
        lines += ["## Not checked", ""]
        lines += [f"- {item}" for item in report.not_checked]
        lines.append("")
    lines += [
        "To see why a beat exists and the source sentence behind it: "
        "`uv run mimem explain <build-dir> --beat <beat id>`.",
        "",
    ]
    lines += _brief(report)
    return "\n".join(lines).rstrip() + "\n"
