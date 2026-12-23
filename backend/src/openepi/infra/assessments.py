# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Assessments: a question or situation, answered from the policies the asker may see (E5).

1. Candidates (E5.2): search for provisions in effect on `as_of` that the asker may see, with
   any term of the question and situation and, when an embedding server is configured, by
   meaning too; then one hop along resolved cross-references from those provisions to the
   sections they cite.
2. Judgement (E5.1): the candidates go to the model through the guardrails, fenced as data,
   each under a short ref. The model proposes items citing refs and exact quotes.
3. Verification (E5.3): code resolves each ref to its provision; an unknown ref is rejected. The
   quote must occur exactly once in that provision. Items that fail are removed.
4. Outcome (E5.4): `core.assessment.decide`. Missing facts and review reasons are listed (E5.5).
5. The result, findings, candidates and corpus snapshot are stored once (E5.6).
"""

from __future__ import annotations

import logging
import re
from datetime import date
from typing import Any
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from openepi.core import assessment as core
from openepi.core.evidence import AmbiguousQuoteError, QuoteNotFoundError, locate_quote
from openepi.core.prompts import Material
from openepi.core.provenance import ActorType
from openepi.infra import audit, jobs
from openepi.infra import references as refs
from openepi.infra import search as engine
from openepi.infra.audit import Actor, AuditEvent
from openepi.infra.auth import Principal, load_principal
from openepi.infra.db import Conn, set_access_context
from openepi.infra.embeddings import EmbeddingClient, EmbeddingError, to_pgvector
from openepi.infra.model_calls import Input, ModelCallFailed, ModelCallRefused, ModelGuard

log = logging.getLogger("openepi.assessments")
RUN_JOB = "assessment.run"
MAX_CANDIDATES = 12  # provisions found by search
MAX_EXPANDED = 6  # more provisions reached through cross-references
MAX_CANDIDATE_CHARS = 4_000  # text per provision placed in context
_TERM = re.compile(r"[^\W\d_][\w'-]{2,}")
_STOPWORDS = (
    "the and for with that this from are was were our your their its can may must will shall should "
    "would could does did has have had not any all who what when where which how why into about than "
    "then them they there these those been being under over also only such each other"
)
_STOP = frozenset(_STOPWORDS.split())


def keyword_query(text: str) -> str:
    """Any of the distinctive words, in web-search syntax ("a or b or c")."""
    seen: list[str] = []
    for word in _TERM.findall(text.lower()):
        if word not in _STOP and word not in seen:
            seen.append(word)
    return " or ".join(seen[:40])


def create(conn: Conn, p: Principal, question: str, situation: str | None, as_of: date) -> tuple[UUID, UUID]:
    """Record the request and queue its job. Returns (assessment id, job id)."""
    who = f"{p.kind}:{p.handle}"
    assessment_id = uuid4()  # chosen first: the row is written once, with its job
    with conn.transaction():
        job_id = jobs.enqueue(
            conn, p.org_id, RUN_JOB, {"assessment_id": str(assessment_id)}, created_by=who, max_attempts=1
        )
        conn.execute(
            """INSERT INTO assessment (id, org_id, principal_id, job_id, question, situation, as_of)
               VALUES (%s, %s, %s, %s, %s, %s, %s)""",
            (assessment_id, p.org_id, p.id, job_id, question, situation, as_of),
        )
        audit.record(
            conn,
            p.org_id,
            Actor(ActorType.USER, who),
            AuditEvent(
                "assessment.requested", "assessment", str(assessment_id), data={"job_id": str(job_id)}
            ),
        )
    return assessment_id, job_id


# ------------------------------------------------------------------ candidates (E5.2)


def candidates(
    conn: Conn, p: Principal, text: str, as_of: date, embedder: EmbeddingClient | None = None
) -> tuple[list[dict[str, Any]], str]:
    """Provisions to place in context: search hits, then one hop along resolved references.

    Search is hybrid (any of the words, plus nearest by meaning) when an embedding server is
    configured, and keyword only otherwise or when it is unavailable. Returns the candidates and
    the retrieval used ("hybrid" or "keyword")."""
    query = keyword_query(text)
    vector = None
    if embedder is not None:
        try:
            vector = to_pgvector(embedder.embed_query(text))
        except EmbeddingError as exc:
            log.warning("embedding server unavailable; assessment candidates by keyword only: %s", exc)
    retrieval = "hybrid" if vector else "keyword"
    hits = []
    if query or vector:
        model = embedder.config.model if vector and embedder else None
        hits = engine.search(
            conn, p, engine.SearchQuery(q=query or text, as_of=as_of, limit=MAX_CANDIDATES),
            query_vector=vector, model=model, keyword=bool(query),
        )  # fmt: skip
    chosen: dict[UUID, dict[str, Any]] = {h["provision_id"]: h | {"via": None} for h in hits}
    for version_id in sorted({h["version_id"] for h in hits}, key=str):
        mentions = refs.list_references(conn, p, refs.ReferenceQuery(version_id=version_id, as_of=as_of))
        for m in mentions:
            if len([c for c in chosen.values() if c["via"]]) >= MAX_EXPANDED:
                break
            target = m.get("target_provision_id")
            if m["provision_id"] in chosen and target and target not in chosen and m["status"] == "resolved":
                chosen[target] = {
                    "provision_id": target,
                    "via": {
                        "type": "references",
                        "mention": m["mention"],
                        "from_provision_id": str(m["provision_id"]),
                    },
                }
    if not chosen:
        return [], retrieval
    rows = conn.execute(
        """SELECT pr.id AS provision_id, pr.path, pr.label, pr.heading, pr.char_start,
                  coalesce((SELECT min(c.char_start) FROM provision c WHERE c.parent_id = pr.id), pr.char_end)
                      AS own_end,
                  v.id AS version_id, v.seq, v.version_label, v.status AS version_status,
                  v.effective_from, v.effective_to, v.canonical_text,
                  d.id AS document_id, d.title AS document_title, d.source_id
           FROM provision pr JOIN document_version v ON v.id = pr.version_id
           JOIN document d ON d.id = v.document_id
           WHERE pr.id = ANY(%s) AND v.org_id = %s""",
        (list(chosen), p.org_id),
    ).fetchall()
    by_id = {r["provision_id"]: r for r in rows}
    out = []
    for i, pid in enumerate(chosen):
        r = by_id.get(pid)
        if r is None:
            continue
        own = r["canonical_text"][r["char_start"] : r["own_end"]]
        out.append(r | {"ref": f"c{i + 1}", "text": own[:MAX_CANDIDATE_CHARS], "via": chosen[pid]["via"]})
    return out, retrieval


# ------------------------------------------------------------------ running (worker)


def run(
    conn: Conn,
    guard: ModelGuard | None,
    assessment_id: UUID,
    job_id: UUID | None = None,
    embedder: EmbeddingClient | None = None,
) -> dict[str, Any]:
    a = conn.execute("SELECT * FROM assessment WHERE id = %s", (assessment_id,)).fetchone()
    if a is None:
        return {"skipped": "assessment not found"}
    if conn.execute("SELECT 1 FROM assessment_result WHERE assessment_id = %s", (assessment_id,)).fetchone():
        return {"skipped": "assessment already answered"}  # results are written once
    p = load_principal(conn, a["principal_id"])
    if p is None:
        return _fail(conn, a, "the person who asked is disabled")
    if guard is None:
        return _fail(conn, a, "text generation is off (OPENEPI_LLM_PROVIDER=none)")
    # Search as the asker: their groups decide what may be considered, now, not when queued.
    with conn.transaction():
        set_access_context(conn, p.org_id, p.is_admin, p.access_groups, p.id)
        found, retrieval = candidates(
            conn, p, f"{a['question']}\n{a['situation'] or ''}", a["as_of"], embedder
        )
    snapshot = {
        "versions": sorted({str(c["version_id"]) for c in found}),
        "as_of": a["as_of"].isoformat(),
        "retrieval": retrieval,
    }
    if retrieval == "hybrid" and embedder is not None:
        snapshot["embedding_model"] = embedder.config.model
    if not found:
        decision = core.decide([])
        return _done(
            conn, a, decision, [], [], found, snapshot, [], summary="No policy text matched the question."
        )
    task = f"Question: {a['question']}"
    if a["situation"]:
        task += f"\n\nSituation: {a['situation']}"
    try:
        result = guard.run(
            conn,
            org_id=a["org_id"],
            actor_id=f"assessment:{a['id']}",
            prompt=core.ASSESS_PROMPT,
            task=task,
            inputs=[Input(c["source_id"], Material("provision", c["ref"], c["text"])) for c in found],
            job_id=job_id,
        )
    except (ModelCallRefused, ModelCallFailed) as exc:
        return _fail(conn, a, str(exc), found, snapshot, [exc.model_call_id])
    judgement = result.value
    assert isinstance(judgement, core.Judgement)
    by_ref = {c["ref"]: c for c in found}
    facts: list[core.ItemFacts] = []
    resolved: list[dict[str, Any] | None] = []
    forged = 0
    for item in judgement.items:
        c = by_ref.get(item.candidate.strip())
        span = None
        if c is None:
            forged += 1
        else:
            try:
                span = locate_quote(c["canonical_text"], item.quote, c["char_start"], c["own_end"])
            except (QuoteNotFoundError, AmbiguousQuoteError):
                span = None
        resolved.append({"candidate": c, "span": span} if c and span else None)
        facts.append(core.ItemFacts(
            item.applicability, span is not None, item.statement_kind, item.contradicted_by_situation,
            tuple(item.conditions), tuple(item.missing_facts),
        ))  # fmt: skip
    flags = [f.strip()[:300] for f in judgement.interpretation_flags if f.strip()]
    if forged:
        flags.insert(0, f"{forged} proposed item(s) cited provisions that were not among the candidates")
    kept_conflicts = [
        c for c in judgement.potential_conflicts
        if len(c.items) >= 2 and all(0 <= i < len(facts) and facts[i].verified for i in c.items)
    ]  # fmt: skip
    decision = core.decide(facts, potential_conflicts=len(kept_conflicts), interpretation_flags=flags)
    return _done(
        conn, a, decision, judgement.items, resolved, found, snapshot, [result.model_call_id],
        summary=judgement.summary, conflicts=kept_conflicts, call_id=result.model_call_id,
    )  # fmt: skip


def _fail(
    conn: Conn,
    a: dict[str, Any],
    error: str,
    found: list[dict[str, Any]] | None = None,
    snapshot: dict[str, Any] | None = None,
    calls: list[UUID] | None = None,
) -> dict[str, Any]:
    conn.execute(
        """INSERT INTO assessment_result (assessment_id, org_id, status, error, candidates, corpus_snapshot,
                                          prompt, model_call_ids)
           VALUES (%s, %s, 'failed', %s, %s, %s, %s, %s)""",
        (a["id"], a["org_id"], error[:500], [c["provision_id"] for c in found or []], Jsonb(snapshot or {}),
         core.ASSESS_PROMPT.ref, calls or []),
    )  # fmt: skip
    return {"assessment_id": str(a["id"]), "status": "failed", "error": error}


def _done(
    conn: Conn,
    a: dict[str, Any],
    decision: core.Decision,
    items: list[core.ProposedItem],
    resolved: list[dict[str, Any] | None],
    found: list[dict[str, Any]],
    snapshot: dict[str, Any],
    calls: list[UUID],
    *,
    summary: str,
    conflicts: list[core.ProposedConflict] | None = None,
    call_id: UUID | None = None,
) -> dict[str, Any]:
    envelope_items: list[dict[str, Any]] = []
    missing: dict[str, list[str]] = {}
    with conn.transaction():
        finding_ids: dict[int, UUID] = {}
        for ordinal, index in enumerate(decision.kept):
            item, r = items[index], resolved[index]
            assert r is not None and call_id is not None
            c, (start, end) = r["candidate"], r["span"]
            row = conn.execute(
                """INSERT INTO finding (org_id, assessment_id, ordinal, kind, applicability, statement_kind,
                       text, responsible_actor, conditions, missing_facts, provision_id, version_id,
                       quote, char_start, char_end, model_call_id)
                   VALUES (%s, %s, %s, 'applicable_requirement', %s, %s, %s, %s, %s, %s, %s, %s,
                           %s, %s, %s, %s)
                   RETURNING id""",
                (
                    a["org_id"],
                    a["id"],
                    ordinal,
                    item.applicability,
                    item.statement_kind[:60],
                    item.text[:1000],
                    (item.responsible_actor or None),
                    Jsonb(item.conditions[:20]),
                    Jsonb(item.missing_facts[:20]),
                    c["provision_id"],
                    c["version_id"],
                    c["canonical_text"][start:end],
                    start,
                    end,
                    call_id,
                ),
            ).fetchone()
            assert row is not None
            finding_ids[index] = row["id"]
            for fact in item.missing_facts:
                missing.setdefault(fact.strip()[:300], []).append(str(row["id"]))
            envelope_items.append({
                "finding_id": str(row["id"]), "kind": "applicable_requirement",
                "applicability": item.applicability, "statement_kind": item.statement_kind,
                "text": item.text, "responsible_actor": item.responsible_actor,
                "conditions": item.conditions, "origin": "ai_interpretation", "review_state": "unreviewed",
                "evidence": [{
                    "document_id": str(c["document_id"]), "document_title": c["document_title"],
                    "version_id": str(c["version_id"]), "version_label": c["version_label"],
                    "provision_id": str(c["provision_id"]), "provision_path": c["path"],
                    "provision_heading": c["heading"], "quote": c["canonical_text"][start:end],
                    "char_start": start, "char_end": end, "verification": {"status": "verified"},
                }],
                "via_relationships": [c["via"] | {"origin": "deterministic"}] if c["via"] else [],
            })  # fmt: skip
        envelope = {
            "assessment_id": str(a["id"]),
            "api_version": "v1",
            "as_of": a["as_of"].isoformat(),
            "question": a["question"],
            "situation": a["situation"],
            "outcome": decision.outcome,
            "outcome_basis": decision.basis,
            "authority_notice": core.AUTHORITY_NOTICE,
            "summary": summary[:2000] if envelope_items else "No verified policy text bears on the question.",
            "items": envelope_items,
            "missing_information": [{"fact": f, "needed_for": ids} for f, ids in missing.items()],
            "potential_conflicts": [
                {"finding_ids": [str(finding_ids[i]) for i in x.items], "reason": x.reason[:500]}
                for x in conflicts or []
            ],
            "human_review_required": [
                {"reason": r, "suggested_reviewer_role": "policy_owner"} for r in decision.reasons_for_review
            ],
            "sources_considered": [
                {
                    "document_id": str(c["document_id"]),
                    "document_title": c["document_title"],
                    "version_id": str(c["version_id"]),
                    "version_label": c["version_label"],
                    "status": c["version_status"],
                }
                for c in {c["version_id"]: c for c in found}.values()
            ],
            "verification": {
                "all_citations_verified": decision.removed_unverified == 0,
                "unverified_items_removed": decision.removed_unverified,
            },
            "provenance": {
                "model_call_ids": [str(x) for x in calls],
                "prompt": core.ASSESS_PROMPT.ref,
                "candidates": len(found),
                "corpus_snapshot": snapshot,
            },
        }
        conn.execute(
            """INSERT INTO assessment_result (assessment_id, org_id, status, outcome, envelope, candidates,
                                              corpus_snapshot, prompt, model_call_ids)
               VALUES (%s, %s, 'done', %s, %s, %s, %s, %s, %s)""",
            (a["id"], a["org_id"], decision.outcome, Jsonb(envelope), [c["provision_id"] for c in found],
             Jsonb(snapshot), core.ASSESS_PROMPT.ref, calls),
        )  # fmt: skip
    return {"assessment_id": str(a["id"]), "status": "done", "outcome": decision.outcome,
            "findings": len(envelope_items)}  # fmt: skip


def get(conn: Conn, p: Principal, assessment_id: UUID) -> dict[str, Any] | None:
    """The assessment if the caller asked it or is an administrator; with its result once done."""
    return conn.execute(
        """SELECT a.id, a.question, a.situation, a.as_of, a.created_at, a.job_id, r.status, r.outcome,
                  r.envelope, r.error, r.completed_at
           FROM assessment a LEFT JOIN assessment_result r ON r.assessment_id = a.id
           WHERE a.id = %s AND a.org_id = %s AND (%s OR a.principal_id = %s)""",
        (assessment_id, p.org_id, p.is_admin, p.id),
    ).fetchone()
