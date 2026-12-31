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
import re
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any, Mapping, Sequence

from sqlglot import exp

from autorag.engine import generated_measures as gm
from autorag.engine import metric_builder as mb
from autorag.engine import metric_guards as mg
from autorag.engine import shapes
from autorag.engine import wording
from autorag.engine.config import ConfigService, get_message

YEAR, MONTH = "year", "month"
NONE = "none"
_TIME_SPLITS = (YEAR, MONTH)
_MONTHS = len(calendar.month_abbr) - 1  # the calendar, not a setting
_YES_NO, _NUMBER = "yesno", "number"  # the kinds of a condition named by its column
_VERSION = "version"  # a condition the app adds: the version that counts
COMPARISONS = {"=": "=", "!=": "\u2260", "<": "<", "<=": "\u2264", ">": ">", ">=": "\u2265"}  # comparison -> how it is shown
_FORM_KEYS = frozenset({"operation", "column", "filters", "split", "year", "month", "top", "per", "date", "bindings", "counts",
                        "of", "words_not_understood", "sure", "from", "to", "low", "things", "having", "parts"})
_DAY_OR_MONTH = re.compile(r"(\d{4})-(\d{2})(?:-(\d{2}))?")
_FILTER_KEYS = frozenset({"column", "value", "op", "kind", "raw", "said"})
_STORED_NUMBER = re.compile(r"-?\d+(\.\d+)?")
_TRUTHS = {"true": "1", "yes": "1", "1": "1", "false": "0", "no": "0", "0": "0"}


def shown(value: str, op: str = "=") -> str:
    """A filter's value as it is said beside the figure: the comparison goes with it."""
    return value if op == "=" else f"{COMPARISONS[op]} {value}"
TEXT_TYPES = _TEXT_TYPES = frozenset({"text", "varchar", "nvarchar", "char", "nchar", "ntext"})  # types that hold words
_PLAN_ID = "plan_figure"
_PLAN_MEASURE = "gm_plan"
_FORMULA = {gm.ROWS: "COUNT({})", gm.DIFFERENT: "COUNT(DISTINCT {})", gm.OP_SUM: "SUM({})", gm.OP_AVG: "AVG({})",
            gm.OP_MIN: "MIN({})", gm.OP_MAX: "MAX({})", gm.OP_LAST: "SUM({})"}
_ADDING = frozenset({gm.OP_SUM, gm.OP_AVG})
_SECOND_STEPS = {gm.OP_AVG: exp.Avg, gm.OP_MIN: exp.Min, gm.OP_MAX: exp.Max}
_PER_GROUP = "gm_per"
_REJECTED = "rejected"  # knowledge_layer.REJECTED
_NEVER_SUM = frozenset({gm.R_PRICE, gm.R_SCORE, gm.R_ID})

# reasons of a refused plan: ids of the strings file
BAD_FORM, UNKNOWN, OPERATION = "CAT-REFUSE-FORM", "CAT-REFUSE-UNKNOWN", "CAT-REFUSE-OPERATION"
PROTECTED = "CAT-REFUSE-PROTECTED"
NEVER_SUM, NOT_ALLOWED, CONFIRM, PERSONAL = ("CAT-REFUSE-NEVER-SUM", "CAT-REFUSE-NOT-ALLOWED", "CAT-REFUSE-CONFIRM",
                                             "CAT-REFUSE-PERSONAL")
PER_ROW, PER_ROW_BASE = "CAT-REFUSE-PER-ROW", "CAT-REFUSE-PER-ROW-BASE"
VERSION_UNSAID, VERSION_ASKED = "CAT-REFUSE-VERSION", "CAT-REFUSE-VERSION-ASK"
NEWEST_VALUE = "{newest}"  # the newest version is read when the figure is calculated, not when the plan is made
TOPIC = "CAT-REFUSE-TOPIC"  # {why}: the approved data does not cover what was asked
CHANGED = "CAT-REFUSE-CHANGED"  # {date}: the column behind it changed; the admin confirms again
WAY = "CAT-REFUSE-WAY"  # {table_a} {table_b}: no link waits for a Yes; the app is not sure which connection is meant
TWO_WAYS = "CAT-REFUSE-TWO-WAYS"  # {table_a} {table_b}: several ways in use; the admin chooses the usual one
WHICH_DATE = "CAT-REFUSE-WHICH-DATE"  # {name}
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
    date_column: str = ""
    top: int = 0
    per: str = ""  # two steps: first the sum for each row of this table, then the operation over those sums
    typed: tuple[tuple[str, str, str], ...] = ()  # (column, stored value, "yesno" | "number") of a condition named by its column
    compare: tuple[tuple[str, str], ...] = ()  # (column, comparison) of the filters that are not "="
    days: tuple[_dt.date, _dt.date] | None = None  # a range of days or months, half-open; then year and month are 0
    low: bool = False  # `top` takes the SMALLEST figures
    things: bool = False  # the figure is HOW MANY things of `per` there are (whose first step fits `having`)
    having: tuple[str, str] = ()  # (comparison, number) on the first step of each thing
    parts: tuple[str, ...] = ()  # the other tables of one table kept in parts: read together as one, never added up

    @property
    def second(self) -> str:
        """The second step of a two-step figure, "" for a figure of one step."""
        return "count" if self.things else (self.operation if self.per else "")

    def period(self) -> tuple[_dt.date, _dt.date] | None:
        return self.days or span(self.year, self.month)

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
            or not isinstance(filters, (list, tuple)) or not isinstance(split, (list, tuple)) or set(raw) - _FORM_KEYS):
        raise Refused(BAD_FORM)
    pairs, typed, compare = [], [], []
    for item in filters:
        if (not isinstance(item, Mapping) or not isinstance(item.get("column"), str) or not isinstance(item.get("value"), str)
                or set(item) - _FILTER_KEYS or item.get("op", "=") not in tuple(COMPARISONS)):
            raise Refused(BAD_FORM)  # a part that is not understood is never dropped: the whole form is refused
        pairs.append((item["column"], item["value"]))
        if item.get("op", "=") != "=":
            compare.append((item["column"], item["op"]))
        if "kind" in item:
            stored, kind = item.get("raw"), item.get("kind")
            if kind not in (_YES_NO, _NUMBER) or not isinstance(stored, str) or (kind == _NUMBER and not stored.isdigit()):
                raise Refused(BAD_FORM)
            typed.append((item["column"], stored, kind))
    if any(not isinstance(s, str) for s in split):
        raise Refused(BAD_FORM)
    per = raw.get("per", "")
    date_column = raw.get("date", "")
    if not isinstance(date_column, str):
        raise Refused(BAD_FORM)
    date_column = "" if date_column == NONE else date_column
    things, having = raw.get("things") is True, raw.get("having") or ()
    if not isinstance(per, str) or (per not in ("", NONE) and operation not in (
            (gm.ROWS, gm.DIFFERENT, gm.OP_SUM) if things else _SECOND_STEPS)):
        raise Refused(BAD_FORM)
    if (things and per in ("", NONE)) or (having and not (
            things and isinstance(having, (list, tuple)) and len(having) == 2 and having[0] in tuple(COMPARISONS)
            and isinstance(having[1], str) and _STORED_NUMBER.fullmatch(having[1]))):
        raise Refused(BAD_FORM)
    plan = Plan(operation, column, tuple(pairs), tuple(dict.fromkeys(split)), number("year"), number("month"), date_column,
                number("top"),
                "" if per == NONE else per, tuple(typed), tuple(compare), _range(raw), raw.get("low") is True, things,
                tuple(having), _tables(raw.get("parts", ())))
    if plan.days and (plan.year or plan.month):
        raise Refused(PERIOD)
    if (plan.month > _MONTHS or (plan.month and not plan.year) or (plan.year and plan.time_split == YEAR)
            or (plan.month and plan.time_split) or plan.year > _dt.date.max.year - 1
            or len({c for c, _ in plan.filters}) != len(plan.filters)):
        raise Refused(PERIOD if (plan.month or plan.year) else BAD_FORM)
    if plan.operation == gm.SHARE and not (plan.filters or plan.split):
        raise Refused(SHARE)
    if (plan.top or plan.low) and not plan.split:
        raise Refused(TOP)
    return plan


