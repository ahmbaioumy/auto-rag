"""The calculation form of one report figure: what is read, which rows count, what is made of them.

Reads a parsed T-SQL SELECT and never runs it. Everything a handler does not know, down to one unused field of one
node, refuses the figure with a reason code; nothing is dropped or repaired. A form is a PROPOSAL: the app calculates
nothing from it before the layer binds it to approved columns and the admin says Yes.

Table facts (column types and unique keys) come from the source's catalogue. Without them a join is doubtful and the
result of a division of two columns is unknown, and both say so.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Mapping

from sqlglot import exp
from sqlglot.dialects.tsql import TSQL

_WHOLE_TYPES = {"int", "integer", "bigint", "smallint", "tinyint"}
_EXACT_TYPES = {"decimal", "numeric", "float", "real", "money", "smallmoney", "double"}
_COUNTS = {"rows", "count_values", "different"}
_COMPARE = {exp.EQ: "=", exp.NEQ: "<>", exp.LT: "<", exp.LTE: "<=", exp.GT: ">", exp.GTE: ">="}
_SWAPPED = {"<": ">", "<=": ">=", ">": "<", ">=": "<="}
_READ_HINTS = {"NOLOCK", "READUNCOMMITTED", "READCOMMITTED"}
_AGGREGATES = (exp.Count, exp.Sum, exp.Avg, exp.Min, exp.Max)
_DATE_PARTS = {exp.Year: "year", exp.Month: "month", exp.Day: "day"}
_ROW_WISE = (exp.Column, exp.Star, exp.Identifier, exp.Literal, exp.National, exp.Null, exp.Alias, exp.Paren, exp.Case,
             exp.If, exp.EQ, exp.NEQ, exp.LT, exp.LTE, exp.GT, exp.GTE, exp.And, exp.Or, exp.Not, exp.Is, exp.In,
             exp.Between, exp.Like, exp.Add, exp.Sub, exp.Mul, exp.Div, exp.Neg, exp.Coalesce, exp.Nullif, exp.Cast,
             exp.Convert, exp.DataType, exp.DataTypeParam, exp.Var, exp.Year, exp.Month, exp.Day, exp.TsOrDsToDate,
             exp.DateDiff)
_DATEDIFF_UNITS = {"SECOND", "MINUTE", "HOUR", "DAY", "WEEK", "MONTH", "YEAR"}


class Refuse(Exception):
    """This figure is not completely understood; `code` says why."""

    def __init__(self, code: str, place: exp.Expression | None = None):
        super().__init__(code)
        self.code = code
        self.place = place


def only(node: exp.Expression, *keys: str) -> exp.Expression:
    """Every filled field of a node must be one the caller reads."""
    filled = {key for key, value in node.args.items()
              if value is not None and value is not False and value != [] and value != ""}
    if filled - set(keys):
        raise Refuse("unknown_syntax", node)
    return node


def with_of(select: exp.Expression) -> exp.Expression | None:
    return select.args.get("with_") or select.args.get("with")


def from_of(select: exp.Expression) -> exp.Expression | None:
    return select.args.get("from_") or select.args.get("from")


def quoted(name: str) -> str:
    return "[" + name.replace("]", "]]") + "]"


def table_key(table: exp.Table) -> str:
    identifier = table.this
    temporary = isinstance(identifier, exp.Identifier) and (
        identifier.args.get("temporary") or identifier.args.get("global_") or identifier.args.get("global"))
    name = table.name.casefold()
    return "#" + name.lstrip("#") if temporary or name.startswith("#") else name


def alias_of(source: exp.Expression) -> str:
    return (source.alias or (source.name if isinstance(source, exp.Table) else "")).casefold()


# ---- the form --------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Ref:
    alias: str
    column: str

    def sql(self) -> str:
        return f"{quoted(self.alias)}.{quoted(self.column)}"


@dataclass
class Part:
    """One aggregate over the common rows, narrowed by its own filter."""

    operation: str  # rows, count_values, different, sum, average, smallest, largest
    columns: tuple[Ref, ...] = ()  # two: their product, row by row
    filters: list[dict[str, Any]] = field(default_factory=list)
    when_none: str = "sql"  # sql, null_if_none, zero_for_other_rows, zero_if_rows, zero_if_matched
    null_to_zero: bool = False
    exact: bool = False  # the report turns the column into a number with a fraction before the aggregate
    times: str = ""  # the value the report adds or averages per matching row instead of 1
    whole: bool = False  # the result has no fraction (T-SQL average and division of whole numbers)
    where_sql: str = ""
    text: str = ""


@dataclass
class Combine:
    before: str = ""  # factor applied before the division
    divide: str = ""  # "": no division; "part": by the second part; else the written number
    after: str = ""  # factor applied after the division
    whole: bool = False  # whole-number division: the fraction is cut off
    on_zero: str = "error"  # a zero divisor: error, or empty (NULLIF)
    when_null: str = ""  # "0": an empty result is shown as zero
    round: int | None = None


@dataclass
class CalcForm:
    status: str  # always "proposal"
    tables: list[dict[str, Any]]  # name, alias, join ("", inner, left), on [[left, right]], on_filters
    counted_table: str  # the alias whose rows one joined row stands for
    filters: list[dict[str, Any]]
    groups: list[dict[str, str]]  # of ("", year, month, date), alias, column
    group_columns: list[int | None]  # where the report selects each group, by position
    parts: list[Part]
    combine: Combine
    from_sql: str = ""
    where_sql: str = ""
    group_sql: str = ""
    notes: list[str] = field(default_factory=list)


# ---- names -----------------------------------------------------------------------------------------------------------

class Facts:
    """Column types and unique keys, as the source's catalogue says them."""

    def __init__(self, catalog: Mapping[str, Any] | None):
        self.tables: dict[str, tuple[dict[str, str], list[set[str]]]] = {}
        for name, entry in (catalog or {}).items():
            columns = {column.casefold(): str(kind).split("(")[0].strip().casefold()
                       for column, kind in (entry.get("columns") or {}).items()}
            keys = [{column.casefold() for column in key} for key in (entry.get("keys") or ()) if key]
            self.tables[str(name).casefold()] = (columns, keys)

    def find(self, table: exp.Table) -> tuple[dict[str, str], list[set[str]]] | None:
        full = f"{table.db.casefold()}.{table.name.casefold()}" if table.db else ""
        return self.tables.get(full) or self.tables.get(table.name.casefold())


