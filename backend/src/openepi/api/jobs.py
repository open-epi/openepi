# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Background job status, for the principal that queued the job and for administrators."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from openepi.api.deps import CurrentPrincipal, DbConn

router = APIRouter(prefix="/v1", tags=["jobs"])


class Job(BaseModel):
    id: UUID
    kind: str
    status: str
    attempts: int
    max_attempts: int
    result: dict[str, Any] | None
    error: str | None = Field(description="Internal error text; shown to administrators only")
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


@router.get("/jobs/{job_id}", response_model=Job)
def get_job(job_id: UUID, conn: DbConn, principal: CurrentPrincipal) -> dict[str, Any]:
    row = conn.execute(
        """SELECT id, kind, status, attempts, max_attempts, result, error, created_at, started_at,
                  finished_at
           FROM job WHERE id = %s AND org_id = %s AND (%s OR created_by = %s)""",
        (job_id, principal.org_id, principal.is_admin, f"{principal.kind}:{principal.handle}"),
    ).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not found")
    if not principal.is_admin:
        row["error"] = None
    return row
