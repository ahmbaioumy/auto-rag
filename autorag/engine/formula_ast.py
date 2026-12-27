"""Formula allow-list check and canonical AST hash (SC 10.4; D5, A8, C1, C8). Parses with sqlglot; never runs SQL.

The allow-list is closed: any node not named here is refused with a single-token reason code. The function set read from
`knowledge.formula_allowed_functions` can only be narrowed; names outside the schema `allowed:` list are refused.
"""

from __future__ import annotations

import hashlib
import math
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Iterable, Iterator, Mapping

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from autorag.engine.config import _G1_PATHS_CONFIG, ConfigError, ConfigService, EngineConfig, _resolve_repo_path, get_message
from autorag.tools.config_loader import load_proof_config, shared_proof_config
from autorag.engine.knowledge_model import canonical_json, sha256_hex

REASON_EMPTY = "EMPTY"
REASON_PARSE_ERROR = "PARSE_ERROR"
REASON_RAW_SQL = "RAW_SQL"
REASON_NESTED_AGGREGATE = "NESTED_AGGREGATE"
REASON_AGGREGATE_IN_PREDICATE = "AGGREGATE_IN_PREDICATE"
REASON_FUNCTION_NOT_ALLOWED = "FUNCTION_NOT_ALLOWED"
REASON_UNKNOWN_IDENTIFIER = "UNKNOWN_IDENTIFIER"
REASON_PARAMETER_REFERENCE = "PARAMETER_REFERENCE"
_FORMULA_LABEL_KEY = "MSG-KNW-FORMULA-LABEL"
_NODE_DISTINCT = "DISTINCT"
_NODE_BRANCH = "BRANCH"
BRANCH_NODE = exp.Case
_BRANCH_KEYWORD = BRANCH_NODE.key.upper()
REASON_QUALIFIED_NAME = "QUALIFIED_NAME"
REASON_QUOTED_IDENTIFIER = "QUOTED_IDENTIFIER"
REASON_COMPARISON_OUTSIDE_PREDICATE = "COMPARISON_OUTSIDE_PREDICATE"
REASON_NOT_A_PREDICATE = "NOT_A_PREDICATE"
REASON_DIMENSION_OUTSIDE_PREDICATE = "DIMENSION_OUTSIDE_PREDICATE"
REASON_STRING_LITERAL = "STRING_LITERAL"
REASON_CAST_NOT_NUMERIC = "CAST_NOT_NUMERIC"
REASON_STAR = "STAR"
REASON_UNSUPPORTED_NODE = "UNSUPPORTED_NODE"
REASON_ARGUMENT_COUNT = "ARGUMENT_COUNT"

_FN_FUNCTIONS = "knowledge.formula_allowed_functions"
_FN_DIALECT = "knowledge.formula_dialect"
_AGGREGATES: dict[type, str] = {exp.Sum: "SUM", exp.Count: "COUNT", exp.Avg: "AVG", exp.Min: "MIN", exp.Max: "MAX"}
_SCALARS: dict[type, str] = {exp.Abs: "ABS", exp.Nullif: "NULLIF", exp.Coalesce: "COALESCE"}
_CAST = "CAST"
_COMPARE: dict[type, str] = {exp.EQ: "eq", exp.NEQ: "ne", exp.GT: "gt", exp.GTE: "ge", exp.LT: "lt", exp.LTE: "le"}
_COMMUTATIVE: dict[type, str] = {exp.Add: "add", exp.Mul: "mul"}
_ORDERED: dict[type, str] = {exp.Sub: "sub", exp.Div: "div"}
_LOGIC: dict[type, str] = {exp.And: "and", exp.Or: "or"}
_NON_ADDITIVE = "non_additive"
_QUERY_NODES = (exp.Select, exp.Subquery, exp.Union)
_DECIMAL_MARKS = (".", "e", "E")


class _Refuse(Exception):
    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True)
class FormulaCheck:
    ok: bool
    reason: str | None = None
    detail: str = ""
    message: str = ""
    subject: str | None = None
    ast: dict[str, Any] | None = None
    where_ast: dict[str, Any] | None = None
    formula_hash: str | None = None
    dialect: str | None = None
    sqlglot_version: str | None = None
    row_ratio_average: bool = False
    additivity: str | None = None
    referenced: tuple[str, ...] = field(default_factory=tuple)


_CONTEXT: dict[str, tuple[EngineConfig, frozenset[str], frozenset[str]]] = {}


_PINNED: ContextVar[tuple[EngineConfig, frozenset[str], frozenset[str]] | None] = ContextVar("formula_context", default=None)


