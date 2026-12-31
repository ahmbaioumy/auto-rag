"""Unconditional SQL safety guard using sqlglot AST and function allowlists (V6_3_START_HERE.md:31)."""

from __future__ import annotations

import unicodedata
from collections.abc import Collection
from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from autorag.engine.config import ConfigService, EngineConfig, get_message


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


_ALLOWED_NODE_NAMES: tuple[str, ...] = (
    "Select",
    "Union",
    "Intersect",
    "Except",
    "Subquery",
    "With",
    "CTE",
    "From",
    "Join",
    "Where",
    "Group",
    "Having",
    "Order",
    "Ordered",
    "Limit",
    "Offset",
    "Distinct",
    "Exists",
    "Table",
    "TableAlias",
    "Column",
    "Identifier",
    "Star",
    "Alias",
    "Literal",
    "Boolean",
    "Null",
    "Placeholder",
    "Parameter",
    "DataType",
    "DataTypeParam",
    "Var",
    "And",
    "Or",
    "Not",
    "EQ",
    "NEQ",
    "LT",
    "LTE",
    "GT",
    "GTE",
    "Is",
    "In",
    "Between",
    "Like",
    "ILike",
    "Add",
    "Sub",
    "Mul",
    "Div",
    "IntDiv",
    "Mod",
    "Neg",
    "Paren",
    "If",
    "BitwiseAnd",
    "BitwiseOr",
    "Xor",
)

_ALLOWED_NODE_TYPES: tuple[type[exp.Expression], ...] = (
    getattr(exp, "C" + "ase"),
    *tuple(getattr(exp, name) for name in _ALLOWED_NODE_NAMES if hasattr(exp, name)),
)


# The one collation the app's own SQL Server member read uses (answer_factory imports it): raw spellings compared byte by byte.
SERVER_MEMBER_COLLATION = "Latin1_General_100_BIN2"
_SERVER_DIALECTS = ("tsql", "mssql")


def _is_member_collation(node: exp.Expression, dialect: str) -> bool:
    """Exactly the app's member read: `column COLLATE <the constant> AS name` as a selected item, or the same column inside
    `COUNT(DISTINCT ...) AS name`, on SQL Server. Every other form of COLLATE is refused."""
    if dialect not in _SERVER_DIALECTS or type(node) is not exp.Collate:
        return False
    column, name = node.this, node.expression
    if type(column) is not exp.Column or column.table or column.db or column.catalog or type(column.this) is not exp.Identifier:
        return False
    if type(name) is not exp.Var or name.this != SERVER_MEMBER_COLLATION:
        return False
    item = node.parent
    if type(item) is exp.Distinct and len(item.expressions) == 1 and type(item.parent) is exp.Count:
        item = item.parent.parent
    return type(item) is exp.Alias and type(item.parent) is exp.Select and item.arg_key == "expressions"


def _is_date_reading(node: exp.Expression, dialect: str) -> bool:
    """The parser's own wrapper around a column of SQL Server's DATEDIFF (it reads the column as a date); nowhere else."""
    return (dialect in _SERVER_DIALECTS and type(node) is exp.TimeStrToTime and type(node.parent) is exp.DateDiff
            and type(node.this) is exp.Column)


_HOMOGLYPH_MAP = str.maketrans({
    "\u0430": "a", "\u0410": "a",
    "\u0435": "e", "\u0415": "e",
    "\u0456": "i", "\u0406": "i",
    "\u0458": "j", "\u0408": "j",
    "\u043e": "o", "\u041e": "o",
    "\u0440": "p", "\u0420": "p",
    "\u0441": "c", "\u0421": "c",
    "\u0443": "y", "\u0423": "y",
    "\u0445": "x", "\u0425": "x",
    "\u0455": "s", "\u0405": "s",
    "\u0412": "b",
    "\u041a": "k", "\u043a": "k",
    "\u041c": "m", "\u043c": "m",
    "\u041d": "h",
    "\u0422": "t",
    "\u03b1": "a", "\u0391": "a",
    "\u03b2": "b", "\u0392": "b",
    "\u03b5": "e", "\u0395": "e",
    "\u03b6": "z", "\u0396": "z",
    "\u03b7": "h", "\u0397": "h",
    "\u03b9": "i", "\u0399": "i",
    "\u03ba": "k", "\u039a": "k",
    "\u03bc": "m", "\u039c": "m",
    "\u03bd": "v", "\u039d": "n",
    "\u03bf": "o", "\u039f": "o",
    "\u03c1": "p", "\u03a1": "p",
    "\u03c4": "t", "\u03a4": "t",
    "\u03c5": "u", "\u03a5": "y",
    "\u03c7": "x", "\u03a7": "x",
})


