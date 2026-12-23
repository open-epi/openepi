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


# The review queue (E10.4): machine-derived records still waiting for a person, newest first.
# Only what the caller can see, and only what readers are shown elsewhere: statements and links
# from each version's latest run, statements whose quote was verified, and versions in effect now.

OPEN_STATES = ("unreviewed", "needs_policy_owner")

_LATEST_VERDICT = """LEFT JOIN LATERAL (
        SELECT rv.verdict FROM review rv
        WHERE rv.org_id = %(org)s AND rv.subject_kind = '{kind}' AND rv.subject_id = {subject}
          AND rv.verdict <> 'comment'
        ORDER BY rv.created_at DESC, rv.id DESC LIMIT 1) lr ON true"""

_QUEUE_SQL = {
    "statement": f"""
        SELECT st.id, st.kind AS detail, st.text, st.quote, st.version_id, st.char_start, st.char_end,
               d.title AS document_title, pr.heading AS provision_heading, NULL::uuid AS assessment_id,
               COALESCE(lr.verdict, 'unreviewed') AS review_state, st.created_at
        FROM statement st
        JOIN provision pr ON pr.id = st.provision_id
        JOIN document_version v ON v.id = st.version_id
        JOIN document d ON d.id = v.document_id
        JOIN source s ON s.id = d.source_id
        {_LATEST_VERDICT.format(kind="statement", subject="st.id")}
        WHERE {_VISIBLE} AND v.status = 'current' AND st.quote_verified
          AND st.run_id = (SELECT r.id FROM statement_run r WHERE r.version_id = st.version_id
                           ORDER BY (r.statements > 0) DESC, r.created_at DESC LIMIT 1)
          AND COALESCE(lr.verdict, 'unreviewed') = ANY(%(states)s)
        ORDER BY st.created_at DESC, st.id LIMIT %(limit)s""",  # noqa: S608 - fixed SQL fragments
    "finding": f"""
        SELECT f.id, f.applicability AS detail, f.text, f.quote, f.version_id, f.char_start, f.char_end,
               d.title AS document_title, pr.heading AS provision_heading, a.id AS assessment_id,
               COALESCE(lr.verdict, 'unreviewed') AS review_state, a.created_at
        FROM finding f
        JOIN assessment a ON a.id = f.assessment_id
        JOIN provision pr ON pr.id = f.provision_id
        JOIN document_version v ON v.id = f.version_id
        JOIN document d ON d.id = v.document_id
        {_LATEST_VERDICT.format(kind="finding", subject="f.id")}
        WHERE a.org_id = %(org)s AND (%(admin)s OR a.principal_id = %(me)s)
          AND COALESCE(lr.verdict, 'unreviewed') = ANY(%(states)s)
        ORDER BY a.created_at DESC, f.ordinal LIMIT %(limit)s""",  # noqa: S608 - fixed SQL fragments
}


def queue(
    conn: Conn, p: Principal, kind: str, states: Sequence[str] = OPEN_STATES, limit: int = 50
) -> list[dict[str, Any]]:
    """Records of one kind whose current review state is one of `states`, newest first."""
    limit = max(1, min(limit, MAX_LIMIT))
    if kind == "relationship":
        from openepi.infra.relationships import queue as links

        return links(conn, p, _LATEST_VERDICT.format(kind="relationship", subject="r.id"), states, limit)
    return conn.execute(_QUEUE_SQL[kind], _scope(p, me=p.id, states=list(states), limit=limit)).fetchall()
