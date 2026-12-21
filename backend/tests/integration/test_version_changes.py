# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""A version compared with the previous one: provisions on read, statement links per run (E4.5)."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest

from openepi.infra.model_calls import ModelGuard
from openepi.infra.statements import extract_version
from tests.integration.conftest import World, make_source
from tests.integration.test_model_guard import ScriptedLLM
from tests.integration.test_statements import answer, ref_of, statement

pytestmark = pytest.mark.db

APPROVAL = "Travel outside the province must be approved in advance by a department director."
DOCS = Path(__file__).resolve().parents[3] / "benchmarks" / "syn-muni" / "documents"


def upload(w: World, source: str, name: str, document_id: str | None = None) -> dict[str, Any]:
    form = {"document_id": document_id} if document_id else {}
    r = w.client.post(
        f"/v1/sources/{source}/documents",
        files={"file": (name, (DOCS / name).read_bytes())},
        data=form,
        headers=w.curator,
    )
    assert r.status_code == 201, r.text
    w.run_jobs()
    return dict(r.json())


def extract(w: World, version: str, quotes: list[tuple[str, str]]) -> dict[str, Any]:
    items = [statement(ref_of(w, version, q), q, kind) for q, kind in quotes]
    llm = ScriptedLLM([answer(*items)] * 3)
    return extract_version(w.conn, ModelGuard(llm, external=True), uuid.UUID(version), actor_id="user:t")  # type: ignore[arg-type]


def test_travel_2024_against_2021(world: World) -> None:
    source = make_source(world)
    v1 = upload(world, source, "travel-expense-2021.md")
    v2 = upload(world, source, "travel-expense-2024.md", v1["document_id"])

    first = world.client.get(f"/v1/document-versions/{v1['version_id']}/changes", headers=world.reader).json()
    assert first["previous_version_id"] is None and first["provisions"] == []

    body = world.client.get(f"/v1/document-versions/{v2['version_id']}/changes", headers=world.reader).json()
    assert body["previous_version_id"] == v1["version_id"] and body["rule"] == "match-1"
    status = {p["heading"]: p["status"] for p in body["provisions"]}
    assert status == {
        "(preamble)": "same_as_previous",
        "Travel and Expense Policy": "same_as_previous",
        "1. Scope": "changed_from",  # new effective date, and a review date
        "2. Approval": "same_as_previous",
        "2.1 Pre-approval": "same_as_previous",
        "3. Allowances": "same_as_previous",
        "3.1 Meals": "changed_from",  # 45 -> 60 dollars
        "3.2 Mileage": "changed_from",
        "3.3 Accommodation": "added",
        "4. Claims": "changed_from",
    }
    # Unchanged provisions map one to one, each to its own predecessor.
    same = [p for p in body["provisions"] if p["status"] == "same_as_previous"]
    assert len({p["previous_provision_id"] for p in same}) == len(same)
    assert all(p["path"] == p["previous_path"] for p in same)
    assert body["removed_provisions"] == []

    extract(world, v1["version_id"], [
        (APPROVAL, "approval_requirement"),
        ("The daily meal allowance is 45 dollars.", "permission"),
        ("Claims must be submitted within 30 days of return, with receipts", "obligation"),
        ("Use of a personal vehicle is reimbursed at 0.50 dollars per kilometre.", "permission"),
    ])  # fmt: skip
    summary = extract(world, v2["version_id"], [
        (APPROVAL, "approval_requirement"),
        ("The daily meal allowance is 60 dollars.", "permission"),
        ("Claims must be submitted within 60 days of return, with receipts", "obligation"),
        ("Hotel stays are reimbursed up to 180 dollars per night.", "permission"),
    ])  # fmt: skip
    assert summary["linked_to_previous"] == 3
    body = world.client.get(f"/v1/document-versions/{v2['version_id']}/changes", headers=world.reader).json()
    got = {s["quote"][:24]: s["status"] for s in body["statements"]}
    assert got == {
        "Travel outside the provi": "same_as_previous",
        "The daily meal allowance": "changed_from",
        "Claims must be submitted": "changed_from",
        "Hotel stays are reimburs": "added",
    }
    assert [s["quote"] for s in body["removed_statements"]] == [
        "Use of a personal vehicle is reimbursed at 0.50 dollars per kilometre."
    ]
    assert (
        world.client.get(
            f"/v1/document-versions/{v2['version_id']}/changes", headers=world.outsider
        ).status_code
        == 404
    )


def test_links_are_deterministic_rows_under_row_security(world: World) -> None:
    source = make_source(world)
    v1 = upload(world, source, "travel-expense-2021.md")
    v2 = upload(world, source, "travel-expense-2024.md", v1["document_id"])
    quote = (
        "Travel outside the province must be approved in advance by a department director.",
        "obligation",
    )
    extract(world, v1["version_id"], [quote])
    extract(world, v2["version_id"], [quote])
    [row] = world.conn.execute(
        "SELECT type, similarity, origin, rule FROM statement_link WHERE version_id = %s", (v2["version_id"],)
    ).fetchall()
    assert row == {"type": "same_as_previous", "similarity": 1, "origin": "deterministic", "rule": "match-1"}
