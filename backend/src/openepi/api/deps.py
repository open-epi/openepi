# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Request-scoped dependencies: database connection, authenticated principal, roles."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from dataclasses import replace
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from openepi.infra.auth import Principal, authenticate
from openepi.infra.blobs import BlobStore
from openepi.infra.db import Conn, set_access_context
from openepi.infra.opa import OPAClient, PolicyUnavailable

log = logging.getLogger("openepi.api.access")

_bearer = HTTPBearer(auto_error=False, description="API token (oepi_...)")


def get_conn(request: Request) -> Iterator[Conn]:
    """One connection and one transaction per request; committed if the handler succeeds."""
    with request.app.state.pool.connection() as conn:
        yield conn


DbConn = Annotated[Conn, Depends(get_conn)]


def get_principal(
    request: Request,
    conn: DbConn,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    principal = authenticate(conn, credentials.credentials) if credentials else None
    if principal is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "missing or invalid API token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    opa: OPAClient | None = getattr(request.app.state, "opa", None)
    if opa is not None:
        principal = _apply_access_policy(request, conn, principal, opa)
    set_access_context(conn, principal.org_id, principal.is_admin, principal.access_groups, principal.id)
    return principal


def _apply_access_policy(request: Request, conn: Conn, principal: Principal, opa: OPAClient) -> Principal:
    """Ask OPA about this request. OPA can refuse it or narrow roles and groups, never widen them."""
    groups = conn.execute(
        "SELECT id, slug FROM access_group WHERE id = ANY(%s) ORDER BY slug", (list(principal.access_groups),)
    ).fetchall()
    try:
        decision = opa.decide(_policy_input(request, principal, groups))
    except PolicyUnavailable as exc:
        log.error("access policy decision unavailable: %s", exc)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "access policy decision unavailable"
        ) from None
    if not decision.allow:
        log.info(
            "access policy refused %s %s for principal %s", request.method, request.url.path, principal.id
        )
        raise HTTPException(status.HTTP_403_FORBIDDEN, decision.reason or "refused by the access policy")
    roles = principal.roles if decision.roles is None else principal.roles & decision.roles
    kept = principal.access_groups
    if decision.access_groups is not None:
        named = decision.access_groups
        kept = frozenset(g["id"] for g in groups if str(g["id"]) in named or g["slug"] in named)
    return replace(principal, roles=roles, access_groups=kept)


def _policy_input(request: Request, principal: Principal, groups: list[dict[str, Any]]) -> dict[str, Any]:
    route = request.scope.get("route")
    endpoint = request.scope.get("endpoint")
    return {
        "action": getattr(route, "name", None) or getattr(endpoint, "__name__", None),
        "method": request.method,
        "route": getattr(route, "path", None),
        "path": request.url.path,
        "path_params": {k: str(v) for k, v in request.path_params.items()},
        "query": {k: request.query_params.getlist(k) for k in request.query_params},
        "principal": {
            "id": str(principal.id),
            "org_id": str(principal.org_id),
            "handle": principal.handle,
            "kind": principal.kind,
            "roles": sorted(principal.roles),
            "access_groups": [{"id": str(g["id"]), "slug": g["slug"]} for g in groups],
        },
    }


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
