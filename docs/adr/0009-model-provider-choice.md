# 9. Operator-chosen model provider, Claude by default

Date: 2026-12-20 · Status: accepted (D-23)

## Context
ADR 0008 made a local model the default. The maintainers want the best available quality
while the product takes shape, and want every install to be able to pick its own provider:
Claude, OpenAI, Google Gemini, or a local model.

## Decision
- One small interface (`openepi.infra.llm.LLMClient`) with two adapters:
  - Claude through Anthropic's official Python SDK (`anthropic`, Apache-2.0). Adaptive
    thinking, an explicit effort level (default `high`), JSON Schema structured outputs, and a
    check of `stop_reason` for refusals. On models that support it, Anthropic's server-side
    refusal fallback (beta `server-side-fallback-2026-07-01`, `fallbacks: "default"`) is on;
    `OPENEPI_LLM_REFUSAL_FALLBACKS=false` turns it off. Each answer records which model served it.
  - Any OpenAI-style `/chat/completions` endpoint over the standard library: OpenAI, Gemini's
    OpenAI-compatible endpoint, AI gateways, and local servers (Ollama, vLLM, llama.cpp,
    LM Studio).
- `OPENEPI_LLM_PROVIDER` = `anthropic` (default) | `openai` | `gemini` | `openai_compatible` |
  `none`. Claude defaults to `claude-opus-5-5`; other providers need `OPENEPI_LLM_MODEL`
  set explicitly, so the project does not hard-code another vendor's model names.
- Keys come only from environment variables (`OPENEPI_LLM_API_KEY`; for Claude, also the
  SDK's own `ANTHROPIC_API_KEY` or an `ant auth login` profile). They are never logged.
- Embeddings remain configured separately (D-22): Anthropic offers no embedding model.

## Consequences
- With the default provider, prompts that include policy text go to Anthropic once a key is
  configured. Installs that cannot send policies outside choose a local model or `none`.
  Per-source rules that forbid external models are still to be built, before any feature
  sends document text to a model.
- One more runtime dependency (the `anthropic` SDK and its small closure, all on the
  licence allow-list).
- Evaluation still qualifies at least one locally runnable model per release (from ADR 0008).
- The OpenAI and Gemini presets are tested against a local stand-in server only; their
  endpoints and parameter names must be confirmed with real keys before a release.
