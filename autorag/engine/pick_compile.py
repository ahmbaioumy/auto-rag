"""Validate constrained choices and render only notation accepted by the current checker."""
from __future__ import annotations

import re
import datetime as dt
import calendar
from dataclasses import dataclass
from typing import Any, Mapping

from autorag.engine import compound, pick_schema, sql_notation
from autorag.engine import metric_guards as mg


@dataclass(frozen=True)
class CompiledChoice:
    accepted: bool
    plans: tuple[Any, ...] = ()
    joins: tuple[tuple[tuple[str, str, str, str], ...], ...] = ()
    kind: str = compound.ONE
    not_used: tuple[str, ...] = ()
    reason: str = ""
    statements: tuple[str, ...] = ()


def _quoted(value: str) -> str:
    return "[" + value.replace("]", "]]" ) + "]"


def _column(layer: Any, identifier: str) -> Any:
    if identifier not in layer.shown:
        raise ValueError("selected column is outside this person's visible layer")
    return layer.raw[identifier]


def _approved_path(layer: Any, root: str, target: str) -> tuple[Any, ...]:
    """Find the one approved, complete many-to-one path from the population to a parent."""
    paths = []

    def walk(table: str, seen: frozenset[str], path: tuple[Any, ...]) -> None:
        if table == target:
            paths.append(path)
            return
        for link in layer.links:
            if link.child == table and link.whole and link.parent not in seen:
                walk(link.parent, seen | {link.parent}, (*path, link))

    walk(root, frozenset({root}), ())
    if len(paths) != 1:
        raise ValueError("the approved relationship path is missing or ambiguous")
    return paths[0]


def _joins(layer: Any, root: str, identifiers: tuple[str, ...]) -> str:
    targets = {identifier.rsplit(".", 1)[0] for identifier in identifiers if identifier}
    paths = [_approved_path(layer, root, target) for target in sorted(targets - {root})]
    edges = []
    for path in paths:
        for link in path:
            if link not in edges:
                edges.append(link)
    joins = []
    reached = {root}
    all_tables = {root, *(link.parent for link in edges)}
    while reached != all_tables:
        ready = [link for link in edges if link.child in reached and link.parent not in reached]
        if not ready:
            raise ValueError("approved joins do not form one unambiguous tree")
        link = min(ready, key=lambda item: item.parent)
        child, parent = _quoted(link.child.rsplit(".", 1)[-1]), _quoted(link.parent.rsplit(".", 1)[-1])
        joins.append(f" JOIN {parent} ON {child}.{_quoted(link.column)} = {parent}.{_quoted(link.parent_column)}")
        reached.add(link.parent)
    return "".join(joins)


def _sql_column(identifier: str) -> str:
    table, column = identifier.rsplit(".", 1)
    return f"{_quoted(table.rsplit('.', 1)[-1])}.{_quoted(column)}"


def _unique_named(layer: Any, identifiers: tuple[str, ...], label: str) -> str:
    candidates = tuple(identifier for identifier in identifiers if identifier in layer.shown)
    named = tuple(identifier for identifier in candidates if layer.names_column(identifier))
    if len(candidates) > 1 and len(named) != 1:
        names = ", ".join(str(layer.raw[identifier].name) for identifier in candidates)
        return f"Which {label} did you mean: {names}?"
    if len(named) == 1 and candidates and named[0] not in candidates:
        return f"Which {label} did you mean?"
    return ""


def _period(choice: Mapping[str, Any], date_id: str, today: str) -> str:
    kind, value = choice.get("period_kind", "all"), str(choice.get("period_value", ""))
    date = _sql_column(date_id)
    if kind == "all":
        return ""
    if kind == "year" and re.fullmatch(r"\d{4}", value):
        return f" WHERE YEAR({date}) = {value}"
    if kind == "month" and re.fullmatch(r"\d{4}-\d{2}", value):
        year, month = value.split("-")
        if not 1 <= int(month) < len(calendar.month_abbr):
            raise ValueError("period month is outside the calendar")
        return f" WHERE YEAR({date}) = {year} AND MONTH({date}) = {int(month)}"
    if kind == "relative_days" and re.fullmatch(r"\d+", value) and int(value) > 0:
        end = dt.date.fromisoformat(today)
        start = end - dt.timedelta(days=int(value))
        return f" WHERE {date} >= '{start.isoformat()}' AND {date} < '{end.isoformat()}'"
    raise ValueError("period choice is not supported or is incomplete")


