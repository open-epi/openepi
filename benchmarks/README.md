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
