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
import time
from dataclasses import dataclass, field, replace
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
WHY_FUTURE_PERIOD = "future_period"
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


class DeadlineSpent(Exception):
    """The absolute question deadline ended before a protected read completed."""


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

    def phrase(self) -> str:
        """Readable period phrase for renderer-authored sentences."""
        if not (self.start and self.end):
            return str(loop_string_values.load()["LOOP-PERIOD-ALL-TIME"])
        months = language.load().months
        last = self.end - _dt.timedelta(days=1)

        def day(value: _dt.date) -> str:
            return f"{value.day} {months[value.month - 1].title()} {value.year}"

        if self.unit == MONTH and self.start.day == 1 and self.end == _month_start(self.start, -1):
            return f"in {months[self.start.month - 1].title()} {self.start.year}"
        if last == self.start:
            return f"on {day(self.start)}"
        if self.start.year == last.year and self.start.month == last.month:
            return f"from {self.start.day} to {last.day} {months[last.month - 1].title()} {last.year}"
        return f"from {day(self.start)} to {day(last)}"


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


def counts_things(unit: str) -> bool:
    """A unit that counts things ("contacts"), by the same rule as the verifier: whole figures carry no decimals."""
    return unit.casefold().removesuffix("s") in language.load().count_nouns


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
            shown = av._shown(self.claim(), settings)  # noqa: SLF001 - THE display of a value
            if counts_things(self.unit) and self.raw is not None and as_decimal(self.raw) == as_decimal(self.raw).to_integral_value():
                shown = str(int(as_decimal(self.raw)))
            return f"{shown}{av._unit_word(self.unit)}"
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
    public_measures: dict[str, str] = field(default_factory=dict)
    public_dimensions: dict[str, str] = field(default_factory=dict)
    queries: int = 0
    calls: int = 0
    cells: dict[str, Cell] = field(default_factory=dict)
    resources: set[str] = field(default_factory=set)
    newest: dict[str, str] = field(default_factory=dict)  # measure and filters -> newest defined day (read once per question)
    searched: bool = False
    passages: dict[str, str] = field(default_factory=dict)  # passage id -> text the model saw
    passage_titles: dict[str, str] = field(default_factory=dict)
    documents: bool | None = None  # any permitted passage at all (None = not looked yet)
    notes: list[str] = field(default_factory=list)
    periods: list[Period] = field(default_factory=list)
    result_kinds: dict[str, str] = field(default_factory=dict)
    result_complete: dict[str, bool] = field(default_factory=dict)
    result_groups: dict[str, tuple[str, ...]] = field(default_factory=dict)
    result_group_totals: dict[str, int | None] = field(default_factory=dict)
    result_notes: dict[str, tuple[tuple[str, ...], str]] = field(default_factory=dict)
    restricted_names: tuple[str, ...] = ()
    deadline: float | None = None
    question: str = ""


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
        if self.e._gate.epoch() != self.s.handoff.authorization.acl_version:  # noqa: SLF001
            raise ToolError(pg.MSG_CHANGED, _message(pg.MSG_CHANGED))
        stale = self.e._stale(self.s.handoff)  # noqa: SLF001
        if stale is not None:
            raise ToolError(stale, _message(stale))
        self.s.calls += 1
        ref = f"r{self.s.calls}"
        before = self.s.queries
        status, count = _OK, 0
        try:
            with fa.one_context():
                result = self.tools[name](args, ref)
            count = len(result.get("cells", ()))
            return {"tool": name, "data": result}
        except ToolError as error:
            status = error.why
            raise
        except BudgetSpent:
            status = WHY_QUERY_LIMIT
            raise
        finally:
            ids = {k: str(v) for k, v in args.items() if k in ("measure", "dimension", "unit") and isinstance(v, str)}
            self.e._write(_TOOL_AUDIT, {"principal": self.s.principal_id, "tool": name, "status": status,  # noqa: SLF001
                                        "cells": count, "queries": self.s.queries - before,
                                        "ids": {k: self.public_id(k, v) for k, v in ids.items()
                                                if self._audit_id_visible(k, v)}})  # noqa: SLF001

    def public_id(self, kind: str, value: str) -> str:
        mapping = self.s.public_measures if kind == "measure" else self.s.public_dimensions
        reverse = {actual: public for public, actual in mapping.items()}
        if value in reverse:
            return reverse[value]
        clean = self.e._clean(value)  # noqa: SLF001
        if not any(name.casefold() in clean.casefold() for name in self.s.restricted_names if name):
            return clean
        public = f"visible-{kind}-{len(mapping)}"
        mapping[public] = value
        return public

    def _audit_id_visible(self, key: str, value: str) -> bool:
        if key == "measure":
            value = self.s.public_measures.get(value, value)
            metric = next((item for item in self.cat.metrics if item.metric_id == value), None)
            return metric is not None and self._visible(metric)
        if key == "dimension":
            value = self.s.public_dimensions.get(value, value)
            try:
                self._dimension(value)
            except ToolError:
                return False
        return True

    # ---- catalogue checks (ids only) ----------------------------------------------------------------------------------

    @property
    def cat(self) -> Any:
        return self.e._catalogue  # noqa: SLF001 - the catalogue of the generation pinned for THIS question

    def _spec(self, args: Mapping[str, Any]) -> mb.MetricSpec:
        wanted = args.get("measure")
        if isinstance(wanted, str):
            wanted = self.s.public_measures.get(wanted, wanted)
        spec = next((m for m in self.cat.metrics if m.metric_id == wanted), None)
        if spec is None or not self._visible(spec):
            raise ToolError(WHY_UNKNOWN_MEASURE)
        return spec

    def _visible(self, spec: mb.MetricSpec) -> bool:
        """The current column and row rights for one model-backed measure, independent of a plan."""
        if any(self.e._clean(name) != name for name in (spec.metric_id, spec.name, *spec.aliases) if name):  # noqa: SLF001
            return False
        try:
            required = mb.plan_resources(spec, self.cat.model, source_id=self.cat.source_id, declared=self.cat.parameters)
        except Exception as error:
            logging.getLogger(__name__).warning("Loop visibility dependency check failed for %s: %s", spec.metric_id, error)
            return False
        if not required.resources or not self.e._gate.check(self.s.principal_id, required.resources).allowed:  # noqa: SLF001
            return False
        return not any(pg.lets_no_row(self._row_filter(table)) for table in required.tables)

    def _dimension(self, raw: Any) -> mg.Dimension:
        if isinstance(raw, str):
            raw = self.s.public_dimensions.get(raw, raw)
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
        question_periods = tuple(_named_periods()) + tuple(words.latest_words) + tuple(words.relative_words) + \
            tuple(unit for values in words.time_units.values() for unit in values)
        question_has_period = bool(language.phrase_spans(self.s.question, question_periods) or
                                   language.rest_of(self.s.question, words=(), signs=()).numbers)
        asks_latest = language.load().asks_for_latest(self.s.question)
        use_latest = spec is not None and (not token or asks_latest or
                                           (bool(self.s.question) and not question_has_period  # the model said "today", the
                                            and _named_periods().get(normalized) == (DAY, 0)))  # user named no period
        use_latest = use_latest or (spec is not None and normalized not in _named_periods()
                                    and normalized in latest | day_phrases | month_phrases)
        if use_latest:
            unit = MONTH if normalized in month_phrases else DAY
            period = self._latest_period(spec, filters, unit)
        else:
            try:
                period = resolve_period(raw, self.s.today, self.s.week_start)
            except ToolError as error:
                if self._future_expression(normalized):
                    raise ToolError(WHY_FUTURE_PERIOD) from error
                raise
        if period.start is not None and period.start > self.s.today:
            raise ToolError(WHY_FUTURE_PERIOD)
        self.s.periods.append(period)
        return period

    @staticmethod
    def _future_expression(raw: str, known_names: Sequence[str] = ()) -> bool:
        strings = loop_string_values.load()
        words = language.load()
        text = language.mask_phrases(raw, known_names)
        units = {unit for spellings in words.time_units.values() for unit in spellings}
        units |= {form for unit in words.relative_units for form in (unit, f"{unit}s")}  # month, quarter, year
        ahead = re.compile(rf"\b{re.escape(str(strings['LOOP-FUTURE-PREFIX']))}\s+(?:\d+\s+)?(?:{words.alternatives(units)})\b",
                           re.IGNORECASE)
        return bool(ahead.search(text) or language.phrase_spans(text, (str(strings["LOOP-FUTURE-DAY"]),)))

    def _latest_period(self, spec: mb.MetricSpec, filters: tuple[mg.Filter, ...], unit: str) -> Period:
        """Small adapter for the num-build latest-period seam; reuse the certified metric plan's joins and predicates."""
        if not self._visible(spec):
            raise ToolError(WHY_UNKNOWN_MEASURE)
        required = mb.plan_resources(spec, self.cat.model, source_id=self.cat.source_id, declared=self.cat.parameters)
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
            select.set("expressions", [exp.alias_(column.copy(), "loop_day"), *select.expressions])
            select = select.where(exp.LT(this=column.copy(), expression=mg._day(self.s.today + _dt.timedelta(days=1))))  # noqa: SLF001
            select.set("having", None)
            select.set("group", exp.Group(expressions=[column.copy()]))
            select.set("order", exp.Order(expressions=[exp.Ordered(this=column.copy(), desc=True)]))
            select.set("limit", None)
            self._spend()
            found = self._read(mg.Decision(True, plan=mg._quote_reserved(select),
                                           columns=("loop_day", mg.VALUE_COLUMN)), built.resources)  # noqa: SLF001
            raw = next((row.get("loop_day") for row in found if row.get(mg.VALUE_COLUMN) is not None), None)
            text = str(raw)[:len(_dt.date.min.isoformat())] if raw is not None else ""
            if _ISO_DAY.fullmatch(text):
                latest_day = _dt.date.fromisoformat(text)
                period = _unit_period(unit, latest_day, 0, self.s.week_start)
                return Period(period.start, period.end, period.unit, latest=True, latest_day=latest_day.isoformat())
        raise ToolError(WHY_BAD_PERIOD)

    # ---- reading ----------------------------------------------------------------------------------------------------------

    def _row_filter(self, table: str) -> exp.Expression | None:
        return self.e._gate.row_filter(self.s.principal_id, f"{self.cat.source_id}/{table.replace('.', '/')}")  # noqa: SLF001

    def _spend(self) -> None:
        if self.s.queries >= self.s.max_queries:
            raise BudgetSpent()
        self.s.queries += 1

    def _read(self, decision: mg.Decision, resources: Sequence[str] = ()) -> list[dict[str, Any]]:
        connector = self.e._connector  # noqa: SLF001
        if self.e._gate.epoch() != self.s.handoff.authorization.acl_version:  # noqa: SLF001
            raise ToolError(pg.MSG_CHANGED, _message(pg.MSG_CHANGED))
        stale = self.e._stale(self.s.handoff)  # noqa: SLF001
        if stale is not None:
            raise ToolError(stale, _message(stale))
        checked_resources = tuple(resources) or tuple(
            f"{self.cat.source_id}/{table.replace('.', '/')}" for table in _planned_tables(decision.plan))
        if checked_resources and not self.e._gate.check(self.s.principal_id, checked_resources).allowed:  # noqa: SLF001
            raise ToolError(WHY_UNKNOWN_MEASURE)
        if self.s.deadline is not None and time.monotonic() >= self.s.deadline:
            raise DeadlineSpent()
        self.e._egress.ensure_healthy()  # noqa: SLF001
        try:
            rows = connector.execute_query(decision.sql(connector.dialect), deadline=self.s.deadline)
        except Exception as error:
            if self.s.deadline is not None and time.monotonic() >= self.s.deadline:
                raise DeadlineSpent() from error
            raise
        return self.e._release(rows, decision)  # noqa: SLF001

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
        rows = self._read(built.decision, built.resources)
        row_cap = int(self.e._config.get("sources.max_rows_per_query"))  # noqa: SLF001
        built = replace(built, result_capped=len(rows) >= row_cap)
        self.s.resources.update(built.resources)
        return rows, built

    def _count(self, table: str, period: Period, filters: tuple[mg.Filter, ...]) -> int:
        """Rows this principal may see in `table` for the period (and the filters on that table's columns): a guard read of code."""
        decision = mb.visible_rows(self.cat.model, table, period=period.bounds, row_filter=self._row_filter(table))
        plan = decision.plan
        dims = {d.id: d for d in self.cat.model.dimensions}
        resources = [f"{self.cat.source_id}/{table.replace('.', '/')}"]
        table_spec = next(item for item in self.cat.model.tables if item.name == table)
        if table_spec.time_column:
            resources.append(f"{self.cat.source_id}/{table.replace('.', '/')}/{table_spec.time_column}")
        for item in filters:
            dim = dims.get(item.dimension)
            if dim is not None and dim.table == table:
                plan = plan.where(exp.EQ(this=exp.column(exp.to_identifier(dim.column)), expression=exp.Literal.string(item.value)))
                resources.append(f"{self.cat.source_id}/{table.replace('.', '/')}/{dim.column}")
        self._spend()
        found = self._read(mg.Decision(True, plan=mg._quote_reserved(plan), columns=(mg.VALUE_COLUMN,)), resources)  # noqa: SLF001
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
            facts = built.certificate.get("home_facts", ())
            if filters and facts and not sum(self._count(table, period, filters) for table in facts):
                return NO_DATA, None, ""  # a group without a row is no data, also when other groups have rows
            return VALUE, value, ""  # rows cover the period and the group: a count or sum of 0 is right
        in_scope = sum(self._count(table, period, filters) for table in built.certificate.get("home_facts", ()))
        return (NOT_DEFINED if in_scope else NO_DATA), None, ""

    def members_without_data(self, cell: Cell) -> list[tuple[str, list[str], list[str]]]:
        """Per group dimension the cell is not filtered by: (dimension, members without data, members not defined) in the
        cell's period. Only member names this user may see; nothing when row rules limit the rows (a hidden row is not "none")."""
        spec = next((m for m in self.cat.metrics if m.metric_id == cell.measure_id), None)
        if spec is None or any(not pg.lets_every_row(self._row_filter(table)) for table in cell.tables):
            return []
        filters = tuple(mg.Filter(dimension, member) for dimension, member in cell.filters)
        filtered = {dimension for dimension, _ in cell.filters}
        found: list[tuple[str, list[str], list[str]]] = []
        for dimension in self.cat.model.dimensions:
            members = [member for key, member in self.s.members
                       if key == dimension.id and self.e._clean(member) == member]  # noqa: SLF001
            if not members or dimension.id in filtered:
                continue
            try:
                self._dimension(dimension.id)
            except ToolError:
                continue
            parts, built = self._run(spec, cell.period, filters, group_by=(dimension.id,))
            if built.result_capped or built.row_limited:
                continue
            values = {str(row[dimension.id]): row.get(mg.VALUE_COLUMN) for row in parts if row.get(dimension.id) is not None}
            empty: list[str] = []
            undefined: list[str] = []
            for member in members:
                if values.get(member) is not None:
                    continue  # a value, also 0, is not missing
                state = self._state(spec, built, None, cell.period, (*filters, mg.Filter(dimension.id, member)))[0]
                (undefined if state == NOT_DEFINED else empty).append(member)
            if empty or undefined:
                found.append((dimension.id, empty, undefined))
        return found

    def _newest(self, spec: mb.MetricSpec, filters: tuple[mg.Filter, ...]) -> str:
        """The newest day whose measure value is defined under these filters and rights."""
        key = json.dumps([spec.metric_id, [(item.dimension, item.value) for item in filters]], ensure_ascii=False)
        if key not in self.s.newest:
            try:
                self.s.newest[key] = self._latest_period(spec, filters, DAY).latest_day
            except (BudgetSpent, DeadlineSpent):
                self.s.newest[key] = ""
            except ToolError as error:
                if error.why != WHY_BAD_PERIOD:
                    raise
                self.s.newest[key] = ""
        return self.s.newest[key]

    def _cell(self, ref: str, spec: mb.MetricSpec, filters: tuple[mg.Filter, ...], period: Period, state: str, raw: Any,
              built: mb.Built, shown: str = "", group: str = "") -> Cell:
        index = sum(1 for key in self.s.cells if key.startswith(f"{ref}.")) + 1
        cell = Cell(ref=f"{ref}.{index}", measure_id=spec.metric_id, label=self.e._clean(spec.name or spec.metric_id),  # noqa: SLF001
                    unit=spec.unit, filters=tuple((f.dimension, f.value) for f in filters), period=period, state=state, raw=raw,
                    group=group, newest=period.latest_day or (self._newest(spec, filters) if not group else ""),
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
                measures.append({"id": self.public_id("measure", metric.metric_id), "name": self.e._clean(metric.name), "unit": metric.unit,
                                 "can_calculate": False})  # noqa: SLF001
            else:
                measures.append({"id": self.public_id("measure", metric.metric_id), "name": self.e._clean(metric.name), "unit": metric.unit,
                                 "can_calculate": True})  # noqa: SLF001
        dimensions = [{"id": self.public_id("dimension", d.id), "words": [self.e._clean(w) for w in self.cat.dimension_aliases.get(d.id, ())
                                                if self.e._clean(w) == w]}  # noqa: SLF001
                      for d in visible_dimensions if hit(d.id, *self.cat.dimension_aliases.get(d.id, ()))]
        members = [{"dimension": self.public_id("dimension", d), "member": v} for d, v in self.s.members
                   if d in visible_dimension_ids and self.e._clean(v) == v and hit(v)][:limit]  # noqa: SLF001
        return {"measures": measures, "dimensions": dimensions, "members": members,
                "all_measures": [self.public_id("measure", m.metric_id) for m in visible_metrics],
                "all_dimensions": sorted(self.public_id("dimension", item) for item in visible_dimension_ids)}

    def query(self, args: Mapping[str, Any], ref: str) -> dict[str, Any]:
        spec, filters = self._spec(args), self._filters(args.get("filters"))
        period = self._period(args.get("period"), spec, filters)
        return self._out([self._value_cell(ref, spec, period, filters)])

    def compare(self, args: Mapping[str, Any], ref: str) -> dict[str, Any]:
        spec, filters = self._spec(args), self._filters(args.get("filters"))
        current = self._period(args.get("period"), spec, filters)
        try:
            other, note = resolve_compare(args.get("compare_to"), current, self.s.today, self.s.week_start)
        except ToolError as error:
            raw_compare = str(args.get("compare_to", "")).casefold().replace("_", " ")
            if self._future_expression(raw_compare):
                raise ToolError(WHY_FUTURE_PERIOD) from error
            raise
        if current.start is not None and other.start is not None and current.start < other.start:
            current, other = other, current
        if other.start is not None and other.start > self.s.today:
            raise ToolError(WHY_FUTURE_PERIOD)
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
        if notes:
            self.s.result_notes[ref] = ((now.ref, before.ref, diff.ref), notes[0])
        return self._out([now, before, diff], notes=notes)

    def trend(self, args: Mapping[str, Any], ref: str) -> dict[str, Any]:
        spec, filters = self._spec(args), self._filters(args.get("filters"))
        period = self._period(args.get("period"), spec, filters)
        points = buckets(period, str(args.get("unit", "")), self.s.week_start)
        self.s.result_kinds[ref] = "trend"
        if len(points) > self.s.max_queries - self.s.queries:
            raise ToolError(WHY_TOO_MANY_POINTS)
        cells = [self._value_cell(ref, spec, point, filters, group=ref) for point in points]
        self.s.result_complete[ref] = all(cell.state == VALUE for cell in cells)  # no ranking over a part without data
        return self._out(cells)

    def difference(self, group: str) -> Cell | None:
        """Last minus first value of a result already read (no new read); None when one of the two has no value."""
        points = [cell for cell in self.s.cells.values() if cell.group == group and cell.kind == KIND_VALUE]
        if len(points) < 2 or points[0].state != VALUE or points[-1].state != VALUE:
            return None
        first, last = points[0], points[-1]
        diff = Cell(ref=f"{group}.change", measure_id=last.measure_id, label=_message(MSG_CHANGE, measure=last.label), unit=last.unit,
                    filters=last.filters, period=last.period, state=VALUE, raw=as_decimal(last.raw) - as_decimal(first.raw),
                    kind=KIND_DIFFERENCE, compare=first.period, group=group, newest=last.newest, certificate=last.certificate,
                    tables=last.tables)
        self.s.cells[diff.ref] = diff
        return diff

    def breakdown(self, args: Mapping[str, Any], ref: str) -> dict[str, Any]:
        spec, filters = self._spec(args), self._filters(args.get("filters"))
        dimension = self._dimension(args.get("dimension"))
        self.s.result_kinds[ref] = "breakdown"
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
            state, raw, shown = self._state(spec, built, value, period, member_filters)
            cells.append(self._cell(ref, spec, member_filters, period, state, raw, built, shown, group=ref))
            seen.add(str(member))
        synthesized_members = []
        for dim_id, member in self.s.members:  # a visible member without rows is NO DATA, never 0 (condition a)
            if dim_id == dimension.id and member not in seen:
                synthesized_members.append(member)
                member_filters = (*filters, mg.Filter(dimension.id, member))
                state, raw, shown = self._state(spec, built, None, period, member_filters)
                cells.append(self._cell(ref, spec, member_filters, period, state, raw, built, shown, group=ref))
        total_value = _value(total_rows)
        state, raw, shown = self._state(spec, total_built, total_value, period, filters)
        total = self._cell(ref, spec, filters, period, state, raw, total_built, shown)
        self.s.result_complete[ref] = not (built.row_limited or total_built.row_limited or built.result_capped or
                                           total_built.result_capped or synthesized_members or
                                           any(cell.state != VALUE for cell in cells))
        self.s.result_groups[ref] = tuple(cell.ref for cell in cells)
        self.s.result_group_totals[ref] = None if built.result_capped or total_built.result_capped else len(cells)
        notes = []
        if _additive(total_built) and state == VALUE and all(c.state in (VALUE, NO_DATA) for c in cells):
            summed = sum((as_decimal(c.raw) for c in cells if c.state == VALUE), Decimal(0))
            if abs(summed - as_decimal(raw)) > self._settings.decimal_abs_tol:
                notes.append(_message(MSG_GAP, measure=total.label))
        if notes:
            self.s.result_notes[ref] = ((*tuple(cell.ref for cell in cells), total.ref), notes[0])
        return self._out([*cells, total], total=total.ref, notes=notes)

    def explain(self, args: Mapping[str, Any], ref: str) -> dict[str, Any]:
        spec = self._spec(args)
        clean = self.e._clean  # noqa: SLF001
        return {"measure": self.public_id("measure", spec.metric_id), "name": clean(spec.name), "unit": spec.unit, "words": [clean(a) for a in spec.aliases],
                "formula": clean(spec.formula), "condition": clean(spec.where or "")}

    def _documents(self) -> list[tr.Passage]:
        if self.e._gate.epoch() != self.s.handoff.authorization.acl_version:  # noqa: SLF001
            raise ToolError(pg.MSG_CHANGED, _message(pg.MSG_CHANGED))
        stale = self.e._stale(self.s.handoff)  # noqa: SLF001
        if stale is not None:
            raise ToolError(stale, _message(stale))
        if self.s.deadline is not None and time.monotonic() >= self.s.deadline:
            raise DeadlineSpent()
        engine = self.e
        with engine._store.reader_for(self.s.handoff.pin.generation) as reader:  # noqa: SLF001
            items = reader.read_items()
        if self.e._gate.epoch() != self.s.handoff.authorization.acl_version:  # noqa: SLF001
            raise ToolError(pg.MSG_CHANGED, _message(pg.MSG_CHANGED))
        stale = self.e._stale(self.s.handoff)  # noqa: SLF001
        if stale is not None:
            raise ToolError(stale, _message(stale))
        passages, kept = engine._permitted_passages(items, self.s.principal_id, _Calls())  # noqa: SLF001
        winners: set[str] = set()
        store = _Items(kept)
        for item in kept:  # only the current, resolved passage of a subject (the same rule as the fixed path)
            out = kr.resolve(item.subject, dict(item.scope), self.s.today, store, engine._resolve)  # noqa: SLF001
            if out.status == kr.STATUS_RESOLVED:
                winners.update(out.winner_ids)
        current = [p for p in passages if p.passage_id in winners]
        if self.s.deadline is not None and time.monotonic() >= self.s.deadline:
            raise DeadlineSpent()
        self.s.documents = bool(current)
        return current

    def has_documents(self) -> bool:
        if self.s.documents is None:
            try:
                self._documents()
            except DeadlineSpent:  # asked before the first step too: no time is left, so none is offered and the loop ends honestly
                return False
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
            self.s.passage_titles[passage.passage_id] = self.e._clean(passage.title or passage.passage_id)  # noqa: SLF001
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
