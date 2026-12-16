# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Postgres connections. Rows are returned as dicts."""

from __future__ import annotations

from typing import Any

from psycopg import Connection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import ConnectionPool

type Conn = Connection[DictRow]


def connect(dsn: str, **kwargs: Any) -> Conn:
    return Connection.connect(dsn, row_factory=dict_row, **kwargs)


def create_pool(dsn: str, min_size: int = 1, max_size: int = 10) -> ConnectionPool[Conn]:
    return ConnectionPool(
        dsn,
        min_size=min_size,
        max_size=max_size,
        kwargs={"row_factory": dict_row},
        open=False,
        name="openepi",
    )
