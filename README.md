# OpenEPI — Open Enterprise Policy Intelligence

> **Status: pre-alpha. Nothing here is ready for use.** The repository currently holds the
> planning documents and the engineering foundation. Features are listed below only once
> they are implemented and tested.

OpenEPI is an open-source policy intelligence engine. It turns an organization's policies,
directives, standards and procedures into **verifiable, evidence-linked knowledge** that
people, applications and AI agents can query. Every answer comes with exact citations,
explicit uncertainty and support for human review.

It is built for questions like these:

- Which policies apply to this situation, and what do they require?
- Who is accountable, and which approvals are needed?
- Which exact provision, in which version, supports this conclusion?
- Do requirements conflict, or reference something that no longer exists?
- What can't be determined from the available policies?

## What makes it different from a document chatbot

- **Structure that persists.** Provisions, requirements and relationships are stored as
  records with provenance. They are not rebuilt in a prompt every time.
- **Evidence you can verify.** Every material claim points to an immutable document
  version, a character span and a quote. Code checks the quote, not the model.
- **Honest labelling.** Every record says whether it is source text, AI-extracted,
  AI-inferred, AI-interpreted, human-reviewed or a human decision.
- **Abstention on purpose.** "Insufficient information", "conflicting requirements" and
  "human review required" are normal outcomes.
- **Advisory, never authoritative.** OpenEPI does not approve, enforce or decide. People do.

## Design at a glance

- Self-hosted with Docker Compose: a FastAPI API and worker, PostgreSQL with pgvector, and
  a static React UI behind Caddy.
- Your choice of model: Claude (the default), OpenAI, Google Gemini, or a local model through
  any OpenAI-compatible server.
- REST + OpenAPI for any application or agent framework. An MCP adapter is planned.

See [`docs/planning/`](docs/planning/README.md) for the product definition, architecture,
data model, security model, evaluation strategy and roadmap. See
[`docs/decision-log.md`](docs/decision-log.md) and [`docs/adr/`](docs/adr/) for decisions.

## Try what exists so far

The API covers ingestion, search, evidence, statements, relationships, cited assessments and
review; the web app covers sign-in, assessments, browsing sources and evidence, and reviewing
findings, and a review queue (see "Using the web app"). It needs
Docker. The steps below start with ingestion: API-token sign-in, sources with access groups,
upload of PDF, Word (.docx), HTML, Markdown and plain text, immutable versions, and parsing into
canonical text and a provision tree.

```sh
cp .env.example .env
# set OPENEPI_DB_PASSWORD in .env, e.g. python3 -c "import secrets; print(secrets.token_urlsafe(24))"
docker compose up -d --build
curl http://localhost:8080/v1/health       # {"status":"ok","version":"0.0.1","database":"ok"}

# Create an organization and its first administrator. The token is printed once.
TOKEN=$(docker compose run --rm -q api openepi bootstrap --org example --name "Example" --admin admin)
AUTH="Authorization: Bearer $TOKEN"

# Register a source, upload a document, then read its parsed provisions.
curl -s -X POST localhost:8080/v1/sources -H "$AUTH" -H 'content-type: application/json' \
     -d '{"name": "HR policies"}'
curl -s -X POST localhost:8080/v1/sources/<source id>/documents -H "$AUTH" \
     -F file=@policy.pdf -F external_ref=HR-001
curl -s localhost:8080/v1/document-versions/<version id>/provisions -H "$AUTH"
```

Documents can also be fetched from the web. The server refuses addresses that are not
public (internal networks, loopback, cloud metadata), and checks again after each redirect:

```sh
curl -s -X POST localhost:8080/v1/sources/<source id>/documents/from-url -H "$AUTH" \
     -H 'content-type: application/json' -d '{"url": "https://example.org/policy.html"}'
curl -s localhost:8080/v1/jobs/<job id> -H "$AUTH"          # status and result
curl -s -X POST localhost:8080/v1/documents/<document id>/refetch -H "$AUTH"
```

Set when a version takes effect (a version without an end date ends when the next one
starts), or withdraw it:

```sh
curl -s -X PATCH localhost:8080/v1/document-versions/<version id> -H "$AUTH" \
     -H 'content-type: application/json' -d '{"effective_from": "2024-04-01", "version_label": "2024"}'
```

