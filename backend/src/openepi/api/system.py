# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Who am I."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel

from openepi.api.deps import CurrentPrincipal

router = APIRouter(prefix="/v1", tags=["system"])


class Me(BaseModel):
    id: UUID
    handle: str
    kind: str
    roles: list[str]
    access_groups: list[UUID]


@router.get("/me", response_model=Me)
def me(principal: CurrentPrincipal) -> Me:
    return Me(
        id=principal.id,
        handle=principal.handle,
        kind=principal.kind,
        roles=sorted(principal.roles),
        access_groups=sorted(principal.access_groups),
    )
