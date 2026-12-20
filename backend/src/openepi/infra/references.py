# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-references: storing the mentions found in a version, and resolving them on read.

A mention is resolved against what the reader may see, as of a date:

* to the same version, when it names no other instrument (or names its own document);
* otherwise to the visible document whose title matches (exactly, or one title ending with
  the other, e.g. "Treasury Board Policy on X" and "Policy on X"), then to that document's
  version in effect, then to the provision with the cited label.

A target the reader cannot see is reported exactly like a target that does not exist, so
references never reveal documents in sources outside the reader's access groups.

Statuses: `resolved`; `unresolved_document` (no visible document has that title: broken, or
outside the corpus); `ambiguous` (several do); `unresolved_section` (the label is not in the
target version); `target_not_in_effect` (the document exists but no version is in effect);
`superseded_target` (an in-effect document says it replaces the target).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any
from uuid import UUID

from openepi.core.documents import ProvisionSpec
from openepi.core.references import EXTRACTOR, extract, innermost
from openepi.infra.auth import Principal
from openepi.infra.db import Conn
from openepi.infra.documents import _VISIBLE, _scope
from openepi.infra.search import _IN_EFFECT

PROBLEMS = (
    "unresolved_document",
    "ambiguous",
    "unresolved_section",
    "target_not_in_effect",
    "superseded_target",
)
MAX_LIMIT = 500


def save_mentions(
    conn: Conn,
    org_id: UUID,
    version_id: UUID,
    text: str,
    specs: Sequence[ProvisionSpec],
    ids: dict[int, UUID],
) -> int:
    """Extract and store the mentions of one parsed version (replacing any earlier extraction)."""
    spans = [(s.char_start, s.char_end) for s in specs]
    rows = []
    for m in extract(text):
        index = innermost(spans, m.start)
        if index is None:
            continue
        rows.append(
            (org_id, version_id, ids[specs[index].ordinal], m.kind, m.start, m.end, m.mention,
             m.target_title, m.target_label, EXTRACTOR)
        )  # fmt: skip
    conn.execute("DELETE FROM text_reference WHERE version_id = %s", (version_id,))
    with conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO text_reference (org_id, version_id, provision_id, kind, char_start, char_end,
                                           mention, target_title, target_label, extractor)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            rows,
        )
    conn.execute(
        """INSERT INTO reference_extraction (version_id, org_id, extractor, mentions) VALUES (%s, %s, %s, %s)
           ON CONFLICT (version_id) DO UPDATE
           SET extractor = EXCLUDED.extractor, mentions = EXCLUDED.mentions, created_at = now()""",
        (version_id, org_id, EXTRACTOR, len(rows)),
    )
    return len(rows)


def extract_version(conn: Conn, version_id: UUID) -> int:
    """(Re-)extract the mentions of an already parsed version, e.g. after an extractor change."""
    version = conn.execute(
        "SELECT org_id, canonical_text FROM document_version WHERE id = %s AND parse_status = 'parsed'",
        (version_id,),
    ).fetchone()
    if version is None:
        return 0
    provisions = conn.execute(
        "SELECT id, ordinal, char_start, char_end FROM provision WHERE version_id = %s ORDER BY ordinal",
        (version_id,),
    ).fetchall()
    specs = [
        ProvisionSpec(r["ordinal"], "0", "", None, 0, r["char_start"], r["char_end"], None, None)
        for r in provisions
    ]
    ids = {r["ordinal"]: r["id"] for r in provisions}
    return save_mentions(conn, version["org_id"], version_id, version["canonical_text"], specs, ids)


def versions_needing_extraction(conn: Conn) -> list[UUID]:
    rows = conn.execute(
        """SELECT v.id FROM document_version v
           LEFT JOIN reference_extraction x ON x.version_id = v.id
           WHERE v.parse_status = 'parsed' AND (x.version_id IS NULL OR x.extractor <> %s)
           ORDER BY v.created_at""",
        (EXTRACTOR,),
    ).fetchall()
    return [r["id"] for r in rows]


@dataclass(frozen=True)
class ReferenceQuery:
    as_of: date | None = None  # date for choosing citing and target versions; None: current
    version_id: UUID | None = None  # only mentions in this version (whatever its status)
    source_id: UUID | None = None  # only mentions in documents of this source
    document_id: UUID | None = None  # only mentions in this document's in-effect version
    target_document_id: UUID | None = None  # only mentions that resolve to this document
    problems_only: bool = False
    limit: int = 200
    offset: int = 0


def _in_effect(alias: str) -> str:
    return _IN_EFFECT.replace("v.", f"{alias}.").replace("%(all_versions)s", "false")


# Title comparison: exact key first; otherwise one key ending with the other at a word boundary.
_TITLE_TIER = """CASE WHEN openepi_title_key({d}.title) = openepi_title_key(r.target_title) THEN 0
                     WHEN openepi_title_key(r.target_title) LIKE '%% ' || openepi_title_key({d}.title)
                       OR openepi_title_key({d}.title) LIKE '%% ' || openepi_title_key(r.target_title) THEN 1
                END"""