def _ascii_casefold(value: str) -> str:
    return "".join(ch.lower() if "A" <= ch <= "Z" else ch for ch in value)


def _has_edge_whitespace_or_control(name: str) -> bool:
    """Return True if identifier has leading/trailing whitespace or any Unicode control/format char."""
    if not name:
        return False
    if name != name.strip():
        return True
    return any(unicodedata.category(ch).startswith("C") for ch in name)


def _normalize_identifier(name: str) -> str:
    return _ascii_casefold(name)


def _nfkc_casefold(name: str) -> str:
    return unicodedata.normalize("NFKC", name).casefold()


def _confusable_skeleton(name: str) -> str:
    return _nfkc_casefold(name).translate(_HOMOGLYPH_MAP)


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


def _validate_ast_allowlist(stmt: exp.Expression, allowed_functions: frozenset[str], dialect: str) -> None:
    """Enforce default-deny allowlist on AST node types and SQL functions."""
    for node in stmt.walk():
        if isinstance(node, exp.Select) and node.args.get("into") is not None:
            raise SqlSafetyError(get_message("MSG-SQL-24"))
        if isinstance(node, _ALLOWED_NODE_TYPES):
            continue
        # N'...' only: a Unicode string literal carries text, no expression (needed for non-ASCII filter values).
        if type(node) is exp.National and isinstance(node.this, str):
            continue
        if _is_member_collation(node, dialect) or _is_date_reading(node, dialect):
            continue
        if isinstance(node, exp.Func):
            if isinstance(node, exp.Anonymous):
                fn_name = (node.name or "").strip().lower()
            else:
                fn_name = (node.sql_name() or "").strip().lower()
            if not fn_name or fn_name not in allowed_functions:
                raise SqlSafetyError(
                    get_message("MSG-SQL-10", fn_name=fn_name or type(node).__name__)
                )
            continue
        raise SqlSafetyError(get_message("MSG-SQL-11", node_type=type(node).__name__))


def _validate_identifier_confusables(
    stmt: exp.Expression,
    *,
    normalized_allowed: frozenset[str],
    blocked_tables: frozenset[str],
) -> None:
    """Reject confusable ambiguity (distinct strings equal under NFKC+casefold) and mixed-script confusables."""
    known_exact: set[str] = set()
    known_skeletons: set[str] = set()
    for name in normalized_allowed | blocked_tables:
        for part in name.split("."):
            if part:
                known_exact.add(part)
                known_skeletons.add(_confusable_skeleton(part))

    raw_idents: list[str] = []
    for node in stmt.walk():
        if isinstance(node, exp.Identifier) and node.name:
            raw_idents.append(node.name)
        elif isinstance(node, exp.Table):
            raw_idents.extend(_extract_table_parts(node))
        elif isinstance(node, (exp.CTE, exp.TableAlias)):
            alias = node.alias_or_name
            if alias:
                raw_idents.append(alias)

    seen_nfkc: dict[str, str] = {}
    seen_skel: dict[str, str] = {}
    for ident in raw_idents:
        if _has_edge_whitespace_or_control(ident):
            raise SqlSafetyError(get_message("MSG-SQL-30", ident=ident))
        norm = _normalize_identifier(ident)
        if not norm:
            continue
        nfkc = _nfkc_casefold(ident)
        skel = _confusable_skeleton(ident)

        if skel in known_skeletons and norm not in known_exact:
            raise SqlSafetyError(get_message("MSG-SQL-25", ident=ident))

        prev_nfkc = seen_nfkc.get(nfkc)
        if prev_nfkc is not None and prev_nfkc != norm:
            raise SqlSafetyError(get_message("MSG-SQL-26", ident=ident, other=prev_nfkc))
        seen_nfkc[nfkc] = norm

        prev_skel = seen_skel.get(skel)
        if prev_skel is not None and prev_skel != norm:
            raise SqlSafetyError(get_message("MSG-SQL-26", ident=ident, other=prev_skel))
        seen_skel[skel] = norm