def _tables(raw: Any) -> tuple[str, ...]:
    if not isinstance(raw, (list, tuple)) or any(not isinstance(t, str) or not t for t in raw) or len(set(raw)) != len(raw):
        raise Refused(BAD_FORM)
    return tuple(raw)


def _range(raw: Mapping[str, Any]) -> tuple[_dt.date, _dt.date] | None:
    """"from" and "to", each a day or a month and both inside the range -> the half-open days."""
    first, last = raw.get("from", ""), raw.get("to", "")
    if not first and not last:
        return None
    found = [_DAY_OR_MONTH.fullmatch(v) if isinstance(v, str) else None for v in (first, last)]
    try:
        start = _dt.date(int(found[0][1]), int(found[0][2]), int(found[0][3] or 1))
        year, month = int(found[1][1]), int(found[1][2])
        end = _dt.date(year, month, int(found[1][3])) + _dt.timedelta(1) if found[1][3] else span(year, month)[1]
    except (TypeError, ValueError, OverflowError):
        raise Refused(PERIOD) from None
    if start >= end:
        raise Refused(PERIOD)
    return start, end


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


def _names_a_row(table: str, columns: Sequence[str]) -> bool:
    """Whether these columns together are the NAME of one row: "name", "title", "CompanyName", "ContactName", a table's own
    word with "name", or first and last name. A first name alone, or a name of something else ("ShipName"), is a value."""
    own = {form.rstrip("s") for w in gm.words_of(table.split(".")[-1])  # "presses" is also said "press"
           for form in (w.casefold(), w.casefold().removesuffix("es"))}
    said = [{w.casefold().rstrip("s") for w in gm.words_of(c)} - own for c in columns]
    if len(columns) > 1:
        return all("name" in {w.casefold() for w in gm.words_of(c)} for c in columns)
    return said[0] <= {"name", "title", "company", "full", "contact"}


def _naming_key(catalogue: Any, known: Mapping[str, Any], table: str) -> Any:
    """The entry of the column that tells the rows of `table` apart: what a link into it points at, else its id column."""
    for link in catalogue.model.links:
        if link.accepted and not link.private and link.parent_table == table:
            found = known.get(f"{table}.{link.parent_column}")
            if found is not None:
                return found
    return next((e for e in catalogue.entries if e.table == table and e.kind == gm.COLUMN and e.role == gm.R_ID), None)


