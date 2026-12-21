# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""A version compared with the previous version of its document (E4.5).

Provisions are compared when asked (cheap, and always current). Statement links are stored
when an extraction run is saved, because they belong to that run.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from openepi.core import matching as core
from openepi.infra.auth import Principal
from openepi.infra.db import Conn
from openepi.infra.documents import get_version


def previous_version(conn: Conn, version_id: UUID) -> UUID | None:
    """The parsed version of the same document just before this one, if any."""
    row = conn.execute(
        """SELECT p.id FROM document_version v
           JOIN document_version p ON p.document_id = v.document_id AND p.seq < v.seq
           WHERE v.id = %s AND p.parse_status = 'parsed'
           ORDER BY p.seq DESC LIMIT 1""",
        (version_id,),
    ).fetchone()
    return row["id"] if row else None


def _provisions(conn: Conn, version_id: UUID) -> list[dict[str, Any]]:
    return conn.execute(
        """SELECT p.id, p.path, p.label, p.heading, p.char_start,
                  substr(v.canonical_text, p.char_start + 1,
                         coalesce((SELECT min(c.char_start) FROM provision c WHERE c.parent_id = p.id),
                                  p.char_end) - p.char_start) AS text
           FROM provision p JOIN document_version v ON v.id = p.version_id
           WHERE p.version_id = %s ORDER BY p.ordinal""",
        (version_id,),
    ).fetchall()


def match_provisions(
    conn: Conn, version_id: UUID, previous_id: UUID
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[core.Match]]:
    new = _provisions(conn, version_id)
    old = _provisions(conn, previous_id)

    def items(rows: list[dict[str, Any]]) -> list[core.Item]:
        return [core.Item(str(r["id"]), r["text"], core.place_of_heading(r["heading"])) for r in rows]

    matches, _ = core.match(items(new), items(old))
    return new, old, matches


def _latest_run(conn: Conn, version_id: UUID) -> UUID | None:
    row = conn.execute(
        """SELECT id FROM statement_run WHERE version_id = %s AND statements > 0
           ORDER BY created_at DESC LIMIT 1""",
        (version_id,),
    ).fetchone()
    return row["id"] if row else None


def link_statements(conn: Conn, org_id: UUID, run_id: UUID, version_id: UUID) -> int:
    """Link the run's statements to those of the previous version's latest run. Returns the count."""
    previous_id = previous_version(conn, version_id)
    previous_run = _latest_run(conn, previous_id) if previous_id else None
    if previous_id is None or previous_run is None:
        return 0
    _, _, provision_matches = match_provisions(conn, version_id, previous_id)
    paired = {m.id: m.previous_id for m in provision_matches if m.previous_id}

    def statements(run: UUID) -> list[dict[str, Any]]:
        return conn.execute(
            "SELECT id, provision_id, quote FROM statement WHERE run_id = %s ORDER BY ordinal", (run,)
        ).fetchall()

    new = [
        core.Item(str(s["id"]), s["quote"], paired.get(str(s["provision_id"])) or f"new:{s['provision_id']}")
        for s in statements(run_id)
    ]
    old = [core.Item(str(s["id"]), s["quote"], str(s["provision_id"])) for s in statements(previous_run)]
    matches, _ = core.match(new, old)
    linked = 0
    for m in matches:
        if m.previous_id is None:
            continue
        conn.execute(
            """INSERT INTO statement_link (org_id, run_id, version_id, statement_id, previous_statement_id,
                                           type, similarity, rule)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
            (org_id, run_id, version_id, m.id, m.previous_id, m.status, m.similarity, core.RULE),
        )
        linked += 1
    return linked


def compare(conn: Conn, p: Principal, version_id: UUID) -> dict[str, Any] | None:
    """What changed since the previous version, or None if the caller cannot see the version."""
    if get_version(conn, p, version_id) is None:
        return None
    previous_id = previous_version(conn, version_id)
    out: dict[str, Any] = {
        "version_id": version_id,
        "previous_version_id": previous_id,
        "rule": core.RULE,
        "provisions": [],
        "removed_provisions": [],
        "statements": [],
        "removed_statements": [],
    }
    if previous_id is None:
        return out
    new, old, matches = match_provisions(conn, version_id, previous_id)
    by_id = {str(r["id"]): r for r in new} | {str(r["id"]): r for r in old}
    used = {m.previous_id for m in matches if m.previous_id}
    for m in matches:
        row, prev = by_id[m.id], by_id.get(m.previous_id or "")
        out["provisions"].append({
            "provision_id": row["id"], "path": row["path"], "heading": row["heading"], "status": m.status,
            "previous_provision_id": prev["id"] if prev else None,
            "previous_path": prev["path"] if prev else None, "similarity": m.similarity,
        })  # fmt: skip
    out["removed_provisions"] = [
        {"provision_id": r["id"], "path": r["path"], "heading": r["heading"]}
        for r in old
        if str(r["id"]) not in used
    ]
    run_id = _latest_run(conn, version_id)
    if run_id is None:
        return out
    rows = conn.execute(
        """SELECT s.id AS statement_id, s.kind, s.quote, l.type, l.similarity, l.previous_statement_id
           FROM statement s LEFT JOIN statement_link l ON l.statement_id = s.id
           WHERE s.run_id = %s ORDER BY s.ordinal""",
        (run_id,),
    ).fetchall()
    out["statements"] = [r | {"status": r.pop("type") or "added"} for r in rows]
    link_run = conn.execute(
        """SELECT DISTINCT p.run_id FROM statement_link l JOIN statement p ON p.id = l.previous_statement_id
           WHERE l.run_id = %s""",
        (run_id,),
    ).fetchone()
    previous_run = link_run["run_id"] if link_run else _latest_run(conn, previous_id)
    if previous_run is not None:
        out["removed_statements"] = conn.execute(
            """SELECT s.id AS statement_id, s.kind, s.quote FROM statement s
               WHERE s.run_id = %s AND NOT EXISTS (
                   SELECT 1 FROM statement_link l WHERE l.previous_statement_id = s.id AND l.run_id = %s)
               ORDER BY s.ordinal""",
            (previous_run, run_id),
        ).fetchall()
    return out
