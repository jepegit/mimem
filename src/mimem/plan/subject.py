"""Is a sentence about a concept, or does it only mention it?

A question was built from any sentence with the concept somewhere in it. "What did they report for
binding energy?" was answered with a resistance, because the sentence named the binding energy on
its way to something else. Nobody can recall that answer from that question (rule RET-02).

There is no parser here, and a rough reading is enough: a sentence is about what comes before its
main verb, or about what the authors say they did something to. Where the reading fails it says
no, which costs a question. Asking the wrong one costs more.
"""

from __future__ import annotations

import re

_BRACKETS = re.compile(r"\([^()]*\)|\[[^\[\]]*\]")

#: A clause that only sets the scene, up to its comma: "While the binder dries, ...".
_SCENE = re.compile(
    r"^(?:as|while|whereas|although|though|because|since|when|if|once|after|before|unless|until"
    r"|to|by|besides|despite|given|unlike|compared|regarding|based)\b[^,]*,\s*",
    re.I,
)

_VERBS = (
    "is are was were be been has have had can could may might will would shall should must do does "
    "did shows show showed shown reveals reveal revealed indicates indicate indicated suggests "
    "suggest suggested confirms confirm confirmed demonstrates demonstrate demonstrated exhibits "
    "exhibit exhibited remains remain remained becomes become became appears appear appeared "
    "increases increase increased decreases decrease decreased drops drop dropped falls fall fell "
    "rises rise rose grows grow grew reaches reach reached yields yield yielded gives give gave "
    "leads lead led results resulted causes cause caused depends depend depended enables enable "
    "enabled improves improve improved reduces reduce reduced limits limit limited contains contain "
    "contained consists consist consisted plays play played provides provide provided requires "
    "require required allows allow allowed follows follow followed occurs occur occurred varies "
    "vary varied ranges range ranged retains retain retained delivers deliver delivered contributes "
    "contribute contributed dominates dominate dominated correlates correlate correlated reflects "
    "reflect reflected represents represent represented describes describe described explains "
    "explain explained accounts account accounted affects affect affected controls control "
    "controlled governs govern governed forms formed hinders hinder hindered promotes promote "
    "promoted suppresses suppress suppressed stabilizes stabilize stabilized stabilises stabilise "
    "stabilised lowers lower lowered raises raise raised carries carry carried adds add added "
    "differs differ differed offers offer offered makes make made means meant shifts shifted "
    "involves involve involved refers refer referred vanishes vanish vanished converts convert "
    "converted degrades degrade degraded accelerates accelerate accelerated maintains maintain "
    "maintained displays display displayed presents presented corresponds correspond corresponded "
    "highlights highlight highlighted supports supported needs need needed"
)
#: The first of these is taken for the main verb. Not after a hyphen, a "to" or an article:
#: "the increase", "to limit" and "charge-limited" are not one.
_VERB = re.compile(
    rf"(?<![\w-])(?<!\bto\s)(?<!\bthe\s)(?<!\ban\s)(?<!\ba\s)(?:{'|'.join(_VERBS.split())})(?![\w-])",
    re.I,
)

_PAST = re.compile(r"(?<![\w-])[a-z]{2,}ed(?![\w-])")

#: "The results show that ...": what comes after "that" is a sentence of its own.
_REPORTS = re.compile(r"^[^,]{0,80}?\b\w+\s+that\s+", re.I)

#: "We measured the ...", "This work examines ...": about the thing examined.
_AUTHORS = re.compile(
    r"^(?:\w+,\s+|\w+\s+){0,3}?(?:we|the\s+authors?|this\s+(?:work|study|paper|review))\s+"
    r"(?:\w+ly\s+|then\s+|also\s+)?\w+\s+(?P<object>.*)$",
    re.I | re.S,
)
#: "In addition, ...", "However, ...": says nothing about what comes next.
_LEAD_IN = re.compile(r"^(?:\w+\s+){0,2}\w+,\s+")

#: Between the start of the clause and its subject's own noun there is at most "the influence of
#: the": any other link makes the concept a detail of something else. "The change in voltage as a
#: function of capacity" is about the change.
_LINK = re.compile(
    r"[,;:]|(?<![\w-])(?:as|at|between|by|during|for|from|in|on|than|that|through|to|under|using"
    r"|via|which|with|within)(?![\w-])",
    re.I,
)
#: How many words may come before it there.
_SUBJECT_WORDS = 6
#: "For the areal capacity, ...", "At high rates, ...": put first because the sentence is about it.
_FRONTED = re.compile(r"^(?:in|for|with|at|under|on|of|without)\s+", re.I)

#: "... leads to the formation of a crust": what brings the concept about is about the concept too.
_BRINGS_ABOUT = re.compile(
    r"\b(?:leads?\s+to|led\s+to|results?\s+in|resulted\s+in|causes?|caused|explains?|explained"
    r"|produces?|produced)\s+(?P<object>.*)$",
    re.I | re.S,
)

#: How far into the object the concept may start, in words: "the average areal capacity".
_OBJECT_WORDS = 4


def is_about(sentence: str, concept: re.Pattern[str]) -> bool:
    """Does the sentence say something about the concept, rather than mention it on the way?"""
    text = " ".join(_BRACKETS.sub(" ", sentence).split())
    text = _SCENE.sub("", text)
    reported = _REPORTS.match(text)
    if reported and not concept.search(reported.group(0)):
        text = text[reported.end() :]
    authors = _AUTHORS.match(text)
    if authors:
        return _opens_with(authors["object"], concept)
    effect = _BRINGS_ABOUT.search(text)
    if effect and _opens_with(effect["object"], concept):
        return True
    lead_in = _LEAD_IN.match(text)
    if lead_in and not concept.search(lead_in.group(0)):
        text = text[lead_in.end() :]
    text = _FRONTED.sub("", text)
    verb = next((m for m in _VERB.finditer(text) if not concept.fullmatch(m.group(0))), None)
    # Past tenses end alike, but so do "coated foil" and "dried slurry", so only as a last resort.
    verb = verb or next(iter(_PAST.finditer(text)), None)
    found = concept.search(text)
    # With no verb it knows, it cannot say where the subject ends.
    if found is None or verb is None or found.start() > verb.start():
        return False
    before = text[: found.start()]
    return len(before.split()) <= _SUBJECT_WORDS and not _LINK.search(before)


def _opens_with(phrase: str, concept: re.Pattern[str]) -> bool:
    found = concept.search(phrase)
    return found is not None and len(phrase[: found.start()].split()) <= _OBJECT_WORDS
