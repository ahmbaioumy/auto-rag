"""Explain report SQL as located evidence; this module never executes or rewrites SQL."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.dialects.tsql import TSQL


@dataclass(frozen=True)
class Located:
    text: str
    line: int | None
    column: int | None


@dataclass
class Measure:
    name: str
    select: Located
    formula: Located
    kind: str
    population: str
    own_filter: Located | None
    grouping: list[Located]
    unit: str = "unknown"
    state: str = "explained only"
    reason_keys: list[str] = field(default_factory=list)


@dataclass
class QueryReport:
    state: str
    reason_keys: list[str]
    tables: list[Located] = field(default_factory=list)
    columns: list[Located] = field(default_factory=list)
    joins: list[dict[str, Any]] = field(default_factory=list)
    filters: list[Located] = field(default_factory=list)
    date_limits: list[Located] = field(default_factory=list)
    having: list[Located] = field(default_factory=list)
    groups: list[Located] = field(default_factory=list)
    measures: list[Measure] = field(default_factory=list)
    sorting: list[Located] = field(default_factory=list)
    row_limits: list[Located] = field(default_factory=list)
    date_warnings: list[dict[str, Any]] = field(default_factory=list)
    parameters: list[Located] = field(default_factory=list)
    holes: list[Located] = field(default_factory=list)
    steps: list[dict[str, Any]] = field(default_factory=list)
    unknown_syntax: list[Located] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_AGGREGATE_NAMES = {
    exp.Count: "count", exp.Sum: "sum", exp.Avg: "average",
    exp.Min: "smallest", exp.Max: "largest",
}


def _located(node: exp.Expression) -> Located:
    return Located(node.sql(dialect=TSQL), node.meta.get("line"), node.meta.get("col"))


def _walk_in_order(root: exp.Expression) -> list[exp.Expression]:
    """Preorder traversal follows source expression order and preserves nested steps."""
    result: list[exp.Expression] = []
    stack = [root]
    while stack:
        node = stack.pop()
        result.append(node)
        stack.extend(reversed(list(node.iter_expressions())))
    return result


def _case_notes(node: exp.Expression) -> list[str]:
    """Return Q1 rule keys whose exact conditions are not established by syntax alone."""
    notes: list[str] = []
    for case in node.find_all(exp.Case):
        default = case.args.get("default")
        if default is not None:
            value = default.this if isinstance(default, exp.Literal) else None
            if value == "0":
                notes.append("case_else_zero_empty_and_null")
            elif value == "1":
                notes.append("case_else_one_nonnull")
            else:
                notes.append("case_nonnull_else_contributes")
        else:
            notes.append("case_implicit_else_null")
        notes.append("case_condition_true_only_false_and_unknown_else")
    return notes


def _measure_kind(node: exp.Expression) -> str:
    if not isinstance(node, exp.Func):
        return "ratio"
    if isinstance(node, exp.Count) and isinstance(node.this, exp.Distinct):
        return "distinct_count"
    if isinstance(node, exp.Count) and isinstance(node.this, exp.Case):
        return "conditional_count"
    if isinstance(node, exp.Sum) and isinstance(node.this, exp.Case):
        return "conditional_sum"
    if isinstance(node, exp.Count):
        return "count"
    return _AGGREGATE_NAMES.get(type(node), "aggregate")


def _date_warnings(tree: exp.Expression) -> list[dict[str, Any]]:
    warnings: list[dict[str, Any]] = []
    for node in _walk_in_order(tree):
        if isinstance(node, exp.Between) and any(isinstance(child, exp.Column) for child in node.walk()):
            warnings.append({"key": "between_time_inclusive", "place": _located(node)})
        if isinstance(node, (exp.Cast, exp.TryCast, exp.Convert)) and any(
                isinstance(child, exp.Column) for child in node.walk()):
            warnings.append({"key": "date_cast_semantics", "place": _located(node)})
        if isinstance(node, exp.EQ):
            left, right = node.this, node.expression
            pair = (left, right) if isinstance(left, exp.Column) else (right, left)
            if isinstance(pair[0], exp.Column) and isinstance(pair[1], exp.Literal) and pair[1].is_string:
                if "-" in str(pair[1].this) and ":" not in str(pair[1].this):
                    warnings.append({"key": "date_equality_midnight", "place": _located(node)})
    return warnings


def _holes(text: str) -> list[Located]:
    """Locate standard report template markers without interpreting their values."""
    found: list[Located] = []
    cursor = 0
    while True:
        start = text.find("{{", cursor)
        if start < 0:
            return found
        end = text.find("}}", start + 2)
        if end < 0:
            return found
        line = text.count("\n", 0, start) + 1
        last_newline = text.rfind("\n", 0, start)
        found.append(Located(text[start:end + 2], line, start - last_newline))
        cursor = end + 2


def _parse_text(text: str) -> str:
    """Keep source offsets while presenting each unresolved template marker as a SQL bind marker."""
    return re.sub(r"\{\{[^}]*\}\}", lambda match: "?" + " " * (len(match.group(0)) - 1), text)


def analyze(query: str, *, dialect: str = "tsql") -> QueryReport:
    """Inventory one report query and explain its measures without claiming unsupported equivalence."""
    report = QueryReport(state="explained only", reason_keys=[], holes=_holes(query))
    if report.holes:
        report.reason_keys.append("template_holes_unbound")
    try:
        parsed = sqlglot.parse(_parse_text(query), read=dialect)
    except Exception:  # parser errors are evidence, not grounds to silently discard text
        report.state = "not_readable"
        report.reason_keys.append("parse_failed")
        report.unknown_syntax.append(Located(query, 1, 1))
        report.steps.append({"kind": "opaque_command", "place": Located(query, 1, 1), "state": "not_readable"})
        return report
    statements = [statement for statement in parsed if statement is not None]
    for index, tree in enumerate(statements):
        nodes = _walk_in_order(tree)
        if isinstance(tree, exp.Command):
            kind = "opaque_command"
            report.state = "not readable"
            report.reason_keys.append("opaque_command_not_readable")
            report.unknown_syntax.append(_located(tree))
        elif isinstance(tree, exp.Select):
            kind = "select"
        elif isinstance(tree, exp.Create):
            target = tree.find(exp.Table)
            kind = "temp_table" if target is not None and target.name.startswith("#") else "create_statement"
        elif isinstance(tree, exp.Union):
            kind = "union"
        elif isinstance(tree, exp.With):
            kind = "cte"
        else:
            kind = "statement"
        substep = 0
        for step_node in nodes:
            if isinstance(step_node, exp.CTE):
                substep += 1
                report.steps.append({"order": f"{index + 1}.{substep}", "kind": "cte",
                                     "name": step_node.alias_or_name, "place": _located(step_node)})
            elif isinstance(step_node, exp.Subquery):
                substep += 1
                report.steps.append({"order": f"{index + 1}.{substep}", "kind": "subquery",
                                     "place": _located(step_node)})
            elif isinstance(step_node, exp.Union):
                substep += 1
                report.steps.append({"order": f"{index + 1}.{substep}", "kind": "union",
                                     "place": _located(step_node)})
        report.steps.append({"order": index + 1, "kind": kind, "place": _located(tree)})
        for node in nodes:
            if isinstance(node, exp.Table):
                report.tables.append(_located(node))
            elif isinstance(node, exp.Column):
                report.columns.append(_located(node))
            elif isinstance(node, exp.Join):
                report.joins.append({"kind": str(node.args.get("kind") or "INNER").upper(),
                                     "target": _located(node.this),
                                     "condition": _located(node.args["on"]) if node.args.get("on") else None})
            elif isinstance(node, exp.Where):
                report.filters.append(_located(node.this))
                has_date_part = any(isinstance(part, (exp.Year, exp.Month, exp.Day, exp.Between))
                                    for part in node.this.walk())
                has_date_text = any(isinstance(part, exp.Literal) and part.is_string
                                    and re.match(r"\d{4}-\d{2}-\d{2}", str(part.this))
                                    for part in node.this.walk())
                if has_date_part or has_date_text:
                    report.date_limits.append(_located(node.this))
            elif isinstance(node, exp.Having):
                report.having.append(_located(node.this))
            elif isinstance(node, exp.Group):
                report.groups.extend(_located(part) for part in node.expressions)
            elif isinstance(node, exp.Order):
                report.sorting.extend(_located(part) for part in node.expressions)
            elif isinstance(node, (exp.Limit, exp.Fetch, exp.Top)):
                report.row_limits.append(_located(node))
            elif isinstance(node, exp.Parameter):
                report.parameters.append(_located(node))
            elif isinstance(node, exp.Placeholder):
                report.parameters.append(_located(node))
        select_nodes = [node for node in nodes if isinstance(node, exp.Select)]
        for projection in [item for select_node in select_nodes for item in select_node.expressions]:
            select_node = projection.find_ancestor(exp.Select)
            if select_node is None:
                continue
            aggregate = next((item for item in _walk_in_order(projection)
                              if type(item) in _AGGREGATE_NAMES), None)
            if isinstance(projection, exp.Div):
                kind_ = "ratio"
                formula = projection
            elif aggregate is not None:
                kind_ = _measure_kind(aggregate)
                formula = aggregate
            else:
                continue
            own_filter = None
            if isinstance(formula, exp.Func):
                case = formula.this.find(exp.Case) if formula.this else None
                if case:
                    branches = case.args.get("ifs") or []
                    if branches:
                        own_filter = _located(branches[0].this)
            reasons = _case_notes(formula)
            reasons.append("no_approved_calculation_binding")
            if isinstance(formula, exp.Avg) and formula.this.find(exp.Case) and formula.this.find(exp.Case).args.get("default"):
                reasons.append("avg_else_zero_changes_denominator")
            if isinstance(formula, exp.Count) and formula.this.find(exp.Case) and formula.this.find(exp.Case).args.get("default"):
                reasons.append("count_else_nonnull_counts_all_rows")
            if isinstance(formula, exp.Div):
                reasons += ["ratio_grain_and_population_unproven", "division_type_zero_and_null_semantics_unproven",
                            "whole_number_division_semantics_unproven", "division_by_zero_behavior_unproven"]
            if any(isinstance(item, exp.Distinct) for item in formula.walk()):
                reasons.append("distinct_scope_preserved_only_at_source_aggregate")
            if select_node.args.get("joins"):
                reasons.append("join_row_multiplication_requires_cardinality_proof")
            if select_node.args.get("where") and own_filter:
                reasons.append("measure_filter_kept_out_of_query_where")
            report.measures.append(Measure(
                name=projection.alias_or_name or projection.sql(dialect=dialect), select=_located(select_node),
                formula=_located(formula),
                kind=kind_, population="query row multiset after joins and WHERE; grouping/HAVING/limits remain query scope",
                own_filter=own_filter,
                grouping=[_located(part) for part in (select_node.args.get("group").expressions
                                                       if select_node.args.get("group") else [])],
                reason_keys=list(dict.fromkeys(reasons))))
        report.date_warnings.extend(_date_warnings(tree))
        supported_nodes = (exp.Select, exp.From, exp.Table, exp.Identifier, exp.Column, exp.Join, exp.Where,
                           exp.Group, exp.Having, exp.Order, exp.Ordered, exp.Limit, exp.Fetch, exp.Top, exp.Count, exp.Sum,
                           exp.Avg, exp.Min, exp.Max, exp.Case, exp.If, exp.When, exp.Literal, exp.Null,
                           exp.And, exp.Or, exp.Not, exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE,
                           exp.Between, exp.Paren, exp.Alias, exp.Div, exp.Mod, exp.Mul, exp.Add, exp.Sub,
                           exp.Distinct, exp.Parameter, exp.Placeholder, exp.Cast, exp.TryCast, exp.Convert,
                           exp.Year, exp.Month, exp.Day, exp.Union, exp.With, exp.CTE, exp.Subquery,
                           exp.Create, exp.Command)
        for node in nodes:
            if not isinstance(node, supported_nodes):
                report.unknown_syntax.append(_located(node))
        if kind in {"statement", "create_statement"} and not isinstance(tree, exp.Select):
            report.unknown_syntax.append(_located(tree))
    if report.unknown_syntax:
        report.reason_keys.append("unknown_syntax_retained")
    if not report.measures:
        report.reason_keys.append("no_measure_detected")
    return report
