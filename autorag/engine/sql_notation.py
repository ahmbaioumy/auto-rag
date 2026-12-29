"""Strict, pure translation from a small T-SQL notation subset to the catalogue PLAN."""
from __future__ import annotations

from dataclasses import dataclass
import datetime as _dt
import re
from typing import Any, Mapping

import sqlglot
from sqlglot import exp
from sqlglot.dialects.tsql import TSQL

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
    entity_key: str = ""  # the column the engine also groups by when this one is part of a thing's name


@dataclass(frozen=True)
class Relation:
    """A card relation plus approved link metadata for safe parent-column bindings."""

    name: str
    columns: tuple[Column, ...]
    row_grain: str = ""
    links: tuple["ApprovedLink", ...] = ()
    table_id: str = ""  # the catalogue's id of the table itself (what a row count names)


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


_REASONS: Mapping[str, str] = {
    "one_statement": "Use exactly one SQL statement.",
    "input_too_long": "The SQL text exceeds the supplied input limit.",
    "syntax": "The SQL text could not be parsed as the supported T-SQL notation.",
    "unsupported_node": "The app cannot calculate this SQL construct yet.",
    "unknown_relation": "The relation is not on the approved card.",
    "unknown_name": "A column name is not on the approved card.",
    "ambiguous_name": "A column name matches more than one approved column.",
    "unknown_qualifier": "A column qualifier does not name the approved relation.",
    "unsupported_shape": "The app cannot calculate a query of this shape yet.",
    "operation_not_approved": "The approved card does not allow this calculation.",
    "bad_type": "The column type does not support this calculation or comparison.",
    "nullable_count": "The app cannot count the non-empty values of a column that can be empty yet.",
    "distinct_semantics": "Distinct counting needs approved identity and collation semantics.",
    "unsupported_value": "The app cannot apply this filter value exactly yet.",
    "several_dates": "The app can use only one date column in one calculation.",
    "period_conflict": "The app cannot combine these period conditions yet.",
    "open_month": "The app cannot group by month across several years yet.",
    "empty_dates": "The app cannot group by a date that can be empty yet.",
    "empty_link": "The app cannot join over a link with empty or unmatched rows yet.",
    "several_links": "Two connections lead to that table, so the app cannot tell which one is meant.",
    "entity_grouping": "The app groups things with names one by one, not by equal names.",
}


class _Reject(Exception):
    def __init__(self, code: str):
        self.code = code


class _Notation(TSQL):
    """T-SQL as the one pinned reading; backticks are tolerated around names."""

    class Tokenizer(TSQL.Tokenizer):
        IDENTIFIERS = [*TSQL.Tokenizer.IDENTIFIERS, "`"]


_COMPARE = {exp.EQ: "=", exp.NEQ: "!=", exp.LT: "<", exp.LTE: "<=", exp.GT: ">", exp.GTE: ">="}
_SWAPPED = {"<": ">", "<=": ">=", ">": "<", ">=": "<="}
_AGGREGATES = {exp.Sum: "sum", exp.Avg: "average", exp.Min: "smallest", exp.Max: "largest"}
_PARSER_DEFAULT_DATE = "1900-01-01"  # what the parser itself puts beside the column of YEAR()/MONTH(); not user input


def _numeric(column: Column) -> bool:
    return column.type.split("(", 1)[0].strip().casefold() in mg._NUMERIC_TYPES  # noqa: SLF001


def _last(identifier: str) -> str:
    return identifier.rsplit(".", 1)[-1].strip("[]`\"")


def _table_of(column: Column) -> str:
    return _last(column.id.rsplit(".", 1)[0]).casefold()


# AST fields understood by the subset. Any populated field outside these sets refuses the whole statement.
_CONSUMED_FIELDS: Mapping[type, frozenset[str]] = {
    exp.Select: frozenset({"expressions", "from_", "where", "group", "joins"}),
    exp.From: frozenset({"this"}), exp.Table: frozenset({"this", "alias"}), exp.TableAlias: frozenset({"this"}),
    exp.Join: frozenset({"this", "on", "kind"}),
    exp.Identifier: frozenset({"this", "quoted"}), exp.Alias: frozenset({"this", "alias"}),
    exp.Column: frozenset({"this", "table"}),
    exp.Count: frozenset({"this"}), exp.Sum: frozenset({"this"}), exp.Avg: frozenset({"this"}),
    exp.Min: frozenset({"this"}), exp.Max: frozenset({"this"}), exp.Star: frozenset(),
    exp.Where: frozenset({"this"}), exp.Group: frozenset({"expressions"}), exp.And: frozenset({"this", "expression"}),
    exp.EQ: frozenset({"this", "expression"}), exp.NEQ: frozenset({"this", "expression"}),
    exp.LT: frozenset({"this", "expression"}), exp.LTE: frozenset({"this", "expression"}),
    exp.GT: frozenset({"this", "expression"}), exp.GTE: frozenset({"this", "expression"}),
    exp.Literal: frozenset({"this", "is_string"}), exp.Paren: frozenset({"this"}),
    exp.Year: frozenset({"this"}), exp.Month: frozenset({"this"}), exp.TsOrDsToDate: frozenset({"this", "default_date"}),
    exp.Distinct: frozenset({"expressions"}), exp.Mul: frozenset({"this", "expression"}),
}
HANDLED_NODE_TYPES = frozenset(_CONSUMED_FIELDS)


