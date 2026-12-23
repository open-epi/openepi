# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""API tokens and the authenticated principal.

Tokens look like ``oepi_<43 url-safe chars>``. Only their SHA-256 is stored. A principal's
roles decide what it may do; its access groups decide which sources it may see.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from openepi.infra.db import Conn

TOKEN_PREFIX = "oepi_"  # noqa: S105 - a public prefix, not a secret
ROLES = ("reader", "reviewer", "policy_owner", "admin")


@dataclass(frozen=True)
class Principal:
    id: UUID
    org_id: UUID
    handle: str
    kind: str
    roles: frozenset[str]
    access_groups: frozenset[UUID]
    token_id: UUID | None = None  # the token this request came with, if any

    @property
    def is_admin(self) -> bool:
        return "admin" in self.roles

    def has_role(self, role: str) -> bool:
        return role in self.roles or self.is_admin


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_token(
    conn: Conn, principal_id: UUID, name: str, expires_at: datetime | None = None, kind: str = "issued"
) -> str:
    """Create a token and return it. It is shown once and cannot be recovered.

    ``kind`` is "issued" (by an operator) or "session" (from a password sign-in; must expire).
    """
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    conn.execute(
        """INSERT INTO api_token (principal_id, name, prefix, token_sha256, expires_at, kind)
           VALUES (%s, %s, %s, %s, %s, %s)""",
        (principal_id, name, token[: len(TOKEN_PREFIX) + 6], _digest(token), expires_at, kind),
    )
    return token


def authenticate(conn: Conn, token: str) -> Principal | None:
    """Return the principal for a valid, unexpired, unrevoked token of an enabled principal."""
    if not token.startswith(TOKEN_PREFIX) or len(token) > 200:
        return None
    row = conn.execute(
        """UPDATE api_token t SET last_used_at = now()
           FROM principal p
           WHERE t.token_sha256 = %s AND t.principal_id = p.id
             AND t.revoked_at IS NULL AND (t.expires_at IS NULL OR t.expires_at > now())
             AND NOT p.disabled
           RETURNING p.id, p.org_id, p.handle, p.kind, p.roles, t.id AS token_id""",
        (_digest(token),),
    ).fetchone()
    return None if row is None else _principal(conn, row)


def load_principal(conn: Conn, principal_id: UUID) -> Principal | None:
    """An enabled principal by id, for work done later on its behalf (e.g. a queued fetch)."""
    row = conn.execute(
        "SELECT id, org_id, handle, kind, roles FROM principal WHERE id = %s AND NOT disabled",
        (principal_id,),
    ).fetchone()
    return None if row is None else _principal(conn, row)


def _principal(conn: Conn, row: dict[str, Any]) -> Principal:
    groups = conn.execute(
        "SELECT access_group_id FROM principal_access_group WHERE principal_id = %s", (row["id"],)
    ).fetchall()
    return Principal(
        id=row["id"],
        org_id=row["org_id"],
        handle=row["handle"],
        kind=row["kind"],
        roles=frozenset(row["roles"]),
        access_groups=frozenset(g["access_group_id"] for g in groups),
        token_id=row.get("token_id"),
    )


def create_principal(
    conn: Conn, org_id: UUID, handle: str, kind: str = "user", roles: tuple[str, ...] = ("reader",)
) -> UUID:
    unknown = set(roles) - set(ROLES)
    if unknown:
        raise ValueError(f"unknown roles: {', '.join(sorted(unknown))}")
    row = conn.execute(
        "INSERT INTO principal (org_id, kind, handle, roles) VALUES (%s, %s, %s, %s) RETURNING id",
        (org_id, kind, handle, list(roles)),
    ).fetchone()
    assert row is not None
    return UUID(str(row["id"]))


def create_access_group(conn: Conn, org_id: UUID, slug: str, name: str) -> UUID:
    row = conn.execute(
        "INSERT INTO access_group (org_id, slug, name) VALUES (%s, %s, %s) RETURNING id", (org_id, slug, name)
    ).fetchone()
    assert row is not None
    return UUID(str(row["id"]))


def add_to_group(conn: Conn, principal_id: UUID, access_group_id: UUID) -> None:
    conn.execute(
        """INSERT INTO principal_access_group (principal_id, access_group_id)
           VALUES (%s, %s) ON CONFLICT DO NOTHING""",
        (principal_id, access_group_id),
    )