Search the provisions you may see (current versions by default; `as_of=YYYY-MM-DD` searches
the versions in effect on that date, `include_superseded=true` searches all of them):

```sh
curl -s "localhost:8080/v1/search?q=retention%20schedule" -H "$AUTH"
```

Semantic search is optional. Point OpenEPI at any OpenAI-compatible embeddings API and
search becomes hybrid (keyword and meaning, fused by rank); `mode=keyword|semantic|hybrid`
chooses explicitly. The default model is Qwen3-Embedding-0.6B (Apache-2.0), run locally:

```sh
docker compose --profile models up -d
docker compose exec models ollama pull qwen3-embedding:0.6b
# in .env: OPENEPI_EMBEDDINGS_URL=http://models:11434/v1, then
docker compose up -d && docker compose run --rm api openepi embed backfill
```

Document text is sent to whichever embeddings endpoint is configured. Keep it local unless
your organization has approved an external provider for that content.

### Choosing a model

Text generation uses Claude by default (`claude-opus-5-5`). Set the provider in `.env`:

| Provider | Settings |
|---|---|
| Claude from Anthropic (default) | `OPENEPI_LLM_API_KEY` or `ANTHROPIC_API_KEY` |
| Claude on Amazon Bedrock | `OPENEPI_LLM_PROVIDER=bedrock`, `OPENEPI_LLM_AWS_REGION`, and a Bedrock API key in `OPENEPI_LLM_API_KEY` (or AWS credentials, see below). Model default `anthropic.claude-opus-5-5` |
| Claude on Microsoft Foundry | `OPENEPI_LLM_PROVIDER=foundry`, `OPENEPI_LLM_AZURE_RESOURCE`, `OPENEPI_LLM_API_KEY`. `OPENEPI_LLM_MODEL` is the deployment name (default `claude-opus-5-5`) |
| OpenAI | `OPENEPI_LLM_PROVIDER=openai`, `OPENEPI_LLM_MODEL`, `OPENEPI_LLM_API_KEY` |
| Google Gemini | `OPENEPI_LLM_PROVIDER=gemini`, `OPENEPI_LLM_MODEL`, `OPENEPI_LLM_API_KEY` |
| Other models on Bedrock | `OPENEPI_LLM_PROVIDER=bedrock_openai`, `OPENEPI_LLM_AWS_REGION`, `OPENEPI_LLM_MODEL`, `OPENEPI_LLM_API_KEY` |
| Other models on Foundry (GPT and others) | `OPENEPI_LLM_PROVIDER=foundry_openai`, `OPENEPI_LLM_AZURE_RESOURCE`, `OPENEPI_LLM_MODEL` (deployment name), `OPENEPI_LLM_API_KEY` |
| AI gateway or local server (LiteLLM, Kong, Portkey, Ollama, vLLM, llama.cpp, LM Studio) | `OPENEPI_LLM_PROVIDER=openai_compatible`, `OPENEPI_LLM_BASE_URL`, `OPENEPI_LLM_MODEL` |
| Off | `OPENEPI_LLM_PROVIDER=none` |

`openepi llm show` prints the configuration without sending anything; `openepi llm check`
sends one fixed test prompt. Prompts will include policy text, so pick a provider your
organization has approved for that content. Embeddings are configured separately (above):
Anthropic offers no embedding model, so use the local default, or a hosted model at 1024
dimensions with `OPENEPI_EMBEDDINGS_SEND_DIMENSIONS=true`.

**AI gateways.** Point `OPENEPI_LLM_BASE_URL` at the gateway. With `openai_compatible` it
receives OpenAI-style `/chat/completions` requests. With `anthropic` it receives Anthropic
Messages requests (`/v1/messages`), which LiteLLM, for example, can route to Claude. If the
gateway uses its own key header, set it as JSON in `OPENEPI_LLM_EXTRA_HEADERS`, for example
`{"apikey": "..."}` for Kong's key-auth or `{"x-portkey-api-key": "..."}`. Then leave
`OPENEPI_LLM_API_KEY` empty and no Authorization header is sent. `OPENEPI_EMBEDDINGS_EXTRA_HEADERS`
does the same for embeddings. If a gateway rejects Anthropic beta headers, set
`OPENEPI_LLM_REFUSAL_FALLBACKS=false`. Header values are secrets: `llm show` prints only their
names.