# ---- steps are folded into the query that reads them -----------------------------------------------------------------

def check_plain(select: exp.Expression) -> None:
    """A step may be folded in only when it hands on rows as they are."""
    if not isinstance(select, exp.Select):
        raise Refuse("step_union" if isinstance(select, exp.Union) else "unknown_syntax", select)
    if select.args.get("group") or select.args.get("having") or any(
            item.find(exp.AggFunc) and not item.find(exp.Window) for item in select.expressions):
        raise Refuse("step_groups", select)
    if any(item.find(exp.Window) for item in select.expressions):
        raise Refuse("step_window", select)
    if select.args.get("distinct"):
        raise Refuse("step_distinct", select)
    if select.args.get("limit"):
        raise Refuse("step_row_limit", select)
    for item in select.expressions:  # anything else might collapse or repeat rows
        unknown = next((node for node in item.walk() if not isinstance(node, _ROW_WISE)), None)
        if unknown is not None:
            raise Refuse("unknown_syntax", unknown)
    only(select, "expressions", "from_", "from", "joins", "where", "order", "into", "with_", "with")


def sources_of(select: exp.Expression) -> list[exp.Expression]:
    source = from_of(select)
    if source is None:
        raise Refuse("no_table", select)
    only(source, "this")
    found = [source.this]
    for join in select.args.get("joins") or ():
        found.append(join.this)
    return found


def _outputs(step: exp.Expression) -> tuple[dict[str, exp.Expression], str]:
    """The columns a flat step offers: name -> expression, and the alias `*` stands for ("" when there is no `*`)."""
    names: dict[str, exp.Expression] = {}
    star = ""
    for item in step.expressions:
        if isinstance(item, exp.Star):
            sources = sources_of(step)
            if len(sources) != 1:
                raise Refuse("step_star_over_join", step)
            star = alias_of(sources[0])
        elif isinstance(item, exp.Column) and isinstance(item.this, exp.Star):
            star = item.table.casefold()
        elif isinstance(item, exp.Alias):
            names[item.alias.casefold()] = item.this
        elif isinstance(item, exp.Column):
            names[item.name.casefold()] = item
    return names, star


def _qualify(select: exp.Expression, facts: Facts, steps: Mapping[str, Any]) -> None:
    """Give every column the alias of the source it comes from; unknown or doubtful owners refuse."""
    sources = sources_of(select)
    aliases = [alias_of(source) for source in sources]
    if any(not alias for alias in aliases) or len(set(aliases)) != len(aliases):
        raise Refuse("source_names_not_unique", select)
    holders = [select.args.get(key) for key in ("where", "group", "having")] + list(select.expressions)
    holders += [join.args.get("on") for join in select.args.get("joins") or ()]
    output_names = {item.alias.casefold() for item in select.expressions if isinstance(item, exp.Alias)}
    for holder in holders:
        if holder is None:
            continue
        for column in list(holder.find_all(exp.Column)):
            if column.find_ancestor(exp.Select) is not select:
                continue
            if column.table:
                if column.table.casefold() not in aliases:
                    raise Refuse("column_owner_unknown", column)
                continue
            if isinstance(column.this, exp.Star):
                continue
            if len(sources) == 1:
                owner = aliases[0]
            else:
                name = column.name.casefold()
                owners = []
                for alias, source in zip(aliases, sources):
                    if isinstance(source, exp.Table) and table_key(source) not in steps:
                        known = facts.find(source)
                        if known is None:
                            raise Refuse("column_owner_unknown", column)
                        if name in known[0]:
                            owners.append(alias)
                    else:
                        step = steps[table_key(source)] if isinstance(source, exp.Table) else source.this
                        if isinstance(step, exp.Select) and name in _outputs(step)[0]:
                            owners.append(alias)
                if len(owners) != 1:
                    if not owners and name in output_names:
                        continue
                    raise Refuse("column_owner_unknown", column)
                owner = owners[0]
            column.set("table", exp.to_identifier(owner, quoted=True))


