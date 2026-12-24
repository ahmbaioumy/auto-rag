"""Model-led loop: the read-only tools, named periods and result cells (LOOP-SPEC 1, 4, 5; PLAN-V3 a, f, i, l, m).

The model passes ids only (measure, dimension, member from the catalogue the principal may see, named periods); it never writes SQL.
Every tool runs on the SAME AnswerEngine object as the fixed path: the principal and the pinned generation come from the server
session (`ToolSession`), plans come from `metric_builder.build` with the principal's row rule, rights are checked by the policy gate,
freshness by the G5 handoff, and every result row goes through THE release (`AnswerEngine._release` = `release_result`). One audit
event per tool call (catalogue ids and outcome only: no values, no member text, no model thoughts).

Missing data is never 0: an empty or zero value is checked against the rows the principal may see for the period (no rows = no data,
or the access refusal under a row rule); rows in scope with an empty value = not defined (a zero denominator).
"""

from __future__ import annotations

import datetime as _dt
import json
import logging
import re
from dataclasses import dataclass, field
from decimal import Decimal
from numbers import Number
from typing import TYPE_CHECKING, Any, Callable, Mapping, Sequence

from sqlglot import expressions as exp

from autorag.engine import answer_verifier as av
from autorag.engine import formula_ast as fa
from autorag.engine import knowledge_resolve as kr
from autorag.engine import language
from autorag.engine import loop_setting_values
from autorag.engine import loop_string_values
from autorag.engine import metric_builder as mb
from autorag.engine import metric_guards as mg
from autorag.engine import policy_gate as pg
from autorag.engine import text_route as tr
from autorag.engine.config import get_message

if TYPE_CHECKING:  # pragma: no cover - typing only
    from autorag.engine.answer_engine import AnswerEngine
    from autorag.engine import refresh_contract as rc

# ---- protocol tokens (identifiers of the tool interface, not user text) -------------------------------------------------------
VALUE, NO_DATA, NOT_DEFINED, MASKED = "value", "no_data", "not_defined", "masked"
KIND_VALUE, KIND_DIFFERENCE = "value", "difference"
DAY, WEEK, MONTH, YEAR, RANGE, ALL = "day", "week", "month", "year", "range", "all"
SAME_PERIOD_BEFORE = "same_period_before"
_RANGE_SEP = ".."
_PREVIOUS_COMPARE = {"previous_day": DAY, "previous_month": MONTH, "previous_year": YEAR}
_ISO_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_ISO_MONTH = re.compile(r"(\d{4})-(\d{2})")
_ISO_YEAR = re.compile(r"\d{4}")
_TOOL_AUDIT = "loop_tool_call"
WHY_BAD_PERIOD = "bad_period"
WHY_COMPARE_NEEDS_PERIOD = "compare_needs_period"
WHY_PERIODS_OVERLAP = "periods_overlap"
WHY_PERIODS_DIFFER_IN_LENGTH = "periods_differ_in_length"
WHY_BAD_TREND = "bad_trend"
WHY_UNKNOWN_MEASURE = "unknown_measure"
WHY_UNKNOWN_DIMENSION = "unknown_dimension"
WHY_BAD_FILTERS = "bad_filters"
WHY_UNKNOWN_MEMBER = "unknown_member"
WHY_TWO_MEMBERS_ONE_DIMENSION = "two_members_one_dimension"
WHY_EMPTY_TEXT = "empty_text"
WHY_TOO_MANY_POINTS = "too_many_points"
WHY_BREAKDOWN_DIMENSION_IS_FILTERED = "breakdown_dimension_is_filtered"
WHY_DATA_CHANGED_WHILE_READING = "data_changed_while_reading"
WHY_CANNOT_PLAN = "cannot_plan"
WHY_QUERY_LIMIT = "query_limit"
_OK = "ok"
_SETTING_WEEK_START = "app.week_start"
_SETTING_TODAY = "app.today_override"
_SETTING_MAX_SHOWN = "retrieval.final_top_k"
_SETTING_SHARE = "retrieval.text_match_share"
MSG_TOOL = "MSG-LOOP-09"  # {why}
MSG_NO_DATA_WORD, MSG_NOT_DEFINED_WORD, MSG_ALL_WORD, MSG_CHANGE = "MSG-LOOP-10", "MSG-LOOP-11", "MSG-LOOP-12", "MSG-LOOP-13"
MSG_GAP, MSG_LENGTHS, MSG_COMPARED = "MSG-LOOP-17", "MSG-LOOP-18", "MSG-LOOP-19"


def _language_unit_spellings(unit: str) -> tuple[str, ...]:
    for canonical, spellings in language.load().time_units.items():
        if canonical == unit or canonical.startswith(unit) or unit in spellings:
            return tuple(spellings)
    return ()


def _named_periods() -> dict[str, tuple[str, int]]:
    strings = loop_string_values.load()
    return {
        str(strings["LOOP-PERIOD-TODAY"]).casefold(): (DAY, 0),
        str(strings["LOOP-PERIOD-YESTERDAY"]).casefold(): (DAY, 1),
        str(strings["LOOP-PERIOD-PREVIOUS-DAY"]).casefold(): (DAY, 1),
        str(strings["LOOP-PERIOD-THIS-WEEK"]).casefold(): (WEEK, 0),
        str(strings["LOOP-PERIOD-LAST-WEEK"]).casefold(): (WEEK, 1),
        str(strings["LOOP-PERIOD-THIS-MONTH"]).casefold(): (MONTH, 0),
        str(strings["LOOP-PERIOD-LAST-MONTH"]).casefold(): (MONTH, 1),
        str(strings["LOOP-PERIOD-THIS-YEAR"]).casefold(): (YEAR, 0),
        str(strings["LOOP-PERIOD-LAST-YEAR"]).casefold(): (YEAR, 1),
    }


