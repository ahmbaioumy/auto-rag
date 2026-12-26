"""run-catalog: ONE catalogue per database, from which any allowed calculation is put together.

The entries come from the Build (`generated_measures.Entry`: tables, permitted columns, proposed products; the admin's decisions
are the existing confirmations, no second store). A plan names operation + column or approved product + filters + split + time +
top. This module only checks the plan against the catalogue and writes the formula; the number is calculated by the answer
engine's guarded path (`AnswerEngine.calculate`: rights, row rules, links, no double counting, data checks, time of reading).
Nothing here reads a database.

Idea known from semantic layers (Cube, MetricFlow: entities, dimensions, measures with an aggregation); idea only, no code taken.
"""

from __future__ import annotations

import calendar
import datetime as _dt
import json
from dataclasses import dataclass, replace
from typing import Any, Mapping, Sequence

from autorag.engine import generated_measures as gm
from autorag.engine import metric_builder as mb
from autorag.engine import metric_guards as mg

YEAR, MONTH = "year", "month"
NONE = "none"
_TIME_SPLITS = (YEAR, MONTH)
_MONTHS = len(calendar.month_abbr) - 1  # the calendar, not a setting
_TEXT_TYPES = frozenset({"text", "varchar", "nvarchar", "char", "nchar", "ntext"})  # types that hold words
_PLAN_ID = "plan_figure"
_PLAN_MEASURE = "gm_plan"
_FORMULA = {gm.ROWS: "COUNT({})", gm.DIFFERENT: "COUNT(DISTINCT {})", gm.OP_SUM: "SUM({})", gm.OP_AVG: "AVG({})",
            gm.OP_MIN: "MIN({})", gm.OP_MAX: "MAX({})", gm.OP_LAST: "SUM({})"}
_ADDING = frozenset({gm.OP_SUM, gm.OP_AVG})
_NEVER_SUM = frozenset({gm.R_PRICE, gm.R_SCORE, gm.R_ID})

# reasons of a refused plan: ids of the strings file
BAD_FORM, UNKNOWN, OPERATION = "CAT-REFUSE-FORM", "CAT-REFUSE-UNKNOWN", "CAT-REFUSE-OPERATION"
NEVER_SUM, NOT_ALLOWED, CONFIRM, PERSONAL = ("CAT-REFUSE-NEVER-SUM", "CAT-REFUSE-NOT-ALLOWED", "CAT-REFUSE-CONFIRM",
                                             "CAT-REFUSE-PERSONAL")
GROUP, VALUE, PERIOD = "CAT-REFUSE-GROUP", "CAT-REFUSE-VALUE", "CAT-REFUSE-PERIOD"
SHARE, TOP, TOO_MANY, NO_DATE = "CAT-REFUSE-SHARE", "CAT-REFUSE-TOP", "CAT-REFUSE-TOO-MANY", "CAT-REFUSE-NO-DATE"


class Refused(Exception):
    """A plan the catalogue does not allow, with the true reason. `column`: the entry the reason is about, so the caller can check
    the person's rights on it before naming it."""

    def __init__(self, message_id: str, **fields: str) -> None:
        super().__init__(message_id)
        self.message_id, self.fields = message_id, fields


@dataclass(frozen=True)
class Plan:
    operation: str
    column: str
    filters: tuple[tuple[str, str], ...] = ()
    split: tuple[str, ...] = ()
    year: int = 0
    month: int = 0
    top: int = 0

    @property
    def time_split(self) -> str:
        return MONTH if MONTH in self.split else (YEAR if YEAR in self.split else "")

    @property
    def groups(self) -> tuple[str, ...]:
        return tuple(s for s in self.split if s not in _TIME_SPLITS)