def flatten(select: exp.Expression, facts: Facts, temps: Mapping[str, exp.Expression],
            seen: frozenset[str] = frozenset()) -> exp.Expression:
    """A copy of the query that reads only real tables, with every column qualified."""
    if not isinstance(select, exp.Select):
        raise Refuse("step_union" if isinstance(select, exp.Union) else "unknown_syntax", select)
    select = select.copy()
    steps: dict[str, exp.Expression] = dict(temps)
    with_ = with_of(select)
    if with_ is not None:
        only(with_, "expressions")
        for cte in with_.expressions:
            name = cte.alias.casefold()
            only(cte, "this", "alias")
            if cte.args["alias"].args.get("columns"):
                raise Refuse("unknown_syntax", cte)
            if any(table_key(table) == name for table in cte.this.find_all(exp.Table)):
                raise Refuse("step_recursive", cte)
            steps[name] = Unread(cte.this, dict(steps))
        select.set("with_", None)
        select.set("with", None)
    sources = sources_of(select)
    read: dict[int, exp.Expression] = {}
    used: set[str] = set()
    for position, source in enumerate(sources):
        if isinstance(source, exp.Table) and not source.db and table_key(source) in steps:
            key = table_key(source)
            if key in used or key in seen:
                raise Refuse("step_used_twice", source)
            used.add(key)
            only(source, "this", "alias", "hints")
            step = steps[key]
            read[position] = flatten(step.query, facts, step.steps, seen | {key}) if isinstance(step, Unread) else step.copy()
        elif isinstance(source, exp.Table):
            if table_key(source).startswith("#"):
                raise Refuse("temp_table_not_made_here", source)
        elif isinstance(source, exp.Subquery):
            only(source, "this", "alias")
            read[position] = flatten(source.this, facts, {k: v for k, v in steps.items()}, seen)
        else:
            raise Refuse("unknown_syntax", source)
    for step in read.values():
        check_plain(step)
    _qualify(select, facts, {table_key(sources[p]): read[p] for p in read if isinstance(sources[p], exp.Table)})
    for position, step in read.items():
        source = sources[position]
        alias = alias_of(source)
        outputs, star = _outputs(step)
        prefix = alias + "__"
        step_sources = sources_of(step)
        if position > 0:  # on the joined side only a bare choice of columns of one table is the table itself
            if len(step_sources) != 1 or step.args.get("where") or step.args.get("joins") or any(
                    not isinstance(expression, exp.Column) or expression.name.casefold() != name
                    for name, expression in outputs.items()):
                raise Refuse("step_joined", source)
        for column in list(step.find_all(exp.Column)):
            if column.table:
                column.set("table", exp.to_identifier(prefix + column.table.casefold(), quoted=True))
        for inner in step_sources:
            inner.set("alias", exp.TableAlias(this=exp.to_identifier(prefix + alias_of(inner), quoted=True)))
        outputs, star = _outputs(step)
        for column in list(select.find_all(exp.Column)):
            if column.table.casefold() != alias:
                continue
            name = column.name.casefold()
            if name in outputs:
                replacement = outputs[name].copy()
            elif star:
                replacement = exp.column(column.name, table=star if star.startswith(prefix) else prefix + star, quoted=True)
            else:
                raise Refuse("column_not_in_step", column)
            if column.parent is select and column.arg_key == "expressions":
                replacement = exp.alias_(replacement, column.name, quoted=True)
            column.replace(replacement)
        if position == 0:
            from_of(select).set("this", step_sources[0])
            select.set("joins", list(step.args.get("joins") or ()) + list(select.args.get("joins") or ()))
            conditions = [w.this for w in (step.args.get("where"), select.args.get("where")) if w is not None]
            if conditions:
                wrapped = [exp.Paren(this=c.copy()) for c in conditions]
                select.set("where", exp.Where(this=wrapped[0] if len(wrapped) == 1 else
                                              exp.And(this=wrapped[0], expression=wrapped[1])))
        else:
            join = select.args["joins"][position - 1]
            join.set("this", step_sources[0])
    return select


@dataclass
class Unread:
    """A step as written, with the steps it can see."""

    query: exp.Expression
    steps: dict[str, Any]

    def copy(self) -> "Unread":
        return self


# ---- conditions ------------------------------------------------------------------------------------------------------

def reference(node: exp.Expression) -> Ref:
    if not isinstance(node, exp.Column):
        raise Refuse("not_a_plain_column", node)
    only(node, "this", "table")
    if not isinstance(node.this, exp.Identifier):
        raise Refuse("not_a_plain_column", node)
    return Ref(node.table.casefold(), node.name)


def _bare(node: exp.Expression) -> exp.Expression:
    while isinstance(node, exp.Paren):
        node = only(node, "this").this
    return node


def _literal(node: exp.Expression) -> str:
    node = _bare(node)
    if isinstance(node, exp.Literal):
        only(node, "this", "is_string")
        return node.sql(dialect=TSQL)
    if isinstance(node, exp.National):
        only(node, "this")
        return "N'" + str(node.this).replace("'", "''") + "'"
    if isinstance(node, exp.Neg) and isinstance(node.this, exp.Literal) and not node.this.is_string:
        return "-" + str(node.this.this)
    if isinstance(node, exp.Null):
        raise Refuse("comparison_with_null", node)
    raise Refuse("condition_value", node)


def _number(node: exp.Expression) -> Decimal | None:
    node = _bare(node)
    if isinstance(node, exp.Literal) and not node.is_string:
        return Decimal(str(node.this))
    return None


def _day_type(node: exp.Expression) -> bool:
    return isinstance(node, exp.DataType) and str(getattr(node.this, "value", node.this)).upper() == "DATE" \
        and not node.expressions