def name_column(catalogue: Any, known: Mapping[str, Any], entry: Any) -> Any:
    """The entry of the approved NAME of the thing `entry` points at (a list of the published table, or a whole link to a
    table with one name column); None when there is none."""
    if entry.kind != gm.COLUMN:
        return None
    topic = getattr(catalogue, "topic", None)
    one = topic.of(entry.table) if topic is not None else None
    pairs = getattr(one, "named", None) or {}
    if entry.table == getattr(one, "table", None) and entry.column in pairs:
        found = known.get(f"{entry.table}.{pairs[entry.column]}")
        return found if found is not None and found.role != gm.R_PERSONAL else None
    for link in catalogue.model.links:
        if link.accepted and not link.private and not link.orphans and not link.noted \
                and (link.child_table, link.child_column) == (entry.table, entry.column) and link.parent_table != entry.table:
            names = [e for e in catalogue.entries if e.table == link.parent_table and e.kind == gm.COLUMN
                     and e.role != gm.R_PERSONAL and e.column != link.parent_column and _names_a_row(e.table, [e.column])]
            if len(names) == 1:
                return names[0]
    return None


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
    per: tuple[str, ...] = ()  # (table, column, declared type) the first step sums by
    numbered: tuple[tuple[int, str], ...] = ()  # (place among the groups, what one is called): groups named by number
    keyed: tuple[int, ...] = ()  # places of groups that are a thing's key, behind its name: shown only to tell equal names apart
    extra: tuple[mg.Dimension, ...] = ()  # the key dimensions of those groups
    open_keys: tuple[int, ...] = ()  # of those, the keys that are no personal column: their number may be shown
    text: bool = False  # different values of a text: the answer says when only capitals or blanks tell two apart
    edge: str = ""  # smallest | largest of a date column
    overlap: bool = False  # a thing may be in several groups: each counts it once
    literal: Mapping[str, tuple[str, bool]] = field(default_factory=dict)  # dimension -> (stored value, as a number)
    compare: Mapping[str, str] = field(default_factory=dict)  # dimension -> comparison, where it is not "="
    dated: mg.Table | None = None  # the table with the date of the row it belongs to
    union: mg.Table | None = None  # the table with its other parts: its rows are read from all of them
    automatic: bool = False  # usable at once, nobody has confirmed it yet
    scale: int = 0  # decimals of a figure that is stored as a whole number
    unnamed: bool = False  # a group is an id without an approved name: only the number is known
    threshold: tuple[str, Decimal] = ()  # (comparison, number as stored) a thing's first step must fit to be counted
    # a list of states and a figure about its days: "days" = the total of every day first, then `plan.operation` of those
    # totals; "one" = a column that is not added up: answered only when one day is asked
    daily: str = ""
    # (column name, value, "said" | "only" | "newest", table, column, dimension) of every versioned table that is read
    versions: tuple[tuple[str, str, str, str, str, str], ...] = ()

    @property
    def shown_filters(self) -> tuple[tuple[str, str], ...]:
        return tuple((d, shown(value, self.compare.get(d, "="))) for d, value in self.filters)

    @property
    def key(self) -> str:
        return json.dumps([self.operation, self.plan.column, self.shown_filters, self.groups, self.plan.per, self.plan.operation,
                           self.plan.things, self.plan.having,
                           self.plan.date_column, sorted(self.compare.items()), self.plan.parts],
                          ensure_ascii=False)

    @property
    def build_groups(self) -> tuple[str, ...]:
        """The extra group of the first step of two ("" when there is one step only)."""
        return (_PER_GROUP,) if self.per and not self.range_only else ()

    def folded(self) -> "Prepared":
        """The same count with letter case and outer blanks ignored (only to name the second number)."""
        return replace(self, text=False, automatic=False,
                       measures=tuple(replace(m, aggregate=mg.FOLDED) for m in self.measures))

    def second_step(self, built: mb.Built) -> mb.Built:
        """The first step (a figure for each thing of `per`) wrapped in the second: the average, smallest or largest of
        those figures, or how many things there are (whose figure fits the threshold)."""
        inner = built.decision.plan.copy()
        inner.set("order", None)
        inner.set("limit", None)
        *groups, _, value = built.decision.columns
        checks = [check.column for check in built.decision.checks]
        picked = [exp.column(name, quoted=True) for name in groups]
        if self.plan.things:  # a row without the thing's key is no thing; no row at all gives no figure, never a made 0
            counted: exp.Expression = exp.not_(exp.Is(this=exp.column(built.decision.columns[-2], quoted=True),
                                                      expression=exp.Null()))
            if self.threshold:
                kind = {"=": exp.EQ, "!=": exp.NEQ, "<": exp.LT, "<=": exp.LTE, ">": exp.GT, ">=": exp.GTE}[self.threshold[0]]
                counted = exp.and_(counted, kind(this=exp.column(value, quoted=True),
                                                 expression=exp.Literal.number(format(self.threshold[1], "f"))))
            figure: exp.Expression = exp.Sum(this=exp.Case(ifs=[exp.If(this=counted, true=exp.Literal.number(1))],
                                                           default=exp.Literal.number(0)))
        else:
            figure = _SECOND_STEPS[self.plan.operation](this=exp.column(value, quoted=True))
        outer = exp.select(*picked, figure.as_(value, quoted=True),
                           *(exp.Max(this=exp.column(name, quoted=True)).as_(name, quoted=True) for name in checks))
        outer = outer.from_(inner.subquery("_PER_ROWS"))
        if picked:
            outer = outer.group_by(*(p.copy() for p in picked))
        return replace(built, decision=replace(built.decision, plan=mg._quote_reserved(outer),  # noqa: SLF001
                                               columns=(*groups, value)))

    def extend(self, catalogue: Any) -> Any:
        """The engine's catalogue with this one figure in it (for this answer only, never stored)."""
        dimensions = (*catalogue.model.dimensions, *self.extra)
        if self.per:
            dimensions = (*dimensions, mg.Dimension(_PER_GROUP, *self.per))
        own = self.union or self.dated
        tables = tuple(own if own and t.name == own.name else t for t in catalogue.model.tables)
        model = replace(catalogue.model, tables=tables, measures=(*catalogue.model.measures, *self.measures), dimensions=dimensions)
        return replace(catalogue, metrics=(*catalogue.metrics, self.spec), model=model)


def _several_parents(catalogue: Any, table: str, groups: Sequence[str]) -> tuple[str, str, str] | None:
    """A grouping that would multiply the rows of `table`, through a pure link table: (link table, its column that points at
    `table`, its column that points at the group's table)."""
    world = mg._World(catalogue.model)  # noqa: SLF001
    goal = next((g for g in groups if g != table and world.route(table, g)[0] in ("down", "none", "unconfirmed")), None)
    if goal is None:
        return None
    plain = {e.table for e in catalogue.entries if e.kind == gm.COLUMN and e.role not in (gm.R_ID, gm.R_DATE)}
    found = []
    for name in sorted({k.child_table for k in catalogue.model.links} - plain):
        own = [k for k in catalogue.model.links if k.accepted and not k.private and k.child_table == name]
        ours = [k for k in own if k.parent_table == table]
        theirs = [k for k in own if k.parent_table == goal]
        if len(ours) == 1 and len(theirs) == 1:
            found.append((name, ours[0].child_column, theirs[0].child_column))
    return found[0] if len(found) == 1 else None


