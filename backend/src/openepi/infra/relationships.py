# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Inferred relationships between provisions: inference runs (worker) and reads (API).

A run takes each provision of one version in turn, finds a few related provisions (those it
references, then search hits from other documents), and asks the model how they relate, through
the model guardrails. Candidates are chosen as the person who asked: only what they can see now.
Code keeps only links whose quotes are both found. A run never changes an earlier run; readers see
the links of each version's latest run that stored any, and only links whose two ends they can see.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from openepi.core import relationships as core
from openepi.core.prompts import Material
from openepi.infra import references as refs
from openepi.infra import search as engine
from openepi.infra.assessments import keyword_query
from openepi.infra.auth import Principal, load_principal
from openepi.infra.db import Conn, set_access_context
from openepi.infra.documents import _VISIBLE, _scope
from openepi.infra.model_calls import Input, ModelCallFailed, ModelCallRefused, ModelGuard
from openepi.infra.statements import load_provisions

INFER_JOB = "relationships.infer"
SEARCH_HITS = 8  # search results looked at per focus provision, before dropping its own version


def infer_version(
    conn: Conn, guard: ModelGuard, version_id: UUID, principal_id: UUID, *, job_id: UUID | None = None
) -> dict[str, Any]:
    """Infer links from each provision of a version and store the run. Returns its summary.

    A refusal by the guardrails stops the run; a call whose answer is unusable is counted and
    skipped. Provisions with no candidates cost no call.
    """
    p = load_principal(conn, principal_id)
    if p is None:
        return {"skipped": "the person who asked is disabled"}
    version, provisions = load_provisions(conn, version_id)
    if version is None:
        return {"skipped": "version not found or not parsed"}
    focus_list = [f for f in provisions if len(f.text.strip()) >= core.MIN_FOCUS_CHARS][: core.MAX_FOCUS]
    with conn.transaction():
        set_access_context(conn, p.org_id, p.is_admin, p.access_groups, p.id)
        cited = referenced(conn, p, version_id)
    found: list[tuple[core.Span, core.CheckedLink, UUID]] = []
    calls = failed = dropped = 0
    status, detail = "complete", None
    for f in focus_list:
        focus = core.Span(f.id, str(version_id), "focus", version["canonical_text"], f.char_start, f.char_end)
        with conn.transaction():
            set_access_context(conn, p.org_id, p.is_admin, p.access_groups, p.id)
            cands = candidates(conn, p, version_id, f.id, f.text, cited.get(f.id, []))
        if not cands:
            continue
        calls += 1
        try:
            result = guard.run(
                conn,
                org_id=version["org_id"],
                actor_id=f"principal:{p.id}",
                prompt=core.PROMPT,
                task=core.TASK,
                inputs=[Input(version["source_id"], Material("focus", "focus", f.text))]
                + [
                    Input(c["source_id"], Material("candidate", c["span"].ref, c["span"].text)) for c in cands
                ],
                job_id=job_id,
            )
        except ModelCallRefused as exc:
            status, detail = "blocked", str(exc)
            break
        except ModelCallFailed as exc:
            failed += 1
            detail = str(exc)
            continue
        assert isinstance(result.value, core.Inference)
        kept, lost = core.check(focus, {c["span"].ref: c["span"] for c in cands}, result.value.links)
        dropped += lost
        found.extend((focus, link, result.model_call_id) for link in kept)
    if status != "blocked" and failed:
        status = "failed" if failed == calls else "partial"
    with conn.transaction():
        run = conn.execute(
            """INSERT INTO relationship_run (org_id, version_id, job_id, prompt, status, calls,
                                             failed_calls, links, dropped, detail)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            (version["org_id"], version_id, job_id, core.PROMPT.ref, status, calls, failed, len(found),
             dropped, detail[:500] if detail else None),
        ).fetchone()  # fmt: skip
        assert run is not None
        for focus, link, call_id in found:
            conn.execute(
                """INSERT INTO relationship (org_id, run_id, type, from_provision_id, from_version_id,
                                             from_quote, from_start, from_end, to_provision_id,
                                             to_version_id, to_quote, to_start, to_end, rationale,
                                             model_call_id)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (version["org_id"], run["id"], link.type, focus.provision_id, version_id, link.from_quote,
                 *link.from_span, link.to.provision_id, link.to.version_id, link.to_quote, *link.to_span,
                 link.rationale, call_id),
            )  # fmt: skip
    return {
        "run_id": str(run["id"]),
        "status": status,
        "calls": calls,
        "failed_calls": failed,
        "links": len(found),
        "dropped": dropped,
    }


