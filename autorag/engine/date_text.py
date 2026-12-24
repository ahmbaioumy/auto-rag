"""The one reading of a date stored as text, used by discovery and by every query (SQLite and SQL Server alike).

A value is readable only when it has exactly the shape of its form: four-digit year, two-digit month and day in range, a real
calendar day, and optionally a time written ` HH:MM` or `THH:MM`, with seconds and a fraction as far as the settings allow.
Every character is accounted for, so no server language, DATEFORMAT or two-digit-year cutoff plays a part. The result is one
canonical value (SQLite: fixed-width text; SQL Server: datetime2), else NULL. Only SQL the read-only guard allows is used.

SQLite rebuilds the value from its parts and lets DATE / DATETIME hand the digits back unchanged. SQL Server compares the value,
every digit written as 0, with the list of accepted shapes.
"""

from __future__ import annotations

from typing import Sequence

from sqlglot import exp

from autorag.engine.config import get_engine_setting

_DIGITS = "123456789"
_ZERO = "0"
_END = "|"  # closes the shape, so trailing spaces stay visible (SQL Server ignores them in comparisons)
_TWO = _ZERO * 2
_MINUTES = f"{_TWO}:{_TWO}"
_SECONDS = f"{_MINUTES}:{_TWO}"


def _text(value: str) -> exp.Literal:
    return exp.Literal.string(value)


def _number(value: int) -> exp.Literal:
    return exp.Literal.number(value)


def _setting(key: str) -> object:
    return get_engine_setting("discovery_catalog", f"date_text_{key}")


def _call(name: str, *args: exp.Expression) -> exp.Anonymous:
    return exp.Anonymous(this=name, expressions=list(args))


def _cut(value: exp.Expression, start: int, length: int) -> exp.Expression:
    return _call("SUBSTRING", value.copy(), _number(start), _number(length))


def _join(*parts: exp.Expression) -> exp.Expression:
    return _call("CONCAT", *parts)


def _between(value: exp.Expression, low: str, high: str) -> exp.Expression:
    return exp.Between(this=value, low=_text(low), high=_text(high))


def _same(left: exp.Expression, right: exp.Expression) -> exp.Expression:
    return exp.EQ(this=left, expression=right)


def _pick(test: exp.Expression, true: exp.Expression, false: exp.Expression) -> exp.Expression:
    return exp.If(this=test, true=true, false=false)


class _Value:
    """The parts of one stored value, cut where the form says they are."""

    def __init__(self, text: exp.Expression, layout: dict, years: Sequence[object] | None) -> None:
        self.text, self.layout = text, layout
        self.separator = str(layout["separator"])
        self.length = int(layout["date_length"])
        self.year = _cut(text, layout["year_start"], layout["year_length"])
        self.month = _cut(text, layout["month_start"], layout["month_length"])
        self.day = _cut(text, layout["day_start"], layout["day_length"])
        # the commonest form is already written as it is read: nothing to put together, which SQLite would redo at every use
        self.is_iso = self.separator == "-" and str(layout["order_names"]).split()[0] == "year"
        self.iso = (_cut(text, len("Y"), self.length) if self.is_iso
                    else _join(self.year.copy(), _text("-"), self.month.copy(), _text("-"), self.day.copy()))
        low, high = (f"{int(str(y)):04d}" for y in (years or ("1", "9999")))
        self.in_years = _between(self.year.copy(), low, high)
        # the time sits after the date and one mark
        self.hour_at = self.length + len(" ") + len("H")
        self.minute_at = self.hour_at + len(f"{_TWO}:")
        self.second_at = self.minute_at + len(f"{_TWO}:")
        self.fraction_at = self.second_at + len(f"{_TWO}.")

    def written_date(self) -> exp.Expression:
        parts = {"year": self.year, "month": self.month, "day": self.day}
        pieces: list[exp.Expression] = []
        for name in str(self.layout["order_names"]).split():
            pieces += [_text(self.separator), parts[name].copy()] if pieces and self.separator else [parts[name].copy()]
        return _join(*pieces)

    def char(self, position: int) -> exp.Expression:
        return _cut(self.text, position, len(":"))

    def two(self, position: int) -> exp.Expression:
        return _cut(self.text, position, len(_TWO))


