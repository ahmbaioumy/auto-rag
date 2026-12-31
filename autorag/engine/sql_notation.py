"""Strict, pure translation from a small T-SQL notation subset to the catalogue PLAN."""
from __future__ import annotations

from dataclasses import dataclass
import datetime as _dt
import re
from typing import Any, Mapping

import sqlglot
from sqlglot import exp
from sqlglot.dialects.tsql import TSQL

from autorag.engine import language
from autorag.engine import catalogue as cg
from autorag.engine import metric_guards as mg
from autorag.engine import shapes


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
    per_row: bool = False  # a result per row (a share, a rate): never added up or plainly averaged
    base: str = ""  # of such a result: the lower-case name of the column the admin confirmed it is a share of
    named_by: str = ""  # this is a key: "for each ..." is said with this name column (or numbered table) instead


@dataclass(frozen=True)
class Relation:
    """A card relation plus approved link metadata for safe parent-column bindings."""

    name: str
    columns: tuple[Column, ...]
    row_grain: str = ""
    links: tuple["ApprovedLink", ...] = ()
    table_id: str = ""  # the catalogue's id of the table itself (what a row count names)
    tables: tuple[tuple[str, str, str], ...] = ()  # (relation, table id, row grain) of the other tables the card shows
    # links over several columns together: (child relation, child columns, parent relation, parent columns)
    composites: tuple[tuple[str, tuple[str, ...], str, tuple[str, ...]], ...] = ()


@dataclass(frozen=True)
class ApprovedLink:
    """A card-visible, explicitly approved many-to-one link descriptor."""

    child_column: str
    parent_relation: str
    parent_column: str
    approved: bool
    many_to_one: bool
    complete: bool = True
    child_relation: str = ""  # "": the card's own table


@dataclass(frozen=True)
class Refusal:
    code: str
    sentence: str


@dataclass(frozen=True)
class Translation:
    plan: cg.Plan | None = None
    refusal: Refusal | None = None
    # (child table, column, parent table, column) of every JOIN: each must hold for EVERY child row when the figure is made
    joins: tuple[tuple[str, str, str, str], ...] = ()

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
    "unsupported_value": "The app cannot apply this filter value exactly yet.",
    "several_dates": "The app can use only one date column in one calculation.",
    "period_conflict": "The app cannot combine these period conditions yet.",
    "open_month": "The app cannot group by month across several years yet.",
    "empty_dates": "The app cannot group by a date that can be empty yet.",
    "empty_link": "The app cannot join over a link with empty or unmatched rows yet.",
    "several_links": "Two connections lead to that table, so the app cannot tell which one is meant.",
    "entity_grouping": "The app groups things with names one by one, not by equal names.",
    "gap": "A time between two dates is DATEDIFF(day, hour, minute or second, earlier date, later date) of two dates of one row.",
    "exact_time": "This date also holds the time of day: write one day as date >= 'day' AND date < 'the next day'.",
    "tie_order": "The app cannot break ties or order empty figures another way: order by the figure only.",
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
    exp.Select: frozenset({"expressions", "from_", "where", "group", "joins", "order", "limit"}),
    exp.Order: frozenset({"expressions"}), exp.Ordered: frozenset({"this", "desc", "nulls_first"}),
    exp.Limit: frozenset({"expression"}),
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
    exp.Between: frozenset({"this", "low", "high"}), exp.Day: frozenset({"this"}),
    exp.Year: frozenset({"this"}), exp.Month: frozenset({"this"}), exp.TsOrDsToDate: frozenset({"this", "default_date"}),
    exp.Distinct: frozenset({"expressions"}), exp.Mul: frozenset({"this", "expression"}),
    exp.Anonymous: frozenset({"this", "expressions"}),  # strftime only; any other name is refused where it is read
}
# strftime formats that say exactly the year and/or the month: {format: (parts, what the compared text must look like)}
_STRFTIME = {"%Y": ((exp.Year,), r"(\d{4})"), "%m": ((exp.Month,), r"(\d{2})"),
             "%Y-%m": ((exp.Year, exp.Month), r"(\d{4})-(\d{2})")}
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