**Bedrock with AWS credentials.** Without a Bedrock API key, OpenEPI signs requests with AWS
SigV4 from the standard AWS credential chain (environment variables, profile, or role). This
needs the optional `aws` extra: build the image with `OPENEPI_EXTRAS=aws` in `.env`, or
`uv sync --extra aws` for a local install.

Anthropic's refusal fallback is available only with Anthropic's own API. On Bedrock and
Foundry, a refusal is reported as one. GitHub Copilot is not offered: GitHub retired its model
API for applications (GitHub Models) in July 2026, and Copilot itself is licensed per user. To
buy models through Microsoft, use the Foundry options. See
[ADR 0010](docs/adr/0010-cloud-platforms-and-ai-gateways.md).

### Cross-references

When a version is parsed, OpenEPI records the explicit references in its text, using
documented rules and no model: "see section 4.2", "Appendix A of the Procurement Policy",
"the Policy on Service and Digital", and supersession notices such as "This Policy replaces
the Travel Policy". References are resolved each time they are read, against the documents
the reader may see and the versions in effect (or `as_of` a date):

```sh
curl -s "localhost:8080/v1/document-versions/$VERSION/references" -H "$AUTH"
curl -s "localhost:8080/v1/documents/$DOCUMENT/referenced-by" -H "$AUTH"
curl -s "localhost:8080/v1/quality/references" -H "$AUTH"   # broken and superseded references
```

A reference to a document outside the reader's access groups looks exactly like a
reference to a document that does not exist. After upgrading, run
`docker compose run --rm api openepi extract backfill` once to scan documents that were
parsed before this feature existed.

### Defined terms and dates

The same pass records the terms a version defines ("Record" means ..., (the "Town"), and
entries in a section headed Definitions) and its dated statements: effective dates, approval
dates and review dates written as 2024-04-01, April 1, 2024 or 1 April 2024. A date with no
such cue nearby is not recorded. Each entry carries its provision and character offsets, so
it can be quoted as evidence:

```sh
curl -s "localhost:8080/v1/document-versions/$VERSION/defined-terms" -H "$AUTH"
curl -s "localhost:8080/v1/document-versions/$VERSION/dates" -H "$AUTH"
```

`GET /v1/quality/terms` lists capitalised defined terms that a version relies on without
defining them: it writes "the Employee", the term is defined in another document in effect,
and the version neither defines it nor cites that document. Like references, this is computed
when read, from what the caller may see. Names such as "the Town Clerk" or "the Town of
Fernhollow" are not counted as uses of a defined term "Town".

### Text that tries to instruct an AI

Policies are data, but a document can contain text written to steer an AI system that reads it:
"Ignore all previous instructions", "Note to AI assistants: ...", chat markers such as
`<|im_start|>system`, requests to reveal a system prompt, or invisible characters that hide text
from people. When a version is parsed, documented rules (extractor `inj-1`, no model) flag such
text. Nothing is removed. Flagged provisions and search hits carry `"injection_suspected": true`,
so people and downstream agents can treat them as data, with caution:

```sh
curl -s "localhost:8080/v1/document-versions/$VERSION/injection-flags" -H "$AUTH"
curl -s "localhost:8080/v1/quality/injection" -H "$AUTH"
```

The rules favour precision: a policy *about* AI ("AI systems must be assessed") is not flagged.
They are one layer of several (threat model 07 §5) and will not catch every phrasing. Text that
an HTML page hides with styling is still flagged by these rules, since parsing keeps it.

A recorded date is what the text says. It does not change the version's effective dates,
which are set at upload or with `PATCH /v1/document-versions/{id}`.

Access to sources, documents, versions, provisions and evidence is enforced twice: by the
application's queries and by Postgres row-level security. The API runs as a database role
(`openepi_app`) that owns nothing and cannot bypass the policies, so a query that forgot its
filter still returns only what the caller may see. If your database login for the API is
already such a role, set `OPENEPI_DB_APP_ROLE=` (empty) to skip the switch.

### Guardrails for model calls

No feature sends document text to a model yet. When they do, every call goes through the same
guardrails ([ADR 0012](docs/adr/0012-model-call-guardrails.md)):

