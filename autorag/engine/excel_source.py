"""Conservative spreadsheet proposals and atomic SQLite materialization."""

from __future__ import annotations

import contextlib
import contextlib
import csv
import hashlib
import io
import json
import math
import os
import re
import sqlite3
import tempfile
import threading
import zipfile
import xml.etree.ElementTree as ET
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Collection, Mapping, Sequence


class WorkbookReadError(ValueError):
    """The selected spreadsheet could not be read safely."""


_REFRESH_LOCKS: dict[str, threading.Lock] = {}
_REFRESH_LOCKS_GUARD = threading.Lock()


def managed_refresh_lock(database: str | Path) -> threading.Lock:
    key = str(Path(database).resolve())
    with _REFRESH_LOCKS_GUARD:
        if key not in _REFRESH_LOCKS:
            _REFRESH_LOCKS[key] = threading.Lock()
        return _REFRESH_LOCKS[key]


def _snapshot(path: Path) -> tuple[bytes, dict[str, Any]]:
    try:
        before = path.stat()
        content = path.read_bytes()
        after = path.stat()
    except FileNotFoundError as exc:
        raise WorkbookReadError("UI-SOURCE-EXCEL-MISSING") from exc
    except PermissionError as exc:
        raise WorkbookReadError("UI-SOURCE-EXCEL-LOCKED") from exc
    except OSError as exc:
        raise WorkbookReadError("UI-SOURCE-EXCEL-UNREADABLE") from exc
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise WorkbookReadError("UI-SOURCE-EXCEL-CHANGED-DURING-READ")
    return content, {"size": len(content), "mtime_ns": after.st_mtime_ns,
                     "sha256": hashlib.sha256(content).hexdigest()}


def _safe_name(value: Any, index: int) -> str:
    name = re.sub(r"[^A-Za-z0-9_]+", "_", str(value or "").strip()).strip("_")
    if not name:
        name = "column_" + str(index)
    if name[0].isdigit():
        name = "column_" + name
    return name


_SUM_DOWN = re.compile(r"^=\s*(?:SUM|SUBTOTAL)\((?:\d+\s*,)?\$?([A-Z]+)\$?\d+:\$?([A-Z]+)\$?\d+\)$", re.IGNORECASE)
_ISO_DATE = re.compile(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})")
_OTHER_DATE = re.compile(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})")
_NUMBER_FORMATS = ("period_decimal", "comma_decimal")
_DATE_FORMATS = ("day_first", "month_first")
_BLOCKING = {"UI-SOURCE-EXCEL-MIXED-TYPES", "UI-SOURCE-EXCEL-FORMULA-NO-RESULT"}  # no figure from such a column


def _filled(value: Any) -> bool:
    return value is not None and bool(str(value).strip())


def _csv_delimiter(text: str) -> str:
    lines = [line for line in text[:65536].splitlines() if line.strip()][:200]
    best: tuple[float, int, str] | None = None
    for delimiter in (",", ";", "\t", "|"):
        widths = [len(row) for row in csv.reader(lines, delimiter=delimiter) if row]
        if not widths:
            continue
        modal = max(set(widths), key=widths.count)
        if modal < 2:
            continue
        score = (widths.count(modal) / len(widths), modal, delimiter)
        if best is None or score[:2] > best[:2]:
            best = score
    if best is None or best[0] < 0.8:
        raise WorkbookReadError("UI-SOURCE-EXCEL-SEPARATOR-UNCLEAR")
    return best[2]


def _csv_rows(content: bytes, delimiter: str | None = None) -> tuple[str, list[list[str]]]:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise WorkbookReadError("UI-SOURCE-EXCEL-ENCODING-UNCLEAR") from exc
    delimiter = delimiter or _csv_delimiter(text)
    return delimiter, list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))


def _hidden_dimensions(content: bytes, sheet: Any) -> tuple[set[int], set[int], list[str]]:
    path = str(getattr(sheet, "_worksheet_path", "")).lstrip("/")
    if not path:
        return set(), set(), []
    hidden_rows: set[int] = set()
    hidden_columns: set[int] = set()
    merged_ranges: list[str] = []
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive, archive.open(path) as stream:
            for _event, item in ET.iterparse(stream):
                tag = item.tag.rsplit("}", 1)[-1]
                hidden = str(item.attrib.get("hidden") or "").casefold() in {"1", "true"}
                if tag == "row":
                    if hidden and str(item.attrib.get("r") or "").isdigit():
                        hidden_rows.add(int(item.attrib["r"]))
                    item.clear()
                elif tag == "col" and hidden:
                    first, last = int(item.attrib["min"]), int(item.attrib["max"])
                    hidden_columns.update(range(first, last + 1))
                elif tag == "mergeCell" and item.attrib.get("ref"):
                    merged_ranges.append(str(item.attrib["ref"]))
    except (KeyError, ValueError, OSError, ET.ParseError, zipfile.BadZipFile):
        raise WorkbookReadError("UI-SOURCE-EXCEL-UNREADABLE")
    return hidden_rows, hidden_columns, merged_ranges


def _number_value(value: Any, number_format: str) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    number = _number_decimal(value, number_format)
    try:
        parsed = float(number)
    except OverflowError as exc:
        raise WorkbookReadError("UI-SOURCE-EXCEL-NUMBER-FORMAT-INVALID") from exc
    if not math.isfinite(parsed):
        raise WorkbookReadError("UI-SOURCE-EXCEL-NUMBER-FORMAT-INVALID")
    return parsed


