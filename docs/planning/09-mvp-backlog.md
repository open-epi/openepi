# 09 — MVP backlog

Status: **Draft for maintainer review** · Date: 2026-12-16

Priority: **P0** = required for the first milestone (M1) · **P1** = required for MVP ·
**P2** = MVP if time allows · **P3** = post-MVP.
Effort (relative, one experienced developer): **S** ≤ 1 day · **M** 2–3 days · **L** ~1 week
· **XL** 2+ weeks. "Pattern" = a well-established implementation pattern for this kind of system.

Non-engineering prerequisites (they gate items below):
**G1** D-19 original-implementation rule agreed · **G2** D-08 name cleared or placeholder
agreed · **G3** contributor agreement in place (gates external contributions, not
development) · **G4** corpus redistribution approach confirmed (gates *publishing* the
fetch manifest).

## Definition of Done (every item)

- Code typed (mypy/pyright clean for touched modules), formatted, linted.
- Unit tests; integration tests for DB/API paths; access-control test added for any new
  read endpoint.
- OpenAPI updated and contract tests pass for API changes.
- Audit events emitted for state changes; origins correct.
- Docs updated (README/operations/API/ADR as relevant); CHANGELOG entry.
- Licence check and secret scan pass; new significant dependency has an ADR.
- No placeholder presented as a feature; unimplemented paths return explicit errors.
- Evaluation fast suite passes; for model-affecting changes, a full-suite report is attached.

---

## E0 — Engineering foundation (P0)

| ID | Story / task | Acceptance criteria | Effort | Deps |
|---|---|---|---|---|
| E0.1 | Initialize `openepi` repo (private) with layout from 06 §9, AGPL LICENSE placeholder pending legal, REUSE config | `reuse lint` passes; README states pre-release & no contributions | S | G2 |
| E0.2 | Python project, FastAPI skeleton, config via env, health endpoint | `docker compose up` → `/v1/health` 200 | M (pattern) | |
| E0.3 | Postgres + pgvector, SQL migration runner with advisory lock | Fresh DB migrates; re-run idempotent | M (pattern) | |
| E0.4 | Job queue + worker process | Job retried with backoff; stale heartbeat requeued (tests) | M (pattern) | |
| E0.5 | Append-only audit with origin/actor CHECKs | UPDATE/DELETE refused (S7 test) | M (pattern) | |
| E0.6 | CI: lint, types, tests with Postgres service, licence allow-list, gitleaks, import-linter | Red on violation of each | M | |
| E0.7 | ADRs 0001–0008 (see `docs/adr/`) accepted or revised | Maintainer approved | S | decisions |

## E1 — Sources, ingestion and versions (P0)

| ID | Story | Acceptance criteria | Effort | Deps |
|---|---|---|---|---|
| E1.1 | As an admin, I register a source with access groups | Source CRUD API; audit events | S | E0 |
| E1.2 | As an admin, I upload a document to a source | Type sniffing, size limits, SHA-256 store; same bytes → no new version | L (pattern) | E1.1 |
| E1.3 | As an admin, I register a URL document; system fetches with SSRF protection | S5 tests pass; `retrieved_at`, `source_url` stored | M | E1.1 |
| E1.4 | Parsing to canonical text + provision tree with offsets (MD, DOCX, PDF, **HTML**) | Section fidelity ≥ 95% on labelled sample; quote round-trip 100% | XL (pattern for MD/DOCX/PDF; HTML new) | E1.2 |
| E1.5 | New bytes for an existing document create version n+1; previous marked superseded; effective dates editable by admin | Version history API; immutability trigger test | M | E1.4 |
| E1.6 | Dataset manifest + `fetch-datasets` script with hash verification | Mismatched hash → clear report, ingest as new version only with flag | M | E1.3, G4 |
| E1.7 | Ingestion status API | Per-version status and errors visible | S | E1.4 |

## E2 — Evidence and verification (P0)

