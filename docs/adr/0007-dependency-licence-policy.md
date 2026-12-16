# 7. Dependency licence policy: permissive (and reviewed LGPL) only in the core

Date: 2026-12-16 · Status: proposed

## Context
The contributor agreement keeps the project's future licensing options open. The project
cannot relicense third-party copyleft code, so copyleft dependencies would close them.

## Decision
Core dependencies must be on the allow-list (MIT, BSD, Apache-2.0, ISC, PSF, PostgreSQL,
Zlib; MPL-2.0 and LGPL by review). GPL, AGPL, SSPL, BUSL and non-commercial licences are
denied. CI enforces the list; SBOM per release; model weights inventoried manually.

## Consequences
Rules out PyMuPDF, ParadeDB pg_search and Neo4j Community in the core.
