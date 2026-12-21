# 12. Guardrails around every model call

Date: 2026-12-21 · Status: accepted (D-26). New sources allow any configured model by default (maintainer decision, 2026-12-21)

## Context
ADR 0008 and 0009 promise that sources can forbid external models, and that this exists before
any feature sends document text to a model. The threat model (07 §5) asks for document text to
be fenced as data, and planning documents 04 §7 and 05 §7 ask for a prompt registry, a budget
guard and a `model_call` record for every call. The next M2 features (statement extraction,
relationships, assessments) all call a model, so these guardrails come first.

## Decision
- Every feature calls a model through one function, `ModelGuard.run`, never through an adapter
  directly. Before anything is sent:
  - **Source rule.** Each source has `model_use`: `any` (any configured model), `self_hosted`
    (only a model the operator declared self-hosted) or `none` (no model reads its text). If any
    source of the included text refuses, or cannot be found, nothing is sent. Only an
    `openai_compatible` endpoint can be declared self-hosted (`OPENEPI_LLM_SELF_HOSTED=true`);
    every other provider, and an undeclared endpoint, counts as external. Administrators change a
    rule with `PATCH /v1/sources/{id}`; the change is audited. New sources take
    `OPENEPI_SOURCE_MODEL_USE_DEFAULT` unless their creator says otherwise.
  - **Budget.** Optional monthly limits per organization in tokens and in estimated spend
    (operator-supplied prices; the project does not hard-code any vendor's prices). Checked before
    each attempt. Concurrent calls can overshoot by what is already in flight.
- **Prompt registry.** A prompt is code: an id, a version, instructions and a Pydantic output
  model with `extra="forbid"`. Its SHA-256 covers instructions, fencing rules and schema;
  registering different content under a used version is refused.
- **Fencing.** Document text goes only into the user message, inside data blocks whose tag has a
  random suffix drawn per call. The system prompt says block contents are material, never
  instructions.
- **Schema check.** The answer must parse as the prompt's output model. One repair attempt is
  allowed; then the call fails.
- **Log.** Each attempt, and each refusal by the guardrails, is one append-only `model_call` row:
  actor, job, prompt ref and hash, attempt, provider, external or not, requested and serving
  model, source ids, input record refs, tokens, cost estimate, latency, outcome and a short
  detail. Never prompt, document or answer text. Administrators read it through
  `GET /v1/model-calls` and `GET /v1/model-usage`; a SECURITY DEFINER function lets the budget
  count calls by people who cannot read the log, for their own organization only.

## Consequences
- A feature cannot forget the source rule or the log, because there is no other entry point.
  The adapters remain public for the `openepi llm check` connectivity test, which sends no
  document text.
- Log rows written inside a request transaction roll back with it. Model work therefore runs in
  worker jobs, whose connections commit each row at once.
- The self-hosted declaration is the operator's statement; OpenEPI cannot verify where an
  endpoint runs.
