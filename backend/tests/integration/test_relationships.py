# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Inferred relationships (E6.3): candidates as the asker, quotes checked, both ends visible."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import pytest

from openepi.infra.llm import Completion, Message
from openepi.infra.model_calls import ModelGuard
from openepi.infra.relationships import infer_version
from tests.integration.conftest import World, make_source

pytestmark = pytest.mark.db

POLICY = b"""# Retention Policy

## 1. Scope

This policy applies to personnel files held by the organization.

## 2. Retention

Personnel records must be kept for seven years after an employee leaves.
"""

PROCEDURE = b"""# Retention Procedure

## 1. Archiving

Each January the records office archives the personnel records of former employees.

## 2. Legal holds

Personnel records under a legal hold are not destroyed when the retention period ends.

## 3. Roles

The records manager is responsible for keeping personnel records for the required period.
"""

PAYROLL = b"""# Payroll Rules

## 1. Payroll records

Payroll records of former employees and personnel records must be kept for ten years.
"""

_BLOCK = re.compile(r'<(data-[0-9a-f]+) label="(\w+)" ref="([^"]+)">\n?(.*?)\n?</\1>', re.S)

# (words in the focus, words in a candidate, type, focus quote, candidate quote)
RULES = [
    ("archives the personnel", "must be kept for seven", "implements",
     "the records office archives the personnel records", "must be kept for seven years"),
    ("legal hold", "must be kept for seven", "exception_to",
     "under a legal hold are not destroyed", "must be kept for seven years"),
    ("records manager", "must be kept for seven", "assigns_responsibility",
     "The records manager is responsible", "Personnel records must be kept"),
    ("legal hold", "kept for ten years", "exception_to",
     "under a legal hold are not destroyed", "must be kept for ten years"),
    # A proposal whose quote is not in the candidate: code must drop it.
    ("archives the personnel", "must be kept for seven", "assigns_responsibility",
     "the records office archives", "words that are not there"),
]  # fmt: skip


@dataclass
class RelatingLLM:
    """Links a focus to a candidate when both hold the words of a rule; records every call."""

    provider: str = "anthropic"
    model: str = "claude-opus-5-5"
    calls: list[dict[str, str]] = field(default_factory=list)

    def complete(
        self,
        system: str,
        messages: Sequence[Message],
        *,
        json_schema: Any = None,
        max_output_tokens: int | None = None,
    ) -> Completion:
        blocks = [(label, ref, text) for _, label, ref, text in _BLOCK.findall(messages[0].content)]
        focus = next(text for label, _, text in blocks if label == "focus")
        cands = {ref: text for label, ref, text in blocks if label == "candidate"}
        self.calls.append({"focus": focus, "candidates": " | ".join(cands.values())})
        links = [
            {
                "candidate": ref,
                "type": kind,
                "focus_quote": fq,
                "candidate_quote": cq,
                "rationale": "Because.",
            }
            for fw, cw, kind, fq, cq in RULES
            if fw in focus
            for ref, text in cands.items()
            if cw in text
        ]
        return Completion(json.dumps({"links": links}), self.provider, self.model, "end_turn",
                          input_tokens=100, output_tokens=20)  # fmt: skip


def upload(w: World, source: str, body: bytes, name: str) -> str:
    r = w.client.post(f"/v1/sources/{source}/documents", files={"file": (name, body)}, headers=w.admin)
    assert r.status_code == 201, r.text
    w.run_jobs()
    return str(r.json()["version_id"])


def _pid(w: World, handle: str) -> uuid.UUID:
    row = w.conn.execute(
        "SELECT id FROM principal WHERE org_id = %s AND handle = %s", (w.org_id, handle)
    ).fetchone()
    assert row is not None
    return uuid.UUID(str(row["id"]))


