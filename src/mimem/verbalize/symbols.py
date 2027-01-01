"""Symbols, Greek letters and written-only abbreviations (rules SYM-*, SENT-04, TTS-01).

Everything here exists because it works on the page and fails in the ear. "≈" is instant to a
reader and silent to a listener; "e.g." is read aloud by some engines as "ee gee"; "§3" is
anyone's guess. The rule is simple: if it is not a letter, it either becomes words or it goes.

The listener's own lexicon (rule SYM-03) is applied first, so a domain term always wins over
these defaults.
"""

from __future__ import annotations

import re
import unicodedata

GREEK = {
    "α": "alpha", "β": "beta", "γ": "gamma", "δ": "delta", "ε": "epsilon", "ζ": "zeta",
    "η": "eta", "θ": "theta", "ι": "iota", "κ": "kappa", "λ": "lambda", "μ": "mu",
    "µ": "mu", "ν": "nu", "ξ": "xi", "π": "pi", "ρ": "rho", "σ": "sigma", "ς": "sigma",
    "τ": "tau", "υ": "upsilon", "φ": "phi", "χ": "chi", "ψ": "psi", "ω": "omega",
    "Α": "alpha", "Β": "beta", "Γ": "gamma", "Δ": "delta", "Θ": "theta", "Λ": "lambda",
    "Ξ": "xi", "Π": "pi", "Σ": "sigma", "Φ": "phi", "Ψ": "psi", "Ω": "omega",
    # A typesetter reaching for "delta Q" may pick the Greek letter (U+0394) or the
    # mathematical increment (U+2206), and the two are indistinguishable on the page. NFKC
    # normalization (below) folds most such look-alikes -- the ohm sign onto omega, the
    # micro sign onto mu -- but not this pair, so it is listed. A 98-page review used it
    # exactly once, which was enough to fail TTS-01 and, on a Windows console, to crash the
    # report that was trying to say so.
    "∆": "delta",  # U+2206 INCREMENT
}  # fmt: skip

OPERATORS = {
    "≈": " approximately ", "∼": " approximately ", "~": " approximately ",
    "≤": " less than or equal to ", "≥": " greater than or equal to ",
    "<": " less than ", ">": " greater than ", "=": " equals ",
    "≪": " much less than ", "≫": " much greater than ", "⊤": " transpose ",
    "≠": " not equal to ", "±": " plus or minus ", "∓": " minus or plus ",
    "×": " times ", "·": " times ", "∙": " times ", "÷": " divided by ",
    "→": " leads to ", "←": " comes from ", "↔": " is in equilibrium with ",
    "⇒": " implies ", "⇐": " is implied by ", "⇔": " if and only if ", "⊗": " tensor ", "∞": " infinity ", "∝": " is proportional to ",
    "∑": " the sum of ", "∫": " the integral of ", "∂": " partial ", "∇": " del ",
    "√": " the square root of ", "°": " degrees ", "%": " percent ",
    "+": " plus ", "&": " and ", "@": " at ",
    "−": " minus ", "‰": " per mille ", "′": " prime ", "″": " double prime ",
    # U+2044, which a typesetter uses for a real fraction: one-quarter written that way
    # is "one over four", and a corpus of twelve papers had ten of them.
    "⁄": " over ",
    # The "where W ∈ R..." clause under an equation is prose to the extractor, so it is narrated.
    # One machine-learning paper had fifteen of them, and with the dot operator (U+22C5, a
    # third look-alike of the two middle dots above) they were all 16 of its TTS-01 errors.
    "∈": " in ", "⋅": " times ",
    # Theorems in ecology and orbits in astronomy need these; battery papers never did.
    "∉": " not in ", "∌": " not containing ", "⊄": " is not a subset of ",
    "≢": " is not equivalent to ", "≮": " not less than ", "≯": " not greater than ",
    "∋": " containing ", "⊂": " is a subset of ", "⊆": " is a subset of ",
    "∪": " union ", "∩": " intersection ", "∀": " for all ", "∃": " there exists ",
    "↦": " maps to ", "≡": " is equivalent to ", "≃": " approximately ", "≅": " approximately ",
    "≲": " less than about ", "≳": " more than about ", "⊙": " sun ", "✓": " yes ", "✗": " no ",
}  # fmt: skip

