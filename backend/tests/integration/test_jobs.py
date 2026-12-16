# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
import uuid
from datetime import timedelta

import pytest

from openepi.infra import jobs
from openepi.infra.db import Conn, connect

pytestmark = pytest.mark.db

KIND = "test.work"


def _status(conn: Conn, job_id: uuid.UUID) -> dict[str, object]:
    row = conn.execute("SELECT * FROM job WHERE id = %s", (job_id,)).fetchone()
    assert row is not None
    return dict(row)


def test_enqueue_claim_succeed(conn: Conn, org_id: uuid.UUID) -> None:
    job_id = jobs.enqueue(conn, org_id, KIND, {"x": 1}, created_by="tester")
    job = jobs.claim(conn, "w1", kinds=[KIND])
    assert job is not None and job.id == job_id and job.payload == {"x": 1} and job.attempts == 1
    assert jobs.succeed(conn, job_id, "w1", {"done": True})
    row = _status(conn, job_id)
    assert row["status"] == "succeeded" and row["result"] == {"done": True} and row["locked_by"] is None


def test_other_worker_cannot_complete_a_job_it_does_not_hold(conn: Conn, org_id: uuid.UUID) -> None:
    job_id = jobs.enqueue(conn, org_id, KIND, {}, created_by="tester")
    assert jobs.claim(conn, "w1", kinds=[KIND]) is not None
    assert not jobs.succeed(conn, job_id, "w2")
    assert jobs.fail(conn, job_id, "w2", "nope") is None


def test_failure_retries_with_backoff_then_fails(conn: Conn, org_id: uuid.UUID) -> None:
    job_id = jobs.enqueue(conn, org_id, KIND, {}, created_by="tester", max_attempts=2)
    jobs.claim(conn, "w1", kinds=[KIND])
    assert jobs.fail(conn, job_id, "w1", "boom") == "queued"
    row = _status(conn, job_id)
    assert row["error"] == "boom"
    delay = conn.execute("SELECT run_after - now() AS d FROM job WHERE id = %s", (job_id,)).fetchone()
    assert delay is not None and timedelta(seconds=25) < delay["d"] <= timedelta(seconds=30)
    # Not claimable until the backoff has passed.
    assert jobs.claim(conn, "w1", kinds=[KIND]) is None
    conn.execute("UPDATE job SET run_after = now() WHERE id = %s", (job_id,))
    assert jobs.claim(conn, "w1", kinds=[KIND]) is not None
    assert jobs.fail(conn, job_id, "w1", "boom again") == "failed"
    assert _status(conn, job_id)["finished_at"] is not None


def test_concurrent_claims_get_different_jobs(migrated: str, org_id: uuid.UUID) -> None:
    with connect(migrated, autocommit=True) as a, connect(migrated, autocommit=True) as b:
        first = jobs.enqueue(a, org_id, "test.concurrent", {}, created_by="tester")
        second = jobs.enqueue(a, org_id, "test.concurrent", {}, created_by="tester")
        with a.transaction():
            row = a.execute("SELECT id FROM job WHERE id = %s FOR UPDATE", (first,)).fetchone()
            assert row is not None
            claimed = jobs.claim(b, "w2", kinds=["test.concurrent"])  # skips the locked row
            assert claimed is not None and claimed.id == second


def test_stale_running_job_is_requeued_and_old_worker_loses_it(conn: Conn, org_id: uuid.UUID) -> None:
    job_id = jobs.enqueue(conn, org_id, "test.stale", {}, created_by="tester")
    jobs.claim(conn, "w1", kinds=["test.stale"])
    conn.execute("UPDATE job SET heartbeat_at = now() - interval '10 minutes' WHERE id = %s", (job_id,))
    assert jobs.requeue_stale(conn, timedelta(minutes=2)) >= 1
    assert _status(conn, job_id)["status"] == "queued"
    assert not jobs.heartbeat(conn, job_id, "w1")
    assert not jobs.succeed(conn, job_id, "w1")


def test_kind_filter(conn: Conn, org_id: uuid.UUID) -> None:
    jobs.enqueue(conn, org_id, "test.only_a", {}, created_by="tester")
    assert jobs.claim(conn, "w1", kinds=["test.only_b"]) is None