@pytest.fixture
def corpus(world: World) -> dict[str, str]:
    hr = make_source(world, "HR policies", ("hr",))
    finance = make_source(world, "Finance policies", ("finance",))
    return {
        "policy": upload(world, hr, POLICY, "policy.md"),
        "procedure": upload(world, hr, PROCEDURE, "procedure.md"),
        "payroll": upload(world, finance, PAYROLL, "payroll.md"),
    }


def test_links_are_inferred_with_both_quotes_checked(world: World, corpus: dict[str, str]) -> None:
    w = world
    llm = RelatingLLM()
    summary = infer_version(
        w.conn, ModelGuard(llm, external=True), uuid.UUID(corpus["procedure"]), _pid(w, "curator")
    )  # type: ignore[arg-type]
    assert summary["status"] == "complete" and summary["links"] == 3, summary
    assert summary["dropped"] == 1  # the proposal quoting words the candidate does not hold
    # The curator (group "hr") never sees finance text, so no call carried it.
    assert all("Payroll" not in c["candidates"] for c in llm.calls)

    body = w.client.get(f"/v1/document-versions/{corpus['procedure']}/relationships", headers=w.reader).json()
    assert body["run"]["links"] == 3 and body["run"]["prompt"] == "relationships.infer@1"
    got = {(r["type"], r["source"]["heading"], r["target"]["heading"]) for r in body["relationships"]}
    assert got == {
        ("implements", "1. Archiving", "2. Retention"),
        ("exception_to", "2. Legal holds", "2. Retention"),
        ("assigns_responsibility", "3. Roles", "2. Retention"),
    }
    link = body["relationships"][0]
    assert link["origin"] == "ai_inferred" and link["review_state"] == "unreviewed"
    for side in ("source", "target"):
        end = link[side]
        text = w.client.get(
            f"/v1/document-versions/{end['version_id']}/text?start={end['char_start']}&end={end['char_end']}",
            headers=w.reader,
        ).json()["text"]
        assert text == end["quote"]
    # The policy's version lists the same links, arriving at its provisions.
    incoming = w.client.get(
        f"/v1/document-versions/{corpus['policy']}/relationships", headers=w.reader
    ).json()
    assert {r["id"] for r in incoming["relationships"]} == {r["id"] for r in body["relationships"]}
    assert incoming["run"] is None  # no inference has run from the policy itself


def test_a_link_is_visible_only_to_someone_who_can_see_both_ends(
    world: World, corpus: dict[str, str]
) -> None:
    w = world
    summary = infer_version(
        w.conn, ModelGuard(RelatingLLM(), external=True), uuid.UUID(corpus["procedure"]), _pid(w, "admin")
    )  # type: ignore[arg-type]
    assert summary["links"] == 4  # the administrator sees the finance document too

    def seen(headers: dict[str, str]) -> set[str]:
        r = w.client.get(f"/v1/document-versions/{corpus['procedure']}/relationships", headers=headers)
        return {x["target"]["document"] for x in r.json()["relationships"]} if r.status_code == 200 else set()

    assert seen(w.admin) == {"policy.md", "payroll.md"}
    assert seen(w.reader) == {"policy.md"}  # hr only: the payroll link stays hidden
    assert seen(w.outsider) == set()  # finance only: cannot see the procedure at all
    finance_link = next(
        r for r in w.client.get(
            f"/v1/document-versions/{corpus['procedure']}/relationships", headers=w.admin
        ).json()["relationships"] if r["target"]["document"] == "payroll.md"
    )  # fmt: skip
    assert w.client.get(f"/v1/relationships/{finance_link['id']}", headers=w.reader).status_code == 404
    assert w.client.get(f"/v1/relationships/{finance_link['id']}", headers=w.admin).status_code == 200
    # Row-level security agrees, even without the application's own check.
    with w.conn.transaction():
        from openepi.infra.db import set_access_context

        hr = w.conn.execute(
            "SELECT id FROM access_group WHERE org_id = %s AND slug = 'hr'", (w.org_id,)
        ).fetchone()
        assert hr is not None
        w.conn.execute("SET LOCAL ROLE openepi_app")
        set_access_context(w.conn, w.org_id, False, [hr["id"]])
        rows = w.conn.execute("SELECT to_version_id FROM relationship").fetchall()
        assert {str(r["to_version_id"]) for r in rows} == {corpus["policy"]}


