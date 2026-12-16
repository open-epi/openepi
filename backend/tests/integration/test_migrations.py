# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
from dataclasses import replace

import pytest

from openepi.infra import migrations
from openepi.infra.db import Conn, connect

pytestmark = pytest.mark.db


def test_reapplying_is_a_no_op(migrated: str) -> None:
    with connect(migrated) as conn:
        assert migrations.apply(conn) == []


def test_edited_migration_is_refused(migrated: str) -> None:
    edited = [replace(m, sql=m.sql + "\n-- edited") for m in migrations.discover()]
    with connect(migrated) as conn, pytest.raises(migrations.MigrationError, match="changed after"):
        migrations.apply(conn, edited)


def test_schema_migration_records_checksums(conn: Conn) -> None:
    rows = conn.execute("SELECT name, checksum FROM schema_migration ORDER BY version").fetchall()
    expected = {m.name: m.checksum for m in migrations.discover()}
    assert {r["name"]: r["checksum"] for r in rows} == expected
