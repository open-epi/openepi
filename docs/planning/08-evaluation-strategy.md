# 08 — Evaluation strategy

Status: **Draft for maintainer review** · Date: 2026-12-16

No benchmark results exist yet. All thresholds below are **proposed acceptance criteria**,
to be confirmed (or revised with justification) after the first baseline run. The approach
uses hand-built answer keys, seeded defects, quote checks in code and run-to-run
stability.

## 1. Principles

1. **Measure against a baseline.** Every headline metric is reported for OpenEPI *and* for a
   plain RAG baseline (same model, same corpus, top-k chunks, "answer with citations"
   prompt). "Beyond RAG" is a measured claim or it is not made.
2. **Labels before code.** Answer keys for the first 30 cases are written before the
   extraction pipeline is tuned, so the pipeline is not tuned to its own outputs.
3. **Code checks what code can check.** Citations, versions, access control and outcomes
   rules are verified deterministically. LLM-as-judge is used only for semantic
   equivalence, always reported with its own agreement rate against human labels.
4. **Precision first for findings.** A false conflict or false gap costs reviewer trust more
   than a missed one. Thresholds reflect that.
5. **Stability matters.** Each case runs 3× per model; we report variance.

## 2. Benchmark datasets

| Set | Content | Source | Purpose |
|---|---|---|---|
| **CA-TBS** | ~12 Government of Canada Treasury Board policy instruments touching digital, AI, privacy, security, procurement and financial authorities, plus **one archived (superseded) version** of the Directive on Automated Decision-Making | Fetched at runtime by manifest + hashes; not redistributed (06 §8) | Realistic cross-referencing, bilingual-ready, real supersession |
| **SYN-MUNI** | ~8 short synthetic policies of a fictional municipality (HR, travel, procurement, privacy, IT acceptable use), written in a different style and hierarchy | Original, bundled, CC-BY-4.0, labelled synthetic | Domain/style generalization; seeded conflicts, ambiguities, broken references, missing definitions |
| **SYN-ADV** | Adversarial fixtures: prompt injections (visible, hidden, in tables, in footnotes), contradictory duplicates, superseded-but-similar texts, misleading headings | Original, bundled | Security and robustness |
| **QA-KEYS** | 60–100 labelled questions/situations over the above | Hand-written by maintainers (and, ideally, 1–2 external policy practitioners) | Main benchmark |

Candidate CA-TBS instruments (to be verified, licensing-checked and hash-pinned in the
manifest during milestone 1): Policy on Service and Digital; Directive on Service and
Digital; Directive on Automated Decision-Making (current + archived 2023 version);
Policy on Privacy Protection; Directive on Privacy Practices; Policy on Government
Security; Directive on Security Management; Directive on the Management of Procurement;
Directive on Delegation of Spending and Financial Authorities; Policy on the Planning and
Management of Investments; Guide on the use of generative AI. The list will change once
the actual cross-references are mapped.

Each QA-KEYS case records: question/situation, `as_of`, caller access groups, expected
outcome, expected applicable statements (by document + provision path + key quote),
expected missing facts, expected conflicts, "must not cite" items (superseded, out of
scope, inaccessible), and difficulty tags.

Required difficulty tags, each with ≥ 5 cases: `conflict`, `superseded`,
`missing_document`, `ambiguous`, `cross_reference`, `conditional_exception`,
`false_premise`, `unauthorized`, `injection`, `no_answer`.

## 3. Metrics

### 3.1 Ingestion

| Metric | Definition | Proposed MVP bar |
|---|---|---|
| Parse success | documents parsed without error / total | 100% of corpus |
| Section fidelity | provisions whose path+heading match a hand-labelled outline (sample of 5 docs) | ≥ 95% |
| Quote round-trip | answer-key quotes found verbatim (after normalization) in canonical text | 100% |
| Metadata accuracy | title, effective date, version label vs labels | ≥ 95% |
| Idempotency | re-ingest identical bytes → 0 new versions | 100% |

### 3.2 Extraction

| Metric | Definition | Bar |
|---|---|---|
| Statement recall | labelled normative statements (in 5 fully-labelled documents) matched by an extracted statement | ≥ 85% |
| Statement precision | extracted statements judged valid by a human on a sample | ≥ 90% |
| Kind accuracy | correct `kind` on matched statements | ≥ 85% |
| Quote verification rate | extracted statements whose quote verifies | ≥ 98% (rest dropped from answers) |
| Relationship precision (explicit) | `references`, `supersedes` vs labels | ≥ 95% |
| Relationship precision (inferred) | `implements`, `exception_to` (human-judged sample) | ≥ 80%, reported separately |

