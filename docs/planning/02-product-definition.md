# 02 — Product definition

Status: **Draft for maintainer review** · Date: 2026-12-16

## 1. Problem statement

Organizations govern themselves through large bodies of text — policies, directives,
standards, procedures, guidelines, delegations of authority — written by different owners,
at different times, in different styles, and cross-referencing each other loosely. People
who must *apply* this text (an employee buying software, a manager approving travel, an AI
agent drafting a contract) face three problems:

1. **Discovery** — they do not know which instruments apply to their situation.
2. **Interpretation** — applicable requirements are scattered, conditional, and sometimes
   contradictory; responsibility and approval chains are implicit.
3. **Trust** — answers from colleagues, search or chatbots cannot be checked quickly against
   the exact, current, authoritative wording, so either nobody trusts them or, worse,
   everybody does.

Policy owners face the mirror image: they cannot see how their instruments relate, where
they conflict, or which references are broken or out of date.

Conventional RAG addresses discovery partly and makes trust worse: it produces fluent
answers whose citations may not support the claim, mixes versions, never says "I cannot
tell", and leaves nothing persistent to review.

## 2. Product vision

> **One policy intelligence engine serving humans and AI agents equally** — an open,
> self-hostable layer that turns an organization's authoritative documents into verifiable,
> reviewable, structured knowledge, and answers "what applies, what is required, who is
> accountable, and how do we know" with evidence anyone can check.

## 3. Target users

| Persona | Need | Primary interface |
|---|---|---|
| **Policy consumer** (employee, manager) | What applies to me, what must I do, who approves | Via an organization's app or chat that calls the API; minimal OpenEPI UI for inspection |
| **AI agent / application developer** | Policy-grounded guidance an agent can call and cite; machine-readable outcomes incl. "insufficient information" | REST API, SDKs, later MCP |
| **Policy owner / governance analyst** | Map of instruments and relationships; broken references; potential conflicts; review AI extractions | Review UI, API |
| **Reviewer / approver** | Confirm or reject findings; annotate interpretations; see evidence | Review UI |
| **Platform operator / IT** | Self-host securely, control which model provider sees data, audit | Docker Compose, configuration, logs |
| **Auditor / independent verifier** | Re-check a past answer against the exact source versions | Verification API and offline verify script |
| **Integrator / product builder** | Stable contracts to build products and workflows on | API, events, extension points |

Early adopters (hypothesis): public-sector digital/governance teams, Canadian
municipalities and agencies, universities, non-profits with regulatory obligations, and AI
platform teams who need a policy grounding service for internal agents.

## 4. Primary use cases (MVP in bold)

1. **Ask a policy question about a described situation and get a cited, structured answer.**
2. **List potentially applicable requirements for a situation, with the facts needed to decide.**
3. **Inspect and independently verify the evidence behind any answer or finding.**
4. **Review AI-extracted requirements, relationships and findings (confirm / reject / annotate).**
5. **Navigate relationships: what implements, references, supersedes or creates an exception to this instrument.**
6. **Detect deterministic quality issues: broken references, references to superseded instruments, undefined defined-terms, undefined roles.**
7. Surface potential conflicts between requirements for human review (MVP: narrow, see 01 §2).
8. Detect that a source changed and show which extracted requirements are affected (post-MVP; MVP shows version diff only).
9. Ambiguity and missing-requirement analysis (post-MVP).
10. Agent tool access via MCP (milestone after REST is stable).

## 5. Differentiation hypotheses (to be tested, not asserted)

| # | Hypothesis | How we will know |
|---|---|---|
| H1 | Persisted, typed statements improve requirement **recall and precision** for situation questions over chunk retrieval. | Benchmark vs RAG baseline, same model (08 §3). |
| H2 | Code-verified quotes reduce **unsupported citations** to near zero. | Citation correctness ≥ 99% vs baseline measurement. |
| H3 | First-class abstention produces **correct "insufficient information"** where baseline RAG answers anyway. | Abstention set: ≥ 80% correct abstention, ≤ 10% over-abstention. |
| H4 | Explicit relationships (implements/supersedes/exception) surface requirements that similarity search misses. | Recall on "cross-reference-only" benchmark items. |
| H5 | Reviewers can confirm or reject a finding faster with span-level evidence than from a chat answer. | Timed task with 3–5 pilot reviewers (post-MVP). |
| H6 | Organizations will self-host an AGPL engine for this. | Pilot interest; installs; issues from real users. |

