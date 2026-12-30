"""Text-only CSV/XLSX exchange for descriptive metadata."""

from __future__ import annotations

import csv
import io
import json
import re
from decimal import Decimal, InvalidOperation
from functools import cache
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from typing import Iterable, Mapping

from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import TYPE_FORMULA
from openpyxl.utils import get_column_letter

from autorag.engine.metadata_contract import MetadataEntry, MetadataField


class MetadataExchangeError(ValueError):
    """The metadata exchange file is malformed or unsafe."""


@cache
def _strings() -> dict[str, str]:
    from autorag.engine.loop_string_values import load
    return load()


_EXCHANGE_STRING_KEYS = {
    "unsupported_delimiter": "METADATA-EXCHANGE-UNSUPPORTED-DELIMITER",
    "encoding_unclear": "METADATA-EXCHANGE-ENCODING-UNCLEAR",
    "delimiter_unclear": "METADATA-EXCHANGE-DELIMITER-UNCLEAR",
    "packed_size_limit": "METADATA-EXCHANGE-PACKED-SIZE-LIMIT",
    "unpacked_size_limit": "METADATA-EXCHANGE-UNPACKED-SIZE-LIMIT",
    "row_limit": "METADATA-EXCHANGE-ROW-LIMIT",
    "text_limit": "METADATA-EXCHANGE-TEXT-LIMIT",
    "macro_refused": "METADATA-EXCHANGE-MACRO-REFUSED",
    "formula_refused": "METADATA-EXCHANGE-FORMULA-REFUSED",
    "sheet_selection": "METADATA-EXCHANGE-SHEET-SELECTION",
    "stale_comparison": "METADATA-EXCHANGE-STALE-COMPARISON",
    "private_example_omitted": "METADATA-EXCHANGE-PRIVATE-EXAMPLE-OMITTED",
    "invalid_workbook": "METADATA-EXCHANGE-INVALID-WORKBOOK",
    "unsupported_file": "METADATA-EXCHANGE-UNSUPPORTED-FILE",
    "unsupported_cell_type": "METADATA-EXCHANGE-UNSUPPORTED-CELL-TYPE",
    "missing_header": "METADATA-EXCHANGE-MISSING-HEADER",
    "duplicate_heading": "METADATA-EXCHANGE-DUPLICATE-HEADING",
    "missing_columns": "METADATA-EXCHANGE-MISSING-COLUMNS",
    "extra_cells": "METADATA-EXCHANGE-EXTRA-CELLS",
}
_REASON_STRING_KEYS = {
    "empty_row": "METADATA-REASON-EMPTY-ROW",
    "no_match": "METADATA-REASON-NO-MATCH",
    "non_unique_name": "METADATA-REASON-NON-UNIQUE-NAME",
    "repeated_identity": "METADATA-REASON-REPEATED-IDENTITY",
    "renamed_or_rebuilt_check": "METADATA-REASON-RENAMED-OR-REBUILT-CHECK",
    "unknown_item_id": "METADATA-REASON-UNKNOWN-ITEM-ID",
    "source_or_place_changed": "METADATA-REASON-SOURCE-OR-PLACE-CHANGED",
    "item_name_changed": "METADATA-REASON-ITEM-NAME-CHANGED",
    "content_revision_changed": "METADATA-REASON-CONTENT-REVISION-CHANGED",
    "type_conflict": "METADATA-REASON-TYPE-CONFLICT",
    "unit_type_conflict": "METADATA-REASON-UNIT-TYPE-CONFLICT",
    "example_type_conflict": "METADATA-REASON-EXAMPLE-TYPE-CONFLICT",
    "code_meaning_conflict": "METADATA-REASON-CODE-MEANING-CONFLICT",
}


def _message(key: str) -> str:
    return _strings()[_EXCHANGE_STRING_KEYS[key]]


def reason_text(code: str) -> str:
    return _strings()[_REASON_STRING_KEYS[code]]


@dataclass(frozen=True)
class ExchangeLimits:
    packed_bytes: int
    unpacked_bytes: int
    rows: int
    text_chars: int


