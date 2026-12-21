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

from pydantic import BaseModel, ConfigDict

from openepi.core.prompts import Prompt, register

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


# ------------------------------------------------------------------ the judgement prompt (E5.1)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProposedItem(_Strict):
    candidate: str
    quote: str
    applicability: Applicability
    statement_kind: str
    text: str
    responsible_actor: str | None
    conditions: list[str]
    missing_facts: list[str]
    contradicted_by_situation: bool


class ProposedConflict(_Strict):
    items: list[int]
    reason: str


class Judgement(_Strict):
    summary: str
    items: list[ProposedItem]
    potential_conflicts: list[ProposedConflict]
    interpretation_flags: list[str]


ASSESS_INSTRUCTIONS = """\
You help people find which parts of their organization's policies bear on a question or a
situation. You do not decide anything and you never approve, allow or authorize anything:
you point to the policy text and say how it relates.

The data blocks hold candidate provisions from the organization's policies; each block's ref
identifies it. The question and situation are in the user message before the blocks.

For each candidate that bears on the question or situation, return one item:
- candidate: the ref of the block. Cite only refs that appear in the blocks.
- quote: the shortest exact, contiguous passage from that block that supports the item,
  copied character for character.
- applicability: applies (it bears on the situation as described), applies_if (it would bear
  only if something not stated is true), does_not_apply (it looks relevant but the text shows
  it does not), or cannot_determine.
- statement_kind: obligation, prohibition, permission, exception, responsibility,
  approval_requirement, definition, procedure_step, condition or other.
- text: one plain sentence saying what the provision requires or allows, in relation to the
  situation.
- responsible_actor: who must act, as the text names them, or null.
- conditions: for applies_if, the conditions that would make it apply; otherwise empty.
- missing_facts: questions whose answers the situation does not give and that decide whether
  or how the item applies; empty when none.
- contradicted_by_situation: true only if the situation as described would break this
  obligation or prohibition.

Also return a summary of two or three sentences that relies only on the items; any potential
conflicts between items (by their positions in your items list, with the reason); and
interpretation_flags for any wording whose meaning is unclear enough that a person should
decide it. Leave out candidates that do not bear on the question. If none do, return no items.
Answer with a JSON object only."""

ASSESS_PROMPT = register(
    Prompt(
        id="assess.situation",
        version=1,
        instructions=ASSESS_INSTRUCTIONS,
        output=Judgement,
        description="Which candidate provisions bear on a question or situation (E5.1)",
    )
)
