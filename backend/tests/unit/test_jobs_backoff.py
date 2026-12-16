# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
from datetime import timedelta

from openepi.infra.jobs import backoff


def test_backoff_grows_exponentially() -> None:
    assert backoff(1) == timedelta(seconds=30)
    assert backoff(2) == timedelta(minutes=2)
    assert backoff(3) == timedelta(minutes=8)