@contextmanager
def one_context() -> Iterator[None]:
    """Many formulas checked in one piece of work read the schema and the defaults file once, not once each."""
    token = _PINNED.set(_context())
    try:
        yield
    finally:
        _PINNED.reset(token)


def _context() -> tuple[EngineConfig, frozenset[str], frozenset[str]]:
    """Default config, schema function superset and dialect list; reused only while the schema and defaults file contents are unchanged."""
    pinned = _PINNED.get()
    if pinned is not None:
        return pinned
    paths = shared_proof_config(_G1_PATHS_CONFIG)["paths"]  # read only: a copy of the whole file per formula check was slow
    stamp = sha256_hex(
        "".join(hashlib.sha256(_resolve_repo_path(paths[k]).read_bytes()).hexdigest() for k in ("schema_path", "defaults_path"))
    )
    if stamp not in _CONTEXT:
        service = ConfigService()
        _CONTEXT.clear()
        _CONTEXT[stamp] = (service.load(), frozenset(service.schema_allowed(_FN_FUNCTIONS)), frozenset(service.schema_allowed(_FN_DIALECT)))
    return _CONTEXT[stamp]


def _default_config() -> EngineConfig:
    return _context()[0]


def _schema_superset() -> frozenset[str]:
    return _context()[1]


def _dialects() -> frozenset[str]:
    return _context()[2]


def resolve_allowed_functions(
    config: EngineConfig | None,
    service: ConfigService | None = None,
    requested: Iterable[str] | None = None,
) -> frozenset[str]:
    """The function set in force: the config value (or `requested`), refused when it names anything outside the schema list."""
    superset = frozenset(service.schema_allowed(_FN_FUNCTIONS)) if service is not None else _schema_superset()
    names = frozenset(requested) if requested is not None else frozenset((config or _default_config()).get(_FN_FUNCTIONS))
    if not names <= superset:
        raise ConfigError(get_message("MSG-KNW-11"))
    return names


REFUSAL_MESSAGES: dict[str, str] = {
    REASON_EMPTY: "MSG-KNW-22",
    REASON_PARSE_ERROR: "MSG-KNW-23",
    REASON_RAW_SQL: "MSG-KNW-24",
    REASON_NESTED_AGGREGATE: "MSG-KNW-25",
    REASON_AGGREGATE_IN_PREDICATE: "MSG-KNW-26",
    REASON_FUNCTION_NOT_ALLOWED: "MSG-KNW-27",
    REASON_UNKNOWN_IDENTIFIER: "MSG-KNW-28",
    REASON_PARAMETER_REFERENCE: "MSG-KNW-21",
    REASON_QUALIFIED_NAME: "MSG-KNW-29",
    REASON_QUOTED_IDENTIFIER: "MSG-KNW-30",
    REASON_COMPARISON_OUTSIDE_PREDICATE: "MSG-KNW-31",
    REASON_NOT_A_PREDICATE: "MSG-KNW-32",
    REASON_DIMENSION_OUTSIDE_PREDICATE: "MSG-KNW-33",
    REASON_STRING_LITERAL: "MSG-KNW-34",
    REASON_CAST_NOT_NUMERIC: "MSG-KNW-35",
    REASON_STAR: "MSG-KNW-36",
    REASON_UNSUPPORTED_NODE: "MSG-KNW-37",
    REASON_ARGUMENT_COUNT: "MSG-KNW-38",
}


def _plain_message(item_label: str, reason: str, detail: str) -> str:
    return get_message(REFUSAL_MESSAGES[reason], kpi_id=item_label, ident=detail)


def refusal_message(item_label: str, res: FormulaCheck) -> str:
    return _plain_message(item_label, res.reason or REASON_UNSUPPORTED_NODE, res.detail or "")


