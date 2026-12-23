# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Operator tasks run from the command line: organizations, principals, groups and tokens.

These run with direct database access, so they are for the person operating the deployment.
Every change is written to the audit log with the actor ``cli``.
"""

from __future__ import annotations

from uuid import UUID

from openepi.core.provenance import ActorType
from openepi.infra import accounts, audit, auth
from openepi.infra.audit import Actor, AuditEvent
from openepi.infra.db import Conn

CLI = Actor(ActorType.SYSTEM, "cli")


class AdminError(ValueError):
    """A command could not be carried out; the message is shown to the operator."""


def org_id(conn: Conn, slug: str) -> UUID:
    row = conn.execute("SELECT id FROM organization WHERE slug = %s", (slug,)).fetchone()
    if row is None:
        raise AdminError(f"no organization {slug!r}")
    return UUID(str(row["id"]))


def principal_id(conn: Conn, org: UUID, handle: str) -> UUID:
    row = conn.execute("SELECT id FROM principal WHERE org_id = %s AND handle = %s", (org, handle)).fetchone()
    if row is None:
        raise AdminError(f"no principal {handle!r}")
    return UUID(str(row["id"]))


def ensure_org(conn: Conn, slug: str, name: str) -> tuple[UUID, bool]:
    row = conn.execute(
        """INSERT INTO organization (slug, name) VALUES (%s, %s)
           ON CONFLICT (slug) DO NOTHING RETURNING id""",
        (slug, name),
    ).fetchone()
    if row is None:
        return org_id(conn, slug), False
    org = UUID(str(row["id"]))
    audit.record(
        conn, org, CLI, AuditEvent("organization.created", "organization", str(org), data={"slug": slug})
    )
    return org, True


def add_principal(
    conn: Conn, org: UUID, handle: str, kind: str, roles: tuple[str, ...], groups: tuple[str, ...] = ()
) -> UUID:
    if conn.execute("SELECT 1 FROM principal WHERE org_id = %s AND handle = %s", (org, handle)).fetchone():
        raise AdminError(f"principal {handle!r} already exists")
    try:
        pid = auth.create_principal(conn, org, handle, kind, roles)
    except ValueError as exc:
        raise AdminError(str(exc)) from exc
    for slug in groups:
        auth.add_to_group(conn, pid, group_id(conn, org, slug))
    audit.record(
        conn,
        org,
        CLI,
        AuditEvent(
            "principal.created",
            "principal",
            str(pid),
            data={"handle": handle, "kind": kind, "roles": sorted(roles), "groups": sorted(groups)},
        ),
    )
    return pid


def group_id(conn: Conn, org: UUID, slug: str) -> UUID:
    row = conn.execute("SELECT id FROM access_group WHERE org_id = %s AND slug = %s", (org, slug)).fetchone()
    if row is None:
        raise AdminError(f"no access group {slug!r}")
    return UUID(str(row["id"]))


def add_group(conn: Conn, org: UUID, slug: str, name: str) -> UUID:
    if conn.execute("SELECT 1 FROM access_group WHERE org_id = %s AND slug = %s", (org, slug)).fetchone():
        raise AdminError(f"access group {slug!r} already exists")
    gid = auth.create_access_group(conn, org, slug, name)
    audit.record(
        conn, org, CLI, AuditEvent("access_group.created", "access_group", str(gid), data={"slug": slug})
    )
    return gid


def issue_token(
    conn: Conn,
    org: UUID,
    handle: str,
    name: str,
    *,
    roles: list[str] | None = None,
    groups: list[str] | None = None,
    expires_days: int | None = None,
) -> str:
    """An operator's token for a principal, optionally limited to some of its roles and groups."""
    pid = principal_id(conn, org, handle)
    if expires_days is not None and expires_days < 1:
        raise AdminError("--expires-days must be at least 1")
    group_ids = None if groups is None else [group_id(conn, org, g) for g in groups]
    expires_at = None
    if expires_days is not None:
        row = conn.execute("SELECT now() + %s * interval '1 day' AS at", (expires_days,)).fetchone()
        assert row is not None
        expires_at = row["at"]
    try:
        token = auth.create_token(conn, pid, name, expires_at, roles=roles, access_groups=group_ids)
    except ValueError as exc:
        raise AdminError(str(exc)) from exc
    audit.record(
        conn,
        org,
        CLI,
        AuditEvent(
            "api_token.created",
            "principal",
            str(pid),
            data={
                "name": name,
                "prefix": token[:11],
                "roles": roles,
                "access_groups": groups,
                "expires_at": expires_at.isoformat() if expires_at else None,
            },
        ),
    )
    return token


def list_tokens(conn: Conn, org: UUID, handle: str) -> list[str]:
    """One line per token: prefix, name, kind, scope, expiry and state. Never the token."""
    from openepi.infra import tokens

    lines = []
    for t in tokens.list_own(conn, principal_id(conn, org, handle)):
        state = "revoked" if t["revoked_at"] else "active"
        roles = ",".join(t["roles"]) if t["roles"] is not None else "all roles"
        groups = "all groups" if t["all_groups"] else ",".join(t["access_groups"]) or "no groups"
        expires = "expires " + (t["expires_at"].isoformat(timespec="minutes") if t["expires_at"] else "never")
        lines.append(f"{t['prefix']}…  {t['name']}  {t['kind']}  {roles}  {groups}  {expires}  {state}")
    return lines


def revoke_tokens(conn: Conn, org: UUID, handle: str) -> int:
    pid = principal_id(conn, org, handle)
    revoked = conn.execute(
        "UPDATE api_token SET revoked_at = now() WHERE principal_id = %s AND revoked_at IS NULL", (pid,)
    ).rowcount
    audit.record(
        conn, org, CLI, AuditEvent("api_token.revoked", "principal", str(pid), data={"count": revoked})
    )
    return revoked


def set_password(conn: Conn, org: UUID, handle: str, password: str) -> None:
    try:
        accounts.set_password(conn, principal_id(conn, org, handle), password, CLI)
    except accounts.PasswordRefusedError as exc:
        raise AdminError(str(exc)) from exc


def unlock(conn: Conn, org: UUID, handle: str) -> None:
    pid = principal_id(conn, org, handle)
    conn.execute(
        "UPDATE password_credential SET failed_attempts = 0, locked_until = NULL WHERE principal_id = %s",
        (pid,),
    )
    audit.record(conn, org, CLI, AuditEvent("account.unlocked", "principal", str(pid)))
