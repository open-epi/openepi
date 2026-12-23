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


def test_assessment_scoring_with_a_model_that_answers_the_key(migrated: str) -> None:
    from openepi.infra.model_calls import ModelGuard
    from tests.support.oracle_llm import OracleLLM

    suite = load(DEFAULT_SUITE)
    with connect(migrated) as conn:
        report = run(conn, suite, guard=ModelGuard(OracleLLM.for_suite(suite), external=True))  # type: ignore[arg-type]
    for name in (
        "assessment_requirement_recall",
        "assessment_outcome_accuracy",
        "assessment_correct_abstention",
        "assessment_over_abstention",
        "assessment_version_correctness",
        "assessment_missing_facts_recall",
    ):
        assert report.bars[name]["met"], (name, report.bars[name])  # fmt: skip
    assert report.counts["assessment_correct_abstention"] == [3, 3]
    assert report.counts["assessment_missing_facts_recall"] == [2, 2]
    assert report.metrics["access_leaks"] == 0
    # The one case keyword search cannot reach: its provision is never in the model's context.
    failed = {c.id: c for c in report.cases if not c.passed}
    assert list(failed) == ["A16"] and failed["A16"].details["not_in_context"]


def test_assessment_bars_catch_a_model_that_never_answers(migrated: str) -> None:
    from openepi.infra.llm import Completion
    from openepi.infra.model_calls import ModelGuard
    from tests.support.oracle_llm import OracleLLM

    class Silent(OracleLLM):
        def _assess(self, content: str) -> Completion:
            empty = '{"summary": "", "items": [], "potential_conflicts": [], "interpretation_flags": []}'
            return Completion(empty, self.provider, self.model, "end_turn", input_tokens=1, output_tokens=1)

    suite = load(DEFAULT_SUITE)
    with connect(migrated) as conn:
        report = run(conn, suite, guard=ModelGuard(Silent.for_suite(suite), external=True))  # type: ignore[arg-type]
        plain = run(conn, suite)
    assert report.metrics["assessment_requirement_recall"] == 0.0
    assert report.metrics["assessment_over_abstention"] == 1.0 and not report.passed
    assert (
        report.metrics["assessment_correct_abstention"] == 1.0
    )  # abstaining is right only on no-answer cases
    assert (
        "assessment_outcome_accuracy" not in plain.bars and plain.bars["assessment_candidate_recall"]["met"]
    )


def test_an_expected_finding_must_quote_its_provision(migrated: str) -> None:
    from openepi.evaluation.suite import AssessCase

    suite = load(DEFAULT_SUITE)
    bad = AssessCase.model_validate({
        "id": "X1", "kind": "assess", "caller": "staff", "question": "Gifts?", "outcome": "supported",
        "expect": [{"doc": "conduct", "label": "2.1", "quote": "must not accept gifts"}],
    })  # fmt: skip
    broken = suite.model_copy(
        update={"cases": suite.cases.model_copy(update={"cases": [*suite.cases.cases, bad]})}
    )
    with connect(migrated) as conn, pytest.raises(ValueError, match="case X1"):
        run(conn, broken)


def test_with_an_embedding_server_the_corpus_is_embedded_and_reported(migrated: str) -> None:
    from openepi.infra.embeddings import EmbeddingClient, EmbeddingConfig
    from tests.support.fake_embeddings import DIMS, fake_embedding_server

    with fake_embedding_server() as srv, connect(migrated) as conn:
        client = EmbeddingClient(EmbeddingConfig(base_url=srv.url, model="fake-1", dimensions=DIMS))
        report = run(conn, load(DEFAULT_SUITE), embedder=client)
    assert report.embeddings == "fake-1" and report.passed
    assert len(srv.requests) > 17  # the corpus, then one query per assessment case
    assert "keyword and meaning (`fake-1`)" in fmt.to_markdown(report)


