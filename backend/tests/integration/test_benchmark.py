# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""The SYN-MUNI fast suite meets its bars and leaves nothing behind."""

from __future__ import annotations

import pytest

from openepi.evaluation import report as fmt
from openepi.evaluation.__main__ import DEFAULT_SUITE
from openepi.evaluation.runner import run
from openepi.evaluation.suite import load
from openepi.infra.db import connect

pytestmark = pytest.mark.db


def test_fast_suite_meets_its_bars_and_rolls_back(migrated: str) -> None:
    with connect(migrated) as conn:
        before = conn.execute("SELECT count(*) AS n FROM organization").fetchone()
        report = run(conn, load(DEFAULT_SUITE))
        after = conn.execute("SELECT count(*) AS n FROM organization").fetchone()
    failing = {name: bar for name, bar in report.bars.items() if not bar["met"]}
    assert report.passed, (failing, [c for c in report.cases if not c.passed], report.reference_errors)
    assert len(report.cases) >= 30
    assert before == after  # the run's organization and documents were rolled back
    assert "all bars met" in fmt.to_markdown(report)
    assert '"passed": true' in fmt.to_json(report)
