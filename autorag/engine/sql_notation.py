"""Strict, pure translation from a small T-SQL notation subset to the catalogue PLAN."""
from __future__ import annotations

from dataclasses import dataclass
import datetime as _dt
import re
from typing import Any, Mapping

import sqlglot
from sqlglot import exp

from autorag.engine import catalogue as cg
from autorag.engine import metric_guards as mg


@dataclass(frozen=True)
class Column:
    """One approved logical column presented by a card."""

    id: str
    name: str
    type: str
    nullable: bool
    operations: frozenset[str]
    group: bool = False
    date: bool = False
    collation: str = ""
    identity: bool = False
    product_columns: tuple[str, str] = ()


@dataclass(frozen=True)
class Relation:
    """A card relation plus approved link metadata for safe parent-column bindings."""

    name: str
    columns: tuple[Column, ...]
    row_grain: str = ""
    links: tuple["ApprovedLink", ...] = ()


@dataclass(frozen=True)
class ApprovedLink:
    """A card-visible, explicitly approved many-to-one link descriptor."""

    child_column: str
    parent_relation: str
    parent_column: str
    approved: bool
    many_to_one: bool
    complete: bool = True


@dataclass(frozen=True)
class Refusal:
    code: str
    sentence: str


@dataclass(frozen=True)
class Translation:
    plan: cg.Plan | None = None
    refusal: Refusal | None = None

    @property
    def accepted(self) -> bool:
        return self.plan is not None and self.refusal is None


@dataclass(frozen=True)
class AuditCoverage:
    visited_nodes: int
    populated_fields: int
    consumed_fields: int


_REASONS: Mapping[str, str] = {
    "one_statement": "Use exactly one SQL statement.",
    "input_too_long": "The SQL text exceeds the supplied input limit.",
    "syntax": "The SQL text could not be parsed as the supported T-SQL notation.",
    "unsupported_node": "This SQL construct is not supported by the calculation plan.",
    "unknown_relation": "The relation is not on the approved card.",
    "unknown_name": "A column name is not on the approved card.",
    "ambiguous_name": "A column name matches more than one approved column.",
    "unknown_qualifier": "A column qualifier does not name the approved relation.",
    "unsupported_shape": "The query shape cannot be represented by the calculation plan.",
    "operation_not_approved": "The approved card does not allow this calculation.",
    "bad_type": "The column type does not support this calculation or comparison.",
    "nullable_count": "Counting non-null values is not supported for a nullable column.",
    "distinct_semantics": "Distinct counting needs approved identity and collation semantics.",
    "unsupported_value": "The filter value cannot be represented safely by the calculation plan.",
}


class _Reject(Exception):
    def __init__(self, code: str):
        self.code = code


_COMPARE = {exp.EQ: "=", exp.NEQ: "!=", exp.LT: "<", exp.LTE: "<=", exp.GT: ">", exp.GTE: ">="}
_AGGREGATES = {exp.Sum: "sum", exp.Avg: "average", exp.Min: "smallest", exp.Max: "largest"}


def _numeric(column: Column) -> bool:
    return column.type.split("(", 1)[0].strip().casefold() in mg._NUMERIC_TYPES  # noqa: SLF001


HANDLED_NODE_TYPES = frozenset({exp.Select, exp.From, exp.Table, exp.TableAlias, exp.Join, exp.Identifier, exp.Alias, exp.Column, exp.Count,
                                exp.Sum, exp.Avg, exp.Min, exp.Max, exp.Star, exp.Where, exp.Group, exp.And,
                                exp.EQ, exp.NEQ, exp.LT, exp.LTE, exp.GT, exp.GTE, exp.Literal, exp.Paren,
                                exp.Year, exp.Month, exp.Distinct, exp.Mul})

# AST fields consumed by the subset. Any populated field outside these sets refuses the whole statement.
_CONSUMED_FIELDS: Mapping[type, frozenset[str]] = {
    exp.Select: frozenset({"expressions", "from_", "where", "group", "joins"}),
    exp.From: frozenset({"this"}), exp.Table: frozenset({"this", "alias"}), exp.TableAlias: frozenset({"this"}),
    exp.Join: frozenset({"this", "on", "kind", "side"}),
    exp.Identifier: frozenset({"this", "quoted"}), exp.Alias: frozenset({"this", "alias"}),
    exp.Column: frozenset({"this", "table"}),
    exp.Count: frozenset({"this"}), exp.Sum: frozenset({"this"}), exp.Avg: frozenset({"this"}),
    exp.Min: frozenset({"this"}), exp.Max: frozenset({"this"}), exp.Star: frozenset(),
    exp.Where: frozenset({"this"}), exp.Group: frozenset({"expressions"}), exp.And: frozenset({"this", "expression"}),
    exp.EQ: frozenset({"this", "expression"}), exp.NEQ: frozenset({"this", "expression"}),
    exp.LT: frozenset({"this", "expression"}), exp.LTE: frozenset({"this", "expression"}),
    exp.GT: frozenset({"this", "expression"}), exp.GTE: frozenset({"this", "expression"}),
    exp.Literal: frozenset({"this", "is_string"}), exp.Paren: frozenset({"this"}),
    exp.Year: frozenset({"this"}), exp.Month: frozenset({"this"}), exp.Distinct: frozenset({"expressions"}),
    exp.Mul: frozenset({"this", "expression"}),
}


