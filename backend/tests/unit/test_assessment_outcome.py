# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Table-driven tests for every outcome rule in 05 §10 (E5.4) and the vocabulary rule (E5.7)."""

from __future__ import annotations

from typing import Any

import pytest

from openepi.core.assessment import (
    AUTHORITY_NOTICE,
    FORBIDDEN_OUTCOME_WORDS,
    OUTCOMES,
    ItemFacts,
    decide,
)

APPLIES = ItemFacts("applies", True, "obligation")
APPLIES_IF = ItemFacts("applies_if", True, "obligation", conditions=("the contract exceeds 75,000 dollars",))
UNVERIFIED = ItemFacts("applies", False, "obligation")
NOT_APPLICABLE = ItemFacts("does_not_apply", True, "obligation")
UNKNOWN = ItemFacts("cannot_determine", True, "obligation")
CONTRADICTED = ItemFacts("applies", True, "prohibition", contradicted_by_situation=True)
CONTRADICTED_PERMISSION = ItemFacts("applies", True, "permission", contradicted_by_situation=True)
WITH_MISSING_FACT = ItemFacts("applies", True, "obligation", missing_facts=("contract value",))

CASES: list[tuple[str, list[ItemFacts], dict[str, Any], str]] = [
    ("verified items, nothing open", [APPLIES], {}, "supported"),
    ("an item applies only if", [APPLIES, APPLIES_IF], {}, "conditional"),
    ("missing information listed", [APPLIES], {"missing_information": 1}, "conditional"),
    ("an item needs a fact", [WITH_MISSING_FACT], {}, "conditional"),
    ("situation contradicts a prohibition", [APPLIES, CONTRADICTED], {}, "potentially_inconsistent"),
    ("contradiction outranks conditions", [APPLIES_IF, CONTRADICTED], {}, "potentially_inconsistent"),
    ("a permission cannot be contradicted", [APPLIES, CONTRADICTED_PERMISSION], {}, "supported"),
    ("a potential conflict", [APPLIES], {"potential_conflicts": 1}, "conflicting_requirements"),
    ("nothing applies", [NOT_APPLICABLE, UNKNOWN], {}, "insufficient_information"),
    ("no items at all", [], {}, "insufficient_information"),
    ("coverage too low", [APPLIES], {"coverage_ok": False}, "insufficient_information"),
    ("evidence failed to verify", [APPLIES, UNVERIFIED], {}, "human_review_required"),
    ("all evidence failed", [UNVERIFIED], {}, "human_review_required"),
    ("interpretation flagged", [APPLIES], {"interpretation_flags": ["'administrative decision' is unclear"]},
     "human_review_required"),
    ("review outranks conflicts", [APPLIES, UNVERIFIED], {"potential_conflicts": 2}, "human_review_required"),
    ("conflicts outrank insufficiency", [], {"potential_conflicts": 1}, "conflicting_requirements"),
]  # fmt: skip


@pytest.mark.parametrize(("name", "items", "context", "expected"), CASES, ids=[c[0] for c in CASES])
def test_outcome_table(name: str, items: list[ItemFacts], context: dict[str, Any], expected: str) -> None:
    decision = decide(items, **context)
    assert decision.outcome == expected
    assert decision.basis.endswith(".")


def test_every_outcome_is_reachable() -> None:
    assert {c[3] for c in CASES} == set(OUTCOMES)


def test_unverified_items_are_removed_and_counted() -> None:
    decision = decide([APPLIES, UNVERIFIED, APPLIES_IF])
    assert decision.kept == (0, 2) and decision.removed_unverified == 1
    assert "did not verify" in decision.reasons_for_review[0]


def test_no_outcome_sounds_like_a_decision() -> None:
    for outcome in OUTCOMES:
        assert not any(word in outcome for word in FORBIDDEN_OUTCOME_WORDS), outcome
    assert "Not an organizational decision" in AUTHORITY_NOTICE


def test_keyword_query_keeps_distinctive_words_once() -> None:
    from openepi.infra.assessments import keyword_query

    assert keyword_query("Can I book flights myself? Flights must be booked.") == (
        "book or flights or myself or booked"
    )
    assert keyword_query("Is it? 2025 a b") == ""
