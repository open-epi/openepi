# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Scoped API tokens (E9.3): limits that only narrow, expiry, self-service, revocation."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from openepi import cli
from openepi.config import get_settings
from openepi.infra import accounts, admin, auth
from openepi.infra.admin import CLI
from openepi.infra.db import Conn
from tests.integration.conftest import World, bearer, make_source

pytestmark = pytest.mark.db


def _pid(w: World, handle: str) -> uuid.UUID:
    row = w.conn.execute(
        "SELECT id FROM principal WHERE org_id = %s AND handle = %s", (w.org_id, handle)
    ).fetchone()
    assert row is not None
    return uuid.UUID(str(row["id"]))


def _make(w: World, headers: dict[str, str], **body: Any) -> Any:
    return w.client.post("/v1/tokens", json={"name": "script", "expires_in_days": 7} | body, headers=headers)


def _me(w: World, headers: dict[str, str]) -> Any:
    return w.client.get("/v1/me", headers=headers)


def test_a_token_limited_to_reader_cannot_act_as_admin(world: World) -> None:
    w = world
    r = _make(w, w.admin, roles=["reader"])
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["roles"] == ["reader"] and body["token"].startswith("oepi_")
    scoped = bearer(body["token"])
    assert _me(w, scoped).json()["roles"] == ["reader"]
    refused = w.client.post("/v1/sources", json={"name": "x", "access_groups": ["hr"]}, headers=scoped)
    assert refused.status_code == 403
    assert (
        w.client.post("/v1/sources", json={"name": "x", "access_groups": ["hr"]}, headers=w.admin).status_code
        == 201
    )


def test_a_token_limited_to_one_group_sees_only_that_groups_sources(world: World) -> None:
    w = world
    pid = _pid(w, "reader")
    auth.add_to_group(w.conn, pid, admin.group_id(w.conn, w.org_id, "finance"))
    make_source(w, "HR policies", ("hr",))
    make_source(w, "Finance policies", ("finance",))
    r = _make(w, w.reader, access_groups=["finance"])
    assert r.status_code == 201, r.text
    scoped = bearer(r.json()["token"])
    names = {s["name"] for s in w.client.get("/v1/sources", headers=scoped).json()}
    assert names == {"Finance policies"}
    assert {s["name"] for s in w.client.get("/v1/sources", headers=w.reader).json()} == {
        "HR policies",
        "Finance policies",
    }


def test_a_token_can_never_have_more_than_its_maker(world: World) -> None:
    w = world
    assert _make(w, w.reader, roles=["admin"]).status_code == 403
    assert _make(w, w.reader, access_groups=["finance"]).status_code == 403  # not reader's group
    assert _make(w, w.reader, access_groups=["no-such-group"]).status_code == 403
    assert _make(w, w.reader, expires_in_days=10_000).status_code == 403
    assert _make(w, w.reader, expires_in_days=0).status_code == 422

    # A narrowed token makes only tokens as narrow: omitted roles mean "what I have now".
    # An administrator's token limited to "reviewer" cannot make a policy owner's token.
    narrow = bearer(_make(w, w.admin, roles=["reviewer"]).json()["token"])
    child = _make(w, narrow, expires_in_days=1)
    assert child.status_code == 201 and child.json()["roles"] == ["reviewer"]
    assert _make(w, narrow, roles=["policy_owner"], expires_in_days=1).status_code == 403
    assert _make(w, narrow, roles=["admin"], expires_in_days=1).status_code == 403


def test_a_token_may_not_outlive_the_token_that_made_it(world: World) -> None:
    w = world
    accounts.set_password(w.conn, _pid(w, "reader"), "correct horse battery staple", CLI)
    slug = w.conn.execute("SELECT slug FROM organization WHERE id = %s", (w.org_id,)).fetchone()
    assert slug is not None
    session = w.client.post(
        "/v1/auth/sign-in",
        json={"org": slug["slug"], "handle": "reader", "password": "correct horse battery staple"},
    ).json()["token"]
    r = _make(w, bearer(session), expires_in_days=2)  # the session lasts 12 hours
    assert r.status_code == 403 and "outlive" in r.json()["detail"]


def test_scopes_only_narrow_and_follow_the_owner(world: World) -> None:
    w = world
    pid = _pid(w, "reader")
    # An operator can write any limit, but a limit never grants a role the principal lacks.
    granted = auth.create_token(w.conn, pid, "odd", roles=["admin", "reader"])
    assert _me(w, bearer(granted)).json()["roles"] == ["reader"]
    # A principal that loses a role loses it on every token at once.
    w.conn.execute("UPDATE principal SET roles = '{}' WHERE id = %s", (pid,))
    assert _me(w, bearer(granted)).json()["roles"] == []


def test_people_list_and_revoke_only_their_own_tokens(world: World) -> None:
    w = world
    made = _make(w, w.reader, name="nightly export").json()
    listed = w.client.get("/v1/tokens", headers=w.reader).json()
    assert [t["name"] for t in listed][:1] == ["nightly export"]
    assert all("token" not in t for t in listed)
    assert listed[0]["made_by_api"] is True and listed[-1]["made_by_api"] is False

    assert w.client.delete(f"/v1/tokens/{made['id']}", headers=w.outsider).status_code == 404
    assert _me(w, bearer(made["token"])).status_code == 200
    assert w.client.delete(f"/v1/tokens/{made['id']}", headers=w.reader).status_code == 204
    assert _me(w, bearer(made["token"])).status_code == 401
    actions = [
        r["action"]
        for r in w.conn.execute(
            "SELECT action FROM audit_event WHERE org_id = %s AND action LIKE 'api_token.%%' ORDER BY id",
            (w.org_id,),
        ).fetchall()
    ]
    assert actions == ["api_token.created", "api_token.revoked"]


@pytest.fixture
def env(migrated: str, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("OPENEPI_DATABASE_URL", migrated)
    get_settings.cache_clear()
    yield migrated
    get_settings.cache_clear()


def test_operators_make_scoped_expiring_tokens_and_list_them(
    env: str, conn: Conn, capsys: pytest.CaptureFixture[str]
) -> None:
    slug = f"o-{uuid.uuid4().hex[:8]}"
    cli.main(["bootstrap", "--org", slug, "--name", "Example", "--admin", "root"])
    capsys.readouterr()
    cli.main(
        ["token", "create", "--org", slug, "--handle", "root", "--name", "ci",
         "--role", "reader", "--expires-days", "30"]
    )  # fmt: skip
    token = capsys.readouterr().out.strip()
    p = auth.authenticate(conn, token)
    assert p is not None and p.roles == frozenset({"reader"}) and p.token_expires_at is not None

    cli.main(["token", "list", "--org", slug, "--handle", "root"])
    out = capsys.readouterr().out
    assert token not in out
    assert "ci  issued  reader  all groups  expires 20" in out
    assert "bootstrap  issued  all roles  all groups  expires never  active" in out
