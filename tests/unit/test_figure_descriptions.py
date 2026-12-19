"""Stage C: saying what a figure shows, and refusing to (``PLAN-figures.md`` §3, §4).

Most of these are about the refusals. A figure description is the one output in the system whose
claims a listener cannot check — they have no access to the thing being described — so the
interesting behaviour is everything that stops one being spoken.

The numbers in the fixtures are the real ones from Figure 3 of the paper this was built against,
including the two a vision model actually got wrong: it read a 60.27% label as "~69%" and called
a 0.09% sliver "substantial at ~23%".
"""

from __future__ import annotations

from pathlib import Path

import pytest

from mimem.config import Profile
from mimem.elaborate import Absence, elaborate, plan_requests
from mimem.elaborate import figures as fig
from mimem.ir import (
    Block,
    BlockKind,
    ConceptRegistry,
    Document,
    Script,
    Section,
    Segment,
    SourceMeta,
)
from mimem.llm.client import (
    BaseClient,
    LLMRefusedError,
    LLMUnavailableError,
    Request,
    Response,
)
from mimem.llm.cost import PNG_MAGIC
from mimem.llm.schemas import FigureOut
from mimem.plan.beats import BeatFactory, exposition_beats
from mimem.plan.budget import enforce

CAPTION = "Figure 3. Gas production composition and volume percentage of four samples."
REFERENCE = "Gas signals serve as the earliest precursor for battery thermal runaway."


def _doc(*, described: bool = False, image: str | None = "figures/figure-3.png") -> Document:
    meta: dict[str, object] = {
        "label": "figure",
        "number": "3",
        "subject": "Gas production composition and volume percentage of four samples",
        "references": ["p1"],
    }
    if image:
        meta["image"] = image
    blocks = [
        Block(id="p1", kind=BlockKind.PARAGRAPH, text=REFERENCE, order=0),
        Block(id="c1", kind=BlockKind.CAPTION, text=CAPTION, order=1, attrs={"caption": meta}),
    ]
    doc = Document(id="d1", source=SourceMeta(format="pdf"), blocks=blocks)
    if described:
        fig.store(doc.block("c1"), _compliant())
    return doc


def _compliant(**overrides: object) -> FigureOut:
    base = {
        "statement": "Gas composition differs sharply between the four cell chemistries",
        "kind": "set of four pie charts, one per sample",
        "axes": "each slice is a share of the total gas volume",
        "trend": "In the third sample one gas takes well over half the volume on its own.",
        "exceptions": "The fourth sample's largest share belongs to a different gas.",
        "claim": "Composition is a fingerprint of the chemistry.",
        "confidence": 0.8,
    }
    return FigureOut(**{**base, **overrides})  # type: ignore[arg-type]


# -- what gets asked --------------------------------------------------------------------------


def test_a_figure_becomes_a_task_with_its_own_source() -> None:
    tasks = fig.figure_tasks(_doc())
    assert len(tasks) == 1
    assert tasks[0].number == "3"
    assert CAPTION in tasks[0].source
    assert REFERENCE in tasks[0].source, "the sentences that refer to it are part of the check"


def test_a_table_is_never_sent_to_a_vision_model() -> None:
    """A table's content is text. Sending one would be asking a model to read a picture of words."""
    doc = _doc()
    doc.block("c1").attrs["caption"]["label"] = "table"
    assert fig.figure_tasks(doc) == []


# -- what gets refused ------------------------------------------------------------------------


def test_a_compliant_description_is_accepted() -> None:
    ok, findings = fig.accept(_compliant(), _doc().blocks[1].text + REFERENCE)
    assert ok and findings == []


def test_a_value_read_off_the_plot_is_refused() -> None:
    """Even when it is right. 60.27 is the real label and appears in no sentence, so from the
    text's point of view it is indistinguishable from a fabrication."""
    out = _compliant(trend="One gas takes 60.27 percent of the third sample.")
    ok, findings = fig.accept(out, CAPTION + REFERENCE)
    assert not ok
    assert [f.value for f in findings] == ["60.27"]


def test_the_error_a_real_model_made_is_refused() -> None:
    """It read the 60.27% label as "~69%" and called a 0.09% sliver "substantial at ~23%"."""
    out = _compliant(
        trend="CO dominates at 69 percent, with ethylene substantial at 23 percent.",
    )
    ok, findings = fig.accept(out, CAPTION + REFERENCE)
    assert not ok
    assert {f.value for f in findings} == {"69", "23"}


def test_a_reversed_direction_is_refused() -> None:
    """Unlike an anchor, a figure description is a claim about the document and faces this."""
    source = CAPTION + " Hydrogen production increases with temperature."
    out = _compliant(trend="Hydrogen production decreases with temperature.")
    ok, findings = fig.accept(out, source)
    assert not ok
    assert any(f.kind == "direction" for f in findings)


