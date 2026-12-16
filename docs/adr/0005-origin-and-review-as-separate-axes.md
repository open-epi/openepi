# 5. Epistemic status: `origin` and `review_state` are separate; decisions are human-only

Date: 2026-12-16 · Status: proposed

## Context
OpenEPI must distinguish source information, AI extraction, AI inference, AI interpretation,
human-reviewed findings and human-approved decisions, and forbids presenting AI output as
authoritative.

## Decision
Every reviewable record has an immutable `origin` (source_text, deterministic, ai_extracted,
ai_inferred, ai_interpretation, human_authored) and a derived `review_state` from an
append-only `review` table. "Organizational decision" authority can only come from a review
with `decision_authority=true` by a principal holding the policy-owner role. Database CHECK
constraints tie origins to actor types.

## Consequences
"AI-inferred, human-confirmed" is representable without losing history. Responses display
computed authority levels.
