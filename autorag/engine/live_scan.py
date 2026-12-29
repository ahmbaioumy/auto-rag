"""Comparison path for a freshly read, request-owned SQLite relation."""
from __future__ import annotations

import sqlite3
from typing import Any

from autorag.engine.live_sql import LivePlan, MemberProjection, compile_sql, register_sqlite_functions


def scan_relation(connection: sqlite3.Connection, plan: LivePlan, members: tuple[MemberProjection, ...], *,
                  max_result_rows: int) -> list[tuple[Any, ...]]:
    """Execute the same generated structure used by live_sql against fresh SQLite rows."""
    compiled = compile_sql(plan, members, dialect="sqlite", max_result_rows=max_result_rows)
    register_sqlite_functions(connection)
    return connection.execute(compiled.sql, compiled.parameters).fetchall()