| ID | Story | Acceptance criteria | Effort | Deps |
|---|---|---|---|---|
| E2.1 | Evidence records (span + quote + hashes) and quote normalization | Unit tests for normalization edge cases | M (pattern) | E1.4 |
| E2.2 | `GET /v1/evidence/{id}` returns span, context window, document/version metadata | Access-controlled; 404 for invisible | S | E2.1 |
| E2.3 | `GET /v1/evidence/{id}/verify` levels 1–3 | Tampered blob → `source_altered`; wrong span → `quote_mismatch` | M | E2.1 |
| E2.4 | Assessment export bundle (JSON + hashes) | Bundle validates against schema | S | E5 |
| E2.5 | `openepi-verify` offline CLI (Apache repo) | Verifies bundle against original files without server | M | E2.4 |

## E3 — Retrieval (P0/P1)

| ID | Story | Acceptance criteria | Effort | Deps |
|---|---|---|---|---|
| E3.1 | Keyword search over provisions (FTS), version-aware (`as_of`) | Superseded excluded by default (test) | M (pattern) | E1.4 |
| E3.2 | Access-group filtering + RLS on all content tables | S1 suite passes with app filter disabled | M | E0.3 |
| E3.3 | Embeddings via adapter; hybrid RRF | Works with embeddings off (keyword only) | M (pattern) | E3.1 |
| E3.4 (P1) | Search over statements as well as provisions | Statement hits link back to provision/evidence | S | E4 |

## E4 — Extraction (P1)

| ID | Story | Acceptance criteria | Effort | Deps |
|---|---|---|---|---|
| E4.1 | LLM adapter (OpenAI-compatible + Anthropic), schema validation, prompt registry, model_call log, budget guard, injection fencing | Adapter tests pass; provider switch by config only | M (pattern) | E0 |
| E4.2 | Deterministic extraction: defined terms, explicit cross-references, supersession notices, dates | Precision ≥ 95% on labelled set | M | E1.4 |
| E4.3 | Statement extraction per provision (kinds, subject/action/object, conditions, facets) | Bars in 08 §3.2 on 5 labelled docs | L | E4.1 |
| E4.4 | Quote verification for statements; unverifiable kept but excluded | Rate reported per run | S | E2.1 |
| E4.5 | Statement matching across versions (`same_as_previous`, `changed_from`) | Unchanged provisions map 1:1 in test fixture | M | E1.5, E4.3 |
| E4.6 | Injection heuristics at ingestion; flags on provisions | All SYN-ADV injections flagged | M (pattern) | E1.4 |

## E5 — Assessment API: questions and situations (P1) — the core value

| ID | Story | Acceptance criteria | Effort | Deps |
|---|---|---|---|---|
| E5.1 | As an agent developer, I POST a situation/question and receive the 05 §10 contract | JSON Schema validated; OpenAPI documented | M | E3, E4 |
| E5.2 | Candidate selection + 1-hop relationship expansion | Cross-reference benchmark recall reported | M | E6.1 |
| E5.3 | Cite-by-ID; code resolves IDs to evidence; forged IDs rejected | S3 test | M | E2 |
| E5.4 | Deterministic outcome computation and downgrading | Table-driven tests for every rule in 05 §10 | M | E5.1 |
| E5.5 | Missing-information and human-review-required lists | Present on `conditional` cases | S | E5.1 |
| E5.6 | Persist assessments, findings, provenance; corpus snapshot | Re-run with same inputs reproduces candidate set | M | E5.1 |
| E5.7 | Authority notice and no "approve/allow/compliant" vocabulary | Contract test | S | E5.1 |

## E6 — Relationships (P1)

| ID | Story | Acceptance criteria | Effort | Deps |
|---|---|---|---|---|
| E6.1 | Relationship store + API (from/to/type/origin/evidence), recursive traversal | 2-hop query < 200 ms on MVP corpus | M | E0.3 |
| E6.2 | `references` + `supersedes` from deterministic extraction; unresolved targets kept | Broken refs visible | S | E4.2 |
| E6.3 | `implements`, `exception_to`, `assigns_responsibility` via LLM with evidence; `ai_inferred` | Precision reported separately | L | E4.3 |
| E6.4 | Manual relationship creation by policy owner (`human_authored`) | Audit + review state | S | E6.1 |

## E7 — Quality and conflicts (P1/P2)

| ID | Story | Acceptance criteria | Effort | Deps |
|---|---|---|---|---|
| E7.1 (P1) | Deterministic checks: broken references, references to superseded docs, undefined defined terms, undefined roles | 08 §3.4 bars | M | E4.2, E6.2 |
| E7.2 (P2) | Potential-conflict candidates: same subject/action, opposite modality, both effective → LLM judgement | Shown as *potential*; precision ≥ 70% | L | E4.3 |
| E7.3 (P3) | LLM ambiguity / missing-requirement analysis | — | XL | post-MVP |