def limits_from_settings(settings: object) -> ExchangeLimits:
    """Read exchange budgets from the shared application settings object."""
    get = getattr(settings, "engine_setting")
    return ExchangeLimits(
        packed_bytes=int(get("metadata_exchange", "largest_file_for_descriptions_mb") * 1000.0 * 1000.0),
        unpacked_bytes=int(get("metadata_exchange", "largest_unpacked_description_file_mb") * 1000.0 * 1000.0),
        rows=get("metadata_exchange", "largest_description_list_rows"),
        text_chars=get("metadata_exchange", "largest_description_text_characters"),
    )


def csv_delimiter_from_settings(settings: object) -> str:
    delimiter = getattr(settings, "engine_setting")("metadata_exchange", "regional_csv_delimiter")
    selected = "\t" if delimiter == "tab" else delimiter
    if selected not in (",", ";", "\t"):
        raise MetadataExchangeError(_message("unsupported_delimiter"))
    return selected


@dataclass(frozen=True)
class ImportedRow:
    values: Mapping[str, str]
    private: bool = False
    left_out: bool = False
    changed_by_excel: tuple[str, ...] = ()


HEADERS = ("item", "description", "example", "table", "status", "unit", "code_meanings", "other_names", "example_note",
           "source", "item_id", "content_revision", "kind", "value_type", "exported")
HIDDEN = ("item_id", "content_revision", "kind", "value_type", "exported")
WIDTHS = {"item": 24, "description": 60, "example": 24, "table": 24, "status": 18, "unit": 12, "code_meanings": 30,
          "other_names": 24, "example_note": 30, "source": 18}
_ESCAPE = "\u2063"
_DANGEROUS = ("=", "+", "-", "@", "\t", "\r")


def _safe(value: str) -> str:
    stripped = value.lstrip(" \n\v\f\u00a0\u200b")
    if value.startswith(_ESCAPE) or stripped.startswith(_DANGEROUS):
        return _ESCAPE + value
    return value


def _restore(value: str) -> str:
    return value[len(_ESCAPE):] if value.startswith(_ESCAPE) else value


def example_fits_type(example: str, value_type: str | None) -> bool:
    """Check conversions that the source's declared value type makes deterministic."""
    kind = (value_type or "").casefold().strip()
    if re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?", example):
        example = example.replace(",", "")
    try:
        if kind in {"int", "integer", "bigint", "smallint", "tinyint"}:
            number = Decimal(example)
            return number.is_finite() and number == number.to_integral_value()
        if kind in {"decimal", "numeric", "float", "float64", "real", "money", "number"} or kind.startswith(("decimal(", "numeric(")):
            return Decimal(example).is_finite()
        if kind in {"date", "datetime", "datetime2", "timestamp", "time"}:
            from datetime import time
            parser = time.fromisoformat if kind == "time" else datetime.fromisoformat
            parser(example)
            return True
        if kind in {"bit", "bool", "boolean"}:
            return example.casefold() in {"0", "1", "true", "false", "yes", "no"}
    except (ValueError, InvalidOperation):
        return False
    return True


def _status(entry: MetadataEntry) -> str:
    if not entry.description.value:
        return ""
    if entry.description.approved:
        return _strings()["METADATA-STATUS-YOURS"]
    return _strings()["METADATA-STATUS-SOURCE" if entry.origin == "source" else "METADATA-STATUS-AI"]


def _entry_row(entry: MetadataEntry) -> dict[str, str]:
    from autorag.engine.metadata_compare import exported_mark

    get = lambda field: field.value or ""
    row = {"item": get(entry.item), "description": get(entry.description),
           "example": "" if entry.private else get(entry.example), "table": entry.place, "status": _status(entry),
           "unit": get(entry.unit), "code_meanings": get(entry.code_meanings), "other_names": get(entry.other_names),
           "example_note": _message("private_example_omitted") if entry.private else "", "source": entry.source,
           "item_id": entry.item_id, "content_revision": entry.content_revision, "kind": entry.kind,
           "value_type": entry.value_type or ""}
    if entry.private and entry.example.value:  # its value stands nowhere in the file, not inside a text either
        row = {key: value.replace(entry.example.value, "") for key, value in row.items()}
    row["exported"] = json.dumps({name: exported_mark(row[name]) for name in
                                  ("description", "example", "unit", "code_meanings", "other_names") if row[name]},
                                 sort_keys=True)
    return row


