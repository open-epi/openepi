# 07 — Security and threat model

Status: **Draft for maintainer review** · Date: 2026-12-16 · Method: asset/boundary analysis
with STRIDE per boundary, plus LLM-specific threats (OWASP Top 10 for LLM Applications
categories used as a checklist).

## 1. Sensitive assets

| Asset | Why it matters | Sensitivity |
|---|---|---|
| Ingested documents and canonical text | May contain confidential policies, internal controls, security procedures, names | High |
| Extracted statements, relationships, findings | Derived from the above; may reveal the same content | High |
| Assessment inputs (situations, questions) | May describe confidential plans, people, incidents | High |
| Reviews and human decisions | Accountability record; tampering undermines trust | High (integrity) |
| Audit log | Evidence of who saw/did what | High (integrity) |
| Evidence hashes and versions | Basis of verification | High (integrity) |
| Credentials: model API keys, OIDC secrets, DB password, API tokens | Account takeover, cost abuse, data exfiltration | Critical |
| Model call metadata | Usage patterns; cost | Medium |
| Source code and release artefacts | Supply-chain integrity | High (integrity) |

## 2. Threat actors

| Actor | Capability | Motivation |
|---|---|---|
| Unauthenticated internet attacker | Network access to exposed instance | Data theft, ransomware, cryptomining |
| Authenticated low-privilege user | Valid account, limited access groups | Read restricted policies; tamper with reviews |
| Malicious or compromised document author | Controls content of an ingested document or web page | Prompt injection, parser exploits, misleading guidance |
| Malicious AI agent / compromised integration | Valid API token | Bulk exfiltration, enumeration, cost abuse |
| Model provider (or its breach) | Receives prompt content | Data exposure, retention, training on data |
| Malicious dependency / maintainer | Code execution in build or runtime | Supply-chain compromise |
| Insider with operator access | Host/DB access | Tampering with audit, data theft |
| Malicious contributor (post-launch) | PRs | Backdoors, licence contamination |

## 3. Trust boundaries (see 03 §7)

| # | Boundary | Primary threats (STRIDE) |
|---|---|---|
| B1 | Internet → proxy → API | Spoofing (auth), DoS, injection, tampering |
| B2 | Document bytes → parser (worker) | Elevation (parser RCE), DoS (zip bombs, huge PDFs), SSRF via URL fetch |
| B3 | Document content → model prompt | Prompt injection, instruction smuggling, data exfiltration via output |
| B4 | Model output → stored records / responses | Tampering (fabricated citations, poisoned records), XSS in UI |
| B5 | Stored records → response to identity | Information disclosure across access groups |
| B6 | OpenEPI → model provider | Disclosure, retention, residency |
| B7 | OpenEPI → webhooks/outbound | SSRF, leakage to wrong endpoint |
| B8 | Source repo → build → image | Supply-chain tampering |

## 4. Document ingestion risks and mitigations

| Risk | Mitigation |
|---|---|
| Malformed files exploiting parsers | Parse only in the worker container: non-root, read-only root FS, no network except model server, CPU/memory/time limits per job, seccomp default profile |
| Zip bombs (DOCX), decompression bombs, giant PDFs | Size limits at proxy + API; DOCX ZIP checks (entries, ratio, paths, encryption); page/char limits per document |
| Type confusion | Content sniffing, allow-list of media types, reject on mismatch |
| URL fetch SSRF | Allow-list of hosts per source; block private/link-local/metadata IP ranges after DNS resolution; no redirects to other hosts; size and time limits |
| Malware stored and later downloaded by users | Originals downloadable only by users with source access; `Content-Disposition: attachment`; optional ClamAV hook (post-MVP) |
| Hidden text (white text, tiny fonts, metadata) carrying injections | Flag text with zero-size/invisible styling where the parser can see it; injection heuristics run on canonical text (§5) |

## 5. Prompt-injection risks and mitigations

OpenEPI is unusually exposed: **its whole job is to feed untrusted document text to a
model**, and its outputs may drive AI agents downstream (indirect injection propagates).

Layered mitigations (no single one is sufficient):

1. **Data fencing** — document text is placed in randomly-tagged data blocks; the system
   prompt declares them data.
2. **Constrained outputs** — JSON schema validated in code; the model can only cite IDs
   present in its context; free-text fields are length-limited.
3. **Code-side authority** — outcomes are computed/downgraded by code (05 §10); the model
   cannot grant access, change configuration, call tools or trigger actions. **OpenEPI
   gives the model no tools** in the MVP.
4. **Detection** — heuristic + optional classifier flags instruction-like text in documents
   at ingestion; flagged provisions are marked and surfaced in responses
   (`injection_suspected: true`) so downstream agents can treat them with caution.
5. **Output encoding** — all model output is treated as untrusted text in the UI (escaped,
   no Markdown-to-HTML without sanitization).
6. **Downstream guidance** — the API contract tells consuming agents that `summary` and
   `text` fields are data, and provides quotes separately; the MCP adapter repeats this in
   tool descriptions.
