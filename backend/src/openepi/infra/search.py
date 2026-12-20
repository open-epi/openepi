# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Keyword search over provisions (Postgres full-text search).

By default only versions in effect now (status `current`) are searched. With `as_of`, the
versions in effect on that date are searched instead; versions with no effective dates count
only if they are current. With `include_superseded`, every parsed version is searched.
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
           AND (v.effective_to IS NULL OR v.effective_to >= %(as_of)s::date)
    END)"""


def search(conn: Conn, p: Principal, query: SearchQuery) -> list[dict[str, Any]]:
    params = _scope(
        p,
        q=query.q,
        as_of=query.as_of,
        all_versions=query.include_superseded,
        source=query.source_id,
        document=query.document_id,
        limit=max(1, min(query.limit, MAX_LIMIT)),
        offset=max(0, query.offset),
    )
    return conn.execute(
        f"""WITH q AS (SELECT %(q)s::text AS text)
            SELECT pr.id AS provision_id, pr.path, pr.label, pr.heading, pr.level, pr.page,
                   pr.char_start, pr.char_end,
                   v.id AS version_id, v.seq, v.version_label, v.status AS version_status,
                   v.effective_from, v.effective_to,
                   d.id AS document_id, d.title AS document_title, d.external_ref, s.id AS source_id,
                   ts_rank_cd(ps.tsv, websearch_to_tsquery(ps.ts_config, q.text)) AS rank,
                   ts_headline(ps.ts_config, ps.body, websearch_to_tsquery(ps.ts_config, q.text),
                               'StartSel=[[, StopSel=]], MaxFragments=2, MaxWords=30, MinWords=8')
                       AS snippet
            FROM q, provision_search ps
            JOIN provision pr ON pr.id = ps.provision_id
            JOIN document_version v ON v.id = ps.version_id
            JOIN document d ON d.id = v.document_id
            JOIN source s ON s.id = d.source_id
            WHERE ps.tsv @@ websearch_to_tsquery(ps.ts_config, q.text)
              AND {_VISIBLE}
              AND {_IN_EFFECT}
              AND (%(source)s::uuid IS NULL OR s.id = %(source)s::uuid)
              AND (%(document)s::uuid IS NULL OR d.id = %(document)s::uuid)
            ORDER BY rank DESC, d.title, pr.ordinal
            LIMIT %(limit)s OFFSET %(offset)s""",
        params,
    ).fetchall()
