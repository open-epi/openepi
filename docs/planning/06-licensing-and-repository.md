# 06 — Licensing and repository architecture

Status: **Draft for maintainer and legal review** · Date: 2026-12-16

> **Engineering input to legal review, not legal advice.** This document proposes
> structures and lists questions. It does not draft licence or contributor-agreement text.
> Items marked **[LEGAL]** need review by counsel with open-source licensing experience.

## 1. Licensing

| Component | Licence |
|---|---|
| OpenEPI core (server, worker, UI, migrations, evaluation harness) | GNU AGPLv3 — `AGPL-3.0-only` recommended (D-09a) |
| SDKs, API clients, OpenAPI spec, offline verifier, connector SDK, MCP adapter | Apache-2.0 |
| Connectors and integration libraries | Apache-2.0 |
| Documentation and synthetic fixtures | CC-BY-4.0 (D-12) |

Why AGPLv3 for the core: OpenEPI is a network service. AGPL §13 ensures that anyone who
offers a modified OpenEPI to users over a network also offers those users the modified
source, keeping improvements open. Why Apache-2.0 for clients and connectors: applications
and agents that *call* OpenEPI should be free to use any licence, so the code they embed is
permissive.

`-only` vs `-or-later`: `-only` keeps the licence fixed to the text the project chose;
`-or-later` lets future FSF versions apply. Recommend `-only` **[LEGAL]**.

## 2. Ownership and contributions

The project should be able to change or extend its licensing in the future (for example,
to move to a later AGPL version or to grant additional permissions). That is only possible
if the copyright holder can license **all** of the core's code. Therefore:

- Contributions are accepted only under a contributor agreement (§5).
- Core dependencies must be under licences the project could redistribute under other
  terms: permissive or reviewed LGPL; no GPL/AGPL dependencies in the core (04 intro,
  ADR 0007).
- Copyright and licensing of AI-assisted code is unsettled in several jurisdictions;
  counsel should advise on its effect on enforcement **[LEGAL]**.

Directory layout, separate repositories, HTTP boundaries and package boundaries are
engineering conveniences. **None of them, alone, establishes that two pieces of software
are legally independent works.** Counsel must confirm each boundary below.

## 3. Licensing boundaries

```mermaid
flowchart TB
  subgraph AGPL["AGPLv3 — repo: openepi"]
    Core["openepi server<br/>(api, worker, domain, migrations, UI, eval harness)"]
    Fixtures["synthetic fixtures<br/>(CC-BY-4.0)"]
  end
  subgraph Apache["Apache-2.0 — repo: openepi-sdk"]
    PyClient["openepi-client (Python)"]
    TSClient["@openepi/client (TypeScript)"]
    Spec["OpenAPI spec + JSON Schemas"]
    Verify["openepi-verify (offline verifier CLI)"]
    ConnSDK["openepi-connector-sdk"]
    MCP["openepi-mcp (MCP adapter over REST)"]
  end
  subgraph ApacheConn["Apache-2.0 — repo: openepi-connectors (later)"]
    SP["sharepoint"]
    GD["google-drive"]
    WEB["web-crawler"]
  end
  subgraph Any["Any licence — third parties"]
    Apps["Applications, agents, other products"]
  end

  PyClient -- HTTP --> Core
  TSClient -- HTTP --> Core
  MCP -- uses --> PyClient
  ConnSDK -- HTTP --> Core
  SP --> ConnSDK
  GD --> ConnSDK
  Apps -- "HTTP / SDK / MCP" --> Core
```

Key properties:

1. **Nothing outside the core imports AGPL code.** The SDK, verifier, connector SDK and MCP
   adapter are written against the published OpenAPI spec, not core modules. The spec lives
   in the Apache repo and is vendored into core with SPDX headers (REUSE spec).
2. **Connectors run out of process** and push to the ingestion API (ADR 0006).
3. **The web UI is part of the core** and uses only the public API via the generated
   TypeScript client.
4. **Real policy documents are not bundled** (§6).

## 4. Questions about the boundaries **[LEGAL]**

1. Is an application that calls OpenEPI only over its public REST API, and is deployed
   alongside it (same compose file, same VM), a separate work? Which packaging practices
   strengthen that position?
2. If an in-process extension mechanism (e.g. Python entry points) is added later, are
   third-party plugins combined works? Until answered, don't ship one.
3. Is vendoring the Apache-licensed OpenAPI spec into the AGPL repo fine with SPDX per-file
   headers?
4. Trademark: clearance of "OpenEPI" given the existing OpenEpi epidemiology project
   (01 §4); trademark policy for forks.
5. Export controls for distribution of AI-related software — likely low risk; confirm.

## 5. Contributor agreement requirements **[LEGAL]**

A DCO (Developer Certificate of Origin) certifies the right to contribute but does **not**
grant the copyright holder relicensing rights. Requirements for counsel to turn into a
contributor licence agreement (or assignment):

1. Perpetual, worldwide, irrevocable, royalty-free licence to use, modify, sublicense and
   relicense the contribution (or assignment of copyright).
2. Patent licence from the contributor covering the contribution.
3. Representation that the contributor has the right to contribute (employer consent where
   needed); individual and corporate variants.
4. A public commitment that contributions will remain available under an OSI-approved
   licence (D-09b).
5. Moral rights waiver or non-assertion where applicable (relevant in Canada).
6. Machine-verifiable signing (CLA bot) before a PR can merge.