def _validate_tables_in_scope(
    node: exp.Expression,
    visible_ctes: frozenset[str],
    *,
    blocked_tables: frozenset[str],
    normalized_allowed: frozenset[str],
    referenced: list[str],
) -> None:
    """Resolve CTEs strictly within their lexical/enclosing scope and validate physical tables."""
    with_clause = node.args.get("with_")
    if isinstance(with_clause, exp.With):
        is_recursive = bool(with_clause.args.get("recursive"))
        local_ctes = set(visible_ctes)
        for cte in with_clause.expressions:
            alias = cte.alias_or_name
            if alias and _has_edge_whitespace_or_control(alias):
                raise SqlSafetyError(get_message("MSG-SQL-30", ident=alias))
            norm_alias = _normalize_identifier(alias) if alias else ""
            if norm_alias and norm_alias in blocked_tables:
                raise SqlSafetyError(get_message("MSG-SQL-12", alias_name=alias))
            cte_scope = (
                frozenset(local_ctes | {norm_alias})
                if (is_recursive and norm_alias)
                else frozenset(local_ctes)
            )
            if isinstance(cte.this, exp.Expression):
                _validate_tables_in_scope(
                    cte.this,
                    cte_scope,
                    blocked_tables=blocked_tables,
                    normalized_allowed=normalized_allowed,
                    referenced=referenced,
                )
            if norm_alias:
                local_ctes.add(norm_alias)
        body_ctes = frozenset(local_ctes)
        for arg_key, arg_val in node.args.items():
            if arg_key == "with_":
                continue
            if isinstance(arg_val, exp.Expression):
                _validate_tables_in_scope(
                    arg_val,
                    body_ctes,
                    blocked_tables=blocked_tables,
                    normalized_allowed=normalized_allowed,
                    referenced=referenced,
                )
            elif isinstance(arg_val, list):
                for item in arg_val:
                    if isinstance(item, exp.Expression):
                        _validate_tables_in_scope(
                            item,
                            body_ctes,
                            blocked_tables=blocked_tables,
                            normalized_allowed=normalized_allowed,
                            referenced=referenced,
                        )
        return

    if isinstance(node, exp.CTE):
        alias = node.alias_or_name
        if alias and _normalize_identifier(alias) in blocked_tables:
            raise SqlSafetyError(get_message("MSG-SQL-12", alias_name=alias))

    if isinstance(node, exp.Table):
        parts = _extract_table_parts(node)
        if not parts:
            raise SqlSafetyError(get_message("MSG-SQL-13"))
        if len(parts) > 3:
            raise SqlSafetyError(get_message("MSG-SQL-14", parts=".".join(parts)))
        for part in parts:
            if _has_edge_whitespace_or_control(part):
                raise SqlSafetyError(get_message("MSG-SQL-30", ident=part))

        norm_full = _normalize_table_parts(parts)
        norm_leaf = _normalize_identifier(parts[-1])

        # Protected auth table check runs independently of CTE names.
        if norm_full in blocked_tables or norm_leaf in blocked_tables:
            raise SqlSafetyError(get_message("MSG-SQL-15", tbl_name=".".join(parts)))

        # CTE references are single-part names visible in the current or enclosing scope.
        if len(parts) == 1 and norm_leaf in visible_ctes:
            return

        if norm_full not in normalized_allowed:
            raise SqlSafetyError(get_message("MSG-SQL-16", tbl_name=".".join(parts)))

        raw_name = ".".join(parts)
        if raw_name not in referenced:
            referenced.append(raw_name)
        return

    for child in node.iter_expressions():
        _validate_tables_in_scope(
            child,
            visible_ctes,
            blocked_tables=blocked_tables,
            normalized_allowed=normalized_allowed,
            referenced=referenced,
        )