def read_plan(raw: Mapping[str, Any]) -> Plan:
    """The fixed form (run-catalog/PLAN-FORM.json), checked strictly: what a model wrote is data, never trusted."""
    def number(key: str) -> int:
        value = raw.get(key, 0)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise Refused(BAD_FORM)
        return value

    operation, column = raw.get("operation"), raw.get("column")
    filters, split = raw.get("filters", []), raw.get("split", [])
    if (not isinstance(operation, str) or operation not in gm.OPERATIONS or not isinstance(column, str) or column == NONE
            or not isinstance(filters, (list, tuple)) or not isinstance(split, (list, tuple))):
        raise Refused(BAD_FORM)
    pairs = []
    for item in filters:
        if not isinstance(item, Mapping) or not isinstance(item.get("column"), str) or not isinstance(item.get("value"), str):
            raise Refused(BAD_FORM)
        pairs.append((item["column"], item["value"]))
    if any(not isinstance(s, str) for s in split):
        raise Refused(BAD_FORM)
    plan = Plan(operation, column, tuple(pairs), tuple(dict.fromkeys(split)), number("year"), number("month"), number("top"))
    if (plan.month > _MONTHS or (plan.month and not plan.year) or (plan.year and plan.time_split == YEAR)
            or (plan.month and plan.time_split) or plan.year > _dt.date.max.year - 1
            or len({c for c, _ in plan.filters}) != len(plan.filters)):
        raise Refused(PERIOD if (plan.month or plan.year) else BAD_FORM)
    if plan.operation == gm.SHARE and not (plan.filters or plan.split):
        raise Refused(SHARE)
    if plan.top and not plan.split:
        raise Refused(TOP)
    return plan


def span(year: int, month: int) -> tuple[_dt.date, _dt.date] | None:
    """The half-open period of a year or one month of it."""
    if not year:
        return None
    if not month:
        return _dt.date(year, 1, 1), _dt.date(year + 1, 1, 1)
    return _dt.date(year, month, 1), _dt.date(year + (month == _MONTHS), month % _MONTHS + 1, 1)


def parts(first: _dt.date, last: _dt.date, unit: str) -> list[tuple[str, tuple[_dt.date, _dt.date]]]:
    """(label, half-open period) of every year or month from the first to the last day with data."""
    if unit == YEAR:
        return [(f"{year:04d}", span(year, 0)) for year in range(first.year, last.year + 1)]  # type: ignore[misc]
    months = [divmod(index, _MONTHS) for index in range(first.year * _MONTHS + first.month - 1, last.year * _MONTHS + last.month)]
    return [(f"{year:04d}-{month + 1:02d}", span(year, month + 1)) for year, month in months]  # type: ignore[misc]


@dataclass(frozen=True)
class Prepared:
    """A plan turned into what the guarded path reads: one figure, its measures, the group ids and the filters."""
    plan: Plan
    operation: str  # the calculation itself: for a share the count or the sum it is a share of
    name: str
    spec: mb.MetricSpec
    measures: tuple[mg.Measure, ...]
    groups: tuple[str, ...]  # dimension ids
    filters: tuple[tuple[str, str], ...]  # (dimension id, value asked)
    columns: tuple[tuple[str, str], ...]  # (table, column) of everything named: the person needs rights on all of them
    time_column: str = ""
    range_only: bool = False
    automatic: bool = False  # usable at once, nobody has confirmed it yet

    @property
    def key(self) -> str:
        return json.dumps([self.operation, self.plan.column, self.filters, self.groups], ensure_ascii=False)

    def extend(self, catalogue: Any) -> Any:
        """The engine's catalogue with this one figure in it (for this answer only, never stored)."""
        model = replace(catalogue.model, measures=(*catalogue.model.measures, *self.measures))
        return replace(catalogue, metrics=(*catalogue.metrics, self.spec), model=model)


def entries_by_id(catalogue: Any) -> dict[str, gm.Entry]:
    return {e.id: e for e in catalogue.entries}


def listing(catalogue: Any, allowed: Any) -> list[dict[str, Any]]:
    """The catalogue as one person may see it. `allowed(table, column)`: that person's rights (column "" = the table)."""
    groups = {(d.table, d.column) for d in catalogue.model.dimensions}
    dates = {t.name: t.time_column or "" for t in catalogue.model.tables}
    out = []
    for e in catalogue.entries:
        columns = [c for c, _ in e.parts] if e.kind == gm.PRODUCT else [e.column]
        if not all(allowed(e.table, c) for c in columns):
            continue
        if e.role == gm.R_PERSONAL and not any(ready for _, ready in e.operations):
            continue  # personal and waiting for the admin: not offered, not in the AI's list
        out.append({"id": e.id, "kind": e.kind, "table": e.table, "name": e.name, "meaning": e.meaning, "role": e.role,
                    "operations": [op for op, ready in e.operations if ready], "not_confirmed": list(e.automatic),
                    "waiting": [op for op, ready in e.operations if not ready],
                    "group": e.kind == gm.COLUMN and (e.table, e.column) in groups,
                    "date": dates.get(e.table, "")})
    return out


