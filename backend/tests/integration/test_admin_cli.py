# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import uuid

import pytest

from openepi import cli
from openepi.config import get_settings
from openepi.infra import auth
from openepi.infra.db import Conn

pytestmark = pytest.mark.db


@pytest.fixture
def env(migrated: str, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("OPENEPI_DATABASE_URL", migrated)
    get_settings.cache_clear()
    yield migrated  # type: ignore[misc]
    get_settings.cache_clear()


def test_bootstrap_group_principal_and_tokens(
    env: str, conn: Conn, capsys: pytest.CaptureFixture[str]
) -> None:
    slug = f"o-{uuid.uuid4().hex[:8]}"
    cli.main(["bootstrap", "--org", slug, "--name", "Example", "--admin", "root"])
    admin_token = capsys.readouterr().out.strip()
    admin = auth.authenticate(conn, admin_token)
    assert admin is not None and admin.is_admin and admin.handle == "root"

    cli.main(["group", "add", "--org", slug, "--slug", "hr", "--name", "HR"])
    cli.main(
        [
            "principal",
            "add",
            "--org",
            slug,
            "--handle",
            "agent",
            "--service",
            "--role",
            "reader",
            "--group",
            "hr",
        ]
    )
    cli.main(["token", "create", "--org", slug, "--handle", "agent", "--name", "ci"])
    agent_token = capsys.readouterr().out.strip()
    agent = auth.authenticate(conn, agent_token)
    assert (
        agent is not None
        and agent.kind == "service"
        and agent.roles == {"reader"}
        and len(agent.access_groups) == 1
    )

    cli.main(["token", "revoke", "--org", slug, "--handle", "agent"])
    assert auth.authenticate(conn, agent_token) is None

    actions = {
        r["action"]
        for r in conn.execute(
            "SELECT action FROM audit_event a JOIN organization o ON o.id = a.org_id WHERE o.slug = %s",
            (slug,),
        ).fetchall()
    }
    assert {
        "organization.created",
        "principal.created",
        "access_group.created",
        "api_token.created",
        "api_token.revoked",
    } <= actions


def test_errors_exit_with_a_message(env: str) -> None:
    with pytest.raises(SystemExit, match="no organization"):
        cli.main(["token", "create", "--org", "missing-org", "--handle", "x", "--name", "y"])
    slug = f"o-{uuid.uuid4().hex[:8]}"
    cli.main(["bootstrap", "--org", slug, "--name", "E", "--admin", "root"])
    with pytest.raises(SystemExit, match="already exists"):
        cli.main(["bootstrap", "--org", slug, "--name", "E", "--admin", "root"])
    with pytest.raises(SystemExit, match="unknown roles"):
        cli.main(["principal", "add", "--org", slug, "--handle", "z", "--role", "superuser"])
