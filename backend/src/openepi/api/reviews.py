# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Human review of statements and assessment findings (E8)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Self
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, model_validator

from openepi.api.deps import CurrentPrincipal, DbConn
from openepi.core.review import Authority, ReviewState, SubjectKind, Verdict
from openepi.infra import reviews as store

router = APIRouter(prefix="/v1", tags=["reviews"])


class ReviewRequest(BaseModel):
    subject_kind: SubjectKind
    subject_id: UUID
    verdict: Verdict
    comment: str | None = Field(default=None, max_length=4000)
    amended_text: str | None = Field(
        default=None, max_length=4000, description="Your corrected wording; required for `amended`"
    )
    decision_authority: bool = Field(
        default=False,
        description="Record this as the organization's decision. Policy owners only, statements only",
    )

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        amended = bool((self.amended_text or "").strip())
        if (self.verdict == "amended") != amended:
            raise ValueError("amended_text is required for `amended` and only allowed with it")
        if self.verdict == "comment" and not (self.comment or "").strip():
            raise ValueError("a comment needs text")
        if self.decision_authority and self.verdict not in ("confirmed", "rejected", "amended"):
            raise ValueError("decision authority goes with confirmed, rejected or amended")
        return self


class Review(BaseModel):
    id: UUID
    subject_kind: SubjectKind
    subject_id: UUID
    reviewer_id: UUID
    reviewer: str
    verdict: Verdict
    comment: str | None
    amended_text: str | None
    decision_authority: bool
    created_at: datetime


class ReviewHistory(BaseModel):
    subject_kind: SubjectKind
    subject_id: UUID
    review_state: ReviewState = Field(description="The latest verdict that is not a comment")
    authority: Authority
    reviews: list[Review] = Field(description="Oldest first. Append-only: nothing is ever changed")


@router.post("/reviews", response_model=Review, status_code=status.HTTP_201_CREATED)
def create_review(body: ReviewRequest, conn: DbConn, principal: CurrentPrincipal) -> Any:
    """Record a judgement on a statement or finding you can see. Verdicts need the reviewer,
    policy owner or admin role; anyone who can see the record may comment. The record itself is
    never changed."""
    try:
        return store.record(
            conn, principal, body.subject_kind, body.subject_id, body.verdict,
            comment=(body.comment or "").strip() or None,
            amended_text=(body.amended_text or "").strip() or None,
            decision_authority=body.decision_authority,
        )  # fmt: skip
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{body.subject_kind} not found") from exc
    except store.ReviewRefusedError as exc:
        # Returned, not raised, so the audit record of the refused attempt is kept.
        detail = store.REFUSALS.get(exc.code, "refused")
        return JSONResponse({"detail": detail}, status_code=status.HTTP_403_FORBIDDEN)


@router.get("/reviews/{subject_kind}/{subject_id}", response_model=ReviewHistory)
def review_history(
    subject_kind: SubjectKind, subject_id: UUID, conn: DbConn, principal: CurrentPrincipal
) -> dict[str, Any]:
    """Every review of a record and its current state."""
    rows = store.history(conn, principal, subject_kind, subject_id)
    if rows is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{subject_kind} not found")
    state = store.states(conn, principal.org_id, subject_kind, [subject_id])[subject_id]
    return {"subject_kind": subject_kind, "subject_id": subject_id, "reviews": rows} | state


@router.get("/reviews", response_model=list[Review])
def list_reviews(
    conn: DbConn,
    principal: CurrentPrincipal,
    reviewer_id: Annotated[UUID | None, Query(description="Whose reviews; yourself if omitted")] = None,
    limit: Annotated[int, Query(ge=1, le=store.MAX_LIMIT)] = 50,
) -> list[dict[str, Any]]:
    """Who reviewed what: one person's reviews, newest first, of records you can see."""
    return store.by_reviewer(conn, principal, reviewer_id or principal.id, limit)