def _number_decimal(value: Any, number_format: str) -> Decimal:
    """The exact number a text holds, never over float."""
    original = str(value).strip()
    # Arabic writes its own marks for the decimal and the thousands: they say which is which
    original = original.replace("\u066c", "").replace("\u066b", "," if number_format == "comma_decimal" else ".")
    text = original.replace(" ", "").replace("\u00a0", "")
    text = re.sub(r"^([+-]?)[$\u20ac\u00a3\u00a5]", r"\1", text)
    text = re.sub(r"[$\u20ac\u00a3\u00a5]$", "", text)
    if number_format == "period_decimal":
        if not re.fullmatch(r"[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?", text):
            raise WorkbookReadError("UI-SOURCE-EXCEL-NUMBER-FORMAT-INVALID")
        text = text.replace(",", "")
    elif number_format == "comma_decimal":
        if not re.fullmatch(r"[+-]?(?:\d+|\d{1,3}(?:\.\d{3})+)(?:,\d+)?", text):
            raise WorkbookReadError("UI-SOURCE-EXCEL-NUMBER-FORMAT-INVALID")
        text = text.replace(".", "").replace(",", ".")
    elif re.search(r"[,.]|[$\u20ac\u00a3\u00a5]", original):
        raise WorkbookReadError("UI-SOURCE-EXCEL-NUMBER-FORMAT-REQUIRED")
    elif not re.fullmatch(r"[+-]?\d+", text):
        raise WorkbookReadError("UI-SOURCE-EXCEL-NUMBER-FORMAT-INVALID")
    try:
        number = Decimal(text)
    except InvalidOperation as exc:
        raise WorkbookReadError("UI-SOURCE-EXCEL-NUMBER-FORMAT-INVALID") from exc
    if not number.is_finite():
        raise WorkbookReadError("UI-SOURCE-EXCEL-NUMBER-FORMAT-INVALID")
    return number


def _date_value(value: Any, date_format: str) -> str:
    """One stored form (YYYY-MM-DD, with a time only when the cell has one), so periods compare correctly."""
    if isinstance(value, datetime):
        return value.date().isoformat() if value.time() == value.time().min else value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    match = _ISO_DATE.fullmatch(text)
    if match:
        year, month, day = (int(part) for part in match.groups())
    else:
        match = _OTHER_DATE.fullmatch(text)
        if not match:
            raise WorkbookReadError("UI-SOURCE-EXCEL-DATE-INVALID")
        if date_format not in _DATE_FORMATS:
            raise WorkbookReadError("UI-SOURCE-EXCEL-DATE-FORMAT-REQUIRED")
        first, second, year = (int(part) for part in match.groups())
        day, month = (first, second) if date_format == "day_first" else (second, first)
    try:
        return date(year, month, day).isoformat()
    except ValueError as exc:
        raise WorkbookReadError("UI-SOURCE-EXCEL-DATE-INVALID") from exc


def _formats_that_fit(texts: Sequence[str], formats: Sequence[str]) -> list[str]:
    fits = []
    for name in formats:
        try:
            for text in texts:
                _number_value(text, name)
        except WorkbookReadError:
            continue
        fits.append(name)
    return fits


def _looks_number(value: Any) -> bool:
    if isinstance(value, (int, float)):
        return True
    return bool(_formats_that_fit([str(value)], _NUMBER_FORMATS))


def _type_and_reason(values: Sequence[Any], formulas_without_values: bool) -> tuple[str, str, bool, str]:
    """(type, reason, the admin must look at the format, proposed format). A doubtful reading is never chosen."""
    if formulas_without_values:
        return "text", "UI-SOURCE-EXCEL-FORMULA-NO-RESULT", False, ""
    nonempty = [value for value in values if _filled(value)]
    if not nonempty:
        return "text", "", False, ""
    texts = [value.strip() for value in nonempty if isinstance(value, str)]
    if not texts:
        if all(isinstance(value, (date, datetime)) for value in nonempty):
            return "date", "", False, ""
        if all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in nonempty):
            return "number", "", False, ""
        return "text", "UI-SOURCE-EXCEL-MIXED-TYPES", False, ""
    if len(texts) != len(nonempty):
        return "text", "UI-SOURCE-EXCEL-MIXED-TYPES", False, ""
    if all(_ISO_DATE.fullmatch(text) or _OTHER_DATE.fullmatch(text) for text in texts):
        others = [match for match in (_OTHER_DATE.fullmatch(text) for text in texts) if match]
        if not others:
            return "date", "UI-SOURCE-EXCEL-DATE-TEXT-REVIEW", False, ""
        day_first = any(int(match[1]) > 12 for match in others)
        month_first = any(int(match[2]) > 12 for match in others)
        if day_first != month_first:
            return "date", "UI-SOURCE-EXCEL-DATE-TEXT-REVIEW", True, "day_first" if day_first else "month_first"
        return "text", "UI-SOURCE-EXCEL-DATE-TEXT-REVIEW", True, ""
    if any(re.match(r"[+-]?0\d", text) for text in texts):
        return "text", "", False, ""  # codes such as 007 stay text
    fits = _formats_that_fit(texts, _NUMBER_FORMATS)
    if fits:
        if not any(re.search(r"[,.$\u20ac\u00a3\u00a5]", text) for text in texts):
            return "number", "", False, ""
        if len(fits) == 1:
            return "number", "UI-SOURCE-EXCEL-NUMBER-FORMAT-REVIEW", True, fits[0]
        return "text", "UI-SOURCE-EXCEL-NUMBER-FORMAT-REVIEW", True, ""
    if sum(_looks_number(text) for text in texts) * 2 >= len(texts):
        return "text", "UI-SOURCE-EXCEL-MIXED-TYPES", False, ""
    return "text", "", False, ""


def _header_index(rows: Sequence[tuple[int, list[Any]]]) -> int:
    """Index of the row of column names: the first wide row of words among the first rows (titles above it are skipped)."""
    counts = [sum(_filled(value) for value in row) for _number, row in rows[:200]]
    widest = max(counts)
    wanted = max(2, math.ceil(widest * 0.6)) if widest >= 2 else 1
    for index, (_number, row) in enumerate(rows[:20]):
        if counts[index] >= wanted and not any(_filled(value) and (not isinstance(value, str) or _looks_number(value))
                                               for value in row):
            return index
    return 0


