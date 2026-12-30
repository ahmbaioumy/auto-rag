"""Read one report query (or script) and say what it calculates. Never executes or rewrites SQL.

The inventory lists what stands in the text, with its place. Each figure of a result SELECT then either gets a complete
calculation form (engine/rule_form.py, a proposal the app does not calculate from) or the exact reason why not. Holes
and steps have the same shape as in the macro reader: RuleHole records, and (line, text) pairs.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re
from typing import Any, Mapping

import sqlglot
from sqlglot import exp
from sqlglot.dialects.tsql import TSQL

from autorag.engine import build_prompts
from autorag.engine.rule_contract import RuleHole
from autorag.engine import rule_form as rf

_KINDS = {exp.Count: "count", exp.Sum: "sum", exp.Avg: "average", exp.Min: "smallest", exp.Max: "largest"}
_AGGREGATES = tuple(_KINDS)
_HOLE_KINDS = {"cell", "parameter", "function", "variable", "secret"}
_CLOCK_NAMES = {"getdate", "getutcdate", "sysdatetime", "sysutcdatetime", "sysdatetimeoffset", "current_timestamp"}
_MARK = re.compile(r"\{\{\s*([^{}:]*?)\s*(?::\s*([^{}]*?)\s*)?\}\}")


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
    state: str = "explained only"  # can be calculated, explained only, not readable
    reason: str = ""  # why there is no form: the first thing that was not understood
    reason_keys: list[str] = field(default_factory=list)
    form: rf.CalcForm | None = None
    statement: int = 1
    position: int = 0  # place in the select list, from 0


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
    holes: list[RuleHole] = field(default_factory=list)
    steps: list[tuple[int, str]] = field(default_factory=list)
    unknown_syntax: list[Located] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _place(node: exp.Expression) -> tuple[int | None, int | None]:
    for child in node.walk():
        if child.meta.get("line") is not None:
            return child.meta.get("line"), child.meta.get("col")
    return None, None


def _located(node: exp.Expression) -> Located:
    return Located(node.sql(dialect=TSQL), *_place(node))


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
    """What the CASE parts of a figure do to empty and other rows, in named checks."""
    notes: list[str] = []
    for case in node.find_all(exp.Case):
        default = case.args.get("default")
        if default is None:
            notes.append("case_implicit_else_null")
        elif isinstance(default, exp.Literal) and default.this == "0":
            notes.append("case_else_zero_empty_and_null")
        elif isinstance(default, exp.Literal) and default.this == "1":
            notes.append("case_else_one_nonnull")
        else:
            notes.append("case_nonnull_else_contributes")
        notes.append("case_condition_true_only_false_and_unknown_else")
    return notes


def _date_warnings(tree: exp.Expression) -> list[dict[str, Any]]:
    warnings: list[dict[str, Any]] = []
    for node in _walk_in_order(tree):
        if isinstance(node, exp.Between) and any(
                isinstance(child, exp.Literal) and child.is_string and re.match(r"\d{4}-?\d{2}-?\d{2}", str(child.this))
                for child in node.walk()):
            warnings.append({"key": "between_time_inclusive", "place": _located(node)})
        if isinstance(node, (exp.Cast, exp.TryCast, exp.Convert)) and any(
                isinstance(child, exp.DataType) and str(getattr(child.this, "value", child.this)).upper() == "DATE"
                for child in node.walk()) and node.find(exp.Column):
            warnings.append({"key": "date_cast_semantics", "place": _located(node)})
        if isinstance(node, exp.EQ):
            left, right = node.this, node.expression
            pair = (left, right) if isinstance(left, exp.Column) else (right, left)
            if isinstance(pair[0], exp.Column) and isinstance(pair[1], exp.Literal) and pair[1].is_string \
                    and re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(pair[1].this)):
                warnings.append({"key": "date_equality_midnight", "place": _located(node)})
    return warnings


def _marks(text: str) -> tuple[str, list[RuleHole]]:
    """Template markers become holes; the parser sees a variable of the same length in their place."""
    holes: list[RuleHole] = []

    def replace(match: re.Match) -> str:
        kind, name = match.group(1).casefold(), match.group(2)
        if name is None:
            kind, name = "variable", match.group(1)
        line = text.count("\n", 0, match.start()) + 1
        column = match.start() - text.rfind("\n", 0, match.start())
        holes.append(RuleHole(name or "value", kind if kind in _HOLE_KINDS else "variable", f"query:{line}:{column}"))
        span = match.group(0)
        return ("@h" + "_" * len(span))[:max(len(span), 2)] if "\n" not in span else span

    return _MARK.sub(replace, text), holes


def _value_holes(tree: exp.Expression, holes: list[RuleHole]) -> None:
    """Values the text does not hold: variables, and the clock."""
    for node in _walk_in_order(tree):
        name, kind = "", ""
        if isinstance(node, (exp.Parameter, exp.SessionParameter)):
            name, kind = node.sql(dialect=TSQL), "parameter"
        elif isinstance(node, exp.Placeholder):
            name, kind = node.sql(dialect=TSQL), "parameter"
        elif isinstance(node, (exp.CurrentTimestamp, exp.CurrentDate)):
            name, kind = "the day the report runs", "function"
        elif isinstance(node, exp.Anonymous) and str(node.this).casefold() in _CLOCK_NAMES:
            name, kind = "the day the report runs", "function"
        if name and not name.startswith("@h_"):
            line, column = _place(node)
            holes.append(RuleHole(name, kind, f"query:{line or 1}:{column or 1}"))


def _result_selects(tree: exp.Expression) -> list[exp.Expression]:
    if isinstance(tree, exp.Union):
        return _result_selects(tree.this) + _result_selects(tree.expression)
    if isinstance(tree, exp.Subquery):
        return _result_selects(tree.this)
    return [tree] if isinstance(tree, exp.Select) else []


def _step_figures(select: exp.Expression, temps: Mapping[str, exp.Expression]) -> set[str]:
    """Names of columns that a step of this query has already aggregated."""
    steps = list(temps.values())
    steps += [node for node in select.find_all(exp.Select) if node is not select]
    names: set[str] = set()
    for step in steps:
        step = step.query if isinstance(step, rf.Unread) else step
        for item in getattr(step, "expressions", ()):
            if isinstance(item, exp.Alias) and item.find(*_AGGREGATES):
                names.add(item.alias.casefold())
    return names


def _kind_of(item: exp.Expression) -> str:
    if item.find(exp.Div) or isinstance(item, exp.Div):
        return "ratio"
    node = next((node for node in _walk_in_order(item) if isinstance(node, _AGGREGATES)), None)
    if node is None:
        return "figure"
    if isinstance(node, exp.Count) and isinstance(node.this, exp.Distinct):
        return "distinct_count"
    if isinstance(node, (exp.Count, exp.Sum)) and node.find(exp.Case, exp.If):
        return "conditional_count" if isinstance(node, exp.Count) else "conditional_sum"
    return _KINDS[type(node)]


def _measures(report: QueryReport, number: int, tree: exp.Expression, facts: rf.Facts,
              temps: Mapping[str, exp.Expression], blocked: str) -> None:
    selects = _result_selects(tree)
    for select in selects:
        in_steps = _step_figures(select, temps)
        flat: exp.Expression | None = None
        failed = blocked or ("union_result" if isinstance(tree, exp.Union) else "")
        if not failed:
            try:
                flat = rf.flatten(tree, facts, temps)
            except rf.Refuse as refusal:
                failed = refusal.code
            except Exception:  # noqa: BLE001 - whatever the reader did not foresee is refused, never guessed
                failed = "unknown_syntax"
        for position, projection in enumerate(select.expressions):
            item = projection.this if isinstance(projection, exp.Alias) else projection
            asks = item.find(exp.Subquery, exp.Select) is not None
            figure = asks or item.find(exp.AggFunc) is not None
            from_step = not figure and any(column.name.casefold() in in_steps for column in
                                           ([item] if isinstance(item, exp.Column) else item.find_all(exp.Column)))
            if not figure and not from_step:
                continue
            aggregate = next((node for node in _walk_in_order(item) if isinstance(node, _AGGREGATES)), None)
            formula = item if isinstance(item, exp.Div) or aggregate is None else aggregate
            case = formula.find(exp.Case)
            own = case.args.get("ifs") if case is not None else None
            group = select.args.get("group")
            measure = Measure(
                name=projection.alias_or_name or projection.sql(dialect=TSQL), select=_located(select),
                formula=_located(formula), kind=_kind_of(item),
                population="the rows of the query after its joins and WHERE; grouping and limits stay with the query",
                own_filter=_located(own[0].this) if own else None,
                grouping=[_located(part) for part in (group.expressions if group else [])],
                statement=number, position=position)
            reason = "sub_query_figure" if asks and failed != "value_missing" else failed
            if not reason and from_step:
                reason = "figure_made_in_a_step"
            if not reason:
                try:
                    measure.form = rf.result_form(flat, position, facts)
                except rf.Refuse as refusal:
                    reason = refusal.code
                except Exception:  # noqa: BLE001
                    reason = "unknown_syntax"
            notes = _case_notes(formula)
            if measure.form is not None:
                measure.state = "can be calculated"
                notes += measure.form.notes
                if len(measure.form.tables) > 1:
                    notes.append("join_kept_as_the_report_writes_it")
            else:
                measure.reason = reason
                notes.insert(0, reason)
            measure.reason_keys = list(dict.fromkeys(notes))
            report.measures.append(measure)


def _inventory(report: QueryReport, tree: exp.Expression) -> None:
    for node in _walk_in_order(tree):
        if isinstance(node, exp.Table):
            report.tables.append(_located(node))
        elif isinstance(node, exp.Column):
            report.columns.append(_located(node))
        elif isinstance(node, exp.Join):
            kind = " ".join(str(node.args.get(key) or "") for key in ("side", "kind")).strip().upper()
            report.joins.append({"kind": kind or "INNER", "target": _located(node.this),
                                 "condition": _located(node.args["on"]) if node.args.get("on") else None})
        elif isinstance(node, exp.Where):
            report.filters.append(_located(node.this))
            if any(isinstance(part, (exp.Year, exp.Month, exp.Day, exp.Between)) or isinstance(part, exp.Literal)
                   and part.is_string and re.match(r"\d{4}-\d{2}-\d{2}", str(part.this)) for part in node.this.walk()):
                report.date_limits.append(_located(node.this))
        elif isinstance(node, exp.Having):
            report.having.append(_located(node.this))
        elif isinstance(node, exp.Group):
            report.groups.extend(_located(part) for part in node.expressions)
        elif isinstance(node, exp.Order):
            report.sorting.extend(_located(part) for part in node.expressions)
        elif isinstance(node, (exp.Limit, exp.Fetch)):
            report.row_limits.append(_located(node))
        elif isinstance(node, (exp.Parameter, exp.Placeholder)):
            report.parameters.append(_located(node))


def _step_lines(report: QueryReport, tree: exp.Expression) -> None:
    def line(node: exp.Expression) -> int:
        return _place(node)[0] or 1

    def reads(node: exp.Expression) -> str:
        names = dict.fromkeys(("#" if rf.table_key(t).startswith("#") else "") + t.name for t in node.find_all(exp.Table)
                              if not isinstance(t.parent, exp.Into))
        return ", ".join(names) or "no table"

    for node in _walk_in_order(tree):
        if isinstance(node, exp.CTE):
            report.steps.append((line(node), f"cte {node.alias}: reads {reads(node.this)}"))
        elif isinstance(node, exp.Subquery):
            report.steps.append((line(node), f"sub-query: reads {reads(node.this)}"))
        elif isinstance(node, exp.Union):
            report.steps.append((line(node), "union: puts two results together"))
    into = tree.args.get("into")
    if into is not None:
        report.steps.append((line(tree), f"temp table {rf.table_key(into.this)}: reads {reads(tree)}"))
    elif _result_selects(tree):
        report.steps.append((line(tree), f"select: reads {reads(tree)}"))
    else:
        report.steps.append((line(tree), f"statement: {tree.key}"))


def analyze(query: str, *, dialect: str | None = None, catalog: Mapping[str, Any] | None = None) -> QueryReport:
    """Inventory one report script and give every figure a form or a reason.

    `catalog`: {table name: {"columns": {name: SQL type}, "keys": [[column, ...]]}} of the source the report reads.
    `dialect`: the Build setting `sql_dialect` when not given.
    """
    dialect = dialect or str(build_prompts.settings()["sql_dialect"])
    report = QueryReport(state="explained only", reason_keys=[])
    text, holes = _marks(query)
    report.holes = holes
    text = re.sub(r"(?im)^[ \t]*GO[ \t]*;?[ \t]*$", ";", text)
    try:
        parsed = sqlglot.parse(text, read=dialect)
    except Exception:  # parser errors are evidence, not grounds to silently discard text
        report.state = "not readable"
        report.reason_keys += (["template_holes_unbound"] if holes else []) + ["parse_failed"]
        report.unknown_syntax.append(Located(query, 1, 1))
        report.steps.append((1, "opaque command: not readable"))
        return report
    statements = [statement for statement in parsed if statement is not None and not isinstance(statement, exp.Semicolon)]
    facts = rf.Facts(catalog)
    temps: dict[str, exp.Expression] = {}
    blocked = "" if dialect == "tsql" else "dialect_not_supported"
    results: list[tuple[int, exp.Expression, dict[str, exp.Expression]]] = []
    for number, tree in enumerate(statements, 1):
        written = tree.sql(dialect=TSQL).strip()
        _value_holes(tree, report.holes)
        _inventory(report, tree)
        report.date_warnings.extend(_date_warnings(tree))
        if re.fullmatch(r"(?i)SET\s+NOCOUNT\s+(ON|OFF)", written):
            continue
        if isinstance(tree, exp.Command):
            report.state = "not readable"
            report.reason_keys.append("opaque_command_not_readable")
            report.unknown_syntax.append(_located(tree))
            report.steps.append((_place(tree)[0] or 1, "opaque command: not readable"))
            blocked = blocked or "other_statement"
            continue
        _step_lines(report, tree)
        dropped = re.fullmatch(r"(?i)DROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?\[?(#\w+)\]?", written)
        if dropped:
            temps.pop(dropped.group(1).casefold(), None)
            continue
        if isinstance(tree, exp.Select) and tree.args.get("into") is not None:
            target = tree.args["into"].this
            if isinstance(target, exp.Table) and rf.table_key(target).startswith("#") \
                    and rf.table_key(target) not in temps:
                step = tree.copy()
                step.set("into", None)
                temps[rf.table_key(target)] = rf.Unread(step, dict(temps))
                continue
        if isinstance(tree, (exp.Select, exp.Union)) and tree.args.get("into") is None:
            results.append((number, tree, dict(temps)))
            continue
        report.unknown_syntax.append(_located(tree))
        blocked = blocked or "other_statement"
    if report.holes:
        report.reason_keys.append("template_holes_unbound")
    for number, tree, seen in results:
        _measures(report, number, tree, facts, seen, "value_missing" if report.holes else blocked)
    if report.unknown_syntax or any(m.reason == "unknown_syntax" for m in report.measures):
        report.reason_keys.append("unknown_syntax_retained")
    if not report.measures:
        report.reason_keys.append("no_measure_detected")
    elif all(measure.form is not None for measure in report.measures) and report.state != "not readable":
        report.state = "can be calculated"
    report.reason_keys = list(dict.fromkeys(report.reason_keys))
    return report