def _value_side(node: exp.Expression) -> dict[str, Any] | None:
    """The column side of a comparison, or None when this side holds no column."""
    node = _bare(node)
    if isinstance(node, exp.Column):
        return {"ref": reference(node)}
    part = _DATE_PARTS.get(type(node))
    if part:
        only(node, "this")
        inner = node.this
        if isinstance(inner, exp.TsOrDsToDate):
            only(inner, "this", "default_date", "safe")
            inner = inner.this
        return {"ref": reference(inner), "of": part}
    if type(node) is exp.Cast and _day_type(node.args.get("to")):
        only(node, "this", "to")
        return {"ref": reference(node.this), "of": "date"}
    if type(node) is exp.Convert and _day_type(node.this):
        only(node, "this", "expression")
        return {"ref": reference(node.expression), "of": "date"}
    if isinstance(node, exp.Coalesce):
        only(node, "this", "expressions", "is_null")
        if len(node.expressions) != 1:
            raise Refuse("condition_function", node)
        instead = _literal(node.expressions[0])
        # ISNULL cuts the other value to the column's type, COALESCE does not: only values both read alike
        if instead != "''" and not instead.lstrip("-").isdigit():
            raise Refuse("condition_function", node)
        return {"ref": reference(node.this), "of": "ifnull", "instead": instead}
    if isinstance(node, exp.DateDiff):
        only(node, "this", "expression", "unit", "big_int", "date_part_boundary")
        unit = node.args.get("unit")
        unit = str(getattr(unit, "this", unit) or "").upper()
        ends = []
        for side in (node.args.get("expression"), node.this):  # (from, to)
            while isinstance(side, (exp.TsOrDsToDate, exp.TimeStrToTime, exp.TsOrDsToTimestamp)):
                side = side.this
            ends.append(reference(side))
        if unit not in _DATEDIFF_UNITS:
            raise Refuse("condition_function", node)
        return {"ref": ends[0], "of": "datediff", "unit": unit, "to": ends[1]}
    if node.find(exp.Column):
        raise Refuse("condition_function", node)
    return None


def condition(node: exp.Expression) -> dict[str, Any]:
    node = _bare(node)
    if isinstance(node, (exp.And, exp.Or)):
        only(node, "this", "expression")
        word = "and" if isinstance(node, exp.And) else "or"
        items: list[dict[str, Any]] = []
        for side in (node.this, node.expression):
            read = condition(side)
            items.extend(read[word] if word in read else [read])
        return {word: items}
    if isinstance(node, exp.Exists) or node.find(exp.Select):
        raise Refuse("sub_query_condition", node)
    negated = False
    if isinstance(node, exp.Not):
        only(node, "this")
        inner = _bare(node.this)
        if not isinstance(inner, (exp.In, exp.Is, exp.Between, exp.Like)):
            raise Refuse("condition_not", node)
        node, negated = inner, True
    if isinstance(node, exp.In):
        only(node, "this", "expressions")
        left = _value_side(node.this)
        if left is None or not node.expressions:
            raise Refuse("condition_value", node)
        return {**left, "op": "not in" if negated else "in", "values": [_literal(v) for v in node.expressions]}
    if isinstance(node, exp.Is):
        only(node, "this", "expression")
        left = _value_side(node.this)
        if left is None or not isinstance(node.expression, exp.Null):
            raise Refuse("condition_value", node)
        return {**left, "op": "is not null" if negated else "is null", "values": []}
    if isinstance(node, exp.Between):
        only(node, "this", "low", "high")
        left = _value_side(node.this)
        if left is None:
            raise Refuse("condition_value", node)
        return {**left, "op": "not between" if negated else "between",
                "values": [_literal(node.args["low"]), _literal(node.args["high"])]}
    if isinstance(node, exp.Like):
        only(node, "this", "expression")
        left = _value_side(node.this)
        if left is None:
            raise Refuse("condition_value", node)
        return {**left, "op": "not like" if negated else "like", "values": [_literal(node.expression)]}
    op = _COMPARE.get(type(node))
    if not op:
        raise Refuse("condition_unknown", node)
    only(node, "this", "expression")
    left, right = _value_side(node.this), _value_side(node.expression)
    if left is not None and right is not None:
        raise Refuse("condition_between_columns", node)
    if left is not None:
        return {**left, "op": op, "values": [_literal(node.expression)]}
    if right is not None:
        return {**right, "op": _SWAPPED.get(op, op), "values": [_literal(node.this)]}
    raise Refuse("condition_without_column", node)


def condition_sql(test: Mapping[str, Any]) -> str:
    for word in ("and", "or"):
        if word in test:
            return "(" + f" {word.upper()} ".join(condition_sql(item) for item in test[word]) + ")"
    column = test["ref"].sql()
    of = test.get("of")
    if of in ("year", "month", "day"):
        column = f"{of.upper()}({column})"
    elif of == "date":
        column = f"CAST({column} AS DATE)"
    elif of == "ifnull":
        column = f"ISNULL({column}, {test['instead']})"
    elif of == "datediff":
        column = f"DATEDIFF({test['unit']}, {column}, {test['to'].sql()})"
    op, values = test["op"], test["values"]
    if op in ("is null", "is not null"):
        return f"{column} {op.upper()}"
    if op in ("in", "not in"):
        return f"{column} {op.upper()} ({', '.join(values)})"
    if op in ("between", "not between"):
        return f"{column} {op.upper()} {values[0]} AND {values[1]}"
    return f"{column} {op.upper()} {values[0]}"


