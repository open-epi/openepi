# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Human review: append-only verdicts on statements and findings, decision authority, history."""

from __future__ import annotations

import uuid
from typing import Any

import psycopg
import pytest

from openepi.infra import assessments, auth
from openepi.infra.model_calls import ModelGuard
from openepi.infra.statements import extract_version
from openepi.worker import main as worker
from tests.integration.conftest import World, bearer, make_source
from tests.integration.test_assessments import answer as assess_answer
from tests.integration.test_assessments import item, refs
from tests.integration.test_model_guard import ScriptedLLM
from tests.integration.test_statements import answer, ref_of, statement, upload

pytestmark = pytest.mark.db


@pytest.fixture(autouse=True)
def no_real_model(world: World, monkeypatch: pytest.MonkeyPatch) -> Any:
    off = world.settings.model_copy(update={"llm_provider": "none"})
    monkeypatch.setattr(worker, "get_settings", lambda: off)
    yield
    world.run_jobs()


def person(w: World, handle: str, roles: tuple[str, ...], group: str | None = "hr") -> dict[str, str]:
    pid = auth.create_principal(w.conn, w.org_id, handle, "user", roles)
    if group:
        [g] = [r["id"] for r in w.conn.execute("SELECT id FROM access_group WHERE org_id = %s AND slug = %s",
                                                (w.org_id, group))]  # fmt: skip
        auth.add_to_group(w.conn, pid, g)
    return bearer(auth.create_token(w.conn, pid, "test"))


def a_statement(w: World) -> str:
    version = upload(w, make_source(w))
    ref = ref_of(w, version)
    guard = ModelGuard(
        ScriptedLLM([answer(statement(ref, "Records must be kept for seven years."))]), external=True
    )
    extract_version(w.conn, guard, uuid.UUID(version), actor_id="user:t")  # type: ignore[arg-type]
    [s] = w.client.get(f"/v1/document-versions/{version}/statements", headers=w.reader).json()["statements"]
    assert s["review_state"] == "unreviewed" and s["authority"] == "machine_derived_unreviewed"
    return str(s["id"])


def review(w: World, headers: dict[str, str], subject: str, verdict: str, kind: str = "statement",
           status: int = 201, **extra: Any) -> dict[str, Any]:  # fmt: skip
    r = w.client.post(
        "/v1/reviews",
        json={"subject_kind": kind, "subject_id": subject, "verdict": verdict} | extra,
        headers=headers,
    )
    assert r.status_code == status, r.text
    return dict(r.json())


def history(w: World, headers: dict[str, str], subject: str, kind: str = "statement") -> dict[str, Any]:
    r = w.client.get(f"/v1/reviews/{kind}/{subject}", headers=headers)
    assert r.status_code == 200, r.text
    return dict(r.json())


def test_reviews_are_appended_and_the_latest_verdict_sets_the_state(world: World) -> None:
    sid = a_statement(world)
    reviewer = person(world, "rev", ("reviewer",))
    review(world, reviewer, sid, "needs_policy_owner", comment="Is 'records' all records?")
    review(world, world.reader, sid, "comment", comment="I think it is.")  # readers may comment
    assert history(world, world.reader, sid)["review_state"] == "needs_policy_owner"
    review(world, reviewer, sid, "confirmed")
    h = history(world, world.reader, sid)
    assert h["review_state"] == "confirmed" and h["authority"] == "human_reviewed"
    assert [r["verdict"] for r in h["reviews"]] == ["needs_policy_owner", "comment", "confirmed"]
    assert [r["reviewer"] for r in h["reviews"]] == ["user:rev", "user:reader", "user:rev"]
    # The statement itself is unchanged; its listing shows the current state.
    version = world.conn.execute("SELECT version_id FROM statement WHERE id = %s", (sid,)).fetchone()
    [s] = world.client.get(
        f"/v1/document-versions/{version['version_id']}/statements",
        headers=world.reader,  # type: ignore[index]
    ).json()["statements"]
    assert s["review_state"] == "confirmed" and s["authority"] == "human_reviewed"
    assert s["origin"] == "ai_extracted" and s["text"] == "restated: Records must be kept for seven years."

    amended = review(world, reviewer, sid, "amended", amended_text="Records are kept seven years.")
    assert amended["amended_text"] == "Records are kept seven years."
    h = history(world, world.reader, sid)
    assert h["review_state"] == "amended" and h["authority"] == "machine_derived_unreviewed"


def test_only_reviewers_give_verdicts_and_refusals_are_audited(world: World) -> None:
    sid = a_statement(world)
    r = review(world, world.reader, sid, "confirmed", status=403)
    assert "reviewer" in r["detail"]
    refused = world.conn.execute(
        "SELECT actor_id, data FROM audit_event WHERE action = 'review.refused' AND subject_id = %s", (sid,)
    ).fetchall()
    assert [x["actor_id"] for x in refused] == ["user:reader"]
    assert history(world, world.reader, sid)["reviews"] == []


