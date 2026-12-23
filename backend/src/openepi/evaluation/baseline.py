# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""The plain RAG baseline (planning/08 §1, backlog E11.3).

Same model, same corpus, same access rules and the same search as OpenEPI's candidates, but
none of what OpenEPI adds: no cross-reference expansion, no code verification of quotes and no
computed outcome. The model reads the top search hits and answers with citations and an outcome
of its own choosing. Its calls still go through the guardrails (source rules, budgets, fencing,
logging), so the baseline sends nothing OpenEPI would not.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict

from openepi.core.assessment import Outcome
from openepi.core.evidence import normalize_quote
from openepi.core.prompts import Material, Prompt, register
from openepi.infra import assessments
from openepi.infra import search as engine
from openepi.infra.auth import Principal
from openepi.infra.db import Conn
from openepi.infra.embeddings import EmbeddingClient, EmbeddingError, to_pgvector
from openepi.infra.model_calls import Input, ModelCallFailed, ModelCallRefused, ModelGuard

TOP_K = 8  # excerpts given to the model


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Citation(_Strict):
    excerpt: str
    quote: str


class Answer(_Strict):
    answer: str
    outcome: Outcome
    citations: list[Citation]
    missing_facts: list[str]


RAG_PROMPT = register(
    Prompt(
        id="baseline.rag",
        version=1,
        instructions="""\
Answer the question using only the policy excerpts in the data blocks; each block's ref
identifies it. Cite the excerpts you rely on by ref, with the exact words you rely on as the
quote. Choose one outcome: supported (the policies answer it and nothing is missing),
conditional (the answer depends on facts not given), potentially_inconsistent (the situation
appears to break a policy), conflicting_requirements (the policies disagree),
insufficient_information (the excerpts do not answer it) or human_review_required. List facts
you would need as missing_facts. Answer with a JSON object only.""",
        output=Answer,
        description="Plain RAG baseline for the evaluation (not used by the product)",
    )
)


def answer(
    conn: Conn,
    guard: ModelGuard,
    p: Principal,
    question: str,
    situation: str | None,
    as_of: date,
    embedder: EmbeddingClient | None = None,
) -> dict[str, Any]:
    """The baseline's answer: its outcome, its citations (each with whether the quote occurs in
    the cited excerpt) and the hits it was shown."""
    text = f"{question}\n{situation or ''}"
    query = assessments.keyword_query(text)
    vector = None
    if embedder is not None:
        try:
            vector = to_pgvector(embedder.embed_query(text))
        except EmbeddingError:
            vector = None
    hits = []
    if query or vector:
        hits = engine.search(
            conn, p, engine.SearchQuery(q=query or text, as_of=as_of, limit=TOP_K),
            query_vector=vector, model=embedder.config.model if vector and embedder else None,
            keyword=bool(query),
        )[:TOP_K]  # fmt: skip
    shown = {f"e{i + 1}": h for i, h in enumerate(hits)}
    if not shown:
        return {"outcome": "insufficient_information", "citations": [], "missing_facts": [], "shown": [],
                "error": None}  # fmt: skip
    texts = {
        r["id"]: r["canonical_text"][r["char_start"] : r["char_end"]][: assessments.MAX_CANDIDATE_CHARS]
        for r in conn.execute(
            """SELECT pr.id, pr.char_start, pr.char_end, v.canonical_text FROM provision pr
               JOIN document_version v ON v.id = pr.version_id WHERE pr.id = ANY(%s)""",
            ([h["provision_id"] for h in hits],),
        ).fetchall()
    }
    task = f"Question: {question}" + (f"\n\nSituation: {situation}" if situation else "")
    try:
        result = guard.run(
            conn, org_id=p.org_id, actor_id="system:baseline", prompt=RAG_PROMPT, task=task,
            inputs=[Input(h["source_id"], Material("provision", ref, texts[h["provision_id"]]))
                    for ref, h in shown.items()],
        )  # fmt: skip
    except (ModelCallRefused, ModelCallFailed) as exc:
        return {"outcome": None, "citations": [], "missing_facts": [], "shown": hits, "error": str(exc)}
    value = result.value
    assert isinstance(value, Answer)
    citations = []
    for c in value.citations:
        hit = shown.get(c.excerpt.strip())
        supported = hit is not None and normalize_quote(c.quote) in normalize_quote(
            texts[hit["provision_id"]]
        )
        citations.append({"hit": hit, "quote": c.quote, "supported": bool(c.quote.strip()) and supported})
    return {"outcome": value.outcome, "citations": citations, "missing_facts": value.missing_facts,
            "shown": hits, "error": None}  # fmt: skip
