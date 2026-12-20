# 04 — Technology decision matrix

Status: **Draft for maintainer review** · Date: 2026-12-16

Scoring: ● strong · ◐ adequate · ○ weak, against: velocity, maintainability, adoption, deployment simplicity, security, licensing, sovereignty, familiarity, performance, extensibility, cost, testability, operational complexity. "Proven"
marks a well-established pattern for this kind of system.

A licensing note applies throughout: the core is AGPLv3 and contributions are accepted under
a contributor agreement that keeps the project's future licensing options open (06 §5).
Every core dependency must therefore be under a licence that allows redistribution
without imposing its own copyleft: permissive (MIT, BSD, Apache-2.0, PostgreSQL) and LGPL
(dynamically linked, unmodified) are fine. **GPL/AGPL dependencies in the core are
blocked** — not because they conflict with AGPL, but because the project could not
relicense them. This rules out some otherwise attractive options (PyMuPDF, ParadeDB
`pg_search`, Neo4j Community) and is the main reason this matrix differs from a typical
open-source stack. Dependency licences listed here must be re-verified by tooling
(06 §6) — they are from my knowledge, not an audit.

## 1. Summary — recommended MVP stack

| Area | Recommendation | Reversible? |
|---|---|---|
| Language / backend | Python 3.13, FastAPI, Pydantic v2 (proven) | Costly |
| Database | PostgreSQL 17 (proven) | Costly |
| Vector retrieval | pgvector in the same database (proven) | Yes (behind `retrieval` port) |
| Keyword retrieval | Postgres full-text search + RRF fusion (proven) | Yes |
| Document parsing | Built-in parsers: pdfminer.six, python-docx, BeautifulSoup; Docling optional (proven) | Yes |
| Background jobs | Postgres queue with `SKIP LOCKED` (proven) | Yes |
| LLM integration | Own thin adapter: OpenAI-compatible + Anthropic native; schema-validated outputs (proven) | Yes |
| Relationships | Relational tables + recursive CTEs | Yes |
| Frontend | React + TypeScript (Vite) static SPA over the public API — **[DECISION D-10, revised]** | Yes |
| Authentication | Local accounts + OIDC (Authlib); hashed, scoped API tokens for agents | Moderately |
| Deployment | Docker Compose + Caddy (proven) | Yes |
| API | REST + OpenAPI 3.1, versioned `/v1` | Costly once public |

## 2. Backend framework

| Option | Velocity | Ecosystem for AI/docs | Community familiarity | Ops simplicity | Licence | Verdict |
|---|---|---|---|---|---|---|
| **Python + FastAPI** | ● | ● (parsers, NLP, LLM SDKs, eval tooling) | ● | ● | MIT | **Recommended** |
| Python + Django/DRF | ◐ | ● | ● | ● | BSD | Good admin, heavier; async story weaker |
| TypeScript + NestJS/Hono | ● | ◐ (parsing/eval weaker) | ● | ● | MIT | Splits AI code from API code |
| Go | ◐ | ○ | ◐ | ● | BSD | Great ops, poor AI/doc ecosystem |
| Java/Kotlin + Spring | ◐ | ◐ | ◐ (enterprise-familiar) | ◐ | Apache | Heavier for a 1-person team |

FastAPI gives OpenAPI generation for free, which matters because the API is the product.

## 3. Database

| Option | Fit | Ops | Licence | Verdict |
|---|---|---|---|---|
| **PostgreSQL** | ● relational + JSONB + FTS + vectors + queue + RLS | ● one service to run/back up | PostgreSQL | **Recommended** |
| SQLite (+ sqlite-vec) | ◐ great for a "lite" mode; weak concurrency, no RLS | ● | Public domain / MIT | Consider later for an embedded edition |
| MySQL/MariaDB | ◐ | ◐ | GPL (server) | No advantage |
| MongoDB | ○ for relational integrity | ◐ | SSPL | Licence and fit both poor |

Row-level security is a concrete reason for Postgres: it gives a second, database-enforced
layer for access-group filtering (07 §5).

## 4. Vector retrieval

