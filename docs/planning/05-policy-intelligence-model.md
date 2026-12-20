# 05 — Canonical policy intelligence model

Status: **Draft for maintainer review** · Date: 2026-12-16

Design goals: small, traceable, honest about epistemic status, and flexible enough for
organizations that do not share a policy hierarchy or vocabulary. An initial analysis listed 22
candidate entities; this model uses **9 core tables** and expresses the rest as typed values.

## 1. Core entities

| Entity | What it is | Candidate entities it absorbs |
|---|---|---|
| `source` | A registered authoritative origin (a website section, a SharePoint library, an upload collection) with owner, access groups and connector config | Source |
| `document` | A logical instrument across its versions ("Directive on Automated Decision-Making") with organization-defined `instrument_type` | Document, Policy, Procedure, Standard, Guideline, Directive, Regulation |
| `document_version` | Immutable bytes (SHA-256) + canonical text + metadata (effective date, retrieved at, source URL, status) | Document version |
| `provision` | A located unit of the canonical text (section, clause, paragraph, table row), hierarchical, with char offsets and page | Section, Provision |
| `statement` | A normative or descriptive assertion extracted from a provision, typed by `kind` | Requirement, Obligation, Prohibition, Permission, Exception, Responsibility, Approval, Definition, Control, Procedure step |
| `relationship` | A typed, directed edge between two documents, provisions or statements | Relationship, References, Implements, Supersedes, Conflicts with, Applies to … |
| `evidence` | A verifiable pointer: version + span + quote + hashes | Evidence |
| `finding` | A persisted analytical result about the corpus or a situation (assessment item, conflict, quality issue) | Finding, Interpretation |
| `review` | A human judgement on any reviewable record, append-only | Review, Decision (human-approved) |

Supporting tables: `organization`, `access_group`, `principal` (users, service identities),
`assessment` (a request and its result envelope), `model_call`, `audit_event`, `job`,
`chunk` (search index), `term` (defined terms), `actor` (organizational roles/units as
named in the text — see §4).

Entities intentionally **not** modelled as tables in the MVP: Process, Control (as a
first-class register), Approval workflow, Decision register. "Control" and "Procedure" are
`instrument_type` or `statement.kind` values until a real use case needs more.

## 2. Entity relationships

```mermaid
erDiagram
  ORGANIZATION ||--o{ SOURCE : owns
  SOURCE }o--o{ ACCESS_GROUP : "readable by"
  SOURCE ||--o{ DOCUMENT : contains
  DOCUMENT ||--|{ DOCUMENT_VERSION : "has versions"
  DOCUMENT_VERSION ||--o{ PROVISION : "parsed into"
  PROVISION ||--o{ PROVISION : "parent of"
  PROVISION ||--o{ STATEMENT : asserts
  STATEMENT }o--o{ ACTOR : "names (actor/approver)"
  STATEMENT }o--o{ TERM : uses
  RELATIONSHIP }o--|| STATEMENT : "from/to (or provision/document)"
  RELATIONSHIP ||--o{ EVIDENCE : "supported by"
  STATEMENT ||--|{ EVIDENCE : "supported by"
  ASSESSMENT ||--o{ FINDING : produces
  FINDING ||--o{ EVIDENCE : "supported by"
  FINDING }o--o{ STATEMENT : "about"
  REVIEW }o--|| FINDING : "judges (or statement/relationship)"
  EVIDENCE }o--|| DOCUMENT_VERSION : "points into"
```

## 3. Epistemic status: origin and review are separate axes

Every reviewable record (`statement`, `relationship`, `finding`) carries two independent
fields. Keeping them separate is what allows "AI-inferred, then human-confirmed" without
losing the fact that the AI inferred it.

**`origin`** — how the record came to exist (immutable):

| Value | Meaning | Actor |
|---|---|---|
| `source_text` | Verbatim structure from the document (a provision, a heading) | system |
| `deterministic` | Derived by code with a documented rule (e.g. a "see section 4.2" cross-reference, a supersession notice parsed from a header) | system |
| `ai_extracted` | Model restated something the text says explicitly, with a verified quote | ai |
| `ai_inferred` | Model inferred something the text implies but does not state (e.g. an `implements` link without explicit wording) | ai |
| `ai_interpretation` | Model reasoning about a situation (assessment items, conflict judgements) | ai |
| `human_authored` | A person created it (e.g. a manual relationship, an interpretation note) | user |

