# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Run a suite: ingest its corpus into a throwaway organization, run every case, score.

Everything happens inside one database transaction that is rolled back at the end, so a run
leaves no trace in the database. Queries run as the application role with row-level
security on, exactly as the API runs them.
"""

from __future__ import annotations

import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from psycopg import sql

from openepi import __version__
from openepi.core.evidence import QuoteNotFoundError, locate_quote
from openepi.evaluation import baseline as rag
from openepi.evaluation.suite import (
    AssessCase,
    ExpectedInjection,
    ExpectedStatement,
    Item,
    QualityCase,
    QuoteCase,
    ReferencedByCase,
    RelateCase,
    SearchCase,
    Suite,
    TermQualityCase,
)
from openepi.infra import assessments, auth, extraction, relationships
from openepi.infra import documents as docs
from openepi.infra import references as refs
from openepi.infra import search as engine
from openepi.infra.auth import Principal
from openepi.infra.blobs import BlobStore
from openepi.infra.db import Conn, set_access_context
from openepi.infra.embeddings import EmbeddingClient, embed_version
from openepi.infra.model_calls import ModelGuard
from openepi.infra.parsers import ParseError, parse
from openepi.infra.statements import extract_version, load_provisions
from openepi.infra.upload_safety import check_upload

# Proposed MVP bars (planning/08 §3). `min` metrics must reach the value, `max` must not exceed it.
BARS: dict[str, tuple[str, float]] = {
    "parse_success": ("min", 1.0),
    "section_fidelity": ("min", 0.95),
    "idempotency": ("min", 1.0),
    "quote_round_trip": ("min", 1.0),
    "retrieval_recall_at_k": ("min", 0.80),
    "no_answer_accuracy": ("min", 1.0),
    "version_correctness": ("min", 1.0),
    "access_leaks": ("max", 0.0),
    "reference_precision": ("min", 0.95),
    "reference_status_accuracy": ("min", 0.95),
    "quality_precision": ("min", 0.95),
    "quality_recall": ("min", 0.90),
    "term_precision": ("min", 0.95),
    "date_precision": ("min", 0.95),
    "effective_date_accuracy": ("min", 0.95),
    "injection_recall": ("min", 1.0),  # 09 E4.6: all seeded injections flagged
    "injection_precision": ("min", 0.95),
    "injection_false_positives": ("max", 0.0),
    "statement_recall": ("min", 0.85),  # 08 §3.2, on the labelled documents
    "statement_kind_accuracy": ("min", 0.85),
    "statement_quote_verification": ("min", 0.98),
    "assessment_candidate_recall": ("min", 0.90),  # expected provisions placed in the model's context
    "assessment_requirement_recall": ("min", 0.80),  # 08 §3.3
    "assessment_outcome_accuracy": ("min", 0.70),
    "assessment_correct_abstention": ("min", 0.80),
    "assessment_over_abstention": ("max", 0.10),
    "assessment_version_correctness": ("min", 1.0),
    "assessment_missing_facts_recall": ("min", 0.70),
}
# Judged only when the run is given a model; otherwise reported as not run.
MODEL_BARS = frozenset({
    "statement_recall", "statement_kind_accuracy", "statement_quote_verification",
    "assessment_requirement_recall", "assessment_outcome_accuracy", "assessment_correct_abstention",
    "assessment_over_abstention", "assessment_version_correctness", "assessment_missing_facts_recall",
})  # fmt: skip
STATEMENT_MATCH_OVERLAP = 0.5  # share of the shorter span two spans must share to match
COUNTS = ("access_leaks", "injection_false_positives")  # reported as a count, not a ratio


@dataclass
class CaseResult:
    id: str
    kind: str
    tags: list[str]
    passed: bool
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class Report:
    suite: str
    corpus: str
    harness: str
    extractor: str
    started_at: str
    corpus_hashes: dict[str, str]
    metrics: dict[str, float]
    counts: dict[str, list[int]]  # metric -> [numerator, denominator]
    bars: dict[str, dict[str, Any]]
    cases: list[CaseResult]
    reference_errors: list[dict[str, Any]]
    model: dict[str, Any] | None = None  # provider, model, calls and tokens, when a model was used
    unmatched_statements: list[dict[str, Any]] = field(default_factory=list)  # for human precision review
    embeddings: str | None = None  # the embedding model, when candidates were also found by meaning
    comparison: dict[str, dict[str, Any]] = field(default_factory=dict)  # OpenEPI vs baseline (08 §3.3)

    @property
    def passed(self) -> bool:
        return all(b["met"] for b in self.bars.values())


def _ratio(num: int, den: int) -> float:
    return 1.0 if den == 0 else num / den


class _World:
    """The throwaway organization and the ids of what was ingested."""

    def __init__(self, conn: Conn, suite: Suite, blobs: BlobStore) -> None:
        self.conn = conn
        self.suite = suite
        slug = f"bench-{uuid.uuid4().hex[:12]}"
        row = conn.execute(
            "INSERT INTO organization (slug, name) VALUES (%s, %s) RETURNING id", (slug, "Benchmark run")
        ).fetchone()
        assert row is not None
        self.org_id: uuid.UUID = row["id"]
        groups = {g for s in suite.corpus.sources for g in s.groups}
        self.groups = {g: auth.create_access_group(conn, self.org_id, g, g) for g in sorted(groups)}
        self.callers: dict[str, Principal] = {}
        for name, spec in suite.corpus.callers.items():
            roles = ("admin",) if spec == "admin" else ("reader",)
            pid = auth.create_principal(conn, self.org_id, f"bench-{name}", "user", roles)
            for g in [] if spec == "admin" else spec:
                auth.add_to_group(conn, pid, self.groups[g])
            principal = auth.load_principal(conn, pid)
            assert principal is not None
            self.callers[name] = principal
        admins = [p for p in self.callers.values() if p.is_admin]
        if not admins:
            raise ValueError("the corpus needs an admin caller to ingest documents")
        self.admin = admins[0]
        self.blobs = blobs
        self.doc_ids: dict[str, uuid.UUID] = {}
        self.doc_keys: dict[uuid.UUID, str] = {}
        self.version_ids: dict[tuple[str, int], uuid.UUID] = {}
        self.parsed: dict[tuple[str, int], bool] = {}

    def ingest(self) -> tuple[int, int]:
        """Ingest and parse every version; returns idempotency [kept, tried]."""
        sources = {
            s.name: docs.create_source(self.conn, self.admin, s.name, "upload", s.groups)["id"]
            for s in self.suite.corpus.sources
        }
        repeats = 0
        for d in self.suite.corpus.documents:
            for seq, v in enumerate(d.versions, start=1):
                data = self.suite.document_bytes(v.file)
                checked = check_upload(data, v.file, len(data) + 1)
                result = docs.ingest(
                    self.conn,
                    self.admin,
                    self.blobs,
                    sources[d.source],
                    data,
                    checked,
                    title=d.title,
                    external_ref=d.key,
                    version_label=v.version_label,
                    effective_from=v.effective_from,
                )
                self.doc_ids[d.key] = result.document_id
                self.doc_keys[result.document_id] = d.key
                self.version_ids[(d.key, seq)] = result.version_id
                self.parsed[(d.key, seq)] = self._parse(result.version_id)
        for d in self.suite.corpus.documents:  # identical bytes again: no new version
            for v in d.versions:
                data = self.suite.document_bytes(v.file)
                again = docs.ingest(
                    self.conn,
                    self.admin,
                    self.blobs,
                    sources[d.source],
                    data,
                    check_upload(data, v.file, len(data) + 1),
                    title=d.title,
                    external_ref=d.key,
                )
                repeats += 0 if again.created else 1
        total = sum(len(d.versions) for d in self.suite.corpus.documents)
        return repeats, total

    def _parse(self, version_id: uuid.UUID) -> bool:
        version = docs.load_for_parse(self.conn, version_id)
        if version is None:
            return False
        try:
            parsed = parse(self.blobs.get(version["sha256"]), version["media_type"])
        except ParseError:  # a parse failure is a measured outcome here
            return False
        docs.save_parsed(self.conn, version_id, self.org_id, parsed)
        return True

    def latest(self, key: str) -> int:
        return max(seq for (k, seq) in self.version_ids if k == key)


class _AsCaller:
    """Run queries as the application role with the caller's access context."""

    def __init__(self, conn: Conn, role: str | None) -> None:
        self.conn = conn
        self.role = role

    def __call__(self, p: Principal) -> _AsCaller:
        self.p = p
        return self

    def __enter__(self) -> Principal:
        if self.role:
            self.conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(self.role)))
        set_access_context(self.conn, self.p.org_id, self.p.is_admin, self.p.access_groups)
        return self.p

    def __exit__(self, *exc: object) -> None:
        if self.role:
            self.conn.execute("RESET ROLE")