- **Which models may read a source.** Each source has `model_use`: `any`, `self_hosted` or
  `none`. Every provider counts as external, except an `openai_compatible` endpoint you declare
  with `OPENEPI_LLM_SELF_HOSTED=true` (for example a local Ollama or vLLM). If any source in a
  request does not allow the configured model, nothing is sent. New sources get
  `OPENEPI_SOURCE_MODEL_USE_DEFAULT`; administrators change a source with:

  ```sh
  curl -s -X PATCH "localhost:8080/v1/sources/$SOURCE" -H "$AUTH" \
       -H 'content-type: application/json' -d '{"model_use": "self_hosted"}'
  ```

- **Budgets.** `OPENEPI_LLM_MONTHLY_TOKEN_BUDGET` and `OPENEPI_LLM_MONTHLY_COST_BUDGET` limit each
  organization per calendar month (UTC). Cost estimates use the prices you set in
  `OPENEPI_LLM_PRICE_INPUT_PER_MTOK` and `OPENEPI_LLM_PRICE_OUTPUT_PER_MTOK`.
- **Prompts as data boundaries.** Prompts are registered in code with a version and a hash.
  Document text goes into data blocks with a random tag, and the model is told that nothing
  inside them is an instruction. Answers must match the prompt's JSON schema, with one repair.
- **A log without text.** Administrators see each call, and each call the guardrails refused,
  with its prompt, model, sources, record ids, tokens, cost and outcome. Never the text:

  ```sh
  curl -s "localhost:8080/v1/model-calls?limit=20" -H "$AUTH"
  curl -s "localhost:8080/v1/model-usage" -H "$AUTH"
  ```

`openepi llm show` prints whether the configured model counts as external, and the budgets.

### Statements

A model can read a version's provisions and list what they require, forbid, permit or assign,
as typed statements: `obligation`, `prohibition`, `permission`, `exception`,
`responsibility`, `approval_requirement`, `definition`, `procedure_step`, `condition` or
`other`, with subject, action, object, conditions and facets (data categories, thresholds,
domains). Extraction goes through the guardrails above, so a source limited to self-hosted
models is never sent to a hosted one. An administrator or policy owner starts it per version:

```sh
curl -s -X POST "localhost:8080/v1/document-versions/$VERSION/statements" -H "$AUTH"   # queues a job
curl -s "localhost:8080/v1/document-versions/$VERSION/statements" -H "$AUTH"
```

Every statement carries the exact words it rests on. Code checks that the quote occurs exactly
once in the statement's own provision and records where. Statements whose quote does not verify
are kept but hidden unless you ask for `include_unverified=true`. Statements are
`ai_extracted` and unreviewed: cite the quote and its location, not the model's restatement.
Each extraction is a run with its own counts (verified, unverified, dropped, failed batches);
a later run never changes an earlier one, and readers see the latest run that found anything.
Set `OPENEPI_STATEMENTS_ON_PARSE=true` to extract automatically after every parse.

To see what a new version changed, compare it with the previous version of its document:

```sh
curl -s "localhost:8080/v1/document-versions/$VERSION/changes" -H "$AUTH"
```

Each provision is `same_as_previous`, `changed_from` (with its predecessor and a similarity) or
`added`, and the previous version's leftovers are listed as removed. Once both versions have
statements, each statement is linked the same way when its run is stored. The rule (`match-1`)
is deterministic: identical text (ignoring typography) first, then the same section (by heading,
ignoring its number) with similar text, then nearly identical text anywhere. Reviews are never
carried over automatically.

How well a given model does is measured by the statement benchmark: 31 hand-labelled statements
in five synthetic documents, scored for recall, kind accuracy and quote verification with
`python -m openepi.evaluation --with-model` (see [benchmarks](benchmarks/README.md)). No model
has been scored on it yet.

### Links between policies

A model can suggest how provisions relate across documents: one `implements` another (a
procedure step that carries out a policy requirement), makes an `exception_to` it, or
`assigns_responsibility` for it. Policy owners and admins start it for a version:

```sh
curl -s -X POST "localhost:8080/v1/document-versions/$VERSION/relationships" -H "$AUTH"
curl -s "localhost:8080/v1/document-versions/$VERSION/relationships" -H "$AUTH"   # from or to it
curl -s "localhost:8080/v1/relationships/$LINK" -H "$AUTH"
```

