"""What every file, PDF and web reader delivers: a table with typed rows, the open questions about it, and its places.

A reader never decides what two readings allow. Where both fit, a Question stands and rows() refuses until it is answered.
A cell is a typed value, NULL, or a named error with its place; an error never turns into NULL.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Callable, Iterable, Iterator, Mapping, Sequence

from autorag.engine import excel_source
from autorag.engine.canonical_copy import Cell as CopyCell
from autorag.engine.source_package import Locator, Scalar, TypeSpec


class ReadError(ValueError):
    """Stable, data-free refusal of a reader."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


class QuestionOpen(ReadError):
    def __init__(self, questions: Sequence["Question"]):
        self.questions = tuple(questions)
        super().__init__("admin_answer_required")


@dataclass(frozen=True)
class Place:
    row: int | None = None
    column: int | None = None
    sheet: str | None = None
    page: int | None = None
    url: str | None = None


@dataclass(frozen=True)
class Question:
    key: str
    reason: str
    options: tuple[str, ...]


@dataclass(frozen=True)
class Value:
    state: str  # "value" | "null" | "error"
    value: Any = None
    reason: str | None = None
    place: Place = Place()


@dataclass(frozen=True)
class Broken:
    """A raw cell that holds no usable value (formula without a stored value, error value, missing field)."""

    reason: str


@dataclass(frozen=True)
class Column:
    position: int  # one-based position in the source
    name: str
    kind: str  # text | int | decimal | date | datetime | time | bool
    precision: int | None = None
    scale: int | None = None
    number_format: str = ""
    date_order: str = ""
    reason: str = ""
    question: Question | None = None


@dataclass(frozen=True)
class Row:
    ordinal: int
    place: Place
    cells: tuple[Value, ...]

    def mapping(self, ids: Sequence[str]) -> dict[str, Any]:
        """For a copy writer: column id -> typed value or None. A row with an error cell is refused, never emptied."""
        for cell in self.cells:
            if cell.state == "error":
                raise ReadError(f"cell_error:{cell.reason}:row {cell.place.row}:column {cell.place.column}")
        return {key: cell.value for key, cell in zip(ids, self.cells)}

    def copy_cells(self, ids: Sequence[str], columns: Sequence[Column], uri: str) -> tuple[CopyCell, ...]:
        out = []
        for key, column, cell in zip(ids, columns, self.cells):
            locator = Locator(uri=uri, page=cell.place.page, sheet=cell.place.sheet, region=None, row=cell.place.row,
                              column=cell.place.column, start=None, end=None, selector=None)
            scalar = None if cell.state != "value" else Scalar(type=type_spec(column), lexical=lexical(cell.value))
            out.append(CopyCell(column_id=key, state=cell.state, value=scalar, locator=locator, reason=cell.reason))
        return tuple(out)


@dataclass
class Table:
    name: str
    columns: tuple[Column, ...]
    questions: tuple[Question, ...]
    notes: tuple[str, ...]
    place: Place
    region: str
    row_count: int
    raw_rows: Callable[[], Iterable[tuple[Place, Sequence[Any]]]] = field(repr=False)
    total_rows: tuple[int, ...] = ()  # proposed totals lines (source row numbers); left out only after a yes

    def rows(self) -> Iterator[Row]:
        if self.questions:
            raise QuestionOpen(self.questions)
        return self._typed()

    def preview(self, limit: int) -> tuple[Row, ...]:
        """The first rows as the current proposal reads them; open questions do not block looking."""
        out = []
        for row in self._typed():
            if len(out) >= limit:
                break
            out.append(row)
        return tuple(out)

    def errors(self) -> Iterator[Value]:
        for row in self._typed():
            yield from (cell for cell in row.cells if cell.state == "error")

    def _typed(self) -> Iterator[Row]:
        for ordinal, (place, raw) in enumerate(self.raw_rows(), start=1):
            cells = tuple(convert(value, column, Place(place.row, column.position, place.sheet, place.page, place.url))
                          for value, column in zip(raw, self.columns))
            yield Row(ordinal=ordinal, place=place, cells=cells)


@dataclass(frozen=True)
class TextBlock:
    text: str
    place: Place
    repeated: bool = False  # a head or foot line that stands on many pages