| Option | Fit | Ops | Licence | Verdict |
|---|---|---|---|---|
| **pgvector** | ● at 10²–10⁵ chunks; transactional with metadata filters | ● no extra service | PostgreSQL | **Recommended** |
| Qdrant / Weaviate | ● at large scale | ○ another service, another ACL surface | Apache / BSD | Revisit only if > ~5M vectors |
| OpenSearch/Elasticsearch | ◐ hybrid built in | ○ heavy | Apache / Elastic (mixed) | Overkill |

Embeddings come from any OpenAI-compatible endpoint (local by default). Embedding *model
weights* have their own licences; pick one under Apache-2.0/MIT by evaluation, and record it
in the dependency inventory. Default chosen (D-22): **Qwen3-Embedding-0.6B** (Apache-2.0,
1024 dimensions). The weights are never bundled; operators pull them into their own model
server.

Keyword: Postgres FTS is adequate. **ParadeDB `pg_search` (BM25) is AGPL** — fine for
the AGPL core today but would block relicensing; avoid in core.

## 5. Document parsing

| Option | Quality on born-digital policies | Weight | Offline | Licence | Verdict |
|---|---|---|---|---|---|
| **Built-in (pdfminer.six + python-docx + BeautifulSoup)** | ◐–● with heading heuristics; exact offsets | ● small | ● | MIT | **Recommended default** (seed, with citation tests) |
| Docling | ● complex layouts, tables | ○ PyTorch + model downloads | ◐ needs model pre-fetch | MIT (code); models have own licences | Optional extra |
| Unstructured | ◐–● | ○ heavy | ◐ | Apache-2.0 | No advantage over Docling |
| PyMuPDF | ● fast, accurate | ● | ● | **AGPL** | **Blocked** in core (relicensing) |
| Apache Tika | ◐ | ○ JVM sidecar | ● | Apache-2.0 | Only if many formats are needed |
| OCR (Tesseract) | n/a for MVP | ◐ | ● | Apache-2.0 | Post-MVP |

HTML is needed for the Canadian corpus (policy instruments are published as web pages).
Choose a permissive HTML parser (e.g. selectolax or BeautifulSoup; verify licences) and
parse the instrument's main content region only.

Implementation note (M1, part 2): pdfminer.six is used directly instead of pdfplumber.
pdfplumber is built on pdfminer.six but also pulls in pypdfium2 (bundled native binaries)
and Pillow, which the parser does not need. HTML uses BeautifulSoup (MIT) with Python's
built-in `html.parser`, so no network access or external entity expansion is possible.

## 6. Background processing

| Option | Ops | Fit | Licence | Verdict |
|---|---|---|---|---|
| **Postgres queue (`FOR UPDATE SKIP LOCKED`, `LISTEN/NOTIFY`)** | ● nothing new | ● retries, heartbeats, progress (proven) | own code | **Recommended** |
| Procrastinate (Postgres-based library) | ● | ● | MIT | Good alternative if the own queue grows |
| Celery + Redis | ○ two more services | ● | BSD / BSD-3 (Redis licence changed in 2024 — verify) | Not justified |
| Temporal / Kafka | ○ | overkill | MIT / Apache | No |

## 7. LLM integration

| Option | Vendor neutrality | Control over prompts/outputs/logging | Dependency weight | Licence | Verdict |
|---|---|---|---|---|---|
| **Own thin adapter** (OpenAI-compatible + Anthropic) | ● OpenAI-compatible covers vLLM, Ollama, LM Studio, llama.cpp, many hosted APIs and any LiteLLM proxy | ● | ● | own | **Recommended** (proven) |
| LiteLLM SDK in-process | ● | ◐ | ◐ large | MIT core; enterprise features separately licensed | Users can already point the OpenAI-compatible adapter at a LiteLLM proxy |
| LangChain / LlamaIndex | ◐ | ○ abstractions hide prompts; churn | ○ | MIT | Not justified; OpenEPI is not an orchestration framework |
| Pydantic AI / Instructor | ● | ◐ | ◐ | MIT | Reasonable for structured outputs; adapter already does it |