def _parent_date(catalogue: Any, table: mg.Table) -> mg.Table | None:
    """`table` dated by the one row each of its rows belongs to: exactly one declared or confirmed link to a parent with a
    date; none, or several different ones, give no date."""
    tables = {t.name: t for t in catalogue.model.tables}
    ways = [(k, tables[k.parent_table]) for k in catalogue.model.links
            if k.accepted and not k.found and not k.private and not k.orphans and k.child_table == table.name
            and k.parent_table != table.name and k.parent_table in tables and tables[k.parent_table].time_column
            and not tables[k.parent_table].date_via]
    if len(ways) != 1:
        return None
    link, parent = ways[0]
    return replace(table, time_column=mg.ROW_DATE, time_unit=parent.time_unit,
                   date_via=(link.child_column, parent.name, link.parent_column, parent.time_column))


def _several_dates(catalogue: Any, table: str) -> bool:
    found = next((t for t in catalogue.model.tables if t.name == table), None)
    dated = [e for e in catalogue.entries if e.table == table and e.kind == gm.COLUMN and e.role == gm.R_DATE]
    return found is not None and not found.time_column and len(dated) > 1


def entries_by_id(catalogue: Any) -> dict[str, gm.Entry]:
    return {e.id: e for e in catalogue.entries}


class Listing(list):
    """A listing that knows its catalogue: the sentence about a plan asks `prepare` what the calculation really reads."""
    def __init__(self, entries: Sequence[dict[str, Any]], catalogue: Any) -> None:
        super().__init__(entries)
        self.catalogue = catalogue


def date_read(catalogue: Any, prepared: "Prepared") -> tuple[str, str] | None:
    """(table, column) of the date this calculation reads; None when it reads no date."""
    if not getattr(prepared, "time_column", ""):
        return None
    table = prepared.measures[0].table
    used = prepared.dated or next((t for t in catalogue.model.tables if t.name == table), None)
    if used is not None and used.date_via:
        return used.date_via[1], used.date_via[3]
    return table, prepared.time_column


def listing(catalogue: Any, allowed: Any) -> list[dict[str, Any]]:
    """The catalogue as one person may see it. `allowed(table, column)`: that person's rights (column "" = the table)."""
    groups = {(d.table, d.column) for d in catalogue.model.dimensions}
    dates = {t.name: (t.date_via[0] if t.date_via else t.time_column or "") for t in catalogue.model.tables}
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
                    "group": e.numbered if e.kind == gm.TABLE else (e.table, e.column) in groups,
                    "date": dates.get(e.table, ""), **_form(e),
                    **({"parts": [gm.spoken(c) for c, _ in e.parts]} if e.kind == gm.PRODUCT else {})})
        if e.kind == gm.PRODUCT and len(e.parts) > 2:  # the discount it takes off: said on the button
            out[-1]["less"] = " ".join(gm.words_of(e.parts[2][0])).lower()
    return out


def _form(e: gm.Entry) -> dict[str, Any]:
    """The fields of the knowledge layer (LAYER-FORM.md) of one entry, as they are stored; a rejected name is not handed out."""
    return {"names": [list(n) for n in e.names if n[2] != _REJECTED], "origin": e.origin, "state": e.state,
            "evidence": e.evidence, "depends_on": list(e.depends_on), "fingerprint": e.fingerprint, "version": e.version,
            "ready": list(e.ready), "click": list(e.click), "needs_yes": list(e.needs_yes), "row": e.row, "shape": e.shape,
            "usual_date": e.date, "unit": e.unit, "over_things": e.over_things, "over_time": e.over_time, "basis": e.basis,
            "source": list(e.source),
            "verbs": list(e.verbs)}


def layer(catalogue: Any, allowed: Any, may_read: Any = None) -> list[dict[str, Any]]:
    """The whole layer as one person may see it: the entries of `listing`, then the links, figures and value names whose every
    column that person may see. The chat, the AI's list and pages read the layer here or through `listing`, nowhere else.
    `may_read(resource)`: that person's right on the PDF files; without it no document is handed out."""
    out = listing(catalogue, allowed)
    seen = {e["id"] for e in out}
    for e in catalogue.layer:
        if e.kind == gm.DOCUMENT:
            if may_read is not None and may_read(e.table):
                out.append({"id": e.id, "kind": e.kind, "name": e.name, "meaning": e.meaning, "role": e.role, **_form(e),
                            "pages": e.pages, "unread": list(e.unread), "state_of_reading": e.doc_state})
        elif all(need in seen for need in e.depends_on) and (e.kind != gm.FIGURE or allowed(e.table, e.column)):
            out.append({"id": e.id, "kind": e.kind, "table": e.table, "name": e.name, "meaning": e.meaning, "role": e.role,
                        **_form(e), "to": e.to, "count": e.count, "usual": e.usual, "formula": e.formula,
                        "per": [p for p in e.per if p in seen]})
    return out


def named_columns(catalogue: Any, plan: Plan) -> tuple[tuple[str, str], ...]:
    """(table, column) of every catalogue entry the plan names ("" = the table itself). A name that is not listed is refused."""
    catalogue = shapes.with_gaps(catalogue, plan)
    known = entries_by_id(catalogue)
    names = [plan.column, *(c for c, _ in plan.filters), *plan.groups, *([plan.date_column] if plan.date_column else [])]
    if plan.per and getattr(known.get(plan.per), "kind", "") == gm.COLUMN:  # things told apart by a column: it is read
        names.append(plan.per)
    out: list[tuple[str, str]] = []
    for name in names:
        entry = known.get(name)
        if entry is None:
            raise Refused(UNKNOWN, name=name)
        if entry.role == gm.R_PERSONAL and not any(ready for _, ready in entry.operations):
            raise Refused(PROTECTED)  # never the name of the column or of its table
        if entry.kind == gm.PRODUCT or shapes.is_gap(name):  # what it is made of
            out += [(entry.table, c) for c, _ in entry.parts]
        else:
            out.append((entry.table, entry.column))
    if plan.parts:  # the person needs the same right on every part
        base = known[plan.column].table
        out += [(part, c) for part in plan.parts for table, c in out if table == base]
    return tuple(dict.fromkeys(out))