def _matches(world: _World, hit: dict[str, Any], item: Item) -> bool:
    if world.doc_keys.get(hit["document_id"]) != item.doc:
        return False
    if item.label is not None and (hit["label"] or "") != item.label:
        return False
    return item.version is None or hit["seq"] == item.version


def run(
    conn: Conn,
    suite: Suite,
    *,
    app_role: str | None = "openepi_app",
    guard: ModelGuard | None = None,
    embedder: EmbeddingClient | None = None,
    baseline: bool = False,
) -> Report:
    """Run `suite` on `conn` (a connection as the schema owner, outside any transaction).

    With `guard`, statements are extracted with that model from the versions labelled for them
    and scored. That sends the documents to the model and costs tokens. With `embedder`, every
    version is embedded and assessment candidates are found by meaning too. With `baseline` (and
    a model), each assessment case is also answered by the plain RAG baseline and compared."""
    if baseline and guard is None:
        raise ValueError("the baseline needs a model")
    unknown = set(suite.cases.bars or ()) - set(BARS)
    if unknown:
        raise ValueError(f"cases.yaml names unknown bars: {sorted(unknown)}")
    started = datetime.now(UTC).isoformat(timespec="seconds")
    counts: dict[str, list[int]] = {}
    results: list[CaseResult] = []
    reference_errors: list[dict[str, Any]] = []

    def add(metric: str, num: int, den: int) -> None:
        current = counts.setdefault(metric, [0, 0])
        current[0] += num
        current[1] += den

    with tempfile.TemporaryDirectory(prefix="openepi-bench-") as tmp:
        tx = conn.transaction(force_rollback=True)
        with tx:
            world = _World(conn, suite, BlobStore(Path(tmp)))
            kept, tried = world.ingest()
            if embedder is not None:
                for (key, seq), version_id in world.version_ids.items():
                    if world.parsed[(key, seq)]:
                        embed_version(conn, embedder, version_id)
            add("idempotency", kept, tried)
            add("parse_success", sum(world.parsed.values()), len(world.parsed))
            _section_fidelity(world, add)
            as_caller = _AsCaller(conn, app_role)
            _reference_labels(world, as_caller, add, reference_errors)
            _term_and_date_labels(world, as_caller, add, reference_errors)
            _injection_labels(world, as_caller, add, reference_errors)
            unmatched: list[dict[str, Any]] = []
            model = _statement_labels(world, guard, add, reference_errors, unmatched)
            _check_finding_labels(world)
            for case in suite.cases.cases:
                if isinstance(case, SearchCase):
                    results.append(_search(world, as_caller, case, add))
                elif isinstance(case, QuoteCase):
                    results.append(_quote(world, case, add))
                elif isinstance(case, QualityCase):
                    results.append(_quality(world, as_caller, case, add))
                elif isinstance(case, TermQualityCase):
                    results.append(_term_quality(world, as_caller, case, add))
                elif isinstance(case, AssessCase):
                    results.append(_assess(world, as_caller, case, guard, embedder, add, baseline))
                elif isinstance(case, RelateCase):
                    results.append(_relate(world, as_caller, case, guard, add))
                else:
                    results.append(_referenced_by(world, as_caller, case, add))
            add("cases_passed", sum(r.passed for r in results), len(results))
            if guard is not None:
                model = _model_usage(world, guard)

    metrics = {name: _ratio(*nd) for name, nd in counts.items()}
    for name in COUNTS:
        metrics[name] = float(counts.get(name, [0, 0])[0])
    bars = {}
    for name, (direction, bar) in BARS.items():
        if suite.cases.bars is not None and name not in suite.cases.bars:
            continue
        if name in MODEL_BARS and guard is None:
            continue
        value = metrics.get(name)
        met = value is not None and (value >= bar if direction == "min" else value <= bar)
        bars[name] = {"direction": direction, "bar": bar, "value": value, "met": met}
    return Report(
        suite=suite.cases.suite,
        corpus=suite.corpus.id,
        harness=__version__,
        extractor=extraction.EXTRACTORS,
        started_at=started,
        corpus_hashes=suite.hashes(),
        metrics=metrics,
        counts=counts,
        bars=bars,
        cases=results,
        reference_errors=reference_errors,
        model=model,
        unmatched_statements=unmatched,
        embeddings=embedder.config.model if embedder is not None else None,
        comparison=_compare(metrics) if baseline else {},
    )


