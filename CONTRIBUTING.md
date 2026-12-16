# Contributing to OpenEPI

Thank you for your interest in OpenEPI.

## Current status: contributions are not yet accepted

OpenEPI is pre-alpha. Pull requests from outside the maintainer team **cannot be merged
yet**, because the contributor agreement that contributions will be accepted under is
still being prepared. Pull requests opened before then will be closed without review, so
please don't put work into one yet.

You can already help by:

- opening issues for bugs, questions and ideas;
- commenting on the planning documents in [`docs/planning/`](docs/planning/README.md);
- reporting security issues privately, as described in [SECURITY.md](SECURITY.md).

This file will be updated when contributions open.

## Scope

OpenEPI tells you what policies say, how they relate, what they require of a situation, and
how sure it is. It does **not** decide, enforce, route, score or schedule. Proposals for
intake forms, approval workflows, runtime enforcement or generic chat are out of scope. See
[the product boundaries](docs/planning/02-product-definition.md#6-product-boundaries).

## Ground rules for maintainers (and later, contributors)

- Write original code only. Copy no code from other codebases. Third-party code enters only
  as a declared dependency under an allowed licence (see
  [ADR 0007](docs/adr/0007-dependency-licence-policy.md)).
- Never commit real organizational documents, secrets or personal information. Public policy
  documents are fetched by manifest, not committed.
- Every change that affects the API, data model or a security property comes with tests.
- Consequential technical decisions get an ADR in [`docs/adr/`](docs/adr/).
- Follow the [Code of Conduct](CODE_OF_CONDUCT.md).