def _conjuncts(node: exp.Expression) -> list[exp.Expression]:
    node = _bare(node)
    if isinstance(node, exp.And):
        return _conjuncts(node.this) + _conjuncts(node.expression)
    return [node]


def _refs(test: Mapping[str, Any]) -> set[str]:
    if "and" in test or "or" in test:
        return set().union(*(_refs(item) for item in test.get("and", test.get("or"))))
    return {test["ref"].alias} | ({test["to"].alias} if "to" in test else set())


# ---- tables and joins ------------------------------------------------------------------------------------------------

def _table(source: exp.Expression) -> str:
    only(source, "this", "db", "catalog", "alias", "hints")
    for hint in source.args.get("hints") or ():
        names = {str(getattr(item, "name", item)).upper() for item in getattr(hint, "expressions", ())}
        if not isinstance(hint, exp.WithTableHint) or names - _READ_HINTS:
            raise Refuse("unknown_syntax", source)
    if source.args.get("alias") is not None:
        only(source.args["alias"], "this")
    parts = [source.args.get("catalog"), source.args.get("db"), source.this]
    return ".".join(quoted(part.name) for part in parts if part is not None)


def joined_tables(select: exp.Expression, facts: Facts) -> tuple[list[dict[str, Any]], str, list[dict[str, Any]], list[str]]:
    """The tables in order, the one whose rows are counted, the conditions inner joins add, and notes."""
    sources = sources_of(select)
    tables = {alias_of(source): source for source in sources}
    first = alias_of(sources[0])
    listed = [{"name": _table(sources[0]), "alias": first, "join": "", "on": [], "on_filters": []}]
    root, present, extra, notes = first, {first}, [], []
    for join in select.args.get("joins") or ():
        only(join, "this", "on", "side", "kind", "hint")
        side, kind = str(join.args.get("side") or "").upper(), str(join.args.get("kind") or "").upper()
        if side not in ("", "LEFT") or kind not in ("", "INNER", "OUTER"):
            raise Refuse("join_kind", join)
        on = join.args.get("on")
        if on is None:
            raise Refuse("join_without_columns", join)
        new = alias_of(join.this)
        pairs: list[tuple[Ref, Ref]] = []  # (already there, joined)
        narrowing: list[dict[str, Any]] = []
        for item in _conjuncts(on):
            if isinstance(item, exp.EQ) and isinstance(item.this, exp.Column) and isinstance(item.expression, exp.Column):
                only(item, "this", "expression")
                one, two = reference(item.this), reference(item.expression)
                if one.alias == new and two.alias in present:
                    pairs.append((two, one))
                    continue
                if two.alias == new and one.alias in present:
                    pairs.append((one, two))
                    continue
                raise Refuse("join_condition", item)
            test = condition(item)
            if side == "LEFT" and _refs(test) != {new}:
                raise Refuse("join_condition_on_kept_side", item)
            narrowing.append(test)
        if not pairs:
            raise Refuse("join_without_columns", join)
        if len({old.alias for old, _ in pairs}) != 1:
            raise Refuse("join_over_two_tables", join)
        old = pairs[0][0].alias
        known_new, known_old = facts.find(join.this), facts.find(tables[old])
        if known_new is None or known_old is None:
            raise Refuse("join_keys_unknown", join)
        new_columns = {ref.column.casefold() for _, ref in pairs}
        old_columns = {ref.column.casefold() for ref, _ in pairs}
        if any(key <= new_columns for key in known_new[1]):
            pass  # at most one row of the joined table for each row there
        elif side == "" and old == root and any(key <= old_columns for key in known_old[1]):
            root = new  # the joined table is the many side: its rows are what is counted
            notes.append("counts_rows_of_the_joined_table")
        else:
            raise Refuse("join_can_multiply_rows", join)
        present.add(new)
        entry = {"name": _table(join.this), "alias": new, "join": "left" if side == "LEFT" else "inner",
                 "on": [[a, b] for a, b in pairs], "on_filters": narrowing if side == "LEFT" else []}
        listed.append(entry)
        if side != "LEFT":
            extra.extend(narrowing)
    return listed, root, extra, notes


def from_sql(tables: list[dict[str, Any]]) -> str:
    text = f"{tables[0]['name']} AS {quoted(tables[0]['alias'])}"
    for entry in tables[1:]:
        on = [f"{a.sql()} = {b.sql()}" for a, b in entry["on"]] + [condition_sql(t) for t in entry["on_filters"]]
        word = "LEFT JOIN" if entry["join"] == "left" else "JOIN"
        text += f" {word} {entry['name']} AS {quoted(entry['alias'])} ON {' AND '.join(on)}"
    return text


# ---- figures ---------------------------------------------------------------------------------------------------------