#: Characters that carry no spoken content at all -- page furniture, footnote markers, marks
#: that only exist to be looked at.
#: Unbalanced brackets and quotes belong here rather than in the parenthetical handler: by the
#: time this runs every *matched* pair has been rewritten, so what is left is an opening bracket
#: whose partner was lost to a column break. Stray diacritics are extraction damage -- "Bo¨ rner"
#: for "Börner" -- degraded either way, but at least speakable.
#:
#: The second row is what a twelve-paper corpus added: the black square that prefixes every
#: heading in an ACS PDF, the asterisk-operator, parallel-to and up-tack characters used as
#: affiliation and footnote markers against an author's name, and the up and down arrows that
#: mark gas and precipitate in a chemical equation -- which the equation handler has already
#: reduced to prose by the time they are seen. None of them is ever said, and together they
#: were 64 of 140 ``TTS-01`` failures across the corpus.
DROP_CHARS = '§¶†‡•▪◦※★☆©®™|¦^_`{}[]()<>\\/*#$€£¥"¨˜´■□▲▼◆●∗∥‖⊥↑↓⟨⟩▷▶►◁ˆˇ⏞⏟'

#: The pieces a tall bracket is built from. The one around a system of equations is three of them,
#: and they reached the audio when the equation did not come out as one.
_BRACKET_PIECES = re.compile("[\u239b-\u23b3]")

#: Seconds of arc. NFKC takes a double prime apart, and TeX never puts it together: seventy of
#: them were "seventy prime prime". A single one stays a prime: the five prime end is no angle.
_ARCSECONDS = re.compile(r"(?<=\d)\s?\.?(?:″|′\s?′)(?:\.?(?=\d))?")
#: The raised ring that TeX uses for a degree. It was dropped, and "a tail at 236◦" lost its unit.
_RING_DEGREE = re.compile(r"(?<=\d)\s?[◦∘](?:\s?(?P<scale>[CFK])\b)?")
#: "5° to 10°" with a dash: one range with one unit.
_UNIT_TWICE = re.compile(r"(?<=\d)\s?(°[CF]?|″)\s*[-–—]\s*(?=\d[\d.]*\s?\1)")

#: A derivative with respect to time, "ẋ1". The digit after it was out of reach of the pass that
#: reads names, and without one the dot was not said.
_DOTTED = re.compile("(?<![^\\W\\d_])([A-Za-z])\u0307(?![^\\W\\d_])\\s?(\\d*)")

#: The marks an author puts over a letter to name another quantity, where Unicode has no letter
#: with the mark on it: "u̇", "v̂", "κ̄". They were dropped, and "u̇ = 1" became "u equals one",
#: which is a different equation.
_MARKS = {"\u0307": "dot", "\u0302": "hat", "\u0303": "tilde", "\u0304": "bar"}
_MARKED = re.compile(
    f"(?<![^\\W\\d_])([A-Za-z{''.join(GREEK)}])([{''.join(_MARKS)}])(?![^\\W\\d_]{{2}})\\s?(\\d*)"
)
#: TeX draws "≠" as a stroke and an equals sign, and the stroke was dropped as a stray accent: a
#: condition "for v ≠ 0" was read as "for v equals zero".
_STRUCK = re.compile("\\s*\u0338\\s*([=∈∋⊂≡<>])|([=∈∋⊂≡<>])\u0338")
_NEGATED = {"=": "≠", "∈": "∉", "∋": "∌", "⊂": "⊄", "≡": "≢", "<": "≮", ">": "≯"}

