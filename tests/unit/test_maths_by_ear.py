"""Inline mathematics in words, and sentences of symbols left to the notes (MTH-02, MTH-03).

Found in open papers on ecology, economics, control and physics. Every sentence below is invented.
"""

from __future__ import annotations

import pytest

from mimem.clean.sentences import sentence_spans
from mimem.config import Profile, load_profile
from mimem.ingest.pdf import _mark_superscript
from mimem.ir import BeatType
from mimem.pipeline import BuildResult, build_all
from mimem.triage.report import drop_report
from mimem.verbalize import verbalize_text
from mimem.verbalize.maths import is_connective, is_dense


def say(text: str) -> str:
    return verbalize_text(text, Profile(name="test"))


@pytest.mark.parametrize(
    ("written", "spoken"),
    [
        ("The speed u(t) of the boat.", "The speed u of t of the boat."),
        ("Here H(T) = 0 holds.", "Here H of T equals zero holds."),
        ("So V (v) > 0 there.", "So V of v greater than zero there."),
        ("Then V(v(τ(p))) = 2.", "Then V of v of tau of p equals two."),
        ("The chance P(y|x) is known.", "The chance P of y given x is known."),
        ("The drag q(x)v is small.", "The drag q of x times v is small."),
        ("It stays on [0, T] here.", "It stays on the interval from zero to T here."),
        (
            "For t ∈ (0, T + δ) it holds.",
            "For t in the interval from zero to T plus delta it holds.",
        ),
        ("It is smooth on (t, p) here.", "It is smooth on, t, p, here."),
        ("The cost 1/(εα) is high.", "The cost one over epsilon alpha is high."),
        ("The term a^2 /2 is small.", "The term a squared over two is small."),
        ("We know that |u| ≤ 3 there.", "We know that the absolute value of u less than or equal to"
         " three there."),
        ("The sum |ξ|2 is finite.", "The sum the absolute value of xi, squared is finite."),
        ("The loss −ε(κA + J) grows.", "The loss minus epsilon times the quantity kappa A plus J,"
         " grows."),
        ("It fades as a → 0+ there.", "It fades as a goes to zero from above there."),
        ("Let f : R → S be smooth.", "Let f mapping R to S be smooth."),
        ("This follows from (3.1) at once.", "This follows from equation three point one at once."),
        ("The system (5.5) is closed.", "The system five point five is closed."),
        ("The first equation of (5.5) is linear.", "The first equation of five point five is"
         " linear."),
        ("(b) Since τ > 0 we stop.", "Part b: Since tau is greater than zero we stop."),
    ],
)  # fmt: skip
def test_notation_is_said_as_a_lecturer_says_it(written: str, spoken: str) -> None:
    assert say(written) == spoken


def test_not_equal_is_not_read_as_equal() -> None:
    """TeX strikes the sign out with a separate stroke, and dropping it reversed the condition."""
    assert say("It holds for v\u0338 = 0 only.") == "It holds for v not equal to zero only."
    assert say("It holds for v =\u0338 0 only.") == "It holds for v not equal to zero only."


def test_a_mark_over_a_letter_is_said() -> None:
    """ "u̇ = 1" without its dot is a statement about another quantity."""
    assert say("Here \u02d9u = 1 holds.") == "Here u dot equals one holds."
    assert "kappa bar" in say("The mean \u00afκ is low.")


@pytest.mark.parametrize(
    "written",
    [
        "The salts Fe(s) and C(s) and Li(s) formed.",
        "We kept phase A (NMC) and atom O(12).",
        "It fell versus Li/Li+ in the Zn/Mn cell.",
        "It was redder in g − r (0.5σ) than before.",
        "Sample G3 (185 ± 6.4 µm) was thick.",
        "See panels (a, b) and samples (Ni, Co).",
        "The electrode(s) were dry.",
        "The boats are old (see below).",
        "A three-peak model (D1, D3, and D4) was used.",
    ],
)
def test_what_only_looks_like_notation_is_left_alone(written: str) -> None:
    spoken = say(written)
    for phrase in (" of s", " of NMC", " over ", "times", "the quantity", "the pair", "the triple"):
        assert phrase not in spoken
    assert "O of" not in spoken and "r of" not in spoken and "three of" not in spoken