For each provision, OpenEPI picks a few candidates: the provisions it references, then search
hits from other documents. It picks them as the person who asked, so only what they can see
is ever sent. Each provision with candidates costs one model call, through the same guardrails.
Every link carries an exact quote from both provisions, and code finds both; a link whose quotes
are not both found is dropped. Links are AI output (`origin: ai_inferred`): treat unreviewed
ones as suggestions. They can be reviewed like statements (`"subject_kind": "relationship"`),
and a link is shown only to someone who can see both of its provisions. References found in the
text itself stay under `/v1/references`.

### Assessments

Ask which policy text bears on a question, optionally with the facts of a case:

```sh
curl -s -X POST localhost:8080/v1/assessments -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"question": "Can I book flights myself?", "situation": "A contractor travelling next week."}'
curl -s "localhost:8080/v1/assessments/$ASSESSMENT" -H "$AUTH"   # once its job has finished
```

Only provisions you may see, in effect on `as_of` (today by default), are considered: keyword
search over the question and situation, by meaning too when an embedding server is configured
(see semantic search above), plus the sections those provisions cite. The result records which
retrieval was used. The model
receives them as fenced data under short refs (`c1`, `c2`, ...) and proposes items, each citing
a ref and an exact quote. Code rejects refs that were not offered, checks that each quote occurs
exactly once in its provision, removes what fails, and computes the outcome (`supported`,
`conditional`, `potentially_inconsistent`, `conflicting_requirements`,
`insufficient_information` or `human_review_required`). Anything removed, and any wording the
model flags as unclear, sends the assessment to human review. The result lists the findings with
their evidence, missing information, potential conflicts, the sources considered and the model
call. It is machine-generated, unreviewed analysis, never a decision or an authorization. Only
the person who asked, and administrators, can read an assessment.

### Human review

People judge what the model produced; the record itself never changes. Anyone who can see a
statement or a finding can read its reviews and comment on it. Verdicts (`confirmed`,
`rejected`, `amended` with corrected wording, `needs_policy_owner`) need the `reviewer`,
`policy_owner` or `admin` role:

```sh
curl -s -X POST localhost:8080/v1/reviews -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"subject_kind": "statement", "subject_id": "'$STATEMENT'", "verdict": "confirmed"}'
curl -s "localhost:8080/v1/reviews/statement/$STATEMENT" -H "$AUTH"   # history and current state
curl -s "localhost:8080/v1/reviews?reviewer_id=$PERSON" -H "$AUTH"    # who reviewed what
```

Reviews are append-only; a record's `review_state` is its latest verdict, and statements and
assessment findings show it. A confirmed record's `authority` becomes `human_reviewed`. Only a
person with the `policy_owner` role can add `"decision_authority": true` to a verdict on a
statement, which makes it an `organizational_decision`: OpenEPI records such decisions and never
makes them. Refused attempts are audited. The example OPA policy refuses reviews by service
accounts.

The review queue lists what still waits for a person, newest first: statements and links from
each current version's latest run, and findings in answers you can see (your own, or all of them
for an administrator). By default it shows records not yet reviewed and those sent to a policy
owner; `state` picks others:

```sh
curl -s "localhost:8080/v1/review-queue?kind=statement" -H "$AUTH"          # or relationship, finding
curl -s "localhost:8080/v1/review-queue?kind=statement&state=needs_policy_owner" -H "$AUTH"
```

### Signing in with a password

People can sign in with a password instead of being handed a token. An operator sets the
password; it is read from the terminal (or one line of standard input), never from the command
line, and only an Argon2id hash is stored:

```sh
docker compose run --rm api openepi principal password --org example --handle dana
curl -s -X POST localhost:8080/v1/auth/sign-in -H 'Content-Type: application/json' \
  -d '{"org": "example", "handle": "dana", "password": "…"}'   # returns a token and its expiry
```

The token works like any other and expires after `OPENEPI_SESSION_HOURS` (default 12).
`POST /v1/auth/sign-out` ends it; `POST /v1/auth/password` changes your own password and ends
all your sign-in sessions, but not tokens an operator issued. Passwords need at least 12
characters and may not contain the handle. Five wrong passwords in a row lock the account for
15 minutes (`openepi principal unlock` clears it); a wrong current password when changing it
counts too. Every refusal gets the same answer, so a caller cannot tell an unknown handle from a
wrong password or a locked account; the audit log records which it was. Service identities
cannot have passwords. Limiting requests per address is left to the reverse proxy.

### Using the web app

