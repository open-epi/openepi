# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Local sign-in accounts: Argon2id password hashes, sign-in, lockout and sign-out.

A sign-in returns an ordinary API token that expires (a "session" token). Every refusal gives the
caller the same answer, so it cannot tell an unknown handle from a wrong password or a locked
account; the audit log records which it was.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from openepi.core import accounts as rules
from openepi.core.provenance import ActorType
from openepi.infra import audit, auth
from openepi.infra.audit import Actor, AuditEvent
from openepi.infra.db import Conn

# argon2-cffi's defaults follow RFC 9106's second recommended profile (Argon2id, 64 MiB, t=3, p=4).
_hasher = PasswordHasher()
# Verified when the handle is unknown or locked, so those refusals take as long as a wrong password.
_DUMMY_HASH = _hasher.hash("openepi-not-a-password")

SESSION_TOKEN_NAME = "sign-in"  # noqa: S105 - a label, not a secret


class PasswordRefusedError(ValueError):
    """A new password does not meet the rules; the message says why and is safe to show."""


class SignInRefusedError(Exception):
    """The sign-in failed. ``reason`` is for the audit log only, never for the caller."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Session:
    token: str
    expires_at: datetime
    principal_id: UUID


def _now(conn: Conn) -> datetime:
    row = conn.execute("SELECT now() AS now").fetchone()
    assert row is not None
    value: datetime = row["now"]
    return value


def set_password(conn: Conn, principal_id: UUID, password: str, actor: Actor) -> None:
    """Set or replace a person's password, clear any lock, and end their sign-in sessions."""
    row = conn.execute("SELECT org_id, handle, kind FROM principal WHERE id = %s", (principal_id,)).fetchone()
    if row is None:
        raise PasswordRefusedError("no such principal")
    if row["kind"] != "user":
        raise PasswordRefusedError("service identities sign in with API tokens, not passwords")
    problem = rules.password_problem(password, row["handle"])
    if problem:
        raise PasswordRefusedError(problem)
    conn.execute(
        """INSERT INTO password_credential (principal_id, hash) VALUES (%s, %s)
           ON CONFLICT (principal_id) DO UPDATE
           SET hash = EXCLUDED.hash, set_at = now(), failed_attempts = 0, locked_until = NULL""",
        (principal_id, _hasher.hash(password)),
    )
    ended = _end_sessions(conn, principal_id)
    audit.record(
        conn,
        row["org_id"],
        actor,
        AuditEvent("account.password_set", "principal", str(principal_id), data={"sessions_ended": ended}),
    )


def sign_in(conn: Conn, org_slug: str, handle: str, password: str, session_hours: int) -> Session:
    """Check a password and return a new session token, or raise SignInRefusedError.

    Failures are written in the same transaction; the caller must commit it even on refusal.
    """
    if len(password) > rules.MAX_PASSWORD_CHARS:
        password = password[: rules.MAX_PASSWORD_CHARS + 1]  # still wrong; bounds the hashing work
    row = conn.execute(
        """SELECT p.id, p.org_id, p.kind, p.disabled, c.hash, c.failed_attempts, c.locked_until
           FROM principal p
           JOIN organization o ON o.id = p.org_id
           LEFT JOIN password_credential c ON c.principal_id = p.id
           WHERE o.slug = %s AND p.handle = %s
           FOR UPDATE OF p""",
        (org_slug, handle),
    ).fetchone()
    now = _now(conn)
    if row is None or row["hash"] is None or row["kind"] != "user":
        _verify(_DUMMY_HASH, password)
        if row is not None:
            _refused(conn, row, "no_password" if row["kind"] == "user" else "service_identity")
        raise SignInRefusedError("unknown_account" if row is None else "no_password")
    if rules.is_locked(row["locked_until"], now):
        _verify(_DUMMY_HASH, password)
        _refused(conn, row, "locked")
        raise SignInRefusedError("locked")
    if not _verify(row["hash"], password):
        failed, locked_until = rules.after_failure(row["failed_attempts"], now)
        conn.execute(
            "UPDATE password_credential SET failed_attempts = %s, locked_until = %s WHERE principal_id = %s",
            (failed, locked_until, row["id"]),
        )
        _refused(conn, row, "wrong_password", locked_until=locked_until)
        raise SignInRefusedError("wrong_password")
    if row["disabled"]:
        _refused(conn, row, "disabled")
        raise SignInRefusedError("disabled")

    updates = "failed_attempts = 0, locked_until = NULL"
    params: tuple[Any, ...] = (row["id"],)
    if _hasher.check_needs_rehash(row["hash"]):
        updates += ", hash = %s"
        params = (_hasher.hash(password), row["id"])
    conn.execute(f"UPDATE password_credential SET {updates} WHERE principal_id = %s", params)  # noqa: S608
    expires_at = now + timedelta(hours=session_hours)
    token = auth.create_token(conn, row["id"], SESSION_TOKEN_NAME, expires_at, kind="session")
    audit.record(
        conn,
        row["org_id"],
        Actor(ActorType.USER, str(row["id"])),
        AuditEvent(
            "account.signed_in", "principal", str(row["id"]), data={"expires_at": expires_at.isoformat()}
        ),
    )
    return Session(token=token, expires_at=expires_at, principal_id=row["id"])


