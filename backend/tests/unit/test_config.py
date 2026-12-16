# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
from openepi.config import Settings


def test_database_url_is_never_printed() -> None:
    settings = Settings(database_url="postgresql://u:s3cret@db:5432/x")  # type: ignore[arg-type]
    assert "s3cret" not in repr(settings)
    assert "s3cret" not in str(settings.model_dump())
    assert settings.dsn().endswith("@db:5432/x")
