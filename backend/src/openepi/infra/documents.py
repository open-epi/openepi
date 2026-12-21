# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Sources, documents, versions and provisions in Postgres.

Every read takes the caller's Principal and returns only what it may see: a source is
visible to administrators and to members of at least one of the source's access groups;
documents, versions and provisions inherit their source's visibility. Callers get None (and
the API a 404) for anything invisible, so existence is not revealed.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any
from uuid import UUID

from openepi.core.documents import ParsedDocument, build_provisions, sha256_text
from openepi.core.provenance import Origin
from openepi.infra import audit, jobs
from openepi.infra.audit import Actor, AuditEvent
from openepi.infra.auth import Principal
from openepi.infra.blobs import BlobStore
from openepi.infra.db import Conn
from openepi.infra.fetch import FetchPolicy, FetchResult, fetch
from openepi.infra.upload_safety import CheckedUpload, check_upload

PARSE_JOB = "document.parse"

# Visibility of a source row aliased "s", given %(admin)s and %(groups)s parameters.
_VISIBLE = """s.org_id = %(org)s AND (%(admin)s OR EXISTS (
                  SELECT 1 FROM source_access sa
                  WHERE sa.source_id = s.id AND sa.access_group_id = ANY(%(groups)s::uuid[])))"""


class NotFoundError(LookupError):
    pass


class ConflictError(ValueError):
    pass


def _scope(p: Principal, **extra: Any) -> dict[str, Any]:
    return {"org": p.org_id, "admin": p.is_admin, "groups": list(p.access_groups), **extra}


def _actor(p: Principal) -> Actor:
    from openepi.core.provenance import ActorType

    return Actor(ActorType.USER, f"{p.kind}:{p.handle}")


# ------------------------------------------------------------------ sources


def create_source(
    conn: Conn,
    p: Principal,
    name: str,
    kind: str,
    access_groups: list[str],
    owner: str | None = None,
    description: str | None = None,
    model_use: str = "any",
) -> dict[str, Any]:
    groups = conn.execute(
        "SELECT id, slug FROM access_group WHERE org_id = %s AND slug = ANY(%s)", (p.org_id, access_groups)
    ).fetchall()
    missing = set(access_groups) - {g["slug"] for g in groups}
    if missing:
        raise NotFoundError(f"unknown access groups: {', '.join(sorted(missing))}")
    with conn.transaction():
        row = conn.execute(
            """INSERT INTO source (org_id, name, kind, owner, description, model_use, created_by)
               VALUES (%s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (org_id, name) DO NOTHING
               RETURNING id""",
            (p.org_id, name, kind, owner, description, model_use, p.id),
        ).fetchone()
        if row is None:
            raise ConflictError(f"a source named {name!r} already exists")
        for g in groups:
            conn.execute(
                "INSERT INTO source_access (source_id, access_group_id) VALUES (%s, %s)", (row["id"], g["id"])
            )
        audit.record(
            conn,
            p.org_id,
            _actor(p),
            AuditEvent(
                "source.created",
                "source",
                str(row["id"]),
                data={"name": name, "access_groups": access_groups, "model_use": model_use},
            ),
        )
    source = get_source(conn, p, row["id"])
    assert source is not None
    return source


_SOURCE_SELECT = f"""
    SELECT s.id, s.name, s.kind, s.owner, s.description, s.model_use, s.created_at,
           coalesce(array_agg(ag.slug ORDER BY ag.slug) FILTER (WHERE ag.slug IS NOT NULL), '{{}}')
               AS access_groups
    FROM source s
    LEFT JOIN source_access sa ON sa.source_id = s.id
    LEFT JOIN access_group ag ON ag.id = sa.access_group_id
    WHERE {_VISIBLE}"""


def list_sources(conn: Conn, p: Principal) -> list[dict[str, Any]]:
    return conn.execute(_SOURCE_SELECT + " GROUP BY s.id ORDER BY s.name", _scope(p)).fetchall()


def get_source(conn: Conn, p: Principal, source_id: UUID) -> dict[str, Any] | None:
    return conn.execute(
        _SOURCE_SELECT + " AND s.id = %(id)s GROUP BY s.id", _scope(p, id=source_id)
    ).fetchone()