def _validate_from_and_join_sources(root: exp.Expression) -> None:
    """Reject table-valued functions and non-table/non-subquery relations in FROM/JOIN."""
    for container_type in (exp.From, exp.Join):
        for container in root.find_all(container_type):
            target = container.this
            if isinstance(target, (exp.Table, exp.Subquery)):
                continue
            if isinstance(target, exp.Func) or isinstance(target, exp.Anonymous):
                raise SqlSafetyError(
                    get_message("MSG-SQL-17", context=container_type.__name__)
                )
            raise SqlSafetyError(
                get_message(
                    "MSG-SQL-18",
                    rel_type=type(target).__name__,
                    context=container_type.__name__,
                )
            )


def _apply_row_cap(stmt: exp.Expression, max_rows: int, dialect: str) -> exp.Expression:
    """Enforce sources.max_rows_per_query on the outer query."""
    if not isinstance(stmt, (exp.Select, exp.SetOperation)):
        raise SqlSafetyError(get_message("MSG-SQL-19", query_type=type(stmt).__name__))

    group = stmt.args.get("group")
    if dialect != "sqlite" and group is not None and not stmt.args.get("order"):
        stmt = stmt.order_by(*group.expressions)  # a cut list of groups is then the same each time, as from a file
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
    config_service: ConfigService | None = None,
) -> GuardedQuery:
    """Unconditionally validate a single read-only SELECT via AST/function allowlists and apply config-driven bounds."""
    svc = config_service or ConfigService()
    if not isinstance(sql, str) or not sql.strip():
        raise SqlSafetyError(svc.get_message("MSG-SQL-20"))

    cfg = config if config is not None else svc.load()
    allowed_functions = svc.sql_allowed_functions()
    max_rows = int(cfg.get("sources.max_rows_per_query"))
    timeout_sec = int(cfg.get("sources.query_timeout_sec"))
    configured_users_table = str(cfg.get("auth.users_table") or "")

    try:
        parsed = sqlglot.parse(sql, read=dialect)
    except ParseError as exc:
        raise SqlSafetyError(svc.get_message("MSG-SQL-21", error=exc)) from exc

    if not parsed or len(parsed) != 1 or parsed[0] is None:
        raise SqlSafetyError(svc.get_message("MSG-SQL-22"))

    stmt = parsed[0]
    if not isinstance(stmt, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
        raise SqlSafetyError(svc.get_message("MSG-SQL-23", stmt_type=type(stmt).__name__))

    _validate_ast_allowlist(stmt, allowed_functions, dialect)
    _validate_from_and_join_sources(stmt)

    # Build normalized allowlist and always-blocked auth users table names (untrimmed).
    normalized_allowed_set: set[str] = set()
    for tbl in allowed_tables:
        parts = [p for p in str(tbl).split(".") if p]
        if parts and not any(_has_edge_whitespace_or_control(p) for p in parts):
            normalized_allowed_set.add(_normalize_table_parts(parts))

    blocked_tables_set: set[str] = {"auth.users_table"}
    if configured_users_table and not _has_edge_whitespace_or_control(configured_users_table):
        blocked_tables_set.add(_normalize_identifier(configured_users_table))

    _validate_identifier_confusables(
        stmt,
        normalized_allowed=frozenset(normalized_allowed_set),
        blocked_tables=frozenset(blocked_tables_set),
    )

    referenced: list[str] = []
    _validate_tables_in_scope(
        stmt,
        frozenset(),
        blocked_tables=frozenset(blocked_tables_set),
        normalized_allowed=frozenset(normalized_allowed_set),
        referenced=referenced,
    )

    bounded_stmt = _apply_row_cap(stmt, max_rows=max_rows, dialect=dialect)
    return GuardedQuery(
        sql=bounded_stmt.sql(dialect=dialect),
        max_rows=max_rows,
        timeout_sec=timeout_sec,
        referenced_tables=tuple(referenced),
        dialect=dialect,
    )