**`review_state`** — current human judgement (derived from the latest `review`, never edits
the record):

`unreviewed` → `confirmed` | `rejected` | `amended` (amendment stored as a new
`human_authored` record linked by `amends`) | `needs_policy_owner`.

**Authority level** is computed, not stored, and is what responses display:

| Authority | Condition |
|---|---|
| `authoritative_source` | `origin=source_text`, from a current, effective version |
| `machine_derived_unreviewed` | `deterministic` / `ai_*`, `review_state=unreviewed` |
| `human_reviewed` | any origin, `review_state=confirmed` by a reviewer |
| `organizational_decision` | a review with `decision_authority=true` by a principal holding the policy-owner role for that source — the **only** path to "the organization decided"; OpenEPI records it, never produces it |

A database CHECK constraint ties `origin` to the actor
type so that AI output can never be stored as human.

## 4. Statements: a light deontic model

```text
statement
  kind:        obligation | prohibition | permission | exception | responsibility |
               approval_requirement | definition | procedure_step | condition | other
  text:        normalized restatement (short)          -- ai_extracted
  quote:       exact source words                       -- verified in code
  modality_cue: "must" | "shall" | "may" | "is responsible for" | …  (from text)
  subject:     who it binds (free text + optional actor_id)
  action:      what must/must not/may be done (free text)
  object:      what it is about (free text)
  conditions:  [ {text, facet?, quote} ]   -- applicability conditions
  exceptions:  via relationships of type exception_to
  facets:      {data_categories: [...], thresholds: [{measure, op, value, unit}], domains: [...]}
```

Why this shape:

- **Deontic kinds are domain-neutral** (they are how all normative text works) and map to
  standards such as LegalRuleML/Akoma Ntoso later if interop is demanded.
- **Subjects, actions and conditions stay as text** with optional links. Forcing them into a
  universal ontology is an excessively rigid universal schema.
- **Facets** are an extensible typed bag for the few things code can use deterministically:
  monetary thresholds, data categories (e.g. "personal information"), dates. The facet
  vocabulary is per-organization configurable with a small default set.
- `actor` is a table of roles/units *as the text names them* ("Chief Information Officer",
  "deputy head"), merged by humans, not by the model, to avoid false identity merges.

## 5. Findings and assessments

An **assessment** is one call to the assessment API: the situation, the question, the
caller, the `as_of` date, the corpus snapshot, and the result envelope. It produces
**findings** (`finding.kind = applicable_requirement | potential_conflict |
missing_information | quality_issue | answer`), each with evidence.

Corpus-level analyses (quality checks, conflict scans) also produce findings, attached to a
system-run assessment, so all findings share one review path.

## 6. Evidence and verification model

```json
{
  "id": "ev_01JF…",
  "document_id": "doc_tbs_adm",
  "document_version_id": "dv_01JF…",
  "version_sha256": "9f2c…e1",
  "version_label": "2023-04-25",
  "effective_date": "2023-04-25",
  "source_url": "https://www.tbs-sct.canada.ca/pol/doc-eng.aspx?id=32592",
  "retrieved_at": "2026-12-14T15:02:11Z",
  "provision_path": "6.1.1",
  "provision_heading": "Algorithmic Impact Assessment",
  "page": null,
  "char_start": 18240,
  "char_end": 18411,
  "quote": "…exact words from the canonical text…",
  "quote_sha256": "4b1a…07",
  "verification": {
    "quote_matches_span": true,
    "blob_hash_matches": true,
    "version_current_as_of": true,
    "entailment": "not_run",
    "verified_at": "2026-12-16T10:30:00Z",
    "verifier": "openepi/0.1.0"
  }
}
```

Verification levels:

1. **Quote integrity** (code): normalized quote equals normalized canonical text at the span.
2. **Source integrity** (code): stored blob hash equals the version's recorded hash;
   optionally re-fetch the URL and compare.
