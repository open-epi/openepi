# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Assessments: candidates the asker may see, cite-by-ref, verified quotes, computed outcomes."""

from __future__ import annotations

import json
import uuid
from datetime import date
from typing import Any

import psycopg
import pytest

from openepi.config import Settings
from openepi.core.assessment import AUTHORITY_NOTICE
from openepi.infra import assessments
from openepi.infra.auth import load_principal
from openepi.infra.model_calls import ModelGuard
from openepi.worker import main as worker
from tests.fixtures.samples import MARKDOWN
from tests.integration.conftest import World, make_source
from tests.integration.test_model_guard import ScriptedLLM
from tests.support.fake_llm import fake_llm_server

pytestmark = pytest.mark.db

TRAVEL = b"""# Travel Policy

## 1. Booking

Staff must book flights through the travel desk. Approval is set out in section 2.

## 2. Approval

A manager signs off before any purchase is made.
"""

QUESTION = "How long do we keep records?"


@pytest.fixture(autouse=True)
def no_real_model(world: World, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Jobs these tests queue never reach a real model, here or in later tests."""
    off = world.settings.model_copy(update={"llm_provider": "none"})
    monkeypatch.setattr(worker, "get_settings", lambda: off)
    yield
    monkeypatch.setattr(worker, "get_settings", lambda: off)
    world.run_jobs()


def upload(w: World, source: str, body: bytes = MARKDOWN, name: str = "a.md") -> str:
    r = w.client.post(f"/v1/sources/{source}/documents", files={"file": (name, body)}, headers=w.curator)
    assert r.status_code == 201, r.text
    w.run_jobs()
    return str(r.json()["version_id"])


def ask(w: World, headers: dict[str, str], question: str = QUESTION, **extra: Any) -> uuid.UUID:
    r = w.client.post("/v1/assessments", json={"question": question} | extra, headers=headers)
    assert r.status_code == 202, r.text
    return uuid.UUID(r.json()["assessment_id"])


def refs(w: World, assessment_id: uuid.UUID) -> dict[str, str]:
    """Phrase-free view of the candidates the model will see: their ref by provision heading."""
    a = w.conn.execute("SELECT * FROM assessment WHERE id = %s", (assessment_id,)).fetchone()
    assert a is not None
    p = load_principal(w.conn, a["principal_id"])
    assert p is not None
    found, _ = assessments.candidates(w.conn, p, f"{a['question']}\n{a['situation'] or ''}", a["as_of"])
    return {c["heading"]: c["ref"] for c in found}


def item(ref: str, quote: str, **over: Any) -> dict[str, Any]:
    return {
        "candidate": ref, "quote": quote, "applicability": "applies", "statement_kind": "obligation",
        "text": "Records are kept for seven years.", "responsible_actor": None, "conditions": [],
        "missing_facts": [], "contradicted_by_situation": False,
    } | over  # fmt: skip


def answer(*items: dict[str, Any], flags: list[str] | None = None, conflicts: Any = ()) -> str:
    return json.dumps({
        "summary": "Records are kept for seven years.", "items": list(items),
        "potential_conflicts": list(conflicts), "interpretation_flags": flags or [],
    })  # fmt: skip


def run(w: World, assessment_id: uuid.UUID, llm: ScriptedLLM) -> dict[str, Any]:
    guard = ModelGuard(llm, external=True)  # type: ignore[arg-type]
    return assessments.run(w.conn, guard, assessment_id)


def test_a_verified_answer_is_stored_and_shown_only_to_the_asker(world: World) -> None:
    upload(world, make_source(world))
    aid = ask(world, world.reader)
    ref = refs(world, aid)["2.1 Schedules"]
    llm = ScriptedLLM([answer(item(ref, "Records must be kept for seven years."))])
    assert run(world, aid, llm)["outcome"] == "supported"

    sent = llm.calls[0]["messages"][0].content
    assert QUESTION in sent and "Records must be kept for seven years." in sent and f'ref="{ref}"' in sent

    body = world.client.get(f"/v1/assessments/{aid}", headers=world.reader).json()
    assert body["status"] == "done" and body["outcome"] == "supported"
    assert body["authority_notice"] == AUTHORITY_NOTICE
    env = body["result"]
    assert env["verification"] == {"all_citations_verified": True, "unverified_items_removed": 0}
    [found] = env["items"]
    assert found["origin"] == "ai_interpretation" and found["review_state"] == "unreviewed"
    [evidence] = found["evidence"]
    assert evidence["quote"] == "Records must be kept for seven years."
    assert evidence["provision_heading"] == "2.1 Schedules"
    text = world.client.get(
        f"/v1/document-versions/{evidence['version_id']}/text"
        f"?start={evidence['char_start']}&end={evidence['char_end']}",
        headers=world.reader,
    ).json()["text"]
    assert text == evidence["quote"]
    assert env["provenance"]["prompt"] == "assess.situation@1"
    assert [s["document_title"] for s in env["sources_considered"]] == ["a.md"]
    stored = world.conn.execute("SELECT * FROM finding WHERE assessment_id = %s", (aid,)).fetchall()
    assert [str(f["id"]) for f in stored] == [found["finding_id"]]

    # Only the asker and administrators: a colleague in the same group, or anyone else, gets 404.
    assert world.client.get(f"/v1/assessments/{aid}", headers=world.admin).status_code == 200
    for other in (world.curator, world.outsider):
        assert world.client.get(f"/v1/assessments/{aid}", headers=other).status_code == 404


def test_forged_refs_and_unverified_quotes_are_removed_and_need_review(world: World) -> None:
    upload(world, make_source(world))
    aid = ask(world, world.reader)
    ref = refs(world, aid)["2.1 Schedules"]
    llm = ScriptedLLM([answer(
        item(ref, "Records must be kept for seven years."),
        item(ref, "Records must be kept for ten years."),
        item("c999", "Records must be kept for seven years."),
    )])  # fmt: skip
    assert run(world, aid, llm)["outcome"] == "human_review_required"
    env = world.client.get(f"/v1/assessments/{aid}", headers=world.reader).json()["result"]
    assert len(env["items"]) == 1
    assert env["verification"] == {"all_citations_verified": False, "unverified_items_removed": 2}
    reasons = [r["reason"] for r in env["human_review_required"]]
    assert reasons[0].startswith("2 proposed item(s) were removed")
    assert "cited provisions that were not among the candidates" in reasons[1]


def test_missing_facts_make_it_conditional_and_are_listed(world: World) -> None:
    upload(world, make_source(world))
    aid = ask(world, world.reader, situation="We hold old payroll files.")
    ref = refs(world, aid)["2.1 Schedules"]
    llm = ScriptedLLM([answer(item(ref, "Records must be kept for seven years.",
                                   missing_facts=["How old are the files?"]))])  # fmt: skip
    assert run(world, aid, llm)["outcome"] == "conditional"
    env = world.client.get(f"/v1/assessments/{aid}", headers=world.reader).json()["result"]
    [missing] = env["missing_information"]
    assert missing["fact"] == "How old are the files?"
    assert missing["needed_for"] == [env["items"][0]["finding_id"]]
    assert env["situation"] == "We hold old payroll files."


def test_conflicts_count_only_between_verified_items(world: World) -> None:
    upload(world, make_source(world))
    aid = ask(world, world.reader)
    ref = refs(world, aid)["2.1 Schedules"]
    two = [
        item(ref, "Records must be kept for seven years."),
        item(ref, "seven years", statement_kind="other"),
    ]
    llm = ScriptedLLM([answer(*two, conflicts=[{"items": [0, 1], "reason": "different periods"}])])
    assert run(world, aid, llm)["outcome"] == "conflicting_requirements"
    env = world.client.get(f"/v1/assessments/{aid}", headers=world.reader).json()["result"]
    [conflict] = env["potential_conflicts"]
    assert conflict["finding_ids"] == [x["finding_id"] for x in env["items"]]


def test_references_bring_in_the_sections_they_cite(world: World) -> None:
    upload(world, make_source(world), TRAVEL, "travel.md")
    aid = ask(world, world.reader, question="Can I book flights myself?")
    found = refs(world, aid)
    assert "1. Booking" in found and "2. Approval" in found
    llm = ScriptedLLM([answer(
        item(found["1. Booking"], "Staff must book flights through the travel desk."),
        item(found["2. Approval"], "A manager signs off before any purchase is made.",
             statement_kind="approval_requirement", contradicted_by_situation=True),
    )])  # fmt: skip
    assert run(world, aid, llm)["outcome"] == "supported"
    env = world.client.get(f"/v1/assessments/{aid}", headers=world.reader).json()["result"]
    via = {x["evidence"][0]["provision_heading"]: x["via_relationships"] for x in env["items"]}
    assert via["1. Booking"] == []
    [hop] = via["2. Approval"]
    assert hop["type"] == "references" and hop["origin"] == "deterministic"


def test_nothing_visible_means_no_model_call(world: World) -> None:
    upload(world, make_source(world))
    aid = ask(world, world.outsider)
    llm = ScriptedLLM([])
    assert run(world, aid, llm)["outcome"] == "insufficient_information"
    assert llm.calls == []
    env = world.client.get(f"/v1/assessments/{aid}", headers=world.outsider).json()["result"]
    assert env["items"] == [] and env["sources_considered"] == []


def test_a_source_closed_to_models_fails_the_assessment(world: World) -> None:
    source = make_source(world)
    upload(world, source)
    world.client.patch(f"/v1/sources/{source}", json={"model_use": "none"}, headers=world.admin)
    aid = ask(world, world.reader)
    assert run(world, aid, ScriptedLLM([]))["status"] == "failed"
    body = world.client.get(f"/v1/assessments/{aid}", headers=world.reader).json()
    assert body["status"] == "failed" and body["outcome"] is None and body["result"] is None
    assert body["error"]


def test_requests_are_validated_queued_once_and_audited(world: World) -> None:
    assert (
        world.client.post("/v1/assessments", json={"question": "  "}, headers=world.reader).status_code == 422
    )
    assert (
        world.client.post("/v1/assessments", json={"question": "x" * 2001}, headers=world.reader).status_code
        == 422
    )
    aid = ask(world, world.reader, as_of="2020-01-01")
    body = world.client.get(f"/v1/assessments/{aid}", headers=world.reader).json()
    assert body["status"] == "pending" and body["as_of"] == "2020-01-01" and body["result"] is None
    job = world.conn.execute(
        "SELECT kind, max_attempts, payload FROM job WHERE id = %s", (body["job_id"],)
    ).fetchone()
    assert job == {"kind": "assessment.run", "max_attempts": 1, "payload": {"assessment_id": str(aid)}}
    event = world.conn.execute("SELECT action FROM audit_event WHERE subject_id = %s", (str(aid),)).fetchone()
    assert event is not None and event["action"] == "assessment.requested"
    assert world.client.get(f"/v1/assessments/{uuid.uuid4()}", headers=world.reader).status_code == 404


def test_results_cannot_be_rewritten(world: World) -> None:
    aid = ask(world, world.reader)
    run(world, aid, ScriptedLLM([]))
    for table, key in (("assessment", "id"), ("assessment_result", "assessment_id")):
        with (
            pytest.raises(psycopg.errors.IntegrityConstraintViolation, match=r"cannot be edited"),
            world.conn.transaction(),
        ):
            world.conn.execute(f"UPDATE {table} SET org_id = org_id WHERE {key} = %s", (aid,))


def test_text_generation_off_refuses_requests(world: World) -> None:
    app: Any = world.client.app
    app.state.settings = world.settings.model_copy(update={"llm_provider": "none"})
    r = world.client.post("/v1/assessments", json={"question": QUESTION}, headers=world.reader)
    assert r.status_code == 409


def test_as_of_defaults_to_today(world: World) -> None:
    aid = ask(world, world.reader)
    row = world.conn.execute("SELECT as_of FROM assessment WHERE id = %s", (aid,)).fetchone()
    assert row is not None and row["as_of"] == date.today()


def test_the_worker_runs_the_assessment_through_the_claude_adapter(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    upload(world, make_source(world))
    aid = ask(world, world.reader)
    ref = refs(world, aid)["2.1 Schedules"]
    with fake_llm_server() as fake:
        fake.reply = answer(item(ref, "Records must be kept for seven years."))
        settings = Settings(  # type: ignore[call-arg]
            database_url=world.settings.database_url, storage_path=world.settings.storage_path,
            llm_provider="anthropic", llm_base_url=fake.base, llm_api_key="test-key",
        )  # fmt: skip
        monkeypatch.setattr(worker, "get_settings", lambda: settings)
        results = world.run_jobs()
    assert results[-1]["kind"] == "assessment.run" and results[-1]["status"] == "succeeded"
    assert results[-1]["result"]["outcome"] == "supported"
    sent = fake.requests[-1]["body"]
    assert sent["output_config"]["format"]["type"] == "json_schema"
    assert QUESTION in sent["messages"][0]["content"] and QUESTION not in sent["system"]


def test_without_a_model_the_queued_assessment_fails_cleanly(world: World) -> None:
    aid = ask(world, world.reader)
    world.run_jobs()
    body = world.client.get(f"/v1/assessments/{aid}", headers=world.reader).json()
    assert body["status"] == "failed" and "text generation is off" in body["error"]


def test_with_embeddings_candidates_are_found_by_meaning(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.support.fake_embeddings import fake_embedding_server

    with fake_embedding_server() as srv:
        settings = world.settings.model_copy(update={
            "llm_provider": "none", "embeddings_url": srv.url, "embeddings_model": "fake-1",
            "embeddings_query_instruction": "",
        })  # fmt: skip
        monkeypatch.setattr(worker, "get_settings", lambda: settings)
        upload(world, make_source(world))  # parsed and embedded
        embedder = settings.embedding_client()
        # No word in common with "Records must be kept for seven years.", the same concepts.
        aid = ask(world, world.reader, question="Is anything retained annually?")
        a = world.conn.execute("SELECT * FROM assessment WHERE id = %s", (aid,)).fetchone()
        p = load_principal(world.conn, a["principal_id"])  # type: ignore[index]
        assert p is not None
        keyword_only, how = assessments.candidates(world.conn, p, a["question"], a["as_of"])  # type: ignore[index]
        assert keyword_only == [] and how == "keyword"
        found, how = assessments.candidates(world.conn, p, a["question"], a["as_of"], embedder)  # type: ignore[index]
        assert how == "hybrid" and "2.1 Schedules" in [c["heading"] for c in found]
        ref = {c["heading"]: c["ref"] for c in found}["2.1 Schedules"]
        llm = ScriptedLLM([answer(item(ref, "Records must be kept for seven years."))])
        guard = ModelGuard(llm, external=True)  # type: ignore[arg-type]
        assert assessments.run(world.conn, guard, aid, embedder=embedder)["outcome"] == "supported"
        env = world.client.get(f"/v1/assessments/{aid}", headers=world.reader).json()["result"]
        assert env["provenance"]["corpus_snapshot"]["retrieval"] == "hybrid"
        assert env["provenance"]["corpus_snapshot"]["embedding_model"] == "fake-1"

        srv.fail_with = 503  # the embedding server is down: keyword only, and it says so
        again = ask(world, world.reader, question="Is anything retained annually?")
        assert (
            assessments.run(world.conn, guard, again, embedder=embedder)["outcome"]
            == "insufficient_information"
        )
        env = world.client.get(f"/v1/assessments/{again}", headers=world.reader).json()["result"]
        assert env["provenance"]["corpus_snapshot"]["retrieval"] == "keyword"


def test_an_answered_assessment_is_not_run_again(world: World) -> None:
    aid = ask(world, world.reader)
    first = run(world, aid, ScriptedLLM([]))
    assert first["outcome"] == "insufficient_information"
    assert run(world, aid, ScriptedLLM([])) == {"skipped": "assessment already answered"}
