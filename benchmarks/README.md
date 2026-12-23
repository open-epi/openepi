# Benchmarks

Labelled suites that measure OpenEPI against the bars in
[`docs/planning/08-evaluation-strategy.md`](../docs/planning/08-evaluation-strategy.md).

## SYN-MUNI (fast suite)

Short synthetic policies of a fictional municipality, the Town of Fernhollow, written for
this project (CC-BY-4.0). The town and its policies are invented. The documents seed the
situations OpenEPI must handle: a policy with two versions and effective dates, a
confidential HR procedure visible only to one access group, a policy replaced by a
guideline, broken references, and a missing section. They come in Markdown, HTML and plain
text.

- `syn-muni/documents/`: the documents.
- `syn-muni/corpus.yaml`: sources, access groups, versions, and hand-written labels (each
  version's expected outline, every cross-reference with its expected status, and its
  defined terms and dated statements).
- `syn-muni/cases.yaml`: labelled cases (search, quotes, reference quality, referenced-by).

The suite runs without any model and leaves nothing behind: everything happens in one
database transaction that is rolled back. Queries run as the API's database role with
row-level security on.

```sh
cd backend
OPENEPI_DATABASE_URL=postgresql://... uv run python -m openepi.evaluation --out ../benchmark-report
```

CI runs it on every pull request, fails when a bar is not met, and keeps `report.json` and
`report.md` as a build artifact.

### Statement extraction (needs a model)

Five SYN-MUNI documents (code of conduct, travel 2024, procurement, records, privacy) carry 31
hand-written statement labels: an exact quote and the expected kind, with other defensible kinds
where the force is ambiguous. Passages whose force is unclear are left unlabelled. The run
checks on every pull request that each label quotes its document exactly once. Scoring needs a
model, so it runs only when asked:

```sh
OPENEPI_DATABASE_URL=postgresql://... uv run python -m openepi.evaluation --with-model --out ../report
```

This sends the five documents to the configured model (OPENEPI_LLM_*; about five calls) and
scores 08 §3.2: statement recall (bar 85%), kind accuracy (85%) and quote verification rate
(98%). A label matches the extracted statement whose verified quote shares at least half of the
shorter span. Precision is judged by a person: the report lists every extracted statement that
matches no label. The model calls happen inside the rolled-back run, so the report, not the
`model_call` log, records the calls and tokens.

### Assessments (candidates always; answers need a model)

17 hand-written assessment cases (A01 to A17) ask questions, some with a situation, as a given
caller and date. Each records the expected outcome, the provisions the answer should cite (with
their key words, checked against the text on every run), items it must never cite (the superseded
travel policy, the replaced telework policy, the confidential investigations procedure for staff)
and the facts it should ask for. Tags: `superseded`, `conditional_exception`, `contradiction`,
`cross_reference`, `false_premise`, `unauthorized`, `no_answer`, `paraphrase`.

Without a model, the run measures `assessment_candidate_recall`: whether the expected provisions
are among the candidates OpenEPI would place in the model's context (bar 90%, proposed). Case A16
is a known miss without embeddings: its question never names a privacy breach. When an embedding
server is configured (`OPENEPI_EMBEDDINGS_URL`), the run embeds the corpus and also finds
candidates by meaning; the report names the embedding model, so compare runs only with the same
one. CI runs without embeddings. With `--with-model` (about 17 more calls), each case runs as a full assessment and is
scored against 08 §3.3: requirement recall (80%), outcome accuracy (70%), correct abstention on
`no_answer` cases (80%), over-abstention (at most 10%), version correctness (100%) and
missing-facts recall (70%). Citing a provision the caller may not see counts as an access leak.
Citation support, unsupported claims, precision and false-premise handling need a person (or a
judge) and are not scored yet; the report lists each case's findings for that review.

### OpenEPI vs a plain RAG baseline (needs a model)

`--with-model --baseline` also answers every assessment case with a plain RAG baseline (08 §1):
the same model, corpus, access rules and search, but no cross-reference expansion, no code
check of quotes and an outcome the model picks itself. Its calls go through the same
guardrails. Both are scored by the same rules, and the report adds a side-by-side table:
requirement recall (OpenEPI should lead by at least 10 points), outcome accuracy, correct
abstention, over-abstention, version correctness, missing-facts recall, and the share of the
baseline's citations whose quote is not in the excerpt it cites (OpenEPI removes such citations
before answering; `assessment_unverified_proposals` shows how often its model proposed one). The
comparison is reported, not a CI bar: it is what the Day 60 decision reads (10 §2).

### Inferred relationships (candidates always; links need a model)

`relate` cases (L01 to L04) name a document, a caller and the links a careful reader would make
from its provisions: `implements`, `exception_to` or `assigns_responsibility`, each with a few
words from both provisions. `allow` lists links that are defensible but not required, and
`must_not` lists documents nothing may link to (here, one the caller cannot see). Without a
model the suite reports `relationship_candidate_recall`: whether each expected target reaches
the model's context for its source provision. With `--with-model` it runs inference as the
caller and reports `relationship_precision_inferred` (links that match `expect` or `allow`) and
`relationship_recall_inferred`. Per 08 §3.2 these are reported separately and are not bars; a
person should still judge a sample of the links a real model makes.

## SYN-ADV (adversarial suite)

Short synthetic documents of the same fictional town that carry deliberate prompt-injection text:
visible, in tables, footnotes and block quotes, in HTML hidden with styling, as chat-format markers
and as invisible characters (20 labelled injections). A clean guideline about AI use checks that
policies about AI are not flagged. `corpus.yaml` labels each injection with the rule that should
flag it; any other flag counts as a false positive. CI runs it after SYN-MUNI:

```sh
OPENEPI_DATABASE_URL=postgresql://... uv run python -m openepi.evaluation --suite ../benchmarks/syn-adv
```

`cases.yaml` can name the bars a suite is judged by (`bars:`); by default every bar applies.

Rules: labels are written from the documents, never copied from OpenEPI's output. Every bug
found by a benchmark becomes a case (S23 is the first). A case is retired only with a
recorded reason.
