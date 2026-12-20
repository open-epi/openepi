# 8. Local/self-hosted model by default; external providers opt-in

Date: 2026-12-16 · Status: default provider superseded by [ADR 0009](0009-model-provider-choice.md); the rest stands

## Context
Policies can be confidential; data sovereignty and vendor neutrality are principles.

## Decision
The default configuration targets an OpenAI-compatible local server (LM Studio, Ollama,
vLLM, llama.cpp). Hosted providers (including Anthropic natively) are enabled explicitly per
install; sources can forbid external models. Every call records provider and model.

## Consequences
Evaluation must qualify at least one locally runnable model per release. Out-of-the-box
quality may be lower than with frontier hosted models; this is documented, not hidden.