def write_csv(entries: Iterable[MetadataEntry], *, delimiter: str) -> bytes:
    if delimiter not in (",", ";", "\t"):
        raise MetadataExchangeError(_message("unsupported_delimiter"))
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=HEADERS, delimiter=delimiter, lineterminator="\n")
    writer.writeheader()
    for entry in entries:
        writer.writerow({key: _safe(value) for key, value in _entry_row(entry).items()})
    return stream.getvalue().encode("utf-8-sig")


def write_xlsx(entries: Iterable[MetadataEntry]) -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.append(HEADERS)
    for entry in entries:
        sheet.append([_safe(value) for value in _entry_row(entry).values()])
        for cell in sheet[sheet.max_row]:
            cell.data_type = "s"
    for number, name in enumerate(HEADERS, 1):
        column = sheet.column_dimensions[get_column_letter(number)]
        column.hidden = name in HIDDEN
        column.width = WIDTHS.get(name, 16)
    sheet.freeze_panes = "B2"
    for line in sheet.iter_rows():
        for cell in line:
            cell.number_format = "@"  # what is typed stays text: 001 and dates as written
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _decode_csv(data: bytes, *, encoding: str | None, delimiter: str | None) -> tuple[list[list[str]], str]:
    tried = [encoding] if encoding else ["utf-8-sig"]
    decoded = []
    for codec in tried:
        try:
            decoded.append((codec, data.decode(codec)))
        except (LookupError, UnicodeDecodeError):
            continue
    if not decoded:
        raise MetadataExchangeError(_message("encoding_unclear"))
    used, text = decoded[0]
    text = text.removeprefix("\ufeff")
    if not text:
        return [], used
    if delimiter is None:
        counts = {char: text.splitlines()[0].count(char) for char in (",", ";", "\t")}
        likely = [char for char, count in counts.items() if count]
        if len(likely) != 1:
            raise MetadataExchangeError(_message("delimiter_unclear"))
        delimiter = likely[0]
    if delimiter not in (",", ";", "\t"):
        raise MetadataExchangeError(_message("unsupported_delimiter"))
    return list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)), used


def _excel_number_text(value: int | float, number_format: str) -> str:
    if number_format and all(char in "0#," for char in number_format):
        width = len(number_format.replace(",", ""))
        return str(value).zfill(width)
    pattern = number_format.split(";", 1)[0]
    percent = "%" in pattern
    decimals = len(pattern.partition(".")[2].split("%", 1)[0]) if "." in pattern else 0
    grouped = "," in pattern
    if decimals or percent or grouped:
        rendered = format(value * 100 if percent else value,
                          ("," if grouped else "") + f".{decimals}f")
        return rendered + ("%" if percent else "")
    return format(value, "g") if isinstance(value, float) else str(value)


