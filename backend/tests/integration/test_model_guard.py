# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Model calls go through the guardrails: source rules, budget, fenced prompts, schema checks
with one repair, and a log that holds counts and identifiers but never text."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import psycopg
import pytest
from pydantic import BaseModel, ConfigDict

from openepi.core.prompts import Material, Prompt
from openepi.infra.db import Conn, connect, set_access_context
from openepi.infra.llm import Completion, LLMError, Message
from openepi.infra.model_calls import (
    Budget,
    Input,
    ModelCallFailed,
    ModelCallRefused,
    ModelGuard,
    Prices,
    usage,
)
from tests.integration.conftest import World, make_source

pytestmark = pytest.mark.db

SECRET_TEXT = "Staff badge codes are kept in the blue binder."


class Summary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    summary: str
    cites: list[str]


PROMPT = Prompt(id="test.summarize", version=1, instructions="Summarize the provisions.", output=Summary)


@dataclass
class ScriptedLLM:
    """Answers from a script; records what it was sent."""

    answers: list[str | Exception | Completion]
    provider: str = "anthropic"
    model: str = "claude-opus-5-5"
    calls: list[dict[str, Any]] = field(default_factory=list)

    def complete(
        self,
        system: str,
        messages: Sequence[Message],
        *,
        json_schema: Any = None,
        max_output_tokens: int | None = None,
    ) -> Completion:
        self.calls.append({"system": system, "messages": list(messages), "schema": json_schema})
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, Completion):
            return answer
        return Completion(answer, self.provider, self.model, "end_turn", input_tokens=1000, output_tokens=200)


GOOD = '{"summary": "Badges are stored.", "cites": ["provision:1"]}'


def guard(llm: ScriptedLLM, **kwargs: Any) -> ModelGuard:
    return ModelGuard(llm, external=kwargs.pop("external", True), **kwargs)


def run(world: World, g: ModelGuard, source_id: str) -> Any:
    return g.run(
        world.conn,
        org_id=world.org_id,
        actor_id="system:test",
        prompt=PROMPT,
        task="Summarize these provisions.",
        inputs=[Input(uuid.UUID(source_id), Material("provision", "provision:1", SECRET_TEXT))],
    )


def calls(world: World) -> list[dict[str, Any]]:
    return world.conn.execute(
        "SELECT * FROM model_call WHERE org_id = %s ORDER BY occurred_at", (world.org_id,)
    ).fetchall()


def set_rule(world: World, source_id: str, rule: str) -> None:
    r = world.client.patch(f"/v1/sources/{source_id}", json={"model_use": rule}, headers=world.admin)
    assert r.status_code == 200, r.text


def test_a_call_is_fenced_validated_and_logged_without_text(world: World) -> None:
    src = make_source(world)
    llm = ScriptedLLM([GOOD])
    result = run(world, guard(llm, prices=Prices(Decimal(4), Decimal(20))), src)
    assert isinstance(result.value, Summary) and result.value.cites == ["provision:1"]
    assert result.attempts == 1

    sent = llm.calls[0]
    user = sent["messages"][0].content
    tag = user.split("<", 1)[1].split(" ", 1)[0]
    assert tag.startswith("data-")
    assert f'<{tag} label="provision" ref="provision:1">\n{SECRET_TEXT}\n</{tag}>' in user
    assert SECRET_TEXT not in sent["system"] and f"<{tag} " in sent["system"]
    assert sent["schema"] == Summary.model_json_schema()

    [row] = calls(world)
    assert row["id"] == result.model_call_id
    assert row["outcome"] == "ok" and row["attempt"] == 1
    assert row["prompt"] == "test.summarize@1" and row["prompt_sha256"] == PROMPT.sha256
    assert row["provider"] == "anthropic" and row["external"] is True
    assert row["model_requested"] == row["model"] == "claude-opus-5-5"
    assert row["source_ids"] == [uuid.UUID(src)] and row["input_refs"] == ["provision:1"]
    assert (row["input_tokens"], row["output_tokens"]) == (1000, 200)
    assert row["cost_estimate"] == Decimal("0.008")  # 1000 * 4/1M + 200 * 20/1M
    assert row["latency_ms"] is not None
    assert not any(SECRET_TEXT in str(v) for v in row.values())


def test_an_answer_that_does_not_fit_gets_one_repair(world: World) -> None:
    src = make_source(world)
    llm = ScriptedLLM(['{"summary": "x"}', GOOD])
    result = run(world, guard(llm), src)
    assert result.attempts == 2
    repair = llm.calls[1]["messages"]
    assert [m.role for m in repair] == ["user", "assistant", "user"]
    assert "cites" in repair[2].content
    first, second = calls(world)
    assert (first["outcome"], first["attempt"]) == ("invalid_output", 1)
    assert "cites: Field required" in first["detail"]
    assert (second["outcome"], second["attempt"]) == ("ok", 2)


def test_a_second_bad_answer_fails_and_never_echoes_it(world: World) -> None:
    src = make_source(world)
    bad = '{"summary": "' + SECRET_TEXT + '", "cites": "provision:1"}'
    with pytest.raises(ModelCallFailed) as exc:
        run(world, guard(ScriptedLLM([bad, bad])), src)
    assert exc.value.outcome == "invalid_output"
    rows = calls(world)
    assert [r["outcome"] for r in rows] == ["invalid_output", "invalid_output"]
    assert all(SECRET_TEXT not in (r["detail"] or "") for r in rows)
    assert SECRET_TEXT not in str(exc.value)


