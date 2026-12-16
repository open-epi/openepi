# 4. Evidence contract: models cite by ID; code resolves and verifies

Date: 2026-12-16 · Status: proposed

## Context
RAG systems fabricate or misattribute citations. OpenEPI requires evidence that is
independently inspectable and never fabricated.

## Decision
Every model prompt that may produce citations receives candidate records with opaque IDs.
The model may only cite those IDs. Code resolves IDs to `(document_version, span, quote)`
evidence and verifies quote integrity, source hash and temporal validity. Citations to IDs
not in context are rejected. Items whose evidence fails verification are removed or the
outcome is downgraded by code. Evidence records are immutable and point at immutable,
content-addressed document versions.

## Consequences
Near-elimination of fabricated citations; slightly more complex prompt assembly; the model
cannot quote text that was not retrieved (desired).