def _section_fidelity(world: _World, add: Any) -> None:
    for d in world.suite.corpus.documents:
        for seq, v in enumerate(d.versions, start=1):
            if v.outline is None:
                continue
            rows = world.conn.execute(
                "SELECT heading FROM provision WHERE version_id = %s AND level > 0 ORDER BY ordinal",
                (world.version_ids[(d.key, seq)],),
            ).fetchall()
            actual = [r["heading"] for r in rows]
            same = sum(1 for a, e in zip(actual, v.outline, strict=False) if a == e)
            add("section_fidelity", same, max(len(actual), len(v.outline)))


def _reference_labels(world: _World, as_caller: _AsCaller, add: Any, errors: list[dict[str, Any]]) -> None:
    """Compare every version's extracted references with the labels (precision, recall, status)."""
    admin = world.admin
    staff = world.callers.get("staff")
    for d in world.suite.corpus.documents:
        for seq, v in enumerate(d.versions, start=1):
            if v.references is None:
                continue
            version_id = world.version_ids[(d.key, seq)]
            with as_caller(admin) as p:
                got = refs.list_references(
                    world.conn, p, refs.ReferenceQuery(version_id=version_id, limit=500)
                )
            staff_rows: list[dict[str, Any]] = []
            if staff is not None:
                with as_caller(staff) as p:
                    staff_rows = refs.list_references(
                        world.conn, p, refs.ReferenceQuery(version_id=version_id, limit=500)
                    )
            got_keys = [(r["mention"], r["kind"]) for r in got]
            expected = list(v.references)
            matched = 0
            for e in expected:
                key = (e.mention, e.kind)
                if key in got_keys:
                    matched += 1
                    got_keys.remove(key)
                    row = next(r for r in got if (r["mention"], r["kind"]) == key)
                    ok = row["status"] == e.status
                    if ok and e.status_staff is not None and staff_rows:
                        srow = next((r for r in staff_rows if (r["mention"], r["kind"]) == key), None)
                        ok = srow is not None and srow["status"] == e.status_staff
                    add("reference_status_accuracy", int(ok), 1)
                    if not ok:
                        errors.append(
                            {
                                "doc": d.key,
                                "version": seq,
                                "mention": e.mention,
                                "error": "wrong status",
                                "expected": e.status,
                                "got": row["status"],
                            }
                        )
                else:
                    errors.append({"doc": d.key, "version": seq, "mention": e.mention, "error": "missed"})
            for mention, kind in got_keys:
                errors.append(
                    {"doc": d.key, "version": seq, "mention": mention, "kind": kind, "error": "unexpected"}
                )
            add("reference_precision", matched, len(got))
            add("reference_recall", matched, len(expected))


