# 6. Extensions, connectors and other products integrate out of process

Date: 2026-12-16 · Status: proposed (legal review required)

## Context
OpenEPI core is AGPLv3; SDKs/connectors are Apache-2.0; third parties may build products
under other licences on top of OpenEPI. Directory
or package separation alone does not make works legally independent.

## Decision
No in-process plugin loader in the MVP. Connectors, other products and integrations
use the public REST API, webhooks and the Apache-2.0 client/connector SDK, which are written
against the OpenAPI specification and never import core code.

## Consequences
Clearer licensing posture (subject to counsel, see planning/06 §4); some extra latency and
API surface work; a stable API becomes a first-class requirement.