def _one_version(known: Mapping[str, gm.Entry], plan: Plan,
                 columns: Sequence[tuple[str, str]]) -> tuple[Plan, tuple[tuple[str, str, str, str], ...]]:
    """A table that holds several versions of the same figures is never calculated over them: the question names one, or
    groups by the version, or the admin has said which one counts. Also returns (column name, value, how it was chosen,
    entry id) of every version used: it is said beside the figure."""
    entry = known[plan.column]
    tables = {table for table, _ in columns} | {entry.table}
    used: list[tuple[str, str, str, str]] = []
    for e in [e for e in known.values() if e.versions and e.table in tables and e.counts != gm.VERSIONS_ALL]:
        if e.id == entry.id and plan.operation in (gm.DIFFERENT, gm.OP_MIN, gm.OP_MAX):
            continue  # "which versions are there"
        stored = {name: value for name, value, _ in plan.typed}
        named = [stored.get(name, value) for name, value in plan.filters if name == e.id]
        if named and dict(plan.compare).get(e.id, "=") == "=":
            used.append((e.name, named[-1], "newest" if named[-1] == NEWEST_VALUE else "said", e.id))
            continue
        if e.id in plan.groups and plan.operation != gm.SHARE and not named:
            continue  # every version on its own line
        values = ", ".join(e.versions)
        if named or not e.counts:
            raise Refused(VERSION_UNSAID if not e.counts else VERSION_ASKED, name=e.name, values=values)
        if e.counts == gm.VERSION_ASK:
            raise Refused(VERSION_ASKED, name=e.name, values=values)
        newest = e.counts == gm.NEWEST
        value = NEWEST_VALUE if newest else e.counts[len(gm.ONLY):]
        plan = replace(plan, filters=(*plan.filters, (e.id, value)), typed=(*plan.typed, (e.id, value, _VERSION)))
        used.append((e.name, value, "newest" if newest else "only", e.id))
    return plan, tuple(used)


def one_version(catalogue: Any, plan: Plan) -> None:
    """Refuses a plan that would add up several versions of the same figures (before anything else is checked)."""
    catalogue = shapes.with_gaps(catalogue, plan)
    _one_version(entries_by_id(catalogue), plan, named_columns(catalogue, plan))


