# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-references between instruments, and the reference quality list."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field

from openepi.api.deps import CurrentPrincipal, DbConn
from openepi.infra import documents as docs
from openepi.infra import extraction
from openepi.infra import references as refs

router = APIRouter(prefix="/v1", tags=["references"])

Status = Literal[
    "resolved", "unresolved_document", "ambiguous", "unresolved_section", "target_not_in_effect",
    "superseded_target",
]  # fmt: skip
AsOf = Annotated[
    date | None,
    Query(description="Resolve against the versions in effect on this date (default: current versions)"),
]
Limit = Annotated[int, Query(ge=1, le=refs.MAX_LIMIT)]
Offset = Annotated[int, Query(ge=0, le=100_000)]


class Target(BaseModel):
    document_id: UUID
    document_title: str
    version_id: UUID | None
    version_seq: int | None
    version_status: str | None
    provision_id: UUID | None
    provision_path: str | None
    provision_heading: str | None


class SupersededBy(BaseModel):
    document_id: UUID
    document_title: str


class Reference(BaseModel):
    id: UUID
    kind: Literal["references", "supersedes"] = Field(
        description="supersedes: the citing document says it replaces the target"
    )
    status: Status
    mention: str = Field(description="The words in the citing text")
    target_title: str | None = Field(description="Instrument named in the text; null: the same document")
    target_label: str | None = Field(description="Section, appendix or schedule named in the text")
    document_id: UUID
    document_title: str
    version_id: UUID
    provision_id: UUID
    provision_path: str
    provision_label: str | None
    provision_heading: str
    char_start: int
    char_end: int
    origin: Literal["deterministic"] = "deterministic"
    extractor: str
    target: Target | None = Field(description="null when no visible document matches, or several do")
    superseded_by: SupersededBy | None


def _shape(row: dict[str, Any]) -> dict[str, Any]:
    target = None
    if row["target_document_id"] is not None:
        target = {
            "document_id": row["target_document_id"],
            "document_title": row["target_document_title"],
            "version_id": row["target_version_id"],
            "version_seq": row["target_version_seq"],
            "version_status": row["target_version_status"],
            "provision_id": row["target_provision_id"],
            "provision_path": row["target_provision_path"],
            "provision_heading": row["target_provision_heading"],
        }
    superseded = None
    if row["superseded_by_document_id"] is not None:
        superseded = {
            "document_id": row["superseded_by_document_id"],
            "document_title": row["superseded_by_document_title"],
        }
    return {**row, "target": target, "superseded_by": superseded}


def _not_found(what: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, f"{what} not found")


@router.get("/document-versions/{version_id}/references", response_model=list[Reference])
def version_references(
    version_id: UUID, conn: DbConn, principal: CurrentPrincipal, as_of: AsOf = None,
    limit: Limit = 200, offset: Offset = 0,
) -> list[dict[str, Any]]:  # fmt: skip
    """Cross-references made by one version, resolved for the caller."""
    if docs.get_version(conn, principal, version_id) is None:
        raise _not_found("version")
    query = refs.ReferenceQuery(as_of=as_of, version_id=version_id, limit=limit, offset=offset)
    return [_shape(r) for r in refs.list_references(conn, principal, query)]


@router.get("/documents/{document_id}/referenced-by", response_model=list[Reference])
def referenced_by(
    document_id: UUID, conn: DbConn, principal: CurrentPrincipal, as_of: AsOf = None,
    limit: Limit = 200, offset: Offset = 0,
) -> list[dict[str, Any]]:  # fmt: skip
    """References to this document from the versions in effect of documents the caller may see."""
    if docs.get_document(conn, principal, document_id) is None:
        raise _not_found("document")
    query = refs.ReferenceQuery(as_of=as_of, target_document_id=document_id, limit=limit, offset=offset)
    return [_shape(r) for r in refs.list_references(conn, principal, query)]


@router.get("/quality/references", response_model=list[Reference])
def reference_problems(
    conn: DbConn, principal: CurrentPrincipal, as_of: AsOf = None,
    source_id: UUID | None = None, document_id: UUID | None = None,
    limit: Limit = 200, offset: Offset = 0,
) -> list[dict[str, Any]]:  # fmt: skip
    """Broken, ambiguous and superseded references in the versions in effect.

    A reference to a document outside the caller's access groups is reported as
    `unresolved_document`, exactly as if the document did not exist.
    """
    query = refs.ReferenceQuery(
        as_of=as_of,
        source_id=source_id,
        document_id=document_id,
        problems_only=True,
        limit=limit,
        offset=offset,
    )
    return [_shape(r) for r in refs.list_references(conn, principal, query)]


