"""Parentheses (rule SENT-03).

A parenthesis is a purely visual instruction: "hold this sentence in mind, take a detour, now
resume". A reader does it with their eyes for free. A listener has to do it in working memory,
mid-clause, with no way to see where the detour ends -- which is exactly the load the transient
information effect says they cannot afford.

So parentheses never survive into the audio track. Three treatments, by what is inside:

* an **acronym definition** -- "lithium-ion batteries (LIBs)" -- becomes an appositive:
  "lithium-ion batteries, or LIBs". The definition is the most useful thing in the sentence and
  the listener needs it, they just cannot see the brackets;
* a **short aside** becomes a comma-delimited appositive, which is what the author would have
  said out loud;
* a **long aside** is dropped. If it were essential it would not have been in brackets.
"""

from __future__ import annotations

import re

from mimem.verbalize.maths import written_length
from mimem.verbalize.numbers import ONES
from mimem.verbalize.units import UNIT_TOKEN, is_unit

#: An acronym as journals write them: capitals, sometimes with digits or a trailing plural s.
ACRONYM = re.compile(r"^[A-Z][A-Za-z0-9]{0,9}s?$")

#: Above this many words, a parenthetical is a digression rather than an apposition.
MAX_ASIDE_WORDS = 8

#: Crystal planes: "(003)", "(100/101)". Three digits in brackets are Miller indices when one of
#: them opens with a zero, which no quantity does, or when the text says plane or reflection.
_PLANE = re.compile(r"(?<![\w)])\((\d{3}(?:\s*/\s*\d{3})*)\)")
_ZERO_PLANE = re.compile(r"(?<![\w)])\(0\d\d\)")
_PLANE_WORD = re.compile(r"\b(?:planes?|facets?|reflections?|peaks?|lattice|diffraction)\b", re.I)

_PAREN = re.compile(r"\s*\(([^()]{1,300})\)")
_TIDY = (
    (re.compile(r",\s*([.,;:!?])"), r"\1"),
    (re.compile(r",\s*,"), ","),
    (re.compile(r"\s{2,}"), " "),
    (re.compile(r"\s+([.,;:!?])"), r"\1"),
)


def _replace(match: re.Match[str]) -> str:
    inner = match.group(1).strip(" ,;:")
    if not inner:
        return ""
    if ACRONYM.match(inner):
        return f", or {inner},"
    if written_length(inner) <= MAX_ASIDE_WORDS:
        return f", {inner}" if _is_uncertainty(match, inner) else f", {inner},"
    return ""


def _is_uncertainty(match: re.Match[str], inner: str) -> bool:
    """``228.561(7) Å3``: the bracket is welded to a value whose unit comes after it.

    A closing comma there cuts the unit off, and its exponent then reaches the audio as a digit.
    """
    if not inner.isdigit() or not re.search(r"\d\(", match.string[: match.start(1)][-2:]):
        return False
    unit = UNIT_TOKEN.match(match.string[match.end() :].lstrip())
    return unit is not None and is_unit(unit.group(0))


def verbalize_planes(text: str) -> str:
    """Say "(003)" as "zero zero three", part of the sentence rather than an aside in it.

    As an aside it was "the oxide, three, and carbon, two, peaks moved": the zeros
    gone, and nothing left to say that the number was the name of a plane.
    """
    if not (_ZERO_PLANE.search(text) or _PLANE_WORD.search(text)):
        return text

    def spoken(match: re.Match[str]) -> str:
        planes = re.split(r"\s*/\s*", match.group(1))
        return " and ".join(" ".join(ONES[int(d)] for d in plane) for plane in planes)

    return _PLANE.sub(spoken, text)


def verbalize_parentheticals(text: str) -> str:
    """Rewrite or remove every parenthetical in ``text``."""
    text = verbalize_planes(text)
    # Twice, so that a nested pair -- rare, but real -- is resolved from the inside out.
    for _ in range(2):
        new = _PAREN.sub(_replace, text)
        if new == text:
            break
        text = new
    # Square brackets that survived citation removal hold editorial insertions; keep the words.
    text = re.sub(r"\s*\[([^\[\]]{1,120})\]", r" \1", text)
    for pattern, replacement in _TIDY:
        text = pattern.sub(replacement, text)
    return text.strip()
