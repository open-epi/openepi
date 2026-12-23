# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""People and agents manage their own API tokens (E9.3).

A token made through the API is always scoped and always expires. It gets the roles and access
groups asked for, which must be ones the caller has on this request, or else exactly what the
caller has on this request. So a scoped token can only make tokens as narrow or narrower, and a
token never outlives the token that made it.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from openepi.core.provenance import ActorType
from openepi.infra import audit, auth
from openepi.infra.audit import Actor, AuditEvent
from openepi.infra.db import Conn

_COLUMNS = """t.id, t.name, t.prefix, t.kind, t.roles, t.created_at, t.expires_at, t.last_used_at,
              t.revoked_at, t.created_by,
              (SELECT coalesce(array_agg(g.slug ORDER BY g.slug), '{}') FROM access_group g
               WHERE g.id = ANY(t.access_groups)) AS access_groups,
              t.access_groups IS NULL AS all_groups"""


REFUSALS = {
    "roles": "a token may only have roles you have on this request",
    "groups": "a token may only have access groups you have on this request",
    "outlives": "a token may not outlive the token used to make it",
    "days": "expires_in_days is outside the allowed range",
}


class TokenRefusedError(ValueError):
    """The token cannot be made as asked; ``code`` is a key of REFUSALS."""

    def __init__(self, code: str) -> None:
        super().__init__(REFUSALS[code])
        self.code = code


def create_own(
    conn: Conn,
    principal: auth.Principal,
    name: str,
    expires_in_days: int,
    max_days: int,
    roles: list[str] | None = None,
    group_slugs: list[str] | None = None,
) -> tuple[str, dict[str, Any]]:
    if not 1 <= expires_in_days <= max_days:
        raise TokenRefusedError("days")
    chosen_roles = set(principal.roles) if roles is None else set(roles)
    if not all(principal.has_role(r) for r in chosen_roles):
        raise TokenRefusedError("roles")
    if group_slugs is None:
        chosen_groups = set(principal.access_groups)
    else:
        found = conn.execute(
            "SELECT id, slug FROM access_group WHERE org_id = %s AND slug = ANY(%s) AND id = ANY(%s)",
            (principal.org_id, list(set(group_slugs)), list(principal.access_groups)),
        ).fetchall()
        if len(found) != len(set(group_slugs)):
            raise TokenRefusedError("groups")
        chosen_groups = {g["id"] for g in found}
    now = _now(conn)
    expires_at = now + timedelta(days=expires_in_days)
    if principal.token_expires_at is not None and expires_at > principal.token_expires_at:
        raise TokenRefusedError("outlives")
    token = auth.create_token(
        conn, principal.id, name, expires_at, roles=chosen_roles, access_groups=chosen_groups,
        created_by=principal.id,
    )  # fmt: skip
    row = _by_token(conn, token)
    audit.record(
        conn,
        principal.org_id,
        _actor(principal),
        AuditEvent(
            "api_token.created",
            "principal",
            str(principal.id),
            data={
                "token_id": str(row["id"]),
                "name": name,
                "prefix": row["prefix"],
                "roles": sorted(chosen_roles),
                "access_groups": row["access_groups"],
                "expires_at": expires_at.isoformat(),
                "by_token": str(principal.token_id),
            },
        ),
    )
    return token, row


def list_own(conn: Conn, principal_id: UUID) -> list[dict[str, Any]]:
    return conn.execute(
        f"SELECT {_COLUMNS} FROM api_token t WHERE t.principal_id = %s ORDER BY t.created_at DESC",  # noqa: S608
        (principal_id,),
    ).fetchall()


def revoke_own(conn: Conn, principal: auth.Principal, token_id: UUID) -> bool:
    """Revoke one of the caller's own tokens. False if there is no such token of theirs."""
    row = conn.execute(
        """UPDATE api_token SET revoked_at = coalesce(revoked_at, now())
           WHERE id = %s AND principal_id = %s RETURNING prefix""",
        (token_id, principal.id),
    ).fetchone()
    if row is None:
        return False
    audit.record(
        conn,
        principal.org_id,
        _actor(principal),
        AuditEvent(
            "api_token.revoked",
            "principal",
            str(principal.id),
            data={"token_id": str(token_id), "prefix": row["prefix"]},
        ),
    )
    return True


def _by_token(conn: Conn, token: str) -> dict[str, Any]:
    row = conn.execute(
        f"SELECT {_COLUMNS} FROM api_token t WHERE t.token_sha256 = %s",  # noqa: S608
        (hashlib.sha256(token.encode()).hexdigest(),),
    ).fetchone()
    assert row is not None
    return row


def _actor(p: auth.Principal) -> Actor:
    return Actor(ActorType.USER, f"{p.kind}:{p.handle}")  # as for every other API action


def _now(conn: Conn) -> datetime:
    row = conn.execute("SELECT now() AS now").fetchone()
    assert row is not None
    value: datetime = row["now"]
    return value
