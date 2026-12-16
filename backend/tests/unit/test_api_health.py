# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi.testclient import TestClient

from openepi.api.app import SECURITY_HEADERS, create_app
from openepi.config import Settings


class _BrokenPool:
    @contextmanager
    def connection(self, timeout: float | None = None) -> Iterator[Any]:
        raise OSError("connection refused")
        yield  # pragma: no cover


def _client() -> TestClient:
    return TestClient(create_app(Settings(env="test"), pool=_BrokenPool()))  # type: ignore[arg-type]


def test_health_reports_unavailable_database_without_details() -> None:
    with _client() as client:
        response = client.get("/v1/health")
    assert response.status_code == 503
    body = response.json()
    assert body == {"status": "degraded", "version": body["version"], "database": "unavailable"}
    assert "refused" not in response.text


def test_security_headers_are_set() -> None:
    with _client() as client:
        response = client.get("/v1/health")
    for name, value in SECURITY_HEADERS.items():
        assert response.headers[name] == value


def test_openapi_is_versioned() -> None:
    with _client() as client:
        spec = client.get("/v1/openapi.json").json()
    assert "/v1/health" in spec["paths"]
    assert spec["info"]["license"]["identifier"] == "AGPL-3.0-only"
