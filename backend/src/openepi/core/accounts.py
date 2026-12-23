# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Rules for local sign-in accounts: what a password must be, and when an account locks."""

from __future__ import annotations

from datetime import datetime, timedelta

MIN_PASSWORD_CHARS = 12
MAX_PASSWORD_CHARS = 1024  # bounds hashing work; a passphrase is far shorter

MAX_FAILED_ATTEMPTS = 5
LOCKOUT = timedelta(minutes=15)


def password_problem(password: str, handle: str) -> str | None:
    """Why a new password is refused, or None. Length matters most, so there are no class rules."""
    if len(password) < MIN_PASSWORD_CHARS:
        return f"a password needs at least {MIN_PASSWORD_CHARS} characters"
    if len(password) > MAX_PASSWORD_CHARS:
        return f"a password may have at most {MAX_PASSWORD_CHARS} characters"
    if password.strip() != password:
        return "a password may not start or end with a space"
    if handle and handle.casefold() in password.casefold():
        return "a password may not contain the account's handle"
    if len(set(password)) < 4:
        return "a password needs more than three different characters"
    return None


def after_failure(failed_attempts: int, now: datetime) -> tuple[int, datetime | None]:
    """The new failure count and lock after one more failed sign-in.

    The account locks once failures reach the limit; the count then starts again, so each further
    run of failures after the lock ends locks it again.
    """
    failed = failed_attempts + 1
    if failed >= MAX_FAILED_ATTEMPTS:
        return 0, now + LOCKOUT
    return failed, None


def is_locked(locked_until: datetime | None, now: datetime) -> bool:
    return locked_until is not None and locked_until > now