def test_the_baseline_is_scored_the_same_way_and_compared(migrated: str) -> None:
    import json

    from openepi.infra.llm import Completion
    from openepi.infra.model_calls import ModelGuard
    from tests.support.oracle_llm import OracleLLM

    class Overconfident(OracleLLM):
        """A RAG model that cites the first excerpt with words it was not shown and never abstains."""

        def _baseline(self, content: str) -> Completion:
            answer = {"answer": "Yes.", "outcome": "supported", "missing_facts": [],
                      "citations": [{"excerpt": "e1", "quote": "words that are not there"}]}  # fmt: skip
            return Completion(json.dumps(answer), self.provider, self.model, "end_turn",
                              input_tokens=1, output_tokens=1)  # fmt: skip

    suite = load(DEFAULT_SUITE)
    with connect(migrated) as conn:
        fair = run(conn, suite, guard=ModelGuard(OracleLLM.for_suite(suite), external=True), baseline=True)  # type: ignore[arg-type]
        weak = run(
            conn, suite, guard=ModelGuard(Overconfident.for_suite(suite), external=True), baseline=True
        )  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="needs a model"):
            run(conn, suite, baseline=True)
    # A baseline that answers from the key: same recall on what it was shown, every quote real.
    assert fair.metrics["baseline_unsupported_citations"] == 0.0
    assert fair.metrics["baseline_outcome_accuracy"] > 0.8
    # Its recall depends on which provisions reach its top 8 (ties in search rank fall by random
    # ids), so only the shape of the comparison is fixed here.
    assert set(fair.comparison) >= {"requirement_recall", "outcome_accuracy", "unsupported_citations"}
    # An overconfident baseline: unsupported citations, no abstention, OpenEPI ahead.
    assert weak.metrics["baseline_unsupported_citations"] == 1.0, weak.counts
    assert weak.metrics["baseline_correct_abstention"] == 0.0, weak.counts
    # Its citations point at excerpts but quote nothing in them, so none counts towards recall.
    # (Counting them made this test depend on which provision search ranked first.)
    assert weak.metrics["baseline_requirement_recall"] == 0.0, weak.counts
    for name in ("requirement_recall", "correct_abstention", "unsupported_citations"):
        assert weak.comparison[name]["openepi_better"], (name, weak.comparison[name])
    assert weak.passed  # the comparison is reported, not a CI bar
    assert "OpenEPI vs plain RAG baseline" in fmt.to_markdown(weak)
    a01 = next(c for c in weak.cases if c.id == "A01")
    assert a01.details["baseline"]["citations"][0]["supported"] is False
    calls = weak.model["calls"] if weak.model else 0
    assert calls >= 2 * 17  # every case answered twice, each through the guardrails


def test_inferred_relationships_are_scored_and_reported_not_judged(migrated: str) -> None:
    from openepi.infra.llm import Completion
    from openepi.infra.model_calls import ModelGuard
    from tests.support.oracle_llm import OracleLLM

    class Linker(OracleLLM):
        """Links every focus to its first candidate as "implements", quoting real words."""

        def _relate(self, content: str) -> Completion:
            import json
            import re

            blocks = re.findall(
                r'<(data-[0-9a-f]+) label="(\w+)" ref="([^"]+)">\n(.*?)\n</\1>', content, re.S
            )
            focus = next(t for _, label, _, t in blocks if label == "focus")
            first = next(((r, t) for _, label, r, t in blocks if label == "candidate"), None)
            links = [] if first is None else [{
                "candidate": first[0], "type": "implements", "focus_quote": focus.split(".")[0][-30:].strip(),
                "candidate_quote": first[1].split(".")[0][-30:].strip(), "rationale": "Shares a topic.",
            }]  # fmt: skip
            return Completion(json.dumps({"links": links}), self.provider, self.model, "end_turn",
                              input_tokens=1, output_tokens=1)  # fmt: skip

    suite = load(DEFAULT_SUITE)
    with connect(migrated) as conn:
        plain = run(conn, suite)
        keyed = run(conn, suite, guard=ModelGuard(OracleLLM.for_suite(suite), external=True))  # type: ignore[arg-type]
        eager = run(conn, suite, guard=ModelGuard(Linker.for_suite(suite), external=True))  # type: ignore[arg-type]
    # Without a model: only whether each expected target reaches the model's context.
    assert plain.metrics["relationship_candidate_recall"] == 1.0
    assert "relationship_precision_inferred" not in plain.metrics
    # A model that answers from the key: every expected link found, nothing wrong, no leak.
    assert keyed.counts["relationship_recall_inferred"] == [2, 2]
    assert keyed.metrics["relationship_precision_inferred"] == 1.0
    # A model that links everything to its first candidate: precision drops; reported, not a bar.
    assert eager.metrics["relationship_precision_inferred"] < 0.5, eager.counts
    assert "relationship_precision_inferred" not in eager.bars
    assert eager.metrics["access_leaks"] == 0  # hidden documents never reach the candidates
    l04 = next(c for c in eager.cases if c.id == "L04")
    assert not l04.passed and l04.details["links"]