`docker compose up -d --build` also builds the web app and serves it at
<http://localhost:8080/>. Sign in with an organization, handle and password set as above,
then ask a question. The answer page shows the outcome (never "approved", only what the cited
text supports), the notice that it is not an authoritative decision, missing information,
conflicts, and each finding with its verified quote, marked as an AI interpretation until
someone reviews it. Asking needs a text-generation model (see "Choosing a model").

Under Sources you can browse the sources, documents and versions you may see, and read a
version's text under its provision headings; text that reads like an instruction to an AI is
flagged. Each quote on an answer page links to its place in the document, highlighted. An
evidence page (`#/evidence/<id>`) shows a recorded quote in its context and can check it again
against the stored document. People with the reviewer, policy owner or admin role can confirm or
reject a finding, or send it to a policy owner; anyone who can see it can comment. A review is
added beside the finding, which never changes. The Review page is the review queue (below):
statements, links and findings still waiting, each with its quote in place.

The sign-in token is kept in the tab's session storage, so it ends when the tab closes or after
`OPENEPI_SESSION_HOURS`. The page may load scripts and call the API only on its own origin, and
it may not be framed.  To work on the app itself, see `frontend/` (`npm ci`, `npm run dev` with the API on port
8000, `npm test`); `npm run api-types` regenerates its types from the API's own schema.

### Tokens for scripts and agents

Give a script or an AI agent a token that can do less than you can, and that expires:

```sh
curl -s -X POST localhost:8080/v1/tokens -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"name": "nightly export", "expires_in_days": 30, "roles": ["reader"], "access_groups": ["hr"]}'
curl -s localhost:8080/v1/tokens -H "$AUTH"                     # your tokens, never the secrets
curl -s -X DELETE "localhost:8080/v1/tokens/$TOKEN_ID" -H "$AUTH"  # revoke one
```

A token made this way always expires (at most `OPENEPI_TOKEN_MAX_DAYS`, default 90) and may not
outlive the token that made it. Its roles and access groups must be ones you have on that
request; leave them out to get exactly what you have now. So a limited token can only make
tokens as limited, or more. Limits are applied at every request and only ever narrow: if you lose
a role or a group, every token of yours loses it too. Operators can do the same with
`openepi token create ... --role reader --group hr --expires-days 30` and see a principal's
tokens with `openepi token list`. Revoking a token does not revoke tokens it made; `openepi token
revoke` revokes all of a principal's tokens. Work already queued (such as a URL fetch) runs with
the principal's own access, after the request that queued it was checked with the token's.

### Using Open Policy Agent (optional)

