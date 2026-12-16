# 01 — Scope review and the smallest "beyond RAG" MVP

Status: **Draft for maintainer review** · Date: 2026-12-16

## 1. What OpenEPI is

OpenEPI is a self-hostable engine that sits between an organization's authoritative
documents (policies, directives, standards, procedures) and the people, applications and
AI agents who need to apply them. It turns those documents into a **versioned,
evidence-linked representation**: provisions, the statements they make (obligations,
prohibitions, permissions, responsibilities, exceptions, definitions) and the relationships
between them. On top of that it answers questions and evaluates described situations,
returning **structured, cited, explicitly uncertain** results that any person or system can
verify against the exact source text and version. A human can review those results without
the evidence being overwritten.

Retrieval and generation are commodities. OpenEPI's differentiators are four properties
that conventional RAG lacks:

1. **Persistent, inspectable structure.** Extracted provisions and relationships exist as
   records with provenance, not as transient context in a prompt.
2. **Verifiable evidence.** Every material claim points to an immutable document version,
   a span and a quote that code (not the model) has checked.
3. **Epistemic status as data.** Every record says whether it is source text, AI-extracted,
   AI-inferred, AI-interpreted, human-reviewed or a human-approved decision.
4. **Principled abstention.** "Insufficient information", "conflicting requirements" and
   "human review required" are first-class outcomes, not failure modes.

## 2. Is the originally proposed MVP the right size?

**No. It was too broad, and too shallow where it matters.**

It was too broad because the 12-step MVP touched all eight capabilities, from ingestion and
extraction to relationships, conflicts, gaps, applicability, review, verification and a UI.
With a small team, that produces eight shallow features, each of which looks like a RAG demo.

It was too shallow because it did not require the things that actually prove "beyond RAG":
a *measured* comparison against a plain RAG baseline, *verified* citations, and
*demonstrated* abstention on questions without support.

Cuts for the MVP (D-18, approved):

- **Gap analysis:** deterministic checks only. These cover broken cross-references,
  references to superseded or missing documents, defined terms used without a definition,
  and responsibilities assigned to undefined roles. LLM-based "ambiguity" and "missing
  requirement" detection is deferred, because absence of evidence is not evidence of absence.
- **Conflict detection:** only candidate pairs that share a subject and have opposite
  modality, confirmed by an LLM judgement and shown as *potential* conflicts for review.
- **Relationships:** five types: `references`, `supersedes`, `implements`, `exception_to`
  and `assigns_responsibility`.
- **Applicability:** no rule engine. Conditions are text spans with a few typed facets.
- **UI:** a minimal review and evidence-inspection UI. No dashboards.
- **Connectors:** upload and URL fetch only.

## 3. The smallest end-to-end slice that proves "beyond RAG"

> **Given** ~12 Canadian federal policy instruments (fetched, hashed and versioned,
> including one superseded version) and a small labelled synthetic corpus,
> **when** a user or agent submits a described situation
> ("A department wants to acquire an AI-enabled SaaS application that processes employee
> personal information"),
> **OpenEPI returns** a structured assessment. Each potentially applicable requirement is a
> **persisted, extracted statement** (not a chunk). Each has a **code-verified quote and
> location in a specific document version**, and the **relationships** that brought it in.
> The assessment also lists the **facts it could not determine**, any **potential
> conflict** with evidence on both sides, and an outcome of `conditional` or
> `insufficient_information` rather than yes or no;
> **and** a reviewer can confirm or reject each item, with the review stored alongside the
> AI output, never over it;
> **and** an external script can re-verify every citation using only the public API and the
> published hashes.

The proof is a **benchmark table** comparing OpenEPI against a plain top-k RAG baseline on
the same model. It measures requirement recall, citation correctness, unsupported-claim
rate and correct abstention (08).

The demo is framed as **policy question answering about a described situation**. It has no
intake form, no scoring, no prioritization, no approval routing and no "request" object
(02 §6).

## 4. Open issues found during scoping

| # | Issue | Handling |
|---|---|---|
| a | **Name collision.** "OpenEpi" (openepi.com) is an established MIT-licensed epidemiology toolkit. This means weaker search discoverability, likely confusion, and possible trademark difficulty. | Trademark clearance before wide promotion; keep alternatives ready (D-08). |
| b | "Verification" needs a precise definition. | Four levels: quote, source hash, temporal validity, and optional entailment; then human review (05 §6). |
| c | Document-level authorization in a single-organization install. | Access groups on sources, enforced before retrieval and by row-level security. |
| d | Redistribution of public policy texts is restricted (Canada.ca forbids commercial redistribution). | Fetch-and-verify manifest; bundle only synthetic fixtures (06 §6). |
| e | Domain-agnosticism is claimed but the demo corpus has one style. | A second synthetic corpus in a different organizational style. |
| f | Canadian public-sector corpora are bilingual. | English MVP; language-aware model; French post-MVP (D-13). |
| g | "Humans and AI agents equally". | REST + OpenAPI first; MCP adapter in M2 (D-21). |
| h | The candidate entity list (22 types) is too large. | 9 core tables; the rest are `statement.kind` values or relationship types (05). |
| i | Retention vs immutable versions and audit. | Purge content, keep tombstones (D-14). |
| j | Confidential policies and model providers. | Local model by default; external providers opt-in (D-15). |
| k | No release criteria. | 08 §6. |

## Sources

- [Canada.ca Terms and conditions](https://www.canada.ca/en/transparency/terms.html)
- [OpenEpi (Wikipedia)](https://en.wikipedia.org/wiki/OpenEpi)
- [Directive on Automated Decision-Making](https://www.tbs-sct.canada.ca/pol/doc-eng.aspx?id=32592) and [archived 2023 version](https://www.tbs-sct.canada.ca/pol/doc-eng.aspx?id=32746)
