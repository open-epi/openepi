# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Keyword search through the API."""

from __future__ import annotations

from typing import Any

import pytest

from tests.fixtures.samples import MARKDOWN
from tests.integration.conftest import World, make_source

pytestmark = pytest.mark.db


def _upload(w: World, source: str, data: bytes, name: str = "a.md", **form: str) -> dict[str, Any]:
    r = w.client.post(
        f"/v1/sources/{source}/documents", files={"file": (name, data)}, data=form, headers=w.curator
    )
    assert r.status_code in (200, 201), r.text
    return dict(r.json())


def _search(w: World, headers: dict[str, str] | None = None, **params: Any) -> list[dict[str, Any]]:
    r = w.client.get("/v1/search", params=params, headers=headers or w.reader)
    assert r.status_code == 200, r.text
    return list(r.json())


def test_finds_the_provision_that_owns_the_words(world: World) -> None:
    source = make_source(world)
    up = _upload(world, source, MARKDOWN)
    world.run_jobs()
    hits = _search(world, q="kept seven years")
    assert [h["label"] for h in hits] == ["2.1"]  # not the parent "2." or the whole document
    hit = hits[0]
    assert hit["version_id"] == up["version_id"] and "[[kept]]" in hit["snippet"]
    assert hit["heading"] == "2.1 Schedules" and hit["document_title"] == "a.md"
    assert _search(world, q='"seven years" -records') == []  # websearch syntax: exclusion
    assert len(_search(world, q="seven OR annually")) == 1


def test_stemming_and_no_matches(world: World) -> None:
    source = make_source(world)
    _upload(world, source, MARKDOWN)
    world.run_jobs()
    assert [h["label"] for h in _search(world, q="reviews")] == ["3"]  # "Reviewed" stems to "review"
    assert _search(world, q="zebra") == []


def test_only_current_versions_unless_asked(world: World) -> None:
    source = make_source(world)
    _upload(world, source, MARKDOWN, external_ref="R-1", effective_from="2020-01-01")
    v2 = MARKDOWN.replace(b"seven years", b"ten years")
    _upload(world, source, v2, external_ref="R-1", effective_from="2025-01-01")
    world.run_jobs()
    assert _search(world, q="seven years") == []
    assert [h["seq"] for h in _search(world, q="ten years")] == [2]
    old = _search(world, q="seven years", include_superseded="true")
    assert [(h["seq"], h["version_status"]) for h in old] == [(1, "superseded")]
    # As of 2022, v1 was in effect (from 2020) and v2 was not yet.
    assert [h["seq"] for h in _search(world, q="years", as_of="2022-06-01")] == [1, 1]  # 2. Retention + 2.1
    # v1 has no recorded end date, so it ends the day before v2 takes effect.
    assert {h["seq"] for h in _search(world, q="years", as_of="2026-01-01")} == {2}
    assert {h["seq"] for h in _search(world, q="years", as_of="2024-12-31")} == {1}


def test_filters_by_source_and_document(world: World) -> None:
    a = make_source(world, "A")
    b = make_source(world, "B")
    up_a = _upload(world, a, MARKDOWN)
    _upload(world, b, MARKDOWN.replace(b"Intro", b"Other intro"))
    world.run_jobs()
    assert len(_search(world, q="seven")) == 2
    assert [h["source_id"] for h in _search(world, q="seven", source_id=a)] == [a]
    assert [h["document_id"] for h in _search(world, q="seven", document_id=up_a["document_id"])] == [
        up_a["document_id"]
    ]


def test_search_respects_access_groups(world: World) -> None:
    _upload(world, make_source(world), MARKDOWN)
    world.run_jobs()
    assert len(_search(world, q="seven")) == 1
    assert _search(world, world.outsider, q="seven") == []
    assert world.client.get("/v1/search", params={"q": "x"}).status_code == 401


def test_search_input_limits(world: World) -> None:
    for params in ({"q": ""}, {"q": "x" * 501}, {"q": "x", "limit": 51}, {"q": "x", "offset": -1}):
        assert world.client.get("/v1/search", params=params, headers=world.reader).status_code == 422
    # Odd syntax is safe: websearch_to_tsquery never raises on user input.
    assert _search(world, q="!!& | :* (( 'x") == []
