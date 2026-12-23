# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Local sign-in accounts (E9.1): sign in with a password, sign out, change your password."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from openepi.api.deps import CurrentPrincipal, DbConn
from openepi.core.accounts import MAX_PASSWORD_CHARS, password_problem
from openepi.infra import accounts

router = APIRouter(prefix="/v1/auth", tags=["accounts"])

# One answer for every refused sign-in: unknown account, wrong password, locked or disabled.
SIGN_IN_REFUSED = "sign-in refused: check the organization, handle and password, or try again later"
_PASSWORD = Field(min_length=1, max_length=MAX_PASSWORD_CHARS * 4)  # bytes vs characters; rules check


class SignInRequest(BaseModel):
    org: str = Field(min_length=1, max_length=64, description="Organization slug")
    handle: str = Field(min_length=1, max_length=200)
    password: str = _PASSWORD


class SignedIn(BaseModel):
    token: str = Field(description="Send as `Authorization: Bearer <token>`. Shown once")
    token_type: str = "bearer"  # noqa: S105 - the OAuth token type, not a secret
    expires_at: datetime
    principal_id: UUID


class PasswordChange(BaseModel):
    current_password: str = _PASSWORD
    new_password: str = _PASSWORD


def _refused(code: int, detail: str) -> JSONResponse:
    # Returned, not raised, so the transaction commits and the refusal stays in the audit log.
    headers = {"WWW-Authenticate": "Bearer"} if code == status.HTTP_401_UNAUTHORIZED else None
    return JSONResponse({"detail": detail}, status_code=code, headers=headers)


@router.post(
    "/sign-in",
    response_model=SignedIn,
    responses={401: {"description": SIGN_IN_REFUSED}},
)
def sign_in(body: SignInRequest, request: Request, conn: DbConn) -> Any:
    """Exchange a person's password for an API token that expires. Five wrong passwords in a row
    lock the account for 15 minutes. Service identities cannot sign in; they use issued tokens."""
    try:
        session = accounts.sign_in(
            conn, body.org, body.handle, body.password, request.app.state.settings.session_hours
        )
    except accounts.SignInRefusedError:
        return _refused(status.HTTP_401_UNAUTHORIZED, SIGN_IN_REFUSED)
    return SignedIn(token=session.token, expires_at=session.expires_at, principal_id=session.principal_id)


@router.post("/sign-out", status_code=status.HTTP_204_NO_CONTENT)
def sign_out(conn: DbConn, principal: CurrentPrincipal) -> Response:
    """End the session this token came from. Tokens issued by an operator are not affected;
    revoke those with `openepi token revoke`."""
    accounts.sign_out(conn, principal)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(body: PasswordChange, conn: DbConn, principal: CurrentPrincipal) -> Response:
    """Change your own password. Every sign-in session of yours ends, including this one."""
    problem = password_problem(body.new_password, principal.handle)
    if problem:
        return _refused(status.HTTP_422_UNPROCESSABLE_CONTENT, problem)
    try:
        accounts.change_password(conn, principal, body.current_password, body.new_password)
    except accounts.SignInRefusedError:
        return _refused(status.HTTP_403_FORBIDDEN, "the current password is wrong, or the account is locked")
    except accounts.PasswordRefusedError:
        return _refused(status.HTTP_422_UNPROCESSABLE_CONTENT, "this account cannot have a password")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