def _label(value: Any, words: Collection[str]) -> str:
    """"exact" when the cell says only a total word, "loose" when a short text starts or ends with one, else ""."""
    if not isinstance(value, str) or not value.strip():
        return ""
    text = " ".join(re.split(r"[\s_-]+", value.strip().rstrip(":").strip().casefold()))
    known = {" ".join(re.split(r"[\s_-]+", str(word).casefold())) for word in words}
    if text in known:
        return "exact"
    if len(text.split()) <= 5 and any(text.startswith(word + " ") or text.endswith(" " + word) for word in known):
        return "loose"
    return ""


def _is_date(value: Any) -> bool:
    if isinstance(value, (date, datetime)):
        return True
    return isinstance(value, str) and bool(_ISO_DATE.match(value.strip()) or _OTHER_DATE.match(value.strip()))


def _figure_columns(data: Sequence[tuple[int, list[Any]]], width: int, words: Collection[str]) -> dict[int, list[dict]]:
    """Columns of figures: per column the readings (row number -> value), two when the decimal sign is not clear.
    Running row numbers and codes with a leading zero are no figures."""
    found: dict[int, list[dict]] = {}
    records = {number for number, row in data  # rows with a date or a name: the numbering is judged on these
               if any(_is_date(value) or isinstance(value, str) and _filled(value) and not _label(value, words)
                      and not _looks_number(value) for value in row)}
    for offset in range(width):
        cells = [(number, row[offset]) for number, row in data
                 if _filled(row[offset]) and not _label(row[offset], words)]
        if not cells or any(_is_date(value) or (isinstance(value, str) and re.match(r"[+-]?0\d", value.strip()))
                            for _number, value in cells):
            continue
        readings = []
        for number_format in _NUMBER_FORMATS:
            values = {}
            for number, value in cells:
                if isinstance(value, bool):
                    continue
                try:
                    values[number] = _number_value(value, number_format)
                except WorkbookReadError:
                    pass
            readings.append(values)
        best = max(len(values) for values in readings)
        if best * 5 < len(cells) * 4:
            continue
        readings = [values for values in readings if len(values) == best]
        if len(readings) == 2 and readings[0] == readings[1]:
            readings.pop()
        steps = [value for number, value in readings[0].items() if not records or number in records]
        if len(steps) >= 3 and len(set(steps)) == len(steps) and sum(after - before == 1 for before, after in zip(steps, steps[1:])) * 5 >= (len(steps) - 1) * 4:
            continue
        found[offset] = readings
    return found


def _cells_key(cells: Sequence[Any]) -> str:
    return hashlib.sha256(json.dumps(["" if value is None else str(value) for value in cells]).encode("utf-8")).hexdigest()


def _total_rows(data: Sequence[tuple[int, list[Any]]], width: int, summed: set[int],
                words: Collection[str]) -> tuple[list[int], list[dict[str, Any]]]:
    """(rows that are certainly totals, rows the administrator must be asked about). The data decides: a row whose figures
    are the sum of the rows above (all, or since the last total) while its other cells are empty; a word only supports."""
    figures = _figure_columns(data, width, words)
    others = [offset for offset in range(width) if offset not in figures
              and any(_filled(row[offset]) for _number, row in data)]

    def bare(row: Sequence[Any]) -> bool:
        return not any(_is_date(value) for value in row) and all(
            not _filled(row[offset]) or _label(row[offset], words) for offset in others)

    # empty key cells say something only where the key cells are normally filled
    keyed = bool(others) and sum(bare(row) for _number, row in data) * 2 <= len(data)
    certain: list[int] = []
    doubt: list[dict[str, Any]] = []
    sums: dict[tuple[str, int, int], list[float]] = {}  # (scope, column, reading) -> [sum, rows]
    for number, row in data:
        labels = {_label(value, words) for value in row} - {""}
        empty_keys = keyed and bare(row)
        own = [offset for offset, readings in figures.items() if any(number in values for values in readings)]
        some = every = strong = False
        for scope in ("group", "all"):
            hits = []
            for offset in own:
                matched = 0
                for index, values in enumerate(figures[offset]):
                    total, rows = sums.get((scope, offset, index), (0.0, 0))
                    if number in values and rows and abs(total) > 1e-9 and abs(values[number] - total) <= max(1e-6, abs(total) * 1e-9):
                        matched = max(matched, rows)
                hits.append(matched)
            some = some or any(hits)
            every = every or bool(hits) and all(hits)
            strong = strong or bool(hits) and all(hit >= 2 for hit in hits)
        formula = number in summed
        sure = ((empty_keys and (formula or strong or bool(labels) and some))
                or (not others and bool(labels) and some))
        ask = not sure and (formula or "exact" in labels or strong or bool(labels) and (some or bare(row))
                            or empty_keys and bool(own))
        if sure:
            certain.append(number)
        elif ask:
            doubt.append({"row": number, "aside": bool(labels) or bare(row),
                          "total_key": _cells_key([row[offset] for offset in range(width) if offset not in figures]),
                          "record_key": _cells_key(row)})
        if sure or (ask and (labels or bare(row))):
            for key in [key for key in sums if key[0] == "group"]:
                del sums[key]
            continue
        for offset, readings in figures.items():
            for index, values in enumerate(readings):
                if number in values:
                    for scope in ("group", "all"):
                        entry = sums.setdefault((scope, offset, index), [0.0, 0])
                        entry[0] += values[number]
                        entry[1] += 1
    return certain, doubt