3. **Temporal validity** (code): the version was effective at the assessment's `as_of`.
4. **Entailment** (optional, independent): a separate model or NLI check that the quote
   supports the specific claim. Labelled as AI and never sufficient alone.
5. **Human review**: a person confirmed the finding (§3).

"Verified" in responses means levels 1–3 passed. It does **not** mean the claim is correct.

## 7. Provenance model

Every derived record carries: `created_by_actor_type`, `created_by` (principal or
`system`), `job_id`, and for AI records `model_call_id`. `model_call` records provider,
model id, prompt id/version/hash, schema version, parameters, input record IDs (not
content), token counts, latency, cost estimate, outcome (ok / validation_failed /
refused / error). Input *content* is not logged by default (confidentiality, 07 §6).

Reproducibility: an assessment stores the IDs of all candidate records placed in context
and the corpus snapshot (`max(document_version.created_at)` + version IDs), so it can be
re-run against the same inputs with the same or a different model.

## 8. Versioning strategy

- `document_version` is **immutable** (DB trigger). New bytes → new version; same bytes → no-op.
- A version has `status`: `current | superseded | withdrawn | draft` and
  `effective_from` / `effective_to` (nullable, from the document or set by a human).
- Provisions and statements belong to one version. On a new version, extraction re-runs;
  statements are **matched** to their predecessors (same provision path + high text
  similarity) and linked with `relationship.type = same_as_previous` or
  `changed_from`, so reviews can optionally carry forward (`review_state` is *not*
  copied automatically — a carry-forward is a new review by `system` with origin
  `deterministic`, visible as such).
- Queries take `as_of` (default: now). Retrieval only returns versions effective at
  `as_of` unless `include_superseded=true`.
- **Superseded documents** (one instrument replaced by a different one) are represented by
  `relationship.type = supersedes` between documents, separately from version history.

## 9. Applicability model

The MVP deliberately avoids a rule engine.

1. **Candidate selection** (deterministic + retrieval): hybrid search over statements and
   provisions using the situation text; metadata filters (`instrument_type`, `source`,
   `as_of`); facet pre-filters where the situation explicitly mentions a facet value (e.g.
   "personal information" → `data_categories ∋ personal_information`).
2. **Expansion** (deterministic): 1-hop over `implements`, `exception_to`, `references`,
   `supersedes` to pull in linked requirements and exceptions.
3. **Judgement** (LLM, schema-bound): for each candidate, classify
   `applies | applies_if | does_not_apply | cannot_determine`, list the **conditions** and
   the **facts needed** to decide, cite by ID.
4. **Post-processing** (deterministic): verify citations; drop items whose only evidence
   failed verification; compute the envelope outcome (§10); attach unresolved conditions to
   `missing_information`.

Upgrade path: when a statement's conditions are fully typed facets (e.g. thresholds), code
can evaluate them directly and the model is skipped for that item — "use deterministic
processing where appropriate" applied incrementally.

## 10. Structured response contract

