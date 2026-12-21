# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""The model call log and this month's usage. Administrators only."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from openepi.api.deps import DbConn, require_role
from openepi.infra import model_calls
from openepi.infra.auth import Principal

router = APIRouter(prefix="/v1", tags=["models"])
Admin = Annotated[Principal, Depends(require_role("admin"))]


class ModelCall(BaseModel):
    id: UUID
    occurred_at: datetime
    actor_id: str
    job_id: UUID | None
    prompt: str = Field(description="Registered prompt, as id@version")
    prompt_sha256: str
    attempt: int = Field(description="2 when the model was asked to repair an answer that did not fit")
    provider: str
    external: bool = Field(description="False only for a model the operator declared self-hosted")
    model_requested: str
    model: str | None = Field(description="The model that answered; null if none did")
    source_ids: list[UUID]
    input_refs: list[str] = Field(description="Records whose text was included; never the text itself")
    input_tokens: int | None
    output_tokens: int | None
    cost_estimate: Decimal | None
    latency_ms: int | None
    outcome: str
    detail: str | None


class UsageOut(BaseModel):
    since: datetime
    calls: int
    input_tokens: int
    output_tokens: int
    cost_estimate: Decimal
    monthly_token_budget: int | None
    monthly_cost_budget: Decimal | None


@router.get("/model-calls", response_model=list[ModelCall])
def list_model_calls(
    conn: DbConn,
    principal: Admin,
    prompt: Annotated[str | None, Query(max_length=200, description="Only this prompt (id@version)")] = None,
    outcome: Annotated[str | None, Query(max_length=40)] = None,
    job_id: UUID | None = None,
    before: Annotated[datetime | None, Query(description="Only calls before this time, for paging")] = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
) -> list[dict[str, Any]]:
    """Newest first. Holds identifiers, hashes and counts, never prompt or document text."""
    return conn.execute(
        """SELECT id, occurred_at, actor_id, job_id, prompt, prompt_sha256, attempt, provider, external,
                  model_requested, model, source_ids, input_refs, input_tokens, output_tokens,
                  cost_estimate, latency_ms, outcome, detail
           FROM model_call
           WHERE org_id = %(org)s
             AND (%(prompt)s::text IS NULL OR prompt = %(prompt)s)
             AND (%(outcome)s::text IS NULL OR outcome = %(outcome)s)
             AND (%(job)s::uuid IS NULL OR job_id = %(job)s)
             AND (%(before)s::timestamptz IS NULL OR occurred_at < %(before)s)
           ORDER BY occurred_at DESC, id
           LIMIT %(limit)s""",
        {
            "org": principal.org_id,
            "prompt": prompt,
            "outcome": outcome,
            "job": job_id,
            "before": before,
            "limit": limit,
        },
    ).fetchall()


@router.get("/model-usage", response_model=UsageOut)
def model_usage(request: Request, conn: DbConn, principal: Admin) -> UsageOut:
    """This calendar month (UTC) so far, against the install's budgets."""
    settings = request.app.state.settings
    since = model_calls.month_start(datetime.now(UTC))
    used = model_calls.usage(conn, principal.org_id, since)
    return UsageOut(
        since=since,
        calls=used.calls,
        input_tokens=used.input_tokens,
        output_tokens=used.output_tokens,
        cost_estimate=used.cost,
        monthly_token_budget=settings.llm_monthly_token_budget,
        monthly_cost_budget=settings.llm_monthly_cost_budget,
    )