def named_columns(catalogue: Any, plan: Plan) -> tuple[tuple[str, str], ...]:
    """(table, column) of every catalogue entry the plan names ("" = the table itself). A name that is not listed is refused."""
    known = entries_by_id(catalogue)
    names = [plan.column, *(c for c, _ in plan.filters), *plan.groups]
    out: list[tuple[str, str]] = []
    for name in names:
        entry = known.get(name)
        if entry is None:
            raise Refused(UNKNOWN, name=name)
        out += [(entry.table, c) for c, _ in entry.parts] if entry.kind == gm.PRODUCT else [(entry.table, entry.column)]
    return tuple(dict.fromkeys(out))


def prepare(catalogue: Any, plan: Plan, *, operation_words: str = "") -> Prepared:
    """Refuses what the catalogue does not allow, with the true reason. `operation_words`: how the operation is named."""
    known = entries_by_id(catalogue)
    columns = named_columns(catalogue, plan)
    entry = known[plan.column]
    ready = dict(entry.operations)
    said = operation_words or plan.operation

    def no(reason_id: str) -> Refused:
        return Refused(OPERATION, operation=said, name=entry.name, reason=reason_id)

    if plan.operation not in ready:
        adding = plan.operation in (gm.OP_SUM, gm.SHARE)  # an average may be refused for another reason
        raise no(NEVER_SUM if adding and entry.role in _NEVER_SUM else NOT_ALLOWED)
    operation = plan.operation
    if operation == gm.SHARE:
        operation = gm.ROWS if entry.kind == gm.TABLE else gm.OP_SUM
        if operation not in ready:
            raise no(NOT_ALLOWED)
    if not ready[operation]:
        raise no(PERSONAL if entry.role == gm.R_PERSONAL else CONFIRM)

    dimensions = {(d.table, d.column): d.id for d in catalogue.model.dimensions}

    def dimension(name: str) -> str:
        other = known[name]
        found = dimensions.get((other.table, other.column)) if other.kind == gm.COLUMN else None
        if found is None:
            raise Refused(GROUP, name=other.name)
        return found

    groups = tuple(dimension(name) for name in plan.groups)
    filters = tuple((dimension(name), value) for name, value in plan.filters)
    time_column = next((t.time_column or "" for t in catalogue.model.tables if t.name == entry.table), "")
    if plan.time_split and not time_column:
        raise Refused(NO_DATE, name=entry.name)

    types = {m.column: m.column_type for m in catalogue.model.measures if m.table == entry.table}
    additivity = "additive" if operation in _ADDING or operation == gm.ROWS else "non_additive"
    if entry.kind == gm.PRODUCT:
        measures = tuple(gm.product_measures(entry, "additive"))
        inner = gm.product_formula([m.id for m in measures])
    else:
        if entry.kind == gm.TABLE:
            column, column_type = entry.parts[0]
        else:
            column, column_type = entry.column, entry.column_type or types.get(entry.column)
        if operation == gm.OP_LAST:
            additivity = mg._SEMI_PREFIX + mg._SEMI_LAST  # noqa: SLF001
        measures = (mg.Measure(_PLAN_MEASURE, entry.table, column, additivity=additivity, column_type=column_type, generated=True,
                               aggregate=mg.FOLDED if operation == gm.DIFFERENT and str(column_type).split("(")[0].strip().lower() in _TEXT_TYPES else None),)
        inner = _PLAN_MEASURE
    spec = mb.MetricSpec(_PLAN_ID, "", _FORMULA[operation].format(inner), None, (), "", entry.name, definition=entry.meaning,
                         built_by_app=True)
    return Prepared(plan, operation, entry.name, spec, measures, groups, filters, columns, time_column,
                    automatic=operation in entry.automatic)
