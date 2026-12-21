# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""The one way OpenEPI features call a model: `ModelGuard.run`.

Before a request leaves, the guard checks that every source whose text is included allows the
configured model (a source can allow any model, only a self-hosted one, or none) and that the
organization is within its monthly budget. The request uses a registered prompt, with document
text fenced as data (`openepi.core.prompts`). The answer must match the prompt's schema; when it
does not, the model gets one chance to repair it.

Every attempt, and every request the guard refused, is written to `model_call`: who asked, the
prompt and its hash, provider and model, which sources and records were included, token
counts, cost estimate, latency and outcome. Prompt and document text are never written.

Each log row is written in its own transaction block. On a connection in autocommit mode (the
worker's) the row is committed at once and survives a later failure; inside a request's
transaction it is committed or rolled back with the request. Run model work in jobs.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ValidationError

from openepi.core.prompts import Material, Prompt, fence
from openepi.infra.db import Conn
from openepi.infra.llm import Completion, LLMClient, LLMError, Message

Outcome = Literal[
    "ok", "invalid_output", "refused", "truncated", "error", "blocked_by_source", "blocked_by_budget"
]
MAX_ATTEMPTS = 2  # the first answer, and one repair
_DETAIL_LIMIT = 500


@dataclass(frozen=True)
class Prices:
    input_per_mtok: Decimal
    output_per_mtok: Decimal

    def cost(self, input_tokens: int | None, output_tokens: int | None) -> Decimal | None:
        if input_tokens is None or output_tokens is None:
            return None
        return (input_tokens * self.input_per_mtok + output_tokens * self.output_per_mtok) / Decimal(
            1_000_000
        )


@dataclass(frozen=True)
class Budget:
    """Monthly limits per organization. None means no limit."""

    monthly_tokens: int | None = None
    monthly_cost: Decimal | None = None


@dataclass(frozen=True)
class Usage:
    calls: int
    input_tokens: int
    output_tokens: int
    cost: Decimal

    @property
    def tokens(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass(frozen=True)
class Input:
    """Text for the model and the source it comes from."""

    source_id: UUID
    material: Material


@dataclass(frozen=True)
class ModelResult:
    value: BaseModel
    completion: Completion
    model_call_id: UUID
    attempts: int


class ModelCallRefused(Exception):  # noqa: N818 - the guard refused, nothing failed
    """The guardrails stopped the request before anything was sent. Safe to show operators."""

    def __init__(self, outcome: Outcome, message: str, model_call_id: UUID) -> None:
        super().__init__(message)
        self.outcome = outcome
        self.model_call_id = model_call_id


class ModelCallFailed(Exception):  # noqa: N818 - named like ModelCallRefused, its pair
    """The model was called but gave no usable answer. Safe to show operators."""

    def __init__(self, outcome: Outcome, message: str, model_call_id: UUID) -> None:
        super().__init__(message)
        self.outcome = outcome
        self.model_call_id = model_call_id


def month_start(now: datetime) -> datetime:
    now = now.astimezone(UTC)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def usage(conn: Conn, org_id: UUID, since: datetime) -> Usage:
    row = conn.execute(
        "SELECT calls, input_tokens, output_tokens, cost FROM openepi_model_usage(%s, %s)", (org_id, since)
    ).fetchone()
    assert row is not None
    return Usage(int(row["calls"]), int(row["input_tokens"]), int(row["output_tokens"]), Decimal(row["cost"]))


def source_rules(conn: Conn, org_id: UUID, source_ids: Sequence[UUID]) -> dict[UUID, str]:
    rows = conn.execute(
        "SELECT id, model_use FROM source WHERE org_id = %s AND id = ANY(%s)", (org_id, list(source_ids))
    ).fetchall()
    return {r["id"]: r["model_use"] for r in rows}


def source_block(rules: dict[UUID, str], source_ids: Sequence[UUID], external: bool) -> str | None:
    """Why these sources may not go to the model, or None when they may. Unknown sources block."""
    for sid in sorted(set(source_ids), key=str):
        rule = rules.get(sid)
        if rule is None:
            return f"source {sid} was not found"
        if rule == "none":
            return f"source {sid} allows no model to read its text"
        if rule == "self_hosted" and external:
            return f"source {sid} allows only self-hosted models, and the configured model is external"
    return None


def _validation_detail(exc: ValidationError) -> str:
    # Locations and messages only: input values may quote the model's output, or the document.
    parts = [
        f"{'.'.join(str(x) for x in e['loc']) or '(root)'}: {e['msg']}"
        for e in exc.errors(include_input=False, include_url=False)[:5]
    ]
    return f"{exc.error_count()} schema error(s): " + "; ".join(parts)


class ModelGuard:
    def __init__(
        self,
        client: LLMClient,
        *,
        external: bool,
        budget: Budget | None = None,
        prices: Prices | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.client = client
        self.external = external
        self.budget = budget or Budget()
        self.prices = prices
        self._now = clock

    def run(
        self,
        conn: Conn,
        *,
        org_id: UUID,
        actor_id: str,
        prompt: Prompt,
        task: str,
        inputs: Sequence[Input],
        job_id: UUID | None = None,
    ) -> ModelResult:
        source_ids = sorted({i.source_id for i in inputs}, key=str)
        log = _Logger(
            conn,
            self,
            org_id=org_id,
            actor_id=actor_id,
            prompt=prompt,
            job_id=job_id,
            source_ids=source_ids,
            input_refs=[i.material.ref for i in inputs],
        )

        blocked = source_block(source_rules(conn, org_id, source_ids), source_ids, self.external)
        if blocked:
            raise ModelCallRefused(
                "blocked_by_source", blocked, log.write(1, "blocked_by_source", detail=blocked)
            )

        fenced = fence(task, [i.material for i in inputs])
        system = prompt.system_text(fenced.tag)
        messages = [Message("user", fenced.text)]
        schema = prompt.schema()

        for attempt in range(1, MAX_ATTEMPTS + 1):
            over = self._over_budget(conn, org_id)
            if over:
                raise ModelCallRefused(
                    "blocked_by_budget", over, log.write(attempt, "blocked_by_budget", detail=over)
                )
            started = time.monotonic()
            try:
                completion = self.client.complete(
                    system, messages, json_schema=schema, max_output_tokens=prompt.max_output_tokens
                )
            except LLMError as exc:
                call_id = log.write(attempt, "error", started=started, detail=str(exc))
                raise ModelCallFailed("error", str(exc), call_id) from exc
            if completion.refused:
                message = f"model {completion.model!r} declined the request"
                raise ModelCallFailed("refused", message, log.write(attempt, "refused", completion, started))
            if completion.truncated:
                message = "the model's answer was cut off at the output token limit"
                raise ModelCallFailed(
                    "truncated", message, log.write(attempt, "truncated", completion, started)
                )
            try:
                value = prompt.output.model_validate_json(completion.text)
            except ValidationError as exc:
                detail = _validation_detail(exc)
                call_id = log.write(attempt, "invalid_output", completion, started, detail)
                if attempt == MAX_ATTEMPTS:
                    raise ModelCallFailed(
                        "invalid_output", f"the model's answer did not fit: {detail}", call_id
                    ) from exc
                messages = [
                    *messages,
                    Message("assistant", completion.text),
                    Message(
                        "user",
                        f"Your answer did not match the required JSON schema ({detail}). Reply again with "
                        "only a JSON object that matches the schema.",
                    ),
                ]
                continue
            call_id = log.write(attempt, "ok", completion, started)
            return ModelResult(value=value, completion=completion, model_call_id=call_id, attempts=attempt)
        raise AssertionError("unreachable")  # pragma: no cover

    def _over_budget(self, conn: Conn, org_id: UUID) -> str | None:
        if self.budget.monthly_tokens is None and self.budget.monthly_cost is None:
            return None
        used = usage(conn, org_id, month_start(self._now()))
        if self.budget.monthly_tokens is not None and used.tokens >= self.budget.monthly_tokens:
            return f"the monthly token budget ({self.budget.monthly_tokens}) is used up"
        if self.budget.monthly_cost is not None and used.cost >= self.budget.monthly_cost:
            return f"the monthly spending budget ({self.budget.monthly_cost}) is used up"
        return None


class _Logger:
    def __init__(self, conn: Conn, guard: ModelGuard, **context: Any) -> None:
        self.conn = conn
        self.guard = guard
        self.context = context

    def write(
        self,
        attempt: int,
        outcome: Outcome,
        completion: Completion | None = None,
        started: float | None = None,
        detail: str | None = None,
    ) -> UUID:
        c = self.context
        tokens_in = completion.input_tokens if completion else None
        tokens_out = completion.output_tokens if completion else None
        cost = self.guard.prices.cost(tokens_in, tokens_out) if self.guard.prices else None
        latency = round((time.monotonic() - started) * 1000) if started is not None else None
        with self.conn.transaction():
            row = self.conn.execute(
                """INSERT INTO model_call
                       (org_id, actor_id, job_id, prompt, prompt_sha256, attempt, provider, external,
                        model_requested, model, source_ids, input_refs, input_tokens, output_tokens,
                        cost_estimate, latency_ms, outcome, detail)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   RETURNING id""",
                (
                    c["org_id"],
                    c["actor_id"],
                    c["job_id"],
                    c["prompt"].ref,
                    c["prompt"].sha256,
                    attempt,
                    self.guard.client.provider,
                    self.guard.external,
                    self.guard.client.model,
                    completion.model if completion else None,
                    c["source_ids"],
                    c["input_refs"],
                    tokens_in,
                    tokens_out,
                    cost,
                    latency,
                    outcome,
                    detail[:_DETAIL_LIMIT] if detail else None,
                ),
            ).fetchone()
        assert row is not None
        return UUID(str(row["id"]))
