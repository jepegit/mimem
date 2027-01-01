"""Inline mathematics, said the way a lecturer says it (rules MTH-02, MTH-03, SYM-01).

A page of theorems is full of formulas that are short enough to say, and the passes that read
ordinary prose took them apart. ``u(t)`` was "u, t," because a bracket is an aside in prose;
``H(T)`` was "H, or T," because a capital in brackets is an acronym; ``[0, T]`` lost the word that
makes it an interval; ``(5.5)`` was "five point five" and not an equation. So this runs before
those passes and rewrites notation into words while the brackets still say what it is.

The phrasing is ClearSpeak's -- "u of t", "x over two" -- as the knowledge base recommends in
section 5.2. It is ambiguous in places, and ``study.md`` keeps the formula itself.

The second half is :func:`is_dense`: a sentence that is mostly symbols cannot be followed by ear
however well each one is said, so the planner points to the written notes instead.

**Every pattern is narrow on purpose.** Battery papers write "Fe(s)", "phase A (NMC)", "W/m2" and
"[12, 15]", and none of those is mathematics. Where the notation alone cannot tell, the text is
left for the later passes.
"""

from __future__ import annotations

import re
import unicodedata

from mimem.verbalize.formulas import ELEMENTS, element_groups
from mimem.verbalize.numbers import number_to_words
from mimem.verbalize.units import is_unit

_GREEK = "α-ωΑ-Ω"

#: A symbol as it comes out of a PDF: a letter with its index welded on. A second Latin letter is
#: an index only when it is one that authors count with, or "on" and "at" would be symbols.
_SYMBOL = (
    rf"(?:[A-Za-z](?:[ijknm]|\d{{1,2}}|[{_GREEK}])?|[{_GREEK}]{{1,3}}(?:\d{{1,2}}|[a-z])?)"
    r"(?:\s?′{1,3}(?:\s?[ijk](?![A-Za-z]))?)?"
)
_POWER = r"(?:\s?\^\{?[-−]?\w{1,3}\}?)"
#: The start of a symbol or number, and not the middle of something longer.
_START = r"(?<![\w.^_/])"

#: Two-letter words that the pattern above would take for a symbol with an index.
_WORDS = frozenset({"am", "an", "in", "on", "en", "un", "nm", "mm", "km", "cm", "um", "pm", "ok"})

#: Words that this module itself puts into a formula, or that stand in one in the source.
_SPOKEN = frozenset(
    {
        "from",
        "order",
        "ln",
        "the",
        "exp",
        "tilde",
        "sin",
        "to",
        "value",
        "tanh",
        "of",
        "minus",
        "cos",
        "and",
        "quantity",
        "tan",
        "dot",
        "absolute",
        "plus",
        "min",
        "bar",
        "max",
        "cosh",
        "given",
        "norm",
        "over",
        "hat",
        "sinh",
        "cubed",
        "times",
        "log",
        "squared",
    }
)
_NAMED = r"(?:log|ln|exp|sin|cos|tan|sinh|cosh|tanh|max|min|sup|inf)"

_ALLOWED = re.compile(rf"[\w\s.,;+\-−–·⋅×*/^′√∂∞±|{{}}{_GREEK}]+")
_OPERATOR = re.compile(r"[+\-−–·⋅×*/±]|\b(?:over|plus|minus|times)\b")
_RELATION = "=≈<>≤≥≠≪≫≡∼∈∉"


def is_notation(text: str) -> bool:
    """Is this made of symbols and numbers only? "t + 2π" is, "see below" and "Ni, Co" are not."""
    if not _ALLOWED.fullmatch(text):
        return False
    for word in re.findall(r"[A-Za-z]{2,}", text):
        if word in _SPOKEN:
            continue
        if word in _WORDS or word in ELEMENTS or not re.fullmatch(r"[A-Za-z][ijknmtd]", word):
            return False
    return True


# -- functions -----------------------------------------------------------------------------

_CALL = re.compile(
    rf"(?P<name>(?<![A-Za-z.])(?<!\d){_NAMED}|{_START}{_SYMBOL})(?P<gap>\s?)\((?P<args>[^()]{{1,80}})\)"
)
_PHASES = frozenset({"s", "l", "g", "I", "V", "X"})


