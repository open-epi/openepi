# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Fetching documents from URLs through the API and the worker, and dataset manifests."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

from openepi import cli
from openepi.config import get_settings
from openepi.infra import datasets
from openepi.worker import main as worker
from tests.fixtures.samples import MARKDOWN
from tests.integration.conftest import World, make_source
from tests.support.http_server import Route, Server, serve

pytestmark = pytest.mark.db

PAGE_V1 = b"<!doctype html><html><body><main><h1>Records</h1><p>Keep for 7 years.</p></main></body></html>"
PAGE_V2 = PAGE_V1.replace(b"7 years", b"10 years")


@pytest.fixture
def site() -> Iterator[Server]:
    routes = {
        "/records.html": Route(200, PAGE_V1, {"Content-Type": "text/html"}),
        "/moved": Route(301, headers={"Location": "/records.html"}),
        "/gone": Route(404, b"no"),
        "/image.png": Route(200, b"\x89PNG\r\n\x1a\n\x00\x00"),
        "/records.md": Route(200, MARKDOWN),
    }
    with serve(routes) as srv:
        yield srv


@pytest.fixture
def fetching(world: World, site: Server, monkeypatch: pytest.MonkeyPatch) -> World:
    settings = world.settings.model_copy(
        update={"fetch_allow_networks": ["127.0.0.0/8"], "fetch_allow_ports": [site.port]}
    )
    world.settings = settings
    world.client.app.state.settings = settings  # type: ignore[attr-defined]
    monkeypatch.setattr(worker, "get_settings", lambda: settings)
    return world


def _fetch(w: World, source: str, url: str, headers: dict[str, str] | None = None, **extra: Any) -> Any:
    return w.client.post(
        f"/v1/sources/{source}/documents/from-url", json={"url": url, **extra}, headers=headers or w.curator
    )


def _job(w: World, job_id: str, headers: dict[str, str] | None = None) -> Any:
    return w.client.get(f"/v1/jobs/{job_id}", headers=headers or w.curator)


def test_fetch_creates_a_parsed_version(fetching: World, site: Server) -> None:
    w = fetching
    source = make_source(w)
    r = _fetch(w, source, site.url("/moved"), external_ref="REC-1")
    assert r.status_code == 202, r.text
    job_id = r.json()["job_id"]
    assert _job(w, job_id).json()["status"] == "queued"
    w.run_jobs()
    job = _job(w, job_id).json()
    assert job["status"] == "succeeded" and job["result"]["fetched"] is True
    assert job["result"]["final_url"] == site.url("/records.html")
    version = w.client.get(f"/v1/document-versions/{job['result']['version_id']}", headers=w.reader).json()
    assert version["source_url"] == site.url("/moved") and version["media_type"] == "text/html"
    assert version["parse_status"] == "parsed" and version["filename"] == "records.html"
    actions = {
        r["action"]
        for r in w.conn.execute("SELECT action FROM audit_event WHERE org_id = %s", (w.org_id,)).fetchall()
    }
    assert "document_version.redirected" in actions


def test_refetch_adds_a_version_only_when_bytes_change(fetching: World, site: Server) -> None:
    w = fetching
    source = make_source(w)
    first = _job(w, _fetch(w, source, site.url("/records.html")).json()["job_id"])
    w.run_jobs()
    doc_id = _job(w, first.json()["id"]).json()["result"]["document_id"]

    same = w.client.post(f"/v1/documents/{doc_id}/refetch", headers=w.curator).json()["job_id"]
    w.run_jobs()
    assert _job(w, same).json()["result"]["created"] is False

    site.routes["/records.html"] = Route(200, PAGE_V2, {"Content-Type": "text/html"})
    changed = w.client.post(f"/v1/documents/{doc_id}/refetch", headers=w.curator).json()["job_id"]
    w.run_jobs()
    result = _job(w, changed).json()["result"]
    assert result["created"] is True and result["seq"] == 2 and result["document_id"] == doc_id
    versions = w.client.get(f"/v1/documents/{doc_id}/versions", headers=w.reader).json()
    assert [(v["seq"], v["status"]) for v in versions] == [(1, "superseded"), (2, "current")]


def test_refetch_of_an_uploaded_document_is_a_conflict(fetching: World) -> None:
    w = fetching
    source = make_source(w)
    up = w.client.post(
        f"/v1/sources/{source}/documents", files={"file": ("a.md", MARKDOWN)}, headers=w.curator
    ).json()
    assert w.client.post(f"/v1/documents/{up['document_id']}/refetch", headers=w.curator).status_code == 409
    assert w.client.post(f"/v1/documents/{uuid.uuid4()}/refetch", headers=w.curator).status_code == 404


@pytest.mark.parametrize(
    ("path", "message"), [("/gone", "answered 404"), ("/image.png", "unsupported file type")]
)
def test_permanent_failures_end_the_job_with_a_reason(
    fetching: World, site: Server, path: str, message: str
) -> None:
    w = fetching
    job_id = _fetch(w, make_source(w), site.url(path)).json()["job_id"]
    w.run_jobs()
    job = _job(w, job_id).json()
    assert job["status"] == "succeeded" and job["attempts"] == 1
    assert job["result"]["fetched"] is False and message in job["result"]["error"]


def test_internal_addresses_are_refused_by_default(world: World) -> None:
    source = make_source(world)
    for url in ("http://127.0.0.1/x", "http://169.254.169.254/latest/meta-data/", "file:///etc/passwd"):
        r = _fetch(world, source, url)
        if (
            r.status_code == 202
        ):  # IP literals pass the quick check only if the port is fine; the worker refuses
            world.run_jobs()
            job = _job(world, r.json()["job_id"]).json()
            assert job["result"]["fetched"] is False and "non-public" in job["result"]["error"], url
        else:
            assert r.status_code == 422, url


