# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Command line.

    openepi migrate | api | worker | openapi
    openepi bootstrap --org SLUG --name NAME --admin HANDLE
    openepi group add --org SLUG --slug SLUG --name NAME
    openepi principal add --org SLUG --handle H [--service] --role R ... [--group G ...]
    openepi token create --org SLUG --handle H --name NAME [--role R ...] [--group G ...] [--expires-days N]
    openepi token list --org SLUG --handle H
    openepi token revoke --org SLUG --handle H
    openepi embed backfill
    openepi llm show | check
    openepi extract backfill
    openepi dataset fetch MANIFEST.yaml --org SLUG --as HANDLE [--accept-changed] [--pin OUT.yaml]

Commands that print a token print only the token, on stdout, so it can be captured by a
script. It is shown once and cannot be recovered.
"""

from __future__ import annotations

import argparse
import getpass
import logging
import sys
from pathlib import Path

from openepi.config import Settings, get_settings


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="openepi")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("migrate", help="apply pending database migrations")
    api = sub.add_parser("api", help="run the HTTP API")
    api.add_argument("--host", default="0.0.0.0")  # noqa: S104 - container entry point, behind the proxy
    api.add_argument("--port", type=int, default=8000)
    sub.add_parser("worker", help="run the background worker")
    sub.add_parser("openapi", help="print the API's OpenAPI schema (JSON); needs no database")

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

    p_pw = p_sub.add_parser(
        "password", help="set a person's sign-in password, read from the terminal or standard input"
    )
    p_pw.add_argument("--org", required=True)
    p_pw.add_argument("--handle", required=True)
    p_unlock = p_sub.add_parser("unlock", help="clear a sign-in lockout after repeated wrong passwords")
    p_unlock.add_argument("--org", required=True)
    p_unlock.add_argument("--handle", required=True)

    token = sub.add_parser("token", help="API tokens").add_subparsers(dest="action", required=True)
    t_new = token.add_parser("create", help="prints a new token")
    t_new.add_argument("--org", required=True)
    t_new.add_argument("--handle", required=True)
    t_new.add_argument("--name", required=True, help="what the token is for")
    t_new.add_argument("--role", action="append", help="limit the token to this role (repeatable)")
    t_new.add_argument("--group", action="append", help="limit the token to this access group (repeatable)")
    t_new.add_argument("--expires-days", type=int, help="days until the token expires (default: never)")
    t_list = token.add_parser("list", help="a principal's tokens, without the tokens themselves")
    t_list.add_argument("--org", required=True)
    t_list.add_argument("--handle", required=True)
    t_rev = token.add_parser("revoke", help="revokes every token of a principal")
    t_rev.add_argument("--org", required=True)
    t_rev.add_argument("--handle", required=True)

    dataset = sub.add_parser("dataset", help="public document datasets").add_subparsers(
        dest="action", required=True
    )
    d_fetch = dataset.add_parser("fetch", help="fetch every document in a manifest into its source")
    d_fetch.add_argument("manifest", type=Path)
    d_fetch.add_argument("--org", required=True)
    d_fetch.add_argument(
        "--as", dest="handle", required=True, help="curator or admin the fetch is recorded as"
    )
    d_fetch.add_argument("--accept-changed", action="store_true", help="store documents whose bytes changed")
    d_fetch.add_argument(
        "--pin", type=Path, help="write the manifest with fetched sha256 values to this file"
    )

    embed = sub.add_parser("embed", help="semantic search embeddings").add_subparsers(
        dest="action", required=True
    )
    embed.add_parser("backfill", help="queue embedding of every parsed version that lacks embeddings")

    llm = sub.add_parser("llm", help="text generation model").add_subparsers(dest="action", required=True)
    llm.add_parser("show", help="print the configured provider and model (no request is sent)")
    llm.add_parser("check", help="send one fixed test prompt to the configured model and report the result")

    xref = sub.add_parser("references", help="cross-references").add_subparsers(dest="action", required=True)
    xref.add_parser(
        "backfill", help="find cross-references in parsed versions scanned by an older extractor or none"
    )
    return parser


def _references_backfill(settings: Settings) -> int:
    from openepi.infra.db import connect
    from openepi.infra.extraction import extract_version, versions_needing_extraction

    totals = dict.fromkeys(("references", "defined_terms", "dated_statements", "injection_flags"), 0)
    with connect(settings.dsn()) as conn, conn.transaction():
        versions = versions_needing_extraction(conn)
        for version_id in versions:
            for key, n in extract_version(conn, version_id).items():
                totals[key] += n
    print(
        f"scanned {len(versions)} version(s); {totals['references']} cross-reference(s), "
        f"{totals['defined_terms']} defined term(s), {totals['dated_statements']} dated statement(s), "
        f"{totals['injection_flags']} injection flag(s) found"
    )
    return 0


def _llm_command(args: argparse.Namespace, settings: Settings) -> int:
    from openepi.infra.llm import LLMError, Message, build_client

    try:
        config = settings.llm_config()
    except ValueError as exc:
        print(f"openepi: {exc}", file=sys.stderr)
        return 2
    if config is None:
        print("text generation is off (OPENEPI_LLM_PROVIDER=none)")
        return 0
    defaults = {
        "anthropic": "Anthropic API (SDK default)",
        "bedrock": f"Amazon Bedrock, region {config.aws_region or 'from AWS_REGION'} (SDK default)",
        "foundry": f"Microsoft Foundry resource {config.azure_resource} (SDK default)",
    }
    endpoint = config.base_url or defaults.get(config.provider, "")
    print(f"provider: {config.provider}\nmodel:    {config.model}\nendpoint: {endpoint}")
    if config.extra_headers:  # names only: values may be secrets
        print(f"headers:  {', '.join(sorted(config.extra_headers))}")
    if settings.llm_self_hosted:
        print("reach:    self-hosted (OPENEPI_LLM_SELF_HOSTED)")
    else:
        print("reach:    external; text from sources limited to self-hosted models is never sent")
    tokens = settings.llm_monthly_token_budget
    cost = settings.llm_monthly_cost_budget
    print(f"budget:   {tokens or 'no'} token limit, {cost or 'no'} spending limit per organization per month")
    if args.action == "show":
        return 0
    try:
        completion = build_client(config).complete(
            "You are a connectivity check. Answer with exactly one word.",
            [Message("user", "Reply with the word OK.")],
            max_output_tokens=4_000,
        )
    except LLMError as exc:
        print(f"openepi: {exc}", file=sys.stderr)
        return 1
    if completion.refused:
        print(f"openepi: model {completion.model!r} declined the test prompt", file=sys.stderr)
        return 1
    note = " (served by the refusal fallback)" if completion.served_by_fallback else ""
    print(f"answered by {completion.model}{note}: {completion.text.strip()[:80]!r}")
    return 0


def _embed_backfill(settings: Settings) -> int:
    from openepi.infra import jobs
    from openepi.infra.admin import AdminError
    from openepi.infra.db import connect

    if not settings.embeddings_url:
        raise AdminError("set OPENEPI_EMBEDDINGS_URL first")
    with connect(settings.dsn()) as conn, conn.transaction():
        versions = conn.execute(
            """SELECT v.id, v.org_id FROM document_version v
               WHERE v.parse_status = 'parsed' AND EXISTS (
                   SELECT 1 FROM provision_search ps WHERE ps.version_id = v.id AND NOT EXISTS (
                       SELECT 1 FROM provision_embedding e
                       WHERE e.provision_id = ps.provision_id AND e.model = %s))""",
            (settings.embeddings_model,),
        ).fetchall()
        for v in versions:
            jobs.enqueue(conn, v["org_id"], "document.embed", {"version_id": str(v["id"])}, created_by="cli")
    print(f"queued {len(versions)} version(s) for embedding with {settings.embeddings_model}")
    return 0


def _dataset_fetch(args: argparse.Namespace, settings: Settings) -> int:
    from openepi.infra import admin, datasets
    from openepi.infra.auth import load_principal
    from openepi.infra.blobs import BlobStore
    from openepi.infra.db import connect

    try:
        manifest = datasets.load_manifest(args.manifest)
    except (OSError, datasets.ManifestError) as exc:
        raise admin.AdminError(str(exc)) from exc
    with connect(settings.dsn(), autocommit=True) as conn:  # each document commits on its own
        principal = load_principal(conn, admin.principal_id(conn, admin.org_id(conn, args.org), args.handle))
        if principal is None or not principal.has_role("policy_owner"):
            raise admin.AdminError(f"{args.handle!r} is disabled or is not a curator")
        reports = datasets.run(
            conn,
            principal,
            BlobStore(settings.storage_path),
            manifest,
            settings.fetch_policy(),
            accept_changed=args.accept_changed,
        )
    for r in reports:
        print(f"{r.outcome:<12} {r.ref}  {r.sha256 or '-'}  {r.detail}".rstrip())
    if args.pin:
        args.pin.write_text(datasets.pinned(manifest, reports), encoding="utf-8")
    problems = sum(r.outcome in ("failed", "changed") for r in reports)
    return 1 if problems else 0


def _read_password() -> str:
    """From the terminal (asked twice, not echoed) or one line of standard input; never argv."""
    if sys.stdin.isatty():
        first = getpass.getpass("New password: ")
        if getpass.getpass("Repeat it: ") != first:
            raise SystemExit("the passwords differ; nothing was changed")
        return first
    return sys.stdin.readline().rstrip("\r\n")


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
        elif args.command == "principal" and args.action == "password":
            admin.set_password(conn, admin.org_id(conn, args.org), args.handle, _read_password())
            out.info("password set for %s; their sign-in sessions ended", args.handle)
        elif args.command == "principal" and args.action == "unlock":
            admin.unlock(conn, admin.org_id(conn, args.org), args.handle)
            out.info("%s unlocked", args.handle)
        elif args.command == "principal":
            kind = "service" if args.service else "user"
            roles = tuple(args.role) or ("reader",)
            admin.add_principal(
                conn, admin.org_id(conn, args.org), args.handle, kind, roles, tuple(args.group)
            )
            out.info("%s %s created with roles %s", kind, args.handle, ", ".join(roles))
        elif args.command == "token" and args.action == "create":
            print(
                admin.issue_token(
                    conn, admin.org_id(conn, args.org), args.handle, args.name,
                    roles=args.role, groups=args.group, expires_days=args.expires_days,
                )
            )  # fmt: skip
        elif args.command == "token" and args.action == "list":
            for t in admin.list_tokens(conn, admin.org_id(conn, args.org), args.handle):
                print(t)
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
    elif args.command == "openapi":
        import json

        from openepi.api.app import create_app

        print(json.dumps(create_app(settings).openapi(), indent=1, sort_keys=True))
    elif args.command == "worker":
        from openepi.worker.main import main as worker_main

        worker_main()
    else:
        from openepi.infra.admin import AdminError

        try:
            if args.command in ("extract", "references"):
                sys.exit(_references_backfill(settings))
            if args.command == "llm":
                sys.exit(_llm_command(args, settings))
            if args.command == "embed":
                sys.exit(_embed_backfill(settings))
            if args.command == "dataset":
                sys.exit(_dataset_fetch(args, settings))
            _admin_command(args, settings.dsn())
        except AdminError as exc:
            sys.exit(f"openepi: {exc}")


if __name__ == "__main__":
    main()
