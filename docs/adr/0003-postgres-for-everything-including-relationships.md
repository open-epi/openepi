# 3. PostgreSQL (+ pgvector) for data, search, jobs, audit and relationships

Date: 2026-12-16 · Status: proposed

## Context
Need transactional consistency between versions, evidence, reviews and audit; hybrid
search; a job queue; relationship traversal of 1–3 hops; database-enforced access control.

## Decision
PostgreSQL 17 with pgvector is the only data service. Relationships are an edge table
queried with recursive CTEs. Keyword search uses built-in full-text search. Row-level
security provides a second layer of access-group enforcement.

## Alternatives considered
Graph DB (Neo4j: GPLv3 Community, second system, separate ACLs); Apache AGE (viable later);
separate vector DB (Qdrant: not needed at this scale); ParadeDB pg_search (AGPL, blocks
relicensing).

## Consequences
One service to run, secure and back up. Revisit graph storage only on measured query needs.

## Reversibility
Relationship and retrieval access sit behind ports; storage can change without API change.
