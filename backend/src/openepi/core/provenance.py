# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Who or what produced a record, and with which epistemic status.

See docs/adr/0005-origin-and-review-as-separate-axes.md. The same rules are enforced by
CHECK constraints in the database; this module is the single place the application reads
them from, so the two can be tested against each other.
"""

from __future__ import annotations

from enum import StrEnum


class ActorType(StrEnum):
    USER = "user"
    AI = "ai"
    SYSTEM = "system"


class Origin(StrEnum):
    SOURCE_TEXT = "source_text"
    DETERMINISTIC = "deterministic"
    AI_EXTRACTED = "ai_extracted"
    AI_INFERRED = "ai_inferred"
    AI_INTERPRETATION = "ai_interpretation"
    HUMAN_AUTHORED = "human_authored"
    HUMAN_REVIEWED = "human_reviewed"
    HUMAN_DECISION = "human_decision"


ALLOWED_ACTOR: dict[Origin, ActorType] = {
    Origin.SOURCE_TEXT: ActorType.SYSTEM,
    Origin.DETERMINISTIC: ActorType.SYSTEM,
    Origin.AI_EXTRACTED: ActorType.AI,
    Origin.AI_INFERRED: ActorType.AI,
    Origin.AI_INTERPRETATION: ActorType.AI,
    Origin.HUMAN_AUTHORED: ActorType.USER,
    Origin.HUMAN_REVIEWED: ActorType.USER,
    Origin.HUMAN_DECISION: ActorType.USER,
}


def check_origin(origin: Origin, actor_type: ActorType) -> None:
    """Raise ValueError if this actor may not produce a record with this origin.

    In particular, AI output can never be labelled as a human review or decision.
    """
    expected = ALLOWED_ACTOR[origin]
    if actor_type is not expected:
        raise ValueError(
            f"origin {origin.value!r} requires actor type {expected.value!r}, not {actor_type.value!r}"
        )