#: Subscripted and superscripted symbols, written the way a source that kept its markup writes
#: them: ``f_0``, ``C_rate``, ``x^2``. Dropping the marker leaves the index stranded as a bare
#: token -- "f 0" -- which reads as a digit to the number rules and reached the audio track of a
#: Markdown source as exactly that. Rewritten before the numbers run, so that the index is
#: verbalized like any other number and a listener hears "f sub zero".
SUB_SUPER_RE = re.compile(
    rf"\b([A-Za-z{''.join(GREEK)}][A-Za-z]{{0,3}})([_^])\{{?([A-Za-z0-9]{{1,6}})\}}?"
)

#: A Greek letter with its index welded on, which is how a PDF gives a subscript: "a fitting
#: constant β1". A Greek letter is a word character, so the number verbalizer takes the digit
#: for part of a name and walks past it, and its pass for names knows only A to Z. One review of
#: degradation models numbers its constants β1 to β10, and that was all but one of its sixteen
#: ``NUM-02`` errors.
_GREEK_INDEX = re.compile(rf"([{''.join(GREEK)}])(\d+(?:\.\d+)?)")

#: Except after a delta, where the digits are a quantity: "Δ5 mV" is five millivolts.
_DELTAS = "Δ∆"

#: Written-only abbreviations. Expanded rather than dropped, because they do carry meaning.
ABBREVIATIONS = {
    r"\be\.\s?g\.(?=\s|,|$)": "for example",
    r"\bi\.\s?e\.(?=\s|,|$)": "that is",
    r"\bcf\.(?=\s|,|$)": "compare",
    r"\bvs\.?(?=\s|,|$)": "versus",
    # The stop does two jobs when "etc." ends the sentence, and the next sentence needs it back:
    # "corrosion, etc. They are not" was spoken "and so on They are not".
    r"\betc\.(?=\s+(?-i:[A-Z])|\s*$)": "and so on.",
    # Closing a bracket leaves a second stop, "adjectives, etc..", and the abbreviation was then
    # followed by neither a space nor a comma. The build failed on SENT-04.
    r"\betc\.(?=[\s.,;:!?)]|$)": "and so on",
    r"\bapprox\.(?=\s|,|$)": "approximately",
    r"\bca\.(?=\s\d)": "about",
    r"\bFig(?:s)?\.(?=\s)": "Figure",
    r"\bEq(?:s)?\.(?=\s)": "Equation",
    r"\bRef(?:s)?\.(?=\s)": "Reference",
    r"\bTab\.(?=\s)": "Table",
    r"\bNo\.(?=\s*\d)": "number",
    r"\bwrt\b": "with respect to",
    r"\bw\.r\.t\.": "with respect to",
    r"\band/or\b": "or",
    # A carbonyl, sometimes drawn with a box-drawing character. "C equals O" is an equation.
    r"\b(?-i:C)\s?[=═]\s?(?-i:(?=[OCN]\b))": "C double bond ",
    # "et al." is handled in `mimem.verbalize.citations`, not here. It has to run *before*
    # superscript-marker stripping so that "Heimes et al.24" becomes "Heimes and colleagues24"
    # in time for the lower-case-letter guard to recognise the marker.
}

#: "etc." in the middle of a sentence. Tidying up after citations capitalises whatever follows a
#: full stop and drops a comma that does, so "etc., were left out" became "etc. Were left out".
_ETC_MID_SENTENCE = re.compile(r"\betc\.(?=\s*[,;:)]|\s+[a-z])")

#: A surviving math placeholder (see mimem.clean.extraction). The symbol is not recoverable,
#: so it is named rather than invented: "a quantity" is true, "x" would be a guess.
_MATH_PLACEHOLDER = re.compile(r"inline-eq(?:-th)?")

_WHITESPACE = re.compile(r"\s{2,}")
_SPACE_BEFORE_PUNCT = re.compile(r"\s+([.,;:!?])")
_REPEATED_PUNCT = re.compile(r"([.,;:])\1+")