def set_model_use(conn: Conn, p: Principal, source_id: UUID, model_use: str) -> dict[str, Any] | None:
    """Change which models may read a source's text. Administrators only (checked by the caller)."""
    with conn.transaction():
        row = conn.execute(
            "SELECT model_use FROM source WHERE id = %s AND org_id = %s FOR UPDATE", (source_id, p.org_id)
        ).fetchone()
        if row is None:
            return None
        if row["model_use"] != model_use:
            conn.execute("UPDATE source SET model_use = %s WHERE id = %s", (model_use, source_id))
            audit.record(
                conn,
                p.org_id,
                _actor(p),
                AuditEvent(
                    "source.model_use_changed",
                    "source",
                    str(source_id),
                    data={"from": row["model_use"], "to": model_use},
                ),
            )
    return get_source(conn, p, source_id)


# ------------------------------------------------------------------ ingestion


@dataclass(frozen=True)
class IngestResult:
    document_id: UUID
    version_id: UUID
    seq: int
    created: bool
    job_id: UUID | None


def ingest(
    conn: Conn,
    p: Principal,
    blobs: BlobStore,
    source_id: UUID,
    data: bytes,
    checked: CheckedUpload,
    *,
    title: str | None = None,
    external_ref: str | None = None,
    document_id: UUID | None = None,
    version_label: str | None = None,
    effective_from: date | None = None,
    instrument_type: str | None = None,
    source_url: str | None = None,
) -> IngestResult:
    """Store bytes as a document version.

    The same bytes for the same document never create a second version. New bytes for an
    existing document (named by document_id or external_ref) become version n+1 and the
    previous current version is marked superseded. Otherwise a new document is created,
    unless identical bytes already exist in this source, in which case that version is
    returned.
    """
    if get_source(conn, p, source_id) is None:
        raise NotFoundError("source not found")
    sha = blobs.put(data)  # idempotent; stored before the row so a version never lacks its bytes
    with conn.transaction():
        conn.execute("SELECT id FROM source WHERE id = %s FOR UPDATE", (source_id,))  # serialize per source
        doc = None
        if document_id is not None:
            doc = conn.execute(
                "SELECT id FROM document WHERE id = %s AND source_id = %s", (document_id, source_id)
            ).fetchone()
            if doc is None:
                raise NotFoundError("document not found in this source")
        elif external_ref is not None:
            doc = conn.execute(
                "SELECT id FROM document WHERE source_id = %s AND external_ref = %s",
                (source_id, external_ref),
            ).fetchone()

        if doc is None:
            same = conn.execute(
                """SELECT v.id, v.document_id, v.seq
                   FROM document_version v JOIN document d ON d.id = v.document_id
                   WHERE d.source_id = %s AND v.sha256 = %s ORDER BY v.created_at LIMIT 1""",
                (source_id, sha),
            ).fetchone()
            if same is not None:
                return IngestResult(same["document_id"], same["id"], same["seq"], False, None)
            doc = conn.execute(
                """INSERT INTO document (org_id, source_id, external_ref, title, instrument_type, created_by)
                   VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
                (p.org_id, source_id, external_ref, title or checked.filename, instrument_type, p.id),
            ).fetchone()
            assert doc is not None
        else:
            existing = conn.execute(
                "SELECT id, seq FROM document_version WHERE document_id = %s AND sha256 = %s",
                (doc["id"], sha),
            ).fetchone()
            if existing is not None:
                return IngestResult(doc["id"], existing["id"], existing["seq"], False, None)

        seq_row = conn.execute(
            "SELECT coalesce(max(seq), 0) + 1 AS seq FROM document_version WHERE document_id = %s",
            (doc["id"],),
        ).fetchone()
        assert seq_row is not None
        superseded = conn.execute(
            """UPDATE document_version SET status = 'superseded'
               WHERE document_id = %s AND status = 'current' RETURNING id""",
            (doc["id"],),
        ).fetchall()
        version = conn.execute(
            """INSERT INTO document_version
                   (org_id, document_id, seq, sha256, media_type, size_bytes, filename, source_url,
                    version_label, effective_from, created_by)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id, seq""",
            (
                p.org_id,
                doc["id"],
                seq_row["seq"],
                sha,
                checked.media_type,
                checked.size,
                checked.filename,
                source_url,
                version_label,
                effective_from,
                p.id,
            ),
        ).fetchone()
        assert version is not None
        actor = _actor(p)
        for old in superseded:
            audit.record(
                conn,
                p.org_id,
                actor,
                AuditEvent(
                    "document_version.superseded",
                    "document_version",
                    str(old["id"]),
                    data={"superseded_by": str(version["id"])},
                ),
            )
        audit.record(
            conn,
            p.org_id,
            actor,
            AuditEvent(
                "document_version.received",
                "document_version",
                str(version["id"]),
                data={
                    "document_id": str(doc["id"]),
                    "seq": version["seq"],
                    "sha256": sha,
                    "media_type": checked.media_type,
                    "size_bytes": checked.size,
                },
            ),
        )
        job_id = jobs.enqueue(
            conn, p.org_id, PARSE_JOB, {"version_id": str(version["id"])}, created_by=f"{p.kind}:{p.handle}"
        )
    return IngestResult(doc["id"], version["id"], version["seq"], True, job_id)


def ingest_url(
    conn: Conn,
    p: Principal,
    blobs: BlobStore,
    source_id: UUID,
    url: str,
    policy: FetchPolicy,
    *,
    fetcher: Callable[[str, FetchPolicy], FetchResult] | None = None,
    expected_sha256: str | None = None,
    **meta: Any,
) -> tuple[IngestResult, FetchResult]:
    """Fetch a URL and ingest the bytes like an upload.

    Raises FetchError, UnsafeUploadError, NotFoundError, or HashMismatchError when
    expected_sha256 is given and the fetched bytes differ (nothing is stored then).
    """
    if get_source(conn, p, source_id) is None:
        raise NotFoundError("source not found")  # checked before any network access
    result = (fetcher or fetch)(url, policy)
    sha = hashlib.sha256(result.data).hexdigest()
    if expected_sha256 is not None and sha != expected_sha256.lower():
        raise HashMismatchError(expected_sha256.lower(), sha)
    checked = check_upload(result.data, result.filename, policy.max_bytes)
    ingested = ingest(conn, p, blobs, source_id, result.data, checked, source_url=url, **meta)
    if ingested.created and result.final_url != url:
        audit.record(
            conn,
            p.org_id,
            _actor(p),
            AuditEvent(
                "document_version.redirected",
                "document_version",
                str(ingested.version_id),
                data={"url": url, "final_url": result.final_url},
            ),
        )
    return ingested, result


class HashMismatchError(ValueError):
    def __init__(self, expected: str, actual: str) -> None:
        super().__init__(f"expected SHA-256 {expected}, got {actual}")
        self.expected, self.actual = expected, actual


def refetch_target(conn: Conn, p: Principal, document_id: UUID) -> tuple[UUID, str] | None:
    """The source and URL of a document's latest fetched version, if it was fetched from a URL."""
    row = conn.execute(
        f"""SELECT d.source_id, v.source_url FROM document d JOIN source s ON s.id = d.source_id
            JOIN document_version v ON v.document_id = d.id
            WHERE {_VISIBLE} AND d.id = %(id)s AND v.source_url IS NOT NULL
            ORDER BY v.seq DESC LIMIT 1""",
        _scope(p, id=document_id),
    ).fetchone()
    return None if row is None else (row["source_id"], row["source_url"])


# ------------------------------------------------------------------ reads

_DOC_JOIN = "FROM document d JOIN source s ON s.id = d.source_id"
_VERSION_FIELDS = """v.id, v.document_id, v.seq, v.sha256, v.media_type, v.size_bytes, v.filename,
    v.source_url,
    v.retrieved_at, v.version_label, v.effective_from, v.effective_to, v.status, v.parse_status, v.parser,
    v.parse_error, v.pages, v.canonical_sha256, v.created_at"""


def list_documents(conn: Conn, p: Principal, source_id: UUID) -> list[dict[str, Any]]:
    return conn.execute(
        f"""SELECT d.id, d.source_id, d.external_ref, d.title, d.instrument_type, d.language, d.created_at,
                   cv.id AS current_version_id, cv.seq AS current_seq
            {_DOC_JOIN}
            LEFT JOIN document_version cv ON cv.document_id = d.id AND cv.status = 'current'
            WHERE {_VISIBLE} AND d.source_id = %(source)s ORDER BY d.title""",
        _scope(p, source=source_id),
    ).fetchall()


def get_document(conn: Conn, p: Principal, document_id: UUID) -> dict[str, Any] | None:
    return conn.execute(
        f"""SELECT d.id, d.source_id, d.external_ref, d.title, d.instrument_type, d.language, d.created_at
            {_DOC_JOIN} WHERE {_VISIBLE} AND d.id = %(id)s""",
        _scope(p, id=document_id),
    ).fetchone()


def list_versions(conn: Conn, p: Principal, document_id: UUID) -> list[dict[str, Any]]:
    return conn.execute(
        f"""SELECT {_VERSION_FIELDS} FROM document_version v JOIN document d ON d.id = v.document_id
            JOIN source s ON s.id = d.source_id
            WHERE {_VISIBLE} AND v.document_id = %(id)s ORDER BY v.seq""",
        _scope(p, id=document_id),
    ).fetchall()


def get_version(conn: Conn, p: Principal, version_id: UUID) -> dict[str, Any] | None:
    return conn.execute(
        f"""SELECT {_VERSION_FIELDS} FROM document_version v JOIN document d ON d.id = v.document_id
            JOIN source s ON s.id = d.source_id
            WHERE {_VISIBLE} AND v.id = %(id)s""",
        _scope(p, id=version_id),
    ).fetchone()


LIFECYCLE_FIELDS = ("version_label", "effective_from", "effective_to", "status")


def update_lifecycle(
    conn: Conn, p: Principal, version_id: UUID, changes: dict[str, Any]
) -> dict[str, Any] | None:
    """Change a version's label, effective dates or status; None if the caller cannot see it.

    Making a version `current` supersedes the document's other current version, as a new
    upload does. Every change is audited with its before and after values. Text, hashes and
    provenance fields cannot change (the database refuses it).
    """
    from psycopg import sql

    unknown = set(changes) - set(LIFECYCLE_FIELDS)
    if unknown:
        raise ValueError(f"not a lifecycle field: {', '.join(sorted(unknown))}")
    if get_version(conn, p, version_id) is None:
        return None
    with conn.transaction():
        before = conn.execute(
            """SELECT document_id, org_id, version_label, effective_from, effective_to, status
               FROM document_version WHERE id = %s FOR UPDATE""",
            (version_id,),
        ).fetchone()
        assert before is not None
        start = changes.get("effective_from", before["effective_from"])
        end = changes.get("effective_to", before["effective_to"])
        if start is not None and end is not None and end < start:
            raise ValueError("effective_to must not be before effective_from")
        changed = {k: v for k, v in changes.items() if before[k] != v}
        if not changed:
            return get_version(conn, p, version_id)
        actor = _actor(p)
        if changed.get("status") == "current":
            others = conn.execute(
                """UPDATE document_version SET status = 'superseded'
                   WHERE document_id = %s AND status = 'current' AND id <> %s RETURNING id""",
                (before["document_id"], version_id),
            ).fetchall()
            for other in others:
                audit.record(
                    conn, p.org_id, actor,
                    AuditEvent("document_version.superseded", "document_version", str(other["id"]),
                               data={"superseded_by": str(version_id)}),
                )  # fmt: skip
        assignments = sql.SQL(", ").join(
            sql.SQL("{} = {}").format(sql.Identifier(k), sql.Placeholder(k)) for k in changed
        )
        conn.execute(
            sql.SQL("UPDATE document_version SET {} WHERE id = {}").format(
                assignments, sql.Placeholder("id")
            ),
            {**changed, "id": version_id},
        )
        audit.record(
            conn, p.org_id, actor,
            AuditEvent("document_version.lifecycle_changed", "document_version", str(version_id),
                       data={"before": {k: _jsonable(before[k]) for k in changed},
                             "after": {k: _jsonable(v) for k, v in changed.items()}}),
        )  # fmt: skip
    return get_version(conn, p, version_id)


def _jsonable(value: Any) -> Any:
    return value.isoformat() if isinstance(value, date) else value


def list_provisions(conn: Conn, p: Principal, version_id: UUID) -> list[dict[str, Any]] | None:
    if get_version(conn, p, version_id) is None:
        return None
    return conn.execute(
        """SELECT pr.id, pr.parent_id, pr.ordinal, pr.path, pr.label, pr.heading, pr.level,
                  pr.char_start, pr.char_end, pr.page
           FROM provision pr WHERE pr.version_id = %s ORDER BY pr.ordinal""",
        (version_id,),
    ).fetchall()


def get_text(conn: Conn, p: Principal, version_id: UUID, start: int, end: int) -> str | None:
    """A slice of a version's canonical text (by character offsets), or None if invisible."""
    row = conn.execute(
        f"""SELECT substr(v.canonical_text, %(start)s + 1, %(len)s) AS text
            FROM document_version v JOIN document d ON d.id = v.document_id
            JOIN source s ON s.id = d.source_id
            WHERE {_VISIBLE} AND v.id = %(id)s AND v.canonical_text IS NOT NULL""",
        _scope(p, id=version_id, start=start, len=max(end - start, 0)),
    ).fetchone()
    return None if row is None else str(row["text"])


# ------------------------------------------------------------------ parse results (worker)


def load_for_parse(conn: Conn, version_id: UUID) -> dict[str, Any] | None:
    return conn.execute(
        """UPDATE document_version SET parse_status = 'parsing'
           WHERE id = %s AND parse_status IN ('received', 'parsing', 'failed')
           RETURNING id, org_id, sha256, media_type""",
        (version_id,),
    ).fetchone()


def save_parsed(conn: Conn, version_id: UUID, org_id: UUID, parsed: ParsedDocument) -> int:
    """Write canonical text and provisions. Returns the number of provisions."""
    specs = build_provisions(parsed)
    conn.execute(
        """UPDATE document_version
           SET canonical_text = %s, canonical_sha256 = %s, parser = %s, pages = %s,
               parse_status = 'parsed', parse_error = NULL
           WHERE id = %s""",
        (parsed.text, sha256_text(parsed.text), parsed.parser, parsed.pages, version_id),
    )
    ids: dict[int, UUID] = {}
    for spec in specs:
        row = conn.execute(
            """INSERT INTO provision (version_id, parent_id, ordinal, path, label, heading, level,
                                      char_start, char_end, page)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            (
                version_id,
                ids.get(spec.parent) if spec.parent is not None else None,
                spec.ordinal,
                spec.path,
                spec.label,
                spec.heading,
                spec.level,
                spec.char_start,
                spec.char_end,
                spec.page,
            ),
        ).fetchone()
        assert row is not None
        ids[spec.ordinal] = row["id"]
    config = conn.execute(
        """SELECT CASE WHEN d.language LIKE 'en%%' THEN 'english' WHEN d.language LIKE 'fr%%' THEN 'french'
                       ELSE 'simple' END AS cfg
           FROM document_version v JOIN document d ON d.id = v.document_id WHERE v.id = %s""",
        (version_id,),
    ).fetchone()
    assert config is not None
    for spec in specs:
        own_end = min((specs[c].char_start for c in spec.children), default=spec.char_end)
        conn.execute(
            """INSERT INTO provision_search (provision_id, version_id, ts_config, body)
               VALUES (%s, %s, %s, %s)""",
            (ids[spec.ordinal], version_id, config["cfg"], parsed.text[spec.char_start : own_end]),
        )
    from openepi.infra.extraction import save_all  # here: extraction imports this module

    extracted = save_all(conn, org_id, version_id, parsed.text, specs, ids)
    audit.record(
        conn,
        org_id,
        audit.SYSTEM,
        AuditEvent(
            "document_version.parsed",
            "document_version",
            str(version_id),
            origin=Origin.SOURCE_TEXT,
            data={
                "parser": parsed.parser,
                "provisions": len(specs),
                "chars": len(parsed.text),
                **extracted,
            },
        ),
    )
    return len(specs)


def mark_parse_failed(conn: Conn, version_id: UUID, org_id: UUID, message: str) -> None:
    conn.execute(
        "UPDATE document_version SET parse_status = 'failed', parse_error = left(%s, 1000) WHERE id = %s",
        (message, version_id),
    )
    audit.record(
        conn,
        org_id,
        audit.SYSTEM,
        AuditEvent(
            "document_version.parse_failed",
            "document_version",
            str(version_id),
            data={"error": message[:1000]},
        ),
    )
