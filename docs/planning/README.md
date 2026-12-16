# OpenEPI planning documents

Status: **Draft for maintainer review** · Prepared 2026-12-16 · Planning documents, not
user documentation.

## Contents

| # | Document | Covers |
|---|---|---|
| — | [`../decision-log.md`](../decision-log.md) | Approved and pending decisions, assumptions, open questions |
| 01 | [Scope and MVP](01-scope-and-mvp.md) | What OpenEPI is, MVP critique, smallest "beyond RAG" slice, open issues |
| 02 | [Product definition](02-product-definition.md) | Problem, users, use cases, hypotheses, boundaries, success criteria |
| 03 | [Architecture](03-architecture.md) | Context, containers, modules, flows, security boundaries, extension, deployment |
| 04 | [Technology decisions](04-technology-decisions.md) | Option matrix and the approved MVP stack |
| 05 | [Policy intelligence model](05-policy-intelligence-model.md) | Entities, evidence, provenance, versions, applicability, response contract, schema |
| 06 | [Licensing and repository](06-licensing-and-repository.md) | Licence boundaries, contributor agreement, dependency policy, repo layout (**legal review required**) |
| 07 | [Security and threat model](07-security-threat-model.md) | Assets, actors, boundaries, mitigations, acceptance criteria |
| 08 | [Evaluation strategy](08-evaluation-strategy.md) | Datasets, metrics, harness, release criteria |
| 09 | [MVP backlog](09-mvp-backlog.md) | Epics, stories, acceptance criteria, definition of done |
| 10 | [Roadmap](10-roadmap.md) | Milestones M1–M3 and beyond |
| 12 | [Risk register](12-risk-register.md) | Main risks and mitigations |

## Summary

1. **OpenEPI is more than RAG because it keeps structure, verifies evidence, labels
   epistemic status and abstains on purpose.** The MVP proves this with a measured
   comparison against a plain RAG baseline.
2. **The MVP is deliberately narrow.** Gap checks are deterministic only, conflicts are
   narrow and shown as "potential", there are five relationship types and no rule engine.
3. **Architecture:** a modular monolith (FastAPI API + worker) on PostgreSQL + pgvector. It
   uses one OpenAI-compatible model adapter, built-in parsers, a static React UI and Docker
   Compose, with a local model by default. There is no graph database, message broker,
   separate vector store or agent framework.
4. **Licensing:** AGPLv3 core and Apache-2.0 SDKs and connectors. No copyleft dependencies
   in the core, out-of-process integrations, and a contributor agreement before accepting
   outside contributions.
5. **Open issues:** a name collision with the OpenEpi epidemiology toolkit, and
   redistribution limits on public policy texts, handled with a fetch-and-verify manifest.
6. **First milestone, M1 "Evidence spine":** versioned, access-controlled, verifiable
   provision-level evidence, with no LLM in the critical path and 30 labelled benchmark
   cases.