class Figure:
    """Reads one selected expression into parts and the way they are put together."""

    def __init__(self, facts: Facts, tables: Mapping[str, exp.Table]):
        self.facts, self.tables = facts, tables
        self.parts: list[Part] = []
        self.combine = Combine()
        self.notes: list[str] = []

    def column_type(self, ref: Ref) -> str:
        """"whole", "exact" or "" (not known)."""
        known = self.facts.find(self.tables[ref.alias]) if ref.alias in self.tables else None
        kind = known[0].get(ref.column.casefold(), "") if known else ""
        return "whole" if kind in _WHOLE_TYPES else "exact" if kind in _EXACT_TYPES else ""

    def values_of(self, part: Part, node: exp.Expression) -> str:
        """The column (or product) an aggregate runs over; returns its type."""
        node = _bare(node)
        if type(node) is exp.Cast:
            only(node, "this", "to")
            kind = str(getattr(node.args["to"].this, "value", node.args["to"].this)).casefold()
            if kind not in ("float", "double"):
                raise Refuse("conversion_in_figure", node)
            part.exact = True
            self.values_of(part, node.this)
            return "exact"
        if isinstance(node, exp.Mul):
            only(node, "this", "expression")
            part.columns = (reference(_bare(node.this)), reference(_bare(node.expression)))
        elif isinstance(node, exp.Column):
            part.columns = (reference(node),)
        else:
            raise Refuse("arithmetic_inside_figure", node)
        kinds = {self.column_type(ref) for ref in part.columns}
        return "exact" if "exact" in kinds else "whole" if kinds == {"whole"} else ""

    def case(self, node: exp.Expression) -> tuple[dict[str, Any], exp.Expression, str]:
        """(condition, THEN value, "null" or "zero" for every other row) of a one-branch CASE or IIF."""
        if isinstance(node, exp.If):
            only(node, "this", "true", "false")
            test, then, other = node.this, node.args.get("true"), node.args.get("false")
            operand = None
        else:
            only(node, "this", "ifs", "default")
            branches = node.args.get("ifs") or []
            if len(branches) != 1:
                raise Refuse("case_several_branches", node)
            only(branches[0], "this", "true")
            test, then, other = branches[0].this, branches[0].args.get("true"), node.args.get("default")
            operand = node.this
        if operand is not None:
            test = exp.EQ(this=operand.copy(), expression=test.copy())
        if other is None or isinstance(_bare(other), exp.Null):
            rest = "null"
        elif _number(other) == 0:
            rest = "zero"
        else:
            raise Refuse("case_nonnull_else_contributes", node)
        return condition(test), _bare(then), rest

    def aggregate(self, node: exp.Expression) -> str:
        """Append the part(s) of one aggregate and return the type of its result."""
        if node.find(exp.Window) or isinstance(node.parent, exp.Window):
            raise Refuse("window_function", node)
        if isinstance(node, exp.Count):
            only(node, "this", "big_int")
            return self._count(_bare(node.this))
        only(node, "this")
        operation = {exp.Sum: "sum", exp.Avg: "average", exp.Min: "smallest", exp.Max: "largest"}[type(node)]
        inner = _bare(node.this)
        if isinstance(inner, exp.Distinct):
            only(inner, "expressions")
            if operation in ("sum", "average") or len(inner.expressions) != 1:
                raise Refuse("distinct_sum_or_average", node)
            inner = _bare(inner.expressions[0])
        part = Part(operation)
        if isinstance(inner, (exp.Case, exp.If)):
            test, then, rest = self.case(inner)
            part.filters = [test]
            value = _number(then)
            if value is not None:
                return self._case_of_number(node, part, then, value, rest)
            if rest == "zero":
                if operation != "sum":
                    raise Refuse("avg_else_zero_changes_denominator" if operation == "average"
                                 else "case_else_zero_in_smallest_largest", node)
                part.when_none = "zero_for_other_rows"
            if isinstance(then, exp.Coalesce):
                only(then, "this", "expressions", "is_null")
                if operation != "sum" or len(then.expressions) != 1 or _number(then.expressions[0]) != 0:
                    raise Refuse("null_replaced_inside_figure", node)
                part.when_none = "zero_if_rows" if rest == "zero" else "zero_if_matched"
                then = then.this
            kind = self.values_of(part, then)
        elif isinstance(inner, exp.Coalesce):
            only(inner, "this", "expressions", "is_null")
            if operation != "sum" or len(inner.expressions) != 1 or _number(inner.expressions[0]) != 0:
                raise Refuse("null_replaced_inside_figure", node)
            part.when_none = "zero_if_rows"
            kind = self.values_of(part, inner.this)
        elif _number(inner) is not None:
            if operation != "sum" or _number(inner) != 1:
                raise Refuse("figure_of_a_constant", node)
            part.operation, part.when_none = "rows", "null_if_none"
            self.parts.append(part)
            return "exact" if "." in str(inner.this) else "whole"
        else:
            kind = self.values_of(part, inner)
        part.whole = kind == "whole"
        if operation == "average" and not kind:
            raise Refuse("column_type_unknown", node)
        self.parts.append(part)
        return kind

    def _case_of_number(self, node: exp.Expression, part: Part, then: exp.Expression, value: Decimal, rest: str) -> str:
        """SUM or AVG of CASE WHEN c THEN <number>: a count of the matching rows, or their share."""
        kind = "exact" if "." in str(then.this) else "whole"
        if value != 1:
            part.times = str(then.this)
        if part.operation == "sum" and value != 0:
            part.operation = "rows"
            part.when_none = "zero_for_other_rows" if rest == "zero" else "null_if_none"
            self.parts.append(part)
            return kind
        if part.operation == "average" and rest == "zero" and value != 0:
            if self.combine.divide:
                raise Refuse("arithmetic_between_figures", node)
            part.operation = "rows"
            self.parts.append(part)
            self.parts.append(Part("rows"))
            self.combine.divide, self.combine.on_zero = "part", "empty"
            self.combine.whole = kind == "whole"
            self.notes.append("average_of_one_and_zero_is_a_share")
            return kind
        raise Refuse("figure_of_a_constant", node)

    def _count(self, inner: exp.Expression) -> str:
        part = Part("rows")
        if isinstance(inner, exp.Star) or _number(inner) is not None or isinstance(inner, exp.Literal):
            pass
        elif isinstance(inner, exp.Distinct):
            only(inner, "expressions")
            if len(inner.expressions) != 1:
                raise Refuse("unknown_syntax", inner)
            part.operation = "different"
            value = _bare(inner.expressions[0])
            if isinstance(value, (exp.Case, exp.If)):
                test, value, rest = self.case(value)
                if rest != "null":
                    raise Refuse("count_else_nonnull_counts_all_rows", inner)
                part.filters = [test]
            part.columns = (reference(value),)
        elif isinstance(inner, (exp.Case, exp.If)):
            test, then, rest = self.case(inner)
            if rest != "null":
                raise Refuse("count_else_nonnull_counts_all_rows", inner)
            part.filters = [test]
            if not isinstance(then, exp.Literal):
                part.operation, part.columns = "count_values", (reference(then),)
        elif isinstance(inner, exp.Column):
            part.operation, part.columns = "count_values", (reference(inner),)
        else:
            raise Refuse("count_of_an_expression", inner)
        self.parts.append(part)
        return "whole"

    def _factor(self, node: exp.Expression) -> tuple[exp.Expression, str, bool]:
        """(the rest, the number it is multiplied by or "", whether that number has a fraction)."""
        node = _bare(node)
        if isinstance(node, exp.Mul):
            only(node, "this", "expression")
            for rest, other in ((node.this, node.expression), (node.expression, node.this)):
                number = _number(other)
                if number is not None and _number(rest) is None:
                    inner, more, exact = self._factor(rest)
                    text = str(number * Decimal(more)) if more else str(number)
                    return inner, text, exact or "." in str(_bare(other).this)
        return node, "", False

    def _side(self, node: exp.Expression) -> str:
        """One side of a division: an aggregate, possibly converted or replaced when empty."""
        node = _bare(node)
        if type(node) is exp.Cast:
            only(node, "this", "to")
            kind = str(getattr(node.args["to"].this, "value", node.args["to"].this)).casefold()
            if kind not in ("float", "double", "decimal") or (kind == "decimal" and node.this.find(exp.Div)):
                raise Refuse("conversion_in_figure", node)
            self._side(node.this)
            return "exact"
        if isinstance(node, exp.Coalesce):
            only(node, "this", "expressions", "is_null")
            if len(node.expressions) != 1 or _number(node.expressions[0]) != 0:
                raise Refuse("null_replaced_inside_figure", node)
            kind = self._side(node.this)
            self.parts[-1].null_to_zero = True
            return kind
        if isinstance(node, _AGGREGATES):
            before = len(self.parts)
            kind = self.aggregate(node)
            if len(self.parts) != before + 1:
                raise Refuse("arithmetic_between_figures", node)
            return kind
        raise Refuse("arithmetic_between_figures", node)

    def read(self, node: exp.Expression, outer: bool = True) -> str:
        node = _bare(node)
        if isinstance(node, exp.Round) and outer:
            only(node, "this", "decimals")
            digits = _number(node.args.get("decimals")) if node.args.get("decimals") is not None else None
            if digits is None or digits != int(digits):
                raise Refuse("rounding", node)
            kind = self.read(node.this, outer=False)
            self.combine.round = int(digits)
            return kind
        if isinstance(node, exp.Coalesce):
            only(node, "this", "expressions", "is_null")
            if len(node.expressions) != 1 or _number(node.expressions[0]) != 0:
                raise Refuse("null_replaced_by_other_value", node)
            kind = self.read(node.this, outer=False)
            self.combine.when_null = "0"
            return kind
        if type(node) is exp.Cast:
            only(node, "this", "to")
            to = node.args["to"]
            kind = str(getattr(to.this, "value", to.this)).casefold()
            if kind in ("float", "double"):
                self.read(node.this, outer=False)
                return "exact"
            if kind == "decimal" and outer and len(to.expressions) == 2:
                digits = int(to.expressions[1].this.this)
                self.read(node.this, outer=False)
                self.combine.round = digits
                return "exact"
            raise Refuse("conversion_in_figure", node)
        if isinstance(node, _AGGREGATES):
            return self.aggregate(node)
        if isinstance(node, exp.Mul):
            rest, number, exact = self._factor(node)
            if not number:
                raise Refuse("arithmetic_between_figures", node)
            kind = self.read(rest, outer=False)
            if self.combine.when_null or self.combine.after or self.combine.round is not None:
                raise Refuse("arithmetic_between_figures", node)
            self.combine.after = number
            return "exact" if exact else kind
        if isinstance(node, exp.Div):
            only(node, "this", "expression", "typed", "safe")
            if self.combine.divide:
                raise Refuse("arithmetic_between_figures", node)
            top, before, before_exact = self._factor(node.this)
            top_kind = self._side(top)
            if self.combine.divide:
                raise Refuse("arithmetic_between_figures", node)
            top_kind = "exact" if before_exact else top_kind
            bottom = _bare(node.expression)
            number = _number(bottom)
            if number is not None:
                if number == 0:
                    raise Refuse("division_by_zero_written", node)
                self.combine.divide = str(_bare(bottom).this)
                bottom_kind = "exact" if "." in self.combine.divide else "whole"
            else:
                if isinstance(bottom, exp.Nullif):
                    only(bottom, "this", "expression")
                    if _number(bottom.expression) != 0:
                        raise Refuse("division_guard", node)
                    self.combine.on_zero, bottom = "empty", _bare(bottom.this)
                bottom, one, one_exact = self._factor(bottom)
                if one and Decimal(one) != 1:
                    raise Refuse("arithmetic_between_figures", node)
                bottom_kind = self._side(bottom)
                bottom_kind = "exact" if one_exact else bottom_kind
                self.combine.divide = "part"
            self.combine.before = before
            if "exact" in (top_kind, bottom_kind):
                self.combine.whole = False
                return "exact"
            if not top_kind or not bottom_kind:
                raise Refuse("division_type_unknown", node)
            self.combine.whole = True
            return "whole"
        if isinstance(node, (exp.Case, exp.If)):
            raise Refuse("case_around_figures", node)
        if node.find(exp.Window) or isinstance(node, exp.Window):
            raise Refuse("window_function", node)
        if node.find(exp.Subquery) or isinstance(node, exp.Subquery):
            raise Refuse("sub_query_figure", node)
        raise Refuse("figure_function", node)


