# 2. Modular monolith: one Python codebase, API and worker processes

Date: 2026-12-16 · Status: proposed

## Context
One developer; small corpora per install (10²–10⁴ documents); self-hosting must be simple;
untrusted files must not be parsed in the request path.

## Decision
One Python package (`openepi`) deployed as two processes from one image: `api` (FastAPI)
and `worker` (jobs from a Postgres queue). Internal modules (`core`, application services,
`infra` ports) have enforced import rules (import-linter in CI). `core` has no I/O.

## Alternatives considered
Microservices (operational cost, no scaling need); serverless (hurts self-hosting);
single process (parsing untrusted files in the API).

## Consequences
Simple deployment and debugging. Module boundaries must be policed by tooling, not by
network hops. Extraction into services later is possible along the same seams.

## Reversibility
Moderate: boundaries are designed to allow splitting.
