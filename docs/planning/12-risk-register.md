# 12 — Risk register

Status: **Draft** · Date: 2026-12-16 · Likelihood / Impact: H / M / L

| # | Category | Risk | L | I | Mitigation |
|---|---|---|---|---|---|
| R1 | Licensing | Unclear ownership of code or contributions closes future licensing options | M | H | Contributor agreement before external contributions; provenance in git history; legal review L1–L2 |
| R2 | Product | **OpenEPI does not measurably beat RAG**, so it has no differentiation | M | H | Baseline comparison from M2; Day-60 decision point; invest in structure and verification over features |
| R3 | Capacity | Small maintainer team; broad scope | H | H | Strict MVP cuts (01 §2); one milestone at a time |
| R4 | Security | **Prompt injection via ingested documents** propagates to downstream agents | H | H | Layered controls (07 §5); no tools for the model; adversarial benchmark gate |
| R5 | Security | **Cross-access-group leakage** through derived records or corpus-wide analyses | M | H | Visibility inheritance + row-level security + S1 suite |
| R6 | Brand | **Name collision** with the OpenEpi epidemiology toolkit | H | M | Clearance search (L9); alternatives ready |
| R7 | Legal | **Redistribution of public documents** | H | M | Fetch-by-manifest, no bundling (06 §6) |
| R8 | Product | Scope creep into intake, enforcement or workflow tooling | M | M | 02 §6 rule of thumb in CONTRIBUTING and PR template |
| R9 | AI quality | Local models too weak for statement extraction | M | M | Evaluate early; strong deterministic paths; hosted models allowed per install with controls |
| R10 | AI quality | False conflicts and gaps damage reviewer trust | H | M | Deterministic checks first; "potential" labelling; precision bars |
| R11 | Supply chain | Dependency licence contamination (AGPL/GPL) or vulnerable dependencies | M | M | Allow-list and audits in CI from day one |
| R12 | Adoption | AGPL deters some adopters | M | L–M | Apache SDKs mean client apps are unaffected; explain clearly |
| R13 | Community | CLA deters contributors | M | L | Public commitment that contributions stay open; clear docs |
| R14 | Liability | Users treat outputs as authoritative decisions | M | H | Authority notices, outcome vocabulary, review states, README limitations |
| R15 | Data | Retention and deletion conflict with immutability and audit | M | M | Purge with tombstones (D-14) |
| R16 | Technical | HTML and PDF parsing fidelity on real policy sites | M | M | Fidelity metric; per-site selectors; Docling option |
