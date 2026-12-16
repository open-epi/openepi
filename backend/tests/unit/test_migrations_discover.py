# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
from pathlib import Path

import pytest

from openepi.infra.migrations import MigrationError, discover


def test_packaged_migrations_are_well_formed() -> None:
    found = discover()
    assert [m.version for m in found] == list(range(1, len(found) + 1))
    assert found[0].name == "0001_foundation.sql"


def test_bad_name_is_refused(tmp_path: Path) -> None:
    (tmp_path / "0001_Bad-Name.sql").write_text("SELECT 1;")
    with pytest.raises(MigrationError, match="badly named"):
        discover(tmp_path)


def test_gap_is_refused(tmp_path: Path) -> None:
    (tmp_path / "0001_a.sql").write_text("SELECT 1;")
    (tmp_path / "0003_c.sql").write_text("SELECT 1;")
    with pytest.raises(MigrationError, match="without gaps"):
        discover(tmp_path)


def test_checksum_depends_on_text(tmp_path: Path) -> None:
    (tmp_path / "0001_a.sql").write_text("SELECT 1;")
    first = discover(tmp_path)[0].checksum
    (tmp_path / "0001_a.sql").write_text("SELECT 2;")
    assert discover(tmp_path)[0].checksum != first
