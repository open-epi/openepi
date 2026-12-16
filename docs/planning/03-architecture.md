# 03 — Architecture proposal

Status: **Draft for maintainer review** · Date: 2026-12-16

Principle: **a modular monolith on Postgres**, one Python codebase deployed as two
processes (API and worker), with strict internal module boundaries that match the future
extension and licensing seams. Nothing here requires Kubernetes, a message broker, a graph
database or a separate vector store.

## 1. System context

```mermaid
flowchart LR
  subgraph Org["Organization boundary"]
    SoR["Systems of record<br/>(SharePoint, Drive, web, file shares)"]
    Users["People<br/>(consumers, policy owners, reviewers)"]
    Apps["Internal apps & AI agents"]
    IdP["Identity provider (OIDC)"]
    OE["OpenEPI<br/>(self-hosted)"]
    Ext3["Other products & workflow tools<br/>(optional)"]
  end
  LLM["Model provider<br/>(local by default; external opt-in)"]
  Verifier["Independent verifier<br/>(auditor, script, other system)"]

  SoR -- "documents (pull / push via connectors)" --> OE
  Users -- "UI / apps" --> OE
  Apps -- "REST / SDK / MCP" --> OE
  IdP -- "identity claims" --> OE
  OE -- "prompts with minimal context" --> LLM
  Verifier -- "verification API + published hashes" --> OE
  Ext3 -- "API + events (out of process)" --> OE
```

## 2. Containers

```mermaid
flowchart TB
  subgraph Host["Single host — docker compose"]
    Proxy["proxy (Caddy)<br/>TLS, size limits"]
    Web["web (minimal UI)<br/>review + evidence"]
    API["api (FastAPI)<br/>REST, OpenAPI, auth"]
    Worker["worker (Python)<br/>parse, extract, embed, analyze"]
    DB[("Postgres 17 + pgvector<br/>data, FTS, vectors, jobs, audit")]
    Files[("Object store<br/>local disk or S3-compatible<br/>content-addressed")]
  end
  ModelSrv["Model server<br/>(LM Studio / vLLM / Ollama / hosted API)"]

  Proxy --> Web
  Proxy --> API
  API --> DB
  API --> Files
  Worker --> DB
  Worker --> Files
  Worker --> ModelSrv
  API -. "synchronous assessment calls" .-> ModelSrv
```

Rationale (details in 04): one database holds everything that must be transactionally
consistent (versions, evidence, reviews, audit, job queue). Files are stored by SHA-256 so
evidence is bound to immutable bytes. The worker is the only component that parses
untrusted files.

## 3. Module architecture (inside the monolith)

```mermaid
flowchart TB
  subgraph Interfaces
    REST["api.rest (v1)"]
    MCPA["mcp adapter (later, separate package)"]
  end
  subgraph Application["Application services"]
    Ingest["ingestion"]
    Extract["extraction"]
    Retrieve["retrieval"]
    Relate["relationships"]
    Assessment["assessment (Q&A, applicability)"]
    Quality["quality (checks, conflicts)"]
    Review["review"]
    Verify["verification"]
  end
  subgraph Core["Domain core (no I/O)"]
    Model["model: entities, origins, outcomes"]
    Evidence["evidence: spans, quote normalization, hashes"]
    Contracts["contracts: response schemas"]
  end
  subgraph Infra["Infrastructure ports"]
    Store["store (Postgres)"]
    Blob["blobs (fs / S3)"]
    LLMPort["llm (adapter, prompts, guard)"]
    Jobs["jobs (Postgres queue)"]
    Audit["audit (append-only)"]
    AuthZ["authz (identity → access groups)"]
    Conn["connectors (upload, url)"]
    Parse["parsers (md, docx, pdf, html)"]
  end

  REST --> Application
  MCPA -. "HTTP via SDK" .-> REST
  Application --> Core
  Application --> Infra
  Infra --> Core
```

Rules enforced by an import-linter check in CI:

- `core` imports nothing from the project except itself, and has no I/O.
- `application` modules talk to each other only through their public service functions.
- Every database read that returns content goes through `authz`-scoped queries (§6).
- Every model call goes through `llm` (budget, logging, injection fencing, schema validation).

## 4. Document ingestion flow

```mermaid
sequenceDiagram
  autonumber
  participant C as Client / connector
  participant A as API
  participant B as Blob store
  participant D as Postgres
  participant W as Worker
  participant M as Model server

  C->>A: POST /v1/sources/{id}/documents (file or URL + metadata)
  A->>A: authn/z, size + type sniffing, filename cleaning
  A->>B: put(sha256) — content-addressed, immutable
  A->>D: document_version (status=received, sha256, retrieved_at, source_url)
  Note over A,D: if sha256 equals current version → no new version (idempotent)
  A->>D: enqueue job parse(version)
  A-->>C: 202 + version id
  W->>D: claim job (FOR UPDATE SKIP LOCKED)
  W->>B: get(sha256)
  W->>W: parse in sandbox → canonical text + provision tree with char offsets
  W->>D: provisions, chunks (FTS), status=parsed
  W->>W: deterministic extraction: defined terms, cross-refs, dates, supersession notes
  W->>M: structured extraction per provision (statements), schema-validated
  W->>W: verify every quote against provision text (code)
  W->>D: statements (origin=ai_extracted, verified flag), relationships (explicit/inferred)
  W->>M: embeddings (optional)
  W->>D: embeddings, status=indexed, audit events
```

Key properties:

- **Idempotent and versioned.** The same bytes never create a second version. A changed file
  creates version *n+1*; the previous version stays queryable and is marked `superseded_by`.
- **Parse once, offsets forever.** Every downstream object points at
  `(document_version_id, char_start, char_end)` in the canonical text, plus the original
  page number where the parser knows it.
- **Quotes verified in code**, not trusted from the model. Unverifiable statements are kept
  but marked `quote_verified=false` and excluded from answers by default.

## 5. Policy intelligence request flow

```mermaid
sequenceDiagram
  autonumber
  participant U as Caller (human app / agent)
  participant A as API
  participant Z as AuthZ
  participant R as Retrieval
  participant G as Relationship expansion
  participant L as LLM port
  participant V as Verifier
  participant D as Postgres

  U->>A: POST /v1/assessments {situation, question, as_of?, scope?}
  A->>Z: resolve identity → allowed access groups
  A->>R: hybrid search over statements + provisions (filtered by groups, as_of version)
  R->>D: FTS + vector + metadata filters
  R-->>A: candidate statements/provisions
  A->>G: expand 1 hop: implements / exception_to / supersedes / references
  G->>D: relationships (only to permitted, effective versions)
  A->>A: assemble context: candidates + IDs; documents fenced as data
  A->>L: structured assessment prompt (schema: outcome, items[], citations by ID, missing_facts[])
  L-->>A: JSON (validated, 1 retry)
  A->>V: check each citation ID exists in context and quote matches span
  V-->>A: drop or flag unsupported items; downgrade outcome if needed
  A->>D: persist assessment + evidence + model_call + audit (origin=ai_interpretation)
  A-->>U: assessment (outcome, items, evidence, uncertainty, versions, verification status)
```

Two design choices worth highlighting:

1. **The model cites by ID, not by free text.** It may only cite statement/provision IDs that
   were in its context. Code resolves IDs to spans and quotes. A citation to an ID not in
   context is a hard failure. This removes the main way RAG fabricates citations.
2. **Outcome downgrading is deterministic.** If, after verification, a required citation is
   missing, or two included statements are linked by a `conflicts_with` relationship, code
   downgrades the outcome (e.g. `supported` → `human_review_required`). The model cannot
   upgrade an outcome.

## 6. Evidence verification flow

