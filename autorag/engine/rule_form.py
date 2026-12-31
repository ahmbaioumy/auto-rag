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

from autorag.engine.rule_rows import (Facts, Ref, Refuse, Unread, _bare, _conjuncts, _literal, _number,
                                      _value_side, alias_of, condition, condition_sql, flatten, from_sql,
                                      joined_tables, only, reference, sources_of, table_key)

_WHOLE_TYPES = {"int", "integer", "bigint", "smallint", "tinyint"}
_EXACT_TYPES = {"decimal", "numeric", "float", "real", "money", "smallmoney", "double"}
_AGGREGATES = (exp.Count, exp.Sum, exp.Avg, exp.Min, exp.Max)

__all__ = ["CalcForm", "Combine", "Facts", "Part", "Refuse", "Unread", "flatten", "result_form", "table_key"]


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
    expression: Any = None  # workbook arithmetic over already checked aggregate parts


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
