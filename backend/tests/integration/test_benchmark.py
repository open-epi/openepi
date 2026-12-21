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


def test_statement_scoring_with_a_model_that_answers_the_labels(migrated: str) -> None:
    from openepi.infra.model_calls import ModelGuard
    from tests.support.oracle_llm import OracleLLM

    suite = load(DEFAULT_SUITE)
    oracle = OracleLLM.for_suite(suite)
    with connect(migrated) as conn:
        report = run(conn, suite, guard=ModelGuard(oracle, external=True))  # type: ignore[arg-type]
    assert report.counts["statement_recall"] == [31, 31]
    assert report.metrics["statement_kind_accuracy"] == 1.0
    assert report.metrics["statement_quote_verification"] == 1.0
    assert report.bars["statement_recall"]["met"] and report.passed
    assert (
        report.model is not None
        and report.model["model"] == "labels"
        and report.model["calls"] == oracle.calls
    )
    assert report.unmatched_statements == []


def test_statement_bars_catch_wrong_kinds_and_are_skipped_without_a_model(migrated: str) -> None:
    from openepi.infra.model_calls import ModelGuard
    from tests.support.oracle_llm import OracleLLM

    suite = load(DEFAULT_SUITE)
    wrong = OracleLLM.for_suite(suite, kind_of=lambda label: "exception")
    with connect(migrated) as conn:
        report = run(conn, suite, guard=ModelGuard(wrong, external=True))  # type: ignore[arg-type]
        assert report.metrics["statement_kind_accuracy"] == 0.0 and not report.passed
        plain = run(conn, suite)
    assert "statement_recall" not in plain.bars and plain.model is None
    assert "not run (no model)" in fmt.to_markdown(plain)


def test_a_statement_label_must_quote_its_document(migrated: str) -> None:
    from openepi.evaluation.suite import ExpectedStatement

    suite = load(DEFAULT_SUITE)
    doc = suite.corpus.documents[0]
    bad = doc.versions[0].model_copy(
        update={"statements": [ExpectedStatement(quote="Words not there.", kind="other")]}
    )
    docs = [doc.model_copy(update={"versions": [bad]}), *suite.corpus.documents[1:]]
    broken = suite.model_copy(update={"corpus": suite.corpus.model_copy(update={"documents": docs})})
    with connect(migrated) as conn, pytest.raises(ValueError, match="Words not there"):
        run(conn, broken)