def prepare(catalogue: Any, plan: Plan, *, operation_words: str = "") -> Prepared:
    """Refuses what the catalogue does not allow, with the true reason. `operation_words`: how the operation is named."""
    catalogue = shapes.with_gaps(catalogue, plan)
    known = entries_by_id(catalogue)
    columns = named_columns(catalogue, plan)
    plan, versions = _one_version(known, plan, columns)
    if versions:
        columns = named_columns(catalogue, plan)
    entry = known[plan.column]
    ready = dict(entry.operations)
    said = operation_words or plan.operation

    def no(reason_id: str) -> Refused:
        return Refused(OPERATION, operation=said, name=entry.name, reason=reason_id)

    one = catalogue.topic.of(entry.table) if getattr(catalogue, "topic", None) is not None else None
    if one is not None and (why := one.unproven_state()):
        raise Refused(TOPIC, why=why)
    states = one is not None and one.state is not None and bool(one.state[1])  # a proven list of states
    if states and plan.operation == gm.OP_LAST and ready.get(gm.OP_LAST):  # read on one date by the answer: its plain total
        plan = replace(plan, operation=gm.OP_SUM)
        ready[gm.OP_SUM] = True
    elif states and plan.operation == gm.OP_SUM and ready.get(gm.OP_LAST):
        ready[gm.OP_SUM] = True
    daily = ""
    if (states and not plan.per and plan.operation in _SECOND_STEPS and plan.operation in ready and entry.kind != gm.TABLE
            and entry.role != gm.R_DATE):
        if not (ready.get(gm.OP_SUM) or ready.get(gm.OP_LAST)) or entry.role in _NEVER_SUM:
            daily = "one"
        elif plan.operation == gm.OP_AVG or not plan.groups:
            daily = "days"
        elif plan.top:  # "which item is highest": the things ranked by their state on the last day
            ready[gm.OP_SUM] = True
            plan = replace(plan, operation=gm.OP_SUM, low=plan.low or plan.operation == gm.OP_MIN)
        else:  # the highest day of every group: there is no one day to name
            raise Refused(TOPIC, why=str(ConfigService().engine_setting("topic_table", "texts")["state_every_group"]))
    if plan.operation == gm.OP_LAST and _several_dates(catalogue, entry.table):
        raise Refused(WHICH_DATE, name=entry.name)  # several dates, none chosen: "last" by which one is the admin's choice
    first = ""  # the first of two steps
    if plan.per:
        first = plan.operation if plan.things else gm.ROWS if entry.kind == gm.TABLE else gm.OP_SUM
    wanted = first or (gm.OP_SUM if plan.operation == gm.SHARE else plan.operation)
    if entry.per_row and entry.kind == gm.COLUMN:  # a result per row: never added up, no plain average over several rows
        asked = {plan.operation, first}
        if asked & {gm.OP_SUM, gm.SHARE, gm.OP_LAST} or (gm.OP_AVG in asked and not ready.get(gm.OP_AVG)):
            # NEXT (with the division of sums): with `entry.base` answer the average weighted by it, here
            raise no(PER_ROW_BASE if entry.base else PER_ROW)
    if entry.changed and entry.kind != gm.TABLE and not ready.get(wanted):  # run-layer L6: the true reason
        raise Refused(OPERATION, operation=said, name=entry.name, reason=CHANGED, date=entry.changed)

    if plan.per:  # a first step that adds up needs a column that may be added up
        if not ready.get(first):
            raise no(NEVER_SUM if first == gm.OP_SUM and entry.role in _NEVER_SUM else CONFIRM)
    elif plan.operation not in ready:
        adding = plan.operation in (gm.OP_SUM, gm.SHARE)  # an average may be refused for another reason
        raise no(NEVER_SUM if adding and entry.role in _NEVER_SUM else NOT_ALLOWED)
    operation = first or plan.operation
    if entry.role == gm.R_STOCK and operation == gm.OP_SUM and not plan.per and not states:
        if entry.holds == "daily" and ready.get(gm.OP_LAST):
            operation = gm.OP_LAST  # a state is never added over days: the newest one, named on the card
        elif entry.holds == "single" and (plan.period() or plan.time_split):
            raise no(NOT_ALLOWED)  # one row per thing holds no history
    if operation == gm.SHARE:
        operation = gm.ROWS if entry.kind == gm.TABLE else gm.OP_SUM
        if operation not in ready:
            raise no(NOT_ALLOWED)
    if not ready.get(operation):
        raise no(PERSONAL if entry.role == gm.R_PERSONAL else CONFIRM)

    dimensions = {(d.table, d.column): d.id for d in catalogue.model.dimensions}

    keys: list[mg.Dimension] = []
    numbered: list[tuple[int, str]] = []
    needed: list[tuple[str, str]] = []

    def numbered_group(place: int, other: gm.Entry) -> str:
        """A thing without a name column: grouped by the number that points at it."""
        into = [k for k in catalogue.model.links if k.accepted and not k.private and k.parent_table == other.table]
        # the key of the thing's own table: the planner finds the way there, or refuses when two ways could be meant
        column = into[0].parent_column if into else ""
        key = known.get(f"{other.table}.{column}")
        if key is None or other.table == entry.table:
            raise Refused(GROUP, name=other.name)
        keys.append(mg.Dimension(f"gm_key_{place}", other.table, column, key.column_type))
        numbered.append((place, other.one))
        needed.append((other.table, column))
        return keys[-1].id

    def dimension(name: str) -> str:
        other = known[name]
        found = dimensions.get((other.table, other.column)) if other.kind == gm.COLUMN else None
        if found is None and shapes.piece_of(name):
            if not any(k.id == name for k in keys):
                keys.append(mg.Dimension(name, other.table, other.column, other.column_type))
            return name
        if found is None:
            raise Refused(GROUP, name=other.name)
        return found

    dimension_of = {(d.table, d.column): d.id for d in catalogue.model.dimensions}
    said_by: dict[str, Any] = {}  # an id that is grouped by -> the name it is shown with
    unnamed = False
    for name in plan.groups:
        other = known[name]
        if other.numbered:
            unnamed = True
            continue
        shown_as = name_column(catalogue, known, other)
        if shown_as is not None and (shown_as.table, shown_as.column) in dimension_of and shown_as.id not in plan.groups:
            said_by[name] = shown_as
        elif other.role in (gm.R_ID, gm.R_LINK):
            unnamed = True
    groups = tuple(numbered_group(place, known[name]) if known[name].numbered
                   else dimension(said_by[name].id if name in said_by else name) for place, name in enumerate(plan.groups))
    keyed: list[int] = []
    open_keys: list[int] = []
    for name, shown_as in said_by.items():
        needed.append((shown_as.table, shown_as.column))
    split_tables: dict[str, list[str]] = {}
    for name in plan.groups:
        if known[name].kind == gm.COLUMN:
            split_tables.setdefault(known[name].table, []).append(known[name].column)
    topic_table = getattr(getattr(catalogue, "topic", None), "table", None)
    for name, shown_as in said_by.items():  # by the NAME and the number: two things with one name stay two
        own = known[name]
        if own.table == topic_table or own.table != shown_as.table:
            keys.append(mg.Dimension(f"gm_key_{len(groups)}", own.table, own.column, own.column_type))
            keyed.append(len(groups))
            open_keys.append(len(groups))
            groups = (*groups, keys[-1].id)
            needed.append((own.table, own.column))
    for table, mine in split_tables.items():  # by a thing's NAME = by its KEY: two "Maria Lopez" are two, never one sum
        key = _naming_key(catalogue, known, table) if _names_a_row(table, mine) else None
        whole = next((k for k in catalogue.model.composites if k.parent_table == table), None)
        several = [known.get(f"{table}.{p}") for _, p in whole.pairs()] if whole and _names_a_row(table, mine) else []
        if several and any(e is None for e in several):
            raise Refused(GROUP, name=known[plan.groups[0]].name)  # equal names could not be told apart
        for key in several or [key]:  # a key of several columns tells rows apart only as a whole
            if key is None or key.column in mine:
                continue
            keys.append(mg.Dimension(f"gm_key_{len(groups)}", table, key.column, key.column_type))
            keyed.append(len(groups))
            if key.role != gm.R_PERSONAL:
                open_keys.append(len(groups))
            groups = (*groups, keys[-1].id)
            needed.append((table, key.column))
    typed = {name: (raw, kind) for name, raw, kind in plan.typed}
    compare = dict(plan.compare)
    asked = dict(plan.filters)
    literal: dict[str, tuple[str, bool]] = {}
    compared: dict[str, str] = {}

    def condition(name: str) -> str:
        """THE place of a filter "column + comparison + value": the column's type says what may be compared, the link is the
        planner's (never one that repeats rows), the rights are checked with every column the plan names. "=" on a column
        that is a group is looked up among its stored values; a number or true/false column is compared as such."""
        op = compare.get(name, "=")
        other = known[name]
        found = dimensions.get((other.table, other.column)) if other.kind == gm.COLUMN else None
        if name not in typed and op == "=" and found is not None:
            return dimension(name)
        if other.kind != gm.COLUMN or other.role == gm.R_PERSONAL:
            raise Refused(GROUP, name=other.name)
        base = str(other.column_type).split("(")[0].strip().lower()
        value, is_number = asked[name].strip(), base not in _TEXT_TYPES
        if name in typed and typed[name][1] == _VERSION:
            value, is_number = typed[name][0], base in mg._NUMERIC_TYPES  # noqa: SLF001  (a day is compared as written)
        elif name in typed:
            value, kind = typed[name]
            if kind == _NUMBER and not is_number:
                raise Refused(BAD_FORM)
        elif other.role == gm.R_DATE:
            raise Refused(BAD_FORM)  # a date is a period (year, month), not a filter
        elif base in ("bool", "boolean", "bit") and value.casefold() in _TRUTHS and op in ("=", "!="):
            value = _TRUTHS[value.casefold()]
        elif base in mg._NUMERIC_TYPES:  # noqa: SLF001
            if not _STORED_NUMBER.fullmatch(value):
                raise Refused(VALUE, value=value, name=other.name)
        elif is_number or found is None and not shapes.piece_of(name) or op not in ("=", "!="):  # a text has no "more than"
            raise Refused(BAD_FORM)
        if found is None:
            taken = {d.id for d in catalogue.model.dimensions} | {m.id for m in catalogue.model.measures}
            found = other.column.casefold()
            if found in taken or any(found == k.id for k in keys):
                found = f"{other.table}_{other.column}".casefold()
            keys.append(mg.Dimension(found, other.table, other.column, other.column_type))
            if not shapes.is_gap(name):
                needed.append((other.table, other.column))
        if is_number:
            literal[found] = (value, True)
        elif name in typed or shapes.piece_of(name):
            literal[found] = (value, False)
        topic = getattr(catalogue, "topic", None)
        places = topic.scales.get((other.table, other.column), 0) if topic else 0
        if places and is_number:  # asked in the unit of the figure, stored as a whole number
            stored = Decimal(value).scaleb(places)
            if stored != stored.to_integral_value():
                raise Refused(VALUE, value=value, name=other.name)
            literal[found] = (str(int(stored)), True)
        if op != "=":
            compared[found] = op
        return found

    filters = tuple((condition(name), value) for name, value in plan.filters)
    versioned = {name: dimension_id for (name, _), (dimension_id, _) in zip(plan.filters, filters)}
    versions = tuple((name, value, how, known[e].table, known[e].column, versioned[e]) for name, value, how, e in versions)
    fact, over = entry.table, None
    if entry.kind == gm.TABLE and operation == gm.ROWS and plan.groups:
        over = _several_parents(catalogue, entry.table, [known[name].table for name in plan.groups])
        if over is not None:
            fact, operation = over[0], gm.DIFFERENT
    tables = {t.name: t for t in catalogue.model.tables}
    own = tables.get(fact)
    time_column = (own.time_column or "") if own is not None else ""
    dated = None
    selected = known.get(plan.date_column) if plan.date_column else None
    if plan.date_column and (selected is None or selected.role != gm.R_DATE or own is None):
        raise Refused(NO_DATE, name=entry.name)
    if selected is not None and selected.table == fact:
        if selected.column != time_column:  # the calculation and the check of the figures read THIS date
            dated = replace(own, time_column=selected.column, time_unit=own.time_unit or catalogue.model.time_units[0],
                            date_via=None)
            time_column = selected.column
    elif selected is not None:
        links = [link for link in catalogue.model.links if link.accepted and not link.private
                 and link.child_table == fact and link.parent_table == selected.table]
        if len(links) != 1:
            raise Refused(NO_DATE, name=entry.name)
        dated = replace(own, time_column=mg.ROW_DATE, time_unit=own.time_unit or catalogue.model.time_units[0],
                        date_via=(links[0].child_column, selected.table, links[0].parent_column, selected.column))
        time_column = mg.ROW_DATE
    if not time_column and (plan.period() or plan.time_split) and own is not None:
        dated = _parent_date(catalogue, own)
        if dated is not None:
            time_column = mg.ROW_DATE
    edge = entry.role == gm.R_DATE and operation in (gm.OP_MIN, gm.OP_MAX)
    if edge:  # the first or last day of a date column is read as the days with data of that column, never as a number
        if plan.groups:
            raise Refused(GROUP, name=known[plan.groups[0]].name)
        unit = catalogue.model.time_units[0]
        dated, time_column = replace(own, time_column=entry.column, time_unit=unit), entry.column
    if (plan.time_split or plan.days) and not time_column:
        raise Refused(NO_DATE, name=entry.name)

    types = {m.column: m.column_type for m in catalogue.model.measures if m.table == entry.table}
    scales = catalogue.topic.scales if getattr(catalogue, "topic", None) else {}
    if over is not None:
        columns = tuple(dict.fromkeys((*columns, (fact, over[1]), (fact, over[2]))))
    additivity = "additive" if operation in _ADDING or operation == gm.ROWS else "non_additive"
    if entry.kind == gm.PRODUCT:
        measures = tuple(gm.product_measures(entry, "additive"))
        inner = gm.product_formula([m.id for m in measures])
    elif over is not None:  # each thing once per group, counted on the rows of the link table
        measures = (mg.Measure(_PLAN_MEASURE, fact, over[1], additivity=additivity, column_type=known[f"{fact}.{over[1]}"].column_type,
                               generated=True),)
        inner = _PLAN_MEASURE
    else:
        if entry.kind == gm.TABLE:
            column, column_type = entry.parts[0]
        else:
            column, column_type = entry.column, entry.column_type or types.get(entry.column)
        if operation == gm.OP_LAST:
            additivity = mg._SEMI_PREFIX + mg._SEMI_LAST  # noqa: SLF001
        measures = (mg.Measure(_PLAN_MEASURE, entry.table, column, additivity=additivity, column_type=column_type, generated=True,
                               aggregate=mg.ROW_COUNT if operation == gm.ROWS else None),)
        inner = _PLAN_MEASURE
    scale, threshold = 0, ()
    if scales and operation not in (gm.ROWS, gm.DIFFERENT):  # decimals kept as whole numbers: the figure is scaled back
        each = [scales.get((m.table, m.column), 0) for m in measures]
        scale = sum(each)
        measures = tuple(replace(m, column_type=f"DECIMAL(18,{places})") if places else m for m, places in zip(measures, each))
    if plan.having:  # the number is said in the unit of the figure; the stored sums may be whole numbers
        threshold = (plan.having[0], Decimal(plan.having[1]).scaleb(scale))
    if plan.things:
        scale = 0  # a number of things has no unit of the column
    name, meaning, per = entry.name, entry.meaning, ()
    if any(e.kind == gm.PRODUCT and e.id.startswith(f"{entry.id}*") for e in catalogue.entries):
        name = get_message("PLAN-SAY-PIECE", column=entry.name)  # multiplied by a quantity: it is one piece's price
    thing = known.get(plan.per) if plan.per else None
    if thing is not None and thing.kind == gm.COLUMN:  # the statement's own key column: exactly that one is grouped by
        key = thing
        per = (thing.table, thing.column, thing.column_type)
        into = next((k for k in catalogue.model.links if k.accepted and not k.private
                     and (k.child_table, k.child_column) == (thing.table, thing.column)), None)
        parent = known.get(into.parent_table) if into else None
        said_thing = parent.one if parent is not None else thing.name
        name = get_message("CAT-THINGS-NAME", thing=said_thing, name=entry.name) if plan.things \
            else get_message("CAT-PER-NAME", operation=plan.operation, thing=said_thing, name=entry.name)
        meaning = f"{name}. {entry.meaning}"
        columns = tuple(dict.fromkeys((*columns, (thing.table, thing.column))))
    elif plan.per:
        table = known.get(plan.per)
        into = [k for k in catalogue.model.links if k.accepted and not k.private and k.parent_table == plan.per]
        if table is None or table.kind != gm.TABLE or plan.per == entry.table or not into:
            raise Refused(GROUP, name=plan.per)
        direct = next((k for k in into if k.child_table == entry.table), None)
        # the link's own column of this table; else the key of the asked table, reached the way the planner finds (or refuses)
        per = (entry.table, direct.child_column) if direct else (plan.per, into[0].parent_column)
        name = get_message("CAT-PER-NAME", operation=plan.operation, thing=table.one, name=entry.name)
        meaning = f"{name}. {entry.meaning}"
        key = known.get(f"{per[0]}.{per[1]}")
        if key is None:
            raise Refused(GROUP, name=plan.per)
        columns = tuple(dict.fromkeys((*columns, per)))
        per = (*per, key.column_type)
    if dated is not None and dated.date_via:
        via = dated.date_via
        parent = next(e for e in catalogue.entries if e.id == via[1]) if via[1] in known else None
        name = get_message("CAT-PARENT-DATE", name=name, thing=parent.one if parent else via[1])
        meaning = get_message("CAT-PARENT-DATE", name=meaning.rstrip("."), thing=parent.one if parent else via[1])
        columns = tuple(dict.fromkeys((*columns, (entry.table, via[0]), (via[1], via[2]), (via[1], via[3]))))
    if operation == gm.DIFFERENT and over is None and entry.role in (gm.R_ID, gm.R_LINK, gm.R_GROUP):  # "Customers"
        tables = [e.name for e in catalogue.entries if e.kind == gm.TABLE]
        service = ConfigService()
        forms = wording.words(service)
        asked = (*(c for c, _ in plan.filters), *plan.groups)
        others = [e.name for e in catalogue.entries
                  if e.kind == gm.COLUMN and e.id != entry.id and (e.table == entry.table or e.id in asked)]
        ends = service.engine_setting("generated_measures", "key_words")  # a name is no key: names may repeat
        pointed = wording.pointed(name, tables, others, ends, *forms)
        name = wording.many(wording.one(pointed, *forms), *forms) if pointed else name
    spec = mb.MetricSpec(_PLAN_ID, "", _FORMULA[operation].format(inner), None, (), "", name, definition=meaning,
                         built_by_app=True)
    if daily == "days":  # two steps as `per` takes them, the first one per day of the list
        date = one.state[0]
        per = (entry.table, date, known[f"{entry.table}.{date}"].column_type)
        columns = tuple(dict.fromkeys((*columns, per[:2])))
        spec = replace(spec, formula=_FORMULA[gm.OP_SUM].format(inner))
        measures = tuple(replace(m, additivity="additive") for m in measures)
        plan, operation = replace(plan, per=entry.table), gm.OP_SUM
    columns = tuple(dict.fromkeys((*columns, *needed)))
    world = mg._World(catalogue.model)  # noqa: SLF001
    shared = over is None and any(world.route(fact, t)[0] in ("down", "none") and world.bridge(fact, t) is not None
                                  for t in split_tables)  # one row may stand in several groups: never added to a total
    prepared = Prepared(plan, operation, name, spec, measures, groups, filters, columns, time_column, per=per,
                    numbered=tuple(numbered), literal=literal, compare=compared, extra=tuple(keys), keyed=tuple(keyed), open_keys=tuple(open_keys), overlap=over is not None or shared or (plan.things and bool(plan.split)), edge=operation if edge else "",
                    text=not plan.per and operation == gm.DIFFERENT and over is None and str(measures[0].column_type).split("(")[0].strip().lower()
                    in _TEXT_TYPES,
                    automatic=operation in entry.automatic, dated=dated, scale=scale, unnamed=unnamed, threshold=threshold, daily=daily,
                        versions=versions)
    return shapes.derived(catalogue, prepared)