def test_decision_authority_is_for_policy_owners_on_statements(world: World) -> None:
    sid = a_statement(world)
    reviewer = person(world, "rev", ("reviewer",))
    review(world, reviewer, sid, "confirmed", decision_authority=True, status=403)
    review(world, world.admin, sid, "confirmed", decision_authority=True, status=403)  # admin is not owner
    review(world, world.curator, sid, "comment", comment="x", decision_authority=True, status=422)
    decided = review(world, world.curator, sid, "confirmed", decision_authority=True)
    assert decided["decision_authority"] is True
    assert history(world, world.reader, sid)["authority"] == "organizational_decision"
    events = world.conn.execute(
        "SELECT action, origin FROM audit_event "
        "WHERE subject_id = %s AND action LIKE 'review.%%' ORDER BY id",
        (sid,),
    ).fetchall()
    assert [(e["action"], e["origin"]) for e in events] == [
        ("review.refused", None), ("review.refused", None), ("review.recorded", "human_decision"),
    ]  # fmt: skip


def test_reviews_follow_what_the_caller_can_see(world: World) -> None:
    sid = a_statement(world)
    outsider_reviewer = person(world, "frev", ("reviewer",), group="finance")
    review(world, outsider_reviewer, sid, "confirmed", status=404)
    assert world.client.get(f"/v1/reviews/statement/{sid}", headers=world.outsider).status_code == 404
    review(world, world.curator, sid, "confirmed")
    # Who reviewed what: only reviews of records the caller can see.
    curator_id = world.conn.execute(
        "SELECT id FROM principal WHERE org_id = %s AND handle = 'curator'", (world.org_id,)
    ).fetchone()["id"]  # type: ignore[index]
    mine = world.client.get("/v1/reviews", headers=world.curator).json()
    assert [(r["subject_id"], r["verdict"]) for r in mine] == [(sid, "confirmed")]
    seen = world.client.get(f"/v1/reviews?reviewer_id={curator_id}", headers=world.reader).json()
    assert len(seen) == 1
    hidden = world.client.get(f"/v1/reviews?reviewer_id={curator_id}", headers=world.outsider).json()
    assert hidden == []
    review(world, world.reader, str(uuid.uuid4()), "comment", comment="x", status=404)


def test_findings_are_reviewed_by_who_can_see_them(world: World) -> None:
    upload(world, make_source(world))
    r = world.client.post("/v1/assessments", json={"question": "How long do we keep records?"},
                          headers=world.reader)  # fmt: skip
    aid = uuid.UUID(r.json()["assessment_id"])
    ref = refs(world, aid)["2.1 Schedules"]
    guard = ModelGuard(ScriptedLLM([assess_answer(item(ref, "Records must be kept for seven years."))]),
                       external=True)  # fmt: skip
    assessments.run(world.conn, guard, aid)  # type: ignore[arg-type]
    env = world.client.get(f"/v1/assessments/{aid}", headers=world.reader).json()["result"]
    fid = env["items"][0]["finding_id"]
    assert env["items"][0]["review_state"] == "unreviewed"
    review(world, world.reader, fid, "comment", kind="finding", comment="Looks right.")
    review(world, world.curator, fid, "confirmed", kind="finding", status=404)  # not their assessment
    review(world, world.admin, fid, "confirmed", kind="finding")
    review(world, world.admin, fid, "confirmed", kind="finding", decision_authority=True, status=403)
    env = world.client.get(f"/v1/assessments/{aid}", headers=world.reader).json()["result"]
    assert env["items"][0]["review_state"] == "confirmed"
    stored = world.conn.execute(
        "SELECT envelope FROM assessment_result WHERE assessment_id = %s", (aid,)
    ).fetchone()
    assert stored["envelope"]["items"][0]["review_state"] == "unreviewed"  # type: ignore[index]


def test_reviews_cannot_be_changed_or_removed(world: World) -> None:
    sid = a_statement(world)
    rid = review(world, world.curator, sid, "confirmed")["id"]
    for sql in ("UPDATE review SET verdict = 'rejected' WHERE id = %s", "DELETE FROM review WHERE id = %s"):
        with pytest.raises(psycopg.errors.IntegrityConstraintViolation), world.conn.transaction():
            world.conn.execute(sql, (rid,))
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation), world.conn.transaction():
        world.conn.execute("TRUNCATE review")


def test_review_requests_are_validated(world: World) -> None:
    sid = a_statement(world)
    review(world, world.curator, sid, "amended", status=422)
    review(world, world.curator, sid, "confirmed", amended_text="x", status=422)
    review(world, world.curator, sid, "comment", status=422)
    review(world, world.curator, sid, "confirmed", kind="document", status=422)
    review(world, world.curator, sid, "confirmed", kind="relationship", status=404)  # a statement id
