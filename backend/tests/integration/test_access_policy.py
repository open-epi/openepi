# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""OpenEPI with and without Open Policy Agent: OPA can refuse or narrow, never widen."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from openepi.infra.opa import OPAClient, OPAConfig
from tests.integration.conftest import World, make_source
from tests.support.fake_opa import FakeOPA, fake_opa

pytestmark = pytest.mark.db

DOC = b"# Leave Policy\n\n## 1. Purpose\n\nEmployees may take leave.\n"


def _upload(w: World, source: str) -> dict[str, Any]:
    r = w.client.post(
        f"/v1/sources/{source}/documents",
        files={"file": ("leave.md", DOC, "text/markdown")},
        data={"title": "Leave Policy"},
        headers=w.admin,
    )
    assert r.status_code in (200, 201, 202), r.text
    w.run_jobs()
    return dict(r.json())


@pytest.fixture
def opa(world: World) -> Iterator[FakeOPA]:
    with fake_opa() as server:
        world.client.app.state.opa = OPAClient(OPAConfig(url=server.url, timeout_seconds=2))  # type: ignore[attr-defined]
        yield server
    world.client.app.state.opa = None  # type: ignore[attr-defined]


def test_without_opa_access_is_decided_by_openepi(world: World) -> None:
    assert world.client.app.state.opa is None  # type: ignore[attr-defined]
    source = make_source(world)
    _upload(world, source)
    assert world.client.get(f"/v1/sources/{source}/documents", headers=world.reader).status_code == 200


def test_opa_sees_the_request_but_never_the_token(world: World, opa: FakeOPA) -> None:
    source = make_source(world)
    r = world.client.get(f"/v1/sources/{source}", params={"x": "1"}, headers=world.reader)
    assert r.status_code == 200
    seen = opa.requests[-1]
    body = seen["body"]["input"]
    assert body["action"] == "get_source" and body["method"] == "GET"
    assert body["route"] == "/v1/sources/{source_id}" and body["path_params"] == {"source_id": source}
    assert body["query"] == {"x": ["1"]}
    assert body["principal"]["handle"] == "reader" and body["principal"]["roles"] == ["reader"]
    assert [g["slug"] for g in body["principal"]["access_groups"]] == ["hr"]
    token = world.reader["Authorization"].removeprefix("Bearer ")
    assert token not in str(seen)


def test_opa_can_refuse_with_a_reason(world: World, opa: FakeOPA) -> None:
    opa.decide = lambda i: {"result": {"allow": i["action"] != "search", "reason": "search is closed"}}
    r = world.client.get("/v1/search", params={"q": "leave"}, headers=world.reader)
    assert r.status_code == 403 and r.json()["detail"] == "search is closed"
    assert world.client.get("/v1/me", headers=world.reader).status_code == 200


def test_opa_can_narrow_groups_and_rls_follows(world: World, opa: FakeOPA) -> None:
    source = make_source(world)
    doc = _upload(world, source)
    url = f"/v1/documents/{doc['document_id']}"
    assert world.client.get(url, headers=world.reader).status_code == 200
    before = world.client.get("/v1/search", params={"q": "leave"}, headers=world.reader)
    assert before.status_code == 200 and before.json() != []
    opa.decide = lambda i: {"result": {"allow": True, "access_groups": []}}
    assert world.client.get(url, headers=world.reader).status_code == 404
    found = world.client.get("/v1/search", params={"q": "leave"}, headers=world.reader)
    assert found.status_code == 200 and found.json() == []


def test_opa_cannot_widen_groups_or_roles(world: World, opa: FakeOPA) -> None:
    source = make_source(world)
    _upload(world, source)
    opa.decide = lambda i: {"result": {"allow": True, "access_groups": ["hr", "finance"], "roles": ["admin"]}}
    # The outsider is in "finance" only: naming "hr" does not add it, and "admin" does not make it one.
    assert world.client.get(f"/v1/sources/{source}/documents", headers=world.outsider).status_code == 404
    r = world.client.post("/v1/sources", json={"name": "x", "access_groups": ["hr"]}, headers=world.outsider)
    assert r.status_code == 403


def test_opa_can_drop_a_role(world: World, opa: FakeOPA) -> None:
    opa.decide = lambda i: {"result": {"allow": True, "roles": ["reader"]}}
    r = world.client.post("/v1/sources", json={"name": "x", "access_groups": ["hr"]}, headers=world.admin)
    assert r.status_code == 403


@pytest.mark.parametrize("problem", ["down", "undefined", "error"])
def test_opa_problems_fail_closed(world: World, opa: FakeOPA, problem: str) -> None:
    if problem == "down":
        world.client.app.state.opa = OPAClient(OPAConfig(url="http://127.0.0.1:9", timeout_seconds=0.5))  # type: ignore[attr-defined]
    elif problem == "undefined":
        opa.decide = lambda i: {}
    else:
        opa.status, opa.raw = 500, b"{}"
    r = world.client.get("/v1/me", headers=world.reader)
    assert r.status_code == 503 and r.json()["detail"] == "access policy decision unavailable"
    assert world.client.get("/v1/health").status_code == 200  # health never asks OPA


def test_unauthenticated_requests_never_reach_opa(world: World, opa: FakeOPA) -> None:
    assert world.client.get("/v1/me").status_code == 401
    assert opa.requests == []


def test_example_policy_with_a_real_opa(world: World) -> None:
    """Runs only when OPENEPI_TEST_OPA_URL points at an OPA serving deploy/opa (CI does this)."""
    import os

    from openepi.infra import auth
    from tests.integration.conftest import bearer

    url = os.environ.get("OPENEPI_TEST_OPA_URL")
    if not url:
        pytest.skip("OPENEPI_TEST_OPA_URL not set")
    confidential = auth.create_access_group(world.conn, world.org_id, "hr-confidential", "HR confidential")
    bot = auth.create_principal(world.conn, world.org_id, "agent", "service", ("reader", "policy_owner"))
    for group in world.conn.execute(
        "SELECT id FROM access_group WHERE org_id = %s AND slug IN ('hr', 'hr-confidential')", (world.org_id,)
    ).fetchall():
        auth.add_to_group(world.conn, bot, group["id"])
    agent = bearer(auth.create_token(world.conn, bot, "test"))
    open_source = make_source(world, "HR policies", ("hr",))
    secret_source = make_source(world, "HR investigations", ("hr-confidential",))
    assert confidential
    world.client.app.state.opa = OPAClient(OPAConfig(url=url))  # type: ignore[attr-defined]
    try:
        assert world.client.get(f"/v1/sources/{open_source}", headers=agent).status_code == 200
        assert world.client.get(f"/v1/sources/{secret_source}", headers=agent).status_code == 404
        r = world.client.post(
            f"/v1/sources/{open_source}/documents",
            files={"file": ("leave.md", DOC, "text/markdown")},
            data={"title": "Leave Policy"},
            headers=agent,
        )
        assert r.status_code == 403 and "service accounts" in r.json()["detail"]
        assert world.client.get(f"/v1/sources/{open_source}", headers=world.curator).status_code == 200
    finally:
        world.client.app.state.opa = None  # type: ignore[attr-defined]