Required properties: JSON-schema-validated outputs with one repair retry;
prompt id + version + text hash on every call; model id, tokens, latency, cost estimate
persisted; budget guard; documents fenced as data; per-install allow-list of providers;
deterministic settings (temperature 0 where supported) with recorded seeds.

Update 2026-12-20 (D-23, ADR 0009): Claude through the official `anthropic` SDK is the default
provider; OpenAI, Gemini and local servers go through the OpenAI-compatible adapter. Current
Claude models reject sampling parameters such as temperature, so determinism there rests on
structured outputs and recorded prompts, not on temperature.

## 8. Relationship representation

| Option | Fit at MVP scale | Ops | Query power | Licence | Verdict |
|---|---|---|---|---|---|
| **Relational edge table + recursive CTEs** | ● thousands–millions of edges | ● | ◐ 1–3 hop queries are easy | PostgreSQL | **Recommended** |
| Apache AGE (graph extension for Postgres) | ● | ◐ extension availability on managed PG | ● Cypher | Apache-2.0 | Revisit if multi-hop analytics become core |
| Neo4j | ● | ○ second database, separate ACLs | ● | GPLv3 Community | **Blocked**: second system + relicensing |
| RDF triple store | ◐ | ○ | ● reasoning | varies | Only if standards interop (e.g. Akoma Ntoso/LegalRuleML export) is demanded |

Typical queries ("what implements this policy", "everything within 2 hops of these
statements", "what references a superseded version") are short traversals that recursive
CTEs handle well. Graph DB adoption would be driven by measured query needs, not by the
domain "being a graph".

## 9. Frontend — **[DECISION D-10]**

> **Approved 2026-12-16 (D-10):** a static React + TypeScript SPA built with Vite, served by
> Caddy, using only the public `/v1` API via the generated TypeScript client.


| Option | Velocity for a minimal review UI | Contributor barrier | Image size / toolchain | Runtime attack surface | Verdict |
|---|---|---|---|---|---|
| **React + TypeScript (Vite) static SPA** | ● | ● widely known | ◐ Node only at build time | ● static files only | **Approved (D-10)** |
| Server-rendered: FastAPI + Jinja + htmx | ● | ● Python only | ● no Node build | ● | Good for very small UIs |
| Next.js + TypeScript | ◐ | ◐ | ◐ | ○ Node server at runtime | Not needed: no SSR requirement |
| No UI (API + Swagger only) | ● | ● | ● | — | Fails the "human review" MVP step |

Reasoning: the UI is a signed-in review and evidence tool, so server rendering and search
indexing do not matter. A static build served by Caddy has no runtime server to secure,
and because it uses only the public API through the generated client, every screen also
exercises the API that agents and other applications use.

## 10. Authentication and authorization

| Option | Fit | Ops | Licence | Verdict |
|---|---|---|---|---|
| **Built-in local accounts (Argon2) + OIDC client (Authlib) + scoped API tokens** | ● | ● | BSD | **Recommended** |
| Bundle Keycloak | ● full IAM | ○ heavy JVM service | Apache-2.0 | Document as an *option* (as an OIDC IdP), don't bundle |
| oauth2-proxy in front | ◐ authn only; authz still needed | ◐ | MIT | Option for operators |
| SAML, SCIM | — | — | — | Post-MVP |

Authorization model: identity → roles (`reader`, `reviewer`, `policy_owner`, `admin`) +
**access groups** attached to sources. Enforced in queries and by Postgres RLS. Agents
authenticate with API tokens bound to a service identity and access groups.

## 11. Deployment

| Option | Simplicity | Fit for self-host | Verdict |
|---|---|---|---|
| **Docker Compose + Caddy** | ● | ● one VM | **Recommended** (proven) |
| Helm/Kubernetes | ○ | ◐ large orgs | When an adopter needs it; community-maintained |
| Single binary / pip install | ● | ◐ dev only | Supported for development |

## 12. Things deliberately not chosen

Microservices; message brokers; separate vector DB; graph DB; agent frameworks;
multi-agent pipelines; LLM gateway; Kubernetes-first; a SPA framework for a minimal UI.
Each can be revisited through an ADR when a measured need appears.
