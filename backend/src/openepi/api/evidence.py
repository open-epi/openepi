# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Evidence: verifiable pointers into document versions, and their verification."""

from __future__ import annotations

from dataclasses import asdict
from datetime import date, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field, model_validator

from openepi.api.deps import Blobs, CurrentPrincipal, DbConn, require_role
from openepi.core.provenance import ActorType
from openepi.infra import documents as docs
from openepi.infra import evidence as store
from openepi.infra.audit import Actor
from openepi.infra.auth import Principal

router = APIRouter(prefix="/v1", tags=["evidence"])

Citer = Annotated[Principal, Depends(require_role("reviewer", "policy_owner", "admin"))]


class EvidenceIn(BaseModel):
    version_id: UUID
    quote: str | None = Field(
        default=None,
        max_length=20_000,
        description="Words to find in the version's text. Typography (quotes, dashes, spacing) is ignored; "
        "the words must occur exactly once in the searched range.",
    )
    provision_id: UUID | None = Field(
        default=None, description="Search for the quote only within this provision"
    )
    char_start: int | None = Field(default=None, ge=0)
    char_end: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _one_way(self) -> EvidenceIn:
        if self.quote is None and (self.char_start is None or self.char_end is None):
            raise ValueError("give a quote, or both char_start and char_end")
        return self


class Evidence(BaseModel):
    id: UUID
    document_id: UUID
    document_title: str
    external_ref: str | None
    version_id: UUID
    seq: int
    version_label: str | None
    version_status: str
    effective_from: date | None
    effective_to: date | None
    source_url: str | None
    retrieved_at: datetime
    version_sha256: str
    canonical_sha256: str
    provision_id: UUID | None
    provision_path: str | None
    provision_label: str | None
    provision_heading: str | None
    page: int | None
    char_start: int
    char_end: int
    quote: str
    quote_sha256: str = Field(description="SHA-256 of the normalized quote")
    actor_type: str
    actor_id: str
    created_at: datetime
    context_before: str | None = None
    context_after: str | None = None


class VerificationOut(BaseModel):
    evidence_id: UUID
    status: str = Field(
        description="verified | quote_mismatch | text_altered | source_altered | source_missing | "
        "not_in_effect | effective_unknown. 'verified' means the quote is in the unaltered source at the "
        "recorded place and that version was in effect; it does not mean a claim built on it is correct."
    )
    level: int = Field(description="Highest level passed: 1 quote, 2 source integrity, 3 in effect")
    quote_matches_span: bool
    text_hash_matches: bool
    source_hash_matches: bool | None
    in_effect: bool | None
    as_of: date | None
    verified_at: datetime
    verifier: str
    details: list[str]


def _actor(p: Principal) -> Actor:
    return Actor(ActorType.USER if p.kind == "user" else ActorType.SYSTEM, f"{p.kind}:{p.handle}")


def _found[T](value: T | None) -> T:
    if value is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not found")
    return value


@router.post(
    "/evidence",
    response_model=Evidence,
    status_code=status.HTTP_201_CREATED,
    responses={200: {"description": "The same span already had evidence; it is returned"}},
)
def create_evidence(body: EvidenceIn, response: Response, conn: DbConn, principal: Citer) -> dict[str, Any]:
    try:
        result = store.create(
            conn,
            principal,
            _actor(principal),
            body.version_id,
            char_start=body.char_start,
            char_end=body.char_end,
            quote=body.quote,
            provision_id=body.provision_id,
        )
    except store.EvidenceError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    evidence_id, created = _found(result)
    if not created:
        response.status_code = status.HTTP_200_OK
    return _found(store.get(conn, principal, evidence_id))


@router.get("/evidence/{evidence_id}", response_model=Evidence)
def get_evidence(
    evidence_id: UUID,
    conn: DbConn,
    principal: CurrentPrincipal,
    context: Annotated[int, Query(ge=0, le=2000, description="Characters of surrounding text")] = 300,
) -> dict[str, Any]:
    return _found(store.get(conn, principal, evidence_id, context))


@router.get("/evidence/{evidence_id}/verify", response_model=VerificationOut)
def verify_evidence(
    evidence_id: UUID,
    conn: DbConn,
    principal: CurrentPrincipal,
    blobs: Blobs,
    as_of: Annotated[date | None, Query(description="Check the version was in effect on this date")] = None,
) -> VerificationOut:
    """Re-check the evidence now: the quote against the text, the text and the stored file against
    their hashes, and the version's effective dates."""
    result = _found(store.verify(conn, principal, blobs, evidence_id, as_of))
    return VerificationOut(**asdict(result))


@router.get("/document-versions/{version_id}/evidence", response_model=list[Evidence])
def list_evidence(version_id: UUID, conn: DbConn, principal: CurrentPrincipal) -> list[dict[str, Any]]:
    _found(docs.get_version(conn, principal, version_id))
    return store.list_for_version(conn, principal, version_id)
