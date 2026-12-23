# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Human review of statements and assessment findings (E8.1 to E8.3).

Reviews are append-only rows; nothing reviewed is ever changed. A reviewer must be able to see
the record. Verdicts need the reviewer, policy owner or admin role; anyone who can see a record
may comment. A review with decision authority, the only path to an organizational decision,
needs the policy-owner role and is accepted on statements only (a finding is an interpretation
of one person's situation). Refused attempts are audited.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from openepi.core import review as core
from openepi.core.provenance import ActorType, Origin
from openepi.infra import audit
from openepi.infra.audit import Actor, AuditEvent
from openepi.infra.auth import Principal
from openepi.infra.db import Conn
from openepi.infra.documents import _VISIBLE, _scope

MAX_LIMIT = 200


# Why a review was refused: fixed texts, so nothing else can reach a response.
REFUSALS = {
    "verdict_role": "a verdict needs the reviewer, policy_owner or admin role",
    "decision_role": "decision authority needs the policy_owner role",
    "decision_kind": "decision authority applies to statements only",
}


class ReviewRefusedError(PermissionError):
    def __init__(self, code: str) -> None:
        super().__init__(REFUSALS[code])
        self.code = code


def _who(p: Principal) -> str:
    return f"{p.kind}:{p.handle}"


def can_see(conn: Conn, p: Principal, kind: str, subject_id: UUID) -> bool:
    if kind == "statement":
        row = conn.execute(
            f"""SELECT 1 FROM statement st JOIN document_version v ON v.id = st.version_id
                JOIN document d ON d.id = v.document_id JOIN source s ON s.id = d.source_id
                WHERE {_VISIBLE} AND st.id = %(id)s""",  # noqa: S608 - fixed SQL fragment
            _scope(p, id=subject_id),
        ).fetchone()
    elif kind == "relationship":
        from openepi.infra.relationships import get_link

        row = get_link(conn, p, subject_id)
    else:
        row = conn.execute(
            """SELECT 1 FROM finding f JOIN assessment a ON a.id = f.assessment_id
               WHERE f.id = %s AND a.org_id = %s AND (%s OR a.principal_id = %s)""",
            (subject_id, p.org_id, p.is_admin, p.id),
        ).fetchone()
    return row is not None


def record(
    conn: Conn,
    p: Principal,
    kind: str,
    subject_id: UUID,
    verdict: str,
    *,
    comment: str | None = None,
    amended_text: str | None = None,
    decision_authority: bool = False,
) -> dict[str, Any]:
    """Store a review. Raises LookupError if the caller cannot see the record, and
    ReviewRefusedError (after auditing the attempt) if their roles do not allow it."""
    if not can_see(conn, p, kind, subject_id):
        raise LookupError(f"{kind} not found")
    code = None
    if verdict != "comment" and not any(p.has_role(r) for r in core.REVIEWER_ROLES):
        code = "verdict_role"
    elif decision_authority and core.DECISION_ROLE not in p.roles:
        code = "decision_role"
    elif decision_authority and kind != "statement":
        code = "decision_kind"
    if code:
        audit.record(
            conn, p.org_id, Actor(ActorType.USER, _who(p)),
            AuditEvent("review.refused", kind, str(subject_id),
                       data={"verdict": verdict, "decision_authority": decision_authority,
                             "reason": REFUSALS[code]}),
        )  # fmt: skip
        raise ReviewRefusedError(code)
    row = conn.execute(
        """INSERT INTO review (org_id, subject_kind, subject_id, reviewer_id, reviewer, verdict, comment,
                               amended_text, decision_authority)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
           RETURNING id, subject_kind, subject_id, reviewer_id, reviewer, verdict, comment, amended_text,
                     decision_authority, created_at""",
        (p.org_id, kind, subject_id, p.id, _who(p), verdict, comment or None, amended_text or None,
         decision_authority),
    ).fetchone()  # fmt: skip
    assert row is not None
    audit.record(
        conn, p.org_id, Actor(ActorType.USER, _who(p)),
        AuditEvent("review.recorded", kind, str(subject_id),
                   origin=Origin.HUMAN_DECISION if decision_authority else Origin.HUMAN_REVIEWED,
                   data={"review_id": str(row["id"]), "verdict": verdict,
                         "decision_authority": decision_authority}),
    )  # fmt: skip
    return dict(row)


def history(conn: Conn, p: Principal, kind: str, subject_id: UUID) -> list[dict[str, Any]] | None:
    """Every review of a record, oldest first; None if the caller cannot see the record."""
    if not can_see(conn, p, kind, subject_id):
        return None
    return conn.execute(
        """SELECT id, subject_kind, subject_id, reviewer_id, reviewer, verdict, comment, amended_text,
                  decision_authority, created_at
           FROM review WHERE org_id = %s AND subject_kind = %s AND subject_id = %s
           ORDER BY created_at, id""",
        (p.org_id, kind, subject_id),
    ).fetchall()


def by_reviewer(conn: Conn, p: Principal, reviewer_id: UUID, limit: int = 50) -> list[dict[str, Any]]:
    """Reviews by one person, newest first, limited to records the caller can see."""
    rows = conn.execute(
        """SELECT id, subject_kind, subject_id, reviewer_id, reviewer, verdict, comment, amended_text,
                  decision_authority, created_at
           FROM review WHERE org_id = %s AND reviewer_id = %s
           ORDER BY created_at DESC, id LIMIT %s""",
        (p.org_id, reviewer_id, max(1, min(limit, MAX_LIMIT)) * 4),
    ).fetchall()
    return [r for r in rows if can_see(conn, p, r["subject_kind"], r["subject_id"])][:limit]


def states(conn: Conn, org_id: UUID, kind: str, ids: Sequence[UUID]) -> dict[UUID, dict[str, Any]]:
    """Current review state and authority for each record (call only with ids the caller sees)."""
    rows = conn.execute(
        """SELECT subject_id, verdict, decision_authority, reviewer, created_at FROM review
           WHERE org_id = %s AND subject_kind = %s AND subject_id = ANY(%s)
           ORDER BY created_at, id""",
        (org_id, kind, list(ids)),
    ).fetchall()
    grouped: dict[UUID, list[dict[str, Any]]] = {}
    for r in rows:
        grouped.setdefault(r["subject_id"], []).append(r)
    out = {}
    for subject in ids:
        latest = core.current(grouped.get(subject, []))
        out[subject] = {
            "review_state": core.state_of(latest),
            "authority": core.authority_of(latest),
            "review_count": len(grouped.get(subject, [])),
        }
    return out
