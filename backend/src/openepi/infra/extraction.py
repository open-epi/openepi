# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""All deterministic extraction for one parsed version: cross-references, defined terms and
dated statements. Runs in the parse transaction, and again from `openepi extract backfill`
when an extractor changes."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Any
from uuid import UUID

from openepi.core.definitions import (
    DATES_EXTRACTOR,
    TERM_USE_RULE,
    TERMS_EXTRACTOR,
    dated_statements,
    defined_term_uses,
    defined_terms,
)
from openepi.core.documents import ProvisionSpec
from openepi.core.injection import INJECTION_EXTRACTOR, injection_flags
from openepi.core.references import EXTRACTOR as XREF_EXTRACTOR
from openepi.core.references import innermost
from openepi.infra.auth import Principal
from openepi.infra.db import Conn
from openepi.infra.documents import _VISIBLE, _scope
from openepi.infra.references import ReferenceQuery, list_references, save_mentions
from openepi.infra.search import _IN_EFFECT

EXTRACTORS = f"{XREF_EXTRACTOR};{TERMS_EXTRACTOR};{DATES_EXTRACTOR};{INJECTION_EXTRACTOR}"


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
    conn.execute("DELETE FROM injection_flag WHERE version_id = %s", (version_id,))
    flags = [
        (org_id, version_id, pid, f.rule, f.start, f.end, f.excerpt, INJECTION_EXTRACTOR)
        for f in injection_flags(text)
        if (pid := provision_at(f.start)) is not None
    ]
    with conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO injection_flag (org_id, version_id, provision_id, rule, char_start, char_end,
                                           excerpt, extractor)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
            flags,
        )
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
    counts["injection_flags"] = len(flags)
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


