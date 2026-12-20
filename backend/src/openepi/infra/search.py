# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Keyword search over provisions (Postgres full-text search).

By default only versions in effect now (status `current`) are searched. With `as_of`, the
versions in effect on that date are searched instead; versions with no effective dates count
only if they are current. A version with no recorded end date ends the day before the next
version of its document takes effect. With `include_superseded`, every parsed version is
searched.
Visibility is enforced twice: by the query's own filter and by row-level security.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any
from uuid import UUID

from openepi.infra.auth import Principal
from openepi.infra.db import Conn
from openepi.infra.documents import _VISIBLE, _scope

MAX_LIMIT = 50


@dataclass(frozen=True)
class SearchQuery:
    q: str
    as_of: date | None = None
    include_superseded: bool = False
    source_id: UUID | None = None
    document_id: UUID | None = None
    limit: int = 20
    offset: int = 0


_IN_EFFECT = """(
    CASE
      WHEN %(all_versions)s THEN true
      WHEN %(as_of)s::date IS NULL THEN v.status = 'current'
      WHEN v.status IN ('withdrawn', 'draft') THEN false
      WHEN v.effective_from IS NULL AND v.effective_to IS NULL THEN v.status = 'current'
      ELSE (v.effective_from IS NULL OR v.effective_from <= %(as_of)s::date)
           AND coalesce(openepi_effective_until(v.document_id, v.seq, v.effective_to) >= %(as_of)s::date,
                        true)
    END)"""


RRF_K = 60  # reciprocal rank fusion constant
CANDIDATES = 50  # per method, before fusion


def search(
    conn: Conn,
    p: Principal,
    query: SearchQuery,
    *,
    query_vector: str | None = None,
    model: str | None = None,
    keyword: bool = True,
) -> list[dict[str, Any]]:
    """Keyword, semantic or hybrid search.

    With `query_vector` (pgvector text form) and `model`, provisions are also ranked by cosine
    similarity of their embeddings; with `keyword`, by full-text rank. Both lists are fused by
    reciprocal rank (score = sum of 1 / (60 + rank)), which needs no score calibration.
    """
    params = _scope(
        p,
        q=query.q,
        as_of=query.as_of,
        all_versions=query.include_superseded,
        source=query.source_id,
        document=query.document_id,
        limit=max(1, min(query.limit, MAX_LIMIT)),
        offset=max(0, query.offset),
        vec=query_vector,
        model=model,
        use_kw=keyword,
        cand=CANDIDATES,
        k=RRF_K,
    )
    return conn.execute(
        f"""WITH q AS (SELECT %(q)s::text AS text),
            base AS (
                SELECT ps.provision_id, ps.ts_config, ps.tsv, ps.body
                FROM provision_search ps
                JOIN document_version v ON v.id = ps.version_id
                JOIN document d ON d.id = v.document_id
                JOIN source s ON s.id = d.source_id
                WHERE {_VISIBLE}
                  AND {_IN_EFFECT}
                  AND (%(source)s::uuid IS NULL OR s.id = %(source)s::uuid)
                  AND (%(document)s::uuid IS NULL OR d.id = %(document)s::uuid)),
            kw AS (
                SELECT b.provision_id,
                       row_number() OVER (
                           ORDER BY ts_rank_cd(b.tsv, websearch_to_tsquery(b.ts_config, q.text)) DESC,
                                    b.provision_id) AS r
                FROM base b, q
                WHERE %(use_kw)s AND b.tsv @@ websearch_to_tsquery(b.ts_config, q.text)
                ORDER BY r LIMIT %(cand)s),
            sem AS (
                SELECT b.provision_id,
                       row_number() OVER (ORDER BY e.embedding <=> %(vec)s::vector, b.provision_id) AS r
                FROM base b
                JOIN provision_embedding e ON e.provision_id = b.provision_id AND e.model = %(model)s
                WHERE %(vec)s::text IS NOT NULL
                ORDER BY r LIMIT %(cand)s),
            fused AS (
                SELECT provision_id, sum(1.0 / (%(k)s + r)) AS score,
                       bool_or(src = 'kw') AS by_kw, bool_or(src = 'sem') AS by_sem
                FROM (SELECT provision_id, r, 'kw' AS src FROM kw
                      UNION ALL SELECT provision_id, r, 'sem' FROM sem) hits
                GROUP BY provision_id)
            SELECT pr.id AS provision_id, pr.path, pr.label, pr.heading, pr.level, pr.page,
                   pr.char_start, pr.char_end,
                   v.id AS version_id, v.seq, v.version_label, v.status AS version_status,
                   v.effective_from, v.effective_to,
                   d.id AS document_id, d.title AS document_title, d.external_ref, s.id AS source_id,
                   f.score::float AS rank,
                   CASE WHEN f.by_kw AND f.by_sem THEN 'both' WHEN f.by_kw THEN 'keyword' ELSE 'semantic' END
                       AS matched_by,
                   CASE WHEN f.by_kw THEN
                       ts_headline(ps.ts_config, ps.body, websearch_to_tsquery(ps.ts_config, q.text),
                                   'StartSel=[[, StopSel=]], MaxFragments=2, MaxWords=30, MinWords=8')
                   ELSE left(regexp_replace(ps.body, '\\s+', ' ', 'g'), 240) END AS snippet
            FROM fused f
            CROSS JOIN q
            JOIN provision_search ps ON ps.provision_id = f.provision_id
            JOIN provision pr ON pr.id = ps.provision_id
            JOIN document_version v ON v.id = ps.version_id
            JOIN document d ON d.id = v.document_id
            JOIN source s ON s.id = d.source_id
            ORDER BY f.score DESC, d.title, pr.ordinal
            LIMIT %(limit)s OFFSET %(offset)s""",
        params,
    ).fetchall()