def node_is_handled(node_type: type) -> bool:
    return node_type in HANDLED_NODE_TYPES


def parse_ast(text: str) -> exp.Expression:
    """Parse one pinned T-SQL statement (exposed for structural coverage tests)."""
    statements = sqlglot.parse(text, read="tsql")
    if len(statements) != 1 or statements[0] is None:
        raise _Reject("one_statement")
    return statements[0]


def _audit(node: exp.Expression) -> AuditCoverage:
    if type(node) not in HANDLED_NODE_TYPES:
        raise _Reject("unsupported_node")
    consumed = _CONSUMED_FIELDS[type(node)]
    populated = {key for key, value in node.args.items()
                 if value is not None and value is not False and value != [] and value != ""}
    if populated - consumed:
        raise _Reject("unsupported_node")
    total_nodes, total_fields = 1, len(populated)
    for child in node.iter_expressions():
        result = _audit(child)
        total_nodes += result.visited_nodes
        total_fields += result.populated_fields
    return AuditCoverage(total_nodes, total_fields, total_fields)


def _plain(node: exp.Expression) -> exp.Expression:
    while isinstance(node, exp.Paren):
        node = node.this
    return node


def _translate(text: str, card: Relation, max_chars: int) -> cg.Plan:
    if len(text) > max_chars:
        raise _Reject("input_too_long")
    try:
        tree = parse_ast(text)
    except _Reject:
        raise
    except Exception as error:
        raise _Reject("syntax") from error
    if not isinstance(tree, exp.Select):
        raise _Reject("unsupported_shape")
    audit = _audit(tree)
    if audit.visited_nodes != sum(1 for _ in tree.walk()) or audit.populated_fields != audit.consumed_fields:
        raise _Reject("unsupported_node")
    if tree.args.get("with_"):
        raise _Reject("unsupported_node")
    source = tree.args.get("from_")
    table = source.this if source else None
    if not isinstance(table, exp.Table) or table.name.casefold() != card.name.strip("[]").casefold():
        raise _Reject("unknown_relation")
    alias = table.args.get("alias")
    qualifier = alias.name if alias else table.name
    joins = tree.args.get("joins") or ()
    qualifiers = {qualifier.casefold(): table.name}
    accepted_link: ApprovedLink | None = None
    parent_table = ""
    parent_qualifier = ""
    if joins:
        if len(joins) != 1:
            raise _Reject("unsupported_node")
        join = joins[0]
        joined = join.this if isinstance(join, exp.Join) else None
        join_kind = (join.args.get("kind") or "").casefold()
        join_side = (join.args.get("side") or "").casefold()
        if (not isinstance(joined, exp.Table) or join_kind not in ("", "inner")
                or join_side not in ("", "inner")):
            raise _Reject("unsupported_node")
        parent_table = joined.name
        parent_alias = joined.args.get("alias")
        parent_qualifier = parent_alias.name if parent_alias else parent_table
        if parent_qualifier.casefold() in qualifiers:
            raise _Reject("unsupported_shape")
        qualifiers[parent_qualifier.casefold()] = parent_table
        links = [link for link in card.links if link.approved and link.many_to_one and link.complete
                 and link.parent_relation.rsplit(".", 1)[-1].strip("[]`\"").casefold() == parent_table.casefold()]
        if not links:
            raise _Reject("unsupported_node")

        def endpoint(link: ApprovedLink, *, child: bool) -> str:
            wanted = link.child_column if child else link.parent_column
            wanted_name = wanted.rsplit(".", 1)[-1].strip("[]`\"").casefold()
            table_name = table.name if child else parent_table
            candidates = [column.id for column in card.columns
                          if column.name.casefold() == wanted_name
                          and column.id.rsplit(".", 1)[0].rsplit(".", 1)[-1].strip("[]`\"").casefold()
                          == table_name.casefold()]
            return candidates[0] if len(candidates) == 1 else ""

        on = join.args.get("on")
        if not isinstance(on, exp.EQ) or not isinstance(on.this, exp.Column) or not isinstance(on.expression, exp.Column):
            raise _Reject("unsupported_node")
        left_qualifier, right_qualifier = on.this.table.casefold(), on.expression.table.casefold()
        left_name, right_name = on.this.name.casefold(), on.expression.name.casefold()
        matches = []
        for link in links:
            child_id, parent_id = endpoint(link, child=True), endpoint(link, child=False)
            if not child_id or not parent_id:
                continue
            child_name, parent_name = child_id.rsplit(".", 1)[-1].casefold(), parent_id.rsplit(".", 1)[-1].casefold()
            if ((left_qualifier == qualifier.casefold() and right_qualifier == parent_qualifier.casefold()
                 and left_name == child_name and right_name == parent_name)
                or (right_qualifier == qualifier.casefold() and left_qualifier == parent_qualifier.casefold()
                    and right_name == child_name and left_name == parent_name)):
                matches.append(link)
        if len(matches) != 1:
            raise _Reject("unsupported_node")
        accepted_link = matches[0]

    def bind(node: exp.Expression) -> Column:
        node = _plain(node)
        if not isinstance(node, exp.Column):
            raise _Reject("unsupported_shape")
        required_table = qualifiers.get(node.table.casefold()) if node.table else None
        if node.table and required_table is None:
            raise _Reject("unknown_qualifier")
        matches = [column for column in card.columns if column.name.casefold() == node.name.casefold()
                   or column.id.rsplit(".", 1)[-1].strip("[]`\"").casefold() == node.name.casefold()]
        if required_table:
            matches = [column for column in matches
                       if column.id.rsplit(".", 1)[0].rsplit(".", 1)[-1].strip("[]`\"").casefold()
                       == required_table.casefold()]
        if not matches:
            raise _Reject("unknown_name")
        if len(matches) != 1:
            raise _Reject("ambiguous_name")
        return matches[0]

    def base_column(column: Column) -> bool:
        return column.id.rsplit(".", 1)[0].rsplit(".", 1)[-1].strip("[]`\"").casefold() == table.name.casefold()

    selected_expressions = list(tree.expressions)
    aliases = [node.args["alias"].name.casefold() for node in selected_expressions
               if isinstance(node, exp.Alias) and node.args.get("alias") is not None]
    if len(aliases) != len(set(aliases)):
        raise _Reject("unsupported_shape")
    fields = [_plain(node.this) if isinstance(node, exp.Alias) else _plain(node) for node in selected_expressions]
    figures = [node for node in fields if isinstance(node, exp.Count) or type(node) in _AGGREGATES]
    projections = [node for node in fields if node not in figures]
    if len(figures) != 1:
        raise _Reject("unsupported_shape")
    figure = figures[0]
    filters: list[dict[str, str]] = []
    split: list[str] = []
    date_column = ""
    year = month = 0
    date_bounds: dict[str, list[tuple[str, str]]] = {}
    if isinstance(figure, exp.Count):
        argument = _plain(figure.this)
        if isinstance(argument, exp.Star):
            if not card.row_grain:
                raise _Reject("bad_type")
            operation, column_id = "rows", card.name
        elif isinstance(argument, exp.Distinct) and len(argument.expressions) == 1:
            selected = bind(argument.expressions[0])
            if accepted_link is not None and not base_column(selected):
                raise _Reject("unsupported_shape")
            if selected.nullable or not selected.identity or not selected.collation:
                raise _Reject("distinct_semantics")
            if "different" not in selected.operations:
                raise _Reject("operation_not_approved")
            operation, column_id = "different", selected.id
        elif isinstance(argument, exp.Column):
            selected = bind(argument)
            if selected.nullable:
                raise _Reject("nullable_count")
            if not card.row_grain:
                raise _Reject("bad_type")
            operation, column_id = "rows", card.name
        else:
            raise _Reject("unsupported_shape")
    else:
        operation = _AGGREGATES.get(type(figure))
        if not operation:
            raise _Reject("unsupported_shape")
        argument = _plain(figure.this)
        if isinstance(argument, exp.Mul):
            first, second = bind(argument.this), bind(argument.expression)
            selected = next((column for column in card.columns if column.product_columns and
                             set(column.product_columns) == {first.id, second.id}), None)
            if selected is None:
                raise _Reject("bad_type")
        else:
            selected = bind(argument)
        if accepted_link is not None and not base_column(selected):
            raise _Reject("unsupported_shape")
        if not _numeric(selected):
            raise _Reject("bad_type")
        if operation not in selected.operations:
            raise _Reject("operation_not_approved")
        operation, column_id = operation, selected.id

    def comparison(node: exp.Expression) -> None:
        node = _plain(node)
        if isinstance(node, exp.And):
            comparison(node.this)
            comparison(node.expression)
            return
        op = _COMPARE.get(type(node))
        if not op:
            raise _Reject("unsupported_node")
        left, right = _plain(node.this), _plain(node.expression)
        if isinstance(left, exp.Literal) and isinstance(right, exp.Column):
            left, right, op = right, left, {"<": ">", "<=": ">=", ">": "<", ">=": "<="}.get(op, op)
        if isinstance(left, exp.Year) and isinstance(right, exp.Literal) and not right.is_string:
            date = bind(left.this)
            if not date.date or op != "=":
                raise _Reject("bad_type")
            date_column, year = date.id, int(right.this)
            return
        if isinstance(left, exp.Month) and isinstance(right, exp.Literal) and not right.is_string:
            date = bind(left.this)
            if not date.date or op != "=":
                raise _Reject("bad_type")
            date_column, month = date.id, int(right.this)
            return
        column = bind(left)
        if isinstance(right, exp.Literal):
            value = str(right.this)
            if right.is_string:
                if column.date and op in (">=", "<"):
                    date_bounds.setdefault(column.id, []).append((op, value))
                    return
                if op != "=" or column.type.split("(", 1)[0].strip().casefold() not in cg.TEXT_TYPES:
                    raise _Reject("bad_type")
            elif not _numeric(column):
                raise _Reject("bad_type")
            elif not cg._STORED_NUMBER.fullmatch(value):  # noqa: SLF001
                raise _Reject("unsupported_value")
        else:
            raise _Reject("unsupported_value")
        filters.append({"column": column.id, "value": value, "op": op})

    where = tree.args.get("where")
    if where:
        comparison(where.this)
    if date_bounds:
        if len(date_bounds) != 1:
            raise _Reject("unsupported_value")
        date_column, bounds = next(iter(date_bounds.items()))
        if len(bounds) != 2 or {operator for operator, _ in bounds} != {">=", "<"}:
            raise _Reject("unsupported_value")
        start = next(value for operator, value in bounds if operator == ">=")
        end = next(value for operator, value in bounds if operator == "<")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", start) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", end):
            raise _Reject("unsupported_value")
        try:
            first, last = _dt.date.fromisoformat(start), _dt.date.fromisoformat(end)
        except ValueError as error:
            raise _Reject("unsupported_value") from error
        if first.month == first.day == 1 and last == _dt.date(first.year + 1, 1, 1):
            year = first.year
        elif first.day == last.day == 1 and last == ( _dt.date(first.year + (first.month == 12), first.month % 12 + 1, 1)):
            year, month = first.year, first.month
        else:
            raise _Reject("unsupported_value")
    group = tree.args.get("group")
    if group:
        for node in group.expressions:
            node = _plain(node)
            if isinstance(node, exp.Year):
                date = bind(node.this)
                if not date.date:
                    raise _Reject("bad_type")
                date_column = date.id
                split.append("year")
            elif isinstance(node, exp.Month):
                date = bind(node.this)
                if not date.date:
                    raise _Reject("bad_type")
                date_column = date.id
                split.append("month")
            else:
                column = bind(node)
                if not column.group:
                    raise _Reject("bad_type")
                split.append(column.id)
    for node in projections:
        if isinstance(node, exp.Year):
            selected_date = bind(node.this)
            expected_split = "year"
            if not selected_date.date or expected_split not in split or selected_date.id != date_column:
                raise _Reject("unsupported_shape")
        elif isinstance(node, exp.Month):
            selected_date = bind(node.this)
            expected_split = "month"
            if not selected_date.date or expected_split not in split or selected_date.id != date_column:
                raise _Reject("unsupported_shape")
        else:
            selected_group = bind(node)
            if selected_group.id not in split:
                raise _Reject("unsupported_shape")
    payload: dict[str, Any] = {"operation": operation, "column": column_id, "filters": filters, "split": split,
                               "year": year, "month": month}
    if date_column:
        payload["date"] = date_column
    try:
        return cg.read_plan(payload)
    except cg.Refused as error:
        raise _Reject("unsupported_shape") from error


def translate(text: str, card: Relation, *, max_chars: int) -> Translation:
    """Return an exact catalogue PLAN or a user-displayable refusal; never execute or repair SQL."""
    try:
        return Translation(plan=_translate(text, card, max_chars))
    except _Reject as error:
        code = error.code if error.code in _REASONS else "unsupported_shape"
        return Translation(refusal=Refusal(code, _REASONS[code]))
