# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta, timezone

from pydantic import BaseModel, ConfigDict, ValidationError

from openepi.infra.model_calls import _validation_detail, month_start, source_block

A, B = uuid.uuid4(), uuid.uuid4()


def test_source_block_fails_closed() -> None:
    assert source_block({A: "any", B: "any"}, [A, B], external=True) is None
    assert source_block({A: "self_hosted"}, [A], external=False) is None
    assert "self-hosted" in (source_block({A: "any", B: "self_hosted"}, [A, B], external=True) or "")
    assert "no model" in (source_block({A: "none"}, [A], external=False) or "")
    assert "not found" in (source_block({A: "any"}, [A, B], external=False) or "")
    assert source_block({}, [], external=True) is None  # no document text at all


def test_month_start_is_utc() -> None:
    late = datetime(2026, 12, 31, 20, 0, tzinfo=timezone(timedelta(hours=-6)))  # 1 Jan 02:00 UTC
    assert month_start(late) == datetime(2027, 1, 1, tzinfo=UTC)


def test_validation_detail_never_includes_the_input() -> None:
    class M(BaseModel):
        model_config = ConfigDict(extra="forbid")
        n: int

    try:
        M.model_validate_json('{"n": "the secret text", "x": 1}')
    except ValidationError as exc:
        detail = _validation_detail(exc)
    assert "secret" not in detail
    assert detail.startswith("2 schema error(s)") and "n:" in detail and "x: Extra inputs" in detail
