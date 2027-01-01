"""The typed choice of one confirmed business figure (TARGET80-DESIGN2 chapter 4) and its compiling into a plan.

Nothing here reads a question, a model statement or the database: a choice is strict data, unknown fields are refused, and
every figure, split and filter must be one the approved catalogue lists. `figure_execution` calculates the plan."""

from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any, Mapping, Sequence

from autorag.engine import business_figures as bf
from autorag.engine.config import get_message

DAY, MONTH, YEAR = "day", "month", "year"
TIME_SPLITS = (DAY, MONTH, YEAR)
UNSUPPORTED_TIME = ("weekday", "hour", "minute", "second", "week", "quarter")  # no declared projection yet: refused with exactly this reason
IN, NOT_IN = "in", "not_in"
MEMBER_OPS = (IN, NOT_IN)
NUMBER_OPS = ("<", "<=", ">", ">=")
VALUES, DIFFERENCE, CHANGE, PERCENT_OF = "values", "difference", "percent_change", "percent_of"
COMPARISONS = (VALUES, DIFFERENCE, CHANGE, PERCENT_OF)
ANSWER, ASK, MISSING = "answer", "ask", "missing"
_MAX_PARTS, _MAX_SPLITS = 8, 2  # the wire contract's own limits (TARGET80-DESIGN2 chapter 4), not settings

BAD_CHOICE, NOT_APPROVED, STALE = "FIG-BAD-CHOICE", "FIG-NOT-APPROVED", "FIG-STALE"
TIME_UNSUPPORTED, BAD_SPLIT, BAD_FILTER = "FIG-TIME", "FIG-SPLIT", "FIG-FILTER"
TWO_PERIODS, BAD_PERIOD, BAD_RANK, NO_DATE = "FIG-CONTRADICT", "FIG-PERIOD", "FIG-RANK", "FIG-NO-DATE"
ZERO, SCOPE, UNITS, CUT, STOCK, OPEN = "FIG-ZERO", "FIG-SCOPE", "FIG-UNITS", "FIG-CUT", "FIG-STOCK", "FIG-ASK"
EMPTY = "FIG-EMPTY"


@dataclass(frozen=True)
class Refusal:
    message_id: str
    message: str


def refusal(message_id: str, **values: Any) -> Refusal:
    return Refusal(message_id, get_message(message_id, **values))


class _Refused(Exception):
    def __init__(self, message_id: str, **values: Any) -> None:
        self.refusal = refusal(message_id, **values)


# ------------------------------------------------------------------------------------------------ the typed form
@dataclass(frozen=True)
class Span:
    turn: str
    quote: str


@dataclass(frozen=True)
class Period:
    start: _dt.date
    until: _dt.date  # the first day after
    e: tuple[Span, ...] = ()


@dataclass(frozen=True)
class Relative:
    unit: str
    offset: int
    count: int
    e: tuple[Span, ...] = ()


@dataclass(frozen=True)
class Filter:
    dimension: str
    op: str
    values: tuple[Any, ...]
    e: tuple[Span, ...] = ()


@dataclass(frozen=True)
class Split:
    dimensions: tuple[str, ...]
    e: tuple[Span, ...] = ()


@dataclass(frozen=True)
class Rank:
    direction: str
    n: int
    e: tuple[Span, ...] = ()


@dataclass(frozen=True)
class Leg:
    figure: str
    e: tuple[Span, ...] = ()
    parts: tuple[Any, ...] = ()


@dataclass(frozen=True)
class Compare:
    op: str
    other: Leg
    e: tuple[Span, ...] = ()


@dataclass(frozen=True)
class Choice:
    action: str
    figure: str = ""
    e: tuple[Span, ...] = ()
    parts: tuple[Any, ...] = ()
    issue: str = ""


def _fields(raw: Any, *names: str) -> Mapping[str, Any]:
    """Exactly these fields, none missing and none more."""
    if not isinstance(raw, Mapping) or set(raw) != set(names):
        raise _Refused(BAD_CHOICE)
    return raw


