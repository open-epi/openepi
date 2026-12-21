# 11. Optional Open Policy Agent, which can only narrow access

Date: 2026-12-20 · Status: accepted (D-25)

## Context
Some organizations manage access centrally with Open Policy Agent (OPA) and want OpenEPI to
follow those policies. Others do not run OPA and must not need it. OpenEPI already enforces
access twice: role checks in the API and access groups through Postgres row-level security.

## Decision
- OPA is optional. With `OPENEPI_OPA_URL` unset nothing changes, and no OPA call is made.
- With OPA configured, every authenticated API request asks OPA once
  (`POST /v1/data/<OPENEPI_OPA_POLICY_PATH>`, default `openepi/authz`). The input holds the
  operation name, method, route, path and query parameters, and the principal (id,
  organization, handle, kind, roles, and access groups with slugs). It never holds the API token.
- OPA can only narrow access. `allow: false` refuses the request. `roles` and `access_groups`
  are intersected with what the principal already has, and the narrowed groups go to row-level
  security, so data visibility follows OPA without a call per row. OPA can never grant a role or
  a group.
- OpenEPI fails closed. Unreachable, timeout, an HTTP error, an undefined result or a malformed
  result means the request is refused with 503. There is no fail-open switch.
- OPA runs as a separate service (Apache-2.0); no Python dependency is added. Docker Compose
  offers it under the `opa` profile, with an example policy in `deploy/opa` that CI tests with
  `opa test` and runs against the API.

## Consequences
- Each request makes one more local network call while OPA is on (default timeout 2 seconds).
- The operation names (FastAPI route names) become part of the public contract. Renaming
  one is a breaking change for policies and must be noted in the changelog.
- Operator commands and background jobs are not checked by OPA. Jobs run on behalf of requests
  that OPA has already allowed.
- Per-document or per-provision decisions in OPA are out of scope. Data-level control stays
  with access groups, which OPA can narrow.
