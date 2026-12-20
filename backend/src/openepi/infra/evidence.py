# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Evidence records: create, read with context, and verify.

Evidence is visible exactly when its document version is (see infra.documents). Creating
evidence never trusts the caller's quote: the stored quote is always the text read from the
canonical text at the span, and the database re-checks it on insert.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

from openepi import __version__
from openepi.core.evidence import (
    VerificationStatus,
    VersionDates,
    in_effect,
    locate_quote,
    normalize_quote,
    quote_sha256,
)
from openepi.infra.audit import Actor
from openepi.infra.auth import Principal
from openepi.infra.blobs import BlobStore
from openepi.infra.db import Conn
from openepi.infra.documents import _VISIBLE, _scope

CONTEXT_CHARS = 300
MAX_SPAN = 20_000


class EvidenceError(ValueError):
    """The evidence cannot be created; the message is safe to show."""


_VERSION_FOR_EVIDENCE = f"""
    SELECT v.id, v.org_id, v.sha256, v.canonical_text, v.canonical_sha256, v.parse_status
    FROM document_version v JOIN document d ON d.id = v.document_id JOIN source s ON s.id = d.source_id
    WHERE {_VISIBLE} AND v.id = %(id)s"""


def create(
    conn: Conn,
    p: Principal,
    actor: Actor,
    version_id: UUID,
    *,
    char_start: int | None = None,
    char_end: int | None = None,
    quote: str | None = None,
    provision_id: UUID | None = None,
) -> tuple[UUID, bool] | None:
    """Create evidence from a span, or from a quote (optionally searched within a provision).

    Returns (evidence id, created) or None if the version is not visible. The same span of the
    same version always yields the same evidence record.
    """
    version = conn.execute(_VERSION_FOR_EVIDENCE, _scope(p, id=version_id)).fetchone()
    if version is None:
        return None
    text: str | None = version["canonical_text"]
    if text is None:
        raise EvidenceError("the document version has not been parsed yet")
    if quote is not None:
        lo, hi = 0, len(text)
        if provision_id is not None:
            prov = conn.execute(
                "SELECT char_start, char_end FROM provision WHERE id = %s AND version_id = %s",
                (provision_id, version_id),
            ).fetchone()
            if prov is None:
                raise EvidenceError("the provision is not part of this version")
            lo, hi = prov["char_start"], prov["char_end"]
        if char_start is not None or char_end is not None:
            lo, hi = max(lo, char_start or 0), min(hi, char_end if char_end is not None else hi)
        try:
            char_start, char_end = locate_quote(text, quote, lo, hi)
        except LookupError as exc:
            raise EvidenceError(str(exc)) from exc
    if char_start is None or char_end is None:
        raise EvidenceError("give either a quote or both char_start and char_end")
    if not 0 <= char_start < char_end <= len(text):
        raise EvidenceError("the span is outside the document's text")
    if char_end - char_start > MAX_SPAN:
        raise EvidenceError(f"evidence spans at most {MAX_SPAN} characters")
    exact = text[char_start:char_end]
    if not normalize_quote(exact):
        raise EvidenceError("the span contains only whitespace")

    existing = conn.execute(
        "SELECT id FROM evidence WHERE version_id = %s AND char_start = %s AND char_end = %s",
        (version_id, char_start, char_end),
    ).fetchone()
    if existing is not None:
        return existing["id"], False
    innermost = conn.execute(
        """SELECT id FROM provision WHERE version_id = %s AND char_start <= %s AND char_end >= %s
           ORDER BY level DESC, char_start DESC LIMIT 1""",
        (version_id, char_start, char_end),
    ).fetchone()
    row = conn.execute(
        """INSERT INTO evidence (org_id, version_id, provision_id, char_start, char_end, quote, quote_sha256,
                                 version_sha256, canonical_sha256, actor_type, actor_id)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
           ON CONFLICT (version_id, char_start, char_end) DO NOTHING RETURNING id""",
        (
            version["org_id"],
            version_id,
            innermost["id"] if innermost else None,
            char_start,
            char_end,
            exact,
            quote_sha256(exact),
            version["sha256"],
            version["canonical_sha256"],
            actor.type.value,
            actor.id,
        ),
    ).fetchone()
    if row is None:  # created concurrently
        again = conn.execute(
            "SELECT id FROM evidence WHERE version_id = %s AND char_start = %s AND char_end = %s",
            (version_id, char_start, char_end),
        ).fetchone()
        assert again is not None
        return again["id"], False
    return row["id"], True


_EVIDENCE_SELECT = f"""
    SELECT e.id, e.version_id, e.char_start, e.char_end, e.quote, e.quote_sha256, e.version_sha256,
           e.canonical_sha256 AS evidence_canonical_sha256, e.actor_type, e.actor_id, e.created_at,
           d.id AS document_id, d.title AS document_title, d.external_ref,
           v.seq, v.version_label, v.status AS version_status, v.effective_from, v.effective_to,
           v.source_url, v.retrieved_at, v.sha256 AS current_version_sha256, v.canonical_sha256,
           pr.id AS provision_id, pr.path AS provision_path, pr.label AS provision_label,
           pr.heading AS provision_heading, pr.page
    FROM evidence e
    JOIN document_version v ON v.id = e.version_id
    JOIN document d ON d.id = v.document_id
    JOIN source s ON s.id = d.source_id
    LEFT JOIN provision pr ON pr.id = e.provision_id
    WHERE {_VISIBLE} AND e.id = %(id)s"""


