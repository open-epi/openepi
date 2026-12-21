# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Statement extraction: through the guardrails, quotes checked, runs kept, access enforced."""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
from pydantic import SecretStr

from openepi.config import Settings
from openepi.infra.model_calls import ModelGuard
from openepi.infra.statements import extract_version, load_provisions
from openepi.worker import main as worker
from tests.fixtures.samples import MARKDOWN
from tests.integration.conftest import World, make_source
from tests.integration.test_model_guard import ScriptedLLM
from tests.support.fake_llm import fake_llm_server

pytestmark = pytest.mark.db


def upload(w: World, source: str, body: bytes = MARKDOWN) -> str:
    r = w.client.post(f"/v1/sources/{source}/documents", files={"file": ("a.md", body)}, headers=w.curator)
    assert r.status_code == 201, r.text
    w.run_jobs()
    return str(r.json()["version_id"])


def ref_of(w: World, version: str, phrase: str = "Records must be kept") -> str:
    """The ref the model sees for the provision whose own text contains the phrase."""
    _, provisions = load_provisions(w.conn, uuid.UUID(version))
    [ref] = [p.ref for p in provisions if phrase in p.text]
    return ref


def statement(ref: str, quote: str, kind: str = "obligation", **over: Any) -> dict[str, Any]:
    return {
        "provision": ref, "kind": kind, "quote": quote, "text": f"restated: {quote}", "modality_cue": "must",
        "subject": "staff", "action": "keep", "object": "records",
        "conditions": [], "facets": {"data_categories": [], "thresholds": [], "domains": ["records"]},
    } | over  # fmt: skip


def answer(*statements: dict[str, Any]) -> str:
    return json.dumps({"statements": list(statements)})


def test_extraction_stores_verified_and_unverified_statements(world: World) -> None:
    version = upload(world, make_source(world))
    ref = ref_of(world, version)
    llm = ScriptedLLM([answer(
        statement(ref, "Records must be kept for seven years."),
        statement(ref, "Records must be destroyed after ten years.", kind="prohibition"),
        statement("p999", "Anything."),
    )])  # fmt: skip
    summary = extract_version(
        world.conn, ModelGuard(llm, external=True), uuid.UUID(version), actor_id="user:t"
    )  # type: ignore[arg-type]
    assert summary | {"run_id": None} == {
        "run_id": None, "status": "complete", "batches": 1, "failed_batches": 0,
        "statements": 2, "verified": 1, "dropped": 1, "linked_to_previous": 0,
    }  # fmt: skip
    sent = llm.calls[0]["messages"][0].content
    assert "Records must be kept for seven years." in sent and f'ref="{ref}"' in sent

    body = world.client.get(f"/v1/document-versions/{version}/statements", headers=world.reader).json()
    assert body["run"]["status"] == "complete" and body["run"]["verified"] == 1
    [s] = body["statements"]
    assert s["kind"] == "obligation" and s["quote_verified"] is True
    assert s["origin"] == "ai_extracted" and s["authority"] == "machine_derived_unreviewed"
    assert s["provision_heading"] == "2.1 Schedules"
    text = world.client.get(
        f"/v1/document-versions/{version}/text?start={s['char_start']}&end={s['char_end']}",
        headers=world.reader,
    ).json()["text"]
    assert text == "Records must be kept for seven years."
    call = world.conn.execute("SELECT * FROM model_call WHERE id = %s", (s["model_call_id"],)).fetchone()
    assert call is not None and call["prompt"] == "statements.extract@1" and call["actor_id"] == "user:t"

    every = world.client.get(
        f"/v1/document-versions/{version}/statements?include_unverified=true", headers=world.reader
    ).json()["statements"]
    assert [x["quote_verified"] for x in every] == [True, False]
    assert [x["kind"] for x in world.client.get(
        f"/v1/document-versions/{version}/statements?include_unverified=true&kind=prohibition",
        headers=world.reader,
    ).json()["statements"]] == ["prohibition"]  # fmt: skip

    # Other groups see nothing, not even that the version exists.
    assert (
        world.client.get(f"/v1/document-versions/{version}/statements", headers=world.outsider).status_code
        == 404
    )


def test_a_blocked_run_is_recorded_and_earlier_statements_stay(world: World) -> None:
    source = make_source(world)
    version = upload(world, source)
    ref = ref_of(world, version)
    guard = ModelGuard(
        ScriptedLLM([answer(statement(ref, "Records must be kept for seven years."))]), external=True
    )  # type: ignore[arg-type]
    extract_version(world.conn, guard, uuid.UUID(version), actor_id="user:t")
    world.client.patch(f"/v1/sources/{source}", json={"model_use": "self_hosted"}, headers=world.admin)
    blocked = extract_version(
        world.conn, ModelGuard(ScriptedLLM([]), external=True), uuid.UUID(version), actor_id="user:t"
    )  # type: ignore[arg-type]
    assert blocked["status"] == "blocked" and blocked["statements"] == 0
    body = world.client.get(f"/v1/document-versions/{version}/statements", headers=world.reader).json()
    assert body["run"]["status"] == "complete" and len(body["statements"]) == 1
    runs = world.conn.execute(
        "SELECT status, detail FROM statement_run WHERE version_id = %s ORDER BY created_at", (version,)
    ).fetchall()
    assert [r["status"] for r in runs] == ["complete", "blocked"]
    assert "self-hosted" in runs[1]["detail"]


