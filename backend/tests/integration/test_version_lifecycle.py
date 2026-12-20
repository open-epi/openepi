# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Editing a version's label, effective dates and status (backlog E1.5)."""

from __future__ import annotations

from typing import Any

import pytest

from tests.fixtures.samples import MARKDOWN
from tests.integration.conftest import World, make_source

pytestmark = pytest.mark.db


def _two_versions(w: World) -> tuple[dict[str, Any], dict[str, Any]]:
    source = make_source(w)
    files = {"file": ("r.md", MARKDOWN)}
    v1 = w.client.post(
        f"/v1/sources/{source}/documents", files=files, data={"external_ref": "R"}, headers=w.curator
    )
    files = {"file": ("r.md", MARKDOWN.replace(b"seven years", b"ten years"))}
    v2 = w.client.post(
        f"/v1/sources/{source}/documents", files=files, data={"external_ref": "R"}, headers=w.curator
    )
    w.run_jobs()
    return v1.json(), v2.json()


def _patch(w: World, version_id: str, body: dict[str, Any], headers: dict[str, str] | None = None) -> Any:
    return w.client.patch(f"/v1/document-versions/{version_id}", json=body, headers=headers or w.curator)


def _search(w: World, **params: Any) -> list[int]:
    r = w.client.get("/v1/search", params=params, headers=w.reader)
    assert r.status_code == 200, r.text
    return sorted(h["seq"] for h in r.json())


def test_effective_dates_drive_as_of_search(world: World) -> None:
    v1, v2 = _two_versions(world)
    assert _patch(world, v1["version_id"], {"effective_from": "2020-01-01"}).status_code == 200
    r = _patch(world, v2["version_id"], {"effective_from": "2025-01-01", "version_label": "2025"})
    assert r.status_code == 200 and r.json()["version_label"] == "2025"
    assert _search(world, q="seven", as_of="2024-06-01") == [1]
    assert _search(world, q="ten", as_of="2024-06-01") == []
    assert _search(world, q="ten", as_of="2025-06-01") == [2]
    # an explicit end date wins over the implied one
    assert _patch(world, v1["version_id"], {"effective_to": "2022-12-31"}).status_code == 200
    assert _search(world, q="seven", as_of="2024-06-01") == []
    # null clears a field; fields not sent are left alone
    r = _patch(world, v1["version_id"], {"effective_to": None})
    assert r.json()["effective_to"] is None and r.json()["effective_from"] == "2020-01-01"


def test_making_an_old_version_current_supersedes_the_other(world: World) -> None:
    v1, v2 = _two_versions(world)
    r = _patch(world, v1["version_id"], {"status": "current"})
    assert r.status_code == 200 and r.json()["status"] == "current"
    versions = world.client.get(f"/v1/documents/{v1['document_id']}/versions", headers=world.reader).json()
    assert {v["seq"]: v["status"] for v in versions} == {1: "current", 2: "superseded"}
    assert _search(world, q="seven") == [1] and _search(world, q="ten") == []
    events = world.conn.execute(
        """SELECT action, subject_id, data FROM audit_event
           WHERE org_id = %s
             AND action IN ('document_version.lifecycle_changed', 'document_version.superseded')
           ORDER BY id""",
        (world.org_id,),
    ).fetchall()
    changed = [e for e in events if e["action"] == "document_version.lifecycle_changed"]
    assert changed[-1]["data"] == {"before": {"status": "superseded"}, "after": {"status": "current"}}
    assert any(
        e["subject_id"] == v2["version_id"] for e in events if e["action"] == "document_version.superseded"
    )


def test_withdrawn_versions_leave_search(world: World) -> None:
    _, v2 = _two_versions(world)
    assert _patch(world, v2["version_id"], {"status": "withdrawn"}).status_code == 200
    assert _search(world, q="ten") == []
    assert _search(world, q="seven") == []  # withdrawing does not bring the old version back


def test_invalid_changes_are_refused(world: World) -> None:
    v1, _ = _two_versions(world)
    vid = v1["version_id"]
    assert (
        _patch(world, vid, {"effective_from": "2025-01-01", "effective_to": "2024-01-01"}).status_code == 422
    )
    assert _patch(world, vid, {"sha256": "0" * 64}).status_code == 422  # not a lifecycle field
    assert _patch(world, vid, {"status": None}).status_code == 422
    assert _patch(world, vid, {"status": "archived"}).status_code == 422


def test_only_curators_who_can_see_it(world: World) -> None:
    v1, _ = _two_versions(world)
    assert _patch(world, v1["version_id"], {"version_label": "x"}, world.reader).status_code == 403
    finance = make_source(world, "Finance", ("finance",))
    up = world.client.post(
        f"/v1/sources/{finance}/documents", files={"file": ("f.md", b"# F\n\nx.\n")}, headers=world.admin
    ).json()
    assert _patch(world, up["version_id"], {"version_label": "x"}).status_code == 404  # curator is in hr only
    assert _patch(world, up["version_id"], {"version_label": "x"}, world.admin).status_code == 200