If H1–H4 fail, OpenEPI is a well-engineered RAG system and the strategy needs revisiting.

## 6. Product boundaries

### OpenEPI does

- Register sources, ingest and version documents, preserve provenance.
- Extract provisions and statements; extract and store relationships with evidence.
- Retrieve (hybrid, version-aware, access-filtered).
- Answer and assess described situations with structured, cited, uncertain outcomes.
- Deterministic quality checks; narrow potential-conflict detection.
- Minimal human review and annotation; immutable audit.
- Verification APIs and an offline verifier.
- REST API (OpenAPI), SDK clients, later MCP adapter.

### OpenEPI does not (and the line with neighbours)

| Not OpenEPI | Belongs to |
|---|---|
| Intake forms, request objects, business-case scoring, prioritization, portfolio ranking | Intake and portfolio tools |
| Runtime enforcement, blocking, default-deny guardrails, agent-gateway hooks, overrides | Guardrail and policy-enforcement products |
| Policy authoring, drafting, approval workflow, attestation campaigns, lifecycle calendar | Policy management systems |
| Continuous control monitoring, evidence collection from systems, assurance dashboards | GRC and assurance tools |
| Document management / system of record | SharePoint, Drive, etc. |
| Generic chat, agent orchestration, LLM gateway, workflow engine, GRC suite | Out of scope for all |

Rule of thumb: **OpenEPI tells you what the policies say, how they relate, what they
require of a situation, and how sure it is. It never decides, enforces, routes, scores or
schedules.**

## 7. MVP scope

See 01 §3 for the slice and 09 for the backlog. In summary:

- Formats: PDF (born-digital), DOCX, HTML (single page), Markdown/text.
- Connectors: upload; URL fetch with hash pinning.
- Corpus: ~12 Canadian federal policy instruments fetched at install time + two synthetic
  fixture corpora (bundled, CC-BY-4.0 or CC0 — **[DECISION D-12]**).
- Entities: source, document, document_version, provision, statement, relationship,
  evidence, finding, review (+ audit_event, model_call). See 05.
- Outcomes: `supported`, `conditional`, `potentially_inconsistent`, `conflicting_requirements`,
  `insufficient_information`, `human_review_required`.
- Interfaces: REST + OpenAPI; Python client; minimal web UI for review and evidence.
- Auth: local accounts + OIDC; access groups on sources.
- Deployment: `docker compose up` on one machine; works with a local model.

## 8. Non-goals (MVP)

Everything in §6 "does not", plus: scanned-document OCR; non-English; SharePoint/Drive
connectors; multi-tenant hosting; SAML/SCIM; Kubernetes; graph database; fine-tuning;
LLM-based ambiguity/gap analysis; change-impact analysis; analytics dashboards; any
"approve/reject" output.

## 9. Success criteria for the MVP

Quality bars are in 08 §6. Product-level:

1. An external developer reaches a working demo from a clean machine in **≤ 30 minutes**
   following README instructions only (tested by someone who did not build it).
2. The benchmark report shows OpenEPI **beats the RAG baseline** on H1–H4 metrics with the
   same model, and the report is reproducible.
3. Every material claim in the demo scenario is verifiable with the offline verifier.
4. Zero cross-access-group leakage in the access-control test suite.
5. 3–5 external people (policy professionals or agent developers) have run it and given
   recorded feedback.

## 10. Key assumptions

| # | Assumption | Risk if wrong | How to test |
|---|---|---|---|
| A1 | Policies are mostly born-digital PDF/DOCX/HTML with headings. | Parsing quality collapses on scans/complex layouts. | Parse-quality metric on the corpus. |
| A2 | A light deontic model (obligation/prohibition/permission/…) fits most domains. | Over- or under-structured output. | Second synthetic corpus in another style; reviewer feedback. |
| A3 | Mid-size open models (runnable locally) can do statement extraction acceptably. | Self-hosting story becomes "bring an API key". | Evaluate ≥ 1 local and ≥ 1 hosted model per release. |
| A4 | Corpora per install are small (10²–10⁴ documents). | Postgres-only design needs revisiting. | Load test at 10× MVP corpus. |
| A5 | Organizations will accept AGPL for a self-hosted service. | Adoption friction. | Pilot conversations. |
| A6 | The project can establish clean ownership of its code and contributions. | Future licensing options closed. | Contributor agreement (D-09). |