@pytest.mark.parametrize(
    ("answer", "outcome"),
    [
        (Completion("", "anthropic", "claude-opus-5-5", "refusal", refused=True), "refused"),
        (Completion("{", "anthropic", "claude-opus-5-5", "max_tokens", truncated=True), "truncated"),
        (LLMError("provider answered HTTP 529"), "error"),
    ],
)
def test_unusable_answers_fail_and_are_logged(world: World, answer: Any, outcome: str) -> None:
    src = make_source(world)
    with pytest.raises(ModelCallFailed) as exc:
        run(world, guard(ScriptedLLM([answer])), src)
    assert exc.value.outcome == outcome
    [row] = calls(world)
    assert row["outcome"] == outcome and row["id"] == exc.value.model_call_id


def test_source_rules_decide_which_models_may_read(world: World) -> None:
    src = make_source(world)
    set_rule(world, src, "self_hosted")
    llm = ScriptedLLM([GOOD])
    with pytest.raises(ModelCallRefused, match="only self-hosted") as exc:
        run(world, guard(llm), src)
    assert exc.value.outcome == "blocked_by_source"
    assert llm.calls == []  # nothing was sent
    run(world, guard(llm, external=False), src)  # a self-hosted model may read it

    set_rule(world, src, "none")
    with pytest.raises(ModelCallRefused, match="allows no model"):
        run(world, guard(ScriptedLLM([GOOD]), external=False), src)
    assert [r["outcome"] for r in calls(world)] == ["blocked_by_source", "ok", "blocked_by_source"]


def test_an_unknown_source_blocks_the_call(world: World) -> None:
    llm = ScriptedLLM([GOOD])
    with pytest.raises(ModelCallRefused, match="not found"):
        run(world, guard(llm), str(uuid.uuid4()))
    assert llm.calls == []


def test_the_monthly_budget_stops_calls_once_used_up(world: World) -> None:
    src = make_source(world)
    llm = ScriptedLLM([GOOD, GOOD])
    g = guard(llm, budget=Budget(monthly_tokens=2000))
    run(world, g, src)  # 1,200 tokens: under budget before and after
    run(world, g, src)  # 1,200 used before it: allowed, ends at 2,400
    with pytest.raises(ModelCallRefused, match="token budget") as exc:
        run(world, g, src)
    assert exc.value.outcome == "blocked_by_budget"
    assert len(llm.calls) == 2

    # Next month starts afresh.
    later = guard(
        ScriptedLLM([GOOD]),
        budget=Budget(monthly_tokens=2000),
        clock=lambda: datetime(2099, 1, 5, tzinfo=UTC),
    )
    later.run(
        world.conn,
        org_id=world.org_id,
        actor_id="system:test",
        prompt=PROMPT,
        task="t",
        inputs=[Input(uuid.UUID(src), Material("provision", "provision:1", "x"))],
    )


def test_cost_budget(world: World) -> None:
    src = make_source(world)
    g = guard(
        ScriptedLLM([GOOD]),
        budget=Budget(monthly_cost=Decimal("0.005")),
        prices=Prices(Decimal(4), Decimal(20)),
    )
    run(world, g, src)  # costs 0.008
    with pytest.raises(ModelCallRefused, match="spending budget"):
        run(world, g, src)
    used = usage(world.conn, world.org_id, datetime(2000, 1, 1, tzinfo=UTC))
    assert (used.calls, used.tokens, used.cost) == (1, 1200, Decimal("0.008"))


def test_the_log_is_append_only(world: World) -> None:
    src = make_source(world)
    run(world, guard(ScriptedLLM([GOOD])), src)
    for statement in (
        "UPDATE model_call SET outcome = 'error'",
        "DELETE FROM model_call",
        "TRUNCATE model_call CASCADE",  # refused as a whole, so nothing is emptied
    ):
        with pytest.raises(psycopg.errors.IntegrityConstraintViolation):
            world.conn.execute(statement)


def _as_app(dsn: str, org: uuid.UUID, admin: bool) -> Conn:
    c = connect(dsn)
    c.execute("SET ROLE openepi_app")
    set_access_context(c, org, admin, [])
    return c


def test_only_administrators_read_the_log_and_usage_stays_in_the_org(world: World, migrated: str) -> None:
    src = make_source(world)
    run(world, guard(ScriptedLLM([GOOD])), src)
    with _as_app(migrated, world.org_id, admin=False) as c:
        assert c.execute("SELECT count(*) AS n FROM model_call").fetchone() == {"n": 0}
        # Not an administrator, yet counted for the budget.
        assert usage(c, world.org_id, datetime(2000, 1, 1, tzinfo=UTC)).calls == 1
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            usage(c, uuid.uuid4(), datetime(2000, 1, 1, tzinfo=UTC))
    with _as_app(migrated, world.org_id, admin=True) as c:
        assert c.execute("SELECT count(*) AS n FROM model_call").fetchone() == {"n": 1}
    with _as_app(migrated, uuid.uuid4(), admin=True) as c:
        assert c.execute("SELECT count(*) AS n FROM model_call").fetchone() == {"n": 0}
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("UPDATE model_call SET outcome = 'error'")