def apply_lexicon(text: str, lexicon: dict[str, str]) -> str:
    """Replace domain terms with their spoken forms (rule SYM-03).

    Longest first, so "NMC811" is matched before "NMC".
    """
    for term in sorted(lexicon, key=len, reverse=True):
        text = re.sub(rf"(?<!\w){re.escape(term)}(?!\w)", lexicon[term], text)
    return text


#: A combining mark that a PDF extractor has put *before* the letter it belongs to, usually
#: with a space in between. Every diacritic in a twelve-paper corpus arrived this way.
_ORPHAN_MARK = re.compile(r"(\s)([̀-ͯ])(\S)")

#: Marks that survive the repair below because their base was not a letter at all -- a macron
#: over a crystallographic index, say, whose digit the number verbalizer has already turned into
#: a word. Nothing can compose those, and a bare accent is unspeakable (rule TTS-01).
_COMBINING = re.compile(r"[̀-ͯ]")


def repair_diacritics(text: str) -> str:
    """Put a stray accent back on the letter it came off, then drop what cannot be repaired.

    PDF text extraction routinely emits a diacritic *ahead* of its base letter and separated by
    a space: ``Hj ̈orvarsson`` for Hjörvarsson, ``nine point nine zero ̊A`` for 9.90 Å, ``R ̄three
    c`` for the space group R3̄c. Across twelve papers this was 76 of 140 unspeakable characters
    -- the largest single cause of ``TTS-01`` failures, and in every case the mark was one
    position early.

    Swapping the mark with the character after it and recomposing recovers the real word:
    ``Å`` becomes an angstrom the unit lexicon can say, and a Scandinavian surname stops being
    two words. What still cannot compose -- a macron whose base was a digit that has since
    become a word -- is stripped, because an unattached accent has no sound.
    """
    repaired = _ORPHAN_MARK.sub(lambda m: f"{m.group(1)}{m.group(3)}{m.group(2)}", text)
    repaired = unicodedata.normalize("NFC", repaired)
    repaired = _MARKED.sub(lambda m: f"{m[1]} {_MARKS[m[2]]} {m[3]}", repaired)
    return _COMBINING.sub("", unicodedata.normalize("NFC", repaired))


#: Ten raised to a power, with the superscript still showing.
_POWER = re.compile(r"(?<![\w.])10(⁻?[⁰¹²³⁴⁵⁶⁷⁸⁹]{1,2})(?![⁰¹²³⁴⁵⁶⁷⁸⁹])")

#: Invisible by definition. A TeX font's tall brackets are extracted as these.
_VARIATION_SELECTOR = re.compile("[\ufe00-\ufe0f]")


def normalize(text: str) -> str:
    """Fold compatibility look-alikes onto the code points the rest of the pipeline expects.

    The ohm sign onto omega, the micro sign onto mu, ligatures onto their letters -- and, the
    reason this runs *first* rather than in the symbol pass where it started: subscript and
    superscript digits onto ordinary ones. "CO₂" is a chemical formula written with U+2082,
    which no ``\\d`` matches, so the number verbalizer walks past it. Normalizing after that
    point turned the subscript into a plain "2" too late for anything to say it, and put a raw
    digit in the audio track -- a defect the linter caught within one build of the change that
    caused it.

    Idempotent, so calling it again inside a later stage costs nothing.
    """
    text = _STRUCK.sub(lambda m: f" {_NEGATED[m[1] or m[2]]} ", text)
    text = re.sub(r"⇐\s*⇒|⟺", "⇔", text).replace("⟹", "⇒")
    # Folding "10⁻⁸" gives "10-8", which is a range.
    text = _POWER.sub(lambda m: "10^" + unicodedata.normalize("NFKC", m.group(1)), text)
    # Folding an ellipsis gives three stops: "k = 1…10" was then "one.10".
    text = re.sub(r"(?<=\d)\s*…\s*(?=\d)", " to ", text)
    text = _BRACKET_PIECES.sub(" ", _VARIATION_SELECTOR.sub("", text))
    text = unicodedata.normalize("NFKC", text).replace("―", "—")
    text = _ARCSECONDS.sub(_arcseconds, text)
    text = _RING_DEGREE.sub(lambda m: f"°{m['scale']}" if m["scale"] else "° ", text)
    text = _UNIT_TWICE.sub("–", text)
    text = drop_private_use(repair_diacritics(text))
    return unicodedata.normalize(
        "NFC", _DOTTED.sub(r"\1 dot \2 ", unicodedata.normalize("NFD", text))
    )


