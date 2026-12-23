# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project will use
[Semantic Versioning](https://semver.org/) from its first release.

## [Unreleased]

### Added

- Review queue (M3, E10.4): `GET /v1/review-queue` lists statements, inferred links and
  findings still waiting for a person (not reviewed, or sent to a policy owner), limited to
  what the caller can see; the web app's Review page shows them with their quotes in place and
  review buttons.
- Web app, more screens (M3, E10.1, E10.2, part of E10.4): browse sources, documents and
  versions; read a version's text by provision, with suspected instructions to AI flagged and a
  quote highlighted in place; an evidence page that re-checks a quote on request; and reviewing
  findings (confirm, reject, send to a policy owner, comment) from the assessment page.
- Web app, first screens (M3, E10.3): sign-in and sign-out, asking a question and the
  assessment page (outcome, authority notice, missing information, conflicts, findings with
  verified quotes and their review state). React and TypeScript built with Vite, typed from the
  API's own schema (`openepi openapi`), served as static files by Caddy with a strict content
  security policy; no Node.js runs in production. CI checks types, tests, the build, shipped
  licences, known vulnerabilities and that the API types are current.
- Planning documents, decision log and initial architecture decision records.
- Project governance files: licence, contributing guide, code of conduct, security policy.
- Engineering foundation (M1, part 1): Python package with configuration, ordered SQL
  migrations with checksums and an advisory lock, organizations, principals and access
  groups, an append-only audit log whose origin labels are tied to the kind of actor by the
  database, a Postgres job queue with retries, backoff and stale-job recovery, a worker,
  the `/v1/health` endpoint with security headers, Docker Compose with Caddy, and CI
  (lint, types, module boundaries, licence allow-list, vulnerability audit, tests, REUSE,
  secret scan, image build).
- Document ingestion (M1, part 2):
  - API tokens (only their SHA-256 is stored), roles, and the `/v1/me` endpoint.
  - Operator commands: `openepi bootstrap`, `group add`, `principal add`, `token create`,
    `token revoke`, all recorded in the audit log.
  - Sources with access groups. Documents, versions, provisions and text are visible only to
    members of a source's access groups (and administrators); anything else returns 404.
  - Upload of PDF, Word (.docx), HTML, Markdown and plain text. The type is decided from the
    content; Word files are checked for unsafe paths, encryption and decompression bombs;
    there is a size limit.
  - Content-addressed file storage. The same bytes never create a second version; new bytes
    for a document become the next version and supersede the previous one.
  - The database refuses changes to a version's bytes, metadata and canonical text, and to
    provisions, and refuses deletes.
  - A `document.parse` job that produces canonical text and a provision tree with character
    offsets, page numbers (PDF) and the document's own numbering. Documents that cannot be
    parsed, such as scanned PDFs without a text layer, are marked failed with a reason.
- Fetching documents from URLs (M1, part 3):
  - A fetcher built on the standard library that refuses non-public addresses (checked on
    every redirect and pinned against DNS rebinding), credentials in URLs, ports other than
    80 and 443, HTTPS-to-HTTP downgrades, compressed responses, oversized and slow
    responses. Operators can allow specific networks and ports for intranet sites.
  - `POST /v1/sources/{id}/documents/from-url` and `POST /v1/documents/{id}/refetch` queue a
    `document.fetch` job; changed bytes become a new version. `GET /v1/jobs/{id}` shows a
    job to the principal that queued it and to administrators.
  - Dataset manifests in YAML (safe loader, strict schema) and `openepi dataset fetch`,
    with SHA-256 pinning, change detection, `--accept-changed` and `--pin`.
- Evidence and verification (M1, part 4):
  - Evidence records: a version, an exact character span, the quote found there, the
    innermost provision, and the hashes of the source file, the canonical text and the
    normalized quote. The database checks on insert that the quote is the text at the span
    and that the hashes are the version's, and refuses updates and deletes.
  - `POST /v1/evidence` cites by span or by quote (typography-insensitive, must be unique
    in the searched range, optionally within one provision); the same span always returns
    the same record. `GET /v1/evidence/{id}` adds surrounding context.
    `GET /v1/document-versions/{id}/evidence` lists a version's evidence.
  - `GET /v1/evidence/{id}/verify[?as_of=]`: quote integrity, text and source-file
    integrity, and whether the version was in effect. Results: `verified`,
    `quote_mismatch`, `text_altered`, `source_altered`, `source_missing`, `not_in_effect`,
    `effective_unknown`.
- Search and row-level security (M1, part 5a):
  - `GET /v1/search`: Postgres full-text keyword search over each provision's own text
    (heading and body up to its first subsection), with stemming, phrase, OR and exclusion
    syntax, highlighted snippets, and filters by source and document. Only current versions
    by default; `as_of` and `include_superseded` widen it.
  - Row-level security on sources, documents, versions, provisions, the search index and
    evidence. The API switches to the `openepi_app` role, which owns nothing and cannot
    bypass the policies, and sets the caller's organization, admin flag and access groups
    per transaction. Without that context the role sees nothing.
- Semantic search (M1, part 5b):
  - Default embedding model recorded as decision D-22: Qwen3-Embedding-0.6B, 1024
    dimensions, served locally through any OpenAI-compatible API.
  - Embeddings adapter (standard library only), off unless `OPENEPI_EMBEDDINGS_URL` is set.
  - `provision_embedding` (pgvector, HNSW cosine index, per model, row-level security) and a
    `document.embed` job queued after parsing; `openepi embed backfill` for existing content.
  - `GET /v1/search?mode=auto|keyword|semantic|hybrid`: hybrid fuses keyword and semantic
    rankings by reciprocal rank; each hit says what matched it. If the embedding server is
    down, hybrid falls back to keyword and semantic answers 503.
  - Optional `models` profile in Docker Compose with a local Ollama server.
- Model choice (D-23): text generation through Claude by default (`claude-opus-5-5`, official
  `anthropic` SDK, adaptive thinking, structured outputs, refusal handling with Anthropic's
  server-side fallback), or OpenAI, Google Gemini, or any OpenAI-compatible local server,
  chosen with `OPENEPI_LLM_PROVIDER`. `openepi llm show` and `openepi llm check`. Hosted
  embedding models can be asked for 1024-dimension vectors
  (`OPENEPI_EMBEDDINGS_SEND_DIMENSIONS`). No product feature calls the model yet.
- Cross-references (M1, part 6): explicit references and supersession notices are found in
  each parsed version by documented rules (extractor `xref-1`) and stored with their exact
  location. They are resolved on read against what the reader may see, as of a date:
  `GET /v1/document-versions/{id}/references`, `GET /v1/documents/{id}/referenced-by`, and
  `GET /v1/quality/references`, which lists broken, ambiguous and superseded references.
  `openepi references backfill` scans versions parsed earlier. Row-level security covers
  the new tables.
- First benchmark (M1, part 7): SYN-MUNI, ten synthetic versions of nine policies of a
  fictional town (CC-BY-4.0), hand-labelled outlines and cross-references, and 31 labelled
  cases. `python -m openepi.evaluation` runs the fast suite in a rolled-back transaction as
  the API's database role, scores parse success, section fidelity, idempotency, quote
  round-trip, retrieval recall, version correctness, access leaks, cross-reference
  precision and status accuracy, and quality-list precision and recall against the planning
  bars, and writes JSON and Markdown reports. CI runs it on every pull request.
- `PATCH /v1/document-versions/{id}` (policy owners and administrators): set a version's
  label, effective dates or status. Making a version current supersedes the document's other
  current version; every change is audited with before and after values (backlog E1.5).
- Defined terms and dates (backlog E4.2): when a version is parsed, OpenEPI records terms
  defined in its text ("X" means ..., (the "X"), and entries in a Definitions section) and
  dated statements (effective, approved and review dates), each with its location, using
  documented rules and no model. `GET /v1/document-versions/{id}/defined-terms` and
  `GET /v1/document-versions/{id}/dates` list them. `openepi extract backfill` scans versions
  parsed earlier (`openepi references backfill` remains as an alias). The synthetic
  benchmark labels terms and dates and scores their precision, recall and effective-date
  accuracy.
- Model platforms and AI gateways (D-24, ADR 0010): Claude on Amazon Bedrock
  (`OPENEPI_LLM_PROVIDER=bedrock`) and on Microsoft Foundry (`foundry`); other models on those
  platforms through `bedrock_openai` and `foundry_openai`; AI gateways such as LiteLLM, Kong
  and Portkey through a base URL and `OPENEPI_LLM_EXTRA_HEADERS` /
  `OPENEPI_EMBEDDINGS_EXTRA_HEADERS`. An optional `aws` extra (boto3) enables AWS SigV4 for
  Bedrock; the Docker image takes it with `OPENEPI_EXTRAS=aws`. `openepi llm show` lists header
  names, never values.
- Optional Open Policy Agent (D-25, ADR 0011): with `OPENEPI_OPA_URL` set, every
  authenticated API request also asks OPA, which can refuse it or narrow the caller's roles and
  access groups (row-level security follows), never widen them. It fails closed (503) if OPA is
  unavailable. Includes an example policy in `deploy/opa` with OPA tests, and a Docker Compose
  `opa` profile.
- Defined-term quality check (backlog E7.1): `GET /v1/quality/terms` lists capitalised
  defined terms a version uses ("the Employee") but neither defines nor gets from a document it
  cites, with where they are defined. The benchmark labels these findings (cases T01 and T02),
  and they count toward its quality precision and recall bars.
- Prompt-injection flags (backlog E4.6, threat model 07 §5): when a version is parsed, rules
  (extractor `inj-1`) flag text that addresses an AI system, asks it to ignore instructions,
  imitates chat-role markers, asks for a system prompt, or hides characters. Provisions and
  search hits carry `injection_suspected`; `GET /v1/document-versions/{id}/injection-flags` and
  `GET /v1/quality/injection` list the flags. New SYN-ADV benchmark suite (20 seeded injections
  in Markdown, HTML, text, tables, footnotes, hidden HTML and invisible characters, plus a clean
  AI-use guideline) with bars for injection recall (100%), precision and false positives; SYN-MUNI
  now also requires zero flags. Suites can name the bars they are judged by.
- Model guardrails (backlog E4.1, ADR 0012): every model call goes through one entry point that
  checks each source's `model_use` rule (`any`, `self_hosted`, `none`), enforces optional monthly
  token and spending budgets, uses registered and hashed prompts, fences document text in
  randomly tagged data blocks, checks answers against the prompt's schema with one repair, and
  logs each attempt in an append-only `model_call` table without any text. New settings
  `OPENEPI_LLM_SELF_HOSTED`, `OPENEPI_SOURCE_MODEL_USE_DEFAULT`, budgets and prices; new
  endpoints `PATCH /v1/sources/{id}`, `GET /v1/model-calls` and `GET /v1/model-usage`.
- Statement extraction (backlog E4.3, E4.4): `POST /v1/document-versions/{id}/statements` queues
  extraction of typed statements (obligation, prohibition, permission, exception,
  responsibility, approval requirement, definition, procedure step, condition) with subject,
  action, object, conditions and facets, through the model guardrails. Code verifies each quote
  inside its own provision; unverified statements are kept but hidden by default.
  `GET /v1/document-versions/{id}/statements` returns the latest run with its counts.
  `OPENEPI_STATEMENTS_ON_PARSE` extracts after every parse.
- Statement benchmark labels (08 §3.2): 31 hand-written statements in five SYN-MUNI documents,
  checked against their text on every run. `python -m openepi.evaluation --with-model` extracts
  with the configured model and scores statement recall, kind accuracy and quote verification,
  and lists unmatched statements for human precision review.
- Version changes (backlog E4.5): `GET /v1/document-versions/{id}/changes` compares a version
  with the previous version of its document. Provisions and statements are `same_as_previous`,
  `changed_from` or added, and leftovers are listed as removed, by a deterministic rule
  (`match-1`). Statement links are stored with each extraction run.
- Assessment outcomes (backlog E5.4, E5.7): `openepi.core.assessment.decide` computes an
  assessment's outcome from verified items by a fixed precedence table (05 §10); unverified
  items are removed and send the assessment to human review. No outcome is named after
  approval or compliance, and every assessment carries the authority notice.
- Assessments (backlog E5.1, E5.2, E5.3, E5.5, E5.6): `POST /v1/assessments` queues a question
  (with an optional situation and date); `GET /v1/assessments/{id}` returns the result. Candidates
  come from keyword search over what the asker may see, plus one hop along resolved
  cross-references. The model cites candidates by ref through the guardrails (prompt
  `assess.situation@1`); code rejects unknown refs, verifies each quote in its provision and
  computes the outcome. Assessments, results and findings are stored once and readable only by
  the asker and administrators (row-level security on the new `openepi.principal_id` setting).
- Assessment benchmark cases (08 §3.3): 17 hand-written `assess` cases over SYN-MUNI with
  expected outcome, provisions to cite (key words checked against the text), items never to cite
  and facts to ask for. Every run measures candidate recall; `--with-model` runs the assessments
  and scores requirement recall, outcome accuracy, abstention, version correctness and
  missing-facts recall, counting citations of hidden provisions as access leaks.
- Assessment candidates by meaning: when an embedding server is configured, assessments also
  find candidate provisions by semantic search (hybrid with keyword), and fall back to keyword
  if the server is unavailable. The result's corpus snapshot records the retrieval and the
  embedding model. The benchmark embeds its corpus when an embedding server is configured.
- Human review (backlog E8.1 to E8.3): `POST /v1/reviews` records a verdict (confirmed,
  rejected, amended, needs policy owner) or a comment on a statement or an assessment finding;
  `GET /v1/reviews/{kind}/{id}` returns its history and current state; `GET /v1/reviews` lists
  one person's reviews. Reviews are append-only (the database refuses changes and deletions)
  and readable by whoever can see the record. Decision authority is limited to policy owners,
  on statements; refused attempts are audited. Statements and findings show their review state.
- Plain RAG baseline (backlog E11.3): `python -m openepi.evaluation --with-model --baseline`
  answers every assessment case a second time with the same model, corpus and search but none
  of OpenEPI's verification, scores it by the same rules and reports both side by side.
- Local sign-in accounts (backlog E9.1): `POST /v1/auth/sign-in` exchanges a person's password
  for a token that expires (`OPENEPI_SESSION_HOURS`, default 12); `POST /v1/auth/sign-out` and
  `POST /v1/auth/password`. Passwords are stored only as Argon2id hashes (new dependency:
  argon2-cffi, MIT) and set by operators with `openepi principal password`, which never takes the
  password as an argument. Five wrong passwords lock the account for 15 minutes
  (`openepi principal unlock`). Every refusal gets the same answer and is audited with its reason.

- Scoped API tokens (backlog E9.3): a token can be limited to some of its principal's roles and
  access groups; limits only narrow and are applied at every request. `POST /v1/tokens` makes a
  token for a script or an agent (it always expires, at most `OPENEPI_TOKEN_MAX_DAYS`, and may not
  outlive the token that made it), `GET /v1/tokens` lists yours and `DELETE /v1/tokens/{id}`
  revokes one. Operators get `--role`, `--group` and `--expires-days` on `openepi token create`,
  and `openepi token list`. All of it is audited.
- Inferred relationships (backlog E6.3): `POST /v1/document-versions/{id}/relationships` has a
  model propose `implements`, `exception_to` and `assigns_responsibility` links from each
  provision to related provisions the requester can see (those it references, then search hits).
  Code keeps only links whose quotes from both provisions are found. Links are `ai_inferred`,
  reviewable, and shown only to someone who can see both ends (`GET /v1/document-versions/{id}/
  relationships`, `GET /v1/relationships/{id}`). The benchmark gains `relate` cases with
  candidate recall, and precision and recall of inferred links, reported but not judged.

### Fixed

- The plain RAG baseline's requirement recall counted citations whose quote was not in the cited
  excerpt. Only real citations count now, as for OpenEPI. This also made a benchmark test depend
  on how search ordered equally ranked provisions.
- An assessment job run again after its result was stored failed on the duplicate result; it is
  now skipped.
- A superseded version with no recorded end date was treated as in effect on every later
  date. It now ends the day before the next version of its document takes effect (search,
  cross-reference resolution and evidence verification). Found by benchmark case S23.
