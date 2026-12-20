# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Request-scoped dependencies: database connection, authenticated principal, roles."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from openepi.infra.auth import Principal, authenticate
from openepi.infra.blobs import BlobStore
from openepi.infra.db import Conn, set_access_context

_bearer = HTTPBearer(auto_error=False, description="API token (oepi_...)")


def get_conn(request: Request) -> Iterator[Conn]:
    """One connection and one transaction per request; committed if the handler succeeds."""
    with request.app.state.pool.connection() as conn:
        yield conn


DbConn = Annotated[Conn, Depends(get_conn)]


def get_principal(
    conn: DbConn, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]
) -> Principal:
    principal = authenticate(conn, credentials.credentials) if credentials else None
    if principal is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "missing or invalid API token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    set_access_context(conn, principal.org_id, principal.is_admin, principal.access_groups)
    return principal


CurrentPrincipal = Annotated[Principal, Depends(get_principal)]


def require_role(*roles: str) -> Callable[[Principal], Principal]:
    def check(principal: CurrentPrincipal) -> Principal:
        if not any(principal.has_role(r) for r in roles):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"requires role: {' or '.join(roles)}")
        return principal

    return check


def get_blobs(request: Request) -> BlobStore:
    store: BlobStore = request.app.state.blobs
    return store


Blobs = Annotated[BlobStore, Depends(get_blobs)]