## E8 — Human review (P1)

| ID | Story | Acceptance criteria | Effort | Deps |
|---|---|---|---|---|
| E8.1 | Review API: confirm / reject / amend / needs_policy_owner / comment on statements, relationships, findings | Append-only; original untouched; review_state derived | M | E0.5 |
| E8.2 | Decision authority flag limited to policy-owner role per source | Unauthorized attempt refused + audited | S | E8.1 |
| E8.3 | Review history and "who reviewed what" query | API returns full chain | S | E8.1 |

## E9 — Identity and access (P1)

| ID | Story | Acceptance criteria | Effort | Deps |
|---|---|---|---|---|
| E9.1 | Local accounts (Argon2id), roles, access groups | Lockout/rate limit tests | M (pattern) | E0 |
| E9.2 | OIDC sign-in with group-claim → access-group mapping | Works with Keycloak in test compose profile | M | E9.1 |
| E9.3 | Scoped API tokens for agents/services | Hashed at rest; expiry; revocation | M | E9.1 |

## E10 — Minimal UI (P1)

| ID | Story | Acceptance criteria | Effort | Deps |
|---|---|---|---|---|
| E10.1 | Sources & documents list with versions and status | Access-filtered | M | E1, D-10 |
| E10.2 | Evidence viewer: document text with highlighted span, version banner (current/superseded), verify button | Opens from any citation | M | E2 |
| E10.3 | Assessment page: ask/describe, see structured result with origins and authority labels | All six outcomes render distinctly | M | E5 |
| E10.4 | Review queue: unreviewed findings/statements, act with comment | E8 actions available | M | E8 |

## E11 — Evaluation (P0 → P1)

| ID | Story | Acceptance criteria | Effort | Deps |
|---|---|---|---|---|
| E11.1 (P0) | Harness skeleton, case schema, deterministic scorers | Runs in CI fast suite | M (pattern) | E0 |
| E11.2 (P0) | First 30 labelled cases written **before** extraction tuning | Reviewed by a second person | L | corpus |
| E11.3 (P1) | RAG baseline | Same model/corpus; report side by side | M | E3 |
| E11.4 (P1) | Full 60–100 cases incl. all difficulty tags; SYN-MUNI & SYN-ADV fixtures | Coverage table in report | XL | |
| E11.5 (P1) | Judge calibration vs human labels | Agreement reported | M | E11.2 |

## E12 — Developer experience and release prep (P1)

| ID | Story | Acceptance criteria | Effort | Deps |
|---|---|---|---|---|
| E12.1 | Quick-start: one command to a working demo with a local model | Clean-machine test ≤ 30 min by a non-author | M | all |
| E12.2 | Python client in `openepi-sdk`, generated + hand-polished | Typed; examples | M | E5 |
| E12.3 | API docs (OpenAPI rendered), architecture, operations, security docs | Reviewed | M | |
| E12.4 | SBOM, THIRD_PARTY_NOTICES, dependency inventory incl. model weights | Generated in CI | S | E0.6 |
| E12.5 | Backup/restore scripts | Restore test passes | M (pattern) | |
| E12.6 (P2) | MCP adapter (Apache) over the Python client: `search_policies`, `assess_situation`, `get_evidence`, `verify_evidence` | Works with ≥ 2 MCP clients | M | E12.2 |

## Top backlog risks

| Risk | Impact | Mitigation |
|---|---|---|
| Statement extraction quality on local models is too low | Self-hosting story weakens | Evaluate early (M2); allow per-install hosted model; keep deterministic paths strong |
| Labelling effort underestimated (E11.2/E11.4) | No credible "beyond RAG" evidence | Start labelling in M1; recruit 1 external practitioner |
| HTML parsing of TBS pages is brittle | Corpus ingestion fails | Target main-content selectors; keep raw HTML version hashed; fallback to PDF where offered |
| Limited maintainer capacity | Slippage | Strict MVP cuts (01 §2) |
| Scope creep toward intake, enforcement or workflow features | Boundary erosion | 02 §6 rule of thumb in CONTRIBUTING and PR template |