def _agg_sql(part: Part) -> str:
    values = " * ".join(ref.sql() for ref in part.columns)
    if part.exact:
        values = f"CAST({values} AS FLOAT)"
    return {"rows": "COUNT(*)", "count_values": f"COUNT({values})", "different": f"COUNT(DISTINCT {values})",
            "sum": f"SUM({values})", "average": f"AVG({values})", "smallest": f"MIN({values})",
            "largest": f"MAX({values})"}[part.operation]


def group_of(node: exp.Expression) -> dict[str, str]:
    if isinstance(node, (exp.Rollup, exp.Cube, exp.GroupingSets)):
        raise Refuse("group_totals", node)
    try:
        side = _value_side(_bare(node))
    except Refuse as refusal:
        raise Refuse("group_expression", node) from refusal
    if side is None or side.get("of", "") not in ("", "year", "month", "date"):
        raise Refuse("group_expression", node)
    return {"of": side.get("of", ""), "alias": side["ref"].alias, "column": side["ref"].column}


def group_sql(group: Mapping[str, str]) -> str:
    column = Ref(group["alias"], group["column"]).sql()
    if group["of"] == "date":
        return f"CAST({column} AS DATE)"
    return f"{group['of'].upper()}({column})" if group["of"] else column


def result_form(flat: exp.Expression, position: int, facts: Facts) -> CalcForm:
    """The form of the figure selected at `position` of an already flattened query; raises Refuse."""
    if flat.args.get("having"):
        raise Refuse("having_not_in_notation", flat.args["having"])
    if flat.args.get("limit"):
        raise Refuse("row_limit", flat.args["limit"])
    if flat.args.get("distinct"):
        raise Refuse("select_distinct", flat)
    only(flat, "expressions", "from_", "from", "joins", "where", "group", "order", "into")
    tables, root, extra, notes = joined_tables(flat, facts)
    where = flat.args.get("where")
    filters: list[dict[str, Any]] = []
    if where is not None:
        only(where, "this")
        filters = [condition(item) for item in _conjuncts(where.this)]
    filters += extra
    groups: list[dict[str, str]] = []
    group = flat.args.get("group")
    if group is not None:
        if group.args.get("rollup") or group.args.get("cube") or group.args.get("grouping_sets") or group.args.get("totals"):
            raise Refuse("group_totals", group)
        only(group, "expressions")
        groups = [group_of(item) for item in group.expressions]
    positions: list[int | None] = [None] * len(groups)
    for at, item in enumerate(flat.expressions):
        inner = item.this if isinstance(item, exp.Alias) else item
        if inner.find(*_AGGREGATES) or isinstance(inner, _AGGREGATES):
            continue
        try:
            found = group_of(inner)
        except Refuse:
            continue
        for index, wanted in enumerate(groups):
            if positions[index] is None and {k: str(v).casefold() for k, v in found.items()} \
                    == {k: str(v).casefold() for k, v in wanted.items()}:
                positions[index] = at
    item = flat.expressions[position]
    if item.find(exp.Window):
        raise Refuse("window_function", item)
    figure = Figure(facts, {alias_of(source): source for source in sources_of(flat)})
    figure.read(item.this if isinstance(item, exp.Alias) else item)
    for part in figure.parts:
        if part.operation in ("sum", "average", "count_values") and any(ref.alias != root for ref in part.columns):
            raise Refuse("figure_of_a_repeated_row", item)
    form = CalcForm("proposal", tables, root, filters, groups, positions, figure.parts, figure.combine,
                    notes=notes + figure.notes)
    form.from_sql = from_sql(tables)
    form.where_sql = " AND ".join(condition_sql(test) for test in filters)
    form.group_sql = ", ".join(group_sql(g) for g in groups)
    for part in form.parts:
        part.where_sql = " AND ".join(condition_sql(test) for test in filters + part.filters)
        selected = [f"{group_sql(g)} AS [g{i}]" for i, g in enumerate(groups)] + [f"{_agg_sql(part)} AS [value]"]
        part.text = f"SELECT {', '.join(selected)} FROM {form.from_sql}" \
            + (f" WHERE {part.where_sql}" if part.where_sql else "") \
            + (f" GROUP BY {form.group_sql}" if groups else "")
    return form
