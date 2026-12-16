# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Worker loop: claim jobs, run their handler, record the outcome.

Handlers are registered by job kind. A handler receives its own database connection and the
job, and returns a JSON-serializable result. Any exception is recorded as a failed attempt;
the queue retries with backoff. While a handler runs, a background thread sends heartbeats
so the job is not requeued as stale.
"""

from __future__ import annotations

import logging
import signal
import threading
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from openepi.config import Settings, get_settings
from openepi.infra import jobs
from openepi.infra.blobs import BlobStore
from openepi.infra.db import Conn, connect

log = logging.getLogger("openepi.worker")

type Handler = Callable[[Conn, jobs.Job], dict[str, Any] | None]

HANDLERS: dict[str, Handler] = {}


def handler(kind: str) -> Callable[[Handler], Handler]:
    """Register a function as the handler for a job kind."""

    def register(fn: Handler) -> Handler:
        if kind in HANDLERS:
            raise ValueError(f"duplicate handler for job kind {kind!r}")
        HANDLERS[kind] = fn
        return fn

    return register


@handler("system.noop")
def _noop(conn: Conn, job: jobs.Job) -> dict[str, Any]:
    """Does nothing; used to check that a worker is processing jobs."""
    return {"ok": True}


def blob_store() -> BlobStore:
    """The file store handlers read from. Tests replace it."""
    return BlobStore(get_settings().storage_path)


@handler("document.parse")
def _parse_document(conn: Conn, job: jobs.Job) -> dict[str, Any]:
    """Parse a stored version into canonical text and provisions.

    A document that cannot be parsed (no text layer, malformed file) is recorded as failed on
    the version and the job succeeds: retrying would give the same answer. Any other error
    (database, missing file) fails the job so the queue retries it.
    """
    from uuid import UUID

    from openepi.infra import documents
    from openepi.infra.parsers import ParseError, parse

    version_id = UUID(str(job.payload["version_id"]))
    version = documents.load_for_parse(conn, version_id)
    if version is None:
        return {"skipped": "already parsed or not found"}
    data = blob_store().get(version["sha256"])
    try:
        parsed = parse(data, version["media_type"])
    except ParseError as exc:
        documents.mark_parse_failed(conn, version_id, version["org_id"], str(exc))
        return {"parsed": False, "error": str(exc)}
    count = documents.save_parsed(conn, version_id, version["org_id"], parsed)
    return {"parsed": True, "provisions": count, "chars": len(parsed.text)}


class _Heartbeat(threading.Thread):
    def __init__(self, dsn: str, job: jobs.Job, worker_id: str, interval: float) -> None:
        super().__init__(daemon=True, name=f"heartbeat-{job.id}")
        self._dsn, self._job, self._worker_id, self._interval = dsn, job, worker_id, interval
        self._stop_event = threading.Event()

    def run(self) -> None:
        with connect(self._dsn, autocommit=True) as conn:
            while not self._stop_event.wait(self._interval):
                jobs.heartbeat(conn, self._job.id, self._worker_id)

    def stop(self) -> None:
        self._stop_event.set()


def run_one(conn: Conn, settings: Settings, handlers: dict[str, Handler] | None = None) -> bool:
    """Claim and run at most one job. Returns True if a job was processed."""
    handlers = handlers if handlers is not None else HANDLERS
    job = jobs.claim(conn, settings.worker_id, kinds=sorted(handlers))
    if job is None:
        return False
    beat = _Heartbeat(settings.dsn(), job, settings.worker_id, interval=settings.job_stale_after_seconds / 4)
    beat.start()
    try:
        with conn.transaction():
            result = handlers[job.kind](conn, job)
        jobs.succeed(conn, job.id, settings.worker_id, result)
        log.info("job %s (%s) succeeded", job.id, job.kind)
    except Exception as exc:  # the handler's failure is the job's failure, never the worker's
        status = jobs.fail(conn, job.id, settings.worker_id, f"{type(exc).__name__}: {exc}")
        log.warning("job %s (%s) failed, now %s", job.id, job.kind, status, exc_info=True)
    finally:
        beat.stop()
    return True


def main() -> None:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    stopping = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    signal.signal(signal.SIGINT, lambda *_: stopping.set())
    stale_after = timedelta(seconds=settings.job_stale_after_seconds)
    log.info("worker %s started; handling %s", settings.worker_id, ", ".join(sorted(HANDLERS)))
    with connect(settings.dsn(), autocommit=True) as conn:
        conn.execute(f"LISTEN {jobs.NOTIFY_CHANNEL}")
        while not stopping.is_set():
            requeued = jobs.requeue_stale(conn, stale_after)
            if requeued:
                log.warning("requeued %d stale job(s)", requeued)
            if run_one(conn, settings):
                continue
            for _ in conn.notifies(timeout=settings.worker_poll_seconds, stop_after=1):
                pass
    log.info("worker %s stopped", settings.worker_id)


if __name__ == "__main__":
    main()