class DefinedTerm(BaseModel):
    id: UUID
    term: str
    definition: str = Field(description="The defining sentence; for an alias, the words it stands for")
    rule: Literal["quoted_means", "definitions_list", "alias"]
    provision_id: UUID
    provision_path: str
    provision_heading: str
    char_start: int
    char_end: int
    origin: Literal["deterministic"] = "deterministic"
    extractor: str


class DatedStatement(BaseModel):
    id: UUID
    role: Literal["effective", "approved", "review"]
    value: date
    sentence: str
    provision_id: UUID
    provision_path: str
    provision_heading: str
    char_start: int
    char_end: int
    origin: Literal["deterministic"] = "deterministic"
    extractor: str


@router.get(
    "/document-versions/{version_id}/defined-terms", response_model=list[DefinedTerm], tags=["extraction"]
)
def defined_terms(version_id: UUID, conn: DbConn, principal: CurrentPrincipal) -> list[dict[str, Any]]:
    """Terms the version defines, with the defining sentence and its location."""
    if docs.get_version(conn, principal, version_id) is None:
        raise _not_found("version")
    return extraction.list_defined_terms(conn, principal, version_id)


@router.get("/document-versions/{version_id}/dates", response_model=list[DatedStatement], tags=["extraction"])
def dated_statements(version_id: UUID, conn: DbConn, principal: CurrentPrincipal) -> list[dict[str, Any]]:
    """Dates the text gives as effective, approved or review dates. Informational: the version's
    own effective dates are set by people (PATCH /v1/document-versions/{id})."""
    if docs.get_version(conn, principal, version_id) is None:
        raise _not_found("version")
    return extraction.list_dated_statements(conn, principal, version_id)


class TermSource(BaseModel):
    document_id: UUID
    document_title: str
    version_id: UUID


class TermProblem(BaseModel):
    status: Literal["defined_elsewhere"] = Field(
        description="The term is defined in another document in effect, which this one does not cite"
    )
    rule: str = Field(description="The documented rule that found it")
    term: str
    uses: int = Field(description='How often the version writes "the <term>"')
    version_id: UUID
    document_id: UUID
    document_title: str
    source_id: UUID
    provision_id: UUID | None
    provision_path: str | None
    provision_heading: str | None
    char_start: int = Field(description="First use")
    char_end: int
    defined_in: list[TermSource]
    origin: Literal["deterministic"] = "deterministic"


@router.get("/quality/terms", response_model=list[TermProblem], tags=["extraction"])
def term_problems(
    conn: DbConn, principal: CurrentPrincipal, as_of: AsOf = None,
    source_id: UUID | None = None, document_id: UUID | None = None,
    limit: Limit = 200, offset: Offset = 0,
) -> list[dict[str, Any]]:  # fmt: skip
    """Capitalised defined terms a version uses ("the Supplier") but neither defines nor gets from a
    document it cites. Only definitions the caller may see count."""
    return extraction.list_term_problems(
        conn, principal, as_of=as_of, source_id=source_id, document_id=document_id, limit=limit, offset=offset
    )


class InjectionFlag(BaseModel):
    id: UUID
    rule: Literal[
        "instruction_override", "ai_addressed", "role_marker", "prompt_reference", "hidden_characters"
    ]
    excerpt: str = Field(description="The flagged sentence, shortened; hidden characters shown as <U+XXXX>")
    version_id: UUID
    document_id: UUID
    document_title: str
    source_id: UUID
    provision_id: UUID
    provision_path: str
    provision_heading: str
    char_start: int
    char_end: int
    origin: Literal["deterministic"] = "deterministic"
    extractor: str


@router.get(
    "/document-versions/{version_id}/injection-flags", response_model=list[InjectionFlag], tags=["extraction"]
)
def version_injection_flags(
    version_id: UUID, conn: DbConn, principal: CurrentPrincipal
) -> list[dict[str, Any]]:
    """Text in this version that looks like an instruction to an AI system (prompt injection).
    A warning only: the text is unchanged and still searchable."""
    if docs.get_version(conn, principal, version_id) is None:
        raise _not_found("version")
    return extraction.list_injection_flags(conn, principal, version_id=version_id, limit=refs.MAX_LIMIT)


@router.get("/quality/injection", response_model=list[InjectionFlag], tags=["extraction"])
def injection_problems(
    conn: DbConn, principal: CurrentPrincipal, as_of: AsOf = None, source_id: UUID | None = None,
    limit: Limit = 200, offset: Offset = 0,
) -> list[dict[str, Any]]:  # fmt: skip
    """Injection flags in the versions in effect that the caller may see."""
    return extraction.list_injection_flags(
        conn, principal, as_of=as_of, source_id=source_id, limit=limit, offset=offset
    )