def _translate(text: str, card: Relation, max_chars: int) -> tuple[cg.Plan, tuple[tuple[str, str, str, str], ...]]:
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

    def relation_of(name: str) -> str:
        return _last(name or card.name).casefold()

    known_tables = {relation_of(""), *(relation_of(name) for name, _, _ in card.tables),
                    *(relation_of(link.parent_relation) for link in card.links)}
    source = tree.args.get("from_")
    table_node = source.this if source else None
    if not isinstance(table_node, exp.Table):
        raise _Reject("unknown_relation")
    used(source)
    first_table, qualifier = table_names(table_node)
    if first_table.casefold() not in known_tables:
        raise _Reject("unknown_relation")
    qualifiers = {qualifier.casefold(): first_table}
    present = [first_table.casefold()]
    edges: list[tuple[Column, Column, ApprovedLink]] = []  # (child column, parent column, link)
    together: list[tuple[Column, Column, tuple]] = []  # joins over several columns: (child, parent, the link)

    def over_several(node: Any, new_table: str) -> None:
        """a.x = b.x AND a.y = b.y: exactly the columns of one link over several columns."""
        found: list[tuple[Column, Column]] = []

        def walk(part: Any) -> None:
            part = plain(part)
            if isinstance(part, exp.And):
                used(part)
                walk(part.this)
                walk(part.expression)
                return
            if not isinstance(part, exp.EQ):
                raise _Reject("unsupported_node")
            used(part)
            one, two = bind(part.this), bind(part.expression)
            found.append((one, two))

        walk(node)
        for link in card.composites:
            child, columns, parent, keys = link
            wanted = {(relation_of(child), c.casefold(), relation_of(parent), k.casefold()) for c, k in zip(columns, keys)}
            for turned in (False, True):
                pairs = [(b, a) if turned else (a, b) for a, b in found]
                said = {(_table_of(a), _last(a.id).casefold(), _table_of(b), _last(b.id).casefold()) for a, b in pairs}
                if said == wanted and new_table.casefold() in (relation_of(child), relation_of(parent)):
                    ordered = sorted(pairs, key=lambda p: [c.casefold() for c in columns].index(_last(p[0].id).casefold()))
                    together.append((ordered[0][0], ordered[0][1], (link, ordered)))
                    return
        raise _Reject("unsupported_node")

    for join in tree.args.get("joins") or ():
        used(join)
        other = join.this
        if not isinstance(other, exp.Table) or str(join.args.get("kind") or "").casefold() not in ("", "inner"):
            raise _Reject("unsupported_node")
        new_table, new_qualifier = table_names(other)
        if new_qualifier.casefold() in qualifiers or new_table.casefold() in present:
            raise _Reject("unsupported_shape")  # a table joined to itself: its columns could not be told apart
        if new_table.casefold() not in known_tables:
            raise _Reject("unknown_relation")
        qualifiers[new_qualifier.casefold()] = new_table
        present.append(new_table.casefold())
        on = join.args.get("on")
        while isinstance(on, exp.Paren):
            on = used(on).this
        if isinstance(on, exp.And):
            over_several(on, new_table)
            continue
        if not isinstance(on, exp.EQ) or not isinstance(on.this, exp.Column) or not isinstance(on.expression, exp.Column):
            raise _Reject("unsupported_node")
        used(on)
        one, two = bind(on.this), bind(on.expression)
        if (_table_of(one) == new_table.casefold()) == (_table_of(two) == new_table.casefold()):
            raise _Reject("unsupported_node")  # one side must be the joined table, the other one already there

        def is_end(column: Column, relation: str, name: str) -> bool:
            return _table_of(column) == relation_of(relation) and _last(column.id).casefold() == _last(name).casefold()

        found = [(child, parent, link) for child, parent in ((one, two), (two, one)) for link in card.links
                 if link.approved and link.many_to_one and is_end(child, link.child_relation, link.child_column)
                 and is_end(parent, link.parent_relation, link.parent_column)]
        if len(found) != 1:
            raise _Reject("several_links" if found else "unsupported_node")
        edges.append(found[0])
    # every joined row is one row of ONE table (the root): the others hang above it, each reached one way
    edges += [(child, parent, None) for child, parent, _ in together]
    parents = [_table_of(parent) for _, parent, _ in edges]
    roots = [name for name in present if name not in parents]
    if len(parents) != len(set(parents)) or len(roots) != 1:
        raise _Reject("unsupported_shape")
    table = roots[0]

    def ways(start: str, goal: str, seen: frozenset[str]) -> int:
        """Upward ways over ALL links of the card: the calculation must have no second one to take."""
        total = 0
        over = [(relation_of(c), relation_of(p)) for c, _, p, _ in card.composites]
        for below, above in [*((relation_of(k.child_relation), relation_of(k.parent_relation)) for k in card.links), *over]:
            if below != start:
                continue
            if above == goal:
                total += 1
            elif above not in seen:
                total += ways(above, goal, seen | {above})
        return total

    if any(ways(table, name, frozenset({table})) != 1 for name in parents):
        raise _Reject("several_links")
    if not all(link.complete for _, _, link in edges if link is not None):
        raise _Reject("empty_link")

    def place(column: Column) -> tuple[str, str]:
        return column.id.rsplit(".", 1)[0], column.id.rsplit(".", 1)[-1]

    whole = tuple((*place(child), *place(parent)) for child, parent, link in edges if link is not None)
    whole += tuple((place(child)[0], ",".join(place(a)[1] for a, _ in pairs), place(parent)[0],
                    ",".join(place(b)[1] for _, b in pairs)) for child, parent, (_, pairs) in together)

    def base_column(column: Column) -> bool:
        return _table_of(column) == table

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

    def strftime_of(node: Any) -> tuple[tuple[type, ...], str, Column]:
        """(the parts it says, what its text looks like, the date column) of strftime('%Y' | '%m' | '%Y-%m', date)."""
        arguments = node.expressions
        if str(node.this).casefold() != "strftime" or len(arguments) != 2 or not isinstance(arguments[0], exp.Literal) \
                or not arguments[0].is_string or arguments[0].this not in _STRFTIME:
            raise _Reject("unsupported_node")
        used(node)
        parts, form = _STRFTIME[used(arguments[0]).this]
        column = bind(arguments[1])
        if not column.date:
            raise _Reject("bad_type")
        date_columns[column.id] = column
        return parts, form, column

    def gap(kind: str, start: Column, end: Column) -> Column:
        """The time between two dates of one row of one table, as a column of the plan."""
        ends = [_last(column.id) for column in (start, end)]
        numbers = kind in shapes.MADE  # a × b and "b where a is filled": only with the confirmed base
        value = kind.split("_")[0] == shapes.VALUE  # a number column as its own groups, for its middle
        piece = value or kind.split("_")[0] in shapes.PIECES
        fits = start.per_row and start.base == end.name.casefold() if numbers else start.date and end.date
        if kind in shapes.PAIRS:
            fits = _numeric(start) and _numeric(end) and not (start.per_row or end.per_row)
        if value:
            fits = _numeric(start) and not start.per_row
        timed = "time" in start.type.casefold()
        if piece and not timed:
            if kind.split("_")[0] in ("hourof", "halfhour", "quarter"):
                raise _Reject("bad_type")
            kind = kind.rsplit("_", 1)[0] + "_0"  # a day without a time has no hour at which it begins
        if not (fits and (start.id == end.id if piece else start.id != end.id) and _table_of(start) == _table_of(end)) \
                or any(mark in name for name in ends for mark in ".~"):
            raise _Reject("gap")
        if piece:
            return Column(shapes.gap_id(start.id.rsplit(".", 1)[0], kind, *ends), "gap", "TEXT", start.nullable and not value,
                          frozenset(), group=True)  # a row without a value is its own group and is left out of the middle
        return Column(shapes.gap_id(start.id.rsplit(".", 1)[0], kind, *ends), "gap", "INTEGER" if kind in ("day", "second")
                      else "REAL", True, frozenset({"sum"} if numbers else {"sum", "average", "smallest", "largest"}))

    def written_gap(node: Any) -> Column | None:
        """DATEDIFF(unit, start, end), written GM_GAP before parsing."""
        if not isinstance(node, exp.Anonymous) or str(node.this).upper() != mg.GAP:
            return None
        arguments = node.expressions
        if len(arguments) != 3 or not isinstance(arguments[0], exp.Column) or arguments[0].args.get("table") is not None:
            raise _Reject("gap")
        used(node)
        used(arguments[0])
        kind = used.name(arguments[0].this).casefold()
        if kind != "day" and kind not in mg.GAP_SECONDS and kind not in shapes.MADE \
                and kind.split("_")[0] not in (*shapes.PIECES, shapes.VALUE):
            raise _Reject("gap")
        return gap(kind, bind(arguments[1]), bind(arguments[2]))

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
    def is_figure(node: Any) -> bool:
        return isinstance(node, exp.Count) or type(node) in _AGGREGATES

    figures = [node for node in fields if is_figure(node)]
    order = tree.args.get("order")
    first_order = order.expressions[0] if order is not None else None
    by_order = None  # the figure written only in ORDER BY: "which group has the most"
    if not figures and first_order is not None and is_figure(first_order.this):
        by_order = first_order.this
        figures = [by_order]
    if len(figures) != 1:
        raise _Reject("unsupported_shape")
    figure = used(figures[0])
    if table == relation_of(""):
        rows_of, row_grain = card.table_id or card.name, card.row_grain
    else:
        found_tables = [(table_id, grain) for name, table_id, grain in card.tables if relation_of(name) == table]
        rows_of, row_grain = found_tables[0] if len(found_tables) == 1 else ("", "")
    once = ""  # the table of a figure that is taken over a linking table
    far = ""  # "how many different" of something two or more links away: counted as things of the root's rows
    if isinstance(figure, exp.Count):
        argument = plain(figure.this)
        if isinstance(argument, exp.Star):
            used(argument)
            if not row_grain:
                raise _Reject("bad_type")
            operation, column_id = "rows", rows_of
        elif isinstance(argument, exp.Distinct) and len(argument.expressions) == 1:
            used(argument)
            selected = bind(argument.expressions[0])
            if not base_column(selected):
                # the key of a joined table holds, row for row, the value of the root's column that points at it
                pointing = [child for child, parent, _ in edges if parent.id == selected.id and base_column(child)]
                if len(pointing) == 1:
                    selected = pointing[0]
                else:  # the column that holds it: the key of the table in between that points at it, else itself
                    between = [child for child, parent, _ in edges if parent.id == selected.id]
                    selected = between[0] if len(between) == 1 else selected
                    if cg._names_a_row(selected.id.rsplit(".", 1)[0], [_last(selected.id)]):  # noqa: SLF001
                        raise _Reject("entity_grouping")  # equal names would be one thing
                    if not row_grain:
                        raise _Reject("bad_type")
                    far = selected.id
            if "different" not in selected.operations:
                raise _Reject("operation_not_approved")
            operation, column_id = ("rows", rows_of) if far else ("different", selected.id)
        elif isinstance(argument, exp.Column):
            selected = bind(argument)
            if selected.nullable:
                raise _Reject("nullable_count")
            if not row_grain:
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
            selected = written_gap(argument) or bind(argument)
        if not base_column(selected):
            # a figure of a table above the root would be added once per root row; only over a linking table, where the
            # calculation takes every such row once, can it be made
            if not (all(base_column(child) for child, _, _ in edges)
                    and any(_table_of(parent) == _table_of(selected) for _, parent, _ in edges)):
                raise _Reject("unsupported_shape")
            once = _table_of(selected)
        if not _numeric(selected):
            raise _Reject("bad_type")
        if operation not in selected.operations:
            raise _Reject("operation_not_approved")
        column_id = selected.id

    # ---- the conditions ------------------------------------------------------------------------------------------------
    filters: list[dict[str, str]] = []
    periods: dict[type, int] = {}  # exp.Year / exp.Month -> the value of the one condition
    date_bounds: dict[str, list[tuple[str, str]]] = {}
    spans: dict[type, list[int]] = {}  # exp.Year / exp.Month -> [lowest, highest] of "from ... to" (0: not said)

    def day_of(text_: str, later: int = 0) -> str:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text_):
            raise _Reject("unsupported_value")
        try:
            return (_dt.date.fromisoformat(text_) + _dt.timedelta(later)).isoformat()
        except (ValueError, OverflowError) as error:
            raise _Reject("unsupported_value") from error

    def number_of(part: type, value: str) -> int:
        highest = {exp.Month: 12, exp.Day: 31}.get(part, _dt.MAXYEAR - 1)
        if not re.fullmatch(r"\d{1,4}", value) or not 1 <= int(value) <= highest:
            raise _Reject("unsupported_value")  # 0 would read as "no period" in the plan
        return int(value)

    def limit_part(part: type, op: str, value: int) -> None:
        span_ = spans.setdefault(part, [0, 0])
        if op in (">", ">="):
            span_[0] = max(span_[0], value + (op == ">"))
        else:
            span_[1] = min(span_[1] or value + 1, value - (op == "<"))
            if span_[1] < 1:
                raise _Reject("unsupported_value")

    def comparison(node: Any) -> None:
        node = plain(node)
        if isinstance(node, exp.And):
            used(node)
            comparison(node.this)
            comparison(node.expression)
            return
        if isinstance(node, exp.Between):  # both ends belong to it
            used(node)
            for op_, end in ((exp.GTE, node.args.get("low")), (exp.LTE, node.args.get("high"))):
                one_side(node.this, end, _COMPARE[op_])
            return
        op = _COMPARE.get(type(node))
        if not op:
            raise _Reject("unsupported_node")
        used(node)
        left, right = plain(node.this), plain(node.expression)
        if isinstance(left, exp.Literal) and isinstance(right, exp.Column):
            left, right, op = right, left, _SWAPPED.get(op, op)
        one_side(left, right, op)

    def one_side(left: Any, right: Any, op: str) -> None:
        left, right = plain(left), plain(right)
        if isinstance(left, exp.Column) and isinstance(right, exp.Column):  # "later than promised": two dates of one row
            first, second = bind(left), bind(right)
            kind = "second" if all("time" in c.type.casefold() for c in (first, second)) else "day"
            filters.append({"column": gap(kind, second, first).id, "value": "0", "op": op})
            return
        between = written_gap(left)
        if between is not None and between.type == "TEXT":  # a piece of a date: "= its text"
            if op != "=" or not isinstance(right, exp.Literal) or not right.is_string:
                raise _Reject("bad_type")
            used(right)
            value = str(right.this)
            if shapes.piece_of(between.id) == "weekday":
                first = int(between.id.split("~")[1].split("_")[1])
                names = language.load().weekdays
                if value.casefold() not in names:
                    raise _Reject("unsupported_value")
                at = (names.index(value.casefold()) - first) % 7
                value = f"{at + 1} {value.title()}"
            filters.append({"column": between.id, "value": value, "op": "="})
            return
        if between is not None:
            if not isinstance(right, exp.Literal) or right.is_string or not cg._STORED_NUMBER.fullmatch(str(right.this)):  # noqa: SLF001
                raise _Reject("unsupported_value")
            used(right)
            filters.append({"column": between.id, "value": str(right.this), "op": op})
            return
        if not isinstance(right, exp.Literal):
            raise _Reject("unsupported_value")
        used(right)
        value = str(right.this)
        if isinstance(left, exp.Anonymous):
            parts, form, _ = strftime_of(left)
            written = re.fullmatch(form, value)
            if op != "=" or not right.is_string:
                raise _Reject("bad_type")  # a text is never equal to a number
            if not written:
                raise _Reject("unsupported_value")
            for part, said in zip(parts, written.groups()):
                if part in periods:
                    raise _Reject("period_conflict")
                if not 1 <= int(said) <= (12 if part is exp.Month else _dt.MAXYEAR - 1):
                    raise _Reject("unsupported_value")
                periods[part] = int(said)
            return
        if isinstance(left, (exp.Year, exp.Month, exp.Day)):
            date_part(left)
            part = type(left)
            if right.is_string:
                raise _Reject("bad_type")
            number = number_of(part, value)
            if op != "=":
                if op == "!=" or part is exp.Day:
                    raise _Reject("bad_type")
                limit_part(part, op, number)
                return
            if part in periods:
                raise _Reject("period_conflict")
            periods[part] = number
            return
        column = bind(left)
        if not column.group:  # the key of a small list: the column that points at it holds the same value on every joined row
            below = [child for child, parent, _ in edges if parent.id == column.id and child.group]
            if len(below) == 1:
                column = below[0]
        if right.is_string and _numeric(column) and cg._STORED_NUMBER.fullmatch(value):  # noqa: SLF001
            filters.append({"column": column.id, "value": value, "op": op})  # '5' beside a number column is 5
            return
        if right.is_string:
            if column.date and "time" in column.type.casefold() and op in ("=", "<=", ">"):
                raise _Reject("exact_time")  # "= day", "<= day" and "> day" mean midnight there, not the whole day
            if column.date and (op in (">=", "<") or op != "!=" and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)):
                date_columns[column.id] = column
                found_bounds = date_bounds.setdefault(column.id, [])
                if op == "=":  # one day
                    found_bounds += [(">=", day_of(value)), ("<", day_of(value, 1))]
                elif op in (">", "<="):
                    found_bounds.append((">=" if op == ">" else "<", day_of(value, 1)))
                else:
                    found_bounds.append((op, value))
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
    months: tuple[str, str] | None = None
    day = periods.get(exp.Day, 0)
    if spans and (date_bounds or day or set(spans) & set(periods)):
        raise _Reject("period_conflict")
    if day:
        if not (year and month) or date_bounds:
            raise _Reject("period_conflict" if date_bounds else "open_month")
        only = day_of(f"{year:04d}-{month:02d}-{day:02d}")
        months, year, month = (only, only), 0, 0
    if exp.Month in spans:
        low_, high_ = spans[exp.Month][0] or 1, spans[exp.Month][1] or 12
        if not year or exp.Year in spans:
            raise _Reject("open_month")
        if not low_ <= high_ <= 12:
            raise _Reject("unsupported_value")
        if low_ == high_:
            month = low_
        else:
            months, year = (f"{year:04d}-{low_:02d}", f"{year:04d}-{high_:02d}"), 0
    if exp.Year in spans:
        low_, high_ = spans[exp.Year]
        if month or not (low_ and high_ and low_ <= high_):  # "since" without an end is not a period of the plan
            raise _Reject("unsupported_value")
        if low_ == high_:
            year = low_
        else:
            months = (f"{low_:04d}-01", f"{high_:04d}-12")
    if date_bounds:
        if periods or spans:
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
        elif first_day.day == 1 and end_day.day == 1 and first_day < end_day:  # several whole months
            months = (first_day.isoformat()[:7], (end_day - _dt.timedelta(1)).isoformat()[:7])
        elif first_day < end_day:  # days
            months = (first_day.isoformat(), (end_day - _dt.timedelta(1)).isoformat())
        else:
            raise _Reject("unsupported_value")
    if month and not year:
        raise _Reject("open_month")

    # ---- the groups ----------------------------------------------------------------------------------------------------
    split: list[str] = []
    grouped: list[Column] = []
    stood_for: set[str] = set()  # keys the statement groups by and the plan says with the name instead
    dated_condition = bool(periods or spans or date_bounds)  # it leaves no row with an empty date
    group = tree.args.get("group")
    if group:
        used(group)
        for node in group.expressions:
            node = plain(node)
            if isinstance(node, (exp.Year, exp.Month)):
                column = date_part(node)
                if column.nullable and not dated_condition:
                    raise _Reject("empty_dates")  # SQL keeps a group of empty dates, the calculation does not
                split.append("year" if isinstance(node, exp.Year) else "month")
            elif isinstance(node, exp.Anonymous) and str(node.this) == mg.GAP:
                column = written_gap(node)
                if not column.group:
                    raise _Reject("bad_type")
                if column.nullable and not dated_condition:
                    raise _Reject("empty_dates")
                split.append(column.id)
            elif isinstance(node, exp.Anonymous):
                parts, _, column = strftime_of(node)
                if column.nullable and not dated_condition:
                    raise _Reject("empty_dates")
                split.extend("year" if part is exp.Year else "month" for part in parts)
            else:
                column = bind(node)
                if column.named_by:  # "for each product code" is said product by product, with its name
                    stood_for.add(column.id)
                    split.append(column.named_by)
                elif not column.group:
                    raise _Reject("bad_type")
                else:
                    split.append(column.id)
                    grouped.append(column)
    if "month" in split and "year" not in split and not year:
        raise _Reject("open_month")
    for column in grouped:
        names = [_last(other.id) for other in grouped if _table_of(other) == _table_of(column)]
        if column.entity_key and column.entity_key not in split and column.entity_key not in stood_for \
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
        elif isinstance(node, exp.Anonymous) and str(node.this) == mg.GAP:
            if written_gap(node).id not in split:
                raise _Reject("unsupported_shape")
        elif isinstance(node, exp.Anonymous):
            parts, _, _ = strftime_of(node)
            if any(("year" if part is exp.Year else "month") not in split for part in parts):
                raise _Reject("unsupported_shape")
        elif bind(node).id not in split and bind(node).id not in stood_for:
            raise _Reject("unsupported_shape")

    # ---- ranking -------------------------------------------------------------------------------------------------------
    top, low = 0, False
    limit = tree.args.get("limit")
    if order is not None:
        used(order)
        figure_names = {alias for alias, item in zip(aliases, [i for i in tree.expressions if isinstance(i, exp.Alias)])
                        if plain(item.this) is figure}
        for place_, key in enumerate(order.expressions):
            used(key)
            node = plain(key.this)
            name = node.name.casefold() if isinstance(node, exp.Column) and node.args.get("table") is None else ""
            on_figure = node is by_order or name in figure_names or (is_figure(node) and node.sql() == figure.sql())
            # "the first n by something else" is another question; without a limit only the result's own columns are ordered
            grouped_key = isinstance(node, (exp.Year, exp.Month, exp.Anonymous)) or name in aliases \
                or (isinstance(node, exp.Column) and bind(node).id in {*split, *stood_for})
            if not on_figure and (limit is not None and place_ == 0 or not grouped_key):
                raise _Reject("unsupported_shape")
            for part in node.walk():
                used(part)
            nulls = key.args.get("nulls_first")
            if limit is not None and (place_ or nulls is not None and bool(nulls) == bool(key.args.get("desc"))):
                raise _Reject("tie_order")  # ties are all shown; a second key or other NULL order would pick among them
            if place_ == 0:
                low = not key.args.get("desc")
    if limit is not None:
        used(limit)
        count = used(limit.args.get("expression"))
        if order is None or not split or not (isinstance(count, exp.Literal) and not count.is_string
                                               and re.fullmatch(r"[1-9]\d{0,3}", str(count.this))):
            raise _Reject("unsupported_shape")
        top = int(count.this)
    else:
        low = False  # ordering a whole result changes no number

    if once:  # one value of the other side chooses or groups; more, or a condition on the linking rows, can mean other rows
        def side(identifier: str) -> str:
            return _last(identifier.rsplit(".", 1)[0]).casefold()

        chosen = [side(item["column"]) for item in filters if side(item["column"]) != once]
        grouped_by = [side(name) for name in split if name not in ("year", "month") and side(name) != once]
        others = set(chosen) | set(grouped_by)
        if table in others or len(others) != 1 or len(chosen) > 1 or chosen and grouped_by \
                or any(side(name) != once for name in date_columns):
            raise _Reject("unsupported_shape")
    if len(date_columns) > 1:
        raise _Reject("several_dates")
    used.all_of(tree)
    payload: dict[str, Any] = {"operation": operation, "column": column_id, "filters": filters,
                               "split": list(dict.fromkeys(split)), "year": year, "month": month}
    if far:
        payload["per"], payload["things"] = far, True
    if date_columns:
        payload["date"] = next(iter(date_columns))
    if months:
        payload["from"], payload["to"] = months
    if top:
        payload["top"], payload["low"] = top, low
    try:
        return cg.read_plan(payload), whole
    except cg.Refused as error:
        raise _Reject("unsupported_shape") from error