def test_an_unconfident_description_is_refused_even_when_nothing_is_wrong() -> None:
    """Rule FIG-07. A model that cannot resolve a plot does not fall silent, it writes something
    plausible, so the prompt asks for honest confidence and this is what honesty buys."""
    ok, findings = fig.accept(_compliant(confidence=0.3), CAPTION + REFERENCE)
    assert not ok
    assert findings == [], "nothing is wrong with it; it is simply not sure enough"


# -- what gets said ---------------------------------------------------------------------------


@pytest.fixture
def study() -> Profile:
    return Profile(name="study")


def test_an_undescribed_figure_still_announces_itself(study: Profile) -> None:
    """Every local build gets this, and it is never worse than saying nothing."""
    beats = exposition_beats(_doc().block("c1"), BeatFactory(profile=study), {})
    assert beats[0].text.startswith("There's a figure here showing")


def test_a_described_figure_is_spoken_in_template_order(study: Profile) -> None:
    beats = exposition_beats(_doc(described=True).block("c1"), BeatFactory(profile=study), {})
    text = beats[0].text
    order = [
        text.index("differs sharply"),
        text.index("pie charts"),
        text.index("share of the total"),
        text.index("well over half"),
        text.index("largest share belongs"),
        text.index("fingerprint"),
    ]
    assert order == sorted(order), "FIG-01 is an order, and the order is the rule"


def test_the_description_is_attributed_and_not_hedged(study: Profile) -> None:
    """The data is the paper's, so marking it as *ours* the way an anchor is would be wrong —
    but the listener still has to know where to go and check."""
    beats = exposition_beats(_doc(described=True).block("c1"), BeatFactory(profile=study), {})
    assert beats[0].text.startswith("Here's what the figure shows.")
    assert beats[0].generated is False
    assert beats[0].spans, "it describes the paper's own picture and can point at it"


def test_the_manifest_records_who_wrote_it(study: Profile) -> None:
    """Rule FIG-07: the highest-hallucination-risk output says so in the audit trail."""
    beats = exposition_beats(_doc(described=True).block("c1"), BeatFactory(profile=study), {})
    assert beats[0].provenance is not None
    assert beats[0].provenance.generator == "figure"


def test_every_field_becomes_its_own_sentence(study: Profile) -> None:
    """Joined raw, the fragments produced "It's four pie charts. each slice is a share", which an
    engine reads with the intonation of a continuation."""
    beats = exposition_beats(_doc(described=True).block("c1"), BeatFactory(profile=study), {})
    assert "Each slice is a share" in beats[0].text
    assert ". each" not in beats[0].text


def test_a_described_figure_passes_its_own_lint_rule(study: Profile) -> None:
    """FIG-01 used to require the word "axis" and to spell its kinds in the singular, so a
    compliant description of four pie charts failed on both counts."""
    from mimem.ir import Script
    from mimem.lint.script_rules import FigureDescriptionFollowsTemplate

    beats = exposition_beats(_doc(described=True).block("c1"), BeatFactory(profile=study), {})
    script = Script(doc_id="d1", source=SourceMeta(format="pdf"), opening=beats)
    assert FigureDescriptionFollowsTemplate().check(script) == []


# -- the card rule ------------------------------------------------------------------------------


def test_no_card_can_take_its_answer_from_a_caption() -> None:
    """The legend misread that started all this is invisible to every check here: no number is
    wrong, no direction reversed, and the sentence is fluent. As one spoken sentence that is a
    cost worth the feature. As a card it is that error rehearsed at expanding intervals.

    Both doors into a card's answer are the support pool and ``best_sentence``, and neither will
    look at a caption.
    """
    from mimem.plan.support import best_sentence

    doc = _doc(described=True)
    assert best_sentence([doc.block("c1")], Profile(name="study")) is None


# -- the API path -------------------------------------------------------------------------------


def test_two_figures_produce_two_cache_keys() -> None:
    """The most dangerous line in the plan. Every figure request shares a task, a system prompt,
    a document and nearly an instruction; the picture is the only thing that differs. Hash the
    text alone and the cache serves figure three's description for figure seven.
    """
    from mimem.llm.tasks import figure

    one, two = PNG_MAGIC + b"figure-one", PNG_MAGIC + b"figure-seven"
    a = figure(CAPTION, [REFERENCE], "document", one)
    b = figure(CAPTION, [REFERENCE], "document", two)
    assert a.digest() != b.digest(), "same prompt, different picture, same cache key"
    assert a.digest() == figure(CAPTION, [REFERENCE], "document", one).digest()
    assert a.digest() != figure(CAPTION, [REFERENCE], "document").digest()


