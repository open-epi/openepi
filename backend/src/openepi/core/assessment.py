# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""The assessment outcome, computed by code from verified items (05 §10, E5.4, E5.7).

A model proposes items: which statements apply to a situation, under which conditions, and
which facts are missing. Code then disposes. It keeps only items whose evidence verified, and
picks the outcome from a fixed table, in this order of precedence:

| Outcome                    | When                                                            |
|----------------------------|-----------------------------------------------------------------|
| human_review_required      | evidence failed verification, or an interpretation was flagged  |
| conflicting_requirements   | at least one potential conflict between included items          |
| insufficient_information   | no verified item applies (or may apply), or coverage too low    |
| potentially_inconsistent   | the situation contradicts a verified obligation or prohibition  |
| conditional                | an item applies only if something holds, or facts are missing   |
| supported                  | otherwise: verified items apply and nothing is open             |

No outcome means approval. The names are fixed here and checked by a test; the authority
notice goes with every assessment.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

Outcome = Literal[
    "supported",
    "conditional",
    "potentially_inconsistent",
    "conflicting_requirements",
    "insufficient_information",
    "human_review_required",
]
OUTCOMES: tuple[str, ...] = Outcome.__args__  # type: ignore[attr-defined]
Applicability = Literal["applies", "applies_if", "does_not_apply", "cannot_determine"]

AUTHORITY_NOTICE = (
    "Machine-generated analysis of the cited sources. Not an organizational decision or authorization."
)
# Words an outcome must never be named after: OpenEPI advises; it does not decide (E5.7).
FORBIDDEN_OUTCOME_WORDS = ("approve", "allow", "permit", "compliant", "compliance", "authoriz", "authoris")

_NORMATIVE = frozenset({"obligation", "prohibition"})


@dataclass(frozen=True)
class ItemFacts:
    """What code knows about one proposed item after verification."""

    applicability: Applicability
    verified: bool  # its evidence verified (quote found at its location, version in effect)
    statement_kind: str
    contradicted_by_situation: bool = False  # the model says the situation as described breaks it
    conditions: tuple[str, ...] = ()
    missing_facts: tuple[str, ...] = ()


@dataclass(frozen=True)
class Decision:
    outcome: Outcome
    basis: str
    kept: tuple[int, ...]  # indexes of the items that stay in the answer
    removed_unverified: int
    reasons_for_review: tuple[str, ...] = field(default_factory=tuple)


def decide(
    items: Sequence[ItemFacts],
    *,
    potential_conflicts: int = 0,
    missing_information: int = 0,
    interpretation_flags: Sequence[str] = (),
    coverage_ok: bool = True,
) -> Decision:
    """Compute the outcome. Unverified items are removed; their removal requires human review."""
    kept = tuple(i for i, item in enumerate(items) if item.verified)
    removed = len(items) - len(kept)
    verified = [items[i] for i in kept]
    relevant = [x for x in verified if x.applicability in ("applies", "applies_if")]
    open_facts = missing_information + sum(len(x.missing_facts) for x in relevant)
    reasons = list(interpretation_flags)
    if removed:
        reasons.insert(0, f"{removed} proposed item(s) were removed because their evidence did not verify")

    def out(outcome: Outcome, basis: str) -> Decision:
        return Decision(outcome, basis, kept, removed, tuple(reasons))

    if reasons:
        return out(
            "human_review_required", "A person should check this analysis: " + "; ".join(reasons) + "."
        )
    if potential_conflicts:
        return out(
            "conflicting_requirements",
            f"{potential_conflicts} potential conflict(s) between applicable requirements were found.",
        )
    if not relevant or not coverage_ok:
        why = "No verified requirement applies to the situation as described" if not relevant else (
            "The search did not cover enough of the corpus to rely on"
        )  # fmt: skip
        return out("insufficient_information", why + ".")
    if any(x.contradicted_by_situation and x.statement_kind in _NORMATIVE for x in relevant):
        return out(
            "potentially_inconsistent",
            "The situation as described appears to contradict a verified obligation or prohibition.",
        )
    if any(x.applicability == "applies_if" for x in relevant) or open_facts:
        return out("conditional", "Applicable requirements were found; some depend on facts not provided.")
    return out("supported", "Verified applicable requirements were found and no conditions remain open.")