def normalized_formula_text(tree: dict[str, Any] | None) -> str:
    """Readable expression rendered from the canonical AST used by formula_hash; checking it again gives the same hash.
    Every arithmetic, AND/OR and NOT group is bracketed, so no reader (or the checker) has to guess precedence."""
    if not isinstance(tree, dict):
        return ""
    tag = tree.get("t")
    args = tree.get("a") or []
    if tag == "col":
        return str(tree.get("n", ""))
    if tag == "num":
        return str(tree.get("v", ""))
    if tag == "str":
        return "'" + str(tree.get("v", "")).replace("'", "''") + "'"
    if tag == "neg":
        inner = normalized_formula_text(args[0] if args else None)
        return "-(" + inner + ")" if inner[:1] == "-" else "-" + inner
    if tag in {"add", "mul", "sub", "div"}:
        op = {"add": " + ", "mul": " * ", "sub": " - ", "div": " / "}[tag]
        return "(" + op.join(normalized_formula_text(v) for v in args) + ")"
    if tag == "fn":
        name = str(tree.get("n", ""))
        shown = ", ".join(normalized_formula_text(v) for v in args)
        target = tree.get("ty") or tree.get("to")
        if name == "CAST" and target:
            return f"{name}({shown} AS {target})"
        return f"{name}(DISTINCT {shown})" if tree.get("d") else f"{name}({shown})"
    if tag == "switch":
        whens = " ".join("WHEN " + normalized_formula_text(w.get("c")) + " THEN " + normalized_formula_text(w.get("v")) for w in tree.get("w", []))
        other = " ELSE " + normalized_formula_text(tree["e"]) if tree.get("e") else ""
        return f"{_BRANCH_KEYWORD} {whens}{other} END"
    if tag == "in":
        return normalized_formula_text(args[0] if args else None) + " IN (" + ", ".join(normalized_formula_text(v) for v in tree.get("v", [])) + ")"
    if tag in {"eq", "ne", "gt", "ge", "lt", "le"}:
        op = {"eq": " = ", "ne": " <> ", "gt": " > ", "ge": " >= ", "lt": " < ", "le": " <= "}[tag]
        return op.join(normalized_formula_text(v) for v in args)
    if tag in {"and", "or"}:
        return "(" + {"and": " AND ", "or": " OR "}[tag].join(normalized_formula_text(v) for v in args) + ")"
    if tag == "isnull":
        return normalized_formula_text(args[0] if args else None) + " IS NULL"
    if tag == "not":
        child = args[0] if args else None
        inner = normalized_formula_text(child)
        return "NOT " + inner if isinstance(child, dict) and child.get("t") in {"and", "or"} else "NOT (" + inner + ")"
    return ""


def _is_number(value: object) -> bool:
    """Only a finite int or float (never bool or text) may be written into a formula."""
    return type(value) in (int, float) and math.isfinite(value)


