# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Shared fixtures. Database tests need OPENEPI_TEST_DATABASE_URL pointing at a
disposable database: its public schema is dropped and recreated."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator

import pytest

from openepi.infra import migrations
from openepi.infra.db import Conn, connect

TEST_DSN = os.environ.get("OPENEPI_TEST_DATABASE_URL")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if TEST_DSN:
        return
    skip = pytest.mark.skip(reason="OPENEPI_TEST_DATABASE_URL not set")
    for item in items:
        if "db" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def dsn() -> str:
    assert TEST_DSN is not None
    return TEST_DSN


@pytest.fixture(scope="session")
def migrated(dsn: str) -> str:
    with connect(dsn, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
    with connect(dsn) as conn:
        migrations.apply(conn)
    return dsn


@pytest.fixture
def conn(migrated: str) -> Iterator[Conn]:
    with connect(migrated, autocommit=True) as c:
        yield c


@pytest.fixture
def org_id(conn: Conn) -> uuid.UUID:
    """A fresh organization per test keeps tests independent without truncating tables."""
    slug = f"t-{uuid.uuid4().hex[:12]}"
    row = conn.execute(
        "INSERT INTO organization (slug, name) VALUES (%s, %s) RETURNING id", (slug, "Test org")
    ).fetchone()
    assert row is not None
    return uuid.UUID(str(row["id"]))
