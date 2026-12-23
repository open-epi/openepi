# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""FastAPI application. Every public route lives under /v1."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import APIRouter, FastAPI, Request, Response
from psycopg_pool import ConnectionPool
from pydantic import BaseModel

from openepi import __version__
from openepi.config import Settings, get_settings
from openepi.infra.blobs import BlobStore
from openepi.infra.db import Conn, create_pool

log = logging.getLogger("openepi.api")

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
    "Cache-Control": "no-store",
}


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    database: Literal["ok", "unavailable"]


def create_app(settings: Settings | None = None, pool: ConnectionPool[Conn] | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        owned = pool is None
        app.state.settings = settings
        app.state.blobs = BlobStore(settings.storage_path)
        app.state.pool = pool or create_pool(
            settings.dsn(), settings.db_pool_min, settings.db_pool_max, settings.db_app_role or None
        )
        if owned:
            app.state.pool.open(wait=False)
        try:
            yield
        finally:
            if owned:
                app.state.pool.close()

    app = FastAPI(
        title="OpenEPI",
        version=__version__,
        summary="Evidence-first, verifiable policy intelligence for humans and AI agents.",
        license_info={"name": "AGPL-3.0-only", "identifier": "AGPL-3.0-only"},
        openapi_url="/v1/openapi.json",
        docs_url="/v1/docs",
        redoc_url=None,
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def security_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        is_docs = request.url.path == "/v1/docs"
        for name, value in SECURITY_HEADERS.items():
            if is_docs and name == "Content-Security-Policy":
                continue  # Swagger UI needs scripts; it is served only to the operator's browser
            response.headers.setdefault(name, value)
        return response

    app.state.opa = settings.opa_client()  # None: OpenEPI decides access by itself

    v1 = APIRouter(prefix="/v1")

    @v1.get("/health", response_model=Health, tags=["system"])
    def health(request: Request, response: Response) -> Health:
        """Liveness and database reachability. Reveals no configuration."""
        database: Literal["ok", "unavailable"] = "ok"
        try:
            with request.app.state.pool.connection(timeout=2) as conn:
                conn.execute("SELECT 1")
        except Exception:  # any failure means unavailable; details go to the log only
            log.warning("health check: database unavailable", exc_info=True)
            database = "unavailable"
        if database != "ok":
            response.status_code = 503
        return Health(status="ok" if database == "ok" else "degraded", version=__version__, database=database)

    app.include_router(v1)
    from openepi.api import (
        accounts,
        assessments,
        documents,
        evidence,
        jobs,
        model_calls,
        references,
        relationships,
        reviews,
        search,
        statements,
        system,
        tokens,
    )

    app.include_router(system.router)
    app.include_router(documents.router)
    app.include_router(jobs.router)
    app.include_router(evidence.router)
    app.include_router(search.router)
    app.include_router(references.router)
    app.include_router(model_calls.router)
    app.include_router(statements.router)
    app.include_router(assessments.router)
    app.include_router(reviews.router)
    app.include_router(accounts.router)
    app.include_router(tokens.router)
    app.include_router(relationships.router)
    return app