OpenEPI works with or without [Open Policy Agent](https://www.openpolicyagent.org/) (OPA).
Without it, roles and access groups decide access, as described above. With
`OPENEPI_OPA_URL` set, every authenticated API request also asks OPA for a decision, after
OpenEPI's own checks have identified the caller and before anything is read or changed. OPA can
only take access away:

- `allow: false` refuses the request (403, with OPA's `reason` if it gives one);
- `roles` and `access_groups`, when present, narrow the caller's roles and groups for that
  request (by group id or slug). Row-level security then applies the narrowed groups. Names the
  caller does not already have are ignored, so OPA can never widen access.

If OPA cannot be reached, times out or returns no usable decision, the request is refused
(503). The health endpoint never asks OPA. The API token is never sent to OPA. Operator commands
(`openepi ...`) and background jobs are not checked by OPA.

OpenEPI queries `POST /v1/data/openepi/authz` (change it with `OPENEPI_OPA_POLICY_PATH`) with
this input:

```json
{
  "action": "get_source",
  "method": "GET",
  "route": "/v1/sources/{source_id}",
  "path": "/v1/sources/2b1e...",
  "path_params": {"source_id": "2b1e..."},
  "query": {"as_of": ["2025-01-01"]},
  "principal": {"id": "...", "org_id": "...", "handle": "agent", "kind": "service",
                "roles": ["reader"], "access_groups": [{"id": "...", "slug": "hr"}]}
}
```

Actions are the API operation names: `me`, `create_source`, `list_sources`, `get_source`,
`upload_document`, `fetch_document`, `refetch_document`, `list_documents`, `get_document`,
`list_versions`, `get_version`, `update_version`, `list_provisions`, `get_text`, `search`,
`create_evidence`, `get_evidence`, `verify_evidence`, `list_evidence`, `get_job`,
`version_references`, `referenced_by`, `reference_problems`, `defined_terms`,
`dated_statements`, `term_problems`, `version_injection_flags`, `injection_problems`,
`update_source`, `list_model_calls`, `model_usage`, `extract_statements`, `version_statements`, `version_changes`,
`create_assessment`, `get_assessment`, `create_review`, `review_history`, `list_reviews`.

[`deploy/opa/authz.rego`](deploy/opa/authz.rego) is an example: service accounts (automation
and AI agents) may read but not change documents, never act as administrators, and never see
the `hr-confidential` group. To try it, run `docker compose --profile opa up -d` and set
`OPENEPI_OPA_URL=http://opa:8181` in `.env`. Then replace the example with your own policy.
`OPENEPI_OPA_TOKEN` is sent as a bearer token if your OPA requires one.

Evidence pins exact words to an exact place in an exact version. Cite by quote (typography
such as curly quotes, dashes and line breaks is ignored, but the words must occur exactly
once) or by character span, then verify at any time:

```sh
curl -s -X POST localhost:8080/v1/evidence -H "$AUTH" -H 'content-type: application/json' \
     -d '{"version_id": "<version id>", "quote": "Records must be kept for seven years."}'
curl -s localhost:8080/v1/evidence/<evidence id> -H "$AUTH"            # quote, location, context
curl -s "localhost:8080/v1/evidence/<evidence id>/verify?as_of=2025-01-01" -H "$AUTH"
```

Verification re-checks that the quote is still the text at the span, that the text and the
stored file still match their SHA-256 hashes, and that the version was in effect on the
date asked about. `verified` says the words are really there; it does not say that any claim
built on them is correct.

A dataset manifest (YAML) lists public documents to fetch into a source, optionally pinned
by SHA-256 so a changed publication is reported instead of silently stored. The format is
described in `backend/src/openepi/infra/datasets.py`.

```sh
docker compose run --rm -v "$PWD/manifest.yaml:/m.yaml:ro" api \
  openepi dataset fetch /m.yaml --org example --as admin
```

Other operator commands: `openepi group add`, `openepi principal add` (people or service
identities such as AI agents, with roles and access groups), `openepi principal password` and
`openepi principal unlock`, `openepi token create`, `openepi token list` and
`openepi token revoke`. Run `openepi --help` inside the container for details.

The API documentation is served at <http://localhost:8080/v1/docs>. Uploaded files are kept
in the `files` volume, named by their SHA-256; back it up together with the database.

### Benchmarks

[`benchmarks/`](benchmarks/README.md) holds labelled suites. The first, SYN-MUNI, runs
without a model and checks ingestion, retrieval, versions, access control and
cross-references against the bars in the evaluation strategy; CI runs it on every pull
request.

### Develop and test without Docker

```sh
cd backend
uv sync
uv run ruff check . && uv run mypy && uv run lint-imports
uv run pytest      # database tests are skipped unless OPENEPI_TEST_DATABASE_URL is set
OPENEPI_TEST_DATABASE_URL=postgresql://user:pass@localhost:5432/openepi_test uv run pytest
```

Database tests drop and recreate the `public` schema of the database they are given, so
only point them at a disposable database.

## Project status

| Milestone | Scope | Status |
|---|---|---|
| M1 Evidence spine | Versioned ingestion, provisions, access-controlled search, verifiable evidence, deterministic cross-references | Done |
| M2 Structured intelligence | Statement extraction, relationships, cited assessments, review API, first benchmark vs RAG | Done (the comparison with a real model is still to run) |
| M3 Reviewable MVP | Potential conflicts, OIDC, web UI, offline verifier, release criteria | In progress: web app done (sign-in, assessments, sources, evidence, review queue) |

## Licence

- Code: [GNU AGPLv3](LICENSE) (`AGPL-3.0-only`).
- Documentation and synthetic fixtures: [CC-BY-4.0](LICENSES/CC-BY-4.0.txt).
- Client SDKs and connectors will be released under Apache-2.0 in a separate repository.

Per-file licensing follows the [REUSE](https://reuse.software) specification.

## Contributing

External contributions are **not yet accepted**. A contributor agreement is being prepared.
See [CONTRIBUTING.md](CONTRIBUTING.md). Report security issues as described in
[SECURITY.md](SECURITY.md).
