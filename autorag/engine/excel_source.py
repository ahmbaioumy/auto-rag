"""Conservative spreadsheet proposals and atomic SQLite materialization."""

from __future__ import annotations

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
from typing import Any, Mapping, Sequence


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


def _csv_delimiter(sample: str) -> tuple[str, str]:
    candidates = [delimiter for delimiter in (",", ";", "\t", "|") if sample.count(delimiter)]
    if not candidates:
        raise WorkbookReadError("UI-SOURCE-EXCEL-SEPARATOR-UNCLEAR")
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters="".join(candidates))
    except csv.Error as exc:
        raise WorkbookReadError("UI-SOURCE-EXCEL-SEPARATOR-UNCLEAR") from exc
    rows = list(csv.reader(io.StringIO(sample), dialect))
    if not rows or len({len(row) for row in rows if row}) != 1:
        raise WorkbookReadError("UI-SOURCE-EXCEL-SEPARATOR-UNCLEAR")
    return dialect.delimiter, "utf-8-sig"



def _hidden_dimensions(content: bytes, sheet: Any) -> tuple[set[int], set[int], list[str]]:
    path = str(getattr(sheet, "_worksheet_path", "")).lstrip("/")
    if not path:
        return set(), set(), []
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            root = ET.fromstring(archive.read(path))
    except (KeyError, OSError, ET.ParseError, zipfile.BadZipFile):
        raise WorkbookReadError("UI-SOURCE-EXCEL-UNREADABLE")
    hidden_rows: set[int] = set()
    hidden_columns: set[int] = set()
    merged_ranges: list[str] = []
    for item in root.iter():
        tag = item.tag.rsplit("}", 1)[-1]
        if tag == "row" and str(item.attrib.get("hidden") or "").casefold() in {"1", "true"}:
            try:
                hidden_rows.add(int(item.attrib["r"]))
            except (KeyError, ValueError):
                continue
        elif tag == "col" and str(item.attrib.get("hidden") or "").casefold() in {"1", "true"}:
            try:
                first, last = int(item.attrib["min"]), int(item.attrib["max"])
                hidden_columns.update(range(first, last + 1))
            except (KeyError, ValueError):
                continue
        elif tag == "mergeCell" and item.attrib.get("ref"):
            merged_ranges.append(str(item.attrib["ref"]))
    return hidden_rows, hidden_columns, merged_ranges


def _type_and_reason(values: Sequence[Any], formulas_without_values: bool) -> tuple[str, str, bool]:
    nonempty = [value for value in values if value is not None and str(value).strip()]
    text_values = [str(value).strip() for value in nonempty if not isinstance(value, (int, float, date, datetime))]
    format_review = any(re.search(r"[0-9].*[,.][0-9]", value) or re.search(r"[$\u20ac\u00a3\u00a5]", value)
                        for value in text_values)
    if formulas_without_values:
        return "text", "UI-SOURCE-EXCEL-FORMULA-NO-RESULT", format_review
    if not nonempty:
        return "text", "", False
    kinds = {"date" if isinstance(value, (date, datetime)) else
             "number" if isinstance(value, (int, float)) and not isinstance(value, bool) else "text"
             for value in nonempty}
    if len(kinds) > 1:
        return "text", "UI-SOURCE-EXCEL-MIXED-TYPES", format_review
    kind = next(iter(kinds))
    if kind == "text":
        if format_review:
            return "text", "UI-SOURCE-EXCEL-NUMBER-FORMAT-REVIEW", True
        if any(re.fullmatch(r"\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}", value) for value in text_values):
            return "text", "UI-SOURCE-EXCEL-DATE-TEXT-REVIEW", False
    return kind, "", False


