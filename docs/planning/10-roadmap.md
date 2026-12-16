# 10 — Development roadmap and first milestone

Status: **Draft for maintainer review** · Date: 2026-12-16 · These are planning estimates
for one developer working with AI assistance, not delivery commitments.

## 0. Start

Engineering starts now (D-04, 2026-12-16). Day 0 = 16 December 2026. Non-engineering work
runs in parallel: name clearance (D-08), contributor agreement (D-09), corpus
redistribution check, and writing the first 30 benchmark cases and synthetic fixtures.

## 1. Recommended first implementation milestone — **M1 "Evidence spine"** (Day 0 → Day 30)

**Goal:** prove the foundation that everything else depends on — *versioned, access-
controlled, verifiable evidence at provision level* — with no LLM in the critical path.

Scope (backlog IDs): E0.1–E0.7, E1.1–E1.7, E2.1–E2.3, E3.1–E3.3, E4.2, E6.1–E6.2,
E7.1 (broken and superseded references only), E11.1–E11.2.

Demonstration at the end of M1:

1. `docker compose up` + `scripts/fetch-datasets` ingests the CA-TBS corpus (hash-verified)
   and the synthetic municipal fixture.
2. Searching "algorithmic impact assessment" with `as_of=2023-01-01` and with today's date
   returns provisions from **different versions** of the Directive on Automated
   Decision-Making, each with a verifiable evidence link.
3. A user without the `hr-confidential` group cannot find any provision of the synthetic
   confidential HR policy by search, ID, relationship or evidence endpoint (S1 suite).
4. The relationship API shows explicit cross-references between instruments, and the
   quality endpoint lists broken references and references to superseded versions.
5. `GET /v1/evidence/{id}/verify` detects a tampered blob in a test.
6. CI runs the fast evaluation suite on 30 labelled cases (ingestion and retrieval
   metrics only).

Exit criteria: 08 §3.1 bars met; S1, S4, S5, S6, S7 pass; ADRs accepted.

Why this first: it is the part conventional RAG systems get wrong (versions, access,
verifiability) and the part that is hardest to retrofit. It uses well-established patterns, so the design risk is low, and it creates the
evaluation discipline before any prompt is tuned. Expect M1 to take ~5–6 weeks.

## 2. 60-day functional milestone — **M2 "Structured intelligence"** (Day 31 → Day 60)

Scope: E4.1, E4.3–E4.6, E5.1–E5.7, E6.3, E8.1–E8.3, E9.1, E9.3, E11.3.

Demonstration: the §5 scenario in 01 end-to-end through the API — extracted statements,
relationship expansion, cited assessment with outcomes and missing facts, review via API —
plus the **first OpenEPI-vs-baseline report** on 30 cases with one local and one hosted
model.

Decision point at Day 60: if OpenEPI does not beat the baseline on requirement recall and
unsupported claims, stop adding features and fix the core (or revisit H1–H4).

## 3. 90-day MVP target — **M3 "Reviewable, reproducible MVP"** (Day 61 → Day 90)

Scope: E7.2 (potential conflicts), E9.2 (OIDC), E10 (minimal UI), E11.4–E11.5,
E12.1–E12.5, E2.4–E2.5 (export + offline verifier), E12.6 if time allows.

Exit: 08 §6 release criteria. Release remains subject to maintainer approval and the legal items in 06 §7.

## 4. Months 4–9

| Theme | Items |
|---|---|
| Community launch (if approved) | Public repo, CLA bot, docs site, contributor guide, good-first-issues, public benchmark report, security disclosure process live |
| Agents | MCP adapter GA; TypeScript client; agent integration examples (framework-neutral) |
| Connectors | Connector SDK GA; SharePoint and Google Drive connectors (Apache) with external_ref + version sync; ACL hints |
| Change intelligence | Change detection on re-fetch; "what changed and which statements/relationships are affected" |
| Language | French ingestion and cross-language `translation_of` relationships (strong Canadian public-interest feature) |
| Quality analysis | LLM-assisted ambiguity and missing-definition suggestions, precision-gated |
| Ops | Helm chart if an adopter needs it; OpenTelemetry traces; hash-chained audit |
| Adopters | 3–5 pilot organizations; feedback drives the post-MVP backlog |

## 5. 12-month direction

- OpenEPI 1.0: stable `/v1` API with deprecation policy; documented data model; benchmark
  suite published so others can compare.
- An interoperable export of statements/relationships (evaluate Akoma Ntoso / LegalRuleML
  mappings only if adopters ask).
- Ecosystem: integrations by others built on the stable API, events and SDKs.

## 6. Milestone reporting template

Each milestone report will cover: what was implemented; files created/modified; tests
executed and **actual** results; known limitations; security and licensing considerations;
decisions made; outstanding issues; recommended next steps.
