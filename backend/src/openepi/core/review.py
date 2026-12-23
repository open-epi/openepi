# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Review state and authority (05 §3). Origin and review are separate axes: a review never
changes the record it judges; the record's current state is derived from its reviews."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, Literal

Verdict = Literal["confirmed", "rejected", "amended", "needs_policy_owner", "comment"]
ReviewState = Literal["unreviewed", "confirmed", "rejected", "amended", "needs_policy_owner"]
Authority = Literal["machine_derived_unreviewed", "human_reviewed", "organizational_decision"]
SubjectKind = Literal["statement", "finding", "relationship"]

REVIEWER_ROLES = ("reviewer", "policy_owner", "admin")  # may give a verdict; anyone who sees it may comment
DECISION_ROLE = "policy_owner"  # the only role whose review can be an organizational decision


def current(reviews: Iterable[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """The review that sets the state: the latest that is not a comment (reviews in time order)."""
    latest = None
    for r in reviews:
        if r["verdict"] != "comment":
            latest = r
    return latest


def state_of(review: Mapping[str, Any] | None) -> ReviewState:
    return "unreviewed" if review is None else review["verdict"]


def authority_of(review: Mapping[str, Any] | None) -> Authority:
    """How much weight a machine-derived record carries now. Only a confirmation counts as
    review; a decision needs decision authority. Rejected, amended or escalated records stay
    machine-derived: the amendment itself is the person's wording, shown with the review."""
    if review is None or review["verdict"] not in ("confirmed", "amended"):
        return "machine_derived_unreviewed"
    if review["decision_authority"]:
        return "organizational_decision"
    return "human_reviewed" if review["verdict"] == "confirmed" else "machine_derived_unreviewed"