def test_an_image_is_priced_as_a_suffix_not_a_cached_prefix() -> None:
    from mimem.llm.cost import estimate
    from mimem.llm.tasks import figure

    without = figure(CAPTION, [REFERENCE], "document")
    with_image = figure(CAPTION, [REFERENCE], "document", b"\x89PNG" + b"\x00" * 400)
    assert estimate(with_image, cached_prefix=True) > estimate(without, cached_prefix=True)


# -- the conversation path ----------------------------------------------------------------------


def test_next_figure_hands_over_a_picture(tmp_path, monkeypatch) -> None:
    """The whole reason stage C is free: the assistant is already vision-capable, so the crop
    goes to it as an image and the description comes back through the same gate the API uses."""
    import json

    from mcp.types import ImageContent

    from mimem.assistant import server

    programme = tmp_path / "programmes" / "p1"
    (programme / "figures").mkdir(parents=True)
    (programme / "figures" / "figure-3.png").write_bytes(PNG_MAGIC + bytes(64))
    (programme / "doc.ir.json").write_text(_doc().to_json(), encoding="utf-8")
    monkeypatch.setenv("MIMEM_WORKSPACE", str(tmp_path))

    out = server.next_figure("p1")
    assert len(out) == 2
    meta, image = out
    assert meta["figure_id"] == "c1"
    assert meta["caption"] == CAPTION
    assert REFERENCE in meta["source_sentences"]
    assert isinstance(image, ImageContent)
    assert image.mime_type == "image/png"
    json.dumps(meta)  # the metadata half has to survive the protocol


def test_a_described_figure_is_not_offered_again(tmp_path, monkeypatch) -> None:
    from mimem.assistant import server

    programme = tmp_path / "programmes" / "p1"
    (programme / "figures").mkdir(parents=True)
    (programme / "figures" / "figure-3.png").write_bytes(PNG_MAGIC)
    (programme / "doc.ir.json").write_text(_doc(described=True).to_json(), encoding="utf-8")
    monkeypatch.setenv("MIMEM_WORKSPACE", str(tmp_path))

    out = server.next_figure("p1")
    assert len(out) == 1 and out[0]["remaining"] == 0


def test_a_figure_with_no_crop_is_never_offered(tmp_path, monkeypatch) -> None:
    """Describing a figure from its caption alone is what the confidence field exists to refuse."""
    from mimem.assistant import server

    programme = tmp_path / "programmes" / "p1"
    programme.mkdir(parents=True)
    (programme / "doc.ir.json").write_text(_doc(image=None).to_json(), encoding="utf-8")
    monkeypatch.setenv("MIMEM_WORKSPACE", str(tmp_path))

    assert server.next_figure("p1")[0]["remaining"] == 0


# -- FIG-04: where a figure goes, and how its reference is said ---------------------------------


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        # Deleting a subject-position reference leaves a verb-initial fragment. Two of these
        # were in the audio track of a real paper: "exemplifies how transfer learning..."
        ("Figure 6 exemplifies how transfer learning helps.", "The figure exemplifies how"),
        ("Figure 3 shows the gas composition.", "The figure shows the gas"),
        ("Table 2 lists every cell we tested.", "The table lists every cell"),
        ("Figures 3-5 show the same effect.", "The figures show the same"),
        # A section number points at something a listener cannot navigate to, and mimem's own
        # parts are numbered differently, so it claims no direction either.
        ("Section 3 illustrates the effectiveness.", "Another part of the paper illustrates"),
    ],
)
def test_a_reference_in_subject_position_is_rewritten(
    source: str, expected: str, study: Profile
) -> None:
    from mimem.verbalize import verbalize_text

    spoken = verbalize_text(source, study)
    assert expected in spoken
    assert not any(c.isdigit() for c in spoken), "FIG-04: no figure number is ever spoken"


def test_a_reference_in_passing_is_still_deleted(study: Profile) -> None:
    """Mid-sentence it is an aside, and rewriting it would put a subject where none belongs."""
    from mimem.verbalize import verbalize_text

    spoken = verbalize_text("The trend is clear, as shown in Figure 4b, across all cells.", study)
    assert spoken == "The trend is clear, across all cells."


def test_a_sentence_does_not_start_in_lower_case_after_a_removal(study: Profile) -> None:
    from mimem.verbalize import verbalize_text

    assert verbalize_text("In Figure 3, capacity falls steadily.", study).startswith("Capacity")


def test_a_figure_is_placed_where_the_prose_first_mentions_it() -> None:
    """A caption lands where the typesetter had room -- up to seventy-five blocks after the
    sentence that needs it in the paper this was written against."""
    from mimem.plan.planner import _place_figures

    blocks = [
        Block(id="p1", kind=BlockKind.PARAGRAPH, text="Figure 3 shows the composition.", order=0),
        Block(id="p2", kind=BlockKind.PARAGRAPH, text="Unrelated discussion.", order=1),
        Block(id="p3", kind=BlockKind.PARAGRAPH, text="More discussion.", order=2),
        Block(
            id="c1",
            kind=BlockKind.CAPTION,
            text=CAPTION,
            order=3,
            attrs={"caption": {"label": "figure", "number": "3", "references": ["p1"]}},
        ),
    ]
    assert [b.id for b in _place_figures(blocks)] == ["p1", "c1", "p2", "p3"]