```mermaid
flowchart LR
  F["Finding / assessment item"] --> E["Evidence record<br/>(version_id, span, quote, sha256)"]
  E --> Q{"Quote equals normalized<br/>text at span?"}
  Q -- no --> X["status: quote_mismatch"]
  Q -- yes --> H{"Blob sha256 equals<br/>version sha256?"}
  H -- no --> Y["status: source_altered"]
  H -- yes --> C{"Version still current<br/>as of request date?"}
  C -- no --> Z["status: verified_superseded"]
  C -- yes --> N{"Entailment check<br/>(optional, independent model)"}
  N -- not entailed --> W["status: not_entailed (flag)"]
  N -- entailed / skipped --> OK["status: verified"]
```

`GET /v1/evidence/{id}/verify` runs levels 1–3 in code and returns the source bytes'
location. `openepi-verify` (Apache-2.0 CLI in the SDK repo) does the same **offline** given an
exported assessment bundle and the original files, so a verifier does not have to trust the
OpenEPI server at all.

## 7. Security boundaries

```mermaid
flowchart TB
  subgraph Internet
    Ext["External callers"]
  end
  subgraph DMZ["Edge"]
    P["Caddy: TLS, rate & size limits"]
  end
  subgraph App["Application trust zone"]
    API["API: authn (OIDC/local), authz, validation"]
    WEB["Web UI"]
  end
  subgraph Untrusted["Untrusted-content zone"]
    WK["Worker: parsers run with<br/>no network except model server,<br/>read-only FS, resource limits"]
  end
  subgraph Data["Data zone"]
    PG[("Postgres<br/>row-level security on org + access group")]
    FS[("Blob store")]
  end
  subgraph Third["Third-party zone"]
    LLM["Model provider"]
  end
  Ext --> P --> API
  P --> WEB --> API
  API --> PG
  API --> FS
  WK --> PG
  WK --> FS
  WK -- "allow-listed egress only" --> LLM
  API -- "assessment calls (allow-listed)" --> LLM
```

Trust boundaries crossed by data: (1) internet → API; (2) uploaded/fetched document →
parser; (3) document content → model prompt; (4) model output → stored record; (5) stored
record → response to an identity. Each has a control in 07.

## 8. Extension architecture

Extension mechanisms, chosen so that independently licensed code does **not**
need to be linked into the AGPL process (licensing rationale in 06):

| Mechanism | Direction | Use | Licensing posture |
|---|---|---|---|
| **REST API + OpenAPI** | inbound | apps, agents, other products, external connectors pushing content | Clean separation (separate programs communicating over HTTP); still confirm with counsel |
| **Event outbox + webhooks** | outbound | `document_version.created`, `statement.extracted`, `finding.created`, `review.recorded` → assurance tools, SIEM, workflow engines | Same |
| **Connector protocol** | inbound | external connector processes (SharePoint, Drive) pull from a repository and push to the ingestion API with `external_ref`, ACL hints and version metadata | Connectors import only the Apache-2.0 SDK, never core |
| **In-process provider interfaces** | internal | `LLMProvider`, `Parser`, `BlobStore`, `IdentityProvider` | Implementations inside AGPL core only; third-party in-process plugins are a legal question (06 §4) |

No in-process plugin loader is built in the MVP. Integrations run beside OpenEPI, not
inside it.

## 9. Deployment architecture

```mermaid
flowchart LR
  subgraph Dev["Developer / evaluator laptop"]
    DC["docker compose up<br/>+ local model (LM Studio/Ollama)"]
  end
  subgraph SelfHost["Organization self-host (MVP target)"]
    VM["Single VM: compose stack<br/>backup/restore scripts<br/>OIDC to org IdP"]
  end
  subgraph Later["Post-MVP"]
    K8S["Helm chart (community-driven)"]
    MS["Hosted: one stack per organization,<br/>in the region the organization chooses"]
  end
  DC --> VM --> K8S
  VM --> MS
```

MVP supports only the first two. A Helm chart is added when a real adopter needs it.
Hosting one isolated stack per organization keeps tenant isolation simple.
