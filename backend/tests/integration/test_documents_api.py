# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Sources, upload, versions, visibility and the parse job, through the HTTP API."""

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
from tests.fixtures.samples import MARKDOWN, docx_bytes, pdf_bytes, pdf_without_text

pytestmark = pytest.mark.db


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


def _bearer(token: str) -> dict[str, str]:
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
        tokens[handle] = _bearer(auth.create_token(conn, pid, "test"))
    with TestClient(create_app(settings)) as client:
        yield World(client, conn, settings, org_id, **tokens)


def _source(w: World, name: str = "HR policies", groups: tuple[str, ...] = ("hr",)) -> str:
    r = w.client.post("/v1/sources", json={"name": name, "access_groups": list(groups)}, headers=w.admin)
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def _upload(
    w: World, source: str, data: bytes, filename: str, headers: dict[str, str] | None = None, **form: str
) -> Any:
    return w.client.post(
        f"/v1/sources/{source}/documents",
        files={"file": (filename, data, "application/octet-stream")},
        data=form,
        headers=headers if headers is not None else w.curator,
    )


# ------------------------------------------------------------------ authentication and roles


def test_requests_without_a_valid_token_are_refused(world: World) -> None:
    assert world.client.get("/v1/sources").status_code == 401
    bad = world.client.get("/v1/sources", headers=_bearer("oepi_" + "x" * 43))
    assert bad.status_code == 401 and bad.headers["www-authenticate"] == "Bearer"
    assert world.client.get("/v1/me", headers=world.reader).json()["handle"] == "reader"


def test_revoked_and_disabled_tokens_stop_working(world: World) -> None:
    world.conn.execute(
        "UPDATE api_token SET revoked_at = now() WHERE principal_id IN "
        "(SELECT id FROM principal WHERE org_id = %s AND handle = 'reader')",
        (world.org_id,),
    )
    assert world.client.get("/v1/me", headers=world.reader).status_code == 401
    world.conn.execute(
        "UPDATE principal SET disabled = true WHERE org_id = %s AND handle = 'outsider'", (world.org_id,)
    )
    assert world.client.get("/v1/me", headers=world.outsider).status_code == 401


def test_only_tokens_hashes_are_stored(world: World) -> None:
    token = world.admin["Authorization"].removeprefix("Bearer ")
    rows = world.conn.execute("SELECT prefix, token_sha256 FROM api_token").fetchall()
    assert all(token not in (r["prefix"], r["token_sha256"]) for r in rows)


def test_roles(world: World) -> None:
    assert world.client.post("/v1/sources", json={"name": "x"}, headers=world.curator).status_code == 403
    source = _source(world)
    assert _upload(world, source, b"text", "a.txt", headers=world.reader).status_code == 403
    assert _upload(world, source, b"text", "a.txt", headers=world.admin).status_code == 201


def test_source_validation(world: World) -> None:
    _source(world, "Dup")
    r = world.client.post("/v1/sources", json={"name": "Dup"}, headers=world.admin)
    assert r.status_code == 409
    r = world.client.post("/v1/sources", json={"name": "X", "access_groups": ["nope"]}, headers=world.admin)
    assert r.status_code == 422


# ------------------------------------------------------------------ upload and versions


def test_upload_parse_and_read_provisions(world: World) -> None:
    source = _source(world)
    r = _upload(world, source, MARKDOWN, "records.md", external_ref="POL-7", version_label="v1")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["created"] and body["seq"] == 1 and body["job_id"]

    version = world.client.get(f"/v1/document-versions/{body['version_id']}", headers=world.reader).json()
    assert version["parse_status"] == "received" and version["media_type"] == "text/markdown"

    jobs = world.run_jobs()
    assert [(j["kind"], j["status"]) for j in jobs] == [("document.parse", "succeeded")]
    assert jobs[0]["result"]["provisions"] == 6

    version = world.client.get(f"/v1/document-versions/{body['version_id']}", headers=world.reader).json()
    assert version["parse_status"] == "parsed" and version["parser"] == "markdown"
    provisions = world.client.get(
        f"/v1/document-versions/{body['version_id']}/provisions", headers=world.reader
    ).json()
    retention = next(p for p in provisions if p["label"] == "2")
    text = world.client.get(
        f"/v1/document-versions/{body['version_id']}/text",
        params={"start": retention["char_start"], "end": retention["char_end"]},
        headers=world.reader,
    ).json()["text"]
    assert text.startswith("## 2. Retention") and "seven years" in text and "3. Review" not in text


@pytest.mark.parametrize(
    ("make", "name", "parser"), [(docx_bytes, "t.docx", "docx"), (pdf_bytes, "t.pdf", "pdf")]
)
def test_binary_formats_parse_end_to_end(world: World, make: Any, name: str, parser: str) -> None:
    source = _source(world)
    body = _upload(world, source, make(), name).json()
    world.run_jobs()
    version = world.client.get(f"/v1/document-versions/{body['version_id']}", headers=world.reader).json()
    assert version["parse_status"] == "parsed" and version["parser"] == parser