def test_a_figure_nobody_mentions_stays_where_it_is() -> None:
    """One of eleven in the test paper. Reading order is the only answer available, which is
    exactly why the rule needs a fallback rather than a rule."""
    from mimem.plan.planner import _place_figures

    blocks = [
        Block(id="p1", kind=BlockKind.PARAGRAPH, text="Discussion.", order=0),
        Block(
            id="c1",
            kind=BlockKind.CAPTION,
            text=CAPTION,
            order=1,
            attrs={"caption": {"label": "figure", "number": "9", "references": []}},
        ),
    ]
    assert [b.id for b in _place_figures(blocks)] == ["p1", "c1"]


def test_a_figure_is_never_moved_backwards() -> None:
    """A reference *after* the caption needs no move: the listener has already been told."""
    from mimem.plan.planner import _place_figures

    blocks = [
        Block(
            id="c1",
            kind=BlockKind.CAPTION,
            text=CAPTION,
            order=0,
            attrs={"caption": {"label": "figure", "number": "3", "references": ["p1"]}},
        ),
        Block(id="p1", kind=BlockKind.PARAGRAPH, text="Figure 3 shows it.", order=1),
    ]
    assert [b.id for b in _place_figures(blocks)] == ["c1", "p1"]


# -- switching it on and off, and keeping what was asked for -----------------------------------


class _Describer(BaseClient):
    """Describes every figure, and counts how often it was asked."""

    def __init__(self) -> None:
        self.asked = 0

    def complete(self, request: Request) -> Response:
        self.asked += 1
        return Response(data=_compliant(), model="fake")


@pytest.mark.parametrize(("mode", "calls"), [("prefer", 1), ("off", 0)])
def test_a_profile_can_switch_figure_descriptions_off(
    tmp_path: Path, mode: str, calls: int
) -> None:
    """``figure: off`` used to be accepted and ignored, and spent the calls anyway."""
    doc = _doc()
    doc.block("c1").attrs["caption"]["image"] = "figure-3.png"
    (tmp_path / "figure-3.png").write_bytes(b"png")
    profile = Profile(name="study")
    profile.elaboration.modes["figure"] = mode
    client = _Describer()
    elaborate(doc, ConceptRegistry(doc_id="d1"), profile, client=client, out_dir=tmp_path)
    assert client.asked == calls
    planned = plan_requests(doc, ConceptRegistry(doc_id="d1"), profile).by_task
    assert planned.get("figure", 0) == calls


@pytest.mark.parametrize("keep", [True, False])
def test_a_description_somebody_asked_for_is_not_cut_for_time(study: Profile, keep: bool) -> None:
    """A skim cuts every figure, so the calls were spent on sentences nobody heard (DUR-02)."""
    factory = BeatFactory(profile=study)
    described = exposition_beats(_doc(described=True).block("c1"), factory, {})
    bare = exposition_beats(_doc().block("c1"), factory, {})
    segment = Segment(id="g", section_id="s", beats=[*described, *bare])
    script = Script(
        doc_id="d1",
        source=SourceMeta(format="pdf"),
        sections=[Section(id="s", title="S", segments=[segment])],
    )
    dropped = enforce(script, 0.0, keep_described_figures=keep)
    assert segment.beats == (described if keep else [])
    assert len(dropped) == (1 if keep else 2), "whatever is cut is still recorded"


@pytest.mark.parametrize(
    ("answer", "kind"),
    [
        (_compliant(confidence=0.1), Absence.REJECTED),
        (LLMUnavailableError("offline"), Absence.UNREACHABLE),
        (LLMRefusedError("no"), Absence.REFUSED),
    ],
)
def test_the_manifest_says_why_there_is_no_description(
    tmp_path: Path, answer: FigureOut | Exception, kind: Absence
) -> None:
    """A rejected description was reported as "unreachable", which points at the wrong problem."""

    class Answering(BaseClient):
        def complete(self, request: Request) -> Response:
            if isinstance(answer, Exception):
                raise answer
            return Response(data=answer, model="fake")

    doc = _doc()
    doc.block("c1").attrs["caption"]["image"] = "figure-3.png"
    (tmp_path / "figure-3.png").write_bytes(b"png")
    report = elaborate(
        doc,
        ConceptRegistry(doc_id="d1"),
        Profile(name="study"),
        client=Answering(),
        out_dir=tmp_path,
    )
    assert [d.kind for d in report.degraded if d.task == "figure"] == [kind]