def _xlsx_sheets(content: bytes, max_rows: int, max_columns: int) -> tuple[list[dict[str, Any]], list[str]]:
    """Every visible sheet in one pass: stored values, rows whose cell sums its own column, formulas without a result."""
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    try:
        formulas = load_workbook(io.BytesIO(content), read_only=True, data_only=False, keep_vba=False)
        values_book = load_workbook(io.BytesIO(content), read_only=True, data_only=True, keep_vba=False)
    except Exception as exc:
        raise WorkbookReadError("UI-SOURCE-EXCEL-UNREADABLE") from exc
    sheets: list[dict[str, Any]] = []
    hidden_sheets: list[str] = []
    try:
        for sheet in formulas.worksheets:
            if sheet.sheet_state != "visible":
                hidden_sheets.append(sheet.title)
                continue
            value_sheet = values_book[sheet.title]
            hidden_rows, hidden_columns, merged = _hidden_dimensions(content, sheet)
            sheet.reset_dimensions()
            value_sheet.reset_dimensions()
            rows: list[list[Any]] = []
            uncached: set[tuple[int, int]] = set()
            summed: set[int] = set()
            width = 0
            pairs = zip(sheet.iter_rows(values_only=True), value_sheet.iter_rows(values_only=True))
            for number, (formula_row, value_row) in enumerate(pairs, start=1):
                row = list(value_row)
                for column, cell in enumerate(formula_row, start=1):
                    if isinstance(cell, str) and cell.startswith("="):
                        match = _SUM_DOWN.match(cell)
                        if match and match[1].upper() == match[2].upper() == get_column_letter(column):
                            summed.add(number)
                        if column > len(row) or row[column - 1] is None:
                            uncached.add((number, column))
                if any(value is not None for value in formula_row):
                    if number > max_rows or len(formula_row) > max_columns:
                        raise WorkbookReadError("UI-SOURCE-EXCEL-LIMIT")
                    width = max(width, len(formula_row))
                rows.append(row)
            sheets.append({"title": sheet.title, "rows": rows, "width": width, "uncached": uncached, "summed": summed,
                           "hidden_rows": hidden_rows, "hidden_columns": hidden_columns, "merged": merged})
    except WorkbookReadError:
        raise
    except Exception as exc:
        raise WorkbookReadError("UI-SOURCE-EXCEL-UNREADABLE") from exc
    finally:
        formulas.close()
        values_book.close()
    return sheets, hidden_sheets


def _shown(row: Sequence[Any]) -> list[str]:
    """A preview row as text (the page and its state hold no date objects)."""
    return ["" if value is None else _date_value(value, "") if isinstance(value, (date, datetime)) else str(value)
            for value in row]


def _masked(row: Sequence[Any], hidden: Mapping[int, str]) -> list[str]:
    return [hidden[i] if i in hidden and text else text for i, text in enumerate(_shown(row))]


def _propose_table(sheet: Mapping[str, Any], name: str, preview_rows: int, words: Collection[str],
                   mask: Callable[[str, list[Any]], str] | None = None) -> dict[str, Any] | None:
    from openpyxl.utils import range_boundaries

    visible = [c for c in range(1, sheet["width"] + 1) if c not in sheet["hidden_columns"]]
    populated = []
    for number, raw in enumerate(sheet["rows"], start=1):
        if number in sheet["hidden_rows"]:
            continue
        row = [raw[c - 1] if c <= len(raw) else None for c in visible]
        if any(_filled(value) for value in row) or any((number, c) in sheet["uncached"] for c in visible):
            populated.append((number, row))
    if not populated:
        return None
    start = _header_index(populated)
    header_row, header_values = populated[start]
    data = populated[start + 1:]
    if any(range_boundaries(ref)[3] >= header_row for ref in sheet["merged"]):
        raise WorkbookReadError("UI-SOURCE-EXCEL-MERGED-CELLS")
    formula_rows = sheet["summed"]
    totals, doubt = _total_rows(data, len(visible), formula_rows, words)
    total_set = set(totals) | {item["row"] for item in doubt if item["aside"]}
    plain = [(number, row) for number, row in data if number not in total_set]
    columns = []
    hidden: dict[int, str] = {}  # preview only: the text shown in the place of a personal value
    for offset, column_number in enumerate(visible):
        values = [row[offset] for _number, row in plain]
        uncached = any((number, column_number) in sheet["uncached"] for number, _row in plain)
        if not uncached and not _filled(header_values[offset]) and not any(_filled(value) for value in values):
            continue
        kind, reason, format_review, number_format = _type_and_reason(values, uncached)
        if mask is not None:
            said = mask(str(header_values[offset] or ""), values)
            if said:
                hidden[offset] = said

        columns.append({"name": _safe_name(header_values[offset], column_number), "type": kind, "reason": reason,
                        "format_review": format_review, "number_format": number_format, "source_column": column_number})
    by_number = dict(data)
    doubt = [{"row": item["row"], "shown": _masked(by_number[item["row"]], hidden), "total_key": item["total_key"],
              "record_key": item["record_key"]} for item in doubt]
    return {"name": name, "total_doubt": doubt, "sheet": sheet["title"],
            "range": f"rows {header_row}-{populated[-1][0]}, columns 1-{sheet['width']}", "header_row": header_row,
            "total_row": None, "total_candidate": totals[0] if totals else None, "total_rows": totals,
            "columns": columns, "hidden_rows": sorted(sheet["hidden_rows"]),
            "preview_first": [_masked(row, hidden) for _number, row in data[:preview_rows]],
            "preview_last": [_masked(row, hidden) for _number, row in data[-preview_rows:]]}


