# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Search."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from openepi.api.deps import CurrentPrincipal, DbConn
from openepi.infra import search as engine

router = APIRouter(prefix="/v1", tags=["search"])


class Hit(BaseModel):
    provision_id: UUID
    path: str
    label: str | None
    heading: str
    level: int
    page: int | None
    char_start: int
    char_end: int
    version_id: UUID
    seq: int
    version_label: str | None
    version_status: str
    effective_from: date | None
    effective_to: date | None
    document_id: UUID
    document_title: str
    external_ref: str | None
    source_id: UUID
    rank: float
    snippet: str = Field(description="Matching words are wrapped in [[ ]]")


@router.get("/search", response_model=list[Hit])
def search(
    conn: DbConn,
    principal: CurrentPrincipal,
    q: Annotated[
        str,
        Query(
            min_length=1,
            max_length=500,
            description='Words to find. Supports "quoted phrases", OR, and -excluded words.',
        ),
    ],
    as_of: Annotated[date | None, Query(description="Search the versions in effect on this date")] = None,
    include_superseded: Annotated[bool, Query(description="Search every version")] = False,
    source_id: UUID | None = None,
    document_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=engine.MAX_LIMIT)] = 20,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
) -> list[dict[str, Any]]:
    """Keyword search over the provisions the caller may see. By default only current versions."""
    return engine.search(
        conn,
        principal,
        engine.SearchQuery(q, as_of, include_superseded, source_id, document_id, limit, offset),
    )