def _planned_tables(plan: exp.Expression) -> dict[str, exp.Table]:
    """Every table of a plan under its model name (with its schema, when it has one)."""
    return {".".join(part for part in (t.catalog, t.db, t.name) if part): t for t in plan.find_all(exp.Table)}


class ToolError(Exception):
    """A tool call the model may correct: `why` is a protocol token (unknown_measure, overlap ...) or a catalogue id."""

    def __init__(self, why: str, text: str = "") -> None:
        super().__init__(why)
        self.why = why
        self.text = text or _message(MSG_TOOL, why=why)


class BudgetSpent(Exception):
    """The query limit of this question is reached (the loop ends with its honest limit answer)."""


def _message(message_id: str, **fields: str) -> str:
    try:
        return get_message(message_id, **fields)
    except Exception:  # an id the kit does not carry yet: the id and its fields, never a text written in code
        return " ".join([message_id, *(f"{k}={v}" for k, v in fields.items())])


# ---- periods (LOOP-SPEC 5, condition m) ------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Period:
    start: _dt.date | None  # None = all dates
    end: _dt.date | None  # half-open
    unit: str
    latest: bool = False
    latest_day: str = ""

    @property
    def span(self) -> tuple[str, str] | None:
        return (self.start.isoformat(), self.end.isoformat()) if self.start and self.end else None

    @property
    def bounds(self) -> tuple[_dt.date, _dt.date] | None:
        return (self.start, self.end) if self.start and self.end else None

    def days(self) -> int:
        return (self.end - self.start).days if self.start and self.end else 0

    def text(self) -> str:
        """The period as code writes it: one ISO day, or first and last day (never a relative word, condition m)."""
        if not (self.start and self.end):
            return _message(MSG_ALL_WORD)
        last = self.end - _dt.timedelta(days=1)
        return self.start.isoformat() if last == self.start else f"{self.start.isoformat()} - {last.isoformat()}"


