# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Sources' model rules, the model call log and usage over HTTP."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from openepi.core.prompts import Material
from openepi.infra.model_calls import Input, ModelGuard
from tests.integration.conftest import World, make_source
from tests.integration.test_model_guard import GOOD, PROMPT, ScriptedLLM

pytestmark = pytest.mark.db


def test_sources_carry_a_model_rule_that_only_admins_change(world: World) -> None:
    src = make_source(world)
    assert world.client.get(f"/v1/sources/{src}", headers=world.reader).json()["model_use"] == "any"

    for who in (world.reader, world.curator):
        r = world.client.patch(f"/v1/sources/{src}", json={"model_use": "none"}, headers=who)
        assert r.status_code == 403
    r = world.client.patch(f"/v1/sources/{src}", json={"model_use": "self_hosted"}, headers=world.admin)
    assert r.status_code == 200 and r.json()["model_use"] == "self_hosted"
    assert (
        world.client.patch(f"/v1/sources/{src}", json={"model_use": "cloud"}, headers=world.admin).status_code
        == 422
    )
    assert (
        world.client.patch(
            f"/v1/sources/{uuid.uuid4()}", json={"model_use": "none"}, headers=world.admin
        ).status_code
        == 404
    )

    [event] = world.conn.execute(
        "SELECT actor_id, data FROM audit_event"
        " WHERE action = 'source.model_use_changed' AND subject_id = %s",
        (src,),
    ).fetchall()
    assert event == {"actor_id": "user:admin", "data": {"from": "any", "to": "self_hosted"}}

    r = world.client.post(
        "/v1/sources", json={"name": "Board", "access_groups": [], "model_use": "none"}, headers=world.admin
    )
    assert r.json()["model_use"] == "none"


def test_the_install_default_applies_to_new_sources(world: World) -> None:
    app: Any = world.client.app
    app.state.settings = world.settings.model_copy(update={"source_model_use_default": "self_hosted"})
    src = make_source(world)
    assert world.client.get(f"/v1/sources/{src}", headers=world.admin).json()["model_use"] == "self_hosted"


def test_admins_read_the_log_and_usage(world: World) -> None:
    src = make_source(world)
    ModelGuard(ScriptedLLM([GOOD]), external=True).run(
        world.conn,
        org_id=world.org_id,
        actor_id="system:test",
        prompt=PROMPT,
        task="t",
        inputs=[Input(uuid.UUID(src), Material("provision", "provision:1", "x"))],
    )
    for path in ("/v1/model-calls", "/v1/model-usage"):
        assert world.client.get(path, headers=world.reader).status_code == 403
    [call] = world.client.get("/v1/model-calls", headers=world.admin).json()
    assert call["prompt"] == "test.summarize@1" and call["outcome"] == "ok"
    assert call["source_ids"] == [src] and call["input_refs"] == ["provision:1"]
    assert world.client.get("/v1/model-calls?outcome=error", headers=world.admin).json() == []
    usage = world.client.get("/v1/model-usage", headers=world.admin).json()
    assert usage["calls"] == 1 and usage["input_tokens"] == 1000 and usage["monthly_token_budget"] is None