def _text(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise _Refused(BAD_CHOICE)
    return value


def _items(value: Any, most: int | None = None) -> list[Any]:
    if not isinstance(value, list) or (most is not None and len(value) > most):
        raise _Refused(BAD_CHOICE)
    return value


def _whole(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise _Refused(BAD_CHOICE)
    return value


def _spans(value: Any) -> tuple[Span, ...]:
    out = []
    for raw in _items(value):
        found = _fields(raw, "turn", "quote")
        out.append(Span(_text(found["turn"]), _text(found["quote"])))
    return tuple(out)


def _date(value: Any) -> _dt.date:
    try:
        day = _dt.date.fromisoformat(_text(value))
    except ValueError:
        raise _Refused(BAD_CHOICE) from None
    if day.isoformat() != value:
        raise _Refused(BAD_CHOICE)
    return day


def _part(raw: Any, *, leg: bool) -> Any:
    kind = raw.get("t") if isinstance(raw, Mapping) else None
    if kind == "period":
        found = _fields(raw, "t", "from", "until", "e")
        return Period(_date(found["from"]), _date(found["until"]), _spans(found["e"]))
    if kind == "relative":
        found = _fields(raw, "t", "unit", "offset", "count", "e")
        count = _whole(found["count"])
        if found["unit"] not in TIME_SPLITS or count < 1:
            raise _Refused(BAD_CHOICE)
        return Relative(found["unit"], _whole(found["offset"]), count, _spans(found["e"]))
    if kind == "filter":
        found = _fields(raw, "t", "dimension", "op", "values", "e")
        op, values = found["op"], _items(found["values"])
        if op not in (*MEMBER_OPS, *NUMBER_OPS) or not values:
            raise _Refused(BAD_CHOICE)
        if any(isinstance(v, bool) or not isinstance(v, (str, int, float)) for v in values):
            raise _Refused(BAD_CHOICE)
        return Filter(_text(found["dimension"]), op, tuple(values), _spans(found["e"]))
    if kind == "split":
        found = _fields(raw, "t", "dimensions", "e")
        names = tuple(_text(v) for v in _items(found["dimensions"], _MAX_SPLITS))
        if not names or len(set(names)) != len(names):
            raise _Refused(BAD_CHOICE)
        return Split(names, _spans(found["e"]))
    if kind == "rank" and not leg:
        found = _fields(raw, "t", "direction", "n", "ties", "e")
        number = _whole(found["n"])
        if found["direction"] not in ("asc", "desc") or number < 1 or found["ties"] != "all":
            raise _Refused(BAD_CHOICE)
        return Rank(found["direction"], number, _spans(found["e"]))
    if kind == "compare" and not leg:
        found = _fields(raw, "t", "op", "other", "e")
        other = _fields(found["other"], "figure", "e", "parts")
        if found["op"] not in COMPARISONS:
            raise _Refused(BAD_CHOICE)
        parts = tuple(_part(p, leg=True) for p in _items(other["parts"], _MAX_PARTS))
        return Compare(found["op"], Leg(_text(other["figure"]), _spans(other["e"]), parts), _spans(found["e"]))
    raise _Refused(BAD_CHOICE)


def _choice(raw: Any) -> Choice:
    action = raw.get("action") if isinstance(raw, Mapping) else None
    if action in (ASK, MISSING):
        return Choice(action, issue=_text(_fields(raw, "action", "issue")["issue"]))
    if action != ANSWER:
        raise _Refused(BAD_CHOICE)
    found = _fields(raw, "action", "figure", "e", "parts")
    parts = tuple(_part(p, leg=False) for p in _items(found["parts"], _MAX_PARTS))
    if sum(isinstance(p, Compare) for p in parts) > 1 or sum(isinstance(p, Rank) for p in parts) > 1:
        raise _Refused(BAD_CHOICE)
    return Choice(ANSWER, _text(found["figure"]), _spans(found["e"]), parts)


def parse_choice(raw: Any) -> Choice | Refusal:
    """The wire form, strictly: what a model wrote is data, never trusted."""
    try:
        return _choice(raw)
    except _Refused as refused:
        return refused.refusal


# ------------------------------------------------------------------------------------------------ the plan
@dataclass(frozen=True)
class Column:
    table: str
    column: str
    number: bool = False


@dataclass(frozen=True)
class LayerBinding:
    """The state of the data and of the approvals a choice was made on, with what the catalogue may be narrowed by."""

    source_id: str
    generation: int | None
    data_revision: str
    approval_revision: str
    today: _dt.date  # the clock relative periods are counted from
    dimensions: Mapping[str, Column] = field(default_factory=dict)  # dimension id -> its column
    numbers: Mapping[str, Column] = field(default_factory=dict)  # "table.column" that takes a number condition
    dated: frozenset[str] = frozenset()  # tables without a date of their own, dated by the one line each line belongs to


@dataclass(frozen=True)
class Condition:
    dimension: str  # a dimension id, or "table.column" of a number condition
    op: str
    values: tuple[Any, ...]


@dataclass(frozen=True)
class Operand:
    """One side: an approved figure with its own explicit scope."""

    figure: bf.ApprovedFigure
    period: tuple[_dt.date, _dt.date] | None = None  # half-open
    conditions: tuple[Condition, ...] = ()
    splits: tuple[str, ...] = ()  # dimension ids and day | month | year, in the order asked

    @property
    def fixed_scope(self) -> tuple[tuple[str, str, tuple[str, ...]], ...]:
        """What the confirmed figure always leaves out, as conditions the calculation applies: (table.column, not_in, values)."""
        spec = self.figure.spec
        return tuple((f"{spec.table}.{column}", NOT_IN, (value,)) for column, value in spec.leave_out)


@dataclass(frozen=True)
class FigurePlan:
    binding: LayerBinding
    primary: Operand
    other: Operand | None = None
    operation: str = ""  # of COMPARISONS
    top: int = 0
    low: bool = False

    @property
    def operands(self) -> tuple[Operand, ...]:
        return (self.primary,) if self.other is None else (self.primary, self.other)

    @property
    def figures(self) -> tuple[tuple[str, int], ...]:
        return tuple((o.figure.id, o.figure.version) for o in self.operands)


def relative_period(part: Relative, today: _dt.date) -> tuple[_dt.date, _dt.date]:
    """From the start of the current unit, `offset` units on, `count` units long."""
    def start(steps: int) -> _dt.date:
        if part.unit == DAY:
            return today + _dt.timedelta(days=steps)
        months = len(_MONTHS_OF_YEAR)
        index = today.year * months + ((today.month - 1) + steps if part.unit == MONTH else steps * months)
        year, month = divmod(index, months)
        return _dt.date(year, month + 1, 1)

    return start(part.offset), start(part.offset + part.count)


_MONTHS_OF_YEAR = tuple(_dt.date(1, 1, 1).replace(month=m) for m in range(1, _dt.date.max.month + 1))


def _operand(figure_id: str, parts: Sequence[Any], figures: Mapping[str, bf.ApprovedFigure], binding: LayerBinding) -> Operand:
    figure = figures.get(figure_id)
    if figure is None or figure.state != bf.APPROVED or figure.metric is None:
        raise _Refused(NOT_APPROVED)
    period: tuple[_dt.date, _dt.date] | None = None
    conditions: list[Condition] = []
    splits: list[str] = []
    for part in parts:
        if isinstance(part, (Period, Relative)):
            if period is not None:
                raise _Refused(TWO_PERIODS)
            try:
                period = (part.start, part.until) if isinstance(part, Period) else relative_period(part, binding.today)
            except (ValueError, OverflowError):
                raise _Refused(BAD_PERIOD) from None
            if period[0] >= period[1]:
                raise _Refused(BAD_PERIOD)
            if not _has_date(figure, binding):
                raise _Refused(NO_DATE)
        elif isinstance(part, Filter):
            conditions.append(_condition(part, figure, binding))
        elif isinstance(part, Split):
            splits += part.dimensions
    _not_excluding(conditions)
    if len(splits) > _MAX_SPLITS or len(set(splits)) != len(splits) or len(set(splits) & set(TIME_SPLITS)) > 1:
        raise _Refused(BAD_SPLIT)
    for name in splits:
        if name in UNSUPPORTED_TIME:
            raise _Refused(TIME_UNSUPPORTED)
        if name in TIME_SPLITS:
            if not _has_date(figure, binding):
                raise _Refused(NO_DATE)
        elif name not in figure.split_ids or name not in binding.dimensions:
            raise _Refused(BAD_SPLIT)
    return Operand(figure, period, tuple(conditions), tuple(splits))


def _not_excluding(conditions: Sequence[Condition]) -> None:
    """Value conditions on one column that leave no value at all are a contradiction, said as such."""
    left: dict[str, set[str]] = {}
    out: dict[str, set[str]] = {}
    for c in conditions:
        if c.op not in MEMBER_OPS:
            continue
        values = {str(v).strip().casefold() for v in c.values}
        if c.op == IN:
            left[c.dimension] = left[c.dimension] & values if c.dimension in left else values
        else:
            out.setdefault(c.dimension, set()).update(values)
    if any(not values - out.get(name, set()) for name, values in left.items()):
        raise _Refused(EMPTY)


def _scope(operand: Operand, binding: LayerBinding) -> tuple[Any, ...]:
    """The period and the conditions of one side, comparable between tables (a condition by its column's name)."""
    said = set()
    for c in operand.conditions:
        column = binding.numbers.get(c.dimension) or binding.dimensions.get(c.dimension)
        said.add((column.column if column else c.dimension, c.op, frozenset(str(v).strip().casefold() for v in c.values)))
    return operand.period, frozenset(said)


def _has_date(figure: bf.ApprovedFigure, binding: LayerBinding) -> bool:
    return bool(figure.date_id) or figure.spec.table in binding.dated


def _condition(part: Filter, figure: bf.ApprovedFigure, binding: LayerBinding) -> Condition:
    if part.dimension in UNSUPPORTED_TIME:
        raise _Refused(TIME_UNSUPPORTED)
    column = binding.numbers.get(part.dimension)
    if column is None and part.op in MEMBER_OPS:
        if part.dimension not in figure.filter_ids or part.dimension not in binding.dimensions:
            raise _Refused(BAD_FILTER)
        return Condition(part.dimension, part.op, tuple(str(v) for v in part.values))
    # a number column: compared with one number, or one of / none of several
    if column is None or column.table != figure.spec.table or (part.op in NUMBER_OPS and len(part.values) != 1):
        raise _Refused(BAD_FILTER)
    try:
        numbers = tuple(Decimal(str(v)) for v in part.values)
    except ArithmeticError:
        raise _Refused(BAD_FILTER) from None
    if not all(number.is_finite() for number in numbers):
        raise _Refused(BAD_FILTER)
    return Condition(part.dimension, part.op, numbers)


def compile_choice(choice: Choice | Mapping[str, Any], figures: Sequence[bf.ApprovedFigure],
                   binding: LayerBinding) -> FigurePlan | Refusal:
    """A checked choice over the figures this person was given (`business_figures.figures_for`). Pure: nothing is read."""
    if not isinstance(choice, Choice):
        parsed = parse_choice(choice)
        if isinstance(parsed, Refusal):
            return parsed
        choice = parsed
    if choice.action != ANSWER:
        return refusal(OPEN, issue=choice.issue)
    known = {f.id: f for f in figures}
    try:
        primary = _operand(choice.figure, choice.parts, known, binding)
        compare = next((p for p in choice.parts if isinstance(p, Compare)), None)
        rank = next((p for p in choice.parts if isinstance(p, Rank)), None)
        if rank is not None and not primary.splits:
            raise _Refused(BAD_RANK)
        other = None
        if compare is not None:
            other = _operand(compare.other.figure, compare.other.parts, known, binding)
            if compare.op != VALUES:  # item by item: both sides are cut the same way
                if set(other.splits) != set(primary.splits):
                    raise _Refused(SCOPE)
                if other.figure.spec.unit != primary.figure.spec.unit:
                    raise _Refused(UNITS)
                # two different figures say something of one another only over one scope
                if other.figure.id != primary.figure.id and _scope(other, binding) != _scope(primary, binding):
                    raise _Refused(SCOPE)
                other = replace(other, splits=primary.splits)  # the items of both sides are named in one order
            elif rank is not None:
                raise _Refused(BAD_RANK)
    except _Refused as refused:
        return refused.refusal
    return FigurePlan(binding, primary, other, compare.op if compare else "", rank.n if rank else 0,
                      bool(rank and rank.direction == "asc"))
