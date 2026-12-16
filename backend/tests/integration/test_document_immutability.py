# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""The database itself refuses changes to stored versions and provisions."""

from __future__ import annotations

import uuid
from pathlib import Path

import psycopg
import pytest

from openepi.core.documents import ParsedDocument
from openepi.infra import auth, documents
from openepi.infra.blobs import BlobStore
from openepi.infra.db import Conn
from openepi.infra.parsers import parse
from openepi.infra.upload_safety import check_upload
from tests.fixtures.samples import MARKDOWN

pytestmark = pytest.mark.db


@pytest.fixture
def parsed_version(conn: Conn, org_id: uuid.UUID, tmp_path: Path) -> uuid.UUID:
    pid = auth.create_principal(conn, org_id, "admin", "user", ("admin",))
    p = auth.Principal(pid, org_id, "admin", "user", frozenset({"admin"}), frozenset())
    source = documents.create_source(conn, p, "S", "upload", [])
    result = documents.ingest(
        conn, p, BlobStore(tmp_path), source["id"], MARKDOWN, check_upload(MARKDOWN, "a.md", 10**6)
    )
    assert documents.load_for_parse(conn, result.version_id) is not None
    documents.save_parsed(conn, result.version_id, org_id, parse(MARKDOWN, "text/markdown"))
    return result.version_id


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE document_version SET sha256 = repeat('0', 64) WHERE id = %s",
        "UPDATE document_version SET filename = 'other.md' WHERE id = %s",
        "UPDATE document_version SET canonical_text = 'x', canonical_sha256 = repeat('0', 64) WHERE id = %s",
        "UPDATE document_version SET parser = 'other' WHERE id = %s",
        "DELETE FROM document_version WHERE id = %s",
        "UPDATE provision SET char_end = char_end + 1 WHERE version_id = %s",
        "DELETE FROM provision WHERE version_id = %s",
    ],
)
def test_refused(conn: Conn, parsed_version: uuid.UUID, statement: str) -> None:
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match=r"immutable|cannot be deleted"):
        conn.execute(statement, (parsed_version,))


def test_lifecycle_fields_may_change(conn: Conn, parsed_version: uuid.UUID) -> None:
    conn.execute(
        "UPDATE document_version SET status = 'withdrawn', effective_to = current_date WHERE id = %s",
        (parsed_version,),
    )


def test_parse_is_skipped_once_parsed(conn: Conn, parsed_version: uuid.UUID) -> None:
    assert documents.load_for_parse(conn, parsed_version) is None


def test_offsets_outside_text_are_rejected_before_writing(conn: Conn, org_id: uuid.UUID) -> None:
    from openepi.core.documents import Heading, build_provisions

    with pytest.raises(ValueError):
        build_provisions(ParsedDocument("short\n", [Heading(1, "x", 99)], "t"))
