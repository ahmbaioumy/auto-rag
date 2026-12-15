"""Unconditional SQL safety guard using sqlglot AST allowlist (V6_3_START_HERE.md:31)."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from autorag.engine.config import ConfigService, EngineConfig


class SqlSafetyError(ValueError):
    """Raised whenever SQL fails unconditional AST, table, or bounds validation."""


@dataclass(frozen=True)
class GuardedQuery:
    """Validated, row-bounded, and timeout-bounded read-only SQL query."""

    sql: str
    max_rows: int
    timeout_sec: int
    referenced_tables: tuple[str, ...]
    dialect: str


_FORBIDDEN_NODE_NAMES: tuple[str, ...] = (
    "Insert",
    "Update",
    "Delete",
    "Merge",
    "Create",
    "Alter",
    "Drop",
    "TruncateTable",
    "Truncate",
    "Command",
    "Execute",
    "Into",
    "Pragma",
    "Attach",
    "Detach",
    "Set",
    "Grant",
    "Revoke",
    "Commit",
    "Rollback",
    "Transaction",
    "Copy",
    "LoadData",
    "Use",
)

_FORBIDDEN_NODE_TYPES: tuple[type[exp.Expression], ...] = tuple(
    getattr(exp, name) for name in _FORBIDDEN_NODE_NAMES if hasattr(exp, name)
)

_FORBIDDEN_FUNCTIONS: frozenset[str] = frozenset(
    {
        "openrowset",
        "openquery",
        "opendatasource",
        "xp_cmdshell",
        "sp_executesql",
        "sp_oacreate",
        "sp_oamethod",
        "bulk",
    }
)


def _normalize_identifier(name: str) -> str:
    cleaned = name.strip().strip('"').strip("`").strip("[]")
    return cleaned.lower() if cleaned.isascii() else cleaned


def _normalize_table_parts(parts: Collection[str]) -> str:
    return ".".join(_normalize_identifier(p) for p in parts if p)


def _extract_table_parts(table: exp.Table) -> list[str]:
    parts: list[str] = []
    for part in table.parts:
        if isinstance(part, exp.Identifier):
            parts.append(part.name)
        elif hasattr(part, "name"):
            parts.append(str(part.name))
        else:
            parts.append(str(part))
    return [p for p in parts if p]


def _collect_cte_names(root: exp.Expression) -> set[str]:
    cte_names: set[str] = set()
    for cte in root.find_all(exp.CTE):
        alias = cte.alias_or_name
        if alias:
            cte_names.add(_normalize_identifier(alias))
    return cte_names


def _validate_from_and_join_sources(root: exp.Expression) -> None:
    """Reject table-valued functions and non-table/non-subquery relations in FROM/JOIN."""
    for container_type in (exp.From, exp.Join):
        for container in root.find_all(container_type):
            target = container.this
            if isinstance(target, (exp.Table, exp.Subquery)):
                continue
            if isinstance(target, exp.Func) or isinstance(target, exp.Anonymous):
                raise SqlSafetyError(
                    f"Table-valued function or external rowset call is forbidden in {container_type.__name__}."
                )
            raise SqlSafetyError(
                f"Unsupported relation type '{type(target).__name__}' in {container_type.__name__}."
            )


def _apply_row_cap(stmt: exp.Expression, max_rows: int, dialect: str) -> exp.Expression:
    """Enforce sources.max_rows_per_query on the outer query."""
    if not isinstance(stmt, (exp.Select, exp.SetOperation)):
        raise SqlSafetyError(f"Expected SELECT query, got '{type(stmt).__name__}'.")

    limit_node = stmt.args.get("limit")
    if limit_node is None:
        return stmt.limit(max_rows)

    expr = limit_node.expression
    if isinstance(expr, exp.Literal) and expr.is_int:
        requested = int(expr.this)
        if 0 < requested <= max_rows:
            return stmt
    return stmt.limit(max_rows)


def validate_and_bound_sql(
    sql: str,
    *,
    allowed_tables: Collection[str],
    config: EngineConfig | None = None,
    dialect: str = "tsql",
) -> GuardedQuery:
    """Unconditionally validate a single read-only SELECT AST and apply config-driven bounds."""
    if not isinstance(sql, str) or not sql.strip():
        raise SqlSafetyError("Empty or non-string SQL is rejected (fail closed).")

    cfg = config if config is not None else ConfigService().load()
    max_rows = int(cfg.get("sources.max_rows_per_query"))
    timeout_sec = int(cfg.get("sources.query_timeout_sec"))
    configured_users_table = str(cfg.get("auth.users_table") or "").strip()

    try:
        parsed = sqlglot.parse(sql, read=dialect)
    except ParseError as exc:
        raise SqlSafetyError(f"Unparseable SQL rejected (fail closed): {exc}") from exc

    if not parsed or len(parsed) != 1 or parsed[0] is None:
        raise SqlSafetyError("Only a single SQL statement is permitted.")

    stmt = parsed[0]
    if not isinstance(stmt, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
        raise SqlSafetyError(
            f"Only SELECT queries are permitted; got '{type(stmt).__name__}'."
        )

    # Reject SELECT ... INTO and any forbidden write/DDL/exec AST nodes anywhere in the tree.
    if isinstance(stmt, exp.Select) and stmt.args.get("into") is not None:
        raise SqlSafetyError("SELECT ... INTO is forbidden.")

    for node in stmt.walk():
        if isinstance(node, _FORBIDDEN_NODE_TYPES):
            raise SqlSafetyError(f"Forbidden SQL operation '{type(node).__name__}' detected.")
        if isinstance(node, exp.Select) and node.args.get("into") is not None:
            raise SqlSafetyError("SELECT ... INTO is forbidden.")
        if isinstance(node, (exp.Func, exp.Anonymous)):
            fn_name = (node.name or "").strip().lower()
            if fn_name in _FORBIDDEN_FUNCTIONS:
                raise SqlSafetyError(f"Forbidden SQL function '{fn_name}' detected.")
        if isinstance(node, exp.Dot):
            raise SqlSafetyError("4-part or dotted non-table object reference is forbidden.")

    _validate_from_and_join_sources(stmt)

    # Build normalized allowlist and always-blocked auth users table names.
    normalized_allowed: set[str] = set()
    for tbl in allowed_tables:
        parts = [p for p in str(tbl).split(".") if p.strip()]
        if parts:
            normalized_allowed.add(_normalize_table_parts(parts))

    blocked_tables: set[str] = {"auth.users_table"}
    if configured_users_table:
        blocked_tables.add(_normalize_identifier(configured_users_table))

    cte_names = _collect_cte_names(stmt)
    referenced: list[str] = []

    for table in stmt.find_all(exp.Table):
        parts = _extract_table_parts(table)
        if not parts:
            raise SqlSafetyError("Empty table reference is forbidden.")
        if len(parts) > 3:
            raise SqlSafetyError(
                f"4-part linked-server table reference '{'.'.join(parts)}' is forbidden."
            )

        norm_full = _normalize_table_parts(parts)
        norm_leaf = _normalize_identifier(parts[-1])

        # CTE references are single-part names matching a WITH alias.
        if len(parts) == 1 and norm_leaf in cte_names:
            continue

        if norm_full in blocked_tables or norm_leaf in blocked_tables:
            raise SqlSafetyError(f"Access to protected auth table '{'.'.join(parts)}' is forbidden.")

        if norm_full not in normalized_allowed:
            raise SqlSafetyError(f"Unauthorized physical table '{'.'.join(parts)}' is forbidden.")

        raw_name = ".".join(parts)
        if raw_name not in referenced:
            referenced.append(raw_name)

    bounded_stmt = _apply_row_cap(stmt, max_rows=max_rows, dialect=dialect)
    return GuardedQuery(
        sql=bounded_stmt.sql(dialect=dialect),
        max_rows=max_rows,
        timeout_sec=timeout_sec,
        referenced_tables=tuple(referenced),
        dialect=dialect,
    )