_HAVING = {**_COMPARE}


def _said_in(node: exp.Expression) -> set[str]:
    return {key for key, value in node.args.items() if value is not None and value is not False and value != [] and value != ""}


def _bare(node: Any) -> Any:
    while isinstance(node, (exp.Paren, exp.Alias)):
        node = node.this
    return node


def _key_of(inner: exp.Select, node: Any, card: Relation) -> Column:
    """The column the inner statement makes its things by, named as the inner statement names its tables."""
    node = _bare(node)
    if not isinstance(node, exp.Column) or _said_in(node) - _CONSUMED_FIELDS[exp.Column]:
        raise _Reject("unsupported_shape")
    named: dict[str, str] = {}
    for table in [inner.args["from_"].this, *(join.this for join in inner.args.get("joins") or ())]:
        named[(table.alias_or_name or "").casefold()] = table.name.casefold()
    if node.table and node.table.casefold() not in named:
        raise _Reject("unknown_qualifier")
    tables = {named[node.table.casefold()]} if node.table else set(named.values())
    name = node.name.casefold()
    found = [c for c in card.columns if _table_of(c) in tables
             and (c.name.casefold() == name or _last(c.id).casefold() == name)]
    if len(found) != 1:
        raise _Reject("ambiguous_name" if found else "unknown_name")
    return found[0]


