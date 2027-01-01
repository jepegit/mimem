"""Remove or rewrite citations, identifiers and cross-references (rules CIT-*, NUM-05).

Inline citations are the clearest case of extraneous processing in a scientific paper. A
parenthetical with two references is around four seconds of pure noise, several times per
paragraph, and a listener cannot act on any of it. Under the coherence principle the default is
to delete them outright; attribution survives only when the identity of the source is part of
the argument, and then in a form a person would say out loud.

Identifiers -- DOIs, arXiv IDs, URLs, ISBNs -- are never spoken under any setting.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from mimem.config import CitationVerbosity


@dataclass(frozen=True)
class CitationMarks:
    """Which ambiguous citation styles the paper as a whole was seen to use.

    Digits welded to a word, and numbers in round brackets, are references in one paper and data
    in the next. One sentence cannot tell, so this is decided once per document, by
    :func:`mimem.render.narrate.citation_marks`.
    """

    superscript: bool = False
    #: The highest reference number cited as "(12)"; 0 when the paper does not cite that way.
    last_round_reference: int = 0


NO_MARKS = CitationMarks()

#: Bracketed numeric citations: [1], [1,2], [1-3], [1, 2-4].
NUMERIC_CITATION = re.compile(r"\[\s*\d+(?:\s*[-–,;]\s*\d+)*\s*\]")

#: "(Main theorem, cf. [12])": without the number the "cf." points at nothing.
_POINTING_AT_CITATION = re.compile(rf",?\s*\bcf\.\s*{NUMERIC_CITATION.pattern}(?=\s*[).,;])")

#: "D. J." in front of a surname, as astronomy journals cite.
_INITIALS = r"(?:[A-ZÅÄÖØÆ]\.[\s-]?)*"
#: "2015", "2015b", "2015b,c".
_YEAR = r"(?:19|20)\d{2}(?:[a-z]\b(?:\s*,\s*[a-z]\b)*)?"
_CITATION_BODY = (
    r"\s*(?:(?:e\.g\.|see|cf\.|i\.e\.)[,.]?\s*)?"
    + _INITIALS
    + r"[A-ZÅÄÖØÆ][\w'’-]+(?:\s*(?:\bet\s+al\.?|\band\b|&|,)\s*"
    + _INITIALS
    + r"[A-ZÅÄÖØÆ]?[\w'’-]*)*"
    r"[,.]?\s*" + _YEAR + r"(?:\s*[;,]\s*[^()\[\]]{0,80}?" + _YEAR + r")*\s*"
)

#: Author-year citations, with or without a leading signal phrase. In square brackets too, which
#: is how most machine-learning papers set them: "[Berg et al., 2024]" was read out with its year.
AUTHOR_YEAR_CITATION = re.compile(rf"\({_CITATION_BODY}\)|\[{_CITATION_BODY}\]")

#: A year in parentheses left over after an author name was spoken: "Peled (1979)".
TRAILING_YEAR = re.compile(r"\s*\(\s*(?:19|20)\d{2}[a-z]?\s*\)")

#: Several years, or a year and a place in the source: "Berg (1990, 1991)", "Berg et al. (2015b,
#: c)", "Berg et al. (2025, Table 3)". Only after a name, because "two seasons (2013, 2014)" is
#: something the paper says.
TRAILING_YEARS = re.compile(
    r"(?P<name>(?:\b[A-ZÅÄÖØÆ][\w'’-]+|\bal\.))\s*[(\[]\s*(?:19|20)\d{2}[a-z]?"
    r"(?:\s*[,;]\s*(?:(?:19|20)\d{2}[a-z]?|[a-z]))*"
    r"(?:\s*[,;]\s*(?:Tables?|Fig(?:ure|s)?|Sect?(?:ion)?s?|Appendix|Chapter|Ch|pp?|Eqs?)\b\.?"
    r"[^()\[\]]{0,30})?\s*[)\]]"
)

#: "(Appendix C.3)": a place the listener cannot turn to, like a section, and as an aside it says
#: nothing else.
APPENDIX_ASIDE = re.compile(
    r"\s*[(\[]\s*(?:see\s+)?(?:also\s+)?(?:Appendix|Appendices|App\.)\s+[A-Z]\d?(?:\.\d+)*"
    r"(?:\s*(?:[-–,]|and|&)\s*(?:Appendix\s+)?[A-Z]\d?(?:\.\d+)*)*\s*[)\]]"
)

DOI = re.compile(r"\b(?:doi:\s*|https?://(?:dx\.)?doi\.org/)?10\.\d{4,9}/[-._;()/:\w]+", re.I)
ARXIV = re.compile(r"\barxiv\s*:?\s*\d{4}\.\d{4,5}(?:v\d+)?\b", re.I)
URL = re.compile(r"\b(?:https?://|www\.)\S+")
EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b")
ISBN = re.compile(r"\bISBN[- ]?(?:13|10)?:?\s*[\d-]{10,17}\b", re.I)

#: "as shown in Figure 4b", "see Table 2", "Eq. (3)" -- meaningless without the page in front
#: of you (rule STR-08). Rewritten rather than deleted, so the sentence still stands up.
#:
#: The number is dotted because section numbers are: "Section 2.1.4" used to match only its
#: "Section 2", leaving the sentence to say "corresponding to.1.4" out loud. A partial match is
#: worse than no match at all here -- an untouched cross-reference is merely useless, and a
#: half-eaten one is a number the listener will try to make sense of. ``\.\d`` requires a digit
#: after the dot, so a reference ending a sentence ("in Figure 4. The next result...") still
#: stops at the 4.
#: The leading bracket and the ``see`` are one shape: "(see Figure 1a)". Without them the
#: pattern started at "Figure" and left "(see " behind, which the punctuation tidy-up below then
#: reduced to a sentence ending in the word "see" -- "the interlayer distance see." -- in every
#: paper that uses the parenthetical aside, which is most of them.
#: How a table is numbered. Arabic, optionally with a supplementary "S", a decimal part and a
#: panel letter -- or **Roman**, which is how most journals number their tables: "see Table I",
#: "confirm this trend (see Table II)". Five of one paper's eight ``STR-08`` errors were the
#: Roman half, read out as an instruction the listener cannot follow.
#:
#: A bare Roman numeral is never matched: the label has to come first, so the "I" in "I show"
#: is never a table.
_REFERENCE_NUMBER = r"S?\d+(?:\.\d+)*[a-z]?|[IVXLC]{1,6}\b"


#: "Fig. 2(a)", "Figure 4(c, d)": the panel, in brackets of its own. Left behind, it was read
#: out as ", a," with nothing for it to belong to.
_PANEL = r"(?:\s?\([a-z](?:\s*[-–,]\s*[a-z])*\))?"

CROSS_REFERENCE = re.compile(
    r"\(?\s*\b(?:as\s+)?"
    r"(?:see|shown|seen|illustrated|summari[sz]ed|listed|given|presented|reported)?\s*"
    r"\b(?:in|by)?\s*"
    r"\(?\b(?:Fig(?:ure|s?)?|Tables?|Schemes?|Eq(?:uation|s?)?|Sect(?:ion)?s?|Ref(?:s?|erence)?)\.?\s*"
    r"(?:"
    + _REFERENCE_NUMBER
    + r")"
    + _PANEL
    + r"(?:\s*(?:[-–,]|and)\s*(?:"
    + _REFERENCE_NUMBER
    + r")"
    + _PANEL
    + r")*\)?",
    re.IGNORECASE,
)

#: "as shown in the figure", "see the table above" -- the same instruction as a numbered
#: cross-reference and just as unfollowable, but with no number for the pattern above to anchor
#: on. STR-08 catches these in the finished audio; this is what stops them getting there.
BARE_CROSS_REFERENCE = re.compile(
    r",?\s*(?:"
    r"\b(?:as\s+)?(?:shown|seen|illustrated|summari[sz]ed|listed|given|presented|depicted)"
    r"\s+(?:in|by)\s+the\s+(?:figure|table|plot|graph|chart|scheme|diagram|panel|equation)s?"
    r"(?:\s+(?:above|below|opposite))?"
    # "see Figure" with nothing after it. Left behind by an earlier pass -- a number that was
    # a page label, or a reference the column break took away -- and, in one paper, promoted
    # into a *concept*: "What did they report for see Figure?"
    r"|\(?\s*\bsee\s+(?:the\s+)?"
    r"(?:Fig(?:ure|s)?|Tables?|Schemes?|Eq(?:uation|s)?|Sect(?:ion)?s?)\b\.?\s*\)?"
    r")",
    re.IGNORECASE,
)

#: A figure that is the *subject* of its sentence: "Figure 6 exemplifies how...", "Table 2 lists".
#:
#: Rule ``FIG-04`` says a reference is rewritten so that no figure number is spoken -- and this
#: is the shape that has to be rewritten rather than removed. Deleting it takes the subject out
#: of the sentence and leaves a verb-initial fragment, which is not a hypothetical: "exemplifies
#: how transfer learning combined with Shapley additive explanations analysis..." was in the
#: audio track of a real paper, spoken exactly like that.
#:
#: Only at a sentence boundary, and only when a verb follows. Mid-sentence the reference is an
#: aside and :data:`CROSS_REFERENCE` is right to delete it.
SUBJECT_REFERENCE = re.compile(
    r"(?:(?<=^)|(?<=[.!?]\s)|(?<=[.!?]\s\s))"
    r"(?P<label>Fig(?:ure|s)?|Figures|Tables?|Schemes?|Sect(?:ion)?s?)\.?\s*"
    r"(?P<number>\d+(?:\.\d+)*[a-z]?"
    + _PANEL
    + r"(?:\s*(?:[-–,&]|,?\s*\band\b)\s*\d+(?:\.\d+)*[a-z]?"
    + _PANEL
    + r")*)\s+"
    r"(?=[a-z])",
    re.IGNORECASE,
)

#: "In the next section, we will discuss..." A section has no page to turn to in audio, and
#: STR-08 fails the build for saying so. The same words :func:`_as_subject` uses for a numbered
#: section, and for the same reason: they claim no direction. Rewritten rather than deleted,
#: because "as discussed in the previous section" leaves nothing to stand on without it.
NEIGHBOUR_SECTION = re.compile(
    r"\bin\s+the\s+(?:previous|preceding|following|next)\s+(?:chapter|section)s?\b"
    r"(?:\s+of\s+th(?:e|is)\s+(?:paper|article|review|work|study|thesis))?",
    re.IGNORECASE,
)

#: A small word the *paper* put in front of punctuation: "the regime the cell operates in.",
#: "as you can see, ...", "thickens and, in time, cracks". The tidy-up at the end of
#: :func:`verbalize_citations` deletes exactly this shape, because a removed reference leaves it
#: behind -- and it could not tell the two apart, so "held together by." was spoken as "held
#: together." in papers with no reference anywhere near. Before anything is removed is the only
#: moment the difference is visible, so that is when these are marked.
#:
#: A colon in front of an address is the exception: "available at: https://..." loses the
#: address, and then the "at" is debris after all.
_AUTHORS_OWN = re.compile(
    r"(?<=\s)(?=(?:in|to|by|at|of|from|see|per|and|or)\s*"
    r"(?:[.,;)]|:(?!\s*(?:https?:|www\.|doi|arxiv|isbn|\S+@))))",
    re.IGNORECASE,
)

#: A Unicode noncharacter, so it cannot be in the text already. It goes in front of the word,
#: where it stops the tidy-up's leading whitespace from matching and nothing else notices it.
_KEEP = "\ufdd0"

_ET_AL = re.compile(r"\bet\s+al\.?", re.IGNORECASE)


def _recapitalise(text: str, original: str) -> str:
    """Restore a capital that a removal took away, and only then.

    "In Figure 3, capacity falls" becomes "Capacity falls", because an engine reads a lower-case
    opening as a continuation of whatever came before it. But this module is also called on
    *fragments* -- a clause lifted out of a sentence, which was lower-case to begin with and
    should stay that way. So the test is not "does it start lower-case", it is "did it start
    upper-case and stop".
    """
    if not text or not original:
        return text
    if original[:1].isupper() and text[:1].islower():
        text = text[0].upper() + text[1:]
    # "6.2 kg vs. only 1.5 kg" became "versus Only": the stop belongs to the abbreviation.
    stop = r"((?<!\bvs)(?<!\bca)(?<!\bcf)(?<!\bi\.e)(?<!\be\.g)[.!?]\s+)([a-z])"
    return re.sub(stop, lambda m: m.group(1) + m.group(2).upper(), text)


def _as_subject(match: re.Match[str]) -> str:
    """ "Figure 6 exemplifies" -> "The figure exemplifies"; the plural stays plural.

    A *section* gets a different noun. "The section" would point at something the listener cannot
    navigate to, which is what ``STR-08`` exists to prevent, and the paper's own numbering does
    not match the parts mimem counts out loud. "Another part of the paper" claims no direction,
    which matters because the reference may point forwards or back and this cannot tell which.
    """
    label = match.group("label").lower().rstrip(".")
    several = re.search(r"\d\D*(?:[-–,&]|\band\b)\s*\d", match.group("number")) is not None
    if label.startswith("sect"):
        # "Sections 3 and 4 prove" was "Another part of the paper and four prove".
        return "Other parts of the paper " if several else "Another part of the paper "
    plural = several or (label.endswith("s") and label != "figures")
    noun = (
        "table"
        if label.startswith("table")
        else "scheme"
        if label.startswith("scheme")
        else "figure"
    )
    return f"The {noun}s " if plural else f"The {noun} "


def _attribute(match: re.Match[str]) -> str:
    """Rewrite an author-year citation as something a person would say."""
    inner = match.group(0).strip("()[]").strip()
    year = re.search(r"(19|20)\d{2}", inner)
    names = inner[: year.start()] if year else inner
    names = re.sub(r"[,;]\s*$", "", names).strip(" ,.;")
    names = _ET_AL.sub("and colleagues", names)
    if not names:
        return ""
    return f" ({names})" if not year else f" (a {year.group(0)} study by {names})"


#: Superscript reference markers, which arrive from the PDF as ordinary digits welded to the
#: end of a word or a sentence: "cold-start conditions4." and "sold vehicles.1 Tesla".
#:
#: Three guards keep this from eating real numbers:
#:
#: * the digits must be followed by whitespace or punctuation, so "H2O" is untouched;
#: * the letter in front must be **lower case**, because a designation ends in a capital --
#:   "NMC811" and "LiFePO4" survive, "conditions4" does not;
#: * the word in front is checked against the unit lexicon, so the exponent in "cm2" survives.
#: A run of citation numbers. The separator may be a comma, a dash, **or a space**: superscript
#: digits carry no punctuation of their own, so whether the comma survives extraction is a
#: property of the PDF and not of the citation. Across twelve papers "materials.4 8",
#: "graphite.9 11" and "materials.19,21 23" all appeared, and only the third was being stripped
#: -- the other two left a bare digit in the audio track, which is 68 of 154 ``NUM-02`` failures.
_RUN = r"\d{1,3}(?:\s*[,–-]\s*\d{1,3}|\s+\d{1,3})*"

#: The lookbehind admits ``Å`` and ``Ω`` beside the lower-case letters. They are unit symbols,
#: they are the only capitals that are, and a marker welded to one -- "an expansion to ca. 4.15
#: Å44 while the second causes" -- was reaching the audio as a quantity. Every other capital
#: stays out, because a capital before a digit is a designation: ``NMC811``, ``LiFePO4``, ``H2O``.
#: A stop after the run must not be a decimal point: "Model3.8-27B" lost its 3, and then its 8-2.
_SUPERSCRIPT_AFTER_WORD = re.compile(rf"(?<=[a-zÅΩ])({_RUN})(?=[\s,;:)]|\.(?!\d)|$)")

#: The letter in the lookbehind is what keeps a decimal safe. ``(?<=[.!?])`` alone matches the
#: "5 3" in "0.5 3 times", because the point of a decimal is also a full stop to a regex; a
#: sentence-ending period has a letter in front of it and a decimal point has a digit.
#:
#: **Any** letter, not a lower-case one. Requiring lower case was the first attempt and it
#: silently stopped stripping after an acronym -- "a stable SEI.26,27 Significant" kept its
#: citation, which is a sentence ending in exactly the way a chemistry paper's sentences do.
#: It cost seventeen new failures on one paper and thirteen on another before the corpus run
#: showed it.
#: A marker is never followed by a letter, and that is the whole lookahead. The first version
#: asked for a capital -- ``(?=\s+[A-Z(]|$)`` -- and so missed every marker that ends a clause
#: rather than a sentence: "on the electrodes.52-55." is followed by its full stop, and
#: "electrodes.52-55 in one line" continues in lower case. Both reached the audio.
#:
#: Dropping the lookahead altogether was the next version and it was worse: "LiNi.5Co.2Mn.3O2"
#: is a letter, a stop and a run three times over, and the NMC-532 cathode lost its subscripts
#: in the one paper that is *named* after it. A digit welded to the letter that follows it is a
#: subscript; a marker always has whitespace or punctuation after it.
#:
#: What makes the rest safe is the *lookbehind*: a letter, a stop, and digits **with no space
#: between them** is not a shape prose has. "Fig. 3" and "Ref. 12" have the space and never
#: match; a decimal has a digit before its point and never matches either.
#:
#: The brackets, commas and quotation marks are for a marker that follows a parenthetical or a
#: quotation: "(LEDC).31", "carbonates),.17" and a simplified "falling cards model".25 all put
#: something between the last letter and the stop. It is a *run*, because parentheticals nest:
#: "in N-Methylpyrrolidone (Aldrich)).19" closes two of them at once, and matching a single one
#: was still one short.
#:
#: They are consumed and put back rather than looked behind, because a lookbehind in Python has
#: to be a fixed width and a run of them is not.
_SUPERSCRIPT_AFTER_STOP = re.compile(
    rf"(?P<before>[A-Za-z][)\],\"'”’]*[.!?])(?P<run>{_RUN})(?![A-Za-z\d])"
)

#: A marker the PDF adapter kept superscript because the font said so. It needs no evidence from
#: the rest of the document, and has to go before normalization folds it onto plain digits.
_MARKED_CITATION = re.compile(r"(?<=[.,;:])\s*[⁰¹²³⁴⁵⁶⁷⁸⁹]+(?:\s*[,–-]\s*[⁰¹²³⁴⁵⁶⁷⁸⁹]+)*")


def strip_marked_citations(text: str) -> str:
    """Remove the reference markers that arrived as superscript digits (rule CIT-01)."""
    return _MARKED_CITATION.sub("", text)


#: Below this many markers, the pattern is more likely to be data than a citation style.
MIN_SUPERSCRIPT_EVIDENCE = 10

_WORD_BEFORE = re.compile(r"([A-Za-zΩµμÅ]+)$")


def count_superscript_citations(text: str) -> int:
    """How many superscript reference markers this text appears to contain."""
    marked = len(_MARKED_CITATION.findall(text))
    return (
        marked
        + len(_SUPERSCRIPT_AFTER_STOP.findall(text))
        + sum(1 for m in _SUPERSCRIPT_AFTER_WORD.finditer(text) if not _is_no_marker(text, m))
    )


def _is_formula_subscript(text: str, match: re.Match[str]) -> bool:
    """Is this run the subscript of a compound, rather than a reference marker?

    ``AlCl3`` and ``conditions4`` are the same shape to the pattern -- digits welded to a
    lower-case letter -- and the second is a citation. The difference is whether the letters
    spell out element symbols.

    Two groups minimum, for the reason :data:`~mimem.verbalize.formulas.MIN_GROUPS` gives: a
    single symbol is a word about an element far more often than it is a compound, and "Li" and
    "Bi" and "In" are also how a paper writes an author's name.
    """
    from mimem.verbalize.formulas import MIN_GROUPS, element_groups

    word = _WORD_BEFORE.search(text[: match.start()])
    return bool(word and element_groups(word.group(1)) >= MIN_GROUPS)


def _is_variable(text: str, match: re.Match[str]) -> bool:
    """Is this the index of a one-letter variable: ``x2``, ``f1``?

    In a paper of mathematics there are enough of these to pass for a citation style, and
    every one was deleted: "d1 = 2 d2" was read as "d equals two d".
    """
    word = _WORD_BEFORE.search(text[: match.start()])
    return bool(word and re.fullmatch(r"[a-z]", word.group(1)))


def _is_no_marker(text: str, match: re.Match[str]) -> bool:
    return (
        _is_unit_exponent(text, match)
        or _is_formula_subscript(text, match)
        or _is_variable(text, match)
    )


def _is_unit_exponent(text: str, match: re.Match[str]) -> bool:
    """Is this run the exponent of the unit in front of it, rather than a reference marker?

    Two conditions, and the second is what was missing. ``cm2`` is square centimetres, so the
    word in front must be a unit -- but ``Å44`` is angstroms *and a citation*, because a unit
    exponent is a single digit. Nothing is raised to the forty-fourth power in a battery paper.
    """
    from mimem.verbalize.units import MAX_UNIT_EXPONENT, is_unit

    run = match.group(1)
    if not run.isdigit() or len(run) > 1 or int(run) > MAX_UNIT_EXPONENT:
        return False
    word = _WORD_BEFORE.search(text[: match.start()])
    return bool(word and is_unit(word.group(1)))


def strip_superscript_citations(text: str) -> str:
    """Remove superscript reference markers (rule CIT-01).

    Applied only when the document as a whole shows the style -- see
    :data:`MIN_SUPERSCRIPT_EVIDENCE`. A single stray digit after a word is far more likely to be
    a typo or a variable than a citation, and deleting it would be silent corruption.
    """
    text = _SUPERSCRIPT_AFTER_STOP.sub(r"\g<before>", text)
    return _SUPERSCRIPT_AFTER_WORD.sub(
        lambda m: m.group(0) if _is_no_marker(text, m) else "",
        text,
    )


#: Numbers alone in round brackets: "(38, 39)", "(8-10,40)". The PDF text layer often loses the
#: space on either side, and the one after the full stop that follows.
_ROUND_NUMBERS = re.compile(
    r"\s*\((?P<run>\s*\d{1,3}(?:\s*[-–,;]\s*\d{1,3})*\s*)\)(?P<stop>[.,;:]?)(?P<next>[^\W\d_]|\()?"
)

#: What a reference follows: a word, perhaps with digits in it ("F1"), or a closing bracket or
#: quotation mark. A list item "(2)" follows a colon or a semicolon, and a count often follows a
#: bare number: "12% (35)".
_CITED = re.compile(r"(?:[^\W\d_][\w.-]*(?<![.-])|\bal\.|[)\]\"'”’])$")

#: Words that say the brackets hold something else: a list item, an equation, or data.
_NOT_CITED = re.compile(
    r"\b(?:and|or|equations?|eqs?|reactions?|steps?|ages?|aged|years?|range|median|mean)$", re.I
)

#: "It follows from (3) that": without the number the sentence falls apart. Before a stop, as in
#: "reported in (10).", the preposition is tidied away with it.
_LEANS_ON_NUMBER = re.compile(r"\b(?:by|from|in|of|see|to|with)$", re.I)

#: A longer range is data: nobody cites "(18-65)".
MAX_REFERENCE_RANGE = 15

#: What makes round brackets a citation style: at least this many different numbers, most of the
#: numbers up to the highest, and several lists or ranges. Numbered equations have the first two
#: and not the third. Counts in a table of data have the third and not the second. A paper that
#: also cites in square brackets, at least half as often, means something else by the round ones.
MIN_ROUND_REFERENCES = 10
MIN_ROUND_COVERAGE = 0.7
MIN_ROUND_LISTS = 3


def _round_reference(match: re.Match[str]) -> list[int]:
    """The references this bracket cites, or an empty list when it holds something else."""
    before = match.string[: match.start()]
    if not _CITED.search(before[-40:]) or _NOT_CITED.search(before[-40:]):
        return []
    if not match["stop"] and _LEANS_ON_NUMBER.search(before[-40:]):
        return []
    cited: list[int] = []
    for part in re.split(r"[,;]", match["run"]):
        ends = [int(n) for n in re.split(r"[-–]", part)]
        if len(ends) > 2 or ends[-1] - ends[0] > MAX_REFERENCE_RANGE:
            return []
        cited.extend(range(ends[0], ends[-1] + 1) if len(ends) == 2 else ends)
    # References are listed in order, and a coordinate pair often is not.
    return cited if cited and cited[0] > 0 and cited == sorted(set(cited)) else []


def find_round_references(texts: Iterable[str]) -> int:
    """The highest reference number a paper cites as "(12)", or 0 if that is not its style."""
    numbers: set[int] = set()
    lists = square = brackets = 0
    for text in texts:
        square += len(NUMERIC_CITATION.findall(text))
        for match in _ROUND_NUMBERS.finditer(text):
            cited = _round_reference(match)
            numbers.update(cited)
            brackets += bool(cited)
            lists += len(cited) > 1
    if lists < MIN_ROUND_LISTS or 2 * square >= brackets:
        return 0
    last = 0
    for count, number in enumerate(sorted(numbers), start=1):
        if count >= MIN_ROUND_REFERENCES and count / number >= MIN_ROUND_COVERAGE:
            last = number
    return last


def strip_round_references(text: str, last: int) -> str:
    """Remove "(38, 39)" from a paper that cites up to ``last`` this way (rule CIT-01)."""

    def removed(match: re.Match[str]) -> str:
        cited = _round_reference(match)
        if not cited or cited[-1] > last:
            return match.group(0)
        return match["stop"] + (f" {match['next']}" if match["next"] else "")

    return _ROUND_NUMBERS.sub(removed, text)


def strip_identifiers(text: str) -> str:
    """Remove things that must never be spoken (rule NUM-05)."""
    for pattern in (URL, DOI, ARXIV, ISBN, EMAIL):
        text = pattern.sub("", text)
    return text


def verbalize_citations(
    text: str,
    *,
    verbosity: CitationVerbosity = CitationVerbosity.SUPPRESS,
    drop_cross_references: bool = True,
    marks: CitationMarks = NO_MARKS,
) -> str:
    """Apply the citation policy to a piece of text.

    The order inside here matters. Parenthetical citations go first, because they contain
    "et al." themselves; the bare in-prose "et al." is expanded next; and only then are
    superscript markers stripped. That sequence is what catches "Heimes et al.24", where the
    marker sits after a full stop and so needs the expansion to "and colleagues" to have
    happened before the lower-case-letter guard can see it.
    """
    original = text
    text = _AUTHORS_OWN.sub(_KEEP, text)
    text = strip_identifiers(text)

    text = APPENDIX_ASIDE.sub("", text)
    if verbosity is CitationVerbosity.ATTRIBUTED:
        text = AUTHOR_YEAR_CITATION.sub(_attribute, text)
        text = TRAILING_YEAR.sub(lambda m: f" in {m.group(0).strip(' ()')}", text)
    else:
        text = AUTHOR_YEAR_CITATION.sub("", text)
        text = TRAILING_YEAR.sub("", text)
        text = TRAILING_YEARS.sub(r"\g<name>", text)

    # "Gorsch et al. compare ..." is a citation fragment in running prose, and CIT-01 forbids
    # it in the audio track whatever the verbosity setting.
    text = _ET_AL.sub("and colleagues", text)

    if marks.superscript:
        text = strip_superscript_citations(text)

    text = _POINTING_AT_CITATION.sub("", text)
    text = NUMERIC_CITATION.sub("", text)
    if marks.last_round_reference:
        text = strip_round_references(text, marks.last_round_reference)
    if drop_cross_references:
        # Rewrite before deleting. A subject-position reference matches CROSS_REFERENCE too, and
        # whichever runs first decides whether the sentence keeps a subject.
        text = SUBJECT_REFERENCE.sub(_as_subject, text)
        text = CROSS_REFERENCE.sub("", text)
        text = BARE_CROSS_REFERENCE.sub("", text)
        text = NEIGHBOUR_SECTION.sub(
            lambda m: ("E" if m.group(0)[0] == "I" else "e") + "lsewhere in the paper", text
        )

    # Tidy the punctuation the removals left behind: " ." and doubled spaces and "( )".
    text = re.sub(r"\(\s*\)", "", text)
    # And the preposition, which is the part a reader would notice. Deleting "Section 2.1.4"
    # from "corresponding to Section 2.1.4, where..." leaves "corresponding to, where..." --
    # grammatical debris that a speech engine reads out with a straight face. The preposition
    # only ever belonged to the reference, so it goes with it. One the paper wrote itself was
    # marked by :data:`_AUTHORS_OWN` before the removals, and stays.
    text = re.sub(
        r"\s+\b(?:in|to|by|at|of|from|see|per)\b\s*(?=[.,;:)])", "", text, flags=re.IGNORECASE
    )
    # ...and the coordinator, for the same reason and by the same shape. "The results are
    # given in Table III and Figure 4" loses both references and is left as "the results
    # are and."
    text = re.sub(r"\s+\b(?:and|or)\b\s*(?=[.,;:)])", "", text, flags=re.IGNORECASE)
    text = text.replace(_KEEP, "")
    text = re.sub(r"\s+([.,;:!?])", r"\1", text)
    # A removal at the start of a sentence leaves the comma that separated it from the rest.
    text = re.sub(r"^\s*,\s*", "", text)
    text = re.sub(r"([.!?])\s*,\s*", r"\1 ", text)
    if marks.superscript:
        # **A second pass, deliberately.** Deleting a cross-reference exposes markers the first
        # pass could not see: "(see Figure 5).54" has a bracket where the sentence's last letter
        # should be, and only becomes "electrodes.54" once the reference is gone and the space
        # it left has been closed up -- which is why this sits after the tidy-up and not beside
        # the deletion that caused it.
        #
        # The earlier pass is not thereby redundant: the lower-case guard in
        # :data:`_SUPERSCRIPT_AFTER_WORD` has to see the text before "et al." becomes "and
        # colleagues", or the marker in "Heimes et al.24" loses the letter in front of it.
        text = strip_superscript_citations(text)

    text = _recapitalise(text, original)
    text = re.sub(r"([(\[])\s+", r"\1", text)
    text = re.sub(r"\s{2,}", " ", text)
    return text.strip()