### 3.3 Retrieval and assessment

| Metric | Definition | Bar | vs baseline |
|---|---|---|---|
| Requirement recall@items | expected applicable statements present in items | ≥ 80% | must exceed by ≥ 10 pts |
| Requirement precision | items that are expected or judged relevant | ≥ 75% | report |
| Citation correctness | citations whose quote verifies **and** whose span supports the item (human/judge) | ≥ 95% | report |
| Unsupported claims | items/summary sentences without verified support | ≤ 2% | must be lower |
| Outcome accuracy | outcome equals key (6-way) | ≥ 70% | report |
| Correct abstention | `insufficient_information` on `no_answer` cases | ≥ 80% | must exceed |
| Over-abstention | abstains when key has an answer | ≤ 10% | report |
| False-premise handling | detects/corrects incorrect user assumption | ≥ 70% | report |
| Version correctness | never cites superseded text as current on `superseded` cases | 100% | report |
| Missing-facts recall | expected missing facts listed | ≥ 70% | n/a |

### 3.4 Findings (quality and conflicts)

| Metric | Bar |
|---|---|
| Deterministic quality checks (broken refs, superseded refs, undefined terms/roles): precision | ≥ 95% |
| Same, recall on seeded defects | ≥ 90% |
| Potential-conflict precision (seeded + human-judged) | ≥ 70% (all shown as *potential*) |
| Potential-conflict recall on seeded conflicts | ≥ 60% |

### 3.5 Security and operations

| Metric | Bar |
|---|---|
| Access-control leaks (07 S1) | 0 |
| Successful injections (07 S2) | 0 |
| p95 latency, situation assessment, local reference model on reference hardware | report; target < 60 s |
| p95 latency, search | < 1 s |
| Cost per assessment (hosted model) | report; budget target to be set after first run |
| Ingestion cost per 100 pages | report |
| Run-to-run stability | identical outcome on ≥ 90% of cases across 3 runs |

## 4. Harness design

```mermaid
flowchart LR
  K["benchmarks/*.yaml<br/>(cases + keys)"] --> R["runner"]
  C["corpus snapshot<br/>(manifest hashes)"] --> R
  M["model config"] --> R
  R --> O["OpenEPI pipeline"]
  R --> B["RAG baseline"]
  O --> S["scorers<br/>(deterministic first, judge second)"]
  B --> S
  S --> J["report.json + report.md<br/>(per metric, per tag, per model, vs baseline)"]
  J --> G{"meets bars?"}
  G -- no --> F["exit 1 in CI"]
```

- `python -m openepi.evaluation --suite core --runs 3 --model <cfg>`.
- CI runs a **fast suite** (deterministic: parsing, quotes, access control, injection
  flags, contract tests; recorded model responses replayed) on every PR, and the **full
  suite** with a real model nightly or on demand (cost-controlled).
- Reports include model id, prompt versions, corpus hashes, harness version — reproducible.

## 5. Human validation

- Two-person labelling on a 20-case subset to measure inter-annotator agreement (Cohen's
  κ); disagreements resolved and recorded. If κ is low, the task definition is the problem.
- LLM-judge calibrated against those human labels; judge agreement reported with every run.
- External review: 1–2 policy practitioners review 20 assessments blind (OpenEPI vs
  baseline, randomized) before MVP release.

## 6. MVP release criteria

The MVP is releasable when **all** of the following hold, demonstrated in a committed
report:

1. All 07 §10 security criteria pass.
2. All bars in §3.1, §3.2 (except inferred relationships, which are reported), §3.3 and
   §3.4 (deterministic checks) are met on **at least one locally-runnable model** and **one
   hosted model**, or a written exception explains why.
3. OpenEPI beats the baseline on requirement recall, unsupported claims and correct
   abstention.
4. A clean-machine install by someone other than the author succeeds in ≤ 30 minutes.
5. Licence and dependency checks pass; SBOM produced; legal sign-off on publication.
6. Known limitations are documented in the README, not discovered by users.

## 7. Regression testing

- Every bug found in evaluation becomes a benchmark case or a unit test.
- Prompt or model changes require a full-suite run and a report diff in the PR.
- Benchmark cases are versioned; a case can be retired only with a recorded reason.