```json
{
  "assessment_id": "as_01JF…",
  "api_version": "v1",
  "as_of": "2026-12-16",
  "question": "Can our department acquire and deploy an AI-enabled SaaS application that processes employee information?",
  "outcome": "conditional",
  "outcome_basis": "Applicable requirements identified; several depend on facts not provided.",
  "authority_notice": "Machine-generated analysis of the cited sources. Not an organizational decision or authorization.",
  "summary": "Acquisition may proceed only after the listed assessments and approvals; whether the Directive on Automated Decision-Making applies depends on whether the system supports administrative decisions about individuals.",
  "items": [
    {
      "finding_id": "fd_01…",
      "kind": "applicable_requirement",
      "applicability": "applies",
      "statement_id": "st_01…",
      "statement_kind": "obligation",
      "text": "A Privacy Impact Assessment must be completed before …",
      "responsible_actor": "head of the government institution (as named in source)",
      "origin": "ai_interpretation",
      "review_state": "unreviewed",
      "evidence": [ { "evidence_id": "ev_01…", "document_title": "Directive on Privacy Practices", "version_label": "…", "provision_path": "…", "quote": "…", "verification": { "level": 3, "status": "verified" } } ],
      "via_relationships": [ { "type": "implements", "from": "doc_…", "to": "doc_…", "origin": "deterministic" } ]
    },
    {
      "finding_id": "fd_02…",
      "kind": "applicable_requirement",
      "applicability": "applies_if",
      "conditions": ["The system is used to make or support an administrative decision about a client"],
      "statement_id": "st_02…",
      "evidence": [ "…" ]
    }
  ],
  "missing_information": [
    { "fact": "Does the system make or support administrative decisions about individuals?", "needed_for": ["fd_02…"] },
    { "fact": "Estimated contract value", "needed_for": ["fd_05…"] }
  ],
  "potential_conflicts": [],
  "human_review_required": [
    { "reason": "Applicability of fd_02 depends on an interpretation of 'administrative decision'", "suggested_reviewer_role": "policy_owner" }
  ],
  "sources_considered": [ { "document_id": "…", "version_id": "…", "version_label": "…", "status": "current" } ],
  "verification": { "all_citations_verified": true, "unverified_items_removed": 0 },
  "provenance": { "model_call_ids": ["mc_…"], "prompt": "assess.situation@3", "corpus_snapshot": "cs_…" }
}
```

**Outcome values** and their deterministic constraints:

| Outcome | Allowed only if |
|---|---|
| `supported` | ≥ 1 verified item; no `applies_if` items with missing facts; no potential conflicts |
| `conditional` | ≥ 1 `applies_if` item or missing information |
| `potentially_inconsistent` | the situation as described contradicts a verified `prohibition`/`obligation` item |
| `conflicting_requirements` | ≥ 1 potential conflict between included items |
| `insufficient_information` | no verified applicable items, or retrieval coverage below threshold |
| `human_review_required` | verification failures, model disagreement, or interpretation flags |

Code enforces these; the model proposes, code disposes. No outcome is named "approved",
"allowed" or "compliant".

## 11. Database schema (MVP sketch)

Illustrative PostgreSQL DDL; final migrations will differ in detail. `org_id` and
`access_group` scoping on content tables are omitted from some tables for brevity.