def node_is_handled(node_type: type) -> bool:
    return node_type in HANDLED_NODE_TYPES


def parse_ast(text: str) -> exp.Expression:
    """Parse one pinned T-SQL statement (exposed for structural coverage tests)."""
    statements = sqlglot.parse(text, read=_Notation)
    if len(statements) != 1 or statements[0] is None:
        raise _Reject("one_statement")
    return statements[0]


def _audit(tree: exp.Expression) -> None:
    """The first gate: only known node types with only known fields."""
    for node in tree.walk():
        if type(node) not in HANDLED_NODE_TYPES:
            raise _Reject("unsupported_node")
        populated = {key for key, value in node.args.items()
                     if value is not None and value is not False and value != [] and value != ""}
        if populated - _CONSUMED_FIELDS[type(node)]:
            raise _Reject("unsupported_node")


class _Used:
    """The second gate: a node counts only when a handler has read it at the place where it acts on it."""

    def __init__(self) -> None:
        self.ids: set[int] = set()

    def __call__(self, node: Any) -> Any:
        self.ids.add(id(node))
        return node

    def name(self, node: Any) -> str:
        if not isinstance(node, exp.Identifier):
            raise _Reject("unsupported_shape")
        return str(self(node).this)

    def all_of(self, tree: exp.Expression) -> None:
        if any(id(node) not in self.ids for node in tree.walk()):
            raise _Reject("unsupported_node")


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
    _audit(tree)
    used = _Used()
    used(tree)

    def plain(node: Any) -> Any:
        while isinstance(node, exp.Paren):
            node = used(node).this
        return node

    def table_names(node: exp.Table) -> tuple[str, str]:
        """(table, the name it goes by in this query)."""
        name = used.name(used(node).this)
        alias = node.args.get("alias")
        return name, used.name(used(alias).this) if alias is not None else name

    source = tree.args.get("from_")
    table_node = source.this if source else None
    if not isinstance(table_node, exp.Table):
        raise _Reject("unknown_relation")
    used(source)
    table, qualifier = table_names(table_node)
    if table.casefold() != _last(card.name).casefold():
        raise _Reject("unknown_relation")
    qualifiers = {qualifier.casefold(): table}
    joins = tree.args.get("joins") or ()
    joined = False
    if joins:
        if len(joins) != 1:
            raise _Reject("unsupported_node")
        join = used(joins[0])
        parent = join.this
        if not isinstance(parent, exp.Table) or str(join.args.get("kind") or "").casefold() not in ("", "inner"):
            raise _Reject("unsupported_node")
        parent_table, parent_qualifier = table_names(parent)
        if parent_qualifier.casefold() in qualifiers or parent_table.casefold() == table.casefold():
            raise _Reject("unsupported_shape")  # a table joined to itself: its columns could not be told apart
        qualifiers[parent_qualifier.casefold()] = parent_table
        links = [link for link in card.links if link.approved and link.many_to_one
                 and _last(link.parent_relation).casefold() == parent_table.casefold()]
        if not links:
            raise _Reject("unsupported_node")
        if len(links) > 1:
            raise _Reject("several_links")
        link = links[0]

        def endpoint(wanted: str, owner: str) -> Column:
            found = [column for column in card.columns
                     if column.name.casefold() == _last(wanted).casefold() and _table_of(column) == owner.casefold()]
            if len(found) != 1:
                raise _Reject("unsupported_node")
            return found[0]

        child_key, parent_key = endpoint(link.child_column, table), endpoint(link.parent_column, parent_table)
        on = join.args.get("on")
        if not isinstance(on, exp.EQ) or not isinstance(on.this, exp.Column) or not isinstance(on.expression, exp.Column):
            raise _Reject("unsupported_node")
        used(on)
        sides = set()
        for side in (on.this, on.expression):
            used(side)
            owner = side.args.get("table")
            sides.add((used.name(owner).casefold() if owner is not None else "", used.name(side.this).casefold()))
        if sides != {(qualifier.casefold(), _last(child_key.id).casefold()),
                     (parent_qualifier.casefold(), _last(parent_key.id).casefold())}:
            raise _Reject("unsupported_node")
        # INNER JOIN drops the rows without a parent; the PLAN would not: only a link without such rows is the same
        if child_key.nullable or not link.complete:
            raise _Reject("empty_link")
        joined = True

    def bind(node: Any) -> Column:
        node = plain(node)
        if not isinstance(node, exp.Column):
            raise _Reject("unsupported_shape")
        used(node)
        name = used.name(node.this).casefold()
        owner = node.args.get("table")
        if owner is not None:
            required = qualifiers.get(used.name(owner).casefold())
            if required is None:
                raise _Reject("unknown_qualifier")
            tables = {required.casefold()}
        else:  # only the tables the query names, as a database would
            tables = {value.casefold() for value in qualifiers.values()}
        matches = [column for column in card.columns if _table_of(column) in tables
                   and (column.name.casefold() == name or _last(column.id).casefold() == name)]
        if not matches:
            raise _Reject("unknown_name")
        if len(matches) != 1:
            raise _Reject("ambiguous_name")
        return matches[0]

    def base_column(column: Column) -> bool:
        return _table_of(column) == table.casefold()

    date_columns: dict[str, Column] = {}

    def date_part(node: Any) -> Column:
        """The date column inside YEAR(...) or MONTH(...)."""
        inner = used(node).this
        if isinstance(inner, exp.TsOrDsToDate):
            default = used(inner).args.get("default_date")
            if default is not None:
                if not (isinstance(default, exp.Literal) and default.is_string and default.this == _PARSER_DEFAULT_DATE):
                    raise _Reject("unsupported_node")
                used(default)
            inner = inner.this
        column = bind(inner)
        if not column.date:
            raise _Reject("bad_type")
        date_columns[column.id] = column
        return column

    # ---- the figure ----------------------------------------------------------------------------------------------------
    aliases: list[str] = []
    fields: list[Any] = []
    for item in tree.expressions:
        if isinstance(item, exp.Alias):
            used(item)
            aliases.append(used.name(item.args.get("alias")).casefold())
            item = item.this
        fields.append(plain(item))
    if len(aliases) != len(set(aliases)):
        raise _Reject("unsupported_shape")
    figures = [node for node in fields if isinstance(node, exp.Count) or type(node) in _AGGREGATES]
    if len(figures) != 1:
        raise _Reject("unsupported_shape")
    figure = used(figures[0])
    rows_of = card.table_id or card.name
    if isinstance(figure, exp.Count):
        argument = plain(figure.this)
        if isinstance(argument, exp.Star):
            used(argument)
            if not card.row_grain:
                raise _Reject("bad_type")
            operation, column_id = "rows", rows_of
        elif isinstance(argument, exp.Distinct) and len(argument.expressions) == 1:
            used(argument)
            selected = bind(argument.expressions[0])
            if joined and not base_column(selected):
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
            operation, column_id = "rows", rows_of
        else:
            raise _Reject("unsupported_shape")
    else:
        operation = _AGGREGATES[type(figure)]
        argument = plain(figure.this)
        if isinstance(argument, exp.Mul):
            used(argument)
            first, second = bind(argument.this), bind(argument.expression)
            selected = next((column for column in card.columns if column.product_columns and first.id != second.id
                             and set(column.product_columns) == {first.id, second.id}), None)
            if selected is None:
                raise _Reject("bad_type")
        else:
            selected = bind(argument)
        if joined and not base_column(selected):
            raise _Reject("unsupported_shape")
        if not _numeric(selected):
            raise _Reject("bad_type")
        if operation not in selected.operations:
            raise _Reject("operation_not_approved")
        column_id = selected.id

    # ---- the conditions ------------------------------------------------------------------------------------------------
    filters: list[dict[str, str]] = []
    periods: dict[type, int] = {}  # exp.Year / exp.Month -> the value of the one condition
    date_bounds: dict[str, list[tuple[str, str]]] = {}

    def comparison(node: Any) -> None:
        node = plain(node)
        if isinstance(node, exp.And):
            used(node)
            comparison(node.this)
            comparison(node.expression)
            return
        op = _COMPARE.get(type(node))
        if not op:
            raise _Reject("unsupported_node")
        used(node)
        left, right = plain(node.this), plain(node.expression)
        if isinstance(left, exp.Literal) and isinstance(right, exp.Column):
            left, right, op = right, left, _SWAPPED.get(op, op)
        if not isinstance(right, exp.Literal):
            raise _Reject("unsupported_value")
        used(right)
        value = str(right.this)
        if isinstance(left, (exp.Year, exp.Month)):
            date_part(left)
            part = type(left)
            if op != "=" or right.is_string:
                raise _Reject("bad_type")
            if part in periods:
                raise _Reject("period_conflict")
            highest = 12 if part is exp.Month else _dt.MAXYEAR - 1
            if not re.fullmatch(r"\d{1,4}", value) or not 1 <= int(value) <= highest:
                raise _Reject("unsupported_value")  # 0 would read as "no period" in the plan
            periods[part] = int(value)
            return
        column = bind(left)
        if right.is_string:
            if column.date and op in (">=", "<"):
                date_columns[column.id] = column
                date_bounds.setdefault(column.id, []).append((op, value))
                return
            if op != "=" or column.type.split("(", 1)[0].strip().casefold() not in cg.TEXT_TYPES:
                raise _Reject("bad_type")
            if not value or value != value.strip():
                raise _Reject("unsupported_value")  # the engine matches members without outer blanks
        elif not _numeric(column):
            raise _Reject("bad_type")
        elif not cg._STORED_NUMBER.fullmatch(value):  # noqa: SLF001
            raise _Reject("unsupported_value")
        filters.append({"column": column.id, "value": value, "op": op})

    where = tree.args.get("where")
    if where:
        used(where)
        comparison(where.this)
    year, month = periods.get(exp.Year, 0), periods.get(exp.Month, 0)
    if date_bounds:
        if periods:
            raise _Reject("period_conflict")
        if len(date_bounds) != 1:
            raise _Reject("several_dates")
        bounds = next(iter(date_bounds.values()))
        if len(bounds) != 2 or {operator for operator, _ in bounds} != {">=", "<"}:
            raise _Reject("unsupported_value")
        start = next(value for operator, value in bounds if operator == ">=")
        end = next(value for operator, value in bounds if operator == "<")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", start) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", end):
            raise _Reject("unsupported_value")
        try:
            first_day, end_day = _dt.date.fromisoformat(start), _dt.date.fromisoformat(end)
        except ValueError as error:
            raise _Reject("unsupported_value") from error
        if first_day.year >= _dt.MAXYEAR:
            raise _Reject("unsupported_value")
        if (first_day.month, first_day.day) == (1, 1) and end_day == _dt.date(first_day.year + 1, 1, 1):
            year = first_day.year
        elif first_day.day == 1 and end_day == cg.span(first_day.year, first_day.month)[1]:
            year, month = first_day.year, first_day.month
        else:
            raise _Reject("unsupported_value")
    if month and not year:
        raise _Reject("open_month")

    # ---- the groups ----------------------------------------------------------------------------------------------------
    split: list[str] = []
    grouped: list[Column] = []
    group = tree.args.get("group")
    if group:
        used(group)
        for node in group.expressions:
            node = plain(node)
            if isinstance(node, (exp.Year, exp.Month)):
                column = date_part(node)
                if column.nullable:
                    raise _Reject("empty_dates")  # SQL keeps a group of empty dates, the calculation does not
                split.append("year" if isinstance(node, exp.Year) else "month")
            else:
                column = bind(node)
                if not column.group:
                    raise _Reject("bad_type")
                split.append(column.id)
                grouped.append(column)
    if "month" in split and "year" not in split and not year:
        raise _Reject("open_month")
    for column in grouped:
        names = [_last(other.id) for other in grouped if _table_of(other) == _table_of(column)]
        if column.entity_key and column.entity_key not in split \
                and cg._names_a_row(column.id.rsplit(".", 1)[0], names):  # noqa: SLF001
            raise _Reject("entity_grouping")

    # ---- what else is selected -----------------------------------------------------------------------------------------
    for node in fields:
        if node is figure:
            continue
        if isinstance(node, (exp.Year, exp.Month)):
            date_part(node)
            if ("year" if isinstance(node, exp.Year) else "month") not in split:
                raise _Reject("unsupported_shape")
        elif bind(node).id not in split:
            raise _Reject("unsupported_shape")

    if len(date_columns) > 1:
        raise _Reject("several_dates")
    used.all_of(tree)
    payload: dict[str, Any] = {"operation": operation, "column": column_id, "filters": filters,
                               "split": list(dict.fromkeys(split)), "year": year, "month": month}
    if date_columns:
        payload["date"] = next(iter(date_columns))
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
    except Exception:  # noqa: BLE001 - whatever this reader did not foresee is refused, never guessed
        code = "unsupported_shape"
    return Translation(refusal=Refusal(code, _REASONS[code]))
