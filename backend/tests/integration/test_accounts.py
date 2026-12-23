# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Local sign-in accounts (E9.1): Argon2id hashes, sign-in, lockout, sign-out, password change."""

from __future__ import annotations

import io
import uuid
from typing import Any

import pytest

from openepi import cli
from openepi.config import get_settings
from openepi.core.accounts import MAX_FAILED_ATTEMPTS
from openepi.infra import accounts, auth
from openepi.infra.admin import CLI
from openepi.infra.db import Conn
from tests.integration.conftest import World, bearer

pytestmark = pytest.mark.db

PASSWORD = "correct horse battery staple"


def _slug(w: World) -> str:
    row = w.conn.execute("SELECT slug FROM organization WHERE id = %s", (w.org_id,)).fetchone()
    assert row is not None
    return str(row["slug"])


def _pid(w: World, handle: str) -> uuid.UUID:
    row = w.conn.execute(
        "SELECT id FROM principal WHERE org_id = %s AND handle = %s", (w.org_id, handle)
    ).fetchone()
    assert row is not None
    return uuid.UUID(str(row["id"]))


def _sign_in(w: World, handle: str, password: str, org: str | None = None) -> Any:
    return w.client.post(
        "/v1/auth/sign-in", json={"org": org or _slug(w), "handle": handle, "password": password}
    )


def _audit(w: World, action: str) -> list[dict[str, Any]]:
    return w.conn.execute(
        "SELECT actor_type, actor_id, subject_id, data FROM audit_event WHERE org_id = %s AND action = %s "
        "ORDER BY id",
        (w.org_id, action),
    ).fetchall()


def test_only_an_argon2id_hash_is_stored_and_sign_in_gives_an_expiring_token(world: World) -> None:
    w = world
    accounts.set_password(w.conn, _pid(w, "reader"), PASSWORD, CLI)
    stored = w.conn.execute(
        "SELECT hash FROM password_credential WHERE principal_id = %s", (_pid(w, "reader"),)
    ).fetchone()
    assert stored is not None and stored["hash"].startswith("$argon2id$")
    assert PASSWORD not in stored["hash"]

    r = _sign_in(w, "reader", PASSWORD)
    assert r.status_code == 200, r.text
    body = r.json()
    me = w.client.get("/v1/me", headers=bearer(body["token"]))
    assert me.status_code == 200 and me.json()["handle"] == "reader"
    row = w.conn.execute(
        "SELECT expires_at - created_at AS ttl FROM api_token WHERE principal_id = %s AND kind = 'session'",
        (_pid(w, "reader"),),
    ).fetchone()
    assert row is not None and row["ttl"].total_seconds() == pytest.approx(12 * 3600, abs=5)
    assert _audit(w, "account.signed_in")[0]["subject_id"] == str(_pid(w, "reader"))


def test_every_refusal_looks_the_same_but_the_audit_log_says_why(world: World) -> None:
    w = world
    accounts.set_password(w.conn, _pid(w, "reader"), PASSWORD, CLI)
    service = auth.create_principal(w.conn, w.org_id, "agent", "service", ("reader",))
    answers = [
        _sign_in(w, "reader", "wrong password here"),
        _sign_in(w, "nobody", PASSWORD),
        _sign_in(w, "outsider", PASSWORD),  # a person without a password
        _sign_in(w, "agent", PASSWORD),  # a service identity
        _sign_in(w, "reader", PASSWORD, org="no-such-org"),
    ]
    assert {r.status_code for r in answers} == {401}
    assert len({r.json()["detail"] for r in answers}) == 1
    reasons = [e["data"]["reason"] for e in _audit(w, "account.sign_in_refused")]
    assert reasons == ["wrong_password", "no_password", "service_identity"]
    assert service is not None


def test_five_wrong_passwords_lock_the_account_even_for_the_right_one(world: World) -> None:
    w = world
    pid = _pid(w, "reader")
    accounts.set_password(w.conn, pid, PASSWORD, CLI)
    for _ in range(MAX_FAILED_ATTEMPTS):
        assert _sign_in(w, "reader", "wrong password here").status_code == 401
    locked = _sign_in(w, "reader", PASSWORD)
    assert locked.status_code == 401
    assert _audit(w, "account.sign_in_refused")[-1]["data"]["reason"] == "locked"
    assert "locked_until" in _audit(w, "account.sign_in_refused")[-2]["data"]

    # The lock ends on its own; here an operator clears it.
    cli_unlock(w)
    assert _sign_in(w, "reader", PASSWORD).status_code == 200


def cli_unlock(w: World) -> None:
    from openepi.infra import admin

    admin.unlock(w.conn, w.org_id, "reader")
    assert _audit(w, "account.unlocked")


