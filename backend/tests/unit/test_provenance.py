# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
import pytest

from openepi.core.provenance import ALLOWED_ACTOR, ActorType, Origin, check_origin


def test_every_origin_has_exactly_one_actor_type() -> None:
    assert set(ALLOWED_ACTOR) == set(Origin)


@pytest.mark.parametrize("origin", [Origin.HUMAN_REVIEWED, Origin.HUMAN_DECISION, Origin.HUMAN_AUTHORED])
def test_ai_can_never_produce_a_human_record(origin: Origin) -> None:
    with pytest.raises(ValueError, match="requires actor type 'user'"):
        check_origin(origin, ActorType.AI)


@pytest.mark.parametrize("origin", [Origin.AI_EXTRACTED, Origin.AI_INFERRED, Origin.AI_INTERPRETATION])
def test_people_cannot_record_ai_output_as_their_own(origin: Origin) -> None:
    with pytest.raises(ValueError):
        check_origin(origin, ActorType.USER)


def test_allowed_pairs_pass() -> None:
    for origin, actor in ALLOWED_ACTOR.items():
        check_origin(origin, actor)