def list_term_problems(
    conn: Conn,
    p: Principal,
    *,
    as_of: date | None = None,
    source_id: UUID | None = None,
    document_id: UUID | None = None,
    limit: int = 200,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Defined terms a version relies on without defining them or referring to where they are defined.

    For each version in effect (in scope), a capitalised term defined in another document in effect,
    used as "the <Term>", not defined in the version itself, and not covered by a resolved reference
    from the version to a defining document. Computed on read, against what the caller may see.
    """
    params = _scope(p, as_of=as_of, all_versions=False)
    definitions = conn.execute(
        f"""SELECT DISTINCT t.term, v.id AS version_id, d.id AS document_id, d.title
            FROM defined_term t
            JOIN document_version v ON v.id = t.version_id
            JOIN document d ON d.id = v.document_id
            JOIN source s ON s.id = d.source_id
            WHERE {_VISIBLE} AND {_IN_EFFECT}""",
        params,
    ).fetchall()
    defined_in: dict[str, list[dict[str, Any]]] = {}
    own: dict[UUID, set[str]] = {}
    for row in definitions:
        defined_in.setdefault(row["term"], []).append(row)
        own.setdefault(row["version_id"], set()).add(row["term"])
    if not defined_in:
        return []
    versions = conn.execute(
        f"""SELECT v.id, v.canonical_text, d.id AS document_id, d.title, s.id AS source_id
            FROM document_version v
            JOIN document d ON d.id = v.document_id
            JOIN source s ON s.id = d.source_id
            WHERE {_VISIBLE} AND {_IN_EFFECT} AND v.parse_status = 'parsed'
              AND (%(source)s::uuid IS NULL OR s.id = %(source)s::uuid)
              AND (%(document)s::uuid IS NULL OR d.id = %(document)s::uuid)
            ORDER BY d.title, d.id""",
        {**params, "source": source_id, "document": document_id},
    ).fetchall()
    referenced: dict[UUID, set[UUID]] = {}
    for ref in list_references(
        conn,
        p,
        ReferenceQuery(as_of=as_of, source_id=source_id, document_id=document_id, limit=1_000_000),
    ):
        if ref["status"] == "resolved" and ref["target_document_id"] is not None:
            referenced.setdefault(ref["version_id"], set()).add(ref["target_document_id"])
    found: list[dict[str, Any]] = []
    for v in versions:
        mine = own.get(v["id"], set())
        candidates = [t for t, where in defined_in.items() if t not in mine and any(
            w["document_id"] != v["document_id"] for w in where)]  # fmt: skip
        for use in defined_term_uses(v["canonical_text"], candidates):
            sources = [w for w in defined_in[use.term] if w["document_id"] != v["document_id"]]
            if referenced.get(v["id"], set()) & {w["document_id"] for w in sources}:
                continue
            found.append(
                {
                    "status": "defined_elsewhere",
                    "rule": TERM_USE_RULE,
                    "term": use.term,
                    "uses": use.uses,
                    "char_start": use.start,
                    "char_end": use.end,
                    "version_id": v["id"],
                    "document_id": v["document_id"],
                    "document_title": v["title"],
                    "source_id": v["source_id"],
                    "defined_in": [
                        {
                            "document_id": w["document_id"],
                            "document_title": w["title"],
                            "version_id": w["version_id"],
                        }
                        for w in sorted(sources, key=lambda w: (w["title"], str(w["document_id"])))
                    ],
                }
            )
    page = found[offset : offset + limit]
    _attach_provisions(conn, page)
    return page


def _attach_provisions(conn: Conn, rows: list[dict[str, Any]]) -> None:
    for row in rows:
        provision = conn.execute(
            """SELECT id, path, heading FROM provision
               WHERE version_id = %s AND char_start <= %s AND char_end >= %s
               ORDER BY char_end - char_start, ordinal LIMIT 1""",
            (row["version_id"], row["char_start"], row["char_end"]),
        ).fetchone()
        row["provision_id"] = provision["id"] if provision else None
        row["provision_path"] = provision["path"] if provision else None
        row["provision_heading"] = provision["heading"] if provision else None


def list_injection_flags(
    conn: Conn,
    p: Principal,
    *,
    version_id: UUID | None = None,
    as_of: date | None = None,
    source_id: UUID | None = None,
    limit: int = 200,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Flags in one version, or in every version in effect (as_of) that the caller may see."""
    return conn.execute(
        f"""SELECT f.id, f.rule, f.char_start, f.char_end, f.excerpt, f.extractor, f.version_id,
                   d.id AS document_id, d.title AS document_title, s.id AS source_id,
                   f.provision_id, pr.path AS provision_path, pr.heading AS provision_heading
            FROM injection_flag f
            JOIN provision pr ON pr.id = f.provision_id
            JOIN document_version v ON v.id = f.version_id
            JOIN document d ON d.id = v.document_id
            JOIN source s ON s.id = d.source_id
            WHERE {_VISIBLE}
              AND (CASE WHEN %(version)s::uuid IS NOT NULL THEN v.id = %(version)s::uuid
                        ELSE {_IN_EFFECT} END)
              AND (%(source)s::uuid IS NULL OR s.id = %(source)s::uuid)
            ORDER BY d.title, d.id, f.char_start, f.rule
            LIMIT %(limit)s OFFSET %(offset)s""",
        _scope(
            p,
            version=version_id,
            as_of=as_of,
            all_versions=False,
            source=source_id,
            limit=limit,
            offset=offset,
        ),
    ).fetchall()


def mark_injection_suspected(
    conn: Conn, rows: Sequence[dict[str, Any]], version_id: UUID | None = None
) -> None:
    """Set `injection_suspected` on provision-shaped rows: true when a flag lies inside the provision's
    text (its own or a subsection's). Callers have already checked that the rows are visible."""

    def version_of(r: dict[str, Any]) -> UUID:
        return version_id if version_id is not None else r["version_id"]

    versions = list({version_of(r) for r in rows})
    flags: dict[UUID, list[tuple[int, int]]] = {}
    if versions:
        for f in conn.execute(
            "SELECT version_id, char_start, char_end FROM injection_flag WHERE version_id = ANY(%s)",
            (versions,),
        ).fetchall():
            flags.setdefault(f["version_id"], []).append((f["char_start"], f["char_end"]))
    for r in rows:
        r["injection_suspected"] = any(
            r["char_start"] <= start and end <= r["char_end"] for start, end in flags.get(version_of(r), [])
        )