def propose_workbook(path: str | Path, *, max_rows: int, max_columns: int, max_bytes: int, preview_rows: int) -> dict[str, Any]:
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
    if suffix == ".csv":
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise WorkbookReadError("UI-SOURCE-EXCEL-ENCODING-UNCLEAR") from exc
        delimiter, encoding = _csv_delimiter(text[:max_bytes])
        rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
        if len(rows) > max_rows or max((len(row) for row in rows), default=0) > max_columns:
            raise WorkbookReadError("UI-SOURCE-EXCEL-LIMIT")
        if not rows:
            raise WorkbookReadError("UI-SOURCE-EXCEL-EMPTY")
        header = rows[0]
        columns = []
        for index, name in enumerate(header):
            values = [row[index] if index < len(row) else "" for row in rows[1:]]
            kind, reason, format_review = _type_and_reason(values, False)
            columns.append({"name": _safe_name(name, index + 1), "type": kind, "reason": reason, "format_review": format_review})
        table = {"name": source.stem, "sheet": source.stem, "range": f"rows 1-{len(rows)}, columns 1-{len(header)}",
                 "header_row": 1, "total_row": None, "total_candidate": None,
                 "delimiter": delimiter, "encoding": encoding, "columns": columns,
                 "preview_first": rows[:preview_rows], "preview_last": rows[-preview_rows:]}
        return {"file_name": source.name, "fingerprint": fingerprint, "tables": [table],
                "excluded_sheets": [], "excluded_rows": [], "excluded_columns": []}
    if suffix not in {".xlsx", ".xlsm"}:
        raise WorkbookReadError("UI-SOURCE-EXCEL-FORMAT-UNSUPPORTED")
    try:
        from openpyxl import load_workbook
        formulas = load_workbook(io.BytesIO(content), read_only=True, data_only=False, keep_vba=False)
        values_book = load_workbook(io.BytesIO(content), read_only=True, data_only=True, keep_vba=False)
    except Exception as exc:
        raise WorkbookReadError("UI-SOURCE-EXCEL-UNREADABLE") from exc
    tables: list[dict[str, Any]] = []
    hidden_sheets, hidden_rows, hidden_columns = [], [], []
    try:
        for sheet in formulas.worksheets:
            if sheet.sheet_state != "visible":
                hidden_sheets.append(sheet.title)
                continue
            value_sheet = values_book[sheet.title]
            max_row = min(int(sheet.max_row or 0), max_rows)
            max_col = min(int(sheet.max_column or 0), max_columns)
            if int(sheet.max_row or 0) > max_rows or int(sheet.max_column or 0) > max_columns:
                raise WorkbookReadError("UI-SOURCE-EXCEL-LIMIT")
            hidden_row_ids, hidden_col_ids, merged_ranges = _hidden_dimensions(content, sheet)
            if merged_ranges:
                raise WorkbookReadError("UI-SOURCE-EXCEL-MERGED-CELLS")
            hidden_rows.extend(f"{sheet.title}:{index}" for index in sorted(hidden_row_ids))
            hidden_columns.extend(f"{sheet.title}:{index}" for index in sorted(hidden_col_ids))
            visible_rows = [index for index in range(1, max_row + 1) if index not in hidden_row_ids]
            visible_cols = [index for index in range(1, max_col + 1) if index not in hidden_col_ids]
            populated = [(r, [sheet.cell(r, c).value for c in visible_cols]) for r in visible_rows]
            populated = [(r, row) for r, row in populated if any(value is not None for value in row)]
            if not populated:
                continue
            header_row, header_values = populated[0]
            data = [(r, row) for r, row in populated[1:]]
            cols = []
            for offset, column_number in enumerate(visible_cols):
                col_values = [row[offset] for _row_number, row in data]
                uncached = any(sheet.cell(r, column_number).data_type == "f" and
                               value_sheet.cell(r, column_number).value is None
                               for r, _row in data)
                kind, reason, format_review = _type_and_reason(col_values, uncached)
                name = _safe_name(header_values[offset], offset + 1)
                cols.append({"name": name, "type": kind, "reason": reason, "format_review": format_review, "source_column": column_number})
            last_row = data[-1][1] if data else []
            total_candidate = (data[-1][0] if data and any(
                "total" in str(value or "").casefold() for value in last_row) else None)
            tables.append({"name": _safe_name(sheet.title, len(tables) + 1), "sheet": sheet.title,
                           "range": f"rows {header_row}-{max_row}, columns 1-{max_col}", "header_row": header_row,
                           "total_row": None, "total_candidate": total_candidate, "columns": cols,
                           "hidden_rows": sorted(hidden_row_ids),
                           "preview_first": [row for _r, row in data[:preview_rows]],
                           "preview_last": [row for _r, row in data[-preview_rows:]]})
    finally:
        formulas.close()
        values_book.close()
    if not tables:
        raise WorkbookReadError("UI-SOURCE-EXCEL-EMPTY")
    return {"file_name": source.name, "fingerprint": fingerprint, "tables": tables,
            "excluded_sheets": hidden_sheets, "excluded_rows": hidden_rows,
            "excluded_columns": hidden_columns}