def type_spec(column: Column) -> TypeSpec:
    return TypeSpec(kind=column.kind, native_name=column.kind, precision=column.precision, scale=column.scale,
                    max_length=None, timezone=None, collation=None)


def lexical(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Decimal):
        text = format(value, "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return "0" if text in ("", "-0") else text
    if isinstance(value, (dt.date, dt.time)):
        return value.isoformat()
    return str(value)


_DATE_TIME = re.compile(r"(\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2})(?:\.(\d{1,6}))?)?)?")
_LEADING_ZERO = re.compile(r"[+-]?[0\u0660\u06f0]\d+")  # also the Arabic zeros
DATE_ORDERS = ("day_first", "month_first")
NUMBER_FORMATS = ("period_decimal", "comma_decimal")


def parse_number(text: str, number_format: str) -> Decimal | None:
    try:
        return excel_source._number_decimal(text, number_format)
    except excel_source.WorkbookReadError:
        return None


def parse_moment(text: str, order: str) -> tuple[dt.date, dt.time | None] | None:
    match = _DATE_TIME.fullmatch(text.strip())
    if not match:
        return None
    parts = re.split(r"[-/.]", match[1])
    try:
        if len(parts[0]) == 4 and len(parts[2]) <= 2:
            year, month, day = (int(part) for part in parts)
        elif len(parts[2]) == 4 and len(parts[0]) <= 2 and order in DATE_ORDERS:
            first, second, year = (int(part) for part in parts)
            day, month = (first, second) if order == "day_first" else (second, first)
        else:
            return None
        date = dt.date(year, month, day)
        time = None
        if match[2] is not None:
            time = dt.time(int(match[2]), int(match[3]), int(match[4] or 0), int((match[5] or "").ljust(6, "0") or 0))
    except ValueError:
        return None
    return date, time


def _digits(number: Decimal) -> tuple[int, int]:
    """(digits before the point, digits after it) without trailing zeros."""
    text = lexical(number).lstrip("-")
    whole, _, part = text.partition(".")
    return len(whole.lstrip("0")), len(part)


def profile_column(position: int, name: str, values: Iterable[Any], choice: Mapping[str, str] | None = None,
                   key: str = "") -> Column:
    """Propose the type, decimal sign and date order of one column from ALL its values."""
    choice = choice or {}
    seen = 0
    typed: set[str] = set()
    texts = zeros = dates_text = 0
    separators = False
    fits = dict.fromkeys(NUMBER_FORMATS, True)
    numbers: dict[str, list[int]] = {name_: [0, 0] for name_ in (*NUMBER_FORMATS, "typed")}
    differ = False
    orders = dict.fromkeys(DATE_ORDERS, True)
    order_differs = with_time = False
    looking_numbers = 0

    def widen(slot: str, number: Decimal) -> None:
        whole, part = _digits(number)
        numbers[slot][0] = max(numbers[slot][0], whole)
        numbers[slot][1] = max(numbers[slot][1], part)

    for value in values:
        if value is None or isinstance(value, Broken) or isinstance(value, str) and not value.strip():
            continue
        seen += 1
        if isinstance(value, bool):
            typed.add("bool")
        elif isinstance(value, Decimal):
            typed.add("number")
            widen("typed", value)
        elif isinstance(value, dt.datetime):
            typed.add("datetime" if value.time() != dt.time.min else "date")
        elif isinstance(value, dt.date):
            typed.add("date")
        elif isinstance(value, dt.time):
            typed.add("time")
        else:
            texts += 1
            text = value.strip()
            if _LEADING_ZERO.fullmatch(text):
                zeros += 1
            readings = [parse_moment(text, order) for order in DATE_ORDERS]
            if any(readings):
                dates_text += 1
                for order, reading in zip(DATE_ORDERS, readings):
                    orders[order] = orders[order] and reading is not None
                order_differs = order_differs or all(readings) and readings[0] != readings[1]
                with_time = with_time or any(reading and reading[1] is not None for reading in readings)
                continue
            parsed = [parse_number(text, number_format) for number_format in NUMBER_FORMATS]
            if any(item is not None for item in parsed):
                looking_numbers += 1
            separators = separators or any(sign in text for sign in ",.")
            for number_format, item in zip(NUMBER_FORMATS, parsed):
                if item is None:
                    # whole numbers without any sign are the same in both readings
                    if re.fullmatch(r"[+-]?\d+", text):
                        widen(number_format, Decimal(text))
                    else:
                        fits[number_format] = False
                else:
                    widen(number_format, item)
            differ = differ or (None not in parsed and parsed[0] != parsed[1])

    kind, reason, number_format, date_order = "text", "", "", ""
    options: tuple[str, ...] = ()
    if not seen:
        reason = "no_values"
    elif not texts:
        if typed <= {"date"}:
            kind = "date"
        elif typed <= {"date", "datetime"}:
            kind = "datetime"
        elif len(typed) == 1:
            kind = {"number": "decimal"}.get(next(iter(typed)), next(iter(typed)))
        else:
            reason = "mixed_values"
    elif zeros:
        reason = "codes_with_leading_zero"
    elif dates_text == texts and typed <= {"date", "datetime"}:
        kind = "datetime" if with_time or "datetime" in typed else "date"
        fitting = [order for order in DATE_ORDERS if orders[order]]
        if not fitting:
            kind, reason = "text", "mixed_date_orders"
        elif len(fitting) == 2 and order_differs:
            reason, options = "day_first_and_month_first_both_fit", DATE_ORDERS
            date_order = fitting[0]
        else:
            date_order = fitting[0]
            reason = "only_one_date_order_fits_all_values" if len(fitting) == 1 else "written_year_first_or_same_either_way"
    elif not dates_text and typed <= {"number"} and any(fits.values()):
        kind = "decimal"
        fitting = [item for item in NUMBER_FORMATS if fits[item]]
        number_format = fitting[0]
        if len(fitting) == 2 and differ:
            reason, options = "decimal_comma_and_decimal_point_both_fit", NUMBER_FORMATS
        elif separators:
            reason = "only_one_decimal_sign_fits_all_values"
    elif (looking_numbers + dates_text) * 2 >= texts:
        reason = "mixed_values"

    chosen_kind = str(choice.get("kind") or "")
    if chosen_kind:
        kind, reason, options = chosen_kind, "chosen_by_admin", ()
    if choice.get("number_format") in NUMBER_FORMATS:
        number_format, options = str(choice["number_format"]), ()
        kind = chosen_kind or "decimal"
    if choice.get("date_order") in DATE_ORDERS:
        date_order, options = str(choice["date_order"]), ()
        kind = chosen_kind or ("datetime" if with_time or "datetime" in typed else "date")
    if kind in ("decimal", "int") and not number_format:
        number_format = next((item for item in NUMBER_FORMATS if fits[item]), "")
    if kind in ("date", "datetime") and not date_order:
        date_order = next((item for item in DATE_ORDERS if orders[item]), "")
    precision = scale = None
    if kind in ("decimal", "int"):
        whole = max(numbers["typed"][0], numbers[number_format or NUMBER_FORMATS[0]][0])
        scale = max(numbers["typed"][1], numbers[number_format or NUMBER_FORMATS[0]][1])
        precision = max(whole + scale, 1)
    question = Question(key or f"column:{position}", reason, options) if options else None
    return Column(position=position, name=name, kind=kind, precision=precision, scale=scale, number_format=number_format,
                  date_order=date_order, reason=reason, question=question)


def convert(value: Any, column: Column, place: Place) -> Value:
    def error(reason: str) -> Value:
        return Value("error", None, reason, place)

    def good(result: Any) -> Value:
        return Value("value", result, None, place)

    if isinstance(value, Broken):
        return error(value.reason)
    if value is None or isinstance(value, str) and not value.strip() and column.kind != "text":
        return Value("null", None, None, place)
    kind = column.kind
    if kind == "text":
        if isinstance(value, str):
            return good(value) if value else Value("null", None, None, place)
        return good(lexical(value))
    if kind in ("decimal", "int"):
        number = value if isinstance(value, Decimal) else parse_number(value.strip(), column.number_format) \
            if isinstance(value, str) else None
        if number is None:
            return error("not_a_number")
        if column.scale is not None and _digits(number)[1] > column.scale:
            return error("more_decimals_than_the_column")
        if kind == "int":
            return good(int(number)) if number == number.to_integral_value() else error("not_a_whole_number")
        return good(number)
    if kind in ("date", "datetime"):
        if isinstance(value, dt.datetime):
            moment: tuple[dt.date, dt.time | None] | None = (value.date(), value.time())
        elif isinstance(value, dt.date):
            moment = (value, None)
        else:
            moment = parse_moment(value, column.date_order) if isinstance(value, str) else None
        if moment is None:
            return error("not_a_date")
        date, time = moment
        if kind == "datetime":
            return good(dt.datetime.combine(date, time or dt.time.min))
        return good(date) if time is None or time == dt.time.min else error("date_with_a_time")
    if kind == "bool":
        return good(value) if isinstance(value, bool) else error("not_yes_or_no")
    if kind == "time":
        return good(value) if isinstance(value, dt.time) else error("not_a_time")
    return error("unknown_column_type")


def unique_names(names: Sequence[str]) -> tuple[list[str], bool]:
    seen: set[str] = set()
    out: list[str] = []
    repeated = False
    for name in names:
        candidate, number = name, 1
        while candidate.casefold() in seen:
            number += 1
            candidate = f"{name} ({number})"
            repeated = True
        seen.add(candidate.casefold())
        out.append(candidate)
    return out, repeated


def propose_totals(data: Sequence[tuple[int, Sequence[Any]]], width: int, summed: set[int],
                   words: Sequence[str]) -> tuple[int, ...]:
    """Rows that look like totals lines. A proposal only (the detector compares sums; it never changes a figure)."""
    plain = [(number, [float(value) if isinstance(value, Decimal) else None if isinstance(value, Broken) else value
                       for value in row]) for number, row in data]
    certain, doubt = excel_source._total_rows(plain, width, summed, words)
    return tuple(sorted({*certain, *(item["row"] for item in doubt)}))


def finish_table(*, name: str, header: Sequence[str], data: Sequence[tuple[Place, Sequence[Any]]], positions: Sequence[int],
                 place: Place, region: str, choices: Mapping[str, Any], words: Sequence[str], summed: set[int] = frozenset(),
                 notes: Sequence[str] = (), questions: Sequence[Question] = ()) -> Table:
    """The common last step of every reader: names, column types from all values, totals proposal, open questions."""
    key = f"table:{name}"
    names, repeated = unique_names(header)
    notes = list(notes) + (["repeated_column_names"] if repeated else [])
    asked = list(questions)
    totals = propose_totals([(spot.row or 0, row) for spot, row in data], len(positions), set(summed), words) \
        if positions else ()
    answer = choices.get("totals")
    left_out: set[int] = set()
    if answer == "exclude":
        left_out = set(totals)
    elif isinstance(answer, (list, tuple)):
        left_out = {int(item) for item in answer}
    elif totals and answer != "keep":
        asked.append(Question(f"{key}:totals", "possible_total_rows_need_confirmation", ("exclude", "keep")))
    if totals:
        notes.append("total_rows_left_out" if left_out else "total_rows_proposed")
    counted = [(spot, row) for spot, row in data if (spot.row or 0) not in left_out]
    # types are read without the proposed totals lines: a "Total" word must not make a number column text
    typing = [row for spot, row in data if (spot.row or 0) not in (left_out or set(totals))]
    column_choices = choices.get("columns") or {}
    columns = []
    for index, (position, column_name) in enumerate(zip(positions, names)):
        column = profile_column(position, column_name, (row[index] for row in typing),
                                column_choices.get(position) or column_choices.get(str(position)), f"{key}:column:{position}")
        columns.append(column)
        if column.question:
            asked.append(column.question)
        if column.reason == "mixed_values":
            notes.append("column_with_mixed_values_has_no_figures")
    return Table(name=name, columns=tuple(columns), questions=tuple(asked), notes=tuple(dict.fromkeys(notes)), place=place,
                 region=region, row_count=len(counted), raw_rows=lambda: iter(counted), total_rows=totals)
