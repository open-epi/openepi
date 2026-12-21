# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Statement extraction runs (worker) and statement reads (API).

A run sends a version's provisions to the configured model in batches, through the model
guardrails (`infra.model_calls`), checks every quote, and stores the statements with the run.
A run never changes an earlier run; readers get the latest run that produced statements.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

from openepi.core import statements as core
from openepi.core.prompts import Material
from openepi.infra.auth import Principal
from openepi.infra.db import Conn
from openepi.infra.documents import _VISIBLE, _scope
from openepi.infra.matching import link_statements
from openepi.infra.model_calls import Input, ModelCallFailed, ModelCallRefused, ModelGuard

EXTRACT_JOB = "statements.extract"


def load_provisions(conn: Conn, version_id: UUID) -> tuple[dict[str, Any] | None, list[core.ProvisionText]]:
    """The version (org, source, text) and the own text of each provision, in document order."""
    version = conn.execute(
        """SELECT v.id, v.org_id, d.source_id, v.canonical_text
           FROM document_version v JOIN document d ON d.id = v.document_id
           WHERE v.id = %s AND v.parse_status = 'parsed'""",
        (version_id,),
    ).fetchone()
    if version is None:
        return None, []
    rows = conn.execute(
        """SELECT p.id, p.ordinal, p.char_start,
                  coalesce((SELECT min(c.char_start) FROM provision c WHERE c.parent_id = p.id), p.char_end)
                      AS own_end
           FROM provision p WHERE p.version_id = %s ORDER BY p.ordinal""",
        (version_id,),
    ).fetchall()
    text = version["canonical_text"]
    provisions = [
        core.ProvisionText(
            id=str(r["id"]),
            ref=f"p{r['ordinal']}",
            char_start=r["char_start"],
            char_end=r["own_end"],
            text=text[r["char_start"] : r["own_end"]],
        )
        for r in rows
    ]
    return version, provisions


def extract_version(
    conn: Conn, guard: ModelGuard, version_id: UUID, *, actor_id: str, job_id: UUID | None = None
) -> dict[str, Any]:
    """Run statement extraction for one version and store the run. Returns its summary.

    A refusal by the guardrails (source rule, budget) stops the run: nothing more is sent. A
    batch whose answer is unusable is counted and skipped; the others still count.
    """
    version, provisions = load_provisions(conn, version_id)
    if version is None:
        return {"skipped": "version not found or not parsed"}
    groups = core.batches(provisions)
    found: list[tuple[core.CheckedStatement, UUID]] = []
    failed = dropped = 0
    status, detail = "complete", None
    for group in groups:
        try:
            result = guard.run(
                conn,
                org_id=version["org_id"],
                actor_id=actor_id,
                prompt=core.PROMPT,
                task=core.TASK,
                inputs=[Input(version["source_id"], Material("provision", p.ref, p.text)) for p in group],
                job_id=job_id,
            )
        except ModelCallRefused as exc:
            status, detail = "blocked", str(exc)
            break
        except ModelCallFailed as exc:
            failed += 1
            detail = str(exc)
            continue
        assert isinstance(result.value, core.Extraction)
        checked, lost = core.check(
            version["canonical_text"], {p.ref: p for p in group}, result.value.statements
        )
        dropped += lost
        found.extend((c, result.model_call_id) for c in checked)
    if status != "blocked" and failed:
        status = "failed" if failed == len(groups) else "partial"
    verified = sum(1 for c, _ in found if c.verified)
    with conn.transaction():
        run = conn.execute(
            """INSERT INTO statement_run (org_id, version_id, job_id, prompt, status, batches,
                                          failed_batches, statements, verified, dropped, detail)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            (version["org_id"], version_id, job_id, core.PROMPT.ref, status, len(groups), failed,
             len(found), verified, dropped, detail[:500] if detail else None),
        ).fetchone()  # fmt: skip
        assert run is not None
        for ordinal, (c, call_id) in enumerate(found):
            s = c.statement
            conn.execute(
                """INSERT INTO statement (org_id, run_id, version_id, provision_id, ordinal, kind, text,
                                          quote, quote_verified, char_start, char_end, modality_cue,
                                          subject, action, object, conditions, facets, model_call_id)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (
                    version["org_id"], run["id"], version_id, c.provision_id, ordinal, s.kind, s.text,
                    s.quote, c.verified, c.char_start, c.char_end, s.modality_cue, s.subject, s.action,
                    s.object, Jsonb(c.conditions), Jsonb(s.facets.model_dump()), call_id,
                ),
            )  # fmt: skip
        linked = link_statements(conn, version["org_id"], run["id"], version_id) if found else 0
    return {
        "run_id": str(run["id"]),
        "status": status,
        "batches": len(groups),
        "failed_batches": failed,
        "statements": len(found),
        "verified": verified,
        "dropped": dropped,
        "linked_to_previous": linked,
    }


_RUN_COLUMNS = """r.id, r.status, r.prompt, r.batches, r.failed_batches, r.statements, r.verified,
                  r.dropped, r.detail, r.created_at, r.job_id"""


def latest_run(conn: Conn, p: Principal, version_id: UUID) -> dict[str, Any] | None:
    """The newest run that stored statements; failing that, the newest run of any kind."""
    return conn.execute(
        f"""SELECT {_RUN_COLUMNS}
            FROM statement_run r
            JOIN document_version v ON v.id = r.version_id
            JOIN document d ON d.id = v.document_id
            JOIN source s ON s.id = d.source_id
            WHERE {_VISIBLE} AND r.version_id = %(version)s
            ORDER BY (r.statements > 0) DESC, r.created_at DESC
            LIMIT 1""",
        _scope(p, version=version_id),
    ).fetchone()


def list_statements(
    conn: Conn,
    p: Principal,
    run_id: UUID,
    *,
    include_unverified: bool = False,
    kind: str | None = None,
) -> list[dict[str, Any]]:
    return conn.execute(
        f"""SELECT st.id, st.kind, st.text, st.quote, st.quote_verified, st.char_start, st.char_end,
                   st.modality_cue, st.subject, st.action, st.object, st.conditions, st.facets,
                   st.origin, st.model_call_id, st.version_id, st.provision_id,
                   pr.path AS provision_path, pr.heading AS provision_heading
            FROM statement st
            JOIN provision pr ON pr.id = st.provision_id
            JOIN document_version v ON v.id = st.version_id
            JOIN document d ON d.id = v.document_id
            JOIN source s ON s.id = d.source_id
            WHERE {_VISIBLE} AND st.run_id = %(run)s
              AND (%(all)s OR st.quote_verified)
              AND (%(kind)s::text IS NULL OR st.kind = %(kind)s)
            ORDER BY st.ordinal""",
        _scope(p, run=run_id, all=include_unverified, kind=kind),
    ).fetchall()
