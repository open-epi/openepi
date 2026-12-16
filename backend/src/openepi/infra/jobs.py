# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Background job queue on Postgres (FOR UPDATE SKIP LOCKED + LISTEN/NOTIFY).

Lifecycle: queued -> running -> succeeded | failed (| cancelled). A failed attempt is
retried with exponential backoff until max_attempts. A running job whose heartbeat is older
than the stale threshold is put back in the queue by requeue_stale().
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

from openepi.infra.db import Conn

NOTIFY_CHANNEL = "openepi_jobs"
BACKOFF_BASE = timedelta(seconds=30)
BACKOFF_FACTOR = 4


@dataclass(frozen=True)
class Job:
    id: UUID
    org_id: UUID
    kind: str
    payload: dict[str, Any]
    attempts: int
    max_attempts: int


def backoff(attempts: int) -> timedelta:
    """Delay before retry number `attempts` (1-based): 30 s, 2 min, 8 min, ..."""
    factor: int = BACKOFF_FACTOR ** max(attempts - 1, 0)
    return BACKOFF_BASE * factor


def enqueue(
    conn: Conn,
    org_id: UUID,
    kind: str,
    payload: dict[str, Any],
    created_by: str,
    max_attempts: int = 3,
) -> UUID:
    row = conn.execute(
        """INSERT INTO job (org_id, kind, payload, created_by, max_attempts)
           VALUES (%s, %s, %s, %s, %s) RETURNING id""",
        (org_id, kind, Jsonb(payload), created_by, max_attempts),
    ).fetchone()
    assert row is not None
    conn.execute("SELECT pg_notify(%s, %s)", (NOTIFY_CHANNEL, kind))
    return UUID(str(row["id"]))


def claim(conn: Conn, worker_id: str, kinds: list[str] | None = None) -> Job | None:
    """Claim the oldest ready job (optionally of the given kinds) for this worker."""
    with conn.transaction():
        row = conn.execute(
            """SELECT id FROM job
               WHERE status = 'queued' AND run_after <= now()
                 AND (%(kinds)s::text[] IS NULL OR kind = ANY(%(kinds)s::text[]))
               ORDER BY run_after, created_at
               FOR UPDATE SKIP LOCKED
               LIMIT 1""",
            {"kinds": kinds},
        ).fetchone()
        if row is None:
            return None
        job = conn.execute(
            """UPDATE job
               SET status = 'running', attempts = attempts + 1, locked_by = %s,
                   locked_at = now(), heartbeat_at = now(), started_at = coalesce(started_at, now()),
                   error = NULL
               WHERE id = %s
               RETURNING id, org_id, kind, payload, attempts, max_attempts""",
            (worker_id, row["id"]),
        ).fetchone()
    assert job is not None
    return Job(**job)


def heartbeat(
    conn: Conn, job_id: UUID, worker_id: str, progress: float | None = None, message: str | None = None
) -> bool:
    """Record liveness (and optional progress). False if this worker no longer holds the job."""
    cur = conn.execute(
        """UPDATE job SET heartbeat_at = now(),
                          progress = coalesce(%s, progress),
                          progress_message = coalesce(%s, progress_message)
           WHERE id = %s AND status = 'running' AND locked_by = %s""",
        (progress, message, job_id, worker_id),
    )
    return cur.rowcount == 1


def succeed(conn: Conn, job_id: UUID, worker_id: str, result: dict[str, Any] | None = None) -> bool:
    cur = conn.execute(
        """UPDATE job SET status = 'succeeded', result = %s, progress = 100, finished_at = now(),
                          locked_by = NULL, locked_at = NULL
           WHERE id = %s AND status = 'running' AND locked_by = %s""",
        (Jsonb(result or {}), job_id, worker_id),
    )
    return cur.rowcount == 1


def fail(conn: Conn, job_id: UUID, worker_id: str, error: str) -> str | None:
    """Record a failed attempt. Returns the new status ('queued' for a retry, or 'failed')."""
    row = conn.execute(
        """UPDATE job SET
               status = CASE WHEN attempts < max_attempts THEN 'queued' ELSE 'failed' END,
               run_after = CASE WHEN attempts < max_attempts
                                THEN now() + %s * (%s::numeric ^ (attempts - 1))
                                ELSE run_after END,
               finished_at = CASE WHEN attempts < max_attempts THEN NULL ELSE now() END,
               error = left(%s, 4000), locked_by = NULL, locked_at = NULL
           WHERE id = %s AND status = 'running' AND locked_by = %s
           RETURNING status""",
        (BACKOFF_BASE, BACKOFF_FACTOR, error, job_id, worker_id),
    ).fetchone()
    return None if row is None else str(row["status"])


def requeue_stale(conn: Conn, stale_after: timedelta) -> int:
    """Put running jobs whose worker stopped sending heartbeats back in the queue."""
    cur = conn.execute(
        """UPDATE job SET status = 'queued', locked_by = NULL, locked_at = NULL,
                          error = 'worker stopped responding; requeued'
           WHERE status = 'running' AND heartbeat_at < now() - %s""",
        (stale_after,),
    )
    return cur.rowcount
