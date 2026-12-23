# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""The review queue: what still waits for a person, limited to what the caller can see."""

from __future__ import annotations

import uuid

import pytest

from openepi.infra import assessments
from openepi.infra.model_calls import ModelGuard
from tests.integration.conftest import World, make_source
from tests.integration.test_assessments import answer as assess_answer
from tests.integration.test_assessments import item, refs
from tests.integration.test_model_guard import ScriptedLLM
from tests.integration.test_reviews import a_statement, no_real_model, person, review
from tests.integration.test_statements import upload

pytestmark = pytest.mark.db
__all__ = ["no_real_model"]  # the model stays off here too (an autouse fixture)


def ids(w: World, headers: dict[str, str], query: str = "") -> list[str]:
    r = w.client.get(f"/v1/review-queue?kind=statement{query}", headers=headers)
    assert r.status_code == 200, r.text
    return [i["id"] for i in r.json()]


def test_a_statement_leaves_the_queue_once_decided_and_waits_again_when_escalated(world: World) -> None:
    sid = a_statement(world)
    reviewer = person(world, "rev", ("reviewer",))
    [item] = [i for i in world.client.get("/v1/review-queue", headers=reviewer).json() if i["id"] == sid]
    assert item["subject_kind"] == "statement" and item["review_state"] == "unreviewed"
    assert item["quote"] and item["document_title"] and item["char_end"] > item["char_start"]

    review(world, reviewer, sid, "comment", comment="Looking at it.")  # a comment decides nothing
    assert sid in ids(world, reviewer)
    review(world, reviewer, sid, "needs_policy_owner")
    assert sid in ids(world, reviewer)  # still open, now for a policy owner
    assert sid in ids(world, reviewer, "&state=needs_policy_owner")
    assert sid not in ids(world, reviewer, "&state=unreviewed")
    review(world, reviewer, sid, "confirmed")
    assert sid not in ids(world, reviewer)
    assert sid in ids(world, reviewer, "&state=confirmed")


def test_only_records_the_caller_can_see(world: World) -> None:
    sid = a_statement(world)
    outsider = person(world, "out", ("reviewer",), group=None)
    assert sid in ids(world, world.reader)
    assert sid not in ids(world, outsider)
    assert world.client.get("/v1/review-queue?kind=finding", headers=outsider).json() == []
    assert world.client.get("/v1/review-queue?kind=relationship", headers=outsider).json() == []


def test_bad_parameters_are_refused(world: World) -> None:
    for q in ("kind=document", "state=approved", "limit=0", "limit=1000"):
        assert world.client.get(f"/v1/review-queue?{q}", headers=world.reader).status_code == 422, q


def a_finding(world: World) -> uuid.UUID:
    """An assessment asked by the reader, with one finding; returns the assessment id."""
    upload(world, make_source(world, "Assessed policies"))
    r = world.client.post("/v1/assessments", json={"question": "How long do we keep records?"},
                          headers=world.reader)  # fmt: skip
    aid = uuid.UUID(r.json()["assessment_id"])
    ref = refs(world, aid)["2.1 Schedules"]
    guard = ModelGuard(ScriptedLLM([assess_answer(item(ref, "Records must be kept for seven years."))]),
                       external=True)  # fmt: skip
    assessments.run(world.conn, guard, aid)  # type: ignore[arg-type]
    return aid


def test_findings_wait_for_the_person_who_asked_and_administrators(world: World) -> None:
    aid = a_finding(world)

    def queued(headers: dict[str, str]) -> list[dict[str, str]]:
        return list(world.client.get("/v1/review-queue?kind=finding", headers=headers).json())

    [mine] = queued(world.reader)
    assert mine["assessment_id"] == str(aid) and "seven years" in mine["text"]
    assert [f["id"] for f in queued(world.admin)] == [mine["id"]]
    assert queued(world.curator) == []  # someone else's assessment
    review(world, world.admin, mine["id"], "rejected", kind="finding")
    assert queued(world.reader) == []


def test_the_application_check_holds_without_row_level_security(world: World) -> None:
    """Called as the database owner (no row-level security), the queue still filters by caller."""
    from openepi.infra import auth, reviews

    sid = a_statement(world)
    a_finding(world)
    token = person(world, "out2", ("reviewer",), group=None)["Authorization"].removeprefix("Bearer ")
    outsider = auth.authenticate(world.conn, token)
    assert outsider is not None
    assert all(str(r["id"]) != sid for r in reviews.queue(world.conn, outsider, "statement"))
    assert reviews.queue(world.conn, outsider, "finding") == []
