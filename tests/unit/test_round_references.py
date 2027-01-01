"""Reference numbers in round brackets, as *Science* and many medical journals print them.

"(38, 39)" was read as "thirty eight, thirty nine". The same brackets hold equation numbers, lists,
ages and data, so the style is recognised on the whole paper. Every sentence below is invented.
"""

from __future__ import annotations

import pytest

from mimem.config import load_profile
from mimem.ir import Block, BlockKind, BlockRole, Document, SourceMeta, TriageAction, TriageDecision
from mimem.render.narrate import citation_marks, narrate
from mimem.verbalize import NO_MARKS, CitationMarks, find_round_references, verbalize_text

#: Cites 1 to 14, singly, in lists and in ranges.
CITING = [
    "Tides turn late in a narrow bay (1). Boats wait for them (2, 3).",
    "The harbour has been described before(4), and so has the path(5\u20137).We counted from the hill.",
    "Counts made by eye agree with the gauge (8, 9), even at night (10).",
    "Fog hides the far shore (11) and the near one (12\u201314).",
]


def _say(text: str, last: int = 92) -> str:
    return verbalize_text(
        text, load_profile("study"), marks=CitationMarks(last_round_reference=last)
    )


def _doc(texts: list[str]) -> Document:
    blocks = [
        Block(
            id=f"b{i}",
            kind=BlockKind.PARAGRAPH,
            role=BlockRole.BODY,
            text=text,
            order=i,
            triage=TriageDecision(action=TriageAction.KEEP, rule="test", reason="test"),
        )
        for i, text in enumerate(texts)
    ]
    return Document(id="d", source=SourceMeta(path="x.txt", sha256="0"), blocks=blocks)


@pytest.mark.parametrize(
    ("written", "spoken"),
    [
        ("Speech from able speakers (38, 39) came first.", "Speech from able speakers came first."),
        ("Speech from able speakers(38,39) came first.", "Speech from able speakers came first."),
        ("The bay is narrow(15)and the tide is late.", "The bay is narrow and the tide is late."),
        ("It was seen in every harbour (8\u201310,40).", "It was seen in every harbour."),
        ("The bay is narrow(13).We counted boats.", "The bay is narrow. We counted boats."),
        ("The score was high (by eye)(35), we think.", "The score was high, by eye, we think."),
        ("The gauge F2(44)was used.", "The gauge F two was used."),
        ("Berg et al. (5) counted boats.", "Berg and colleagues counted boats."),
        ("This was reported in (10).", "This was reported."),
    ],
)
def test_a_reference_number_is_not_read_out(written: str, spoken: str) -> None:
    assert _say(written) == spoken


@pytest.mark.parametrize(
    "written",
    [
        "We asked about: (1) the boats; (2) the tide.",
        "We counted the boats and (2) the gulls.",
        "It follows from equation (3) that the tide is late.",
        "It follows from (3) that the tide is late.",
        "The layer has width (512) in every test.",
        "People of working age (18\u201365) took part.",
        "The children were of median age (10\u201314) at the start.",
        "The share was 12% (35) in the bay.",
        "The point = (29, 80) lies on the shore.",
        "The pair (9, 4) is the other way round.",
    ],
)
def test_other_numbers_in_round_brackets_stay(written: str) -> None:
    assert _say(written) == _say(written, last=0)


def test_the_style_is_recognised_on_the_whole_paper() -> None:
    assert find_round_references(CITING) == 14
    assert citation_marks(_doc(CITING)).last_round_reference == 14
    audio = narrate(_doc(CITING), load_profile("study")).audio
    assert "eight" not in audio and "late in a narrow bay. Boats wait for them." in audio


@pytest.mark.parametrize(
    "texts",
    [
        [f"The tide follows from the law of the bay ({n})." for n in range(1, 30)],
        ["We ask about: " + "; ".join(f"({n}) the boats" for n in range(1, 15))],
        ["The gulls (17, 40), the boats (42, 74) and the nets (13, 81) were counted."] * 5,
        [f"{text} They were counted twice [{n}, {n + 1}]." for n, text in enumerate(CITING * 4, 1)],
    ],
    ids=["equations", "a list", "data", "square brackets"],
)
def test_other_papers_are_not_taken_for_this_style(texts: list[str]) -> None:
    assert find_round_references(texts) == 0
    assert citation_marks(_doc(texts)) == NO_MARKS