class _Walker:
    def __init__(
        self, measures: frozenset[str], dimensions: frozenset[str], parameters: frozenset[str], allowed: frozenset[str],
        values: Mapping[str, int | float] | None = None,
    ) -> None:
        self.values = dict(values or {})
        self.measures = measures
        self.dimensions = dimensions
        self.parameters = parameters
        self.allowed = allowed
        self.refs: set[str] = set()
        self.row_ratio = False

    def _fn_allowed(self, name: str) -> None:
        if name not in self.allowed:
            raise _Refuse(REASON_FUNCTION_NOT_ALLOWED, name)

    @staticmethod
    def _unwrap(node: exp.Expression) -> exp.Expression:
        while isinstance(node, exp.Paren):
            node = node.this
        return node

    def column(self, node: exp.Column, *, in_pred: bool, in_distinct: bool) -> dict[str, Any]:
        if isinstance(node.this, exp.Star):
            raise _Refuse(REASON_STAR)
        if node.args.get("table") or node.args.get("db") or node.args.get("catalog"):
            raise _Refuse(REASON_QUALIFIED_NAME, node.sql())
        ident = node.this
        if isinstance(ident, exp.Identifier) and ident.args.get("quoted"):
            raise _Refuse(REASON_QUOTED_IDENTIFIER, ident.name)
        name = node.name
        if name in self.measures:
            self.refs.add(name)
            return {"t": "col", "n": name}
        if name in self.dimensions:
            if not (in_pred or in_distinct):
                raise _Refuse(REASON_DIMENSION_OUTSIDE_PREDICATE, name)
            self.refs.add(name)
            return {"t": "col", "n": name}
        if name in self.parameters and _is_number(self.values.get(name)):
            text = repr(self.values[name])
            return {"t": "num", "v": text, "k": "dec" if any(mark in text for mark in _DECIMAL_MARKS) else "int"}
        if name in self.parameters:
            raise _Refuse(REASON_PARAMETER_REFERENCE, name)
        raise _Refuse(REASON_UNKNOWN_IDENTIFIER, name)

    def literal(self, node: exp.Literal, *, str_ok: bool) -> dict[str, Any]:
        text = node.this
        if node.is_string:
            if not str_ok:
                raise _Refuse(REASON_STRING_LITERAL)
            return {"t": "str", "v": text}
        kind = "dec" if any(mark in text for mark in _DECIMAL_MARKS) else "int"
        return {"t": "num", "v": text, "k": kind}

    def flatten(self, node: exp.Expression, cls: type, args: list[exp.Expression]) -> None:
        node = self._unwrap(node)
        if type(node) is cls:
            self.flatten(node.this, cls, args)
            self.flatten(node.expression, cls, args)
        else:
            args.append(node)

    def expr(self, node: exp.Expression, *, in_agg: bool = False, in_pred: bool = False, str_ok: bool = False, in_distinct: bool = False) -> dict[str, Any]:
        node = self._unwrap(node)
        kw = {"in_agg": in_agg, "in_pred": in_pred}
        if isinstance(node, _QUERY_NODES):
            raise _Refuse(REASON_RAW_SQL)
        if isinstance(node, exp.Column):
            return self.column(node, in_pred=in_pred, in_distinct=in_distinct)
        if isinstance(node, exp.Literal):
            return self.literal(node, str_ok=str_ok)
        if isinstance(node, exp.Star):
            raise _Refuse(REASON_STAR)
        if isinstance(node, exp.Neg):
            return {"t": "neg", "a": [self.expr(node.this, **kw)]}
        if type(node) in _COMMUTATIVE:
            parts: list[exp.Expression] = []
            self.flatten(node, type(node), parts)
            conv = sorted((self.expr(p, **kw) for p in parts), key=canonical_json)
            return {"t": _COMMUTATIVE[type(node)], "a": conv}
        if type(node) in _ORDERED:
            return {"t": _ORDERED[type(node)], "a": [self.expr(node.this, **kw), self.expr(node.expression, **kw)]}
        if type(node) in _COMPARE or type(node) in _LOGIC or isinstance(node, (exp.Not, exp.In)):
            raise _Refuse(REASON_COMPARISON_OUTSIDE_PREDICATE)
        if type(node) in _AGGREGATES:
            return self.aggregate(node, **kw)
        if type(node) in _SCALARS:
            name = _SCALARS[type(node)]
            self._fn_allowed(name)
            args = [node.this, node.args.get("expression"), *node.args.get("expressions", [])]
            return {"t": "fn", "n": name, "a": [self.expr(a, **kw) for a in args if a is not None]}
        if type(node) is exp.Cast:
            self._fn_allowed(_CAST)
            target = node.args["to"]
            kind = target.this
            if kind not in exp.DataType.NUMERIC_TYPES:
                raise _Refuse(REASON_CAST_NOT_NUMERIC, str(getattr(kind, "value", kind)))
            return {"t": "fn", "n": _CAST, "a": [self.expr(node.this, **kw)], "to": str(getattr(kind, "value", kind)), "ty": target.sql()}
        if isinstance(node, BRANCH_NODE):
            return self.branch(node, **kw)
        if isinstance(node, exp.Func):
            raise _Refuse(REASON_FUNCTION_NOT_ALLOWED, node.sql_name())
        raise _Refuse(REASON_UNSUPPORTED_NODE, type(node).__name__)

    def aggregate(self, node: exp.Expression, *, in_agg: bool, in_pred: bool) -> dict[str, Any]:
        name = _AGGREGATES[type(node)]
        if in_agg:
            raise _Refuse(REASON_NESTED_AGGREGATE, name)
        if in_pred:
            raise _Refuse(REASON_AGGREGATE_IN_PREDICATE, name)
        self._fn_allowed(name)
        arg = node.this
        distinct = isinstance(arg, exp.Distinct)
        if distinct:
            if name != "COUNT":
                raise _Refuse(REASON_UNSUPPORTED_NODE, _NODE_DISTINCT)
            inner = arg.expressions
            if len(inner) != 1:
                raise _Refuse(REASON_ARGUMENT_COUNT, name)
            conv = self.expr(inner[0], in_agg=True, in_distinct=True)
            return {"t": "fn", "n": name, "d": True, "a": [conv]}
        if arg is None or node.args.get("expressions"):
            raise _Refuse(REASON_ARGUMENT_COUNT, name)
        conv = self.expr(arg, in_agg=True)
        if name == "AVG" and self.has_division(conv):
            self.row_ratio = True
        return {"t": "fn", "n": name, "a": [conv]}

    @classmethod
    def has_division(cls, tree: Any) -> bool:
        if isinstance(tree, dict):
            return tree.get("t") == "div" or any(cls.has_division(v) for v in tree.values())
        if isinstance(tree, list):
            return any(cls.has_division(v) for v in tree)
        return False

    def branch(self, node: Any, *, in_agg: bool, in_pred: bool) -> dict[str, Any]:
        if node.args.get("this") is not None:
            raise _Refuse(REASON_UNSUPPORTED_NODE, _NODE_BRANCH)
        branches = []
        for branch in node.args.get("ifs", []):
            cond = self.pred(branch.this, in_agg=in_agg)
            branches.append({"c": cond, "v": self.expr(branch.args["true"], in_agg=in_agg, in_pred=in_pred)})
        default = node.args.get("default")
        return {"t": "switch", "w": branches, "e": self.expr(default, in_agg=in_agg, in_pred=in_pred) if default is not None else None}

    def pred(self, node: exp.Expression, *, in_agg: bool = False) -> dict[str, Any]:
        node = self._unwrap(node)
        if type(node) in _LOGIC:
            parts: list[exp.Expression] = []
            self.flatten(node, type(node), parts)
            conv = sorted((self.pred(p, in_agg=in_agg) for p in parts), key=canonical_json)
            return {"t": _LOGIC[type(node)], "a": conv}
        if isinstance(node, exp.Not):
            return {"t": "not", "a": [self.pred(node.this, in_agg=in_agg)]}
        if type(node) in _COMPARE:
            kw = {"in_agg": in_agg, "in_pred": True, "str_ok": True}
            return {"t": _COMPARE[type(node)], "a": [self.expr(node.this, **kw), self.expr(node.expression, **kw)]}
        if isinstance(node, exp.In):
            kw = {"in_agg": in_agg, "in_pred": True, "str_ok": True}
            items = [self.expr(v, **kw) for v in node.expressions]
            return {"t": "in", "a": [self.expr(node.this, **kw)], "v": items}
        if isinstance(node, exp.Is) and isinstance(node.expression, exp.Null):  # "has no value"
            return {"t": "isnull", "a": [self.expr(node.this, in_agg=in_agg, in_pred=True, str_ok=True)]}
        if isinstance(node, _QUERY_NODES):
            raise _Refuse(REASON_RAW_SQL)
        raise _Refuse(REASON_NOT_A_PREDICATE)


