"""Three open-access papers, found with the app's own search, that each failed a build.

A review that numbers its constants in Greek, an education paper that ends its lists with "etc.",
and a thesis chapter that says what the next section will do.
"""

from __future__ import annotations

import pytest

from mimem.config import Profile
from mimem.lint import lint
from mimem.verbalize import verbalize_text


def _errors(text: str) -> list[str]:
    return [v.rule for v in lint(text).errors]


@pytest.mark.parametrize(
    ("written", "spoken"),
    [
        (
            "It scales with a fitting constant β1, according to the model.",
            "It scales with a fitting constant beta one, according to the model.",
        ),
        ("The parameters β7 and β10 vary.", "The parameters beta seven and beta ten vary."),
        ("The term Eβ7 is large.", "The term E beta seven is large."),
        ("The value β_1 is fixed.", "The value beta sub one is fixed."),
        # In words at once, so that what follows is not taken for its unit...
        ("Here β1 m is used.", "Here beta one m is used."),
        # ...except after a delta, where it is one.
        ("A shift of Δ5 mV was seen.", "A shift of delta five millivolts was seen."),
        ("The θ002 peak moved.", "The theta zero zero two peak moved."),
        (
            "The parameters β6, m2, and β9 are fitted.",
            "The parameters beta six, m two, and beta nine are fitted.",
        ),
    ],
)
def test_a_greek_letter_says_its_index(written: str, spoken: str, study: Profile) -> None:
    assert verbalize_text(written, study) == spoken
    assert not _errors(spoken)


@pytest.mark.parametrize(
    ("written", "spoken"),
    [
        (
            "We tagged its role (nouns, verbs, etc.). This helped the models.",
            "and so on. This helped the models.",
        ),
        ("Gas forms, the collector corrodes, etc. They are left out.", "and so on. They are"),
        ("We saw gas, corrosion, etc.", "and so on."),
        ("Gas, corrosion, etc. were left out.", "and so on were left out."),
        ("Gas, corrosion, etc., were left out.", "and so on, were left out."),
        ("Gas, corrosion, etc.; none was modelled.", "and so on; none was modelled."),
    ],
)
def test_etc_keeps_the_stop_that_ends_a_sentence(written: str, spoken: str, study: Profile) -> None:
    said = verbalize_text(written, study)
    assert spoken in said and ".." not in said
    assert "SENT-04" not in _errors(said)


@pytest.mark.parametrize(
    ("written", "spoken"),
    [
        (
            "In the next section, we will discuss the methods.",
            "Elsewhere in the paper, we will discuss the methods.",
        ),
        (
            "The cells, as described in the previous section, were aged.",
            "The cells, as described elsewhere in the paper, were aged.",
        ),
        (
            "This is shown in the following sections of this paper.",
            "This is shown elsewhere in the paper.",
        ),
    ],
)
def test_a_neighbouring_section_is_not_pointed_at(
    written: str, spoken: str, study: Profile
) -> None:
    assert verbalize_text(written, study) == spoken
    assert "STR-08" not in _errors(spoken)


def test_an_area_in_a_table_is_still_an_area(study: Profile) -> None:
    assert "square metres g" in verbalize_text("BET, m2 g, Binder", study)


def test_a_unit_raised_to_a_fraction_is_said_whole(study: Profile) -> None:
    """The unit pattern read "s-0" and left ".5" behind as a digit."""
    said = verbalize_text("The constant is 3 m C-0.5 s-0.5 here.", study)
    assert said == (
        "The constant is three metres per coulomb to the power zero point five "
        "per second to the power zero point five here."
    )
    assert "siemens" not in verbalize_text("We tested sample S-0.5 twice.", study)