def referenced(conn: Conn, p: Principal, version_id: UUID) -> dict[str, list[str]]:
    """For each provision of the version, the provisions it references that resolve."""
    out: dict[str, list[str]] = {}
    for m in refs.list_references(conn, p, refs.ReferenceQuery(version_id=version_id, limit=refs.MAX_LIMIT)):
        target = m.get("target_provision_id")
        if m["status"] == "resolved" and target:
            out.setdefault(str(m["provision_id"]), []).append(str(target))
    return out


def candidates(
    conn: Conn, p: Principal, version_id: UUID, provision_id: str, text: str, referenced: list[str]
) -> list[dict[str, Any]]:
    """Up to MAX_CANDIDATES provisions the caller can see: referenced ones first, then search hits
    from other versions. Each comes with its own text as a Span."""
    chosen = [r for r in dict.fromkeys(referenced) if r != provision_id]
    query = keyword_query(text)
    if query and len(chosen) < core.MAX_CANDIDATES:
        hits = engine.search(conn, p, engine.SearchQuery(q=query, limit=SEARCH_HITS))
        for h in hits:
            if str(h["version_id"]) != str(version_id) and str(h["provision_id"]) not in chosen:
                chosen.append(str(h["provision_id"]))
    chosen = chosen[: core.MAX_CANDIDATES]
    if not chosen:
        return []
    rows = conn.execute(
        f"""SELECT pr.id, pr.version_id, pr.char_start, d.source_id, v.canonical_text,
                   coalesce((SELECT min(c.char_start) FROM provision c WHERE c.parent_id = pr.id),
                            pr.char_end) AS own_end
            FROM provision pr JOIN document_version v ON v.id = pr.version_id
            JOIN document d ON d.id = v.document_id JOIN source s ON s.id = d.source_id
            WHERE {_VISIBLE} AND pr.id = ANY(%(ids)s::uuid[])""",  # noqa: S608 - fixed SQL fragment
        _scope(p, ids=chosen),
    ).fetchall()
    by_id = {str(r["id"]): r for r in rows}
    out: list[dict[str, Any]] = []
    for pid in chosen:
        r = by_id.get(pid)
        if r is None:
            continue
        end = min(r["own_end"], r["char_start"] + core.MAX_CANDIDATE_CHARS)
        if len(r["canonical_text"][r["char_start"] : end].strip()) < core.MIN_FOCUS_CHARS:
            continue
        span = core.Span(
            pid, str(r["version_id"]), f"c{len(out) + 1}", r["canonical_text"], r["char_start"], end
        )
        out.append({"span": span, "source_id": r["source_id"]})
    return out


_LINK_COLUMNS = """r.id, r.type, r.origin, r.rationale, r.model_call_id, r.created_at, r.run_id,
    r.from_provision_id, r.from_version_id, r.from_quote, r.from_start, r.from_end,
    fp.path AS from_path, fp.heading AS from_heading, fd.id AS from_document_id, fd.title AS from_document,
    r.to_provision_id, r.to_version_id, r.to_quote, r.to_start, r.to_end,
    tp.path AS to_path, tp.heading AS to_heading, td.id AS to_document_id, td.title AS to_document"""