def test_fetch_requires_a_curator_and_a_visiblemake_source(fetching: World, site: Server) -> None:
    w = fetching
    source = make_source(w)
    assert _fetch(w, source, site.url("/records.html"), headers=w.reader).status_code == 403
    finance = make_source(w, "Finance", ("finance",))
    assert _fetch(w, finance, site.url("/records.html")).status_code == 404
    assert site.hits == []


def test_jobs_are_visible_to_their_creator_and_admins_only(fetching: World, site: Server) -> None:
    w = fetching
    job_id = _fetch(w, make_source(w), site.url("/gone")).json()["job_id"]
    assert _job(w, job_id, w.reader).status_code == 404
    assert _job(w, job_id, w.admin).status_code == 200


def test_access_is_rechecked_when_the_job_runs(fetching: World, site: Server) -> None:
    w = fetching
    job_id = _fetch(w, make_source(w), site.url("/records.html")).json()["job_id"]
    w.conn.execute(
        "UPDATE principal SET roles = '{reader}' WHERE org_id = %s AND handle = 'curator'", (w.org_id,)
    )
    w.run_jobs()
    assert _job(w, job_id, w.admin).json()["result"]["fetched"] is False
    assert site.hits == []


# ------------------------------------------------------------------ dataset manifests


def _manifest(tmp_path: Path, site: Server, **pins: str) -> Path:
    data = {
        "version": 1,
        "source": {"name": "Public policies", "access_groups": ["hr"]},
        "documents": [
            {
                "ref": "records",
                "url": site.url("/records.html"),
                "title": "Records",
                "sha256": pins.get("records"),
            },
            {"ref": "markdown", "url": site.url("/records.md")},
            {"ref": "missing", "url": site.url("/gone")},
        ],
    }
    for d in data["documents"]:  # type: ignore[union-attr]
        if d.get("sha256") is None:
            d.pop("sha256", None)
    path = tmp_path / "manifest.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def test_manifest_validation(tmp_path: Path) -> None:
    bad = tmp_path / "m.yaml"
    for text, message in (
        ("version: 2\nsource: {name: x}\ndocuments: [{ref: a, url: https://e.org/a}]", "version"),
        ("version: 1\nsource: {name: x}\ndocuments: [{ref: a, url: https://e.org/a, extra: 1}]", "extra"),
        (
            "version: 1\nsource: {name: x}\ndocuments: [{ref: a, url: https://e.org/a}, {ref: a, url: https://e.org/b}]",
            "duplicate",
        ),
        ("!!python/object/apply:os.system ['true']", "not valid YAML"),
    ):
        bad.write_text(text)
        with pytest.raises(datasets.ManifestError, match=message):
            datasets.load_manifest(bad)


def test_dataset_fetch_pins_and_detects_changes(
    fetching: World,
    site: Server,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    w = fetching
    slug = w.conn.execute("SELECT slug FROM organization WHERE id = %s", (w.org_id,)).fetchone()["slug"]  # type: ignore[index]
    env = {
        "OPENEPI_DATABASE_URL": w.settings.dsn(),
        "OPENEPI_STORAGE_PATH": str(w.settings.storage_path),
        "OPENEPI_FETCH_ALLOW_NETWORKS": '["127.0.0.0/8"]',
        "OPENEPI_FETCH_ALLOW_PORTS": f"[{site.port}]",
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    get_settings.cache_clear()
    pinned = tmp_path / "pinned.yaml"
    try:
        with pytest.raises(SystemExit) as first:
            cli.main(
                [
                    "dataset",
                    "fetch",
                    str(_manifest(tmp_path, site)),
                    "--org",
                    slug,
                    "--as",
                    "curator",
                    "--pin",
                    str(pinned),
                ]
            )
        assert first.value.code == 1  # "missing" failed
        out = capsys.readouterr().out
        assert (
            "new          records" in out and "new          markdown" in out and "failed       missing" in out
        )
        pins = {d["ref"]: d.get("sha256") for d in yaml.safe_load(pinned.read_text())["documents"]}
        assert pins["records"] == hashlib.sha256(PAGE_V1).hexdigest() and pins["missing"] is None

        # The publisher changes the page: reported, not stored.
        site.routes["/records.html"] = Route(200, PAGE_V2, {"Content-Type": "text/html"})
        with pytest.raises(SystemExit):
            cli.main(["dataset", "fetch", str(pinned), "--org", slug, "--as", "curator"])
        out = capsys.readouterr().out
        assert "changed      records" in out and "unchanged    markdown" in out
        assert (
            w.conn.execute(
                "SELECT count(*) AS n FROM document_version v JOIN document d ON d.id = v.document_id "
                "WHERE d.org_id = %s AND d.external_ref = 'records'",
                (w.org_id,),
            ).fetchone()["n"]
            == 1
        )  # type: ignore[index]

        # Accepting the change stores a new version.
        with pytest.raises(SystemExit):
            cli.main(["dataset", "fetch", str(pinned), "--org", slug, "--as", "curator", "--accept-changed"])
        assert "new_version  records" in capsys.readouterr().out
        # A reader cannot run it.
        with pytest.raises(SystemExit, match="not a curator"):
            cli.main(["dataset", "fetch", str(pinned), "--org", slug, "--as", "reader"])
    finally:
        get_settings.cache_clear()
