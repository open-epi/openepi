# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Semantic and hybrid search with an OpenAI-compatible embedding server (a fake one)."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from openepi import cli
from openepi.config import get_settings
from openepi.worker import main as worker
from tests.fixtures.samples import MARKDOWN
from tests.integration.conftest import World, make_source
from tests.support.fake_embeddings import FakeEmbeddings, fake_embedding_server

pytestmark = pytest.mark.db


@pytest.fixture
def embedder() -> Iterator[FakeEmbeddings]:
    with fake_embedding_server() as srv:
        yield srv


@pytest.fixture
def semantic(world: World, embedder: FakeEmbeddings, monkeypatch: pytest.MonkeyPatch) -> World:
    settings = world.settings.model_copy(
        update={
            "embeddings_url": embedder.url,
            "embeddings_model": "fake-1",
            "embeddings_query_instruction": "",
        }
    )
    world.settings = settings
    world.client.app.state.settings = settings  # type: ignore[attr-defined]
    monkeypatch.setattr(worker, "get_settings", lambda: settings)
    return world


def _upload(w: World, data: bytes = MARKDOWN) -> dict[str, Any]:
    source = make_source(w)
    body = w.client.post(f"/v1/sources/{source}/documents", files={"file": ("a.md", data)}, headers=w.curator)
    return dict(body.json())


def _search(w: World, headers: dict[str, str] | None = None, status: int = 200, **params: Any) -> Any:
    r = w.client.get("/v1/search", params=params, headers=headers or w.reader)
    assert r.status_code == status, r.text
    return r.json()


def test_parse_queues_embedding_and_semantic_search_finds_meaning(semantic: World) -> None:
    w = semantic
    _upload(w)
    jobs = w.run_jobs()
    assert [(j["kind"], j["status"]) for j in jobs] == [
        ("document.parse", "succeeded"),
        ("document.embed", "succeeded"),
    ]
    assert jobs[1]["result"] == {"embedded": 6, "model": "fake-1"}
    # No word in common with "2. Retention" or "Records must be kept for seven years.",
    # but the same concepts (retain, year).
    assert _search(w, q="retained annually", mode="keyword") == []
    hits = _search(w, q="retained annually", mode="semantic")
    assert [h["label"] for h in hits[:2]] == ["2", "2.1"]
    assert all(h["matched_by"] == "semantic" for h in hits)
    assert "kept" in hits[1]["snippet"]


def test_auto_mode_is_hybrid_and_fuses_both_lists(semantic: World) -> None:
    w = semantic
    _upload(w)
    w.run_jobs()
    hits = _search(w, q="records kept")
    assert hits[0]["label"] == "2.1" and hits[0]["matched_by"] == "both"
    assert hits == sorted(hits, key=lambda h: -h["rank"])


def test_semantic_search_respects_access_groups(semantic: World) -> None:
    _upload(semantic)
    semantic.run_jobs()
    assert _search(semantic, semantic.outsider, q="retained annually", mode="semantic") == []


def test_without_configuration_search_is_keyword_only(world: World) -> None:
    _upload(world)
    jobs = world.run_jobs()
    assert [j["kind"] for j in jobs] == ["document.parse"]  # nothing queued for embedding
    assert all(h["matched_by"] == "keyword" for h in _search(world, q="kept"))
    _search(world, q="kept", mode="semantic", status=422)


def test_embedding_server_down(semantic: World, embedder: FakeEmbeddings) -> None:
    w = semantic
    _upload(w)
    embedder.fail_with = 503
    jobs = w.run_jobs()
    embed = next(
        j
        for j in w.conn.execute(
            "SELECT kind, status, attempts, error FROM job WHERE org_id = %s", (w.org_id,)
        ).fetchall()
        if j["kind"] == "document.embed"
    )
    assert embed["status"] == "queued" and "answered 503" in embed["error"]  # retried later with backoff
    assert jobs  # parse still succeeded
    hits = _search(w, q="kept")  # hybrid falls back to keyword
    assert hits and all(h["matched_by"] == "keyword" for h in hits)
    _search(w, q="kept", mode="semantic", status=503)


def test_backfill_queues_versions_without_embeddings(
    world: World,
    embedder: FakeEmbeddings,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _upload(world)
    world.run_jobs()  # parsed before embeddings were configured
    monkeypatch.setenv("OPENEPI_DATABASE_URL", world.settings.dsn())
    monkeypatch.setenv("OPENEPI_EMBEDDINGS_URL", embedder.url)
    monkeypatch.setenv("OPENEPI_EMBEDDINGS_MODEL", "fake-1")
    get_settings.cache_clear()
    try:
        with pytest.raises(SystemExit) as done:
            cli.main(["embed", "backfill"])
        assert done.value.code == 0
        assert "queued" in capsys.readouterr().out
        monkeypatch.setattr(worker, "get_settings", get_settings)
        world.run_jobs()
        n = world.conn.execute(
            "SELECT count(*) AS n FROM provision_embedding e JOIN document_version v ON v.id = e.version_id "
            "WHERE v.org_id = %s AND e.model = 'fake-1'",
            (world.org_id,),
        ).fetchone()
        assert n is not None and n["n"] == 6
    finally:
        get_settings.cache_clear()
