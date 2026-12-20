# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Evidence creation, reading and verification through the API."""

from __future__ import annotations

import os
import uuid
from typing import Any

import psycopg
import pytest

from tests.fixtures.samples import MARKDOWN
from tests.integration.conftest import World, make_source

pytestmark = pytest.mark.db


def _parsed(w: World, data: bytes = MARKDOWN, **form: str) -> dict[str, Any]:
    source = make_source(w)
    body = w.client.post(
        f"/v1/sources/{source}/documents", files={"file": ("a.md", data)}, data=form, headers=w.curator
    ).json()
    w.run_jobs()
    return dict(body)


def _cite(w: World, headers: dict[str, str] | None = None, **body: Any) -> Any:
    return w.client.post("/v1/evidence", json=body, headers=headers or w.curator)


def test_cite_by_quote_and_read_back(world: World) -> None:
    v = _parsed(world)
    r = _cite(world, version_id=v["version_id"], quote="Records must be kept   for seven years.")
    assert r.status_code == 201, r.text
    ev = r.json()
    assert ev["quote"] == "Records must be kept for seven years."
    assert ev["provision_label"] == "2.1" and ev["provision_heading"] == "2.1 Schedules"
    assert ev["document_id"] == v["document_id"] and ev["seq"] == 1
    text = world.client.get(
        f"/v1/document-versions/{v['version_id']}/text",
        params={"start": ev["char_start"], "end": ev["char_end"]},
        headers=world.reader,
    ).json()["text"]
    assert text == ev["quote"]
    got = world.client.get(f"/v1/evidence/{ev['id']}", params={"context": 40}, headers=world.reader).json()
    assert got["context_before"].endswith("\n\n") and "Schedules" in got["context_before"]
    assert len(got["context_before"]) <= 40 and len(got["context_after"]) <= 40


def test_same_span_returns_the_same_evidence(world: World) -> None:
    v = _parsed(world)
    first = _cite(world, version_id=v["version_id"], quote="Reviewed every year.").json()
    again = _cite(
        world, version_id=v["version_id"], char_start=first["char_start"], char_end=first["char_end"]
    )
    assert again.status_code == 200 and again.json()["id"] == first["id"]
    listed = world.client.get(
        f"/v1/document-versions/{v['version_id']}/evidence", headers=world.reader
    ).json()
    assert [e["id"] for e in listed] == [first["id"]]


def test_cite_by_span(world: World) -> None:
    v = _parsed(world)
    provisions = world.client.get(
        f"/v1/document-versions/{v['version_id']}/provisions", headers=world.reader
    ).json()
    review = next(p for p in provisions if p["label"] == "3")
    r = _cite(world, version_id=v["version_id"], char_start=review["char_start"], char_end=review["char_end"])
    assert r.status_code == 201 and r.json()["provision_id"] == review["id"]


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"quote": "kept for eight years"}, "does not occur"),
        ({"quote": "#"}, "too short"),
        ({"char_start": 5, "char_end": 5_000_000}, "outside"),
        ({"char_start": 10, "char_end": 5}, "outside"),
        ({}, "give a quote"),
    ],
)
def test_invalid_citations_are_refused(world: World, body: dict[str, Any], message: str) -> None:
    v = _parsed(world)
    r = _cite(world, version_id=v["version_id"], **body)
    assert r.status_code == 422 and message in r.text


def test_ambiguous_quote_needs_a_narrower_range(world: World) -> None:
    data = b"# A\n\nStaff must report.\n\n# B\n\nStaff must report.\n"
    v = _parsed(world, data)
    assert "occurs 2 times" in _cite(world, version_id=v["version_id"], quote="Staff must report.").text
    provisions = world.client.get(
        f"/v1/document-versions/{v['version_id']}/provisions", headers=world.reader
    ).json()
    b = next(p for p in provisions if p["heading"] == "B")
    r = _cite(world, version_id=v["version_id"], quote="Staff must report.", provision_id=b["id"])
    assert r.status_code == 201 and r.json()["char_start"] > b["char_start"]


