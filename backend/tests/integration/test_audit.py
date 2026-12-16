# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
import uuid

import psycopg
import pytest

from openepi.core.provenance import ActorType, Origin
from openepi.infra.audit import SYSTEM, Actor, AuditEvent, record
from openepi.infra.db import Conn

pytestmark = pytest.mark.db


def _event(origin: Origin | None = None) -> AuditEvent:
    return AuditEvent("test.recorded", "thing", "t-1", origin=origin, data={"k": "v"})


def test_record_and_read_back(conn: Conn, org_id: uuid.UUID) -> None:
    event_id = record(conn, org_id, SYSTEM, _event(Origin.DETERMINISTIC))
    row = conn.execute("SELECT * FROM audit_event WHERE id = %s", (event_id,)).fetchone()
    assert row is not None
    assert (row["actor_type"], row["origin"], row["data"]) == ("system", "deterministic", {"k": "v"})


@pytest.mark.parametrize("statement", ["UPDATE audit_event SET actor_id = 'x'", "DELETE FROM audit_event"])
def test_audit_log_refuses_changes(conn: Conn, org_id: uuid.UUID, statement: str) -> None:
    record(conn, org_id, SYSTEM, _event())
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="append-only"):
        conn.execute(statement)


def test_audit_log_refuses_truncate(conn: Conn) -> None:
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="append-only"):
        conn.execute("TRUNCATE audit_event")


def test_database_refuses_ai_output_labelled_as_human(conn: Conn, org_id: uuid.UUID) -> None:
    """The CHECK holds even if application code is bypassed."""
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            """INSERT INTO audit_event (org_id, actor_type, actor_id, action, subject_type, subject_id,
                                        origin, model)
               VALUES (%s, 'ai', 'model-x', 'finding.reviewed', 'finding', 'f1', 'human_decision', 'm')""",
            (org_id,),
        )


def test_database_requires_model_for_ai_events(conn: Conn, org_id: uuid.UUID) -> None:
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            """INSERT INTO audit_event (org_id, actor_type, actor_id, action, subject_type, subject_id)
               VALUES (%s, 'ai', 'model-x', 'statement.extracted', 'statement', 's1')""",
            (org_id,),
        )


def test_application_refuses_before_database(conn: Conn, org_id: uuid.UUID) -> None:
    ai = Actor(ActorType.AI, "extractor", model="local/test-model")
    with pytest.raises(ValueError):
        record(conn, org_id, ai, _event(Origin.HUMAN_REVIEWED))
    record(conn, org_id, ai, _event(Origin.AI_EXTRACTED))


def test_ai_actor_must_name_model() -> None:
    with pytest.raises(ValueError, match="model"):
        Actor(ActorType.AI, "extractor")
