# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Relationships between provisions that a model inferred, with a checked quote from each side."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from openepi.api.deps import CurrentPrincipal, DbConn, require_role
from openepi.core.provenance import ActorType
from openepi.core.relationships import RelationshipType
from openepi.core.review import Authority, ReviewState
from openepi.infra import audit, jobs, reviews
from openepi.infra import documents as docs
from openepi.infra import relationships as store
from openepi.infra.audit import Actor, AuditEvent
from openepi.infra.auth import Principal

router = APIRouter(prefix="/v1", tags=["relationships"])

Curator = Annotated[Principal, Depends(require_role("admin", "policy_owner"))]


class Queued(BaseModel):
    job_id: UUID
    status: str = "queued"


class End(BaseModel):
    provision_id: UUID
    version_id: UUID
    document_id: UUID
    document: str
    path: str | None
    heading: str | None
    quote: str = Field(description="Exact words from this provision, found by code")
    char_start: int
    char_end: int


class Relationship(BaseModel):
    id: UUID
    type: RelationshipType
    source: End = Field(description="The provision that implements, makes the exception or assigns")
    target: End = Field(description="The provision it relates to")
    rationale: str
    origin: Literal["ai_inferred"]
    model_call_id: UUID
    created_at: datetime
    review_state: ReviewState
    authority: Authority


class Run(BaseModel):
    id: UUID
    status: str
    prompt: str
    calls: int
    failed_calls: int
    links: int
    dropped: int = Field(description="Proposals whose quotes were not both found, or repeats")
    detail: str | None
    created_at: datetime


class VersionRelationships(BaseModel):
    run: Run | None = Field(description="This version's latest inference run; null if none has run")
    relationships: list[Relationship] = Field(
        description="Links from or to this version's provisions whose both ends you can see"
    )


def _end(row: dict[str, Any], side: str) -> dict[str, Any]:
    return {
        "provision_id": row[f"{side}_provision_id"], "version_id": row[f"{side}_version_id"],
        "document_id": row[f"{side}_document_id"], "document": row[f"{side}_document"],
        "path": row[f"{side}_path"], "heading": row[f"{side}_heading"], "quote": row[f"{side}_quote"],
        "char_start": row[f"{side}_start"], "char_end": row[f"{side}_end"],
    }  # fmt: skip


def _shape(conn: DbConn, principal: Principal, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    state = reviews.states(conn, principal.org_id, "relationship", [r["id"] for r in rows])
    return [
        {
            "id": r["id"],
            "type": r["type"],
            "source": _end(r, "from"),
            "target": _end(r, "to"),
            "rationale": r["rationale"],
            "origin": r["origin"],
            "model_call_id": r["model_call_id"],
            "created_at": r["created_at"],
            "review_state": state[r["id"]]["review_state"],
            "authority": state[r["id"]]["authority"],
        }
        for r in rows
    ]


@router.post(
    "/document-versions/{version_id}/relationships",
    response_model=Queued,
    status_code=status.HTTP_202_ACCEPTED,
)
def infer_relationships(version_id: UUID, request: Request, conn: DbConn, principal: Curator) -> Queued:
    """Queue inference of implements, exception_to and assigns_responsibility links from each
    provision of this version to related provisions you can see. Each provision with candidates
    costs one model call; the source rules and budgets apply to every call."""
    version = docs.get_version(conn, principal, version_id)
    if version is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "version not found")
    if version["parse_status"] != "parsed":
        raise HTTPException(status.HTTP_409_CONFLICT, "the version is not parsed")
    if request.app.state.settings.llm_provider == "none":
        raise HTTPException(status.HTTP_409_CONFLICT, "text generation is off (OPENEPI_LLM_PROVIDER=none)")
    who = f"{principal.kind}:{principal.handle}"
    job_id = jobs.enqueue(
        conn, principal.org_id, store.INFER_JOB,
        {"version_id": str(version_id), "principal_id": str(principal.id)},
        created_by=who, max_attempts=1,
    )  # fmt: skip
    audit.record(
        conn,
        principal.org_id,
        Actor(ActorType.USER, who),
        AuditEvent("relationships.inference_requested", "document_version", str(version_id),
                   data={"job_id": str(job_id)}),
    )  # fmt: skip
    return Queued(job_id=job_id)


@router.get("/document-versions/{version_id}/relationships", response_model=VersionRelationships)
def version_relationships(
    version_id: UUID,
    conn: DbConn,
    principal: CurrentPrincipal,
    type: Annotated[RelationshipType | None, Query(description="Only this type")] = None,
) -> dict[str, Any]:
    """Inferred links from or to this version's provisions. AI-inferred: each carries an exact quote
    from both provisions and its review state; treat unreviewed links as suggestions."""
    if docs.get_version(conn, principal, version_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "version not found")
    rows = store.links_for_version(conn, principal, version_id, type)
    return {
        "run": store.latest_run(conn, principal, version_id),
        "relationships": _shape(conn, principal, rows),
    }


@router.get("/relationships/{relationship_id}", response_model=Relationship)
def get_relationship(relationship_id: UUID, conn: DbConn, principal: CurrentPrincipal) -> dict[str, Any]:
    row = store.get_link(conn, principal, relationship_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "relationship not found")
    return _shape(conn, principal, [row])[0]
