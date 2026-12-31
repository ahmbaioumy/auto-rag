"""Excel workbooks: several tables per sheet, hidden content by choice, merged header lines, exact numbers.

Cell text is taken from the sheet XML itself, so a number is the decimal text the file holds (never a float).
openpyxl gives what surrounds it: sheet states, shared texts, which styles are dates, the 1900 or 1904 system.
"""

from __future__ import annotations

import datetime as dt
import io
import re
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Mapping, Sequence

from autorag.engine import excel_source
from autorag.engine.source_rows import Broken, Place, Question, ReadError, Table, TextBlock, finish_table
from autorag.engine.text_source import file_bytes


@dataclass(frozen=True)
class SheetInfo:
    name: str
    hidden: bool
    read: bool
    hidden_rows: tuple[int, ...]
    hidden_columns: tuple[int, ...]


@dataclass(frozen=True)
class WorkbookRead:
    sheets: tuple[SheetInfo, ...]
    tables: tuple[Table, ...]
    texts: tuple[TextBlock, ...]
    notes: tuple[str, ...]
    fingerprint: str
    date_system: int


class _Sheet:
    def __init__(self) -> None:
        self.cells: dict[tuple[int, int], Any] = {}
        self.hidden_rows: set[int] = set()
        self.hidden_columns: set[int] = set()
        self.merged: list[tuple[int, int, int, int]] = []  # first row, first column, last row, last column
        self.summed: set[int] = set()