def test_links_can_be_reviewed(world: World, corpus: dict[str, str]) -> None:
    w = world
    infer_version(
        w.conn, ModelGuard(RelatingLLM(), external=True), uuid.UUID(corpus["procedure"]), _pid(w, "curator")
    )  # type: ignore[arg-type]
    body = w.client.get(
        f"/v1/document-versions/{corpus['procedure']}/relationships", headers=w.curator
    ).json()
    link = body["relationships"][0]["id"]
    r = w.client.post(
        "/v1/reviews", json={"subject_kind": "relationship", "subject_id": link, "verdict": "confirmed"},
        headers=w.curator,
    )  # fmt: skip
    assert r.status_code == 201, r.text
    after = w.client.get(f"/v1/relationships/{link}", headers=w.reader).json()
    assert after["review_state"] == "confirmed" and after["authority"] == "human_reviewed"
    refused = w.client.post(
        "/v1/reviews",
        json={
            "subject_kind": "relationship",
            "subject_id": link,
            "verdict": "confirmed",
            "decision_authority": True,
        },
        headers=w.curator,
    )
    assert refused.status_code == 403  # decision authority stays with statements
    hidden = w.client.post(
        "/v1/reviews", json={"subject_kind": "relationship", "subject_id": link, "verdict": "comment",
                             "comment": "hm"}, headers=w.outsider,
    )  # fmt: skip
    assert hidden.status_code == 404


def test_the_api_queues_inference_for_curators_only(
    world: World, corpus: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    w = world
    monkeypatch.setattr(w.client.app.state.settings, "llm_provider", "anthropic")  # type: ignore[attr-defined]
    path = f"/v1/document-versions/{corpus['procedure']}/relationships"
    assert w.client.post(path, headers=w.reader).status_code == 403
    r = w.client.post(path, headers=w.curator)
    assert r.status_code == 202
    job = w.conn.execute("SELECT kind, payload FROM job WHERE id = %s", (r.json()["job_id"],)).fetchone()
    assert job is not None and job["kind"] == "relationships.infer"
    assert job["payload"]["principal_id"] == str(_pid(w, "curator"))
    assert (
        w.client.post(
            f"/v1/document-versions/{corpus['payroll']}/relationships", headers=w.curator
        ).status_code
        == 404
    )


def test_links_wait_in_the_review_queue_for_those_who_see_both_ends(
    world: World, corpus: dict[str, str]
) -> None:
    w = world
    infer_version(
        w.conn, ModelGuard(RelatingLLM(), external=True), uuid.UUID(corpus["procedure"]), _pid(w, "admin")
    )  # type: ignore[arg-type]

    def queued(headers: dict[str, str]) -> dict[str, str | None]:
        r = w.client.get("/v1/review-queue?kind=relationship", headers=headers)
        assert r.status_code == 200, r.text
        return {x["id"]: x["to_document"] for x in r.json()}

    everything = queued(w.admin)
    assert len(everything) == 4 and set(everything.values()) == {"policy.md", "payroll.md"}
    assert set(queued(w.reader).values()) == {"policy.md"}  # the finance end stays hidden
    assert queued(w.outsider) == {}
    first = next(iter(queued(w.reader)))
    r = w.client.post("/v1/reviews", json={"subject_kind": "relationship", "subject_id": first,
                                           "verdict": "confirmed"}, headers=w.curator)  # fmt: skip
    assert r.status_code == 201, r.text
    assert first not in queued(w.reader) and len(queued(w.admin)) == 3