def _per_thing(tree: exp.Select, card: Relation, max_chars: int) -> tuple[cg.Plan, tuple[tuple[str, str, str, str], ...]]:
    """SELECT figure FROM (SELECT key [, figure] ... GROUP BY key [HAVING figure op number]) name: first a figure for each
    thing, then over the things their average, smallest or largest, or how many there are. Every part of both statements
    is read here or by the flat translator; anything else refuses."""
    source = tree.args["from_"]
    sub = source.this
    if _said_in(tree) - {"expressions", "from_"} or _said_in(source) - {"this"} or _said_in(sub) - {"this", "alias"} \
            or len(tree.expressions) != 1:
        raise _Reject("unsupported_shape")
    inner = sub.this
    if not isinstance(inner, exp.Select) \
            or _said_in(inner) - {"expressions", "from_", "joins", "where", "group", "having", "distinct"} \
            or not isinstance(getattr(inner.args.get("from_"), "this", None), exp.Table) \
            or any(not isinstance(j.this, exp.Table) for j in inner.args.get("joins") or ()):
        raise _Reject("unsupported_shape")
    group, having, distinct = inner.args.get("group"), inner.args.get("having"), inner.args.get("distinct")
    columns = [e for e in inner.expressions if isinstance(_bare(e), exp.Column)]
    figures = [e for e in inner.expressions if e not in columns]
    if distinct is not None:  # SELECT DISTINCT key = GROUP BY key
        if group is not None or having is not None or figures or len(columns) != 1 or _said_in(distinct):
            raise _Reject("unsupported_shape")
        key_node = columns[0]
    else:
        if group is None or _said_in(group) != {"expressions"} or len(group.expressions) != 1:
            raise _Reject("unsupported_shape")
        key_node = group.expressions[0]
    key = _key_of(inner, key_node, card)
    if len(figures) > 1 or len(columns) > 1 or any(_key_of(inner, c, card).id != key.id for c in columns):
        raise _Reject("unsupported_shape")
    if key.entity_key and cg._names_a_row(key.id.rsplit(".", 1)[0], [_last(key.id)]):  # noqa: SLF001
        raise _Reject("entity_grouping")  # equal names would be one thing
    threshold: list[str] = []
    figure = _bare(figures[0]) if figures else None
    if having is not None:
        test = having.this
        while isinstance(test, exp.Paren):
            test = test.this
        op = _HAVING.get(type(test))
        if _said_in(having) != {"this"} or not op:
            raise _Reject("unsupported_node")
        left, right = test.this, test.expression
        if isinstance(left, exp.Literal):
            left, right, op = right, left, _SWAPPED.get(op, op)
        if not isinstance(right, exp.Literal) or right.is_string or not cg._STORED_NUMBER.fullmatch(str(right.this)):  # noqa: SLF001
            raise _Reject("unsupported_value")
        if figure is not None and figure.sql() != left.sql():
            raise _Reject("unsupported_shape")
        figure, threshold = left, [op, str(right.this)]
    flat = inner.copy()
    for part in ("group", "having", "distinct"):
        flat.set(part, None)
    flat.set("expressions", [figure.copy() if figure is not None else exp.Count(this=exp.Star())])
    plan, whole = _translate(flat.sql(dialect=_Notation), card, max_chars)
    if plan.split or plan.per or plan.operation not in ("rows", "different", "sum"):
        raise _Reject("unsupported_shape")
    outer = _bare(tree.expressions[0])
    form: dict[str, Any] = {"column": plan.column, "split": [], "year": plan.year, "month": plan.month, "per": key.id,
                            "filters": [{"column": c, "value": v, "op": dict(plan.compare).get(c, "=")}
                                        for c, v in plan.filters]}
    if plan.date_column:
        form["date"] = plan.date_column
    if plan.days:
        form["from"] = plan.days[0].isoformat()
        form["to"] = (plan.days[1] - _dt.timedelta(1)).isoformat()
    alias = figures[0].alias.casefold() if figures and isinstance(figures[0], exp.Alias) else ""
    if isinstance(outer, exp.Count) and _said_in(outer) <= {"this", "big_int"}:
        counted = outer.this
        if isinstance(counted, exp.Column) and counted.name.casefold() in {key.name.casefold(),
                                                                          *(c.alias.casefold() for c in columns if c.alias)}:
            pass  # COUNT(key) leaves out the things without a key, as the calculation does
        elif not isinstance(counted, exp.Star) or key.nullable:
            raise _Reject("nullable_count" if key.nullable else "unsupported_shape")
        form |= {"operation": plan.operation, "things": True, **({"having": threshold} if threshold else {})}
    elif type(outer) in (exp.Avg, exp.Min, exp.Max) and _said_in(outer) == {"this"}:
        if threshold or not alias or not isinstance(outer.this, exp.Column) or outer.this.name.casefold() != alias \
                or plan.operation == "different":
            raise _Reject("unsupported_shape")
        if key.nullable:
            raise _Reject("empty_link")  # SQL would average the rows without a key as one more thing
        form["operation"] = _AGGREGATES[type(outer)]
    else:
        raise _Reject("unsupported_shape")
    try:
        return cg.read_plan(form), whole
    except cg.Refused as error:
        raise _Reject("unsupported_shape") from error


