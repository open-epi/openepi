# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from datetime import UTC, datetime

import pytest

from openepi.core import accounts as rules

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("password", "fragment"),
    [
        ("short", "at least 12"),
        ("x" * 1025, "at most 1024"),
        (" correct horse battery", "start or end with a space"),
        ("my-name-is-dana-ok", "handle"),
        ("abababababababab", "more than three"),
    ],
)
def test_weak_passwords_are_refused_with_a_reason(password: str, fragment: str) -> None:
    problem = rules.password_problem(password, "Dana")
    assert problem is not None and fragment in problem


def test_a_long_passphrase_is_enough() -> None:
    assert rules.password_problem("correct horse battery staple", "dana") is None


def test_the_account_locks_on_the_fifth_failure_and_the_count_restarts() -> None:
    failed, locked = 0, None
    for _ in range(rules.MAX_FAILED_ATTEMPTS - 1):
        failed, locked = rules.after_failure(failed, NOW)
        assert locked is None
    failed, locked = rules.after_failure(failed, NOW)
    assert failed == 0 and locked == NOW + rules.LOCKOUT
    assert rules.is_locked(locked, NOW)
    assert not rules.is_locked(locked, NOW + rules.LOCKOUT)
    assert not rules.is_locked(None, NOW)