def sign_out(conn: Conn, principal: auth.Principal) -> bool:
    """Revoke the token this request came with, if it came from a sign-in."""
    if principal.token_id is None:
        return False
    ended = conn.execute(
        """UPDATE api_token SET revoked_at = now()
           WHERE id = %s AND kind = 'session' AND revoked_at IS NULL""",
        (principal.token_id,),
    ).rowcount
    if ended:
        audit.record(
            conn,
            principal.org_id,
            Actor(ActorType.USER, str(principal.id)),
            AuditEvent("account.signed_out", "principal", str(principal.id)),
        )
    return bool(ended)


def change_password(conn: Conn, principal: auth.Principal, current: str, new: str) -> None:
    """A person changes their own password. The current one must be right; sessions end.

    A wrong current password counts towards the lockout, so a stolen session token cannot be used
    to guess the password.
    """
    row = conn.execute(
        """SELECT principal_id AS id, %s::uuid AS org_id, hash, failed_attempts, locked_until
           FROM password_credential WHERE principal_id = %s FOR UPDATE""",
        (principal.org_id, principal.id),
    ).fetchone()
    if row is None:
        raise PasswordRefusedError("this account has no password")
    now = _now(conn)
    if rules.is_locked(row["locked_until"], now):
        _verify(_DUMMY_HASH, current[: rules.MAX_PASSWORD_CHARS + 1])
        _refused(conn, row, "locked", action="account.password_change_refused")
        raise SignInRefusedError("locked")
    if len(current) > rules.MAX_PASSWORD_CHARS or not _verify(row["hash"], current):
        failed, locked_until = rules.after_failure(row["failed_attempts"], now)
        conn.execute(
            "UPDATE password_credential SET failed_attempts = %s, locked_until = %s WHERE principal_id = %s",
            (failed, locked_until, principal.id),
        )
        _refused(conn, row, "wrong_password", locked_until, action="account.password_change_refused")
        raise SignInRefusedError("wrong_password")
    set_password(conn, principal.id, new, Actor(ActorType.USER, str(principal.id)))


def _verify(hashed: str, password: str) -> bool:
    try:
        return _hasher.verify(hashed, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def _end_sessions(conn: Conn, principal_id: UUID) -> int:
    return conn.execute(
        """UPDATE api_token SET revoked_at = now()
           WHERE principal_id = %s AND kind = 'session' AND revoked_at IS NULL""",
        (principal_id,),
    ).rowcount


def _refused(
    conn: Conn,
    row: dict[str, Any],
    reason: str,
    locked_until: datetime | None = None,
    action: str = "account.sign_in_refused",
) -> None:
    data: dict[str, Any] = {"reason": reason}
    if locked_until is not None:
        data["locked_until"] = locked_until.isoformat()
    audit.record(
        conn,
        row["org_id"],
        audit.SYSTEM,
        AuditEvent(action, "principal", str(row["id"]), data=data),
    )