def _sqlite(value: _Value, fraction_digits: int) -> exp.Expression:
    """Text of fixed width "YYYY-MM-DD HH:MM:SS[.f]"; DATE / DATETIME give it back unchanged only for a real day and time."""
    fraction_zeros = f".{_ZERO * fraction_digits}" if fraction_digits else ""
    size = _call("LENGTH", value.text.copy())
    date_as_written = exp.true() if value.is_iso else _same(_cut(value.text, len("Y"), value.length), value.written_date())

    # most values are a bare date: nothing about a time is worked out for them
    midnight = f" {_SECONDS}{fraction_zeros}"
    real_day = _same(_call("DATE", value.iso.copy(), _text("+0 days")), value.iso.copy())
    bare = _pick(exp.and_(date_as_written.copy(), value.in_years.copy(), real_day), _join(value.iso.copy(), _text(midnight)),
                 exp.Null())

    with_seconds = exp.GTE(this=size.copy(), expression=_number(value.second_at + len("S")))
    # hours, minutes and seconds are taken in one piece (the two ":" are checked below); fewer string steps, same text
    clock = _cut(value.text, value.hour_at, len(_SECONDS))
    moment = _join(value.iso.copy(), _text(" "), clock, # no literal may start with ":": the SQLite connector would read it as a parameter
                   _pick(with_seconds.copy(), _text(""), _join(_text(":"), _text(_TWO))))
    fraction = _call("SUBSTRING", value.text.copy(), _number(value.fraction_at), _number(fraction_digits))
    marked = _join(_text("1"), fraction.copy())  # "1" + digits survives a trip through INTEGER only when all are digits
    lengths = [_number(value.minute_at + len("M")), _number(value.second_at + len("S"))]
    lengths += [_number(value.fraction_at + n) for n in range(fraction_digits)]
    checks = [
        exp.In(this=size.copy(), expressions=lengths), date_as_written, value.in_years.copy(),
        exp.In(this=value.char(value.length + len(" ")), expressions=[_text(" "), _text("T")]),
        _same(value.char(value.hour_at + len(_TWO)), _text(":")),
        exp.paren(exp.or_(exp.not_(with_seconds.copy()), _same(value.char(value.minute_at + len(_TWO)), _text(":")))),
        _same(_call("DATETIME", moment.copy(), _text("+0 seconds")), moment.copy()),
    ]
    tail: list[exp.Expression] = [moment.copy()]
    if fraction_digits:
        checks.append(exp.paren(exp.or_(
            exp.LT(this=size.copy(), expression=_number(value.fraction_at)),
            exp.and_(_same(value.char(value.second_at + len(_TWO)), _text(".")),
                     _same(exp.cast(exp.cast(marked.copy(), "bigint"), "text"), marked.copy())))))
        tail += [_text("."), _cut(_join(fraction, _text(_ZERO * fraction_digits)), len("f"), fraction_digits)]
    full = _pick(exp.and_(*checks), _join(*tail), exp.Null())
    return _pick(_same(size, _number(value.length)), bare, full)


def _tsql_shapes(value: _Value, fraction_digits: int) -> list[str]:
    """Every accepted value of the form, with 0 standing for any digit."""
    widths = [int(value.layout[f"{part}_length"]) for part in str(value.layout["order_names"]).split()]
    day = value.separator.join(_ZERO * width for width in widths)
    times = [_MINUTES, _SECONDS, *(f"{_SECONDS}.{_ZERO * n}" for n in range(1, fraction_digits + 1))]
    return [day + _END, *(f"{day}{mark}{time}{_END}" for mark in (" ", "T") for time in times)]


def _tsql(value: _Value, fraction_digits: int) -> exp.Expression:
    mask = value.text.copy()
    for digit in _DIGITS:
        mask = _call("REPLACE", mask, _text(digit), _text(_ZERO))

    def time_part(position: int) -> exp.Expression:  # a part that is not there reads as zeros
        return _cut(_join(value.two(position), _text(_TWO)), len("H"), len(_TWO))

    hour, minute, second = (time_part(at) for at in (value.hour_at, value.minute_at, value.second_at))
    clock = [hour.copy(), _text(":"), minute.copy(), _text(":"), second.copy()]
    if fraction_digits:
        padded = _join(_cut(value.text, value.fraction_at, fraction_digits), _text(_ZERO * fraction_digits))
        clock += [_text("."), _cut(padded, len("f"), fraction_digits)]
    # the column's collation may take look-alikes for the real characters (small t, T with a mark, wide digits): the shape is
    # compared byte for byte
    raw = exp.DataType.build("varbinary(8000)", dialect="tsql")

    def as_bytes(item: exp.Expression) -> exp.Expression:
        return exp.TryCast(this=item, to=raw.copy())

    compact = _join(value.year.copy(), value.month.copy(), value.day.copy())
    checks = [
        exp.In(this=as_bytes(_join(mask, _text(_END))),
               expressions=[as_bytes(exp.National(this=s)) for s in _tsql_shapes(value, fraction_digits)]),
        value.in_years, _between(value.month.copy(), "01", "12"), _between(value.day.copy(), "01", "31"),
        _between(hour, "00", "23"), _between(minute, "00", "59"), _between(second, "00", "59"),
        exp.not_(exp.Is(this=_call("TRY_CONVERT", exp.DataType.build("date"), compact, _number(int(str(_setting("compact_style"))))),
                        expression=exp.Null())),
    ]
    iso = _join(value.iso.copy(), _text("T"), _join(*clock))
    kind = exp.DataType.build(f"datetime2({fraction_digits})", dialect="tsql")
    return _pick(exp.and_(*checks), _call("TRY_CONVERT", kind, iso, _number(int(str(_setting("iso_style"))))), exp.Null())


def value(column: exp.Expression, form: str, dialect: str, years: Sequence[object] | None = None) -> exp.Expression:
    """`column` read as a date of `form`; NULL when it does not have exactly that shape. `years` narrows the accepted years."""
    layout = _setting("formats")[form]  # type: ignore[index]
    fraction_digits = int(str(_setting("fraction_digits")))
    if dialect == "tsql":
        text = exp.TryCast(this=column.copy(), to=exp.DataType.build("nvarchar(4000)", dialect="tsql"))
        return _tsql(_Value(text, layout, years), fraction_digits)
    return _sqlite(_Value(column, layout, years), fraction_digits)