def test_roles_and_visibility(world: World) -> None:
    v = _parsed(world)
    assert (
        _cite(world, world.reader, version_id=v["version_id"], quote="Reviewed every year.").status_code
        == 403
    )
    assert _cite(world, world.outsider, version_id=v["version_id"], quote="Reviewed").status_code == 403
    ev = _cite(world, version_id=v["version_id"], quote="Reviewed every year.").json()
    for path in (
        f"/v1/evidence/{ev['id']}",
        f"/v1/evidence/{ev['id']}/verify",
        f"/v1/document-versions/{v['version_id']}/evidence",
    ):
        assert world.client.get(path, headers=world.outsider).status_code == 404, path
        assert world.client.get(path, headers=world.reader).status_code == 200, path
    # An admin of the org can cite; a curator cannot cite into a version it cannot see.
    finance = make_source(world, "Finance", ("finance",))
    up = world.client.post(
        f"/v1/sources/{finance}/documents",
        files={"file": ("f.md", b"# F\n\nFinance text.\n")},
        headers=world.admin,
    ).json()
    world.run_jobs()
    assert _cite(world, version_id=up["version_id"], quote="Finance text.").status_code == 404


def test_unparsed_version_cannot_be_cited(world: World) -> None:
    source = make_source(world)
    up = world.client.post(
        f"/v1/sources/{source}/documents", files={"file": ("a.md", MARKDOWN)}, headers=world.curator
    ).json()
    r = _cite(world, version_id=up["version_id"], quote="Reviewed every year.")
    assert r.status_code == 422 and "not been parsed" in r.text


# ------------------------------------------------------------------ verification


def _verify(w: World, evidence_id: str, **params: str) -> dict[str, Any]:
    r = w.client.get(f"/v1/evidence/{evidence_id}/verify", params=params, headers=w.reader)
    assert r.status_code == 200, r.text
    return dict(r.json())


def test_verified(world: World) -> None:
    v = _parsed(world)
    ev = _cite(world, version_id=v["version_id"], quote="Reviewed every year.").json()
    result = _verify(world, ev["id"])
    assert result["status"] == "verified" and result["level"] == 3 and result["details"] == []
    assert result["verifier"].startswith("openepi/")


def test_superseded_version_is_not_in_effect_now(world: World) -> None:
    v1 = _parsed(world, external_ref="P-1", effective_from="2020-01-01")
    ev = _cite(world, version_id=v1["version_id"], quote="Reviewed every year.").json()
    source = world.client.get(f"/v1/documents/{v1['document_id']}", headers=world.reader).json()["source_id"]
    world.client.post(
        f"/v1/sources/{source}/documents",
        files={"file": ("a.md", MARKDOWN + b"\nMore.\n")},
        data={"external_ref": "P-1"},
        headers=world.curator,
    )
    world.run_jobs()
    now = _verify(world, ev["id"])
    assert now["status"] == "not_in_effect" and now["level"] == 2
    then = _verify(world, ev["id"], as_of="2021-06-01")
    assert then["status"] == "verified"  # no end date recorded: in effect from 2020 onward
    before = _verify(world, ev["id"], as_of="2019-06-01")
    assert before["status"] == "not_in_effect"


def test_superseded_without_dates_is_unknown_as_of_a_date(world: World) -> None:
    v1 = _parsed(world, external_ref="P-2")
    ev = _cite(world, version_id=v1["version_id"], quote="Reviewed every year.").json()
    source = world.client.get(f"/v1/documents/{v1['document_id']}", headers=world.reader).json()["source_id"]
    world.client.post(
        f"/v1/sources/{source}/documents",
        files={"file": ("a.md", MARKDOWN + b"\nMore.\n")},
        data={"external_ref": "P-2"},
        headers=world.curator,
    )
    assert _verify(world, ev["id"], as_of="2024-01-01")["status"] == "effective_unknown"


