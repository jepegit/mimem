"""The drop report (rule COH-05).

Over-deletion is the failure mode that loses content *silently*, and a listener has no way to
notice that a section never arrived. So every dropped block is written out with its reason,
grouped so the list can be skimmed in under a minute. Reading this is how you catch a triage
rule that has gone too far.
"""

from __future__ import annotations

from collections import defaultdict

from mimem.ir import Document, Script, TriageAction
from mimem.triage.rules import dropped, retained


def drop_report(doc: Document, script: Script | None = None, *, max_examples: int = 4) -> str:
    """A Markdown report of everything triage removed and why.

    With ``script``, also the passages a skim left out to keep its length. Those are listed in
    full, not sampled: triage removes furniture, and this removed the paper.
    """
    gone = dropped(doc)
    kept = retained(doc)
    total_words = doc.word_count or 1
    kept_words = sum(len(b.text.split()) for b in kept)

    lines = [
        f"# What was left out — {doc.source.title or doc.source.path or doc.id}",
        "",
        f"- blocks: {len(kept)} retained, {len(gone)} dropped, {len(doc.blocks)} total",
        f"- words: {kept_words} of {total_words} retained ({100 * kept_words // total_words}%)",
        "",
        "Rule COH-05: nothing disappears without a trace. If something here should have been",
        "kept, the reason names the rule that removed it.",
        "",
    ]

    left_out = script.left_out if script is not None else []
    by_reason: dict[tuple[str, str], list[str]] = defaultdict(list)
    listed = {block_id for p in left_out for block_id in p.block_ids}
    for block in gone:
        if block.id in listed:
            continue  # in full, below
        assert block.triage is not None
        by_reason[(block.triage.rule, block.triage.reason)].append(block.text)

    for title, rule, why, passages in (
        (
            "Left out to fit the time",
            "DUR-02",
            "The paper's own text, ranked least important for this profile. Build with `study` to "
            "hear all of it.",
            [p for p in left_out if p.rule == "DUR-02"],
        ),
        (
            "Supplementary information and appendices",
            "COH-01",
            "Not part of the paper itself. Build with `study` to hear all of it.",
            [p for p in left_out if p.supplementary],
        ),
        (
            "Words run together in the PDF",
            "COH-06",
            "The PDF has lost the spaces between the words, so they cannot be followed by ear.",
            [p for p in left_out if p.rule == "COH-06"],
        ),
        (
            "Sentences that are mostly symbols",
            "MTH-03",
            "The audio says that there is a formula here. `study.md` has each one in its place.",
            [p for p in left_out if p.rule == "MTH-03"],
        ),
    ):
        if not passages:
            continue
        words = sum(len(p.text.split()) for p in passages)
        lines += [
            f"## {title} — {len(passages)} passage(s), {words} words  <sub>{rule}</sub>",
            "",
            why,
            "",
        ]
        for passage in passages:
            where = " · ".join(
                x for x in (passage.section, f"p{passage.page}" if passage.page else "") if x
            )
            snippet = " ".join(passage.text.split())
            snippet = snippet[:160] + ("…" if len(snippet) > 160 else "")
            lines.append(f"- {f'*{where}*: ' if where else ''}{snippet}")
        lines.append("")

    for (rule, reason), texts in sorted(by_reason.items(), key=lambda kv: -len(kv[1])):
        words = sum(len(t.split()) for t in texts)
        lines.append(f"## {reason} — {len(texts)} block(s), {words} words  <sub>{rule}</sub>")
        lines.append("")
        for text in texts[:max_examples]:
            snippet = " ".join(text.split())[:160]
            lines.append(f"- {snippet}")
        if len(texts) > max_examples:
            lines.append(f"- … and {len(texts) - max_examples} more")
        lines.append("")

    compressed = [b for b in doc.blocks if b.triage and b.triage.action is TriageAction.COMPRESS]
    if compressed:
        lines += [
            f"## Marked for compression — {len(compressed)} block(s)",
            "",
            "Retained, but shortened before narration (rule COH-02).",
            "",
        ]
    return "\n".join(lines).rstrip() + "\n"
