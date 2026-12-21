# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from typing import Any

from openepi.core import prompts
from openepi.core import statements as st

TEXT = (
    "## 2. Retention\n\nRecords must be kept for seven years. Records must be kept safe.\n\n"
    "## 3. Review\n\nIt is reviewed."
)
P1 = st.ProvisionText("id-1", "p1", 0, TEXT.index("## 3."), TEXT[: TEXT.index("## 3.")])
P2 = st.ProvisionText("id-2", "p2", TEXT.index("## 3."), len(TEXT), TEXT[TEXT.index("## 3.") :])


def make(**over: Any) -> st.ExtractedStatement:
    fields: dict[str, Any] = {
        "provision": "p1",
        "kind": "obligation",
        "quote": "Records must be kept for seven years.",
        "text": "Keep records for seven years.",
        "modality_cue": "must",
        "subject": None,
        "action": "keep records",
        "object": "records",
        "conditions": [],
        "facets": {"data_categories": [], "thresholds": [], "domains": ["records"]},
    }
    return st.ExtractedStatement.model_validate(fields | over)


def test_the_prompt_is_registered_with_a_strict_schema() -> None:
    assert prompts.get("statements.extract@1") is st.PROMPT
    schema = st.PROMPT.schema()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "object":
                # Strict structured output (OpenAI and Anthropic): closed objects, every field required.
                assert node.get("additionalProperties") is False, node
                assert set(node.get("required", [])) == set(node["properties"]), node
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(schema)


def test_batches_keep_order_skip_headings_and_respect_the_limit() -> None:
    def p(i: int, n: int) -> st.ProvisionText:
        return st.ProvisionText(str(i), f"p{i}", 0, n, "x" * n)

    groups = st.batches([p(0, 5), p(1, 50), p(2, 60), p(3, 200), p(4, 30)], limit=120)
    assert [[x.ref for x in g] for g in groups] == [["p1", "p2"], ["p3"], ["p4"]]


def test_quotes_are_verified_inside_their_own_provision() -> None:
    checked, dropped = st.check(TEXT, {"p1": P1, "p2": P2}, [make()])
    assert dropped == 0
    [c] = checked
    assert c.verified and c.provision_id == "id-1"
    assert TEXT[c.char_start : c.char_end] == "Records must be kept for seven years."  # type: ignore[misc]


def test_typography_differences_still_verify() -> None:
    [c], _ = st.check(TEXT, {"p1": P1}, [make(quote="Records  must be kept\nfor seven years.")])
    assert c.verified


def test_unverifiable_quotes_are_kept_but_marked() -> None:
    statements = [
        make(quote="Records must be kept for ten years."),  # not in the text
        make(quote="Records must be kept"),  # twice in the provision
        make(provision="p2"),  # in the text, but not in the provision it cites
    ]
    checked, _ = st.check(TEXT, {"p1": P1, "p2": P2}, statements)
    assert [c.verified for c in checked] == [False, False, False]
    assert all(c.char_start is None and c.problem for c in checked)
    assert "2 times" in (checked[1].problem or "")


def test_unknown_provisions_and_empty_restatements_are_dropped() -> None:
    checked, dropped = st.check(TEXT, {"p1": P1}, [make(provision="p9"), make(text="  ")])
    assert checked == [] and dropped == 2


def test_fields_are_trimmed_and_conditions_checked() -> None:
    long = "a" * 2000
    s = make(
        text=long,
        subject="  ",
        conditions=[
            {"text": "when stored", "quote": "Records must be kept safe."},
            {"text": "when lost", "quote": "Records are lost."},
            {"text": " ", "quote": "x"},
        ],
    )
    [c], _ = st.check(TEXT, {"p1": P1}, [s])
    assert len(c.statement.text) == st.MAX_TEXT and c.statement.subject is None
    assert [(x["text"], x["verified"]) for x in c.conditions] == [("when stored", True), ("when lost", False)]