def get(conn: Conn, p: Principal, evidence_id: UUID, context: int = CONTEXT_CHARS) -> dict[str, Any] | None:
    row = conn.execute(
        _EVIDENCE_SELECT.replace(
            "FROM evidence e",
            """, substr(v.canonical_text, greatest(e.char_start - %(ctx)s, 0) + 1,
                        e.char_start - greatest(e.char_start - %(ctx)s, 0)) AS context_before,
                 substr(v.canonical_text, e.char_end + 1, %(ctx)s) AS context_after
            FROM evidence e""",
        ),
        _scope(p, id=evidence_id, ctx=max(0, min(context, 2000))),
    ).fetchone()
    return row


def list_for_version(conn: Conn, p: Principal, version_id: UUID) -> list[dict[str, Any]]:
    return conn.execute(
        _EVIDENCE_SELECT.replace("e.id = %(id)s", "e.version_id = %(id)s") + " ORDER BY e.char_start",
        _scope(p, id=version_id),
    ).fetchall()


# ------------------------------------------------------------------ verification


@dataclass(frozen=True)
class Verification:
    evidence_id: UUID
    status: VerificationStatus
    level: int  # highest level passed: 0 none, 1 quote, 2 source, 3 in effect
    quote_matches_span: bool
    text_hash_matches: bool
    source_hash_matches: bool | None  # None when the file is missing
    in_effect: bool | None
    as_of: date | None
    verified_at: datetime
    verifier: str = f"openepi/{__version__}"
    details: list[str] = field(default_factory=list)


def verify(
    conn: Conn, p: Principal, blobs: BlobStore, evidence_id: UUID, as_of: date | None = None
) -> Verification | None:
    """Levels 1-3 from the evidence model: quote integrity, source integrity, temporal validity.

    "verified" means the quoted words are in the stored, unaltered source at the recorded place
    and that version was in effect. It does not mean any claim built on the quote is correct.
    """
    row = conn.execute(
        f"""SELECT e.id, e.char_start, e.char_end, e.quote, e.quote_sha256, e.version_sha256,
                   e.canonical_sha256 AS e_canonical, v.sha256, v.canonical_sha256, v.status,
                   v.effective_from,
                   openepi_effective_until(v.document_id, v.seq, v.effective_to) AS effective_until,
                   substr(v.canonical_text, e.char_start + 1, e.char_end - e.char_start) AS at_span,
                   v.canonical_text
            FROM evidence e JOIN document_version v ON v.id = e.version_id
            JOIN document d ON d.id = v.document_id JOIN source s ON s.id = d.source_id
            WHERE {_VISIBLE} AND e.id = %(id)s""",
        _scope(p, id=evidence_id),
    ).fetchone()
    if row is None:
        return None
    details: list[str] = []

    quote_ok = row["at_span"] == row["quote"] and quote_sha256(row["quote"]) == row["quote_sha256"]
    if not quote_ok:
        details.append("the text at the recorded span is not the recorded quote")
    text = row["canonical_text"] or ""
    text_ok = (
        row["e_canonical"] == row["canonical_sha256"]
        and hashlib.sha256(text.encode("utf-8")).hexdigest() == row["canonical_sha256"]
    )
    if not text_ok:
        details.append("the canonical text no longer matches the hash recorded with the evidence")

    source_ok: bool | None
    if row["version_sha256"] != row["sha256"]:
        source_ok = False
        details.append("the version's file hash differs from the one recorded with the evidence")
    elif not blobs.exists(row["sha256"]):
        source_ok = None
        details.append("the stored source file is missing")
    else:
        source_ok = blobs.verify(row["sha256"])
        if not source_ok:
            details.append("the stored source file no longer matches its SHA-256")

    effect = in_effect(VersionDates(row["status"], row["effective_from"], row["effective_until"]), as_of)
    if effect is False:
        details.append(
            f"the version ({row['status']}) was not in effect {'on ' + str(as_of) if as_of else 'now'}"
        )
    elif effect is None:
        details.append("the version has no effective dates, so whether it was in effect then is unknown")

    if not quote_ok:
        status, level = VerificationStatus.QUOTE_MISMATCH, 0
    elif not text_ok:
        status, level = VerificationStatus.TEXT_ALTERED, 1
    elif source_ok is None:
        status, level = VerificationStatus.SOURCE_MISSING, 1
    elif not source_ok:
        status, level = VerificationStatus.SOURCE_ALTERED, 1
    elif effect is False:
        status, level = VerificationStatus.NOT_IN_EFFECT, 2
    elif effect is None:
        status, level = VerificationStatus.EFFECTIVE_UNKNOWN, 2
    else:
        status, level = VerificationStatus.VERIFIED, 3
    return Verification(
        evidence_id=row["id"],
        status=status,
        level=level,
        quote_matches_span=quote_ok,
        text_hash_matches=text_ok,
        source_hash_matches=source_ok,
        in_effect=effect,
        as_of=as_of,
        verified_at=datetime.now(UTC),
        details=details,
    )
