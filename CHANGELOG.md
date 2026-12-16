# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project will use
[Semantic Versioning](https://semver.org/) from its first release.

## [Unreleased]

### Added

- Planning documents, decision log and initial architecture decision records.
- Project governance files: licence, contributing guide, code of conduct, security policy.
- Engineering foundation (M1, part 1): Python package with configuration, ordered SQL
  migrations with checksums and an advisory lock, organizations, principals and access
  groups, an append-only audit log whose origin labels are tied to the kind of actor by the
  database, a Postgres job queue with retries, backoff and stale-job recovery, a worker,
  the `/v1/health` endpoint with security headers, Docker Compose with Caddy, and CI
  (lint, types, module boundaries, licence allow-list, vulnerability audit, tests, REUSE,
  secret scan, image build).
