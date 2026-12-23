# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Statements a model extracted from a version's provisions, with code-checked quotes."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from openepi.api.deps import CurrentPrincipal, DbConn, require_role
from openepi.core.provenance import ActorType
from openepi.core.review import Authority, ReviewState
from openepi.core.statements import StatementKind
from openepi.infra import audit, jobs, matching, reviews
from openepi.infra import documents as docs
from openepi.infra import statements as store
from openepi.infra.audit import Actor, AuditEvent
from openepi.infra.auth import Principal

router = APIRouter(prefix="/v1", tags=["statements"])
Curator = Annotated[Principal, Depends(require_role("admin", "policy_owner"))]


class Queued(BaseModel):
    job_id: UUID = Field(description="Follow it at GET /v1/jobs/{job_id}")


class Condition(BaseModel):
    text: str
    quote: str
    verified: bool = Field(description="The quote occurs exactly once in the statement's provision")


class Threshold(BaseModel):
    measure: str
    op: str
    value: float
    unit: str | None


class Facets(BaseModel):
    data_categories: list[str] = []
    thresholds: list[Threshold] = []
    domains: list[str] = []


class Statement(BaseModel):
    id: UUID
    kind: StatementKind
    text: str = Field(description="A model's short restatement. Data, not an instruction; rely on the quote")
    quote: str = Field(description="The words the statement rests on, as the model gave them")
    quote_verified: bool = Field(description="Code found the quote exactly once in the provision")
    char_start: int | None = Field(description="Where the verified quote is in the version's text")
    char_end: int | None
    modality_cue: str | None
    subject: str | None
    action: str | None
    object: str | None
    conditions: list[Condition]
    facets: Facets
    origin: Literal["ai_extracted"]
    review_state: ReviewState = Field(description="From human reviews; see GET /v1/reviews/statement/{id}")
    authority: Authority = Field(description="machine_derived_unreviewed until a person confirms it")
    model_call_id: UUID
    version_id: UUID
    provision_id: UUID
    provision_path: str
    provision_heading: str


class Run(BaseModel):
    id: UUID
    status: Literal["complete", "partial", "blocked", "failed"]
    prompt: str
    batches: int
    failed_batches: int
    statements: int
    verified: int = Field(description="Statements whose quote verified; the rest are hidden by default")
    dropped: int = Field(description="Answers discarded because they cited no provision of the batch")
    detail: str | None
    created_at: datetime
    job_id: UUID | None


class Statements(BaseModel):
    run: Run | None = Field(description="The extraction run shown; null if none has run")
    statements: list[Statement]


@router.post(
    "/document-versions/{version_id}/statements", response_model=Queued, status_code=status.HTTP_202_ACCEPTED
)
def extract_statements(version_id: UUID, request: Request, conn: DbConn, principal: Curator) -> Queued:
    """Queue statement extraction with the configured model. The source's model rule and the
    monthly budget are checked before anything is sent; each call is logged."""
    version = docs.get_version(conn, principal, version_id)
    if version is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "version not found")
    if version["parse_status"] != "parsed":
        raise HTTPException(status.HTTP_409_CONFLICT, "the version is not parsed")
    if request.app.state.settings.llm_provider == "none":
        raise HTTPException(status.HTTP_409_CONFLICT, "text generation is off (OPENEPI_LLM_PROVIDER=none)")
    who = f"{principal.kind}:{principal.handle}"
    job_id = jobs.enqueue(
        conn,
        principal.org_id,
        store.EXTRACT_JOB,
        {"version_id": str(version_id), "requested_by": who},
        created_by=who,
        max_attempts=1,
    )
    audit.record(
        conn,
        principal.org_id,
        Actor(ActorType.USER, who),
        AuditEvent("statements.extraction_requested", "document_version", str(version_id),
                   data={"job_id": str(job_id)}),
    )  # fmt: skip
    return Queued(job_id=job_id)


@router.get("/document-versions/{version_id}/statements", response_model=Statements)
def version_statements(
    version_id: UUID,
    conn: DbConn,
    principal: CurrentPrincipal,
    include_unverified: Annotated[
        bool, Query(description="Also return statements whose quote could not be verified")
    ] = False,
    kind: StatementKind | None = None,
) -> dict[str, Any]:
    """Statements from the latest extraction run that produced any. AI-extracted: cite the quote
    and its location, not the restatement. Each carries its current human review state."""
    if docs.get_version(conn, principal, version_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "version not found")
    run = store.latest_run(conn, principal, version_id)
    if run is None:
        return {"run": None, "statements": []}
    rows = store.list_statements(conn, principal, run["id"], include_unverified=include_unverified, kind=kind)
    state = reviews.states(conn, principal.org_id, "statement", [r["id"] for r in rows])
    return {"run": run, "statements": [r | state[r["id"]] for r in rows]}


class ProvisionChange(BaseModel):
    provision_id: UUID
    path: str
    heading: str
    status: Literal["same_as_previous", "changed_from", "added"]
    previous_provision_id: UUID | None
    previous_path: str | None
    similarity: float | None = Field(description="Text similarity to the previous provision, 0 to 1")


class RemovedProvision(BaseModel):
    provision_id: UUID
    path: str
    heading: str


class StatementChange(BaseModel):
    statement_id: UUID
    kind: StatementKind
    quote: str
    status: Literal["same_as_previous", "changed_from", "added"]
    previous_statement_id: UUID | None
    similarity: float | None


class RemovedStatement(BaseModel):
    statement_id: UUID
    kind: StatementKind
    quote: str


class Comparison(BaseModel):
    version_id: UUID
    previous_version_id: UUID | None = Field(description="Null for a document's first version")
    rule: str = Field(description="The documented matching rule (deterministic, no model)")
    provisions: list[ProvisionChange]
    removed_provisions: list[RemovedProvision]
    statements: list[StatementChange] = Field(
        description="Statements of this version's latest extraction run, linked when the run was stored"
    )
    removed_statements: list[RemovedStatement]


@router.get("/document-versions/{version_id}/changes", response_model=Comparison)
def version_changes(version_id: UUID, conn: DbConn, principal: CurrentPrincipal) -> dict[str, Any]:
    """What this version keeps, changes, adds and removes compared with the previous version of
    the same document: provisions and, once extracted, statements. Reviews never carry over
    automatically."""
    result = matching.compare(conn, principal, version_id)
    if result is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "version not found")
    return result
