# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Command line.

    openepi migrate | api | worker
    openepi bootstrap --org SLUG --name NAME --admin HANDLE
    openepi group add --org SLUG --slug SLUG --name NAME
    openepi principal add --org SLUG --handle H [--service] --role R ... [--group G ...]
    openepi token create --org SLUG --handle H --name NAME
    openepi token revoke --org SLUG --handle H

Commands that print a token print only the token, on stdout, so it can be captured by a
script. It is shown once and cannot be recovered.
"""

from __future__ import annotations

import argparse
import logging
import sys

from openepi.config import get_settings


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="openepi")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("migrate", help="apply pending database migrations")
    api = sub.add_parser("api", help="run the HTTP API")
    api.add_argument("--host", default="0.0.0.0")  # noqa: S104 - container entry point, behind the proxy
    api.add_argument("--port", type=int, default=8000)
    sub.add_parser("worker", help="run the background worker")

    boot = sub.add_parser("bootstrap", help="create an organization and its first admin; prints a token")
    boot.add_argument("--org", required=True, help="organization slug")
    boot.add_argument("--name", required=True, help="organization display name")
    boot.add_argument("--admin", required=True, help="handle of the first administrator")

    group = sub.add_parser("group", help="access groups").add_subparsers(dest="action", required=True)
    g_add = group.add_parser("add")
    g_add.add_argument("--org", required=True)
    g_add.add_argument("--slug", required=True)
    g_add.add_argument("--name", required=True)

    principal = sub.add_parser("principal", help="users and service identities")
    p_sub = principal.add_subparsers(dest="action", required=True)
    p_add = p_sub.add_parser("add")
    p_add.add_argument("--org", required=True)
    p_add.add_argument("--handle", required=True)
    p_add.add_argument("--service", action="store_true", help="a service identity, such as an AI agent")
    p_add.add_argument("--role", action="append", default=[], help="reader, reviewer, policy_owner or admin")
    p_add.add_argument("--group", action="append", default=[], help="access group slug")

    token = sub.add_parser("token", help="API tokens").add_subparsers(dest="action", required=True)
    t_new = token.add_parser("create", help="prints a new token")
    t_new.add_argument("--org", required=True)
    t_new.add_argument("--handle", required=True)
    t_new.add_argument("--name", required=True, help="what the token is for")
    t_rev = token.add_parser("revoke", help="revokes every token of a principal")
    t_rev.add_argument("--org", required=True)
    t_rev.add_argument("--handle", required=True)
    return parser


def _admin_command(args: argparse.Namespace, dsn: str) -> None:
    from openepi.infra import admin
    from openepi.infra.db import connect

    out = logging.getLogger("openepi.cli")
    with connect(dsn) as conn, conn.transaction():
        if args.command == "bootstrap":
            org, created = admin.ensure_org(conn, args.org, args.name)
            admin.add_principal(conn, org, args.admin, "user", ("admin",))
            out.info(
                "organization %s %s; admin %s created",
                args.org,
                "created" if created else "exists",
                args.admin,
            )
            print(admin.issue_token(conn, org, args.admin, "bootstrap"))
        elif args.command == "group":
            admin.add_group(conn, admin.org_id(conn, args.org), args.slug, args.name)
            out.info("access group %s created", args.slug)
        elif args.command == "principal":
            kind = "service" if args.service else "user"
            roles = tuple(args.role) or ("reader",)
            admin.add_principal(
                conn, admin.org_id(conn, args.org), args.handle, kind, roles, tuple(args.group)
            )
            out.info("%s %s created with roles %s", kind, args.handle, ", ".join(roles))
        elif args.command == "token" and args.action == "create":
            print(admin.issue_token(conn, admin.org_id(conn, args.org), args.handle, args.name))
        elif args.command == "token" and args.action == "revoke":
            n = admin.revoke_tokens(conn, admin.org_id(conn, args.org), args.handle)
            out.info("%d token(s) revoked", n)


def main(argv: list[str] | None = None) -> None:
    args = _parser().parse_args(argv)
    settings = get_settings()
    logging.basicConfig(
        level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s", stream=sys.stderr
    )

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
    else:
        from openepi.infra.admin import AdminError

        try:
            _admin_command(args, settings.dsn())
        except AdminError as exc:
            sys.exit(f"openepi: {exc}")


if __name__ == "__main__":
    main()