def _arcseconds(match: re.Match[str]) -> str:
    # "1.″3" is one point three seconds of arc, with its unit over the decimal point.
    return "." if "." in match.group(0) else "″"


def expand_mid_sentence_etc(text: str) -> str:
    """Say the "etc." whose stop ends nothing, before anything reads it as ending a sentence."""
    return _ETC_MID_SENTENCE.sub("and so on", text)


def _greek_index(match: re.Match[str]) -> str:
    from mimem.verbalize.numbers import digits_to_words, number_to_words

    letter, index = match.groups()
    if letter in _DELTAS:
        return f" {letter} {index}"
    # "θ002" names a crystal plane, and its zeros are part of the name.
    named = index.isdigit() and index.startswith("0")
    words = digits_to_words(index) if named else number_to_words(index)
    # In words already, so that "β1 m" cannot become "beta one metre".
    return f" {GREEK[letter]} {words} "


def verbalize_indices(text: str) -> str:
    """Rule SYM-01: say a subscript, do not drop its marker and strand the index."""
    text = _GREEK_INDEX.sub(_greek_index, text)
    return SUB_SUPER_RE.sub(
        _index_words,
        text,
    )


def _index_words(match: re.Match[str]) -> str:
    symbol, marker, index = match.groups()
    if marker == "_":
        return f"{symbol} sub {index}"
    named = {"2": "squared", "3": "cubed"}.get(index)
    return f"{symbol} {named}" if named else f"{symbol} to the power {index}"


def verbalize_symbols(text: str, *, lexicon: dict[str, str] | None = None) -> str:
    """Turn every non-letter that carries meaning into words, and drop the rest."""
    if lexicon:
        text = apply_lexicon(text, lexicon)

    text = normalize(text)
    text = _MATH_PLACEHOLDER.sub("a quantity", text)

    for pattern, replacement in ABBREVIATIONS.items():
        text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)

    for symbol, word in GREEK.items():
        text = text.replace(symbol, f" {word} ")
    for symbol, word in OPERATORS.items():
        text = text.replace(symbol, word)

    text = text.translate({ord(c): " " for c in DROP_CHARS})

    # Dashes: an em dash is a spoken pause, a hyphen inside a word is not.
    text = re.sub(r"\s*[–—]\s*", " — ", text)
    text = re.sub(r"(?<=\s)-(?=\s)", " — ", text)

    text = _REPEATED_PUNCT.sub(r"\1", text)
    text = _SPACE_BEFORE_PUNCT.sub(r"\1", text)
    text = _WHITESPACE.sub(" ", text)
    return text.strip()


#: The Unicode private use area. A font may put anything at all in it, and what it puts there is
#: knowable only from the font -- which is gone by the time the text reaches us. Two corpus
#: papers carry them: ACS sets the double bond of a carbonyl at U+E0C8, so "O-(C=O)-O" arrives
#: as "O-(C\ue0c8O)-O", and an em dash at U+E0D5, so a title reads
#: "Inhomogeneities\ue0d5Nanoscale to Mesoscale\ue0d5on the Durability".
#:
#: They become a space rather than a guess. Eight ``TTS-01`` errors in one paper were the first
#: of these, and a speech engine has nothing to say about a character with no meaning; but a
#: mapping inferred from two PDFs would be asserting something about every font that uses the
#: range, and the two observed code points do not even agree on what kind of thing they are.
PRIVATE_USE = re.compile(r"[\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]")


def drop_private_use(text: str) -> str:
    """Replace private-use characters with a space, leaving nothing unspeakable behind."""
    return PRIVATE_USE.sub(" ", text)