def test_references_are_not_intervals() -> None:
    assert say("Boats float [48–53, 58] well.") == "Boats float well."
    assert say("Based on [12, 15] they float.") == "Based on they float."


def test_a_small_fraction_at_the_end_of_an_interval_keeps_its_value() -> None:
    assert say("It is even on [0, ¹ 4] ∪ [3 4, 1] there.") == (
        "It is even on the interval from zero to one over four union the interval from three over"
        " four to one there."
    )


def test_an_aside_is_not_dropped_for_what_its_formula_became() -> None:
    assert "with respect to" in say("The trends (i.e. ∂θ/∂t or ∂q/∂t) are small.")


def test_a_raised_letter_after_a_variable_is_an_exponent() -> None:
    base, raised = {"text": "e", "flags": 2}, {"text": "v", "flags": 3}
    assert _mark_superscript("v", raised, "1 − e", base) == "^v "
    # An author's footnote mark follows a whole name.
    assert _mark_superscript("a", {"text": "a", "flags": 3}, "Berg", base) == "a"


DENSE = "If x ∈ A and y ∈ B, then f(x) + g(y) = h(x, y) and h(x, y) < k(x) + k(y)."


def test_a_sentence_of_symbols_is_dense_and_a_result_is_not() -> None:
    assert is_dense(DENSE)
    assert not is_dense("The speed u(t) of the boat is the slope of the curve x(t) at time t.")
    assert not is_dense("We find g − r = 0.55 ± 0.04, r − i = 0.12 ± 0.01, i − z = 0.01 ± 0.02.")
    assert not is_dense("LiFePO4 + x C + y e → Li + FePO4 + x C + y e + z A + w B + v D")


def test_a_formula_is_not_cut_into_sentences() -> None:
    text = f"The boat turns. {DENSE} It stops. We list a) boats and b) oars."
    said = [text[a:b] for a, b in sentence_spans(text)]
    assert said[:3] == ["The boat turns.", DENSE, "It stops."]


def test_a_word_between_two_equations_is_a_connective() -> None:
    assert is_connective("and", most=2)
    assert is_connective("0 = u2 + v", most=0)
    assert not is_connective("The boat then turns around", most=2)
    assert not is_connective("3.5 mm", most=2)


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> BuildResult:
    filler = (
        "The harbour model describes how a boat drifts when the wind is steady and the water is "
        "calm. The drift rate depends on the wind and on the shape of the hull. "
    )
    body = (
        "# Drifting boats\n\n## Introduction\n\n"
        + filler * 3
        + "\n\n## Model\n\n"
        + filler * 2
        + f"{DENSE} {DENSE.replace('k', 'm')} The drift rate is then known.\n"
    )
    root = tmp_path_factory.mktemp("maths")
    source = root / "paper.md"
    source.write_text(body, encoding="utf-8")
    return build_all(source, root / "out", load_profile("study"))


def test_formulas_in_a_row_get_one_pointer(built: BuildResult) -> None:
    pointers = [b for b in built.script.beats() if b.type is BeatType.EQUATION]
    assert [b.text for b in pointers] == [
        "There are several formulas here. They are in the written notes."
    ]
    assert len(pointers[0].spans) == 2


def test_a_sentence_left_to_the_notes_is_written_down(built: BuildResult) -> None:
    """Rule COH-05: the notes have it in its place, and the report lists it."""
    study = (built.out_dir / "study.md").read_text(encoding="utf-8")
    assert DENSE in study
    left = [p for p in built.script.left_out if p.rule == "MTH-03"]
    assert left[0].text == DENSE
    assert "mostly symbols" in drop_report(built.doc, built.script)
