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
    if get_settings().embeddings_url:
        jobs.enqueue(conn, version["org_id"], EMBED_JOB, {"version_id": str(version_id)}, created_by="system")
    settings = get_settings()
    if settings.statements_on_parse and settings.llm_provider != "none":
        from openepi.infra.statements import EXTRACT_JOB

        jobs.enqueue(
            conn, version["org_id"], EXTRACT_JOB, {"version_id": str(version_id), "requested_by": "system"},
            created_by="system", max_attempts=1,
        )  # fmt: skip
    return {"parsed": True, "provisions": count, "chars": len(parsed.text)}


EMBED_JOB = "document.embed"


@handler(EMBED_JOB)
def _embed_document(conn: Conn, job: jobs.Job) -> dict[str, Any]:
    """Embed the provisions of a parsed version that have no embedding for the configured model.

    A failing or unreachable embedding server fails the job, so the queue retries it later;
    keyword search works meanwhile.
    """
    from uuid import UUID

    from openepi.infra.embeddings import embed_version

    settings = get_settings()
    client = settings.embedding_client()
    if client is None:
        return {"skipped": "embeddings are not configured"}
    count = embed_version(conn, client, UUID(str(job.payload["version_id"])))
    return {"embedded": count, "model": settings.embeddings_model}


@handler("statements.extract")
def _extract_statements(conn: Conn, job: jobs.Job) -> dict[str, Any]:
    """Extract statements from a parsed version with the configured model (E4.3).

    Runs once (no automatic retry: each attempt costs model calls). The guardrails decide
    whether the version's source may be sent to the model; a refusal is recorded on the run.
    """
    from uuid import UUID

    from openepi.infra.statements import extract_version

    guard = get_settings().model_guard()
    if guard is None:
        return {"skipped": "text generation is off (OPENEPI_LLM_PROVIDER=none)"}
    return extract_version(
        conn,
        guard,
        UUID(str(job.payload["version_id"])),
        actor_id=str(job.payload.get("requested_by") or "system"),
        job_id=job.id,
    )


@handler("relationships.infer")
def _infer_relationships(conn: Conn, job: jobs.Job) -> dict[str, Any]:
    """Infer implements, exception_to and assigns_responsibility links from a version (E6.3).

    Runs once (no automatic retry: each attempt costs model calls). Candidates are chosen as the
    person who asked, with what they can see when the job runs.
    """
    from uuid import UUID

    from openepi.infra.relationships import infer_version

    guard = get_settings().model_guard()
    if guard is None:
        return {"skipped": "text generation is off (OPENEPI_LLM_PROVIDER=none)"}
    return infer_version(
        conn,
        guard,
        UUID(str(job.payload["version_id"])),
        UUID(str(job.payload["principal_id"])),
        job_id=job.id,
    )


@handler("assessment.run")
def _run_assessment(conn: Conn, job: jobs.Job) -> dict[str, Any]:
    """Answer an assessment (E5): candidates, the guarded model call, verification, outcome.

    Runs once (no automatic retry: each attempt costs a model call). Every ending, including a
    refusal by the guardrails or text generation being off, is stored as the assessment's result.
    """
    from uuid import UUID

    from openepi.infra.assessments import run

    settings = get_settings()
    return run(
        conn,
        settings.model_guard(),
        UUID(str(job.payload["assessment_id"])),
        job.id,
        embedder=settings.embedding_client(),
    )


FETCH_META = ("external_ref", "document_id", "title", "version_label", "effective_from", "instrument_type")


@handler("document.fetch")
def _fetch_document(conn: Conn, job: jobs.Job) -> dict[str, Any]:
    """Fetch a URL on behalf of the principal that asked, then ingest it like an upload.

    The principal's access is checked again now, not when the job was queued. Permanent
    failures (blocked address, 404, unsupported file) end the job with the reason; temporary
    ones (timeouts, 503) raise so the queue retries with backoff.
    """
    from datetime import date
    from uuid import UUID

    from openepi.infra import documents
    from openepi.infra.auth import load_principal
    from openepi.infra.fetch import FetchError
    from openepi.infra.upload_safety import UnsafeUploadError

    payload = job.payload
    principal = load_principal(conn, UUID(str(payload["principal_id"])))
    if principal is None or not principal.has_role("policy_owner"):
        return {"fetched": False, "error": "the requesting principal is disabled or no longer a curator"}
    meta: dict[str, Any] = {k: payload[k] for k in FETCH_META if payload.get(k) is not None}
    if "document_id" in meta:
        meta["document_id"] = UUID(meta["document_id"])
    if "effective_from" in meta:
        meta["effective_from"] = date.fromisoformat(meta["effective_from"])
    try:
        ingested, fetched = documents.ingest_url(
            conn,
            principal,
            blob_store(),
            UUID(str(payload["source_id"])),
            str(payload["url"]),
            get_settings().fetch_policy(),
            **meta,
        )
    except FetchError as exc:
        if exc.retryable and job.attempts < job.max_attempts:
            raise
        return {"fetched": False, "error": str(exc)}
    except (UnsafeUploadError, documents.NotFoundError) as exc:
        return {"fetched": False, "error": str(exc)}
    return {
        "fetched": True,
        "final_url": fetched.final_url,
        "document_id": str(ingested.document_id),
        "version_id": str(ingested.version_id),
        "seq": ingested.seq,
        "created": ingested.created,
    }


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