def test_tampered_source_file_is_detected(world: World) -> None:
    v = _parsed(world)
    ev = _cite(world, version_id=v["version_id"], quote="Reviewed every year.").json()
    sha = ev["version_sha256"]
    path = world.settings.storage_path / sha[:2] / sha
    os.chmod(path, 0o640)
    path.write_bytes(MARKDOWN.replace(b"every year", b"every decade"))
    result = _verify(world, ev["id"])
    assert result["status"] == "source_altered" and result["source_hash_matches"] is False
    path.unlink()
    assert _verify(world, ev["id"])["status"] == "source_missing"


def test_tampered_database_text_is_detected(world: World) -> None:
    """Simulates someone with database superuser rights bypassing the immutability triggers."""
    v = _parsed(world)
    ev = _cite(world, version_id=v["version_id"], quote="Reviewed every year.").json()
    world.conn.execute("SET session_replication_role = replica")  # disables triggers for this session
    try:
        world.conn.execute(
            "UPDATE document_version SET canonical_text = "
            "replace(canonical_text, 'every year', 'every yeAR') WHERE id = %s",
            (v["version_id"],),
        )
    finally:
        world.conn.execute("SET session_replication_role = origin")
    result = _verify(world, ev["id"])
    assert result["status"] == "quote_mismatch" and result["level"] == 0
    # Restore the quoted words and change other text without moving offsets: the quote matches at
    # its span, but the text no longer matches its hash.
    world.conn.execute("SET session_replication_role = replica")
    try:
        world.conn.execute(
            "UPDATE document_version SET canonical_text = "
            "replace(replace(canonical_text, 'every yeAR', 'every year'), 'seven', 'SEVEN') "
            "WHERE id = %s",
            (v["version_id"],),
        )
    finally:
        world.conn.execute("SET session_replication_role = origin")
    assert _verify(world, ev["id"])["status"] == "text_altered"


# ------------------------------------------------------------------ database guarantees


def test_database_refuses_forged_or_changed_evidence(world: World) -> None:
    v = _parsed(world)
    ev = _cite(world, version_id=v["version_id"], quote="Reviewed every year.").json()
    row = world.conn.execute("SELECT * FROM evidence WHERE id = %s", (ev["id"],)).fetchone()
    assert row is not None
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="immutable"):
        world.conn.execute("UPDATE evidence SET quote = 'Reviewed never.' WHERE id = %s", (ev["id"],))
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="immutable"):
        world.conn.execute("DELETE FROM evidence WHERE id = %s", (ev["id"],))
    insert = """INSERT INTO evidence (org_id, version_id, char_start, char_end, quote, quote_sha256,
                    version_sha256, canonical_sha256, actor_type, actor_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'user', 'user:forger')"""
    base = [
        row["org_id"],
        row["version_id"],
        row["char_start"] + 1,
        row["char_end"],
        "Reviewed never.",
        row["quote_sha256"],
        row["version_sha256"],
        row["canonical_sha256"],
    ]
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="does not match the text"):
        world.conn.execute(insert, base)
    exact = world.client.get(
        f"/v1/document-versions/{v['version_id']}/text",
        params={"start": base[2], "end": base[3]},
        headers=world.reader,
    ).json()["text"]
    forged_hash = [*base[:4], exact, base[5], "0" * 64, base[7]]
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="hashes"):
        world.conn.execute(insert, forged_hash)
    other_org = world.conn.execute(
        "INSERT INTO organization (slug, name) VALUES (%s, 'Other') RETURNING id",
        (f"o-{uuid.uuid4().hex[:8]}",),
    ).fetchone()
    assert other_org is not None
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="organization"):
        world.conn.execute(insert, [other_org["id"], *base[1:4], exact, *base[5:]])
