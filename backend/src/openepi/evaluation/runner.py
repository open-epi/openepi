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
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from psycopg import sql

from openepi import __version__
from openepi.core.evidence import QuoteNotFoundError, locate_quote
from openepi.evaluation.suite import (
    ExpectedInjection,
    Item,
    QualityCase,
    QuoteCase,
    ReferencedByCase,
    SearchCase,
    Suite,
    TermQualityCase,
)
from openepi.infra import auth, extraction
from openepi.infra import documents as docs
from openepi.infra import references as refs
from openepi.infra import search as engine
from openepi.infra.auth import Principal
from openepi.infra.blobs import BlobStore
from openepi.infra.db import Conn, set_access_context
from openepi.infra.parsers import ParseError, parse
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
}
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


def run(conn: Conn, suite: Suite, *, app_role: str | None = "openepi_app") -> Report:
    """Run `suite` on `conn` (a connection as the schema owner, outside any transaction)."""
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
            add("idempotency", kept, tried)
            add("parse_success", sum(world.parsed.values()), len(world.parsed))
            _section_fidelity(world, add)
            as_caller = _AsCaller(conn, app_role)
            _reference_labels(world, as_caller, add, reference_errors)
            _term_and_date_labels(world, as_caller, add, reference_errors)
            _injection_labels(world, as_caller, add, reference_errors)
            for case in suite.cases.cases:
                if isinstance(case, SearchCase):
                    results.append(_search(world, as_caller, case, add))
                elif isinstance(case, QuoteCase):
                    results.append(_quote(world, case, add))
                elif isinstance(case, QualityCase):
                    results.append(_quality(world, as_caller, case, add))
                elif isinstance(case, TermQualityCase):
                    results.append(_term_quality(world, as_caller, case, add))
                else:
                    results.append(_referenced_by(world, as_caller, case, add))
            add("cases_passed", sum(r.passed for r in results), len(results))

    metrics = {name: _ratio(*nd) for name, nd in counts.items()}
    for name in COUNTS:
        metrics[name] = float(counts.get(name, [0, 0])[0])
    bars = {}
    for name, (direction, bar) in BARS.items():
        if suite.cases.bars is not None and name not in suite.cases.bars:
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