def _tag(element: ET.Element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def _serial(text: str, epoch: dt.datetime) -> Any:
    """A date or time cell from its serial number, without float."""
    number = Decimal(text)
    days = int(number)
    milliseconds = int(((number - days) * 86_400_000).to_integral_value())
    if number < 0:
        return Broken("date_before_the_start_of_the_date_system")
    if number < 1:
        return (dt.datetime.min + dt.timedelta(milliseconds=milliseconds)).time()
    if epoch.year == 1899:  # 1900 system: day 60 is the 29 February 1900 that never was
        if days == 60:
            return Broken("day_that_does_not_exist_29_february_1900")
        if days < 60:
            days += 1
    try:
        moment = epoch + dt.timedelta(days=days, milliseconds=milliseconds)
    except OverflowError:
        return Broken("date_out_of_range")
    return moment.date() if moment.time() == dt.time.min else moment


def _value(kind: str, raw: str | None, style: int, shared: Sequence[str], dates: set[int], durations: set[int],
           epoch: dt.datetime) -> Any:
    if raw is None:
        return None
    try:
        if kind == "s":
            return str(shared[int(raw)])
        if kind in ("str", "inlineStr"):
            return raw
        if kind == "b":
            return raw.strip() == "1"
        if kind == "e":
            return Broken("error_value_in_the_cell")
        if raw.strip() == "":
            return None
        if kind == "d":
            moment = dt.datetime.fromisoformat(raw.rstrip("Z"))
            return moment.date() if moment.time() == dt.time.min else moment
        number = Decimal(raw.strip())
        if not number.is_finite():
            return Broken("not_a_number")
        if style in dates and style not in durations:
            return _serial(raw.strip(), epoch)
        return number
    except (ValueError, InvalidOperation, IndexError):
        return Broken("cell_unreadable")


def _read_sheet(archive: zipfile.ZipFile, path: str, book: Any, shared: Sequence[str], max_rows: int,
                max_columns: int) -> _Sheet:
    from openpyxl.utils.cell import column_index_from_string, range_boundaries

    sheet = _Sheet()
    dates, durations = set(book._date_formats), set(book._timedelta_formats)
    row_number = column_number = 0
    with archive.open(path) as stream:
        for event, element in ET.iterparse(stream, events=("start", "end")):
            tag = _tag(element)
            if event == "start":
                if tag == "row":
                    row_number = int(element.get("r") or row_number + 1)
                    column_number = 0
                continue
            if tag == "c":
                reference = element.get("r") or ""
                letters = reference.rstrip("0123456789")
                column_number = column_index_from_string(letters) if letters else column_number + 1
                formula = raw = None
                has_formula = False
                for child in element:
                    name = _tag(child)
                    if name == "f":
                        has_formula, formula = True, child.text
                    elif name == "v":
                        raw = child.text or ""
                    elif name == "is":
                        raw = "".join(part.text or "" for part in child.iter() if _tag(part) == "t")
                kind = element.get("t") or "n"
                if has_formula and (raw is None or raw == "" and kind != "str"):
                    value: Any = Broken("formula_no_stored_value")
                else:
                    value = _value(kind, raw, int(element.get("s") or 0), shared, dates, durations, book.epoch)
                if value is not None and value != "":
                    if row_number > max_rows or column_number > max_columns:
                        raise ReadError("size_limit_exceeded")
                    sheet.cells[(row_number, column_number)] = value
                    if formula:
                        match = excel_source._SUM_DOWN.match("=" + formula)
                        if match and match[1].upper() == match[2].upper() == letters.upper():
                            sheet.summed.add(row_number)
                element.clear()
            elif tag == "row":
                if element.get("hidden") in ("1", "true"):
                    sheet.hidden_rows.add(row_number)
                element.clear()
            elif tag == "col" and element.get("hidden") in ("1", "true"):
                last = min(int(element.get("max")), 16384)
                sheet.hidden_columns.update(range(int(element.get("min")), last + 1))
            elif tag == "mergeCell" and element.get("ref"):
                first_column, first_row, last_column, last_row = range_boundaries(element.get("ref"))
                sheet.merged.append((first_row, first_column, last_row, last_column))
    return sheet


class _Grid:
    """The visible part of a sheet in its own row and column order."""

    def __init__(self, sheet: _Sheet, include_hidden: bool):
        skip_rows = set() if include_hidden else sheet.hidden_rows
        skip_columns = set() if include_hidden else sheet.hidden_columns
        self.cells = {key: value for key, value in sheet.cells.items()
                      if key[0] not in skip_rows and key[1] not in skip_columns}
        self.merged = sheet.merged
        occupied = set(self.cells)
        self.anchor: dict[tuple[int, int], tuple[int, int]] = {}
        for first_row, first_column, last_row, last_column in sheet.merged:
            if (first_row, first_column) not in self.cells:
                continue
            if (last_row - first_row + 1) * (last_column - first_column + 1) > 100_000:
                continue
            for row in range(first_row, last_row + 1):
                for column in range(first_column, last_column + 1):
                    if row not in skip_rows and column not in skip_columns:
                        self.anchor[(row, column)] = (first_row, first_column)
                        occupied.add((row, column))
        self.occupied = occupied
        # hidden lines do not separate tables: blocks are found in the order of what is visible
        rows = sorted({row for row, _column in occupied})
        columns = sorted({column for _row, column in occupied})
        self.row_index = self._visible_order(rows, skip_rows)
        self.column_index = self._visible_order(columns, skip_columns)

    @staticmethod
    def _visible_order(used: Sequence[int], skipped: set[int]) -> dict[int, int]:
        order, hidden_sorted, passed = {}, sorted(skipped), 0
        for number in used:
            while passed < len(hidden_sorted) and hidden_sorted[passed] < number:
                passed += 1
            order[number] = number - passed
        return order


def _groups(cells: list[tuple[int, int]], axis: int, order: Mapping[int, int]) -> list[list[tuple[int, int]]]:
    """Split at every completely empty line across the axis."""
    ordered = sorted(cells, key=lambda cell: cell[axis])
    groups: list[list[tuple[int, int]]] = []
    previous = None
    for cell in ordered:
        here = order[cell[axis]]
        if previous is None or here - previous > 1:
            groups.append([])
        groups[-1].append(cell)
        previous = here
    return groups


def _blocks(grid: _Grid, cells: list[tuple[int, int]], titles: list[list[tuple[int, int]]]) -> list[list[tuple[int, int]]]:
    """Tables under each other and beside each other: cut at empty rows and columns until nothing separates."""
    for axis, order in ((0, grid.row_index), (1, grid.column_index)):
        parts = _groups(cells, axis, order)
        if len(parts) > 1:
            return [block for part in parts for block in _blocks(grid, part, titles)]
    rows = sorted({row for row, _column in cells})
    if len(rows) > 1 and len({column for _row, column in cells}) > 1:
        top = [cell for cell in cells if cell[0] == rows[0]]
        written = [cell for cell in top if cell in grid.cells]
        # one text alone above a wider table is a title, not a line of names
        if len(written) == 1 and isinstance(grid.cells[written[0]], str) \
                and written[0][1] == min(column for _row, column in cells) \
                and not any(grid.anchor.get(cell, cell)[0] != cell[0] for cell in cells if cell[0] == rows[1]):
            titles.append(written)
            return _blocks(grid, [cell for cell in cells if cell[0] != rows[0]], titles)
    return [cells]


def _bounds(cells: Sequence[tuple[int, int]]) -> tuple[int, int, int, int]:
    return (min(c[0] for c in cells), min(c[1] for c in cells), max(c[0] for c in cells), max(c[1] for c in cells))


def _a1(bounds: tuple[int, int, int, int]) -> str:
    from openpyxl.utils.cell import get_column_letter

    return f"{get_column_letter(bounds[1])}{bounds[0]}:{get_column_letter(bounds[3])}{bounds[2]}"


def _words_only(value: Any) -> bool:
    return isinstance(value, str) and not excel_source._looks_number(value) and not excel_source._is_date(value)


def _header_lines(grid: _Grid, rows: Sequence[int], columns: Sequence[int]) -> tuple[int, int, str]:
    """(certain or assumed header lines, proposed lines, reason). Merged cells are certain; other shapes are asked."""
    lines = 1
    while lines < len(rows):
        inside = set(rows[:lines])
        down = any(first in inside and last >= rows[lines] for first, _fc, last, _lc in grid.merged)
        across = any(first == rows[lines - 1] and last_column > first_column
                     and first_column in columns for first, first_column, _lr, last_column in grid.merged)
        if not (down or across):
            break
        lines += 1
    first = [grid.cells.get((rows[0], column)) for column in columns]
    if any(value is not None and not _words_only(value) for value in first):
        return 0, 0, "no_line_of_names_found"
    if lines == 1 and len(rows) > 2:
        second = [grid.cells.get((rows[1], column)) for column in columns]
        below = [grid.cells.get((rows[2], column)) for column in columns]
        gaps = any(value is None for value in first) or len({str(v).casefold() for v in first}) < len(first)
        if gaps and all(_words_only(value) for value in second) and any(v is not None and not _words_only(v) for v in below):
            return 1, 2, "header_has_more_than_one_line"
    return lines, lines, "merged_header_lines_joined" if lines > 1 else ""


def _names(grid: _Grid, rows: Sequence[int], columns: Sequence[int], lines: int) -> tuple[list[str], bool]:
    from openpyxl.utils.cell import get_column_letter

    parts: list[list[str]] = [[] for _column in columns]
    for level, row in enumerate(rows[:lines]):
        carried = ""
        for index, column in enumerate(columns):
            value = grid.cells.get(grid.anchor.get((row, column), (row, column)))
            text = "" if value is None or isinstance(value, Broken) else str(value).strip()
            # an unmerged group name stands over the columns to its right
            if level < lines - 1 and (row, column) not in grid.anchor:
                carried = text or carried
                text = carried
            if text and (not parts[index] or parts[index][-1] != text):
                parts[index].append(text)
    unnamed = any(not item for item in parts)
    return [" / ".join(item) if item else f"column {get_column_letter(column)}"
            for item, column in zip(parts, columns)], unnamed


@dataclass
class _Found:
    name: str
    rows: list[int]
    columns: list[int]
    lines: int
    names: list[str]
    data: list[tuple[Place, list[Any]]]
    notes: list[str]
    questions: list[Question]
    bounds: tuple[int, int, int, int]


def _data(grid: _Grid, sheet: str, rows: Sequence[int], columns: Sequence[int]) -> list[tuple[Place, list[Any]]]:
    out = []
    for row in rows:
        values = [grid.cells.get((row, column)) for column in columns]
        if any(value is not None for value in values):
            out.append((Place(row=row, sheet=sheet), values))
    return out


def _sheet_tables(grid: _Grid, title: str, blocks: Sequence[list[tuple[int, int]]], choices: Mapping[str, Any],
                  texts: list[TextBlock]) -> list[_Found]:
    found: list[_Found] = []
    base = excel_source._safe_name(title, 1)

    def text_of(cells: Sequence[tuple[int, int]]) -> None:
        lines: dict[int, list[str]] = {}
        for row, column in sorted(cells):
            value = grid.cells.get((row, column))
            if value is not None and not isinstance(value, Broken):
                lines.setdefault(row, []).append(str(value))
        if lines:
            texts.append(TextBlock("\n".join(" ".join(line) for _row, line in sorted(lines.items())),
                                   Place(row=min(lines), column=min(c for _r, c in cells), sheet=title)))

    for block in sorted(blocks, key=_bounds):
        bounds = _bounds(block)
        rows = sorted({row for row, _column in block})
        columns = sorted({column for _row, column in block})
        written = [cell for cell in block if cell in grid.cells]
        typed = any(not _words_only(grid.cells[cell]) for cell in written)
        above = next((item for item in reversed(found) if item.columns[0] <= columns[0] and columns[-1] <= item.columns[-1]
                      and item.bounds[2] < bounds[0]), None)
        first = [grid.cells.get((rows[0], column)) for column in columns]
        headless = above is not None and any(value is not None and not _words_only(value) for value in first) \
            and len(columns) > 1
        wide = max(sum(1 for cell in written if cell[0] == row) for row in rows) > 1
        if headless:
            key = f"table:{above.name}:continues"
            answer = (choices.get(above.name) or {}).get("continues")
            if answer == "yes":
                above.data.extend(_data(grid, title, rows, above.columns))
                above.bounds = (above.bounds[0], above.bounds[1], bounds[2], above.bounds[3])
                above.notes.append("rows_below_an_empty_line_joined")
                continue
            if answer != "no":
                above.questions.append(Question(key, "rows_below_an_empty_line_may_belong_to_this_table", ("yes", "no")))
                above.notes.append("separated_rows_need_confirmation")
        elif len(rows) < 2 or not wide or not typed and len(columns) < 2:
            text_of(block)
            continue
        name = base if not found else f"{base}_{len(found) + 1}"
        chosen = choices.get(name) or {}
        lines, proposed, reason = _header_lines(grid, rows, columns)
        notes, questions = ([reason] if reason else []), []
        if chosen.get("header_lines") is not None:
            lines = min(max(int(chosen["header_lines"]), 0), len(rows))
        elif proposed != lines or reason == "no_line_of_names_found":
            questions.append(Question(f"table:{name}:header_lines", reason,
                                      tuple(dict.fromkeys((str(proposed), "1" if proposed != 1 else "0")))))
        if chosen.get("header_lines") is None and proposed > lines:
            lines = proposed  # shown as proposed; nothing is delivered before the answer
        names, unnamed = _names(grid, rows, columns, lines)
        if unnamed and lines:
            notes.append("column_without_a_name")
        found.append(_Found(name, rows, columns, lines, names, _data(grid, title, rows[lines:], columns), notes,
                            questions, bounds))
    return found


def read_workbook(path: str | Path | bytes, *, max_bytes: int, max_unpacked_bytes: int, max_rows: int, max_columns: int,
                  total_words: Sequence[str], choices: Mapping[str, Any] | None = None) -> WorkbookRead:
    """choices: hidden_sheets [names to include], hidden_lines [sheets whose hidden rows and columns are included],
    regions {sheet: ["A1:C9"]}, tables {table name: {header_lines, totals, continues, columns{sheet column: {...}}}}."""
    from openpyxl import load_workbook
    from openpyxl.utils.cell import range_boundaries

    choices = dict(choices or {})
    content, fingerprint = file_bytes(path, max_bytes)
    table_choices = choices.get("tables") or {}
    infos: list[SheetInfo] = []
    tables: list[Table] = []
    texts: list[TextBlock] = []
    notes: list[str] = []
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            if sum(item.file_size for item in archive.infolist()) > max_unpacked_bytes:
                raise ReadError("size_limit_exceeded")
            book = load_workbook(io.BytesIO(content), read_only=True, data_only=True, keep_vba=False, keep_links=False)
            try:
                system = 1904 if book.epoch.year == 1904 else 1900
                for sheet in book.worksheets:
                    title = sheet.title
                    hidden = sheet.sheet_state != "visible"
                    wanted = not hidden or title in set(choices.get("hidden_sheets") or ())
                    if not wanted:
                        infos.append(SheetInfo(title, True, False, (), ()))
                        notes.append("hidden_sheet_not_included_until_chosen")
                        continue
                    raw = _read_sheet(archive, sheet._worksheet_path.lstrip("/"), book, sheet._shared_strings,
                                      max_rows, max_columns)
                    include = title in set(choices.get("hidden_lines") or ())
                    infos.append(SheetInfo(title, hidden, True, tuple(sorted(raw.hidden_rows)),
                                           tuple(sorted(raw.hidden_columns))))
                    if not include and any(key[0] in raw.hidden_rows or key[1] in raw.hidden_columns for key in raw.cells):
                        notes.append("hidden_rows_or_columns_not_included_until_chosen")
                    grid = _Grid(raw, include)
                    if not grid.occupied:
                        continue
                    titles: list[list[tuple[int, int]]] = []
                    regions = (choices.get("regions") or {}).get(title)
                    if regions:
                        blocks, used = [], set()
                        for region in regions:
                            c1, r1, c2, r2 = range_boundaries(region)
                            block = [cell for cell in grid.occupied if r1 <= cell[0] <= r2 and c1 <= cell[1] <= c2]
                            if block:
                                blocks.append(block)
                                used.update(block)
                        rest = [cell for cell in grid.occupied if cell not in used]
                        titles = [rest] if rest else []
                    else:
                        blocks = _blocks(grid, sorted(grid.occupied), titles)
                    found = _sheet_tables(grid, title, blocks, table_choices, texts)
                    for cells in titles:
                        for row in sorted({cell[0] for cell in cells}):
                            line = [str(grid.cells[cell]) for cell in sorted(cells)
                                    if cell[0] == row and cell in grid.cells and not isinstance(grid.cells[cell], Broken)]
                            if line:
                                texts.append(TextBlock(" ".join(line), Place(row=row, sheet=title)))
                    existing = {table.name for table in tables}
                    for item in found:
                        name = item.name
                        while name in existing:
                            name += "_b"
                        existing.add(name)
                        chosen = dict(table_choices.get(name) or {})
                        tables.append(finish_table(name=name, header=item.names, data=item.data, positions=item.columns,
                                                   place=Place(row=item.bounds[0], column=item.bounds[1], sheet=title),
                                                   region=_a1(item.bounds), choices=chosen, words=total_words,
                                                   summed=raw.summed, notes=item.notes, questions=item.questions))
            finally:
                book.close()
    except ReadError:
        raise
    except Exception as exc:
        raise ReadError("workbook_unreadable") from exc
    if any(isinstance(value, Broken) and value.reason == "formula_no_stored_value"
           for table in tables for _place, row in table.raw_rows() for value in row):
        notes.append("uncached_formula_has_no_value")
    order = {info.name: index for index, info in enumerate(infos)}
    texts.sort(key=lambda block: (order.get(block.place.sheet, 0), block.place.row or 0, block.place.column or 0))
    return WorkbookRead(tuple(infos), tuple(tables), tuple(texts), tuple(dict.fromkeys(notes)), fingerprint, system)