_RESOLVE = f"""
WITH cited AS (
    SELECT r.*, d.id AS doc_id, d.org_id AS doc_org, d.title AS doc_title, s.id AS src_id
    FROM text_reference r
    JOIN document_version v ON v.id = r.version_id
    JOIN document d ON d.id = v.document_id
    JOIN source s ON s.id = d.source_id
    WHERE {_VISIBLE}
      AND (CASE WHEN %(version)s::uuid IS NOT NULL THEN v.id = %(version)s::uuid ELSE {_in_effect("v")} END)
      AND (%(source)s::uuid IS NULL OR s.id = %(source)s::uuid)
      AND (%(document)s::uuid IS NULL OR d.id = %(document)s::uuid)
),
matched AS (
    SELECT c.*, t.id AS t_doc, t.title AS t_title, coalesce(t.n, 0) AS n_docs
    FROM cited c
    LEFT JOIN LATERAL (
        SELECT d2.id, d2.title, count(*) OVER () AS n
        FROM (SELECT d2.*, {_TITLE_TIER.format(d="d2")} AS tier,
                     min({_TITLE_TIER.format(d="d2")}) OVER () AS best
              FROM document d2 JOIN source s ON s.id = d2.source_id, (SELECT c.target_title AS target_title) r
              WHERE c.target_title IS NOT NULL AND d2.org_id = c.doc_org AND {_VISIBLE}
                AND {_TITLE_TIER.format(d="d2")} IS NOT NULL) d2
        WHERE d2.tier = d2.best
        ORDER BY d2.created_at, d2.id
        LIMIT 1) t ON true
),
targeted AS (
    SELECT m.*,
           (m.target_title IS NULL OR m.t_doc IS NOT DISTINCT FROM m.doc_id) AS internal,
           CASE WHEN m.target_title IS NULL OR m.t_doc IS NOT DISTINCT FROM m.doc_id THEN m.doc_id
                ELSE m.t_doc END AS tdoc
    FROM matched m
)
SELECT t.id, t.kind, t.mention, t.target_title, t.target_label, t.char_start, t.char_end, t.extractor,
       t.internal, t.n_docs,
       t.version_id, t.doc_id AS document_id, t.doc_title AS document_title, t.src_id AS source_id,
       p.id AS provision_id, p.path AS provision_path, p.label AS provision_label,
       p.heading AS provision_heading,
       td.id AS target_document_id, td.title AS target_document_title,
       tv.id AS target_version_id, tv.seq AS target_version_seq, tv.status AS target_version_status,
       tp.id AS target_provision_id, tp.path AS target_provision_path, tp.heading AS target_provision_heading,
       sup.document_id AS superseded_by_document_id, sup.title AS superseded_by_document_title
FROM targeted t
JOIN provision p ON p.id = t.provision_id
LEFT JOIN document td ON td.id = t.tdoc
LEFT JOIN LATERAL (
    SELECT v2.id, v2.seq, v2.status FROM document_version v2
    WHERE v2.document_id = t.tdoc AND v2.parse_status = 'parsed'
      AND (CASE WHEN t.internal THEN v2.id = t.version_id ELSE {_in_effect("v2")} END)
    ORDER BY v2.seq DESC LIMIT 1) tv ON true
LEFT JOIN LATERAL (
    SELECT tp.id, tp.path, tp.heading FROM provision tp
    WHERE tp.version_id = tv.id AND t.target_label IS NOT NULL
      AND lower(regexp_replace(tp.label, '^(Section|Article|Clause|Part)\\s+', '', 'i'))
          = lower(t.target_label)
    ORDER BY tp.ordinal LIMIT 1) tp ON true
LEFT JOIN LATERAL (
    SELECT d3.id AS document_id, d3.title FROM text_reference r3
    JOIN document_version v ON v.id = r3.version_id
    JOIN document d3 ON d3.id = v.document_id
    JOIN source s ON s.id = d3.source_id
    WHERE t.kind = 'references' AND NOT t.internal AND td.id IS NOT NULL
      AND r3.kind = 'supersedes' AND r3.org_id = t.org_id AND d3.id <> td.id AND {_VISIBLE}
      AND {_in_effect("v")}
      AND (openepi_title_key(r3.target_title) = openepi_title_key(td.title)
           OR openepi_title_key(r3.target_title) LIKE '%% ' || openepi_title_key(td.title))
    ORDER BY d3.created_at LIMIT 1) sup ON true
WHERE NOT (t.internal AND t.target_label IS NULL)
"""


def _status(row: dict[str, Any]) -> str:
    if not row["internal"] and row["n_docs"] == 0:
        return "unresolved_document"
    if row["n_docs"] > 1:
        return "ambiguous"
    if row["kind"] == "supersedes":
        return "resolved"  # the replaced document is expected to be out of effect
    if row["target_version_id"] is None:
        return "target_not_in_effect"
    if row["target_label"] is not None and row["target_provision_id"] is None:
        return "unresolved_section"
    if row["superseded_by_document_id"] is not None:
        return "superseded_target"
    return "resolved"


def list_references(conn: Conn, p: Principal, query: ReferenceQuery) -> list[dict[str, Any]]:
    """Mentions with their resolution, in citing-document and text order."""
    params = _scope(
        p,
        as_of=query.as_of,
        version=query.version_id,
        source=query.source_id,
        document=query.document_id,
    )
    rows = conn.execute(
        _RESOLVE + " ORDER BY t.doc_title, t.doc_id, t.char_start, t.target_label", params
    ).fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        row["status"] = _status(row)
        if query.problems_only and row["status"] not in PROBLEMS:
            continue
        if query.target_document_id is not None and (
            row["internal"] or row["target_document_id"] != query.target_document_id or row["n_docs"] > 1
        ):
            continue
        if row["status"] in ("unresolved_document", "ambiguous"):
            for key in ("target_document_id", "target_document_title", "target_version_id",
                        "target_version_seq", "target_version_status", "target_provision_id",
                        "target_provision_path", "target_provision_heading"):  # fmt: skip
                row[key] = None
        out.append(row)
    start = max(0, query.offset)
    return out[start : start + max(1, min(query.limit, MAX_LIMIT))]
