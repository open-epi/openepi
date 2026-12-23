# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Your own API tokens (E9.3): make scoped tokens that expire, list them, revoke them."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, StringConstraints

from openepi.api.deps import CurrentPrincipal, DbConn
from openepi.infra import tokens as store
from openepi.infra.auth import ROLES

router = APIRouter(prefix="/v1/tokens", tags=["tokens"])

Role = Annotated[str, StringConstraints(pattern="^(" + "|".join(ROLES) + ")$")]
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")]


class TokenRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200, description="What the token is for")
    expires_in_days: int = Field(ge=1, description="Required. At most OPENEPI_TOKEN_MAX_DAYS (default 90)")
    roles: list[Role] | None = Field(
        default=None, max_length=len(ROLES), description="Some of your roles. Omitted: all you have now"
    )
    access_groups: list[Slug] | None = Field(
        default=None, max_length=200, description="Slugs of some of your groups. Omitted: all you have now"
    )


class TokenInfo(BaseModel):
    id: UUID
    name: str
    prefix: str = Field(description="The token's first characters, to recognise it")
    kind: str = Field(description="`issued`, or `session` from a password sign-in")
    roles: list[str] | None = Field(description="null: all of your roles")
    access_groups: list[str] | None = Field(description="Slugs; null: all of your groups")
    created_at: datetime
    expires_at: datetime | None
    last_used_at: datetime | None
    revoked_at: datetime | None
    made_by_api: bool


class NewToken(TokenInfo):
    token: str = Field(description="Send as `Authorization: Bearer <token>`. Shown once")


def _info(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"], "name": row["name"], "prefix": row["prefix"], "kind": row["kind"],
        "roles": row["roles"], "access_groups": None if row["all_groups"] else row["access_groups"],
        "created_at": row["created_at"], "expires_at": row["expires_at"],
        "last_used_at": row["last_used_at"], "revoked_at": row["revoked_at"],
        "made_by_api": row["created_by"] is not None,
    }  # fmt: skip


@router.post("", response_model=NewToken, status_code=status.HTTP_201_CREATED)
def create_token(body: TokenRequest, request: Request, conn: DbConn, principal: CurrentPrincipal) -> Any:
    """Make a token for a script or an agent. It always expires, and has only roles and access
    groups you have on this request, so it can never do more than the token that made it."""
    try:
        token, row = store.create_own(
            conn, principal, body.name.strip(), body.expires_in_days,
            request.app.state.settings.token_max_days, body.roles, body.access_groups,
        )  # fmt: skip
    except store.TokenRefusedError as exc:
        detail = store.REFUSALS.get(exc.code, "refused")
        return JSONResponse({"detail": detail}, status_code=status.HTTP_403_FORBIDDEN)
    return _info(row) | {"token": token}


@router.get("", response_model=list[TokenInfo])
def list_tokens(conn: DbConn, principal: CurrentPrincipal) -> Any:
    """Your tokens, newest first, revoked and expired ones included. Never the tokens themselves."""
    return [_info(r) for r in store.list_own(conn, principal.id)]


@router.delete("/{token_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_token(token_id: UUID, conn: DbConn, principal: CurrentPrincipal) -> Response:
    """Revoke one of your tokens, including the one you are using."""
    if not store.revoke_own(conn, principal, token_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such token of yours")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
