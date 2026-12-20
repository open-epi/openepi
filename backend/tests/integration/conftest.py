# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""An organization with four principals and a running API, for HTTP-level tests."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from openepi.api.app import create_app
from openepi.config import Settings
from openepi.infra import auth
from openepi.infra.blobs import BlobStore
from openepi.infra.db import Conn
from openepi.worker import main as worker


@dataclass
class World:
    client: TestClient
    conn: Conn
    settings: Settings
    org_id: uuid.UUID
    admin: dict[str, str]
    curator: dict[str, str]
    reader: dict[str, str]  # member of "hr"
    outsider: dict[str, str]  # member of "finance" only

    def run_jobs(self) -> list[dict[str, Any]]:
        while worker.run_one(self.conn, self.settings):
            pass
        return self.conn.execute(
            "SELECT kind, status, result FROM job WHERE org_id = %s ORDER BY created_at", (self.org_id,)
        ).fetchall()


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def world(
    conn: Conn, org_id: uuid.UUID, migrated: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[World]:
    settings = Settings(  # type: ignore[call-arg]
        database_url=migrated, storage_path=tmp_path / "files", max_upload_mb=1, worker_id="w-test"
    )
    monkeypatch.setattr(worker, "blob_store", lambda: BlobStore(settings.storage_path))
    hr = auth.create_access_group(conn, org_id, "hr", "Human resources")
    finance = auth.create_access_group(conn, org_id, "finance", "Finance")
    tokens: dict[str, dict[str, str]] = {}
    for handle, roles, group in (
        ("admin", ("admin",), None),
        ("curator", ("policy_owner",), hr),
        ("reader", ("reader",), hr),
        ("outsider", ("reader",), finance),
    ):
        pid = auth.create_principal(conn, org_id, handle, "user", roles)
        if group:
            auth.add_to_group(conn, pid, group)
        tokens[handle] = bearer(auth.create_token(conn, pid, "test"))
    with TestClient(create_app(settings)) as client:
        yield World(client, conn, settings, org_id, **tokens)


def make_source(w: World, name: str = "HR policies", groups: tuple[str, ...] = ("hr",)) -> str:
    r = w.client.post("/v1/sources", json={"name": name, "access_groups": list(groups)}, headers=w.admin)
    assert r.status_code == 201, r.text
    return str(r.json()["id"])
