# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Command line: `openepi migrate | api | worker`."""

from __future__ import annotations

import argparse
import logging

from openepi.config import get_settings


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="openepi")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("migrate", help="apply pending database migrations")
    api = sub.add_parser("api", help="run the HTTP API")
    api.add_argument("--host", default="0.0.0.0")  # noqa: S104 - container entry point, behind the proxy
    api.add_argument("--port", type=int, default=8000)
    sub.add_parser("worker", help="run the background worker")
    args = parser.parse_args(argv)
    settings = get_settings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    if args.command == "migrate":
        from openepi.infra import migrations
        from openepi.infra.db import connect

        with connect(settings.dsn()) as conn:
            applied = migrations.apply(conn)
        logging.getLogger("openepi").info("migrations applied: %s", ", ".join(applied) or "none pending")
    elif args.command == "api":
        import uvicorn

        uvicorn.run(
            "openepi.api.main:app",
            host=args.host,
            port=args.port,
            proxy_headers=True,
            server_header=False,
            log_level=settings.log_level.lower(),
        )
    elif args.command == "worker":
        from openepi.worker.main import main as worker_main

        worker_main()


if __name__ == "__main__":
    main()