def test_same_bytes_do_not_create_a_new_version(world: World) -> None:
    source = _source(world)
    first = _upload(world, source, MARKDOWN, "a.md").json()
    again = _upload(world, source, MARKDOWN, "renamed.md")
    assert again.status_code == 200
    assert again.json()["version_id"] == first["version_id"] and not again.json()["created"]
    assert again.json()["job_id"] is None


def test_new_bytes_for_the_same_document_supersede_the_old_version(world: World) -> None:
    source = _source(world)
    v1 = _upload(world, source, MARKDOWN, "a.md", external_ref="POL-7").json()
    v2 = _upload(world, source, MARKDOWN + b"\n## 4. New\n\nAdded.\n", "a.md", external_ref="POL-7").json()
    assert v2["document_id"] == v1["document_id"] and v2["seq"] == 2
    versions = world.client.get(f"/v1/documents/{v1['document_id']}/versions", headers=world.reader).json()
    assert [(v["seq"], v["status"]) for v in versions] == [(1, "superseded"), (2, "current")]
    docs = world.client.get(f"/v1/sources/{source}/documents", headers=world.reader).json()
    assert len(docs) == 1 and docs[0]["current_seq"] == 2
    # Re-uploading v1's bytes to the same document returns v1; history is not rewritten.
    back = _upload(world, source, MARKDOWN, "a.md", document_id=v1["document_id"]).json()
    assert back["version_id"] == v1["version_id"] and not back["created"]
    actions = [
        r["action"]
        for r in world.conn.execute(
            "SELECT action FROM audit_event WHERE org_id = %s ORDER BY id", (world.org_id,)
        ).fetchall()
    ]
    assert actions.count("document_version.received") == 2 and "document_version.superseded" in actions


def test_unsafe_and_oversized_uploads_are_refused(world: World) -> None:
    source = _source(world)
    assert _upload(world, source, b"\x89PNG\r\n\x1a\n\x00", "x.png").status_code == 422
    assert _upload(world, source, b"a" * (1024 * 1024 + 1), "big.txt").status_code == 422
    assert list((world.settings.storage_path).glob("*/*")) == []  # refused bytes are never stored


def test_unparseable_document_is_marked_failed_without_retrying(world: World) -> None:
    source = _source(world)
    body = _upload(world, source, pdf_without_text(), "scan.pdf").json()
    jobs = world.run_jobs()
    assert jobs[0]["status"] == "succeeded" and jobs[0]["result"]["parsed"] is False
    version = world.client.get(f"/v1/document-versions/{body['version_id']}", headers=world.reader).json()
    assert version["parse_status"] == "failed" and "no text layer" in version["parse_error"]


# ------------------------------------------------------------------ visibility


def test_documents_are_invisible_outside_the_sources_access_groups(world: World) -> None:
    source = _source(world)
    body = _upload(world, source, MARKDOWN, "a.md").json()
    world.run_jobs()
    o = world.outsider
    assert world.client.get("/v1/sources", headers=o).json() == []
    for path in (
        f"/v1/sources/{source}",
        f"/v1/sources/{source}/documents",
        f"/v1/documents/{body['document_id']}",
        f"/v1/documents/{body['document_id']}/versions",
        f"/v1/document-versions/{body['version_id']}",
        f"/v1/document-versions/{body['version_id']}/provisions",
        f"/v1/document-versions/{body['version_id']}/text",
    ):
        r = world.client.get(path, headers=o)
        assert r.status_code == 404, path
        assert world.client.get(path, headers=world.reader).status_code == 200, path
    # A missing id and an invisible id look the same.
    assert (
        world.client.get(f"/v1/documents/{uuid.uuid4()}", headers=o).json()
        == world.client.get(f"/v1/documents/{body['document_id']}", headers=o).json()
    )
    # A curator cannot upload into a source it cannot see.
    finance_source = _source(world, "Finance", ("finance",))
    assert _upload(world, finance_source, b"x", "x.txt").status_code == 404


def test_source_without_groups_is_admin_only(world: World) -> None:
    source = _source(world, "Restricted", ())
    assert world.client.get(f"/v1/sources/{source}", headers=world.reader).status_code == 404
    assert world.client.get(f"/v1/sources/{source}", headers=world.admin).status_code == 200


def test_text_range_limits(world: World) -> None:
    source = _source(world)
    body = _upload(world, source, MARKDOWN, "a.md").json()
    world.run_jobs()
    url = f"/v1/document-versions/{body['version_id']}/text"
    assert world.client.get(url, params={"start": 5, "end": 5}, headers=world.reader).status_code == 422
    assert world.client.get(url, params={"start": 0, "end": 300_000}, headers=world.reader).status_code == 422
    whole = world.client.get(url, headers=world.reader).json()
    assert whole["start"] == 0 and whole["end"] == len(whole["text"])
