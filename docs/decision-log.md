# OpenEPI decision log

Each entry is one of: **Approved**, **Recommended** (awaiting maintainer decision),
**Assumption**, **Open question**, or **Legal** (needs counsel). Consequential technical
decisions also get an ADR in [`adr/`](adr/).

Last updated: 2026-12-20.

## Approved

| ID | Decision | Date |
|---|---|---|
| D-04 | Start engineering now. | 2026-12-16 |
| D-10 | Web UI: React + TypeScript built with Vite as a static single-page app, served by Caddy, calling only the public `/v1` API via the generated TypeScript client. No Node.js server in production; not Next.js. | 2026-12-16 |
| D-11 | MVP stack: Python 3.13, FastAPI, Pydantic; PostgreSQL 17 + pgvector; Postgres job queue; built-in parsers (Docling optional); Docker Compose + Caddy; REST + OpenAPI 3.1 under `/v1` (04). | 2026-12-16 |
| D-15 | Models: one adapter speaking the OpenAI-compatible API (local servers, AI gateways, cloud), plus optional native Anthropic support. Local/self-hosted model by default; external providers opt-in per install and per source (ADR 0008). The default provider was changed by D-23. | 2026-12-16 |
| D-16 | Repositories: `open-epi/openepi` (AGPL core) and `open-epi/openepi-sdk` (Apache-2.0); connectors repo later; one licence per repo (06 §8). | 2026-12-16 |
| D-17 | First milestone: M1 "Evidence spine" (10 §1). | 2026-12-16 |
| D-18 | MVP cuts: deterministic gap checks only, narrow "potential" conflicts, five relationship types, no rule engine (01 §2). | 2026-12-16 |
| D-19 | Original implementation only: no code copied from other codebases; third-party code only as declared dependencies under allowed licences. | 2026-12-16 |
| D-20 | YAML for human-written configuration (dataset manifests, benchmark cases, prompt definitions, source config, organization vocabularies), loaded only with a safe loader and validated against JSON Schema. JSON for the API. Secrets only in environment variables. | 2026-12-16 |
| D-21 | Agent access: REST + OpenAPI for any framework; MCP adapter in milestone M2. | 2026-12-16 |
| D-22 | Default embedding model: Qwen3-Embedding-0.6B (Apache-2.0 weights; 1024-dimension vectors; English and French), served locally through any OpenAI-compatible server. Semantic search stays off until an operator configures an embedding endpoint; keyword search works without one. Changing the default model later means re-embedding. | 2026-12-20 |
| D-23 | Text generation: Claude (`claude-opus-5-5`, through Anthropic's official Python SDK, Apache-2.0) is the default provider for now. Operators can choose OpenAI, Google Gemini, or any OpenAI-compatible server, including local models, with `OPENEPI_LLM_PROVIDER`; `none` turns generation off. Nothing is sent until an operator provides credentials and a feature calls the model. Embeddings stay a separate choice (D-22), since Anthropic offers no embedding model. Per-source rules that forbid external models remain planned (ADR 0009, which replaces the default in ADR 0008). | 2026-12-20 |
| D-24 | Model platforms and gateways: Claude can also run on Amazon Bedrock (`bedrock`) and Microsoft Foundry (`foundry`), and other models there run through `bedrock_openai` and `foundry_openai`. Any AI gateway (LiteLLM, Kong, Portkey and others) works through a base URL plus optional extra headers. AWS SigV4 is supported through the optional `aws` extra (boto3). GitHub Copilot is left out for now because GitHub offers no model API for applications since GitHub Models was retired (ADR 0010). | 2026-12-20 |
| D-25 | Open Policy Agent is optional. When configured, every authenticated API request also needs OPA's approval. OPA can refuse a request or narrow roles and access groups (row-level security follows), never widen them. OpenEPI fails closed when OPA is unavailable. An example policy ships in `deploy/opa` (ADR 0011). | 2026-12-20 |
| D-26 | Every model call goes through one guarded entry point: per-source model rules (`any`, `self_hosted`, `none`; unknown sources and undeclared endpoints fail closed), optional monthly token and spending budgets, registered and hashed prompts, document text fenced in randomly tagged data blocks, schema-checked answers with one repair, and an append-only `model_call` log without text. New sources allow any configured model unless an administrator restricts them (maintainers' choice); `OPENEPI_SOURCE_MODEL_USE_DEFAULT` changes the default per install (ADR 0012). | 2026-12-21 |
| D-27 | Statements (05 §4) are extracted by the configured model through the guardrails, in batches of provisions, and every quote is checked by code inside its own provision (E4.3, E4.4). Unverified statements are kept but hidden by default. Each extraction is an immutable run. Extraction runs on request by an administrator or policy owner; automatic extraction after parsing is an opt-in setting, because it sends text to a model and costs tokens. | 2026-12-21 |
| D-28 | Changes between versions are matched by a deterministic rule (`match-1`), not a model: identical text first, then the same section by heading with similar text, then nearly identical text anywhere; each previous item is used once. Provision changes are computed when read; statement links (`same_as_previous`, `changed_from`) are stored with the extraction run they belong to. Reviews never carry over automatically (05 §8). | 2026-12-21 |
| D-29 | Assessments (05 §5, §10) answer a question from what the asker may see: keyword search plus one hop along resolved cross-references, then one guarded model call that must cite candidates by ref. Code rejects unknown refs, verifies quotes and computes the outcome; the model never chooses it. An assessment, its result and its findings are written once and are readable only by the person who asked and administrators, because the answer quotes sources that colleagues may not see. Assessments run on request only. | 2026-12-21 |
| D-30 | Human review (05 §3): reviews of statements and assessment findings are append-only rows; the reviewed record never changes and its state is the latest verdict. Verdicts need the reviewer, policy owner or admin role; anyone who can see a record may comment. Decision authority (an organizational decision) needs the `policy_owner` role and access to the statement's source; administrators do not get it from their role, and findings cannot carry it. Roles are organization-wide for now; ownership per source is future work. An amendment keeps the corrected wording on the review instead of a separate record. | 2026-12-23 |
| D-31 | Local accounts (E9.1, 07 §5): passwords stored as Argon2id (argon2-cffi defaults, RFC 9106 second profile); at least 12 characters, no composition rules, not containing the handle. Five consecutive failures lock the account for 15 minutes; a wrong current password on a password change counts. Every refusal returns the same answer; the reason is audited. A sign-in returns an ordinary API token of kind `session` that expires (12 h by default); a password change ends a person's sessions but not operator-issued tokens. Service identities cannot have passwords. Per-address rate limiting is the reverse proxy's job. | 2026-12-23 |
| D-32 | Scoped tokens (E9.3): a token's scope is a list of roles and a list of access groups, each optional (absent: all of its principal's). Scopes only narrow and are applied at every request, so a principal that loses a role loses it on all its tokens; an administrator's token limited to some roles has just those. Tokens made through the API always expire (90 days at most by default), may not outlive the token that made it, and get a fixed snapshot of the maker's roles and groups when none are asked for. Revoking a token does not revoke tokens it made. Queued work runs with the principal's access, after the request was checked with the token's. | 2026-12-23 |
| D-33 | Inferred relationships (E6.3): three types for now (`implements`, `exception_to`, `assigns_responsibility`), between provisions. Inference runs per version, one model call per provision that has candidates (the provisions it references, then up to 8 search hits from other versions, 6 candidates at most, 200 provisions per run), chosen as the requester. A link is kept only when its quote from each side is found exactly once in that provision; there is no "unverified" link. Links are stored in a `relationship` table with runs, like statements, and are visible only when both ends are. Precision and recall are reported, not bars (08 §3.2). | 2026-12-23 |
| — | Repository is public; external contributions are not accepted until a contributor agreement exists. | 2026-12-16 |

## Recommended, awaiting decision

| ID | Decision | Recommendation | Reversible? |
|---|---|---|---|
| D-06 | Advisory, not enforcement | OpenEPI returns advisory, evidence-backed assessments and never blocks, enforces, routes or scores | Costly once relied on |
| D-08 | Name | Trademark clearance of "OpenEPI" given the established OpenEpi toolkit; prepare alternatives | Yes, until widely promoted |
| D-09a | AGPL variant | `AGPL-3.0-only` (subject to counsel) | Hard after first release |
| D-09b | Contributor model | CLA or assignment with relicensing rights, plus a public commitment that contributions stay under an OSI-approved licence | Hard after contributions arrive |
| D-12 | Docs and fixtures licence | CC-BY-4.0 (alternative CC0) | Hard after release |
| D-13 | Language | English MVP; language-aware model; French post-MVP | Yes |
| D-14 | Retention and deletion | Purge content, keep tombstone (hashes) and audit | Moderate |

## Assumptions

| ID | Assumption | Revisit when |
|---|---|---|
| A1–A6 | See 02 §10 | M2 evaluation |
| A7 | One organization per install; `org_id` on every table | First multi-tenant hosting design |
| A8 | Corpus per install ≤ 10⁴ documents in the first year | Load test at 10× |

## Open questions

| ID | Question |
|---|---|
| Q1 | Who are the first 3–5 pilot organizations? |
| Q2 | Will an external policy practitioner help label benchmark cases? |
| Q3 | Budget for hosted-model evaluation runs. |
| Q5 | Which legal entity (or person) is the copyright holder named in `LICENSE` headers and the CLA? (L1) |

## Legal items

See [planning/06 §9](planning/06-licensing-and-repository.md#9-outstanding-legal-questions).