def test_a_success_resets_the_count_and_a_lock_expires(world: World) -> None:
    w = world
    pid = _pid(w, "reader")
    accounts.set_password(w.conn, pid, PASSWORD, CLI)
    for _ in range(MAX_FAILED_ATTEMPTS - 1):
        _sign_in(w, "reader", "wrong password here")
    assert _sign_in(w, "reader", PASSWORD).status_code == 200
    _sign_in(w, "reader", "wrong password here")
    row = w.conn.execute(
        "SELECT failed_attempts FROM password_credential WHERE principal_id = %s", (pid,)
    ).fetchone()
    assert row is not None and row["failed_attempts"] == 1

    w.conn.execute(
        "UPDATE password_credential SET locked_until = now() - interval '1 second' WHERE principal_id = %s",
        (pid,),
    )
    assert _sign_in(w, "reader", PASSWORD).status_code == 200


def test_a_disabled_person_cannot_sign_in_and_sessions_stop_working(world: World) -> None:
    w = world
    pid = _pid(w, "reader")
    accounts.set_password(w.conn, pid, PASSWORD, CLI)
    token = _sign_in(w, "reader", PASSWORD).json()["token"]
    w.conn.execute("UPDATE principal SET disabled = true WHERE id = %s", (pid,))
    assert _sign_in(w, "reader", PASSWORD).status_code == 401
    assert w.client.get("/v1/me", headers=bearer(token)).status_code == 401
    assert _audit(w, "account.sign_in_refused")[-1]["data"]["reason"] == "disabled"


def test_sign_out_ends_only_that_session(world: World) -> None:
    w = world
    accounts.set_password(w.conn, _pid(w, "reader"), PASSWORD, CLI)
    first = bearer(_sign_in(w, "reader", PASSWORD).json()["token"])
    second = bearer(_sign_in(w, "reader", PASSWORD).json()["token"])
    assert w.client.post("/v1/auth/sign-out", headers=first).status_code == 204
    assert w.client.get("/v1/me", headers=first).status_code == 401
    assert w.client.get("/v1/me", headers=second).status_code == 200
    # An operator-issued token is not a session: signing out with it changes nothing.
    assert w.client.post("/v1/auth/sign-out", headers=w.reader).status_code == 204
    assert w.client.get("/v1/me", headers=w.reader).status_code == 200
    assert len(_audit(w, "account.signed_out")) == 1


def test_changing_a_password_needs_the_current_one_and_ends_every_session(world: World) -> None:
    w = world
    accounts.set_password(w.conn, _pid(w, "reader"), PASSWORD, CLI)
    session = bearer(_sign_in(w, "reader", PASSWORD).json()["token"])
    new = "a different long passphrase"

    wrong = w.client.post(
        "/v1/auth/password", json={"current_password": "not it at all", "new_password": new}, headers=session
    )
    assert wrong.status_code == 403
    weak = w.client.post(
        "/v1/auth/password", json={"current_password": PASSWORD, "new_password": "short"}, headers=session
    )
    assert weak.status_code == 422 and "at least 12" in weak.json()["detail"]

    ok = w.client.post(
        "/v1/auth/password", json={"current_password": PASSWORD, "new_password": new}, headers=session
    )
    assert ok.status_code == 204
    assert w.client.get("/v1/me", headers=session).status_code == 401
    assert w.client.get("/v1/me", headers=w.reader).status_code == 200  # issued tokens are kept
    assert _sign_in(w, "reader", PASSWORD).status_code == 401
    assert _sign_in(w, "reader", new).status_code == 200
    assert _audit(w, "account.password_change_refused")
    assert _audit(w, "account.password_set")[-1]["actor_type"] == "user"


def test_wrong_current_passwords_count_towards_the_lockout(world: World) -> None:
    w = world
    accounts.set_password(w.conn, _pid(w, "reader"), PASSWORD, CLI)
    session = bearer(_sign_in(w, "reader", PASSWORD).json()["token"])
    for _ in range(MAX_FAILED_ATTEMPTS):
        w.client.post(
            "/v1/auth/password",
            json={"current_password": "guessing again", "new_password": "a different long passphrase"},
            headers=session,
        )
    assert _sign_in(w, "reader", PASSWORD).status_code == 401
    assert _audit(w, "account.sign_in_refused")[-1]["data"]["reason"] == "locked"


def test_service_identities_cannot_have_a_password(world: World) -> None:
    w = world
    agent = auth.create_principal(w.conn, w.org_id, "agent", "service", ("reader",))
    with pytest.raises(accounts.PasswordRefusedError):
        accounts.set_password(w.conn, agent, PASSWORD, CLI)


@pytest.fixture
def env(migrated: str, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("OPENEPI_DATABASE_URL", migrated)
    get_settings.cache_clear()
    yield migrated
    get_settings.cache_clear()


def test_the_cli_reads_the_password_from_standard_input(
    env: str, conn: Conn, monkeypatch: pytest.MonkeyPatch
) -> None:
    slug = f"o-{uuid.uuid4().hex[:8]}"
    cli.main(["bootstrap", "--org", slug, "--name", "Example", "--admin", "root"])
    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))
    cli.main(["principal", "password", "--org", slug, "--handle", "root"])
    session = accounts.sign_in(conn, slug, "root", PASSWORD, session_hours=1)
    assert auth.authenticate(conn, session.token) is not None

    monkeypatch.setattr("sys.stdin", io.StringIO("short\n"))
    with pytest.raises(SystemExit):
        cli.main(["principal", "password", "--org", slug, "--handle", "root"])