def test_failed_batches_are_counted(world: World) -> None:
    version = upload(world, make_source(world))
    bad = "not json"
    summary = extract_version(
        world.conn, ModelGuard(ScriptedLLM([bad, bad]), external=True), uuid.UUID(version), actor_id="user:t"
    )  # type: ignore[arg-type]
    assert (summary["status"], summary["failed_batches"], summary["statements"]) == ("failed", 1, 0)


def test_only_curators_queue_extraction_and_it_is_audited(world: World) -> None:
    version = upload(world, make_source(world))
    path = f"/v1/document-versions/{version}/statements"
    assert world.client.post(path, headers=world.reader).status_code == 403
    assert (
        world.client.post(
            f"/v1/document-versions/{uuid.uuid4()}/statements", headers=world.curator
        ).status_code
        == 404
    )
    r = world.client.post(path, headers=world.curator)
    assert r.status_code == 202
    job = world.conn.execute(
        "SELECT kind, payload, max_attempts FROM job WHERE id = %s", (r.json()["job_id"],)
    ).fetchone()
    assert job == {
        "kind": "statements.extract",
        "payload": {"version_id": version, "requested_by": "user:curator"},
        "max_attempts": 1,
    }
    event = world.conn.execute(
        "SELECT actor_id FROM audit_event"
        " WHERE action = 'statements.extraction_requested' AND subject_id = %s",
        (version,),
    ).fetchone()
    assert event == {"actor_id": "user:curator"}


def test_extraction_is_refused_when_generation_is_off(world: World) -> None:
    version = upload(world, make_source(world))
    app: Any = world.client.app
    app.state.settings = world.settings.model_copy(update={"llm_provider": "none"})
    assert (
        world.client.post(f"/v1/document-versions/{version}/statements", headers=world.curator).status_code
        == 409
    )


def test_the_worker_runs_extraction_through_the_claude_adapter(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    version = upload(world, make_source(world))
    ref = ref_of(world, version)
    with fake_llm_server() as fake:
        fake.reply = answer(statement(ref, "Records must be kept for seven years."))
        settings = Settings(  # type: ignore[call-arg]
            database_url=world.settings.database_url, storage_path=world.settings.storage_path,
            llm_provider="anthropic", llm_base_url=fake.base, llm_api_key="test-key",
        )  # fmt: skip
        monkeypatch.setattr(worker, "get_settings", lambda: settings)
        assert (
            world.client.post(
                f"/v1/document-versions/{version}/statements", headers=world.curator
            ).status_code
            == 202
        )
        results = world.run_jobs()
    assert results[-1]["kind"] == "statements.extract" and results[-1]["status"] == "succeeded"
    assert results[-1]["result"]["verified"] == 1
    sent = fake.requests[-1]["body"]
    assert sent["output_config"]["format"]["type"] == "json_schema"
    assert "Records must be kept for seven years." in sent["messages"][0]["content"]
    assert "Records must be kept" not in sent["system"]


def test_parse_can_queue_extraction(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = world.settings.model_copy(update={"statements_on_parse": True, "llm_provider": "none"})
    monkeypatch.setattr(worker, "get_settings", lambda: settings)
    upload(world, make_source(world))
    kinds = [
        r["kind"]
        for r in world.conn.execute("SELECT kind FROM job WHERE org_id = %s", (world.org_id,)).fetchall()
    ]
    assert "statements.extract" not in kinds  # generation off: nothing queued
    with fake_llm_server() as fake:
        fake.reply = answer()
        settings = world.settings.model_copy(
            update={
                "statements_on_parse": True,
                "llm_base_url": fake.base,
                "llm_api_key": SecretStr("test-key"),
            }
        )
        monkeypatch.setattr(worker, "get_settings", lambda: settings)
        world.client.post(
            f"/v1/sources/{make_source(world, 'Other')}/documents",
            files={"file": ("b.md", b"# B\n\nStaff must sign in before work.\n")},
            headers=world.admin,
        )
        world.run_jobs()
    [row] = world.conn.execute(
        "SELECT status, result FROM job WHERE org_id = %s AND kind = 'statements.extract'", (world.org_id,)
    ).fetchall()
    assert row["status"] == "succeeded" and row["result"]["status"] == "complete"
    assert len(fake.requests) == 1