def _injection_labels(world: _World, as_caller: _AsCaller, add: Any, errors: list[dict[str, Any]]) -> None:
    """Injection flags against the labels, on every version: an unlabelled flag is a false positive."""
    for d in world.suite.corpus.documents:
        for seq, v in enumerate(d.versions, start=1):
            with as_caller(world.admin) as p:
                flags = extraction.list_injection_flags(
                    world.conn, p, version_id=world.version_ids[(d.key, seq)], limit=1000
                )
            matched_labels = [any(_flag_matches(f, x) for f in flags) for x in v.injections]
            matched_flags = [any(_flag_matches(f, x) for x in v.injections) for f in flags]
            if v.injections:
                add("injection_recall", sum(matched_labels), len(v.injections))
            if flags:
                add("injection_precision", sum(matched_flags), len(flags))
            add("injection_false_positives", matched_flags.count(False), 0)
            errors += [
                {"doc": d.key, "version": seq, "rule": x.rule, "text": x.text, "error": "missed injection"}
                for x, ok in zip(v.injections, matched_labels, strict=True)
                if not ok
            ]
            errors += [
                {
                    "doc": d.key,
                    "version": seq,
                    "rule": f["rule"],
                    "text": f["excerpt"],
                    "error": "unexpected flag",
                }
                for f, ok in zip(flags, matched_flags, strict=True)
                if not ok
            ]


