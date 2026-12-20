# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""All deterministic extraction for one parsed version: cross-references, defined terms and
dated statements. Runs in the parse transaction, and again from `openepi extract backfill`
when an extractor changes."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from openepi.core.definitions import DATES_EXTRACTOR, TERMS_EXTRACTOR, dated_statements, defined_terms
from openepi.core.documents import ProvisionSpec
from openepi.core.references import EXTRACTOR as XREF_EXTRACTOR
from openepi.core.references import innermost
from openepi.infra.auth import Principal
from openepi.infra.db import Conn
from openepi.infra.documents import _VISIBLE, _scope
from openepi.infra.references import save_mentions

EXTRACTORS = f"{XREF_EXTRACTOR};{TERMS_EXTRACTOR};{DATES_EXTRACTOR}"


def save_all(
    conn: Conn,
    org_id: UUID,
    version_id: UUID,
    text: str,
    specs: Sequence[ProvisionSpec],
    ids: dict[int, UUID],
) -> dict[str, int]:
    """Run every deterministic extractor on one version, replacing earlier results."""
    counts = {"references": save_mentions(conn, org_id, version_id, text, specs, ids)}
    spans = [(s.char_start, s.char_end) for s in specs]

    def provision_at(offset: int) -> UUID | None:
        index = innermost(spans, offset)
        return None if index is None else ids[specs[index].ordinal]

    from openepi.core.definitions import DEFINITIONS_HEADING

    definition_spans = [(s.char_start, s.char_end) for s in specs if DEFINITIONS_HEADING.search(s.heading)]
    conn.execute("DELETE FROM defined_term WHERE version_id = %s", (version_id,))
    terms = [
        (org_id, version_id, pid, t.term, t.start, t.end, t.definition, t.rule, TERMS_EXTRACTOR)
        for t in defined_terms(text, definition_spans)
        if (pid := provision_at(t.start)) is not None
    ]
    conn.execute("DELETE FROM dated_statement WHERE version_id = %s", (version_id,))
    dates = [
        (org_id, version_id, pid, d.role, d.value, d.start, d.end, d.sentence, DATES_EXTRACTOR)
        for d in dated_statements(text)
        if (pid := provision_at(d.start)) is not None
    ]
    with conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO defined_term (org_id, version_id, provision_id, term, char_start, char_end,
                                         definition, rule, extractor)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            terms,
        )
        cur.executemany(
            """INSERT INTO dated_statement (org_id, version_id, provision_id, role, value,
                                            char_start, char_end, sentence, extractor)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            dates,
        )
    counts["defined_terms"] = len(terms)
    counts["dated_statements"] = len(dates)
    conn.execute(
        """INSERT INTO reference_extraction (version_id, org_id, extractor, mentions) VALUES (%s, %s, %s, %s)
           ON CONFLICT (version_id) DO UPDATE
           SET extractor = EXCLUDED.extractor, mentions = EXCLUDED.mentions, created_at = now()""",
        (version_id, org_id, EXTRACTORS, sum(counts.values())),
    )
    return counts


def extract_version(conn: Conn, version_id: UUID) -> dict[str, int]:
    """(Re-)extract an already parsed version, e.g. after an extractor changed."""
    version = conn.execute(
        "SELECT org_id, canonical_text FROM document_version WHERE id = %s AND parse_status = 'parsed'",
        (version_id,),
    ).fetchone()
    if version is None:
        return {}
    rows = conn.execute(
        "SELECT id, ordinal, heading, char_start, char_end FROM provision"
        " WHERE version_id = %s ORDER BY ordinal",
        (version_id,),
    ).fetchall()
    specs = [
        ProvisionSpec(r["ordinal"], "0", r["heading"], None, 0, r["char_start"], r["char_end"], None, None)
        for r in rows
    ]
    ids = {r["ordinal"]: r["id"] for r in rows}
    return save_all(conn, version["org_id"], version_id, version["canonical_text"], specs, ids)


def versions_needing_extraction(conn: Conn) -> list[UUID]:
    rows = conn.execute(
        """SELECT v.id FROM document_version v
           LEFT JOIN reference_extraction x ON x.version_id = v.id
           WHERE v.parse_status = 'parsed' AND (x.version_id IS NULL OR x.extractor <> %s)
           ORDER BY v.created_at""",
        (EXTRACTORS,),
    ).fetchall()
    return [r["id"] for r in rows]


def list_defined_terms(conn: Conn, p: Principal, version_id: UUID) -> list[dict[str, Any]]:
    return conn.execute(
        f"""SELECT t.id, t.term, t.definition, t.rule, t.char_start, t.char_end, t.extractor,
                   t.provision_id, pr.path AS provision_path, pr.heading AS provision_heading
            FROM defined_term t
            JOIN provision pr ON pr.id = t.provision_id
            JOIN document_version v ON v.id = t.version_id
            JOIN document d ON d.id = v.document_id
            JOIN source s ON s.id = d.source_id
            WHERE {_VISIBLE} AND t.version_id = %(version)s
            ORDER BY t.char_start""",
        _scope(p, version=version_id),
    ).fetchall()


def list_dated_statements(conn: Conn, p: Principal, version_id: UUID) -> list[dict[str, Any]]:
    return conn.execute(
        f"""SELECT t.id, t.role, t.value, t.sentence, t.char_start, t.char_end, t.extractor,
                   t.provision_id, pr.path AS provision_path, pr.heading AS provision_heading
            FROM dated_statement t
            JOIN provision pr ON pr.id = t.provision_id
            JOIN document_version v ON v.id = t.version_id
            JOIN document d ON d.id = v.document_id
            JOIN source s ON s.id = d.source_id
            WHERE {_VISIBLE} AND t.version_id = %(version)s
            ORDER BY t.char_start""",
        _scope(p, version=version_id),
    ).fetchall()