def _month_start(day: _dt.date, back: int) -> _dt.date:
    months = len(language.load().months)
    index = day.year * months + (day.month - 1) - back
    return _dt.date(index // months, index % months + 1, 1)


def _unit_period(unit: str, anchor: _dt.date, back: int, week_start: int) -> Period:
    week = len(language.load().weekdays)
    if unit == DAY:
        start = anchor - _dt.timedelta(days=back)
        return Period(start, start + _dt.timedelta(days=1), DAY)
    if unit == WEEK:
        start = anchor - _dt.timedelta(days=(anchor.weekday() - week_start) % week) - _dt.timedelta(days=week * back)
        return Period(start, start + _dt.timedelta(days=week), WEEK)
    if unit == MONTH:
        start = _month_start(anchor, back)
        return Period(start, _month_start(start, -1), MONTH)
    start = _dt.date(anchor.year - back, 1, 1)
    return Period(start, _dt.date(start.year + 1, 1, 1), YEAR)


def resolve_period(raw: Any, today: _dt.date, week_start: int) -> Period:
    """A named or written period -> exact dates, by code (the model never computes a date)."""
    if not isinstance(raw, str) or not raw.strip():
        raise ToolError(WHY_BAD_PERIOD)
    text = raw.strip().casefold()
    try:
        if text == ALL:
            return Period(None, None, ALL)
        named_periods = _named_periods()
        normalized = text.replace("_", " ")
        if normalized in named_periods:
            unit, back = named_periods[normalized]
            return _unit_period(unit, today, back, week_start)
        if _RANGE_SEP in text:
            first, _, last = text.partition(_RANGE_SEP)
            if not (_ISO_DAY.fullmatch(first.strip()) and _ISO_DAY.fullmatch(last.strip())):
                raise ToolError(WHY_BAD_PERIOD)
            start, end = _dt.date.fromisoformat(first.strip()), _dt.date.fromisoformat(last.strip())
            if end < start:
                raise ToolError(WHY_BAD_PERIOD)
            return Period(start, end + _dt.timedelta(days=1), RANGE)
        if _ISO_DAY.fullmatch(text):
            day = _dt.date.fromisoformat(text)
            return Period(day, day + _dt.timedelta(days=1), DAY)
        month = _ISO_MONTH.fullmatch(text)
        if month:
            start = _dt.date(int(month.group(1)), int(month.group(2)), 1)
            return Period(start, _month_start(start, -1), MONTH)
        if _ISO_YEAR.fullmatch(text):
            start = _dt.date(int(text), 1, 1)
            return Period(start, _dt.date(start.year + 1, 1, 1), YEAR)
    except ValueError:
        raise ToolError(WHY_BAD_PERIOD) from None
    raise ToolError(WHY_BAD_PERIOD)


def resolve_compare(raw: Any, current: Period, today: _dt.date, week_start: int) -> tuple[Period, bool]:
    """The period compared with `current`: never overlapping; the same length, or both whole months / years (then a note, True)."""
    if current.bounds is None:
        raise ToolError(WHY_COMPARE_NEEDS_PERIOD)
    token = raw.strip().casefold() if isinstance(raw, str) else ""
    if token in _PREVIOUS_COMPARE:
        other = _unit_period(_PREVIOUS_COMPARE[token], current.start, 1, week_start)
    elif token == SAME_PERIOD_BEFORE:
        if current.unit in (DAY, WEEK, MONTH, YEAR):
            other = _unit_period(current.unit, current.start, 1, week_start)
        else:
            other = Period(current.start - _dt.timedelta(days=current.days()), current.start, RANGE)
    else:
        other = resolve_period(raw, today, week_start)
    if other.bounds is None:
        raise ToolError(WHY_COMPARE_NEEDS_PERIOD)
    if other.start < current.end and current.start < other.end:
        raise ToolError(WHY_PERIODS_OVERLAP)
    if other.days() != current.days():
        if not (other.unit == current.unit and current.unit in (MONTH, YEAR)):
            raise ToolError(WHY_PERIODS_DIFFER_IN_LENGTH)
        return other, True
    return other, False


def buckets(period: Period, unit: str, week_start: int) -> list[Period]:
    """The trend points of `period` by `unit` (each point cut to the period)."""
    if period.bounds is None or unit not in (DAY, WEEK, MONTH):
        raise ToolError(WHY_BAD_TREND)
    out: list[Period] = []
    point = _unit_period(unit, period.start, 0, week_start)
    while point.start < period.end:
        out.append(Period(max(point.start, period.start), min(point.end, period.end), unit))
        point = _unit_period(unit, point.end, 0, week_start)
    return out


# ---- result cells (LOOP-SPEC 1) --------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Cell:
    ref: str
    measure_id: str
    label: str
    unit: str
    filters: tuple[tuple[str, str], ...]
    period: Period
    state: str
    raw: Any = None
    kind: str = KIND_VALUE
    compare: Period | None = None
    group: str = ""  # breakdown or trend: the ref of the call ("r3"); highest / lowest only within one group
    newest: str = ""  # the newest day with data of the measure's table, ISO
    certificate: str = ""
    shown: str = ""  # a masked value as released
    tables: tuple[str, ...] = ()  # every table the reading plan of this cell touched

    def claim(self) -> av.ClaimRecord:
        """The cell as a claim of the existing verifier (second check, LOOP-SPEC 8)."""
        value = self.raw if self.state == VALUE else None
        return av.ClaimRecord(claim_id=self.ref, metric_id=self.measure_id, raw_value=value, unit=self.unit, label=self.label,
                              filters_hash=av.filters_hash(dict(self.filters)), period=self.period.span,
                              plan_certificate_id=self.certificate, filters=self.filters)

    def value_text(self, settings: av.VerifierSettings) -> str:
        if self.state == VALUE:
            return f"{av._shown(self.claim(), settings)}{av._unit_word(self.unit)}"  # noqa: SLF001 - THE display of a value
        if self.state == MASKED:
            return self.shown
        return _message(MSG_NOT_DEFINED_WORD if self.state == NOT_DEFINED else MSG_NO_DATA_WORD)

    def core(self, settings: av.VerifierSettings) -> str:
        """measure, for whom, period: value (unit). The part the second check verifies."""
        scope = ", ".join(value for _, value in self.filters) or _message(MSG_ALL_WORD)
        return f"{self.label}, {scope}, {self.period.text()}: {self.value_text(settings)}"

    def statement(self, settings: av.VerifierSettings) -> str:
        if self.compare is not None:
            return f"{self.core(settings)} ({_message(MSG_COMPARED, period=self.compare.text())})"
        return self.core(settings)

    def for_model(self, settings: av.VerifierSettings) -> dict[str, Any]:
        out: dict[str, Any] = {"ref": self.ref, "kind": self.kind, "state": self.state, "measure": self.measure_id,
                               "filters": dict(self.filters) or ALL, "period": self.period.text(),
                               "statement": self.statement(settings)}
        if self.compare is not None:
            out["compared_period"] = self.compare.text()
        if self.group:
            out["group"] = self.group
        if self.newest:
            out["newest_day_with_data"] = self.newest
        return out


def is_number(value: Any) -> bool:
    return isinstance(value, Number) and not isinstance(value, bool)


def as_decimal(value: Any) -> Decimal:
    return Decimal(str(value))


# ---- the server session of one question ------------------------------------------------------------------------------------

@dataclass
class ToolSession:
    """Everything a tool needs, set by the server: never read from the model."""
    engine: "AnswerEngine"
    principal_id: str
    handoff: "rc.AnswerHandoff"
    today: _dt.date
    week_start: int
    max_queries: int
    members: tuple[tuple[str, str], ...] = ()
    queries: int = 0
    calls: int = 0
    cells: dict[str, Cell] = field(default_factory=dict)
    resources: set[str] = field(default_factory=set)
    newest: dict[str, str] = field(default_factory=dict)  # table -> newest day with data (read once per question)
    searched: bool = False
    passages: dict[str, str] = field(default_factory=dict)  # passage id -> text the model saw
    documents: bool | None = None  # any permitted passage at all (None = not looked yet)
    notes: list[str] = field(default_factory=list)
    periods: list[Period] = field(default_factory=list)
    unknown_measure_error: str | None = None


def session_today(engine: "AnswerEngine") -> _dt.date:
    """`app.today_override` (trial mode on dummy data, shown on screen) or the engine clock."""
    override = engine._config.get(_SETTING_TODAY)  # noqa: SLF001
    if isinstance(override, _dt.date):
        return override
    if isinstance(override, str) and override.strip():
        return _dt.date.fromisoformat(override.strip())
    return engine._today()  # noqa: SLF001


def session_week_start(engine: "AnswerEngine") -> int:
    return language.load().weekdays.index(str(engine._config.get(_SETTING_WEEK_START)).casefold())  # noqa: SLF001


class Toolbox:
    """The fixed list of read-only tools. `run(name, args)` returns the JSON-ready result or raises ToolError / BudgetSpent."""

    def __init__(self, session: ToolSession) -> None:
        self.s = session
        self.e = session.engine
        self._settings = av.VerifierSettings.from_config(self.e._config)  # noqa: SLF001
        self.tools: dict[str, Callable[[Mapping[str, Any], str], dict[str, Any]]] = {
            "find": self.find, "query": self.query, "compare": self.compare, "trend": self.trend, "breakdown": self.breakdown,
            "explain": self.explain, "search_documents": self.search_documents,
        }

    # ---- entry ------------------------------------------------------------------------------------------------------------

    def run(self, name: str, args: Mapping[str, Any]) -> dict[str, Any]:
        self.s.calls += 1
        ref = f"r{self.s.calls}"
        before = self.s.queries
        status, count = _OK, 0
        try:
            with fa.one_context():
                result = self.tools[name](args, ref)
            self.s.unknown_measure_error = None
            count = len(result.get("cells", ()))
            return {"tool": name, "data": result}
        except ToolError as error:
            status = error.why
            if error.why == WHY_UNKNOWN_MEASURE:
                self.s.unknown_measure_error = error.text
            raise
        except BudgetSpent:
            status = WHY_QUERY_LIMIT
            raise
        finally:
            ids = {k: str(v) for k, v in args.items() if k in ("measure", "dimension", "unit") and isinstance(v, str)}
            self.e._write(_TOOL_AUDIT, {"principal": self.s.principal_id, "tool": name, "status": status,  # noqa: SLF001
                                        "cells": count, "queries": self.s.queries - before,
                                        "ids": {k: self.e._clean(v) for k, v in ids.items()}})  # noqa: SLF001

    # ---- catalogue checks (ids only) ----------------------------------------------------------------------------------

    @property
    def cat(self) -> Any:
        return self.e._catalogue  # noqa: SLF001 - the catalogue of the generation pinned for THIS question

    def _spec(self, args: Mapping[str, Any]) -> mb.MetricSpec:
        wanted = args.get("measure")
        spec = next((m for m in self.cat.metrics if m.metric_id == wanted), None)
        if spec is None or not self._visible(spec):
            raise ToolError(WHY_UNKNOWN_MEASURE)
        return spec

    def _visible(self, spec: mb.MetricSpec) -> bool:
        """The current column and row rights for one model-backed measure, independent of a plan."""
        if any(self.e._clean(name) != name for name in (spec.metric_id, spec.name, *spec.aliases) if name):  # noqa: SLF001
            return False
        try:
            required = mb.dependencies(spec, self.cat.model, source_id=self.cat.source_id, declared=self.cat.parameters)
        except Exception as error:
            logging.getLogger(__name__).warning("Loop visibility dependency check failed for %s: %s", spec.metric_id, error)
            return False
        if not required.resources or not self.e._gate.check(self.s.principal_id, required.resources).allowed:  # noqa: SLF001
            return False
        return not any(pg.lets_no_row(self._row_filter(table)) for table in required.tables)

    def _dimension(self, raw: Any) -> mg.Dimension:
        found = next((d for d in self.cat.model.dimensions if d.id == raw), None)
        resource = f"{self.cat.source_id}/{found.table.replace('.', '/')}/{found.column}" if found is not None else ""
        if found is None or self.e._clean(found.id) != found.id or not self.e._gate.check(  # noqa: SLF001
            self.s.principal_id, (resource,),
        ).allowed:
            raise ToolError(WHY_UNKNOWN_DIMENSION)
        if pg.lets_no_row(self._row_filter(found.table)):
            raise ToolError(WHY_UNKNOWN_DIMENSION)
        return found

    def _filters(self, raw: Any) -> tuple[mg.Filter, ...]:
        if raw in (None, ALL):
            return ()
        if not isinstance(raw, list):
            raise ToolError(WHY_BAD_FILTERS)
        out: dict[str, str] = {}
        for item in raw:
            if not isinstance(item, Mapping) or set(item) != {"dimension", "member"}:
                raise ToolError(WHY_BAD_FILTERS)
            dimension, member = item["dimension"], item["member"]
            self._dimension(dimension)
            if (dimension, member) not in self.s.members:
                raise ToolError(WHY_UNKNOWN_MEMBER)  # only members this principal may see (row rule applied, hidden never listed)
            if dimension in out and out[dimension] != member:
                raise ToolError(WHY_TWO_MEMBERS_ONE_DIMENSION)
            out[dimension] = member
        return tuple(mg.Filter(d, v) for d, v in out.items())

    def _period(self, raw: Any, spec: mb.MetricSpec | None = None,
                filters: tuple[mg.Filter, ...] = ()) -> Period:
        token = raw.strip().casefold() if isinstance(raw, str) else ""
        normalized = token.replace("_", " ")
        words = language.load()
        latest = {word.casefold() for word in words.latest_words}
        day_phrases = {f"{word} {unit}".casefold() for word in words.latest_words
                       for unit in _language_unit_spellings(DAY)}
        month_phrases = {f"{word} {unit}".casefold() for word in words.latest_words
                         for unit in _language_unit_spellings(MONTH)}
        strings = loop_string_values.load()
        day_phrases.add(str(strings["LOOP-PERIOD-LATEST"]).casefold())
        month_phrases.add(str(strings["LOOP-PERIOD-LATEST-MONTH"]).casefold())
        # a named period ("today" is also in the list of latest words) always stays the calendar period
        if spec is not None and normalized not in _named_periods() and normalized in latest | day_phrases | month_phrases:
            unit = MONTH if normalized in month_phrases else DAY
            period = self._latest_period(spec, filters, unit)
        else:
            period = resolve_period(raw, self.s.today, self.s.week_start)
        self.s.periods.append(period)
        return period

    def _latest_period(self, spec: mb.MetricSpec, filters: tuple[mg.Filter, ...], unit: str) -> Period:
        """Small adapter for the num-build latest-period seam; reuse the certified metric plan's joins and predicates."""
        if not self._visible(spec):
            raise ToolError(WHY_UNKNOWN_MEASURE)
        required = mb.dependencies(spec, self.cat.model, source_id=self.cat.source_id, declared=self.cat.parameters)
        if len(required.fact_tables) > 1:
            raise ToolError(WHY_BAD_PERIOD)
        try:
            built = mb.build(spec, self.cat.model, declared=self.cat.parameters, overrides={}, period=None,
                             filters=filters, source_id=self.cat.source_id, row_filter=self._row_filter)
        except Exception as error:
            if not self._visible(spec):
                raise ToolError(WHY_UNKNOWN_MEASURE) from error
            logging.getLogger(__name__).warning("Loop latest-period plan failed for %s: %s", spec.metric_id, error)
            raise ToolError(WHY_CANNOT_PLAN) from error
        if not built.decision.allowed or built.decision.plan is None:
            if not self._visible(spec):
                raise ToolError(WHY_UNKNOWN_MEASURE)
            logging.getLogger(__name__).warning("Loop latest-period refused for %s: %s", spec.metric_id,
                                                built.decision.reason or built.decision.message_id)
            raise ToolError(WHY_CANNOT_PLAN)
        if (not self._visible(spec) or
                not self.e._gate.check(self.s.principal_id, built.resources).allowed):  # noqa: SLF001
            raise ToolError(WHY_UNKNOWN_MEASURE)
        plan = built.decision.plan
        tables = {table.name: table for table in self.cat.model.tables}
        latest_days: list[_dt.date] = []
        plan_tables = _planned_tables(plan)
        for table_name in required.fact_tables:
            table = tables.get(table_name)
            source = plan_tables.get(table_name)
            if table is None or source is None or table.time_column is None:
                continue
            if source.find_ancestor(exp.Select) is not plan:
                continue
            select = plan.copy()
            column = exp.column(table.time_column, table=source.alias_or_name)
            select.set("expressions", [exp.alias_(exp.Max(this=column), mg.VALUE_COLUMN)])
            select = select.where(exp.LT(this=column.copy(), expression=mg._day(self.s.today + _dt.timedelta(days=1))))  # noqa: SLF001
            select.set("group", None)
            select.set("having", None)
            select.set("order", None)
            select.set("limit", None)
            self._spend()
            found = self._read(mg.Decision(True, plan=mg._quote_reserved(select), columns=(mg.VALUE_COLUMN,)))  # noqa: SLF001
            raw = found[0].get(mg.VALUE_COLUMN) if found else None
            text = str(raw)[:len(_dt.date.min.isoformat())] if raw is not None else ""
            if _ISO_DAY.fullmatch(text):
                latest_days.append(_dt.date.fromisoformat(text))
        if not latest_days:
            raise ToolError(WHY_BAD_PERIOD)
        latest_day = max(latest_days)
        period = _unit_period(unit, latest_day, 0, self.s.week_start)
        return Period(period.start, period.end, period.unit, latest=True, latest_day=latest_day.isoformat())

    # ---- reading ----------------------------------------------------------------------------------------------------------

    def _row_filter(self, table: str) -> exp.Expression | None:
        return self.e._gate.row_filter(self.s.principal_id, f"{self.cat.source_id}/{table.replace('.', '/')}")  # noqa: SLF001

    def _spend(self) -> None:
        if self.s.queries >= self.s.max_queries:
            raise BudgetSpent()
        self.s.queries += 1

    def _read(self, decision: mg.Decision) -> list[dict[str, Any]]:
        connector = self.e._connector  # noqa: SLF001
        self.e._egress.ensure_healthy()  # noqa: SLF001
        return self.e._release(connector.execute_query(decision.sql(connector.dialect)), decision)  # noqa: SLF001

    def _plan(self, spec: mb.MetricSpec, period: Period, filters: tuple[mg.Filter, ...],
              group_by: tuple[str, ...] = (), *, check_freshness: bool = True) -> mb.Built:
        if not self._visible(spec):
            raise ToolError(WHY_UNKNOWN_MEASURE)
        try:
            built = mb.build(spec, self.cat.model, declared=self.cat.parameters, overrides={}, period=period.bounds,
                             group_by=group_by, filters=filters, source_id=self.cat.source_id, row_filter=self._row_filter)
        except Exception as error:
            if not self._visible(spec):
                raise ToolError(WHY_UNKNOWN_MEASURE) from error
            logging.getLogger(__name__).warning("Loop metric plan failed for %s: %s", spec.metric_id, error)
            raise ToolError(WHY_CANNOT_PLAN) from error
        if not built.decision.allowed:
            if not self._visible(spec):
                raise ToolError(WHY_UNKNOWN_MEASURE)
            logging.getLogger(__name__).warning("Loop metric refused for %s: %s", spec.metric_id,
                                                built.decision.reason or built.decision.message_id)
            raise ToolError(WHY_CANNOT_PLAN)
        if not self._visible(spec) or (built.resources and not self.e._gate.check(self.s.principal_id, built.resources).allowed):  # noqa: SLF001
            raise ToolError(WHY_UNKNOWN_MEASURE)
        plan_tables = _planned_tables(built.decision.plan) if built.decision.plan else {}
        if any(pg.lets_no_row(self._row_filter(table)) for table in plan_tables):
            raise ToolError(WHY_UNKNOWN_MEASURE)
        if check_freshness:
            stale = self.e._stale(self.s.handoff)  # noqa: SLF001
            if stale is not None:
                raise ToolError(stale, _message(stale))
        return built

    def _run(self, spec: mb.MetricSpec, period: Period, filters: tuple[mg.Filter, ...],
             group_by: tuple[str, ...] = ()) -> tuple[list[dict[str, Any]], mb.Built]:
        built = self._plan(spec, period, filters, group_by)
        self._spend()
        rows = self._read(built.decision)
        self.s.resources.update(built.resources)
        return rows, built

    def _count(self, table: str, period: Period, filters: tuple[mg.Filter, ...]) -> int:
        """Rows this principal may see in `table` for the period (and the filters on that table's columns): a guard read of code."""
        decision = mb.visible_rows(self.cat.model, table, period=period.bounds, row_filter=self._row_filter(table))
        plan = decision.plan
        dims = {d.id: d for d in self.cat.model.dimensions}
        for item in filters:
            dim = dims.get(item.dimension)
            if dim is not None and dim.table == table:
                plan = plan.where(exp.EQ(this=exp.column(exp.to_identifier(dim.column)), expression=exp.Literal.string(item.value)))
        found = self._read(mg.Decision(True, plan=mg._quote_reserved(plan), columns=(mg.VALUE_COLUMN,)))  # noqa: SLF001
        value = found[0].get(mg.VALUE_COLUMN) if found else None
        return int(value) if is_number(value) else 0

    def _state(self, spec: mb.MetricSpec, built: mb.Built, value: Any, period: Period,
               filters: tuple[mg.Filter, ...]) -> tuple[str, Any, str]:
        """(state, raw, shown). Missing data is never 0 (condition a)."""
        if value is not None and not is_number(value):
            return MASKED, None, str(value)
        if value is not None and value != 0:
            return VALUE, value, ""
        for table in built.certificate.get("home_facts", ()):
            if self._count(table, period, ()) == 0:
                if not pg.lets_every_row(self._row_filter(table)):
                    raise ToolError(pg.MSG_DENIED, _message(pg.MSG_DENIED))  # never tell whether hidden rows exist
                return NO_DATA, None, ""
        if value == 0:
            return VALUE, value, ""  # rows cover the period: a count or sum of 0 is right
        in_scope = sum(self._count(table, period, filters) for table in built.certificate.get("home_facts", ()))
        return (NOT_DEFINED if in_scope else NO_DATA), None, ""

    def _newest(self, built: mb.Built) -> str:
        """The newest day with data of the measure's table(s) under the principal's row rule (condition m), read once per table."""
        days = []
        known = {t.name: t for t in self.cat.model.tables}
        for table in built.certificate.get("home_facts", ()):
            if table not in self.s.newest:
                column = known[table].time_column if table in known else None
                day = ""
                if column:
                    select = exp.select(exp.alias_(exp.Max(this=exp.column(exp.to_identifier(column))), mg.VALUE_COLUMN)).from_(
                        mg._table_node(table))  # noqa: SLF001
                    rows = self._row_filter(table)
                    if rows is not None:
                        select = select.where(rows.copy())
                    found = self._read(mg.Decision(True, plan=mg._quote_reserved(select), columns=(mg.VALUE_COLUMN,)))  # noqa: SLF001
                    raw = found[0].get(mg.VALUE_COLUMN) if found else None
                    day = str(raw)[: len(_dt.date.min.isoformat())] if raw is not None else ""
                    day = day if _ISO_DAY.fullmatch(day) else ""
                self.s.newest[table] = day
            if self.s.newest[table]:
                days.append(self.s.newest[table])
        return min(days) if days else ""

    def _cell(self, ref: str, spec: mb.MetricSpec, filters: tuple[mg.Filter, ...], period: Period, state: str, raw: Any,
              built: mb.Built, shown: str = "", group: str = "") -> Cell:
        index = sum(1 for key in self.s.cells if key.startswith(f"{ref}.")) + 1
        cell = Cell(ref=f"{ref}.{index}", measure_id=spec.metric_id, label=self.e._clean(spec.name or spec.metric_id),  # noqa: SLF001
                    unit=spec.unit, filters=tuple((f.dimension, f.value) for f in filters), period=period, state=state, raw=raw,
                    group=group, newest=period.latest_day or self._newest(built),
                    certificate=str(built.certificate.get("certificate_id", "")), shown=shown,
                    tables=tuple(_planned_tables(built.decision.plan)) if built.decision.plan else ())
        self.s.cells[cell.ref] = cell
        return cell

    def _value_cell(self, ref: str, spec: mb.MetricSpec, period: Period, filters: tuple[mg.Filter, ...], group: str = "") -> Cell:
        rows, built = self._run(spec, period, filters)
        value = rows[0].get(mg.VALUE_COLUMN) if rows else None
        state, raw, shown = self._state(spec, built, value, period, filters)
        return self._cell(ref, spec, filters, period, state, raw, built, shown, group)

    def _out(self, cells: Sequence[Cell], **extra: Any) -> dict[str, Any]:
        return {"cells": [c.for_model(self._settings) for c in cells], **extra}

    # ---- the tools --------------------------------------------------------------------------------------------------------

    def find(self, args: Mapping[str, Any], ref: str) -> dict[str, Any]:
        words = [w.casefold() for w in re.findall(r"\w+", str(args.get("text", ""))) if w]
        limit = int(self.e._config.get(_SETTING_MAX_SHOWN))  # noqa: SLF001
        plan_limit = loop_setting_values.get(self.e._service, "find_plan_limit")  # noqa: SLF001

        def hit(*names: str) -> bool:
            folded = " ".join(names).casefold()
            return not words or any(w in folded for w in words)

        visible_metrics = [metric for metric in self.cat.metrics if self._visible(metric)]
        visible_dimensions: list[mg.Dimension] = []
        for dimension in self.cat.model.dimensions:
            try:
                visible_dimensions.append(self._dimension(dimension.id))
            except ToolError:
                continue
        visible_dimension_ids = {dimension.id for dimension in visible_dimensions}
        measures: list[dict[str, Any]] = []
        def closeness(metric: mb.MetricSpec) -> int:
            folded = " ".join((metric.metric_id, metric.name, *metric.aliases)).casefold()
            return sum(w in folded for w in words)

        matching_metrics = sorted((metric for metric in visible_metrics if hit(metric.metric_id, metric.name, *metric.aliases)),
                                  key=closeness, reverse=True)[:plan_limit]
        for metric in matching_metrics:
            if not self._visible(metric):
                continue
            try:
                self._plan(metric, Period(self.s.today, self.s.today + _dt.timedelta(days=1), "day"), (),
                           check_freshness=False)
            except ToolError as error:
                if error.why == WHY_UNKNOWN_MEASURE:
                    continue
                measures.append({"id": metric.metric_id, "name": self.e._clean(metric.name), "unit": metric.unit,
                                 "can_calculate": False})  # noqa: SLF001
            else:
                measures.append({"id": metric.metric_id, "name": self.e._clean(metric.name), "unit": metric.unit,
                                 "can_calculate": True})  # noqa: SLF001
        dimensions = [{"id": d.id, "words": [self.e._clean(w) for w in self.cat.dimension_aliases.get(d.id, ())
                                                if self.e._clean(w) == w]}  # noqa: SLF001
                      for d in visible_dimensions if hit(d.id, *self.cat.dimension_aliases.get(d.id, ()))]
        members = [{"dimension": d, "member": v} for d, v in self.s.members
                   if d in visible_dimension_ids and self.e._clean(v) == v and hit(v)][:limit]  # noqa: SLF001
        return {"measures": measures, "dimensions": dimensions, "members": members,
                "all_measures": [m.metric_id for m in visible_metrics], "all_dimensions": sorted(visible_dimension_ids)}

    def query(self, args: Mapping[str, Any], ref: str) -> dict[str, Any]:
        spec, filters = self._spec(args), self._filters(args.get("filters"))
        period = self._period(args.get("period"), spec, filters)
        return self._out([self._value_cell(ref, spec, period, filters)])

    def compare(self, args: Mapping[str, Any], ref: str) -> dict[str, Any]:
        spec, filters = self._spec(args), self._filters(args.get("filters"))
        current = self._period(args.get("period"), spec, filters)
        other, note = resolve_compare(args.get("compare_to"), current, self.s.today, self.s.week_start)
        self.s.periods.append(other)
        now = self._value_cell(ref, spec, current, filters, group=ref)
        before = self._value_cell(ref, spec, other, filters, group=ref)
        both = now.state == VALUE and before.state == VALUE
        diff = Cell(ref=f"{ref}.{len([k for k in self.s.cells if k.startswith(f'{ref}.')]) + 1}", measure_id=spec.metric_id,
                    label=_message(MSG_CHANGE, measure=now.label), unit=spec.unit, filters=now.filters, period=current,
                    state=VALUE if both else NO_DATA, raw=(as_decimal(now.raw) - as_decimal(before.raw)) if both else None,
                    kind=KIND_DIFFERENCE, compare=other, group=ref, newest=now.newest, certificate=now.certificate, tables=now.tables)
        self.s.cells[diff.ref] = diff
        notes = [_message(MSG_LENGTHS)] if note else []
        self.s.notes += notes
        return self._out([now, before, diff], notes=notes)

    def trend(self, args: Mapping[str, Any], ref: str) -> dict[str, Any]:
        spec, filters = self._spec(args), self._filters(args.get("filters"))
        period = self._period(args.get("period"), spec, filters)
        points = buckets(period, str(args.get("unit", "")), self.s.week_start)
        if len(points) > self.s.max_queries - self.s.queries:
            raise ToolError(WHY_TOO_MANY_POINTS)
        return self._out([self._value_cell(ref, spec, point, filters, group=ref) for point in points])

    def breakdown(self, args: Mapping[str, Any], ref: str) -> dict[str, Any]:
        spec, filters = self._spec(args), self._filters(args.get("filters"))
        dimension = self._dimension(args.get("dimension"))
        if any(f.dimension == dimension.id for f in filters):
            raise ToolError(WHY_BREAKDOWN_DIMENSION_IS_FILTERED)
        period = self._period(args.get("period"), spec, filters)
        total_rows, total_built = self._run(spec, period, filters)
        parts, built = self._run(spec, period, filters, group_by=(dimension.id,))
        again, _ = self._run(spec, period, filters)  # condition i: the total read again after the parts
        if _value(total_rows) != _value(again):
            total_rows = again
            parts, built = self._run(spec, period, filters, group_by=(dimension.id,))
            again, _ = self._run(spec, period, filters)
            if _value(total_rows) != _value(again):
                raise ToolError(WHY_DATA_CHANGED_WHILE_READING)
        cells: list[Cell] = []
        seen: set[str] = set()
        for row in parts:
            member = row.get(dimension.id)
            if member is None:
                continue  # an unassigned group is a gap: named by the total check below, never a member
            member_filters = (*filters, mg.Filter(dimension.id, str(member)))
            value = row.get(mg.VALUE_COLUMN)
            if value is not None and not is_number(value):
                cells.append(self._cell(ref, spec, member_filters, period, MASKED, None, built, str(value), group=ref))
            elif value is None:
                cells.append(self._cell(ref, spec, member_filters, period, NO_DATA, None, built, group=ref))
            else:
                cells.append(self._cell(ref, spec, member_filters, period, VALUE, value, built, group=ref))
            seen.add(str(member))
        for dim_id, member in self.s.members:  # a visible member without rows is NO DATA, never 0 (condition a)
            if dim_id == dimension.id and member not in seen:
                cells.append(self._cell(ref, spec, (*filters, mg.Filter(dimension.id, member)), period, NO_DATA, None, built, group=ref))
        total_value = _value(total_rows)
        state, raw, shown = self._state(spec, total_built, total_value, period, filters)
        total = self._cell(ref, spec, filters, period, state, raw, total_built, shown)
        notes = []
        if _additive(total_built) and state == VALUE and all(c.state in (VALUE, NO_DATA) for c in cells):
            summed = sum((as_decimal(c.raw) for c in cells if c.state == VALUE), Decimal(0))
            if abs(summed - as_decimal(raw)) > self._settings.decimal_abs_tol:
                notes.append(_message(MSG_GAP, measure=total.label))
        self.s.notes += notes
        return self._out([*cells, total], total=total.ref, notes=notes)

    def explain(self, args: Mapping[str, Any], ref: str) -> dict[str, Any]:
        spec = self._spec(args)
        clean = self.e._clean  # noqa: SLF001
        return {"measure": spec.metric_id, "name": clean(spec.name), "unit": spec.unit, "words": [clean(a) for a in spec.aliases],
                "formula": clean(spec.formula), "condition": clean(spec.where or "")}

    def _documents(self) -> list[tr.Passage]:
        engine = self.e
        with engine._store.reader_for(self.s.handoff.pin.generation) as reader:  # noqa: SLF001
            items = reader.read_items()
        passages, kept = engine._permitted_passages(items, self.s.principal_id, _Calls())  # noqa: SLF001
        winners: set[str] = set()
        store = _Items(kept)
        for item in kept:  # only the current, resolved passage of a subject (the same rule as the fixed path)
            out = kr.resolve(item.subject, dict(item.scope), self.s.today, store, engine._resolve)  # noqa: SLF001
            if out.status == kr.STATUS_RESOLVED:
                winners.update(out.winner_ids)
        current = [p for p in passages if p.passage_id in winners]
        self.s.documents = bool(current)
        return current

    def has_documents(self) -> bool:
        if self.s.documents is None:
            self._documents()
        return bool(self.s.documents)

    def search_documents(self, args: Mapping[str, Any], ref: str) -> dict[str, Any]:
        text = str(args.get("text", ""))
        if not text.strip():
            raise ToolError(WHY_EMPTY_TEXT)
        engine = self.e
        found = tr.search(text, self._documents(), engine._gate, self.s.principal_id, ignore_words=engine._search_ignore(),  # noqa: SLF001
                          limit=int(engine._config.get(_SETTING_MAX_SHOWN)), hidden_names=self.cat.hidden_names,  # noqa: SLF001
                          share=float(engine._config.get(_SETTING_SHARE)))  # noqa: SLF001
        self.s.searched = True
        for passage in found:
            self.s.passages[passage.passage_id] = passage.text
            self.s.resources.add(passage.resource)
        return {"passages": [{"id": p.passage_id, "text": p.text} for p in found]}


def _value(rows: Sequence[Mapping[str, Any]]) -> Any:
    return rows[0].get(mg.VALUE_COLUMN) if rows else None


def _additive(built: mb.Built) -> bool:
    """Parts add up to the total only for plain sums and counts without a division (condition a)."""
    aggregations = list(built.certificate.get("expected_aggregations", ()))
    return bool(aggregations) and not built.certificate.get("divisions") and all(
        a.split(":", 1)[0] in ("SUM", "COUNT") for a in aggregations)


class _Calls:
    """The fixed path's per-answer record, as `_permitted_passages` expects it (only `left_out` is written)."""
    left_out = 0


class _Items:
    def __init__(self, items: Sequence[Any]) -> None:
        self._items = list(items)

    def read_items(self) -> list[Any]:
        return list(self._items)


def dumps(payload: Any) -> str:
    """Tool results for the model: JSON, ASCII only, so text from the database is a quoted string (data), never markup."""
    return json.dumps(payload, ensure_ascii=True, default=str, sort_keys=True)