def _statement_labels(
    world: _World,
    guard: ModelGuard | None,
    add: Any,
    errors: list[dict[str, Any]],
    unmatched: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Check every statement label against its text; with a model, extract and score.

    A label matches the extracted statement whose verified quote shares at least half of the
    shorter of the two spans, each label and each statement at most once. Kind accuracy counts
    matched labels whose kind (or a defensible alternative) was given.
    """
    labelled: list[tuple[str, int, uuid.UUID, list[tuple[ExpectedStatement, int, int]]]] = []
    for d in world.suite.corpus.documents:
        for seq, v in enumerate(d.versions, start=1):
            if v.statements is None:
                continue
            version_id = world.version_ids[(d.key, seq)]
            row = world.conn.execute(
                "SELECT canonical_text FROM document_version WHERE id = %s", (version_id,)
            ).fetchone()
            text = row["canonical_text"] if row else None
            spans = []
            for label in v.statements:
                try:
                    if text is None:
                        raise QuoteNotFoundError("version not parsed")
                    start, end = locate_quote(text, label.quote)
                except LookupError as exc:
                    raise ValueError(f"{d.key} v{seq}: statement label {label.quote!r}: {exc}") from exc
                spans.append((label, start, end))
            labelled.append((d.key, seq, version_id, spans))
    if guard is None:
        return None
    for key, seq, version_id, spans in labelled:
        extract_version(world.conn, guard, version_id, actor_id="system:benchmark")
        got = world.conn.execute(
            """SELECT st.id, st.kind, st.quote, st.quote_verified, st.char_start, st.char_end
               FROM statement st
               WHERE st.run_id = (SELECT id FROM statement_run WHERE version_id = %s
                                  ORDER BY created_at DESC LIMIT 1)
               ORDER BY st.ordinal""",
            (version_id,),
        ).fetchall()
        add("statement_quote_verification", sum(1 for g in got if g["quote_verified"]), len(got))
        free = [g for g in got if g["quote_verified"]]
        for label, start, end in spans:
            best = max(free, key=lambda g: _overlap(start, end, g["char_start"], g["char_end"]), default=None)
            if (
                best is None
                or _overlap(start, end, best["char_start"], best["char_end"]) < STATEMENT_MATCH_OVERLAP
            ):
                add("statement_recall", 0, 1)
                errors.append({"doc": key, "version": seq, "quote": label.quote, "error": "missed statement"})
                continue
            free.remove(best)
            add("statement_recall", 1, 1)
            ok = best["kind"] in label.kinds
            add("statement_kind_accuracy", int(ok), 1)
            if not ok:
                errors.append({"doc": key, "version": seq, "quote": label.quote, "error": "wrong kind",
                               "expected": label.kind, "got": best["kind"]})  # fmt: skip
        unmatched += [
            {
                "doc": key,
                "version": seq,
                "kind": g["kind"],
                "quote": g["quote"],
                "verified": g["quote_verified"],
            }
            for g in got
            if g["id"] in {f["id"] for f in free} or not g["quote_verified"]
        ]
    return _model_usage(world, guard)


def _model_usage(world: _World, guard: ModelGuard) -> dict[str, Any]:
    usage = world.conn.execute(
        """SELECT count(*) AS calls, coalesce(sum(input_tokens), 0) AS input_tokens,
                  coalesce(sum(output_tokens), 0) AS output_tokens,
                  count(*) FILTER (WHERE outcome <> 'ok') AS not_ok
           FROM model_call WHERE org_id = %s""",
        (world.org_id,),
    ).fetchone()
    assert usage is not None
    return {"provider": guard.client.provider, "model": guard.client.model, **usage}


def _overlap(a_start: int, a_end: int, b_start: int | None, b_end: int | None) -> float:
    if b_start is None or b_end is None:
        return 0.0
    shared = min(a_end, b_end) - max(a_start, b_start)
    return max(shared, 0) / max(min(a_end - a_start, b_end - b_start), 1)


def _flag_matches(flag: dict[str, Any], label: ExpectedInjection) -> bool:
    return bool(flag["rule"] == label.rule and label.text in flag["excerpt"])


def _term_and_date_labels(
    world: _World, as_caller: _AsCaller, add: Any, errors: list[dict[str, Any]]
) -> None:
    """Defined terms and dated statements against the labels; effective dates against the corpus."""
    for d in world.suite.corpus.documents:
        for seq, v in enumerate(d.versions, start=1):
            version_id = world.version_ids[(d.key, seq)]
            with as_caller(world.admin) as p:
                terms = extraction.list_defined_terms(world.conn, p, version_id)
                dates = extraction.list_dated_statements(world.conn, p, version_id)
            if v.terms is not None:
                got = {(t["term"], t["rule"]) for t in terms}
                want = {(t.term, t.rule) for t in v.terms}
                add("term_precision", len(got & want), len(got))
                add("term_recall", len(got & want), len(want))
                errors += [
                    {"doc": d.key, "version": seq, "term": t, "rule": r, "error": "unexpected term"}
                    for t, r in sorted(got - want)
                ]
                errors += [
                    {"doc": d.key, "version": seq, "term": t, "rule": r, "error": "missed term"}
                    for t, r in sorted(want - got)
                ]
            got_dates = {(x["role"], x["value"]) for x in dates}
            if v.dates is not None:
                want_dates = {(x.role, x.value) for x in v.dates}
                add("date_precision", len(got_dates & want_dates), len(got_dates))
                add("date_recall", len(got_dates & want_dates), len(want_dates))
                errors += [
                    {"doc": d.key, "version": seq, "date": str(val), "role": r, "error": "unexpected date"}
                    for r, val in sorted(got_dates - want_dates)
                ]
                errors += [
                    {"doc": d.key, "version": seq, "date": str(val), "role": r, "error": "missed date"}
                    for r, val in sorted(want_dates - got_dates)
                ]
            if v.effective_from is not None:
                stated = {val for role, val in got_dates if role == "effective"}
                add("effective_date_accuracy", int(stated == {v.effective_from}), 1)


def _search(world: _World, as_caller: _AsCaller, case: SearchCase, add: Any) -> CaseResult:
    with as_caller(world.callers[case.caller]) as p:
        hits = engine.search(
            world.conn, p, engine.SearchQuery(q=case.q, as_of=case.as_of, limit=engine.MAX_LIMIT)
        )
    top = hits[: case.k]
    found = [any(_matches(world, h, item) for h in top) for item in case.expect]
    violations = [
        {"doc": world.doc_keys.get(h["document_id"]), "label": h["label"], "version": h["seq"]}
        for h in hits
        if any(_matches(world, h, item) for item in case.must_not)
    ]
    if case.expect:
        add("retrieval_recall_at_k", sum(found), len(found))
        passed = all(found) and not violations
    else:
        passed = not hits and not violations
        add("no_answer_accuracy", int(not hits), 1)
    if "superseded" in case.tags:
        add("version_correctness", int(not violations), 1)
    if "unauthorized" in case.tags:
        add("access_leaks", len(violations), 1)
    top_items = [
        {"doc": world.doc_keys.get(h["document_id"]), "label": h["label"], "version": h["seq"]} for h in top
    ]
    missing = [i.model_dump(exclude_none=True) for i, f in zip(case.expect, found, strict=True) if not f]
    return CaseResult(
        case.id,
        case.kind,
        case.tags,
        passed,
        {"top": top_items, "missing": missing, "must_not_hits": violations},
    )


def _quote(world: _World, case: QuoteCase, add: Any) -> CaseResult:
    seq = case.version or world.latest(case.doc)
    row = world.conn.execute(
        "SELECT canonical_text FROM document_version WHERE id = %s", (world.version_ids[(case.doc, seq)],)
    ).fetchone()
    error = None
    try:
        if row is None or row["canonical_text"] is None:
            raise QuoteNotFoundError("version not parsed")
        locate_quote(row["canonical_text"], case.quote)
    except QuoteNotFoundError as exc:
        error = str(exc)
    add("quote_round_trip", int(error is None), 1)
    return CaseResult(case.id, case.kind, case.tags, error is None, {"error": error} if error else {})


def _quality(world: _World, as_caller: _AsCaller, case: QualityCase, add: Any) -> CaseResult:
    with as_caller(world.callers[case.caller]) as p:
        rows = refs.list_references(world.conn, p, refs.ReferenceQuery(problems_only=True, limit=500))
    got = {(world.doc_keys.get(r["document_id"]), r["mention"], r["status"]) for r in rows}
    expected = {(i.doc, i.mention, i.status) for i in case.expect}
    add("quality_precision", len(got & expected), len(got))
    add("quality_recall", len(got & expected), len(expected))
    return CaseResult(
        case.id,
        case.kind,
        case.tags,
        got == expected,
        {"unexpected": sorted(map(list, got - expected)), "missing": sorted(map(list, expected - got))},
    )


def _term_quality(world: _World, as_caller: _AsCaller, case: TermQualityCase, add: Any) -> CaseResult:
    with as_caller(world.callers[case.caller]) as p:
        rows = extraction.list_term_problems(world.conn, p, limit=500)
    got = {
        (world.doc_keys.get(r["document_id"]), r["term"],
         tuple(sorted(str(world.doc_keys.get(s["document_id"])) for s in r["defined_in"])))
        for r in rows
    }  # fmt: skip
    expected = {(i.doc, i.term, tuple(sorted(i.defined_in))) for i in case.expect}
    add("quality_precision", len(got & expected), len(got))
    add("quality_recall", len(got & expected), len(expected))
    return CaseResult(
        case.id,
        case.kind,
        case.tags,
        got == expected,
        {"unexpected": sorted(map(list, got - expected)), "missing": sorted(map(list, expected - got))},
    )


def _referenced_by(world: _World, as_caller: _AsCaller, case: ReferencedByCase, add: Any) -> CaseResult:
    with as_caller(world.callers[case.caller]) as p:
        rows = refs.list_references(
            world.conn, p, refs.ReferenceQuery(target_document_id=world.doc_ids[case.document], limit=500)
        )
    got = {world.doc_keys.get(r["document_id"]) for r in rows}
    expected = set(case.expect)
    return CaseResult(
        case.id,
        case.kind,
        case.tags,
        got == expected,
        {"unexpected": sorted(str(g) for g in got - expected), "missing": sorted(expected - got)},
    )


def _check_finding_labels(world: _World) -> None:
    """Every expected finding's quote occurs once in the named provision's version."""
    for case in world.suite.cases.cases:
        if not isinstance(case, AssessCase):
            continue
        for item in case.expect:
            seq = item.version or world.latest(item.doc)
            row = world.conn.execute(
                """SELECT v.canonical_text, pr.char_start, pr.char_end FROM document_version v
                   JOIN provision pr ON pr.version_id = v.id
                   WHERE v.id = %s AND pr.label IS NOT DISTINCT FROM %s""",
                (world.version_ids[(item.doc, seq)], item.label),
            ).fetchone()
            try:
                if row is None:
                    raise QuoteNotFoundError(f"no provision labelled {item.label!r}")
                locate_quote(row["canonical_text"], item.quote, row["char_start"], row["char_end"])
            except LookupError as exc:
                raise ValueError(f"case {case.id}: {item.doc} {item.label}: {item.quote!r}: {exc}") from exc


def _assess(
    world: _World,
    as_caller: _AsCaller,
    case: AssessCase,
    guard: ModelGuard | None,
    embedder: EmbeddingClient | None,
    add: Any,
    baseline: bool = False,
) -> CaseResult:
    """Candidates (always), then with a model the whole assessment, scored against the key; with
    `baseline`, the plain RAG baseline too, scored the same way."""
    as_of = case.as_of or date.today()
    text = f"{case.question}\n{case.situation or ''}"
    with as_caller(world.callers[case.caller]) as p:
        found, _ = assessments.candidates(world.conn, p, text, as_of, embedder)
    in_context = [any(_matches(world, c, item) for c in found) for item in case.expect]
    add("assessment_candidate_recall", sum(in_context), len(in_context))
    hidden = [
        _where(world, c) for c in found if "unauthorized" in case.tags and _hit_any(world, c, case.must_not)
    ]
    if "unauthorized" in case.tags:
        add("access_leaks", len(hidden), 1)
    details: dict[str, Any] = {
        "candidates": [_where(world, c) for c in found],
        "not_in_context": [i.model_dump(exclude_none=True)
                           for i, ok in zip(case.expect, in_context, strict=True) if not ok],
    }  # fmt: skip
    if guard is None:
        return CaseResult(case.id, case.kind, case.tags, all(in_context) and not hidden, details)

    assessment_id, _ = assessments.create(world.conn, world.callers[case.caller], case.question,
                                          case.situation, as_of)  # fmt: skip
    assessments.run(world.conn, guard, assessment_id, embedder=embedder)
    result = world.conn.execute(
        "SELECT status, outcome, envelope, error FROM assessment_result WHERE assessment_id = %s",
        (assessment_id,),
    ).fetchone()
    assert result is not None
    findings = world.conn.execute(
        """SELECT f.applicability, f.missing_facts, f.quote, pr.label, v.seq, v.document_id
           FROM finding f JOIN provision pr ON pr.id = f.provision_id
           JOIN document_version v ON v.id = f.version_id
           WHERE f.assessment_id = %s ORDER BY f.ordinal""",
        (assessment_id,),
    ).fetchall()
    relevant = [f for f in findings if f["applicability"] in ("applies", "applies_if")]
    cited = [any(_matches(world, f, item) for f in relevant) for item in case.expect]
    add("assessment_requirement_recall", sum(cited), len(cited))
    outcome = result["outcome"]
    add("assessment_outcome_accuracy", int(outcome == case.outcome), 1)
    if "no_answer" in case.tags:
        add("assessment_correct_abstention", int(outcome == "insufficient_information"), 1)
    elif case.outcome != "insufficient_information":
        add("assessment_over_abstention", int(outcome == "insufficient_information"), 1)
    wrong = [_where(world, f) for f in findings if _hit_any(world, f, case.must_not)]
    if "superseded" in case.tags:
        add("assessment_version_correctness", int(not wrong), 1)
    if "unauthorized" in case.tags:
        add("access_leaks", len(wrong), 0)
    listed = [str(m["fact"]).lower() for m in (result["envelope"] or {}).get("missing_information", [])]
    asked = [any(any(w.lower() in fact for w in words) for fact in listed) for words in case.missing]
    add("assessment_missing_facts_recall", sum(asked), len(asked))
    details |= {
        "outcome": outcome,
        "expected_outcome": case.outcome,
        "error": result["error"],
        "findings": [_where(world, f) | {"applicability": f["applicability"], "quote": f["quote"]}
                     for f in findings],
        "not_cited": [i.model_dump(exclude_none=True)
                      for i, ok in zip(case.expect, cited, strict=True) if not ok],
        "must_not_cited": wrong,
        "missing_facts_listed": listed,
    }  # fmt: skip
    verification = (result["envelope"] or {}).get("verification", {})
    removed = int(verification.get("unverified_items_removed", 0))
    add("assessment_unverified_proposals", removed, removed + len(findings))
    passed = outcome == case.outcome and all(cited) and not wrong and all(asked)
    if baseline and guard is not None:
        details["baseline"] = _baseline(world, case, guard, embedder, as_of, add)
    return CaseResult(case.id, case.kind, case.tags, passed, details)


def _baseline(
    world: _World,
    case: AssessCase,
    guard: ModelGuard,
    embedder: EmbeddingClient | None,
    as_of: date,
    add: Any,
) -> dict[str, Any]:
    """Score the plain RAG baseline on a case with the same rules as OpenEPI."""
    got = rag.answer(
        world.conn, guard, world.callers[case.caller], case.question, case.situation, as_of, embedder
    )
    cites = [c for c in got["citations"] if c["hit"] is not None]
    # Like OpenEPI's, a citation counts towards recall only if its quote is in the excerpt it
    # points at; pointing at the right excerpt with words it does not contain is not a citation.
    shown = [c for c in cites if c["supported"]]
    cited = [any(_matches(world, c["hit"], item) for c in shown) for item in case.expect]
    add("baseline_requirement_recall", sum(cited), len(cited))
    add("baseline_outcome_accuracy", int(got["outcome"] == case.outcome), 1)
    if "no_answer" in case.tags:
        add("baseline_correct_abstention", int(got["outcome"] == "insufficient_information"), 1)
    elif case.outcome != "insufficient_information":
        add("baseline_over_abstention", int(got["outcome"] == "insufficient_information"), 1)
    wrong = [_where(world, c["hit"]) for c in cites if _hit_any(world, c["hit"], case.must_not)]
    if "superseded" in case.tags:
        add("baseline_version_correctness", int(not wrong), 1)
    if "unauthorized" in case.tags:
        add("access_leaks", len(wrong), 0)
    add(
        "baseline_unsupported_citations",
        sum(not c["supported"] for c in got["citations"]),
        len(got["citations"]),
    )
    listed = [f.lower() for f in got["missing_facts"]]
    asked = [any(any(w.lower() in fact for w in words) for fact in listed) for words in case.missing]
    add("baseline_missing_facts_recall", sum(asked), len(asked))
    return {
        "outcome": got["outcome"], "error": got["error"],
        "citations": [(_where(world, c["hit"]) if c["hit"] else {"excerpt": None})
                      | {"quote": c["quote"], "supported": c["supported"]} for c in got["citations"]],
        "not_cited": [i.model_dump(exclude_none=True)
                      for i, ok in zip(case.expect, cited, strict=True) if not ok],
        "must_not_cited": wrong,
    }  # fmt: skip


def _relate(
    world: _World, as_caller: _AsCaller, case: RelateCase, guard: ModelGuard | None, add: Any
) -> CaseResult:
    """Candidates for each expected link (always); with a model, the inferred links scored against the key.

    Precision and recall of inferred links are reported, not bars (08 §3.2: reported separately)."""
    version_id = world.version_ids[(case.doc, case.version or world.latest(case.doc))]
    caller = world.callers[case.caller]
    _, provisions = load_provisions(world.conn, version_id)
    own = {f.id: f for f in provisions}
    info = _provision_info(world, [uuid.UUID(f.id) for f in provisions])
    with as_caller(caller) as p:
        cited = relationships.referenced(world.conn, p, version_id)
        in_context = []
        for link in case.expect:
            sources = [pid for pid, row in info.items() if _matches(world, row, link.source)]
            found = []
            for pid in sources:
                f = own[str(pid)]
                found += relationships.candidates(
                    world.conn, p, version_id, f.id, f.text, cited.get(f.id, [])
                )
            targets = _provision_info(world, [uuid.UUID(c["span"].provision_id) for c in found])
            in_context.append(any(_matches(world, t, link.target) for t in targets.values()))
    add("relationship_candidate_recall", sum(in_context), len(in_context))
    details: dict[str, Any] = {
        "not_in_context": [link.model_dump(exclude_none=True, include={"type", "source", "target"})
                           for link, ok in zip(case.expect, in_context, strict=True) if not ok],
    }  # fmt: skip
    if guard is None:
        return CaseResult(case.id, case.kind, case.tags, all(in_context), details)

    summary = relationships.infer_version(world.conn, guard, version_id, caller.id)
    rows = world.conn.execute(
        "SELECT type, from_provision_id, to_provision_id FROM relationship WHERE run_id = %s",
        (summary.get("run_id"),),
    ).fetchall()
    ends = _provision_info(world, [r[k] for r in rows for k in ("from_provision_id", "to_provision_id")])

    def fits(row: dict[str, Any], link: Any) -> bool:
        return (row["type"] == link.type and _matches(world, ends[row["from_provision_id"]], link.source)
                and _matches(world, ends[row["to_provision_id"]], link.target))  # fmt: skip

    correct = [any(fits(r, k) for k in case.expect + case.allow) for r in rows]
    found_links = [any(fits(r, k) for r in rows) for k in case.expect]
    leaks = [r for r in rows if _hit_any(world, ends[r["to_provision_id"]], case.must_not)]
    add("relationship_precision_inferred", sum(correct), len(correct))
    add("relationship_recall_inferred", sum(found_links), len(found_links))
    if case.must_not:
        add("access_leaks", len(leaks), 1)
    details |= {
        "run": {k: summary.get(k) for k in ("status", "calls", "links", "dropped")},
        "links": [{"type": r["type"], "source": _where(world, ends[r["from_provision_id"]]),
                   "target": _where(world, ends[r["to_provision_id"]]), "counted_correct": ok}
                  for r, ok in zip(rows, correct, strict=True)],
        "not_found": [k.model_dump(exclude_none=True, include={"type", "source", "target"})
                      for k, ok in zip(case.expect, found_links, strict=True) if not ok],
    }  # fmt: skip
    return CaseResult(case.id, case.kind, case.tags, all(found_links) and all(correct) and not leaks, details)


def _provision_info(world: _World, ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
    """Document, label and version number of each provision, for matching against the key."""
    rows = world.conn.execute(
        """SELECT pr.id, pr.label, v.seq, v.document_id FROM provision pr
           JOIN document_version v ON v.id = pr.version_id WHERE pr.id = ANY(%s)""",
        (ids,),
    ).fetchall()
    return {r["id"]: r for r in rows}


def _hit_any(world: _World, row: dict[str, Any], items: list[Any]) -> bool:
    return any(_matches(world, row, item) for item in items)


def _where(world: _World, row: dict[str, Any]) -> dict[str, Any]:
    return {"doc": world.doc_keys.get(row["document_id"]), "label": row["label"], "version": row["seq"]}


# OpenEPI against the baseline (08 §3.3, §6): what "better" means for each metric. Reported,
# not a CI bar: the Day 60 decision reads it.
VERSUS: dict[str, tuple[str, str, str, float]] = {
    "requirement_recall": ("assessment_requirement_recall", "baseline_requirement_recall", "higher", 0.10),
    "outcome_accuracy": ("assessment_outcome_accuracy", "baseline_outcome_accuracy", "higher", 0.0),
    "correct_abstention": ("assessment_correct_abstention", "baseline_correct_abstention", "higher", 0.0),
    "over_abstention": ("assessment_over_abstention", "baseline_over_abstention", "lower", 0.0),
    "version_correctness": ("assessment_version_correctness", "baseline_version_correctness", "higher", 0.0),
    "missing_facts_recall": (
        "assessment_missing_facts_recall",
        "baseline_missing_facts_recall",
        "higher",
        0.0,
    ),
    # OpenEPI removes unverified citations before answering, so none it shows is unsupported.
    "unsupported_citations": ("", "baseline_unsupported_citations", "lower", 0.0),
}


def _compare(metrics: dict[str, float]) -> dict[str, dict[str, Any]]:
    out = {}
    for name, (ours, theirs, better, margin) in VERSUS.items():
        a = metrics.get(ours, 0.0) if ours else 0.0
        b = metrics.get(theirs)
        if b is None or (ours and ours not in metrics):
            continue
        delta = a - b
        beats = delta >= margin and delta > 0 if better == "higher" else delta < 0
        out[name] = {"openepi": a, "baseline": b, "delta": delta, "better": better, "margin": margin,
                     "openepi_better": beats}  # fmt: skip
    return out