# Both ends must be visible to the caller (app check; row-level security checks it again).
_BOTH_VISIBLE = """
    JOIN provision fp ON fp.id = r.from_provision_id
    JOIN document_version fv ON fv.id = r.from_version_id JOIN document fd ON fd.id = fv.document_id
    JOIN source fs ON fs.id = fd.source_id
    JOIN provision tp ON tp.id = r.to_provision_id
    JOIN document_version tv ON tv.id = r.to_version_id JOIN document td ON td.id = tv.document_id
    JOIN source ts ON ts.id = td.source_id
    WHERE {vis_from} AND {vis_to}
      -- only the latest run of the version the link comes from that stored any links
      AND r.run_id = (SELECT rr.id FROM relationship_run rr WHERE rr.version_id = r.from_version_id
                      ORDER BY (rr.links > 0) DESC, rr.created_at DESC LIMIT 1)"""


def _visible_as(alias: str) -> str:
    """The shared visibility check, for a source joined under another alias."""
    out = _VISIBLE.replace("s.org_id", f"{alias}.org_id").replace("= s.id", f"= {alias}.id")
    assert "s.org_id" not in out.replace(f"{alias}.org_id", "") and "= s.id" not in out
    return out


def _both_visible() -> str:
    return _BOTH_VISIBLE.format(vis_from=_visible_as("fs"), vis_to=_visible_as("ts"))


def links_for_version(
    conn: Conn, p: Principal, version_id: UUID, kind: str | None = None
) -> list[dict[str, Any]]:
    """Links from or to the provisions of a version, that the caller can see both ends of."""
    return conn.execute(
        f"""SELECT {_LINK_COLUMNS} FROM relationship r {_both_visible()}
              AND (r.from_version_id = %(version)s OR r.to_version_id = %(version)s)
              AND (%(kind)s::text IS NULL OR r.type = %(kind)s)
            ORDER BY fp.ordinal, r.type, tp.ordinal""",  # noqa: S608 - fixed SQL fragments
        _scope(p, version=version_id, kind=kind),
    ).fetchall()


def get_link(conn: Conn, p: Principal, link_id: UUID) -> dict[str, Any] | None:
    return conn.execute(
        f"SELECT {_LINK_COLUMNS} FROM relationship r {_both_visible()} AND r.id = %(id)s",  # noqa: S608
        _scope(p, id=link_id),
    ).fetchone()


def latest_run(conn: Conn, p: Principal, version_id: UUID) -> dict[str, Any] | None:
    return conn.execute(
        f"""SELECT r.id, r.status, r.prompt, r.calls, r.failed_calls, r.links, r.dropped, r.detail,
                   r.created_at, r.job_id
            FROM relationship_run r
            JOIN document_version v ON v.id = r.version_id
            JOIN document d ON d.id = v.document_id
            JOIN source s ON s.id = d.source_id
            WHERE {_VISIBLE} AND r.version_id = %(version)s
            ORDER BY (r.links > 0) DESC, r.created_at DESC
            LIMIT 1""",  # noqa: S608 - fixed SQL fragment
        _scope(p, version=version_id),
    ).fetchone()


def queue(
    conn: Conn, p: Principal, latest_verdict: str, states: Sequence[str], limit: int
) -> list[dict[str, Any]]:
    """Links for the review queue (see reviews.queue): both ends visible, the `from` version in
    effect now, the latest verdict (a fixed SQL fragment from reviews) in `states`."""
    return conn.execute(
        f"""SELECT r.id, r.type AS detail, r.rationale AS text, r.from_quote AS quote,
                   r.from_version_id AS version_id, r.from_start AS char_start, r.from_end AS char_end,
                   fd.title AS document_title, fp.heading AS provision_heading,
                   NULL::uuid AS assessment_id, COALESCE(lr.verdict, 'unreviewed') AS review_state,
                   r.created_at, td.title AS to_document, tp.heading AS to_heading, r.to_quote
            FROM relationship r
            {_both_visible().replace("WHERE", latest_verdict + " WHERE", 1)}
              AND fv.status = 'current' AND COALESCE(lr.verdict, 'unreviewed') = ANY(%(states)s)
            ORDER BY r.created_at DESC, r.id LIMIT %(limit)s""",  # noqa: S608 - fixed SQL fragments
        _scope(p, states=list(states), limit=limit),
    ).fetchall()
