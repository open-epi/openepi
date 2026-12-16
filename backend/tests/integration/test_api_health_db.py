# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
import pytest
from fastapi.testclient import TestClient

from openepi.api.app import create_app
from openepi.config import Settings

pytestmark = pytest.mark.db


def test_health_ok_with_database(migrated: str) -> None:
    app = create_app(Settings(database_url=migrated))  # type: ignore[arg-type]
    with TestClient(app) as client:
        response = client.get("/v1/health")
    assert response.status_code == 200
    assert response.json()["database"] == "ok"