def _plain_list(tree: exp.Select) -> str:
    """SELECT ... FROM (SELECT columns FROM ... [WHERE ...]) q as one SELECT: an inner list that only picks and filters rows
    holds the same rows, so its names are put in place of the outer ones. "" for anything more (the figure-per-thing form,
    DISTINCT, a limit, a name the list does not hand out)."""
    source = tree.args["from_"]
    sub = source.this
    inner = sub.this
    if _said_in(tree) - {"expressions", "from_", "where", "group", "order", "limit"} or _said_in(source) - {"this"} \
            or _said_in(sub) - {"this", "alias"} or not isinstance(inner, exp.Select) \
            or _said_in(inner) - {"expressions", "from_", "joins", "where"}:
        return ""
    handed: dict[str, exp.Expression] = {}
    for item in inner.expressions:
        node = item.this if isinstance(item, exp.Alias) else item
        name = (item.alias if isinstance(item, exp.Alias) else getattr(node, "name", "")).casefold()
        if not name or name in handed or not isinstance(node, (exp.Column, exp.Mul)) or isinstance(node.this, exp.Star):
            return ""
        handed[name] = node
    outer_alias = sub.alias.casefold()
    own_names = {item.alias.casefold() for item in tree.expressions if isinstance(item, exp.Alias)}
    flat = inner.copy()
    taken = tree.copy()
    order = taken.args.get("order")
    ordered_by_own = {id(c) for c in (order.find_all(exp.Column) if order is not None else ()) if c.name.casefold() in own_names}
    parts = [*taken.expressions, *(taken.args[key] for key in ("where", "group", "order") if taken.args.get(key))]
    for part in parts:
        for column in list(part.find_all(exp.Column)):
            if id(column) in ordered_by_own:
                continue
            if column.table and column.table.casefold() != outer_alias or column.name.casefold() not in handed:
                return ""
            made = handed[column.name.casefold()].copy()
            if column is part:
                parts_at = taken.expressions.index(column)
                taken.expressions[parts_at].replace(made)
            else:
                column.replace(made)
    flat.set("expressions", [e.copy() for e in taken.expressions])
    wheres = [w.this.copy() for w in (inner.args.get("where"), taken.args.get("where")) if w is not None]
    if wheres:
        flat.set("where", exp.Where(this=exp.and_(*wheres)))
    for key in ("group", "order", "limit"):
        if taken.args.get(key) is not None:
            flat.set(key, taken.args[key].copy())
    return flat.sql(dialect=_Notation)


def _nested(text: str) -> exp.Select | None:
    try:
        tree = parse_ast(text)
    except Exception:  # noqa: BLE001 - the flat reading says why
        return None
    source = tree.args.get("from_") if isinstance(tree, exp.Select) else None
    return tree if source is not None and isinstance(source.this, exp.Subquery) else None


def translate(text: str, card: Relation, *, max_chars: int) -> Translation:
    """Return an exact catalogue PLAN or a user-displayable refusal; never execute or repair SQL."""
    try:
        if len(text) <= max_chars:
            text, max_chars = shapes.marked(text), len(shapes.marked(text))
        nested = _nested(text) if len(text) <= max_chars else None
        if nested is not None and (flat := _plain_list(nested)):
            text, max_chars, nested = flat, len(flat), None
        plan, whole = _per_thing(nested, card, max_chars) if nested is not None else _translate(text, card, max_chars)
        return Translation(plan=plan, joins=whole)
    except _Reject as error:
        code = error.code if error.code in _REASONS else "unsupported_shape"
    except Exception:  # noqa: BLE001 - whatever this reader did not foresee is refused, never guessed
        code = "unsupported_shape"
    return Translation(refusal=Refusal(code, _REASONS[code]))