def propose_workbook(path: str | Path, *, max_rows: int, max_columns: int, max_bytes: int, preview_rows: int,
                     total_words: Collection[str], mask: Callable[[str, list[Any]], str] | None = None) -> dict[str, Any]:
    """Read one xlsx/csv snapshot and propose visible sheets, ranges, headers, types and exclusions."""
    source = Path(path)
    try:
        if source.stat().st_size > max_bytes:
            raise WorkbookReadError("UI-SOURCE-EXCEL-TOO-LARGE")
    except FileNotFoundError as exc:
        raise WorkbookReadError("UI-SOURCE-EXCEL-MISSING") from exc
    except PermissionError as exc:
        raise WorkbookReadError("UI-SOURCE-EXCEL-LOCKED") from exc
    except OSError as exc:
        raise WorkbookReadError("UI-SOURCE-EXCEL-UNREADABLE") from exc
    content, fingerprint = _snapshot(source)
    if len(content) > max_bytes:
        raise WorkbookReadError("UI-SOURCE-EXCEL-TOO-LARGE")
    suffix = source.suffix.casefold()
    tables: list[dict[str, Any]] = []
    hidden_sheets: list[str] = []
    hidden_rows: list[str] = []
    hidden_columns: list[str] = []
    if suffix == ".csv":
        delimiter, rows = _csv_rows(content)
        width = max((len(row) for row in rows), default=0)
        if len(rows) > max_rows or width > max_columns:
            raise WorkbookReadError("UI-SOURCE-EXCEL-LIMIT")
        table = _propose_table({"title": source.stem, "rows": rows, "width": width, "uncached": set(), "summed": set(),
                                "hidden_rows": set(), "hidden_columns": set(), "merged": []}, source.stem, preview_rows, total_words, mask)
        if table is None:
            raise WorkbookReadError("UI-SOURCE-EXCEL-EMPTY")
        header_width = max((index + 1 for index, value in enumerate(rows[table["header_row"] - 1]) if value.strip()),
                           default=0)
        if any(any(value.strip() for value in row[header_width:]) for row in rows[table["header_row"]:]):
            raise WorkbookReadError("UI-SOURCE-EXCEL-SEPARATOR-UNCLEAR")  # more cells than column names: never dropped
        tables.append({**table, "delimiter": delimiter, "encoding": "utf-8-sig"})
    elif suffix in {".xlsx", ".xlsm"}:
        sheets, hidden_sheets = _xlsx_sheets(content, max_rows, max_columns)
        for sheet in sheets:
            hidden_rows.extend(f"{sheet['title']}:{index}" for index in sorted(sheet["hidden_rows"]))
            hidden_columns.extend(f"{sheet['title']}:{index}" for index in sorted(sheet["hidden_columns"]))
            table = _propose_table(sheet, _safe_name(sheet["title"], len(tables) + 1), preview_rows, total_words, mask)
            if table is not None:
                tables.append(table)
    else:
        raise WorkbookReadError("UI-SOURCE-EXCEL-FORMAT-UNSUPPORTED")
    if not tables:
        raise WorkbookReadError("UI-SOURCE-EXCEL-EMPTY")
    return {"file_name": source.name, "fingerprint": fingerprint, "tables": tables,
            "excluded_sheets": hidden_sheets, "excluded_rows": hidden_rows, "excluded_columns": hidden_columns}


def _chosen_total_rows(choice: Mapping[str, Any]) -> list[int]:
    if not choice.get("exclude_total"):
        return []
    rows = choice.get("total_rows") or ([choice["total_row"]] if choice.get("total_row") else [])
    return [int(row) for row in rows]


def _title(rows: Sequence[Sequence[Any]], header_row: int, hidden: Collection[int]) -> str:
    """The title written above the header: the first visible row there that holds one text and nothing else; else ""."""
    for number, row in enumerate(rows[:header_row - 1], 1):
        filled = [value for value in row if _filled(value)]
        if number not in hidden and len(filled) == 1 and isinstance(filled[0], str):
            return filled[0].strip()
    return ""


def sheet_notes(content: bytes) -> dict[str, dict[str, Any]]:
    """What a sheet says beside its values, per visible sheet: {"above": [title lines], "formulas": {column: the formula as
    written}, "others": [columns with more than one shape of formula], "further": [(cell, column, formula) once for every
    further shape], "comments": [(cell, column, text)]}. Nothing is calculated: a formula is text."""
    from openpyxl import load_workbook

    book = load_workbook(io.BytesIO(content), data_only=False, keep_vba=False)
    found: dict[str, dict[str, Any]] = {}
    for sheet in book.worksheets:
        if sheet.sheet_state != "visible":
            continue
        hidden = {number for number, size in sheet.row_dimensions.items() if size.hidden}
        shut = {letter for letter, size in sheet.column_dimensions.items() if size.hidden}
        populated = [(cells[0].row, [cell.value for cell in cells]) for cells in sheet.iter_rows()
                     if cells and cells[0].row not in hidden and any(_filled(cell.value) for cell in cells)]
        if not populated:
            continue
        header_row, header = populated[_header_index(populated)]

        def column_of(cell: Any) -> str:
            at = cell.column - 1
            name = header[at] if at < len(header) else None
            return str(name).strip() if _filled(name) else cell.column_letter

        notes: dict[str, Any] = {"above": [" ".join(str(v).strip() for v in row if _filled(v))
                                           for number, row in populated if number < header_row],
                                 "formulas": {}, "others": [], "further": [], "comments": []}
        shapes: dict[str, set[str]] = {}
        formula_rows: dict[str, list[int]] = {}
        for cells in sheet.iter_rows():
            for cell in cells:
                if cell.row in hidden or getattr(cell, "column_letter", None) in shut:
                    continue
                if cell.comment is not None:
                    notes["comments"].append((cell.coordinate, column_of(cell), str(cell.comment.text).strip()))
                value = cell.value
                if cell.row <= header_row or not isinstance(value, str) or not value.startswith("="):
                    continue
                if _SUM_DOWN.match(value):  # a total line is its own cell passage, not a column formula
                    notes["further"].append((cell.coordinate, column_of(cell), value))
                    continue
                name, shape = column_of(cell), re.sub(r"(?<=[A-Z])\d+", "#", value)
                if name not in shapes:
                    shapes[name] = {shape}
                    notes["formulas"][name] = value
                    formula_rows[name] = [cell.row]
                elif shape in shapes[name]:
                    formula_rows[name].append(cell.row)
                elif shape not in shapes[name]:
                    shapes[name].add(shape)
                    notes["further"].append((cell.coordinate, name, value))
                    if name not in notes["others"]:
                        notes["others"].append(name)
        for name, rows in formula_rows.items():
            formula = notes["formulas"][name]
            span = f"rows {min(rows)}-{max(rows)}" if len(rows) > 1 else f"row {rows[0]}"
            notes["formulas"][name] = f"{formula} ({span})"
        found[sheet.title] = notes
    return found