Until the agreement exists: **no external contributions are accepted**. The repository can
be public with that stated in `CONTRIBUTING.md`.

For the Apache-2.0 SDK repo, counsel may decide that Apache-2.0 "inbound = outbound" is
enough.

## 6. Demonstration data and redistribution

- Canada.ca terms allow non-commercial reproduction with attribution but **prohibit
  reproduction for commercial redistribution without written permission**. A public
  repository may be redistributed by anyone, including commercially, so bundling those
  documents is not safe **[LEGAL]**.
- Therefore: do **not** commit Government of Canada documents. Ship
  `datasets/canada-tbs/manifest.yaml` (URLs, titles, expected SHA-256, retrieval date) and a
  fetch script that downloads, verifies and ingests them. A hash change means the page was
  updated, which is itself a versioning test.
- Synthetic fixtures are original work, CC-BY-4.0, labelled "Synthetic — not real policy" in
  file names, metadata and UI.

## 7. Dependency licensing controls

| Control | Tool (candidate) | When |
|---|---|---|
| Per-file licence headers (SPDX) and repo compliance | REUSE spec + `reuse lint` | CI, every PR |
| Python dependency licences | `pip-licenses` against an allow-list | CI, every PR |
| JS dependency licences | `license-checker` (or equivalent) | CI |
| SBOM | CycloneDX | each release |
| Vulnerabilities | `pip-audit`, `npm audit`, Dependabot/Renovate, Trivy on images | CI + weekly |
| Model weights used in demos | manual entry in `docs/dependencies.md` | when chosen |

**Allow-list** (core): MIT, BSD-2/3, Apache-2.0, ISC, PSF, PostgreSQL, Zlib, MPL-2.0
(review), LGPL-2.1/3.0 (dynamic linking, unmodified; review).
**Deny-list** (core): GPL-*, AGPL-*, SSPL, BUSL, Elastic, Commons Clause, non-commercial
licences, unlicensed code.
**SDK/connector repos**: same allow-list minus LGPL.

Known flags: `psycopg` (LGPL-3.0 — acceptable, noted); PyMuPDF (AGPL — blocked); ParadeDB
`pg_search` (AGPL — blocked); Neo4j Community (GPLv3 — blocked); Docling model weights
(check per model).

## 8. Repository structure

**Two repositories at launch** (plus connectors later), one licence per repo:

| Repo | Licence | Contents |
|---|---|---|
| `open-epi/openepi` | AGPL-3.0-only (code), CC-BY-4.0 (docs & fixtures) | server, web UI, migrations, eval harness, dataset manifests, deploy |
| `open-epi/openepi-sdk` | Apache-2.0 | OpenAPI spec, Python + TS clients, verifier CLI, connector SDK, MCP adapter |
| `open-epi/openepi-connectors` (later) | Apache-2.0 | community connectors |

### Layout of `openepi`

```text
openepi/
├── README.md
├── LICENSE                      # AGPL-3.0 text (verbatim from FSF)
├── LICENSES/                    # REUSE: every licence used, verbatim
├── CONTRIBUTING.md              # contributions not yet accepted (until CLA)
├── CODE_OF_CONDUCT.md           # Contributor Covenant
├── SECURITY.md                  # private disclosure process
├── CHANGELOG.md                 # Keep a Changelog format
├── REUSE.toml
├── docker-compose.yml
├── .env.example
├── backend/
│   ├── pyproject.toml
│   ├── src/openepi/
│   │   ├── core/                # domain: model, evidence, contracts (no I/O)
│   │   ├── ingestion/ extraction/ retrieval/ relationships/
│   │   ├── assessment/ quality/ review/ verification/
│   │   ├── infra/               # store, blobs, llm, jobs, audit, authz, parsers, connectors
│   │   ├── api/                 # FastAPI app, /v1
│   │   ├── worker/
│   │   ├── prompts/             # versioned prompt definitions (YAML) + JSON schemas
│   │   └── migrations/          # plain SQL, ordered
│   └── tests/ (unit/ integration/ security/ contract/)
├── web/                         # React + TypeScript (Vite) static SPA
├── evaluation/ (harness/ benchmarks/ baselines/)
├── datasets/
│   ├── canada-tbs/manifest.yaml # URLs + hashes; no documents committed
│   ├── synthetic-municipality/
│   └── synthetic-adversarial/
├── scripts/  deploy/
├── docs/ (planning/ adr/ architecture/ api/ operations/ security/ evaluation/)
└── .github/ (ISSUE_TEMPLATE/, PULL_REQUEST_TEMPLATE.md, workflows/, CODEOWNERS)
```

## 9. Outstanding legal questions

| # | Question |
|---|---|
| L1 | Copyright holder of OpenEPI (which person or entity) and assignment of maintainers' own work to it. |
| L2 | Any employment or contracting agreement that could claim maintainers' work on OpenEPI. |
| L4 | AGPL-3.0-only vs -or-later. |
| L5 | CLA vs copyright assignment; corporate CLA; moral rights in Canada. |
| L6 | Separateness of applications integrated over HTTP. |
| L8 | Redistribution of Government of Canada (and other) public documents; use of fetched copies in demos and benchmarks. |
| L9 | Trademark clearance for "OpenEPI"; trademark policy. |
| L10 | Copyright and licensing of AI-assisted code. |
| L12 | Licences of model weights used in demos or recommended defaults. |