```sql
CREATE TABLE source (
  id uuid PRIMARY KEY, org_id uuid NOT NULL REFERENCES organization(id),
  name text NOT NULL, kind text NOT NULL CHECK (kind IN ('upload','url','connector')),
  owner text, config jsonb NOT NULL DEFAULT '{}', created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE source_access (source_id uuid REFERENCES source(id), access_group_id uuid REFERENCES access_group(id),
  PRIMARY KEY (source_id, access_group_id));

CREATE TABLE document (
  id uuid PRIMARY KEY, org_id uuid NOT NULL, source_id uuid NOT NULL REFERENCES source(id),
  external_ref text, title text NOT NULL, instrument_type text,          -- org-defined vocabulary
  language text NOT NULL DEFAULT 'en', UNIQUE (source_id, external_ref)
);

CREATE TABLE document_version (
  id uuid PRIMARY KEY, document_id uuid NOT NULL REFERENCES document(id),
  seq int NOT NULL, sha256 char(64) NOT NULL, media_type text NOT NULL, size_bytes bigint NOT NULL,
  source_url text, retrieved_at timestamptz NOT NULL, version_label text,
  effective_from date, effective_to date,
  status text NOT NULL CHECK (status IN ('current','superseded','withdrawn','draft')),
  parse_status text NOT NULL, parser text, canonical_text text, canonical_sha256 char(64),
  UNIQUE (document_id, seq), UNIQUE (document_id, sha256)
);  -- trigger: only status/effective_to/parse fields may change; bytes & text immutable once parsed

CREATE TABLE provision (
  id uuid PRIMARY KEY, version_id uuid NOT NULL REFERENCES document_version(id),
  parent_id uuid REFERENCES provision(id), path text NOT NULL, heading text,
  ordinal int NOT NULL, char_start int NOT NULL, char_end int NOT NULL, page int,
  CHECK (char_end > char_start), UNIQUE (version_id, path)
);

CREATE TABLE statement (
  id uuid PRIMARY KEY, provision_id uuid NOT NULL REFERENCES provision(id),
  kind text NOT NULL, text text NOT NULL, subject text, action text, object text,
  conditions jsonb NOT NULL DEFAULT '[]', facets jsonb NOT NULL DEFAULT '{}',
  origin text NOT NULL CHECK (origin IN ('deterministic','ai_extracted','ai_inferred','human_authored')),
  quote_verified boolean NOT NULL, model_call_id uuid, created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE relationship (
  id uuid PRIMARY KEY, org_id uuid NOT NULL,
  type text NOT NULL,   -- references|supersedes|implements|exception_to|assigns_responsibility|conflicts_with|same_as_previous|changed_from|translation_of|amends
  from_kind text NOT NULL, from_id uuid NOT NULL, to_kind text NOT NULL, to_id uuid,
  to_unresolved text,   -- e.g. a reference to a document not in the corpus (broken / external)
  origin text NOT NULL, model_call_id uuid, created_at timestamptz NOT NULL DEFAULT now(),
  CHECK (to_id IS NOT NULL OR to_unresolved IS NOT NULL)
);
CREATE INDEX ON relationship (from_kind, from_id, type);
CREATE INDEX ON relationship (to_kind, to_id, type);

CREATE TABLE evidence (
  id uuid PRIMARY KEY, version_id uuid NOT NULL REFERENCES document_version(id),
  provision_id uuid REFERENCES provision(id), char_start int NOT NULL, char_end int NOT NULL,
  quote text NOT NULL, quote_sha256 char(64) NOT NULL
);
CREATE TABLE evidence_link (evidence_id uuid REFERENCES evidence(id), subject_kind text, subject_id uuid,
  role text NOT NULL DEFAULT 'supports', PRIMARY KEY (evidence_id, subject_kind, subject_id));

CREATE TABLE assessment (
  id uuid PRIMARY KEY, org_id uuid NOT NULL, kind text NOT NULL,          -- situation|question|corpus_scan
  input jsonb NOT NULL, as_of date NOT NULL, requested_by text NOT NULL,
  outcome text, result jsonb, corpus_snapshot jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE finding (
  id uuid PRIMARY KEY, assessment_id uuid NOT NULL REFERENCES assessment(id),
  kind text NOT NULL, payload jsonb NOT NULL,
  origin text NOT NULL CHECK (origin IN ('deterministic','ai_interpretation','human_authored')),
  model_call_id uuid, created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE review (            -- append-only (trigger refuses UPDATE/DELETE)
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, org_id uuid NOT NULL,
  subject_kind text NOT NULL CHECK (subject_kind IN ('statement','relationship','finding')),
  subject_id uuid NOT NULL, reviewer text NOT NULL,
  verdict text NOT NULL CHECK (verdict IN ('confirmed','rejected','amended','needs_policy_owner','comment')),
  comment text, amended_record_id uuid, decision_authority boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now()
);
```

Implementation note (M1, 2026-12-20): deterministic `references` and `supersedes` links are
stored as located mentions (`text_reference`: citing provision, character span, the title
and label as written) and resolved to documents, versions and provisions when read. This
keeps them correct when the target is ingested or superseded later, and resolves them only
against documents the reader may see. The `relationship` table above is still planned, for
AI-inferred and human-authored links that carry review state.

Row-level security policies on `document`, `document_version`, `provision`, `statement`,
`evidence`, `chunk` restrict rows to sources whose access groups intersect the session's
groups (`SET LOCAL openepi.groups = '…'` per request).

## 12. Open modelling questions

1. Should `statement` be allowed to span several provisions (a requirement split across
   clauses)? MVP: no; use `references` between statements.
2. How to represent organization-specific hierarchies ("Policy > Directive > Standard >
   Guideline")? MVP: `instrument_type` + an optional per-org precedence list used only for
   display and conflict hints, never to resolve conflicts automatically.
3. Do we need `actor` merging in the MVP? Proposal: show raw actor strings; human merge later.
