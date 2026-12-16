# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
import uuid
from typing import Any

import pytest

from openepi.config import Settings
from openepi.infra import jobs
from openepi.infra.db import Conn
from openepi.worker.main import Handler, run_one

pytestmark = pytest.mark.db


def _settings(dsn: str) -> Settings:
    return Settings(database_url=dsn, worker_id="w-test", job_stale_after_seconds=60)  # type: ignore[arg-type]


def test_successful_handler_marks_job_succeeded(conn: Conn, org_id: uuid.UUID, migrated: str) -> None:
    def ok(c: Conn, job: jobs.Job) -> dict[str, Any]:
        return {"echo": job.payload["n"]}

    handlers: dict[str, Handler] = {"test.worker_ok": ok}
    job_id = jobs.enqueue(conn, org_id, "test.worker_ok", {"n": 7}, created_by="tester")
    assert run_one(conn, _settings(migrated), handlers)
    row = conn.execute("SELECT status, result FROM job WHERE id = %s", (job_id,)).fetchone()
    assert row is not None and row["status"] == "succeeded" and row["result"] == {"echo": 7}


def test_failing_handler_rolls_back_its_writes_and_is_retried(
    conn: Conn, org_id: uuid.UUID, migrated: str
) -> None:
    def boom(c: Conn, job: jobs.Job) -> None:
        c.execute("INSERT INTO access_group (org_id, slug, name) VALUES (%s, 'half-done', 'x')", (org_id,))
        raise RuntimeError("handler exploded")

    handlers: dict[str, Handler] = {"test.worker_boom": boom}
    job_id = jobs.enqueue(conn, org_id, "test.worker_boom", {}, created_by="tester")
    assert run_one(conn, _settings(migrated), handlers)
    row = conn.execute("SELECT status, error FROM job WHERE id = %s", (job_id,)).fetchone()
    assert row is not None and row["status"] == "queued" and "handler exploded" in row["error"]
    leftover = conn.execute(
        "SELECT count(*) AS n FROM access_group WHERE org_id = %s AND slug = 'half-done'", (org_id,)
    ).fetchone()
    assert leftover is not None and leftover["n"] == 0


def test_no_job_returns_false(conn: Conn, migrated: str) -> None:
    assert not run_one(conn, _settings(migrated), {"test.never_enqueued": lambda c, j: None})