def _parse(text: str, dialect: str) -> exp.Expression:
    try:
        parsed = sqlglot.parse(text, read=dialect)
    except SqlglotError as exc:
        raise _Refuse(REASON_PARSE_ERROR) from exc
    if len(parsed) != 1 or parsed[0] is None:
        raise _Refuse(REASON_PARSE_ERROR)
    return parsed[0]


def check_formula(
    text: str,
    *,
    measures: Iterable[str],
    dimensions: Iterable[str] = (),
    dialect: str | None = None,
    allowed_functions: Iterable[str] | None = None,
    where: str | None = None,
    config: EngineConfig | None = None,
    parameters: Iterable[str] = (),
    parameter_values: Mapping[str, int | float] | None = None,
) -> FormulaCheck:
    cfg = config or _default_config()
    use_dialect = dialect or cfg.get(_FN_DIALECT)
    if use_dialect not in _dialects():
        raise ValueError(get_message("MSG-KNW-20"))
    allowed = resolve_allowed_functions(cfg, None, allowed_functions if allowed_functions is not None else None)
    version = sqlglot.__version__
    walker = _Walker(frozenset(measures), frozenset(dimensions), frozenset(parameters), allowed, parameter_values)
    subject: str | None = None
    try:
        if not text or not text.strip():
            raise _Refuse(REASON_EMPTY)
        root = _parse(text, use_dialect)
        if isinstance(root, _QUERY_NODES) or root.find(*_QUERY_NODES) is not None:
            raise _Refuse(REASON_RAW_SQL)
        body: exp.Expression = root
        if (
            type(root) is exp.EQ
            and isinstance(root.this, exp.Column)
            and not root.this.args.get("table")
            and not (isinstance(root.this.this, exp.Identifier) and root.this.this.args.get("quoted"))
            and root.this.name not in walker.dimensions
        ):
            subject = root.this.name
            body = root.expression
        ast = walker.expr(body)
        where_ast = None
        if where is not None and where.strip():
            where_root = _parse(where, use_dialect)
            where_ast = walker.pred(where_root)
    except _Refuse as refuse:
        message = _plain_message(get_message(_FORMULA_LABEL_KEY), refuse.reason, refuse.detail or "")
        return FormulaCheck(ok=False, reason=refuse.reason, detail=refuse.detail, message=message, dialect=use_dialect, sqlglot_version=version)
    digest = sha256_hex(canonical_json({"ast": ast, "dialect": use_dialect, "sqlglot_version": version, "where": where_ast}))
    return FormulaCheck(
        ok=True,
        subject=subject,
        ast=ast,
        where_ast=where_ast,
        formula_hash=digest,
        dialect=use_dialect,
        sqlglot_version=version,
        row_ratio_average=walker.row_ratio,
        additivity=_NON_ADDITIVE if walker.row_ratio else None,
        referenced=tuple(sorted(walker.refs)),
    )
