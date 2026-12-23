# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Assessments: ask which policy text bears on a question or situation (E5)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field

from openepi.api.deps import CurrentPrincipal, DbConn
from openepi.core.assessment import AUTHORITY_NOTICE, Outcome
from openepi.infra import assessments as store
from openepi.infra import reviews

router = APIRouter(prefix="/v1", tags=["assessments"])


class AssessmentRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000, description="What you want to know")
    situation: str | None = Field(
        default=None, max_length=8000, description="The facts of the case, if any. Sent to the model as given"
    )
    as_of: date | None = Field(default=None, description="Policies in effect on this date; today if omitted")


class Queued(BaseModel):
    assessment_id: UUID
    job_id: UUID = Field(description="Follow it at GET /v1/jobs/{job_id}")


class Assessment(BaseModel):
    id: UUID
    question: str
    situation: str | None
    as_of: date
    created_at: datetime
    job_id: UUID | None
    status: Literal["pending", "done", "failed"]
    outcome: Outcome | None = Field(description="Computed by code from verified findings, never by the model")
    authority_notice: str = AUTHORITY_NOTICE
    result: dict[str, Any] | None = Field(
        description="The assessment envelope (05 §10) once done: findings with verified evidence, missing "
        "information, potential conflicts, review reasons, sources considered and provenance"
    )
    error: str | None
    completed_at: datetime | None


@router.post("/assessments", response_model=Queued, status_code=status.HTTP_202_ACCEPTED)
def create_assessment(
    body: AssessmentRequest, request: Request, conn: DbConn, principal: CurrentPrincipal
) -> Queued:
    """Queue an assessment. Only provisions you may see are considered, and only you and
    administrators can read the result. The question, the situation and the candidate provisions
    go to the configured model, subject to each source's model rule and the monthly budget."""
    if request.app.state.settings.llm_provider == "none":
        raise HTTPException(status.HTTP_409_CONFLICT, "text generation is off (OPENEPI_LLM_PROVIDER=none)")
    question = body.question.strip()
    if not question:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "the question is empty")
    situation = (body.situation or "").strip() or None
    assessment_id, job_id = store.create(conn, principal, question, situation, body.as_of or date.today())
    return Queued(assessment_id=assessment_id, job_id=job_id)


@router.get("/assessments/{assessment_id}", response_model=Assessment)
def get_assessment(assessment_id: UUID, conn: DbConn, principal: CurrentPrincipal) -> dict[str, Any]:
    """An assessment you asked (administrators: any in the organization), with its result once
    the job has finished. Findings are AI interpretation; each shows its current human review
    state. Rely on the quotes."""
    row = store.get(conn, principal, assessment_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "assessment not found")
    envelope = row["envelope"]
    if envelope:  # the stored answer never changes; its findings' review state is current
        ids = [UUID(i["finding_id"]) for i in envelope["items"]]
        state = reviews.states(conn, principal.org_id, "finding", ids)
        envelope = envelope | {
            "items": [
                i | {"review_state": state[UUID(i["finding_id"])]["review_state"]} for i in envelope["items"]
            ]
        }
    return row | {"status": row["status"] or "pending", "result": envelope}