def _is_call(match: re.Match[str]) -> bool:
    """Is "f(x)" a function of x, and not a label, a state of matter or an aside?"""
    name, args = match["name"], match["args"].strip()
    if re.fullmatch(_NAMED, name):
        return is_notation(args)
    if name in _WORDS or (len(name) == 2 and name in ELEMENTS) or not is_notation(args):
        return False
    if name in ELEMENTS and args in _PHASES:
        return False  # "C(s)" is solid carbon
    after = match.string[match.end() :].lstrip()[:1]
    before = match.string[: match.start()].rstrip()[-1:]
    in_formula = bool(after and after in _RELATION + "+−-/·)|") or bool(
        before and before in _RELATION + "+−-/·→↦(|"
    )
    if re.fullmatch(r"[\d.]+", args) and args != "0":
        # "O(12)" is an atom in a crystal and "B (2019)" a year.
        return name not in ELEMENTS and in_formula and not match["gap"]
    if re.search(r"\d\.\d|±", args) or (match["gap"] and re.match(r"[1-9]", args)):
        return False  # "r (0.5σ)" and "sample G3 (185 ± 6 µm)" state a value
    if match["gap"]:
        # "at 5 V (x)", "a (b)": only inside a formula is a bracket after a space an argument.
        number_before = re.search(r"\d\s?$", match.string[: match.start()])
        if number_before or name in {"a", "A", "I"}:
            return False
        return in_formula or args == "0"
    return True


def _is_factor(name: str, args: str) -> bool:
    """Is "κ(1 + x)" a product? Notation does not say, so this goes by what authors write.

    A number first, or a Greek coefficient before a sum that is not about time or place.
    """
    if re.fullmatch(_NAMED, name) or not re.search(r"\S\s*[+\-−–]\s*\S", args):
        return False
    return bool(re.match(r"\d", args)) or (
        re.match(rf"[{_GREEK}]", name) is not None and re.match(r"[txrsz]", args) is None
    )


