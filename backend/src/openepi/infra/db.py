# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Postgres connections. Rows are returned as dicts."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any
from uuid import UUID

from psycopg import Connection, sql
from psycopg.rows import DictRow, dict_row
from psycopg_pool import ConnectionPool

type Conn = Connection[DictRow]


def connect(dsn: str, **kwargs: Any) -> Conn:
    return Connection.connect(dsn, row_factory=dict_row, **kwargs)


def create_pool(
    dsn: str, min_size: int = 1, max_size: int = 10, role: str | None = None
) -> ConnectionPool[Conn]:
    """A pool whose connections run as `role` (SET ROLE), so row-level security applies to them."""

    def configure(conn: Conn) -> None:
        if role:
            conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
            conn.commit()

    return ConnectionPool(
        dsn,
        min_size=min_size,
        max_size=max_size,
        kwargs={"row_factory": dict_row},
        configure=configure,
        open=False,
        name="openepi",
    )


def set_access_context(
    conn: Conn, org_id: UUID, admin: bool, groups: Iterable[UUID], principal_id: UUID | None = None
) -> None:
    """Tell row-level security who is asking, for the rest of the current transaction."""
    conn.execute(
        """SELECT set_config('openepi.org_id', %s, true), set_config('openepi.admin', %s, true),
                  set_config('openepi.groups', %s, true), set_config('openepi.principal_id', %s, true)""",
        (
            str(org_id),
            "on" if admin else "off",
            "{" + ",".join(str(g) for g in sorted(groups)) + "}",
            str(principal_id) if principal_id else "",
        ),
    )