def materialize_workbook(path: str | Path, destination: str | Path, proposal: Mapping[str, Any],
                         choices: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Write confirmed tables to a sibling temporary database and replace the managed file atomically."""
    source = Path(path)
    content, fingerprint = _snapshot(source)
    if fingerprint["sha256"] != (proposal.get("fingerprint") or {}).get("sha256"):  # the content, not the copy's time
        raise WorkbookReadError("UI-SOURCE-EXCEL-CHANGED-REVIEW")
    dest = Path(destination)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=dest.name, suffix=".tmp", dir=str(dest.parent))
    os.close(fd)
    temporary = Path(temp_name)
    try:
        if source.suffix.casefold() == ".csv":
            _delimiter, rows = _csv_rows(content, str(proposal["tables"][0]["delimiter"]))
            sheet_rows = {str(proposal["tables"][0]["sheet"]): rows}
        else:
            from openpyxl import load_workbook
            book = load_workbook(io.BytesIO(content), read_only=True, data_only=True, keep_vba=False)
            try:
                sheet_rows = {}
                for sheet in book.worksheets:
                    if sheet.sheet_state == "visible":
                        sheet.reset_dimensions()
                        sheet_rows[sheet.title] = [list(row) for row in sheet.iter_rows(values_only=True)]
            finally:
                book.close()
        with contextlib.closing(sqlite3.connect(temporary)) as db:
            created_tables: set[str] = set()
            sheets: dict[str, dict[str, Any]] = {}
            beside = {} if source.suffix.casefold() == ".csv" else sheet_notes(content)
            for table in proposal["tables"]:
                source_name = str(table["name"])
                if source_name not in choices:
                    continue
                choice = choices[source_name]
                name = _safe_name(choice.get("name") or source_name, len(created_tables) + 1)
                if name.casefold() in created_tables:
                    raise WorkbookReadError("UI-SOURCE-EXCEL-TABLE-NAMES")
                created_tables.add(name.casefold())
                header_row = int(choice["header_row"])
                data_source = sheet_rows[str(table["sheet"])]
                columns = list(choice["columns"])
                if header_row < 1 or header_row > len(data_source) or header_row in set(table.get("hidden_rows", ())):
                    raise WorkbookReadError("UI-SOURCE-EXCEL-HEADER-INVALID")
                if not columns:
                    raise WorkbookReadError("UI-SOURCE-EXCEL-COLUMN-NAMES")
                header_values = data_source[header_row - 1]
                indices = [int(column["source_column"]) - 1 if "source_column" in column else index
                           for index, column in enumerate(columns)]
                names = [_safe_name(header_values[i] if i < len(header_values) else "", i + 1) for i in indices]
                if len({item.casefold() for item in names}) != len(names):
                    raise WorkbookReadError("UI-SOURCE-EXCEL-COLUMN-NAMES")
                total_rows = set(_chosen_total_rows(choice))
                if any(row <= header_row or row > len(data_source) for row in total_rows):
                    raise WorkbookReadError("UI-SOURCE-EXCEL-TOTAL-ROW-INVALID")
                kept = {int(row) for row in choice.get("kept_rows") or ()}
                asked = {item["row"] for item in table.get("total_doubt") or () if item["row"] > header_row}
                if asked - total_rows - kept:
                    raise WorkbookReadError("UI-SOURCE-EXCEL-TOTAL-ASK")  # nothing is counted before the answer
                if kept & total_rows:
                    raise WorkbookReadError("UI-SOURCE-EXCEL-TOTAL-ROW-INVALID")
                skipped = total_rows | {int(row) for row in table.get("hidden_rows", ())}
                selected_rows = []
                for number in range(header_row + 1, len(data_source) + 1):
                    if number in skipped:
                        continue
                    raw = data_source[number - 1]
                    picked = [raw[i] if i < len(raw) else None for i in indices]
                    if any(_filled(value) for value in picked):
                        selected_rows.append(picked)
                definitions = []
                for position, column in enumerate(columns):
                    kind = "text" if column.get("reason") in _BLOCKING else str(column.get("type") or "text")
                    number_format = str(column.get("number_format") or "")
                    whole = True
                    for picked in selected_rows:
                        value = picked[position]
                        if not _filled(value):
                            picked[position] = None
                        elif kind == "number":
                            parsed = _number_value(value, number_format)
                            whole = whole and parsed.is_integer()
                            picked[position] = parsed
                        elif kind == "date":
                            picked[position] = _date_value(value, number_format)
                        elif isinstance(value, (date, datetime)):
                            picked[position] = _date_value(value, "")
                        else:
                            picked[position] = str(value)
                    sql_type = {"number": "INTEGER" if whole else "REAL", "date": "DATE"}.get(kind, "TEXT")
                    definitions.append('"' + names[position].replace('"', '""') + '" ' + sql_type)
                sheets[name] = {"sheet": str(table["sheet"]),
                                "title": _title(data_source, header_row, set(table.get("hidden_rows", ()))),
                                **beside.get(str(table["sheet"]), {})}
                quoted_table = '"' + name.replace('"', '""') + '"'
                db.execute(f"CREATE TABLE {quoted_table} ({','.join(definitions)})")
                db.executemany(f"INSERT INTO {quoted_table} VALUES ({','.join('?' for _ in names)})", selected_rows)
            if not created_tables:
                raise WorkbookReadError("UI-SOURCE-EXCEL-EMPTY")
            db.commit()
        with temporary.open("rb+") as handle:
            os.fsync(handle.fileno())
        os.replace(temporary, dest)
    except Exception:
        try:
            temporary.unlink()
        except OSError:
            pass
        raise
    return {"file_name": source.name, "fingerprint": fingerprint, "read_at": datetime.now().astimezone().isoformat(),
            "tables": sheets}


def _structure_signature(proposal: Mapping[str, Any]) -> dict[str, Any]:
    """What must stay the same for a changed file to be read again without the admin."""
    return {"tables": [{"name": table["name"], "sheet": table["sheet"], "header_row": table["header_row"],
                        "delimiter": table.get("delimiter"),
                        "columns": [{"name": column.get("name"), "source_column": column.get("source_column"),
                                     "no_figure": column.get("reason") in _BLOCKING} for column in table["columns"]]}
                       for table in proposal["tables"]],
            "excluded_sheets": list(proposal.get("excluded_sheets", ())),
            "excluded_rows": list(proposal.get("excluded_rows", ())),
            "excluded_columns": list(proposal.get("excluded_columns", ()))}


def _total_answers(proposal: Mapping[str, Any], choices: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """What was decided about the total rows, in a form that still fits when the rows have moved."""
    answers = {}
    for table in proposal["tables"]:
        name = str(table["name"])
        if name not in choices:
            continue
        left = set(_chosen_total_rows(choices[name]))
        certain = set(table.get("total_rows") or ())
        doubt = list(table.get("total_doubt") or ())
        answers[name] = {"certain": len(certain), "certain_left_out": certain <= left, "left_out": len(left),
                         "by_hand": bool(left - certain - {item["row"] for item in doubt}),
                         "total": [item["total_key"] for item in doubt if item["row"] in left],
                         "record": [item["record_key"] for item in doubt if item["row"] not in left]}
    return answers


def _moved_choices(choices: Mapping[str, Any], answers: Mapping[str, Any],
                   proposal: Mapping[str, Any]) -> dict[str, Any] | None:
    """The choices for the changed file. None = the admin must look again: a row that may be a total and was not answered,
    fewer total rows than before, or a row the admin typed by hand (it cannot be found again)."""
    tables = {str(table["name"]): table for table in proposal["tables"]}
    moved: dict[str, Any] = {}
    for name, choice in choices.items():
        old, table = answers.get(name), tables.get(name)
        if old is None or table is None or old["by_hand"]:
            return None
        certain = list(table.get("total_rows") or ())
        if not old["certain_left_out"] and len(certain) != old["certain"]:
            return None
        left = certain if old["certain_left_out"] else []
        kept = []
        said_total, said_record = list(old["total"]), list(old["record"])
        for item in table.get("total_doubt") or ():
            if item["record_key"] in said_record:
                said_record.remove(item["record_key"])
                kept.append(item["row"])
            elif item["total_key"] in said_total:
                said_total.remove(item["total_key"])
                left.append(item["row"])
            else:
                return None
        if len(left) < old["left_out"]:
            return None
        moved[name] = {**choice, "exclude_total": bool(left), "total_rows": sorted(left), "total_row": None,
                       "kept_rows": kept}
    return moved


def _left_out(choices: Mapping[str, Any]) -> dict[str, list[int]]:
    return {name: _chosen_total_rows(choice) for name, choice in choices.items() if _chosen_total_rows(choice)}


def _metadata_path(database: Path) -> Path:
    return database.with_suffix(".source.json")


def _write_metadata(database: Path, metadata: Mapping[str, Any]) -> None:
    path = _metadata_path(database)
    fd, temp_name = tempfile.mkstemp(prefix=path.name, suffix=".tmp", dir=str(path.parent))
    os.close(fd)
    temporary = Path(temp_name)
    try:
        temporary.write_text(json.dumps(dict(metadata), ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, path)
    except Exception:
        try:
            temporary.unlink()
        except OSError:
            pass
        raise


def _publish_staged_files(staged: Sequence[tuple[Path, Path]]) -> None:
    records: list[dict[str, Any]] = []
    completed = False
    try:
        for temporary, destination in staged:
            backup = None
            had_destination = destination.exists()
            if had_destination:
                fd, backup_name = tempfile.mkstemp(prefix=destination.name, suffix=".backup", dir=str(destination.parent))
                os.close(fd)
                backup = Path(backup_name)
                backup.unlink()
            record = {"destination": destination, "backup": backup, "had_destination": had_destination,
                      "published": False}
            records.append(record)
            if had_destination:
                os.replace(destination, backup)
            os.replace(temporary, destination)
            record["published"] = True
        completed = True
    except Exception:
        for record in reversed(records):
            destination = record["destination"]
            backup = record["backup"]
            if record["published"] and destination.exists():
                destination.unlink()
            if record["had_destination"] and backup is not None and backup.exists():
                os.replace(backup, destination)
        raise
    finally:
        for temporary, _destination in staged:
            try:
                temporary.unlink()
            except OSError:
                pass
        for record in records:
            backup = record["backup"]
            if backup is not None and (completed or not backup.exists()):
                try:
                    backup.unlink()
                except OSError:
                    pass


def publish_workbook(path: str | Path, destination: str | Path, proposal: Mapping[str, Any],
                     choices: Mapping[str, Mapping[str, Any]], *,
                     original_path: str | Path | None = None) -> dict[str, Any]:
    """Publish a stable workbook copy, its confirmed tables, and private refresh metadata."""
    source = Path(path)
    content, fingerprint = _snapshot(source)
    if fingerprint["sha256"] != (proposal.get("fingerprint") or {}).get("sha256"):  # the content, not the copy's time
        raise WorkbookReadError("UI-SOURCE-EXCEL-CHANGED-REVIEW")
    database = Path(destination)
    suffix = source.suffix.casefold()
    if suffix not in {".xlsx", ".xlsm", ".csv"}:
        raise WorkbookReadError("UI-SOURCE-EXCEL-FORMAT-UNSUPPORTED")
    database.parent.mkdir(parents=True, exist_ok=True)
    workbook_copy = database.with_suffix(suffix)
    metadata = {"file_name": source.name, "source_suffix": suffix, "fingerprint": fingerprint,
                "read_at": datetime.now().astimezone().isoformat(), "choices": dict(choices),
                "structure": _structure_signature(proposal), "totals": _total_answers(proposal, choices),
                "left_out": _left_out(choices),
                "status": "current" if original_path is not None else "one_time",
                "source_mode": "original" if original_path is not None else "one_time"}
    if original_path is not None:
        metadata["original_path"] = str(Path(original_path).resolve())
    staged: list[tuple[Path, Path]] = []
    try:
        fd, workbook_temp_name = tempfile.mkstemp(prefix=workbook_copy.name, suffix=".tmp", dir=str(database.parent))
        os.close(fd)
        workbook_temporary = Path(workbook_temp_name)
        staged.append((workbook_temporary, workbook_copy))
        workbook_temporary.write_bytes(content)
        fd, database_temp_name = tempfile.mkstemp(prefix=database.name, suffix=".tmp", dir=str(database.parent))
        os.close(fd)
        database_temporary = Path(database_temp_name)
        staged.append((database_temporary, database))
        metadata["tables"] = materialize_workbook(source, database_temporary, proposal, choices)["tables"]
        metadata_destination = _metadata_path(database)
        fd, metadata_temp_name = tempfile.mkstemp(prefix=metadata_destination.name, suffix=".tmp", dir=str(database.parent))
        os.close(fd)
        metadata_temporary = Path(metadata_temp_name)
        staged.append((metadata_temporary, metadata_destination))
        metadata_temporary.write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
        _publish_staged_files(staged)
        return metadata
    except Exception:
        for temporary, _destination in staged:
            try:
                temporary.unlink()
            except OSError:
                pass
        raise


def refresh_managed_workbook(database_path: str | Path, svc: Any, *, source_path: str | Path | None = None) -> dict[str, Any]:
    """Refresh changed retained workbook data when its confirmed structure still matches."""
    database = Path(database_path)
    metadata_path = _metadata_path(database)
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        if not isinstance(metadata, dict) or metadata.get("source_suffix") not in {".xlsx", ".xlsm", ".csv"}:
            return {"status": "metadata_invalid"}
        if metadata.get("source_mode") == "one_time":
            return {**metadata, "status": "one_time"}
        workbook = Path(source_path or metadata.get("original_path") or
                        database.with_suffix(str(metadata["source_suffix"])))
        before_size = workbook.stat().st_size
        before_mtime = workbook.stat().st_mtime_ns
        prior = metadata.get("fingerprint") or {}
        if [before_size, before_mtime] == metadata.get("rejected"):  # already read once and not usable
            return metadata
        if before_size == prior.get("size") and before_mtime == prior.get("mtime_ns"):
            if metadata.get("status") != "current":
                metadata = {**metadata, "status": "current"}
                _write_metadata(database, metadata)
            return metadata
        if workbook.suffix.casefold() in {".xlsx", ".xlsm"} and workbook.with_name("~$" + workbook.name).is_file():
            metadata = {**metadata, "status": "locked"}
            _write_metadata(database, metadata)
            return metadata
        metadata = {**metadata, "status": "refreshing"}
        _write_metadata(database, metadata)
        _content, observed = _snapshot(workbook)
        if observed.get("sha256") == prior.get("sha256"):
            metadata = {**metadata, "fingerprint": observed, "status": "current"}
            _write_metadata(database, metadata)
            return metadata
        from autorag.engine.app_sources import propose_workbook as propose_with_settings
        proposal = propose_with_settings(workbook, svc)
        choices = None
        if _structure_signature(proposal) == metadata.get("structure"):
            choices = _moved_choices(metadata["choices"], metadata.get("totals") or {}, proposal)
        if choices is None:
            metadata = {**metadata, "status": "structure_changed", "rejected": [observed["size"], observed["mtime_ns"]]}
            _write_metadata(database, metadata)
            return metadata
        updated = {**metadata, "fingerprint": proposal["fingerprint"], "choices": choices,
                   "totals": _total_answers(proposal, choices), "left_out": _left_out(choices),
                   "read_at": datetime.now().astimezone().isoformat(), "status": "current"}
        updated.pop("rejected", None)
        staged: list[tuple[Path, Path]] = []
        try:
            fd, database_temp_name = tempfile.mkstemp(prefix=database.name, suffix=".tmp", dir=str(database.parent))
            os.close(fd)
            database_temporary = Path(database_temp_name)
            staged.append((database_temporary, database))
            updated["tables"] = materialize_workbook(workbook, database_temporary, proposal, choices)["tables"]
            fd, metadata_temp_name = tempfile.mkstemp(prefix=metadata_path.name, suffix=".tmp", dir=str(database.parent))
            os.close(fd)
            metadata_temporary = Path(metadata_temp_name)
            staged.append((metadata_temporary, metadata_path))
            metadata_temporary.write_text(json.dumps(updated, ensure_ascii=False), encoding="utf-8")
            _publish_staged_files(staged)
        except Exception:
            for temporary, _destination in staged:
                try:
                    temporary.unlink()
                except OSError:
                    pass
            raise
        return updated
    except FileNotFoundError:
        result = {**metadata, "status": "missing"} if "metadata" in locals() and isinstance(metadata, dict) else {"status": "missing"}
        if "metadata" in locals() and isinstance(metadata, dict):
            try:
                _write_metadata(database, result)
            except OSError:
                pass
        return result
    except PermissionError:
        result = {**metadata, "status": "locked"} if "metadata" in locals() and isinstance(metadata, dict) else {"status": "locked"}
        if "metadata" in locals() and isinstance(metadata, dict):
            try:
                _write_metadata(database, result)
            except OSError:
                pass
        return result
    except WorkbookReadError as exc:
        status = ("locked" if str(exc) == "UI-SOURCE-EXCEL-LOCKED" else
                  "changed_during_read" if str(exc) == "UI-SOURCE-EXCEL-CHANGED-DURING-READ" else
                  "structure_changed" if "FORMAT" in str(exc) or "DATE" in str(exc) else "unavailable")
        result = {**metadata, "status": status} if "metadata" in locals() and isinstance(metadata, dict) else {"status": status}
        if "metadata" in locals() and isinstance(metadata, dict):
            try:
                _write_metadata(database, result)
            except OSError:
                pass
        return result
    except Exception:
        result = {**metadata, "status": "unavailable"} if "metadata" in locals() and isinstance(metadata, dict) else {"status": "unavailable"}
        if "metadata" in locals() and isinstance(metadata, dict):
            try:
                _write_metadata(database, result)
            except OSError:
                pass
        return result


def managed_workbook_status(database_path: str | Path) -> dict[str, Any]:
    try:
        value = json.loads(_metadata_path(Path(database_path)).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def set_managed_workbook_status(database_path: str | Path, status: str) -> dict[str, Any]:
    database = Path(database_path)
    metadata = managed_workbook_status(database)
    if not metadata:
        return {"status": status}
    updated = {**metadata, "status": status}
    _write_metadata(database, updated)
    return updated