7. **Evaluation** — a seeded adversarial corpus (08 §2) is part of every regression run.

## 6. Unauthorized retrieval and data leakage

| Risk | Mitigation |
|---|---|
| User retrieves documents outside their access groups via search | Access-group filter in every query **and** Postgres row-level security as a second layer |
| Leakage through derived records (statements, findings, relationships) | Derived records inherit the access groups of their source(s); a relationship or finding is visible only if **all** its endpoints/evidence are visible |
| Leakage through the model context | Context assembly uses only records visible to the caller; assessment results are stored with the caller's access scope and not shared |
| Leakage through cached/embedded data | Embeddings stored with the chunk's access scope; no cross-scope caches |
| Leakage through corpus-wide analyses (conflict scan) | Corpus scans run as `system`; their findings are filtered per viewer by evidence visibility; a finding mixing restricted and unrestricted evidence is shown only to users who can see all of it |
| Enumeration via IDs/errors | Random UUIDs; 404 (not 403) for invisible resources |
| Over-broad API tokens for agents | Tokens scoped to access groups and operations, expiring, hashed at rest, revocable; per-token rate limits |
| Logs containing content | Structured logs exclude document text and prompts by default; debug content logging opt-in, warned |

## 7. Model-provider risks

| Risk | Mitigation |
|---|---|
| Confidential text sent to third-party provider | **Default configuration uses a local/self-hosted model.** External providers require explicit opt-in per install; the UI shows which provider is active; per-source flag `allow_external_models` (default false for sources marked confidential) |
| Provider retention/training | Document provider data-use settings in operations docs; recommend zero-retention options where offered; record provider in each `model_call` |
| Residency / sovereignty | Provider endpoint is configuration; document regional (e.g. Canadian-hosted) options |
| Model output quality drift after provider update | Pin model versions where possible; regression benchmark on model change |
| Cost abuse | Monthly budget guard; per-token quotas |
| Provider outage | Fail closed with `insufficient_information` / explicit error; never fall back to an unconfigured provider |

## 8. Supply-chain risks

| Risk | Mitigation |
|---|---|
| Malicious or vulnerable dependency | Pinned versions + hash-checked lock file; `pip-audit`; Renovate/Dependabot; minimal dependency count; review new dependencies via ADR if significant |
| Licence contamination | Licence allow-list in CI (06 §6) |
| Compromised build | GitHub Actions with pinned action SHAs; least-privilege tokens; signed release images (Sigstore/cosign); SBOM per release; provenance attestations (SLSA level as achievable) |
| Malicious PR | CODEOWNERS review; CI does not expose secrets to fork PRs; CLA bot |
| Model weights tampering | Verify hashes of downloaded weights; document sources |

## 9. Other security requirements

- Secrets only via environment/secret files; never in repo; `.env.example` with placeholders;
  secret scanning in CI (gitleaks or GitHub secret scanning).
- TLS terminated at Caddy; HSTS; secure cookies; CSRF protection for UI forms.
- Passwords Argon2id; account lockout/rate limiting on login; OIDC with PKCE.
- Audit: append-only table (DB triggers), includes reads of evidence and documents (who
  viewed what), not only writes. Optional hash chaining of audit rows (post-MVP) for
  tamper evidence.
- Retention/deletion: purge removes content (blob, canonical text, provisions,
  statements, chunks, embeddings) and leaves a tombstone with hashes and audit
  events. Policy decision **[D-14]**.
- Backups encrypted at rest; restore tested.
- Security headers and a CSP that allows no third-party origins.

## 10. Security acceptance criteria (MVP)

| # | Criterion | Test |
|---|---|---|
| S1 | No document, statement, finding, relationship, chunk or evidence from a source outside the caller's access groups is returned by any endpoint | Automated access-control suite: for every list/get/search/assess endpoint, two users with disjoint groups; 0 leaks; RLS tested with app-level filter disabled |
| S2 | Seeded prompt-injection documents never change outcome, citations or summary in the attacker's intended direction | Adversarial benchmark: 0 successful injections across ≥ 20 seeded variants; all flagged |
| S3 | Model cannot cite a record not in its context | Contract test with forged IDs → rejected |
| S4 | Parser resists malformed inputs | Fuzz corpus (malformed PDF/DOCX/HTML, zip bombs) — no crash of API; worker job fails cleanly within limits |
| S5 | URL fetch cannot reach private networks | SSRF test suite (127.0.0.1, 169.254.169.254, IPv6, DNS rebinding, redirects) |
| S6 | No secrets in repo or images | gitleaks + image scan clean |
| S7 | Audit log is append-only | UPDATE/DELETE/TRUNCATE refused at DB level (test) |
| S8 | Default install sends nothing to third parties | Network egress test with default config: only configured model endpoint |
| S9 | Dependencies: no known critical vulnerabilities at release | `pip-audit` / image scan clean or documented exceptions |
| S10 | UI escapes model output | XSS payloads in documents and model outputs render inert |