def _number_value(value: Any, number_format: str) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    original = str(value).strip()
    text = original.replace(" ", "")
    text = re.sub(r"^[$\u20ac\u00a3\u00a5]", "", text)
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
    try:
        number = Decimal(text)
        parsed = float(number)
    except (InvalidOperation, OverflowError) as exc:
        raise WorkbookReadError("UI-SOURCE-EXCEL-NUMBER-FORMAT-INVALID") from exc
    if not number.is_finite() or not math.isfinite(parsed):
        raise WorkbookReadError("UI-SOURCE-EXCEL-NUMBER-FORMAT-INVALID")
    return parsed

def materialize_workbook(path: str | Path, destination: str | Path, proposal: Mapping[str, Any],
                         choices: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Write confirmed tables to a sibling temporary database and replace the managed file atomically."""
    source = Path(path)
    content, fingerprint = _snapshot(source)
    if fingerprint != proposal.get("fingerprint"):
        raise WorkbookReadError("UI-SOURCE-EXCEL-CHANGED-REVIEW")
    dest = Path(destination)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=dest.name, suffix=".tmp", dir=str(dest.parent))
    os.close(fd)
    temporary = Path(temp_name)
    try:
        suffix = source.suffix.casefold()
        if suffix == ".csv":
            text = content.decode("utf-8-sig")
            delimiter = str(proposal["tables"][0]["delimiter"])
            rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
            sheet_rows = {str(proposal["tables"][0]["name"]): rows}
        else:
            from openpyxl import load_workbook
            book = load_workbook(io.BytesIO(content), read_only=True, data_only=True, keep_vba=False)
            try:
                sheet_rows = {sheet.title: [list(row) for row in sheet.iter_rows(values_only=True)]
                              for sheet in book.worksheets if sheet.sheet_state == "visible"}
            finally:
                book.close()
        with sqlite3.connect(temporary) as db:
            created_tables: set[str] = set()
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
                source_indices = [int(column["source_column"]) - 1 if "source_column" in column else index
                                  for index, column in enumerate(columns)]
                names = [_safe_name(header_values[source_index] if source_index < len(header_values) else "", index + 1)
                         for index, source_index in enumerate(source_indices)]
                if not names or len(set(item.casefold() for item in names)) != len(names):
                    raise WorkbookReadError("UI-SOURCE-EXCEL-COLUMN-NAMES")
                quoted_table = '"' + name.replace('"', '""') + '"'
                definitions = ",".join('"' + item.replace('"', '""') + '" ' +
                                    ("REAL" if column.get("type") == "number" else "TEXT")
                                    for item, column in zip(names, columns))
                db.execute(f"CREATE TABLE {quoted_table} ({definitions})")
                total_row = int(choice.get("total_row") or 0) if choice.get("exclude_total") else 0
                if total_row and (total_row <= header_row or total_row > len(data_source)):
                    raise WorkbookReadError("UI-SOURCE-EXCEL-TOTAL-ROW-INVALID")
                hidden_rows = set(int(row) for row in table.get("hidden_rows", ()))
                for index, raw in enumerate(data_source, start=1):
                    if index <= header_row or index == total_row or index in hidden_rows:
                        continue
                    if not any(value is not None for value in raw):
                        continue
                    selected = []
                    for column in columns:
                        source_column = (int(column["source_column"]) - 1 if "source_column" in column
                                         else columns.index(column))
                        value = raw[source_column] if source_column < len(raw) else None
                        if isinstance(value, (date, datetime)):
                            value = value.isoformat()
                        if value is None:
                            selected.append(None)
                        elif column.get("type") == "text":
                            selected.append(str(value))
                        elif column.get("type") == "number":
                            try:
                                selected.append(_number_value(value, str(column.get("number_format") or "")))
                            except WorkbookReadError as exc:
                                if column.get("reason") == "UI-SOURCE-EXCEL-MIXED-TYPES" and str(exc) == "UI-SOURCE-EXCEL-NUMBER-FORMAT-INVALID":
                                    selected.append(None)
                                else:
                                    raise
                        elif isinstance(value, (date, datetime)):
                            selected.append(value.isoformat())
                        else:
                            selected.append(str(value))
                    db.execute(f"INSERT INTO {quoted_table} VALUES ({','.join('?' for _ in names)})", selected)
            if not choices:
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
    return {"file_name": source.name, "fingerprint": fingerprint, "read_at": datetime.now().astimezone().isoformat()}


def _structure_signature(proposal: Mapping[str, Any]) -> dict[str, Any]:
    return {"tables": [{"name": table["name"], "sheet": table["sheet"], "header_row": table["header_row"],
                       "total_candidate": table.get("total_candidate"), "delimiter": table.get("delimiter"),
                       "columns": [{key: column.get(key) for key in ("name", "type", "reason", "format_review", "source_column")}
                                  for column in table["columns"]]}
                      for table in proposal["tables"]],
            "excluded_sheets": list(proposal.get("excluded_sheets", ())),
            "excluded_rows": list(proposal.get("excluded_rows", ())),
            "excluded_columns": list(proposal.get("excluded_columns", ()))}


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
    if fingerprint != proposal.get("fingerprint"):
        raise WorkbookReadError("UI-SOURCE-EXCEL-CHANGED-REVIEW")
    database = Path(destination)
    suffix = source.suffix.casefold()
    if suffix not in {".xlsx", ".xlsm", ".csv"}:
        raise WorkbookReadError("UI-SOURCE-EXCEL-FORMAT-UNSUPPORTED")
    database.parent.mkdir(parents=True, exist_ok=True)
    workbook_copy = database.with_suffix(suffix)
    metadata = {"file_name": source.name, "source_suffix": suffix, "fingerprint": fingerprint,
                "read_at": datetime.now().astimezone().isoformat(), "choices": dict(choices),
                "structure": _structure_signature(proposal),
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
        materialize_workbook(source, database_temporary, proposal, choices)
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
        proposal = propose_workbook(workbook, svc)
        if _structure_signature(proposal) != metadata.get("structure"):
            metadata = {**metadata, "status": "structure_changed"}
            _write_metadata(database, metadata)
            return metadata
        updated = {**metadata, "fingerprint": proposal["fingerprint"],
                   "read_at": datetime.now().astimezone().isoformat(), "status": "current"}
        staged: list[tuple[Path, Path]] = []
        try:
            fd, database_temp_name = tempfile.mkstemp(prefix=database.name, suffix=".tmp", dir=str(database.parent))
            os.close(fd)
            database_temporary = Path(database_temp_name)
            staged.append((database_temporary, database))
            materialize_workbook(workbook, database_temporary, proposal, metadata["choices"])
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
                  "changed_during_read" if str(exc) == "UI-SOURCE-EXCEL-CHANGED-DURING-READ" else "unavailable")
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
