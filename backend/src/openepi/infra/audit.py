# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Append-only audit log. The database refuses updates and deletes (migration 0001)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

from openepi.core.provenance import ActorType, Origin, check_origin
from openepi.infra.db import Conn


@dataclass(frozen=True)
class Actor:
    type: ActorType
    id: str
    model: str | None = None
    prompt_version: str | None = None

    def __post_init__(self) -> None:
        if not self.id:
            raise ValueError("actor id must not be empty")
        if self.type is ActorType.AI and not self.model:
            raise ValueError("an AI actor must name its model")


SYSTEM = Actor(ActorType.SYSTEM, "system")


@dataclass(frozen=True)
class AuditEvent:
    action: str
    subject_type: str
    subject_id: str
    origin: Origin | None = None
    data: dict[str, Any] = field(default_factory=dict)


def record(conn: Conn, org_id: UUID, actor: Actor, event: AuditEvent) -> int:
    """Write one audit event and return its id."""
    if event.origin is not None:
        check_origin(event.origin, actor.type)
    row = conn.execute(
        """INSERT INTO audit_event
               (org_id, actor_type, actor_id, action, subject_type, subject_id,
                origin, model, prompt_version, data)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
           RETURNING id""",
        (
            org_id,
            actor.type.value,
            actor.id,
            event.action,
            event.subject_type,
            event.subject_id,
            event.origin.value if event.origin else None,
            actor.model,
            actor.prompt_version,
            Jsonb(event.data),
        ),
    ).fetchone()
    assert row is not None
    return int(row["id"])
