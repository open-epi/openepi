# Security policy

## Supported versions

OpenEPI is pre-alpha. There are no releases yet and no supported versions. Do not use it
with confidential documents.

## Reporting a vulnerability

Please **do not open a public issue** for security problems.

Report vulnerabilities privately through GitHub:
**Security → Report a vulnerability** on this repository
(<https://github.com/open-epi/openepi/security/advisories/new>).

Please include what you found, how to reproduce it, and the impact you expect. We aim to
acknowledge reports within 5 business days. We will keep you informed while we work on a
fix and credit you when it is published, unless you prefer otherwise.

## Areas of particular interest

- Leakage of documents or derived records across access groups
- Prompt injection through ingested documents that changes outcomes or citations
- Parser exploits (malformed PDF, DOCX, HTML)
- Server-side request forgery through URL ingestion
- Tampering with evidence, reviews or the audit log

The threat model is in [docs/planning/07-security-threat-model.md](docs/planning/07-security-threat-model.md).