def _said_list(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _call(match: re.Match[str]) -> str:
    if not _is_call(match):
        return match.group(0)
    name, args = match["name"], match["args"].strip()
    if _is_factor(name, args):
        return f"{name} times the quantity {args},"
    if name == "O" and not args.isdigit():
        return f"order {args}"
    parts = [p.strip() for p in re.split(r"[,;]", args) if p.strip(" ·⋅*")]
    said = f"{name} of {_said_list(parts)}" if parts else name
    # "q(x)v" is a product, and "q of x v" would put v in the bracket. In "q(x) dx" it is not.
    rest = match.string[match.end() :]
    joint = " " if re.match(r"d[A-Za-zα-ω]\b", rest) else " times "
    return said.replace("|", " given ") + (joint if rest[:1].isalnum() else "")


# -- intervals, pairs and equation numbers ---------------------------------------------------

_END = r"[^()\[\],;]{1,30}"
_INTERVAL = re.compile(
    rf"(?P<lead>(?:\b(?:interval|range|CI|on|over|onto)|[∈→⊂×∪∩])\s*)?"
    rf"(?P<open>[\[(])\s*(?P<a>{_END}),\s*(?P<b>{_END})(?P<close>[\])])"
)


_IN_SQUARE = re.compile(r"\[[^\[\]]{3,40}\]")
_STACKED = re.compile(r"(?<=[\[,])(\s*)([¹²³⁴⁵⁶⁷⁸⁹1-9])\s+(\d)(?=\s*[,\]])")


def restore_stacked_fractions(text: str) -> str:
    """Put the line back in "[0, ¹ 4]", which was set as a small fraction.

    It has to run before the citations: the raised 1 was removed as a reference, and the interval
    from zero to a quarter became one from zero to four.
    """
    return _IN_SQUARE.sub(
        lambda m: _STACKED.sub(
            lambda f: f"{f[1]}{unicodedata.normalize('NFKC', f[2])}/{f[3]}", m.group(0)
        ),
        text,
    )


def _interval(match: re.Match[str]) -> str:
    lead, a, b = match["lead"] or "", match["a"].strip(), match["b"].strip()
    if not (is_notation(a) and is_notation(b)):
        return match.group(0)
    square = match["open"] == "[" or match["close"] == "]"
    word = lead.strip()
    if re.search(r"\d\s*[-–—]\s*\d", a + " " + b):
        return match.group(0)  # "[48–53, 58]" is a list of references, whatever it comes after
    if a.isdigit() and b.isdigit() and a != "0" and word not in {"interval", "∈"}:
        return match.group(0)  # "[12, 15]" is two
    if not square:
        # "(a, b)" is an interval only where one is expected. A point is in a set as well, and
        # then the thing before the sign is in brackets too.
        single = re.search(rf"{_START}{_SYMBOL}\s*∈\s*$", match.string[: match.start("open")])
        numeric = re.search(r"[\d∞]", a + b)  # "smooth on (t, p)" is about two variables
        if not (word == "interval" or (word == "on" and numeric) or (word == "∈" and single)):
            return match.group(0)
    elif not word and re.fullmatch(r"[\d.,\s]+", a + b) and a != "0":
        return match.group(0)
    if word in {"interval", "range", "CI"}:
        return f"{word} from {a} to {b}"
    return f"{lead}{' ' if word in '∈→⊂×∪∩' else ''}the interval from {a} to {b}"


_TAKES_A_POINT = re.compile(
    rf"(?:[{_RELATION}+\-−·×→↦,(]|\b(?:of|to|at|in|from|for|by|with|through|near|and|that|then|if|where"
    r"|the|is|are|on|write|let|pair|triple|point|vector|tuple|parameters|variables|coordinates))$",
    re.IGNORECASE,
)
_TUPLE = re.compile(r"(?<![\w)])\(([^()]{3,60})\)")


def _tuple(match: re.Match[str]) -> str:
    """ "(u, v, z)" is one thing with three parts, not an aside."""
    parts = [p.strip() for p in match.group(1).split(",")]
    if not 2 <= len(parts) <= 4 or not all(p and is_notation(p) for p in parts):
        return match.group(0)
    # "(a, b)" may be two panels of a figure and "(12, 15)" two references.
    telling = re.search(rf"[{_GREEK}]|[A-Za-z]\d", match.group(1))
    before_it = match.string[: match.start()].rstrip()
    before = before_it[-1:]
    after = match.string[match.end() :].lstrip()[:1]
    if re.fullmatch(r"[\d\s.,]+", match.group(1)) or not (
        telling or (before and before in _RELATION) or (after and after in _RELATION)
    ):
        return match.group(0)
    # After a noun it explains, "a model (D1, D3)", it is an aside after all.
    if before_it and not _TAKES_A_POINT.search(before_it):
        return match.group(0)
    if re.search(
        r"(?:pair|triple|point|vector|tuple|parameters|variables|coordinates)\s*$", before_it
    ):
        return ", ".join(parts)
    name = {2: "the pair", 3: "the triple"}.get(len(parts), "the point")
    return f"{name} {', '.join(parts)}"


#: "(5.5)" after one of these is the number of an equation. Left alone, it was spoken as a value.
#: A whole number has to follow the noun itself: "in (3)" may be a reference or a list.
_EQUATION_NUMBER = re.compile(
    r"\b(?:(?P<noun>equations?|systems?|inequalit(?:y|ies)|identit(?:y|ies)|conditions?|problems?"
    r"|formulas?|chain)|(?P<other>models?|constraints?|relations?|bounds?|estimates?|expressions?"
    r"|oscillator)|(?P<word>of|by|in|from|to|and|with|using|into|under|via|as|both|that|solves?"
    r"|satisf(?:y|ies)|regard|consider|recall|combining|solving|rewriting))"
    r"\s+\((?P<number>\d{1,2}(?P<decimal>\.\d{1,2})?)(?P<part>[a-z]?)\)",
    re.IGNORECASE,
)


def _equation_number(match: re.Match[str]) -> str:
    noun = match["noun"] or match["other"]
    if not match["decimal"] and not match["noun"]:
        return match.group(0)
    # In words already: the citation pass takes "equation 3.1" for a pointer and removes it.
    number = f"{number_to_words(match['number'])} {match['part']}".strip()
    # "the first equation of (5.5)"
    named = noun or re.search(r"\bequations?\s+$", match.string[: match.start()])
    return f"{noun or match['word']} {'' if named else 'equation '}{number}"


#: The number set at the right of a displayed line, which ends up after its full stop.
_TRAILING_NUMBER = re.compile(r"(?<=[.,;])\s*\(\d{1,2}\.\d{1,2}[a-z]?\)\s*$")
#: "(b) V is convex": the label of a part. As an aside it was "b, V is convex".
_PART = re.compile(r"(?:^|(?<=[.]\s))\(([a-h]|i{1,3}|iv|v)\)\s+(?=\w)")

# -- fractions, bars, groups and relations ----------------------------------------------------

_PARTIAL = re.compile(rf"∂\s?({_SYMBOL})\s?/\s?∂\s?({_SYMBOL})(?!\w)")
_OPERAND = rf"(?:{_SYMBOL}{_POWER}?|\d{{1,4}})"
_FRACTION = re.compile(rf"{_START}(?P<over>{_OPERAND})\s?/\s?(?P<under>{_OPERAND})(?![\w/]|\.\d)")
_GROUP = re.compile(
    r"(?P<before>[\w′)]?)(?P<slash>\s?/\s?)?\((?P<inner>[^()]{1,80})\)(?P<after>\s?/\s?(?=[\w(√]))?"
)
_BARS = re.compile(r"(?<![\w|])\|([^|]{1,40})\|(?!\|)([23](?![\w.]))?")
_NORM = re.compile(r"[‖∥]([^‖∥]{1,40})[‖∥]|\|\|([^|]{1,40})\|\|")
_MAPPING = re.compile(rf"{_START}(?P<f>{_SYMBOL})\s*:\s*(?P<a>[^:→.]{{1,40}}?)\s*→\s*")
_LIMIT = re.compile(
    rf"(?P<x>{_START}(?:{_SYMBOL}|\|[^|]{{1,10}}\|))\s*→\s*(?P<to>0\+|0(?![\w.])|[+\-−±]?\s?∞)"
)
_STATED = re.compile(
    rf"\b(?P<word>where|if|that|since|because|when|while|then|hence|thus|but|provided)"
    rf"\s+(?P<x>{_SYMBOL})\s*(?P<sign>[<>≤≥])(?=\s*[^\s<>≤≥=]+(?:\s+[^\s<>≤≥=]|[.,;)]|$))",
    re.IGNORECASE,
)
_SIGNS = {
    "<": "is less than",
    ">": "is greater than",
    "≤": "is at most",
    "≥": "is at least",
}


def _fraction(match: re.Match[str]) -> str:
    over, under = match["over"], match["under"]
    if over in _WORDS or under in _WORDS:
        return match.group(0)
    if re.fullmatch(r"[A-Za-z]\d", over) and re.fullmatch(r"\d", under):
        return match.group(0)  # "t1/2" is a half-life, with its index taken down a line
    roots = [re.sub(r"[\d^{}\s′−-]", "", side) for side in (over, under)]
    # "W/m2" and "1/s" are units, and the unit pass says "per".
    if all(not root or is_unit(root) for root in roots):
        return match.group(0)
    # "Li/Li+" is an electrode and "Zn/Mn" a pair of metals.
    if any(root in ELEMENTS and len(root) == 2 for root in roots):
        return match.group(0)
    telling = re.compile(rf"[{_GREEK}^′]|[A-Za-z]\w")
    if not (telling.search(over) or telling.search(under)):
        return match.group(0)  # one letter over another is the number pass's to judge
    return f"{over} over {under}"


def _group(match: re.Match[str]) -> str:
    """Brackets that hold a sum together. Without them "a(b + c)" is "a b plus c"."""
    inner, before = match["inner"].strip(), match["before"]
    if not (_OPERATOR.search(inner) or match["slash"] or match["after"]):
        return match.group(0)
    if not is_notation(inner) or re.fullmatch(r"[\d\s.,+\-−–/%±]+", inner) or "," in inner:
        return match.group(0)
    unit = re.search(r"\d\s*([A-Za-zµμ]+)$", inner)
    if unit and is_unit(unit.group(1)) and re.match(r"\d", inner):
        return match.group(0)  # "(0.07-0.005 V)/"
    if not (before or match["after"] or match["slash"]):
        earlier = match.string[: match.start()].rstrip()[-1:]
        if not earlier or earlier not in _RELATION + "+−-·⋅×":
            return match.group(0)
    if (
        before
        and not match["slash"]
        and re.search(r"[A-Za-z]{2}$", match.string[: match.end("before")])
    ):
        return match.group(0)  # a word: "electrode(s)"
    said = f"the quantity {inner}," if _OPERATOR.search(inner) else inner
    joined = " over " if match["slash"] else (" times " if before else " ")
    if match["after"]:
        said = said.rstrip(",") + " over "
    return f"{before}{joined}{said}"


def _bars(match: re.Match[str]) -> str:
    inner = (match.group(1) or "").strip()
    if not inner or not is_notation(inner):
        return match.group(0)
    # "|x|2" is how a PDF gives a square, and the 2 was left standing as a digit.
    power = {"2": ", squared", "3": ", cubed"}.get(match.group(2) or "", "")
    return f"the absolute value of {inner}{power}"


def _norm(match: re.Match[str]) -> str:
    inner = (match.group(1) or match.group(2) or "").strip()
    return f"the norm of {inner}" if inner and is_notation(inner) else match.group(0)


def _mapping(match: re.Match[str]) -> str:
    source = match["a"]
    if re.search(r"[A-Za-z]{3}", source) or any(element_groups(t) > 1 for t in source.split()):
        return match.group(0)  # a reaction, or a sentence with a colon in it
    return f"{match['f']} mapping {source} to "


def _limit(match: re.Match[str]) -> str:
    to = "0 from above" if match["to"] == "0+" else match["to"]
    return f"{match['x']} goes to {to}"


#: What the rewriting below puts around a symbol, each with the symbols it takes in.
_PHRASE = re.compile(
    r"the partial derivative of \S+ with respect to \S+|the absolute value of |the norm of "
    r"|the quantity |the interval from \S+ to |the (?:pair|triple|point) |\bequation(?= \w+ point)"
    rf"|(?<=\b[A-Za-z{_GREEK}]) of \S+|(?<=\b[A-Za-z{_GREEK}]\w) of \S+"
)


def written_length(text: str) -> int:
    """How many words an aside had on the page, before its formulas were put into words.

    An aside is dropped for being long, and "(that is ∂a/∂t or ∂b/∂t)" is not a long one.
    """
    return len(_PHRASE.sub(" x ", text).split())


#: How deep brackets are followed: "V(v(τ(p)))".
_DEPTH = 4


def verbalize_maths(text: str) -> str:
    """Rewrite inline notation into words, before the brackets in it are read as asides."""
    if not re.search(rf"[(\[|‖∥/→↦∂<>≤≥{_GREEK}]", text):
        return text
    text = re.sub(r"↦\s*→", "↦", text)
    text = _TRAILING_NUMBER.sub("", text)
    text = _EQUATION_NUMBER.sub(_equation_number, text)
    text = _PART.sub(r"Part \1: ", text)
    text = _PARTIAL.sub(r"the partial derivative of \1 with respect to \2", text)
    text = _MAPPING.sub(_mapping, text)
    text = _LIMIT.sub(_limit, text)
    text = _STATED.sub(lambda m: f"{m['word']} {m['x']} {_SIGNS[m['sign']]}", text)
    for _ in range(_DEPTH):
        new = text
        for _ in range(_DEPTH):  # innermost first, and before "(τ of p)" can pass for a group
            new = _CALL.sub(_call, new)
        new = _INTERVAL.sub(_interval, new)
        new = _NORM.sub(_norm, new)
        new = _BARS.sub(_bars, new)
        new = _FRACTION.sub(_fraction, new)
        new = _GROUP.sub(_group, _TUPLE.sub(_tuple, new))
        if new == text:
            break
        text = new
    return re.sub(r",\s*([.,;:)])", r"\1", text)


# -- sentences that are mostly symbols ----------------------------------------------------------

#: Below this many symbols a sentence can be followed, however few words are around them.
MIN_SYMBOLS = 10

_SIGN = re.compile(r"[=≈<>≤≥≠≪≫≡∈∉⊂⊆∪∩∀∃∑∏∫√∂∇∞→↦⇒+−·⋅×|]")
_LETTER = re.compile(rf"(?<![A-Za-z{_GREEK}])(?:{_SYMBOL})(?![A-Za-z{_GREEK}])")
_WORD = re.compile(r"[A-Za-z]{2,}")
#: A decimal, or a number with an uncertainty. An equation's own number, "(5.5)", is neither.
_VALUE = re.compile(r"(?<!\()\d+\.\d|\d\s*(?:±|%)|\d\s*[×x]\s*10")


def _plain_words(text: str) -> list[str]:
    return [w for w in _WORD.findall(text) if w in _WORDS or not re.fullmatch(_SYMBOL, w)]


def is_dense(sentence: str) -> bool:
    """Is this sentence mostly symbols, so that no wording would let a listener follow it?

    Never one that states a measured value, whatever else is in it: numbers are what this project
    promises to say (rule NUM-01), and a list of results is not a derivation. Nor a reaction.
    """
    if _VALUE.search(sentence) or any(
        element_groups(t) > 1 and re.search(r"\d", t) for t in re.findall(r"\w+", sentence)
    ):
        return False
    letters = [s for s in _LETTER.findall(sentence) if s not in _WORDS and s not in {"a", "A", "I"}]
    symbols = len(letters) + len(_SIGN.findall(sentence))
    return symbols >= MIN_SYMBOLS and symbols > len(_plain_words(sentence))


def is_connective(text: str, *, most: int) -> bool:
    """Has this at most ``most`` real words, like the "and" or "0 = u2 +" between two equations?"""
    return not _VALUE.search(text) and len([w for w in _plain_words(text) if len(w) > 2]) <= most