def read_file(data: bytes, suffix: str, limits: ExchangeLimits, *, encoding: str | None = None,
              delimiter: str | None = None, sheet_name: str | None = None) -> tuple[ImportedRow, ...]:
    if len(data) > limits.packed_bytes:
        raise MetadataExchangeError(_message("packed_size_limit"))
    suffix = suffix.casefold()
    if suffix == ".csv":
        rows, _ = _decode_csv(data, encoding=encoding, delimiter=delimiter)
    elif suffix == ".xlsx":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                if sum(item.file_size for item in archive.infolist()) > limits.unpacked_bytes:
                    raise MetadataExchangeError(_message("unpacked_size_limit"))
                names = {item.filename.casefold() for item in archive.infolist()}
                macro_content = archive.read("[Content_Types].xml").decode("utf-8", errors="ignore").casefold() if "[content_types].xml" in names else ""
                if any("vbaproject.bin" in name for name in names) or "macroenabled" in macro_content:
                    raise MetadataExchangeError(_message("macro_refused"))
            book = load_workbook(io.BytesIO(data), read_only=False, data_only=False)
            filled_sheets = [candidate for candidate in book.worksheets if any(
                cell.value is not None for row in candidate.iter_rows() for cell in row)]
            if sheet_name is None and len(filled_sheets) > 1:
                book.close()
                raise MetadataExchangeError(_message("sheet_selection"))
            sheet = book[sheet_name] if sheet_name is not None else (filled_sheets[0] if filled_sheets else book.active)
            rows = []
            for candidate in book.worksheets:
                if candidate.max_row > limits.rows + 1:
                    book.close()
                    raise MetadataExchangeError(_message("row_limit"))
                if any(cell.data_type == TYPE_FORMULA for row in candidate.iter_rows() for cell in row):
                    book.close()
                    raise MetadataExchangeError(_message("formula_refused"))
            for row in sheet.iter_rows(values_only=False):
                values = []
                coerced = []
                for cell in row:
                    value = cell.value
                    if value is None:
                        values.append("")
                    elif isinstance(value, str):
                        values.append(value)
                    elif isinstance(value, bool):
                        values.append("yes" if value else "no")
                        coerced.append(cell.column - 1)
                    elif isinstance(value, (datetime, date)):
                        day_only = isinstance(value, datetime) and value.time() == datetime.min.time() \
                            and "h" not in cell.number_format.casefold()
                        values.append(value.date().isoformat() if day_only else value.isoformat(sep=" ")
                                      if isinstance(value, datetime) else value.isoformat())
                        coerced.append(cell.column - 1)
                    elif isinstance(value, (int, float)):
                        values.append(_excel_number_text(value, cell.number_format))
                        coerced.append(cell.column - 1)
                    else:
                        book.close()
                        raise MetadataExchangeError(_message("unsupported_cell_type"))
                rows.append((values, tuple(coerced)))
            book.close()
        except MetadataExchangeError:
            raise
        except Exception as exc:
            raise MetadataExchangeError(_message("invalid_workbook")) from exc
    else:
        raise MetadataExchangeError(_message("unsupported_file"))
    if len(rows) - 1 > limits.rows:
        raise MetadataExchangeError(_message("row_limit"))
    if not rows:
        raise MetadataExchangeError(_message("missing_header"))
    coercions: list[tuple[int, ...]] = []
    if suffix == ".xlsx":
        coercions = [row[1] for row in rows]
        rows = [row[0] for row in rows]
    normalized = [str(value).strip().casefold() for value in rows[0]]
    while normalized and not normalized[-1]:
        normalized.pop()
    if len(normalized) != len(set(normalized)):
        raise MetadataExchangeError(_message("duplicate_heading"))
    if "name" in normalized and "item" not in normalized:
        normalized[normalized.index("name")] = "item"
    if "table" in normalized and "place" not in normalized:
        normalized[normalized.index("table")] = "place"
    if len(normalized) != len(set(normalized)):
        raise MetadataExchangeError(_message("duplicate_heading"))
    if not {"item", "description", "example"}.issubset(normalized):
        raise MetadataExchangeError(_message("missing_columns"))
    result = []
    for row_index, row in enumerate(rows[1:], start=1):
        if any(str(value).strip() for value in row[len(normalized):]):
            raise MetadataExchangeError(_message("extra_cells"))
        padded = row[:len(normalized)] + [""] * (len(normalized) - len(row))
        values = {name: _restore(str(value)) for name, value in zip(normalized, padded) if name}
        if any(len(value) > limits.text_chars for value in values.values()):
            raise MetadataExchangeError(_message("text_limit"))
        excel_changed = tuple(normalized[column] for column in coercions[row_index] if column < len(normalized)) if suffix == ".xlsx" else ()
        result.append(ImportedRow(values, False, False, excel_changed))
    return tuple(result)