def compile_choice(layer: Any, choice: Mapping[str, Any], *, question: str, today: str, max_chars: int) -> CompiledChoice:
    """Compile an exact choice object. Missing, extra, ambiguous, or unapproved choices are refused."""
    required = {"thing_counted", "population", "measure", "date_role", "period_kind", "period_value",
                "filters", "grouping", "order", "limit", "template", "second_period_kind", "second_period_value"}
    if set(choice) != required:
        return CompiledChoice(False, reason="choice fields are incomplete or unexpected")
    core = {"thing_counted", "population", "measure", "period_kind", "template"}
    needed = set(core)
    if choice.get("period_kind") != "all" or choice.get("template") in {"per_period", "compare_two_periods"}:
        needed.add("date_role")
    if choice.get("template") == "ranking":
        needed.update({"grouping", "order", "limit"})
    if choice.get("template") == "compare_two_periods":
        needed.update({"second_period_kind", "second_period_value"})
    if any(choice.get(key) == pick_schema.NOT_CLEAR for key in needed):
        return CompiledChoice(False, reason="the selection needs clarification or is absent from the data")
    template = choice["template"]
    if template not in pick_schema.AVAILABLE_TEMPLATES:
        return CompiledChoice(False, reason="the selected calculation template is not available")
    population, measure, date_id = str(choice["population"]), str(choice["measure"]), str(choice["date_role"])
    expected_thing = population if template == "count_of_lines" else measure if template == "count_of_things" else population
    if choice["thing_counted"] != expected_thing:
        return CompiledChoice(False, reason="the counted thing does not match the selected calculation")
    if date_id == pick_schema.NOT_IN_DATA:
        date_id = ""
    grouping = "" if choice["grouping"] == pick_schema.NOT_IN_DATA else str(choice["grouping"])
    order = "" if choice["order"] == pick_schema.NOT_IN_DATA else str(choice["order"])
    if population not in layer.tables or measure not in layer.shown:
        return CompiledChoice(False, reason="the selected population or measure is not visible")
    if date_id and date_id not in layer.shown:
        return CompiledChoice(False, reason="the selected date is not visible")
    root = population
    selected = _column(layer, measure)
    if layer.table_of(measure) != root:
        return CompiledChoice(False, reason="a parent measure could be repeated across population rows")
    operation = {"total": "sum", "average_per_line": "average", "smallest": "smallest", "largest": "largest"}.get(template)
    if operation and hasattr(layer, "names_column"):
        candidates = tuple(identifier for identifier, entry in layer.shown.items()
                           if entry["table"] == population and operation in entry["operations"])
        clarification = _unique_named(layer, candidates, "measure")
        if clarification:
            return CompiledChoice(False, reason=clarification)
        named = tuple(identifier for identifier in candidates if layer.names_column(identifier))
        if len(named) == 1 and measure != named[0]:
            return CompiledChoice(False, reason=f"Use the measure named by the question: {layer.raw[named[0]].name}?")
    if template == "count_of_lines":
        figure = "COUNT(*)"
    elif template == "count_of_things":
        if selected.kind != "column" or selected.role != "id":
            return CompiledChoice(False, reason="thing counting needs a visible identity column")
        figure = f"COUNT(DISTINCT {_sql_column(measure)})"
    else:
        if operation is None:
            operation = "sum"
        if selected.kind not in ("column", "product"):
            return CompiledChoice(False, reason="the selected measure cannot be calculated")
        figure = f"{ {'sum': 'SUM', 'average': 'AVG', 'smallest': 'MIN', 'largest': 'MAX'}[operation] }({_sql_column(measure)})"
    relation = _quoted(population.rsplit(".", 1)[-1])
    if (choice["period_kind"] != "all" or template in {"per_period", "compare_two_periods"}) \
            and hasattr(layer, "names_column"):
        found_dates = []
        for identifier in layer.shown:
            if layer.raw[identifier].role != "date":
                continue
            try:
                if layer.table_of(identifier) == population or _approved_path(layer, population, layer.table_of(identifier)):
                    found_dates.append(identifier)
            except ValueError:
                continue
        candidates = tuple(found_dates)
        clarification = _unique_named(layer, candidates, "date role")
        if clarification:
            return CompiledChoice(False, reason=clarification)
    try:
        period_where = _period(choice, date_id, today) if date_id else ""
    except ValueError as error:
        return CompiledChoice(False, reason=str(error))
    where = period_where
    if choice["period_kind"] != "all" and not date_id:
        return CompiledChoice(False, reason="a period requires an explicit approved date role")
    for condition in choice["filters"]:
        if not isinstance(condition, Mapping) or set(condition) != {"column", "comparison", "value", "question_words"}:
            return CompiledChoice(False, reason="filter evidence is incomplete")
        identifier, comparison, value = str(condition["column"]), str(condition["comparison"]), str(condition["value"])
        if identifier not in layer.shown or comparison not in {"=", "!=", "<", "<=", ">", ">="}:
            return CompiledChoice(False, reason="filter is outside the visible layer or comparison set")
        stored = layer.stored(identifier)
        column_type = str(layer.raw[identifier].column_type).split("(", 1)[0].strip().casefold()
        numeric = column_type in mg._NUMERIC_TYPES  # noqa: SLF001 - same type allowlist as the notation checker
        if stored and value not in stored:
            return CompiledChoice(False, reason="filter value is not in the approved stored-value list")
        if not stored and (not numeric or not re.fullmatch(r"-?\d+(?:\.\d+)?", value)
                           or value.casefold() not in question.casefold()):
            return CompiledChoice(False, reason="filter value is not an approved code or a number said in the question")
        words = str(condition["question_words"])
        if not words or words.casefold() not in question.casefold():
            return CompiledChoice(False, reason="filter does not name matching question words")
        literal = value if numeric and not stored else "'" + value.replace("'", "''") + "'"
        clause = f"{_sql_column(identifier)} {comparison} {literal}"
        where += (" AND " if where else " WHERE ") + clause
    groups = grouping
    if groups and groups not in layer.shown:
        return CompiledChoice(False, reason="grouping column is not visible")
    group_sql = ""
    if groups:
        group_sql = f" GROUP BY {_sql_column(groups)}"
    if template == "per_period":
        if not date_id or choice["period_kind"] != "all":
            return CompiledChoice(False, reason="per-period needs an approved date and no single-period filter")
        group_sql = f" GROUP BY YEAR({_sql_column(date_id)})"
    if template == "ranking" and (not groups or isinstance(choice["limit"], bool)
                                   or not isinstance(choice["limit"], int) or choice["limit"] <= 0
                                   or order not in ("ascending", "descending")):
        return CompiledChoice(False, reason="ranking needs a grouping and positive limit")
    references = tuple(filter(None, (measure if template != "count_of_lines" else "", date_id,
                                     *(str(item.get("column", "")) for item in choice["filters"]), groups)))
    try:
        join_sql = _joins(layer, root, references)
    except ValueError as error:
        return CompiledChoice(False, reason=str(error))
    sql = f"SELECT {figure} FROM {relation}{join_sql}{where}{group_sql}"
    if template == "ranking":
        direction = "ASC" if order == "ascending" else "DESC"
        sql += f" ORDER BY {figure} {direction} LIMIT {choice['limit']}"
    elif order not in ("", "ascending", "descending"):
        return CompiledChoice(False, reason="order choice is invalid")
    if template == "compare_two_periods":
        second_kind, second_value = choice["second_period_kind"], str(choice["second_period_value"])
        if second_kind not in ("year", "month") or not date_id:
            return CompiledChoice(False, reason="two explicit periods are required")
        second = {**choice, "period_kind": second_kind, "period_value": second_value}
        second_where = _period(second, date_id, today)
        if period_where and second_where:
            first_statement = sql
            second_statement = sql.replace(period_where, second_where, 1)
            sql = first_statement + " UNION ALL " + second_statement
        else:
            return CompiledChoice(False, reason="two explicit periods are required")
    taken = compound.take(sql, {})
    statements = taken.statements
    translations = tuple(sql_notation.translate(text, layer.relation(population), max_chars=max_chars) for text in statements)
    if not all(item.accepted for item in translations):
        why = next(item.refusal.sentence for item in translations if not item.accepted)
        return CompiledChoice(False, kind=taken.kind, reason=why)
    accounted = [str(choice["thing_counted"]), str(choice["population"]), str(choice["measure"]),
                 str(choice["date_role"]), str(choice["period_kind"]), str(choice["period_value"]),
                 str(choice["grouping"]), str(choice["order"]), str(choice["limit"]), str(choice["template"]),
                 str(choice["second_period_kind"]), str(choice["second_period_value"]),
                 *(str(item.get("question_words", "")) for item in choice["filters"])]
    not_used = tuple(pick_schema.question_words(question, accounted))
    return CompiledChoice(True, tuple(item.plan for item in translations), tuple(item.joins for item in translations),
                          taken.kind, not_used, statements=statements)
