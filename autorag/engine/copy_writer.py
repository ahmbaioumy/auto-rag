"""Bounded, transactional SQLite copy writer shared by SQL, CSV, and Excel row streams."""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import math
import os
import pickle
import sqlite3
import tempfile
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from autorag.engine.canonical_copy import CopyTable, Counts
from autorag.engine.knowledge_model import canonical_json


class CopyWriteError(ValueError):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


@dataclass(frozen=True)
class CopyColumn:
    id: str
    name: str
    kind: str
    precision: int | None = None
    scale: int | None = None
    private: bool = False


@dataclass(frozen=True)
class CopyWriteResult:
    table_id: str
    table_names: tuple[str, ...]
    counts: Counts
    rows_hash: str
    bytes_written: int
    storage_kinds: tuple[tuple[str, str], ...]
    consistency_basis: str
    copy_table: CopyTable


def _quote(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _decimal_storage(value: Any, column: CopyColumn) -> tuple[int | str | None, str]:
    integer_storage = column.precision is not None and column.precision <= 18
    if value is None:
        return None, "INTEGER" if integer_storage else "TEXT"
    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value))
        if not number.is_finite():
            raise CopyWriteError("non_finite_decimal")
        scale = column.scale if column.scale is not None else 0
        scaled = number.scaleb(scale)
        integral = scaled.to_integral_value()
        if scaled != integral:
            raise CopyWriteError("decimal_scale_loss")
        integer = int(integral)
        if integer_storage and -(2**63) < integer < 2**63:
            return integer, "INTEGER"
        return format(number, "f"), "TEXT"
    except (InvalidOperation, ValueError, OverflowError) as exc:
        if isinstance(exc, CopyWriteError):
            raise
        raise CopyWriteError("invalid_decimal") from exc


def _sqlite_value(value: Any, column: CopyColumn) -> tuple[Any, str]:
    if value is None and column.kind == "decimal":
        return _decimal_storage(value, column)
    if value is None:
        return None, {"bool": "INTEGER", "int": "INTEGER", "float64": "REAL", "decimal": "TEXT", "binary": "BLOB"}.get(column.kind, "TEXT")
    if column.kind == "decimal":
        return _decimal_storage(value, column)
    if column.kind in ("bool", "int"):
        if column.kind == "bool" and type(value) is bool:
            return int(value), "INTEGER"
        if type(value) is not int:
            raise CopyWriteError("invalid_integer")
        return value, "INTEGER"
    if column.kind == "float64":
        if type(value) not in (int, float) or not math.isfinite(float(value)):
            raise CopyWriteError("invalid_float")
        return float(value), "REAL"
    if column.kind == "binary":
        if type(value) is not bytes:
            raise CopyWriteError("invalid_binary")
        return value, "BLOB"
    if column.kind in ("date", "time", "datetime"):
        if isinstance(value, dt.datetime):
            return value.isoformat(), "TEXT"
        if isinstance(value, (dt.date, dt.time)):
            return value.isoformat(), "TEXT"
        if type(value) is not str:
            raise CopyWriteError("invalid_temporal")
        return value, "TEXT"
    if type(value) is not str:
        raise CopyWriteError("invalid_text")
    return value, "TEXT"


def _row_hash_value(value: Any, column: CopyColumn) -> Any:
    stored, kind = _sqlite_value(value, column)
    if isinstance(stored, bytes):
        return {"kind": kind, "base64": base64.b64encode(stored).decode("ascii")}
    return {"kind": kind, "value": stored}


def _row_value(row: Mapping[str, Any], column: CopyColumn) -> Any:
    if column.id in row:
        return row[column.id]
    if column.name in row:
        return row[column.name]
    raise CopyWriteError("row_column_missing")


def write_rows(destination: str | Path, *, table_id: str, columns: Sequence[CopyColumn], rows: Iterable[Mapping[str, Any]],
               batch_size: int, largest_copy_bytes: int, max_sqlite_columns: int, expected_count: int | None = None,
               consistency_basis: str = "unestablished", copy_table_template: CopyTable) -> CopyWriteResult:
    """Write one complete relation through a bounded iterator and replace the old good artifact only on success."""
    if batch_size < 1 or largest_copy_bytes < 1 or max_sqlite_columns < 2:
        raise CopyWriteError("invalid_copy_limits")
    visible = tuple(column for column in columns if not column.private)
    if copy_table_template.table_id != table_id or set(copy_table_template.source_column_ids) != {column.id for column in visible}:
        raise CopyWriteError("copy_table_template_mismatch")
    if len({column.id for column in visible}) != len(visible) or len({column.name for column in visible}) != len(visible):
        raise CopyWriteError("duplicate_copy_column")
    chunks = tuple(visible[index:index + max_sqlite_columns - 1] for index in range(0, len(visible), max_sqlite_columns - 1)) or ((),)
    target = Path(destination)
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, stage_name = tempfile.mkstemp(prefix="copy-stage-", suffix=".sqlite", dir=target.parent)
    os.close(handle)
    stage = Path(stage_name)
    connection: sqlite3.Connection | None = None
    digest = hashlib.sha256()
    digest.update(canonical_json([column.id for column in visible]).encode("utf-8"))
    ordinal = 0
    pending: list[tuple[Any, ...]] = []
    storage: dict[str, str] = {}
    try:
        connection = sqlite3.connect(stage)
        table_names = tuple(table_id if index == 0 else f"{table_id}__part_{index + 1}" for index in range(len(chunks)))
        connection.execute("CREATE TABLE copy_layout (table_id TEXT NOT NULL,part_index INTEGER NOT NULL,physical_table TEXT NOT NULL,column_id TEXT NOT NULL,column_ordinal INTEGER NOT NULL,storage_kind TEXT NOT NULL,scale INTEGER,PRIMARY KEY(table_id,column_id))")
        for table_name, chunk in zip(table_names, chunks):
            definitions = [_quote("row_ordinal") + " INTEGER PRIMARY KEY"]
            definitions.extend(_quote(column.name) + " " + ({"bool": "INTEGER", "int": "INTEGER", "float64": "REAL", "binary": "BLOB"}.get(column.kind, "INTEGER" if column.kind == "decimal" and column.precision is not None and column.precision <= 18 else "TEXT")) for column in chunk)
            connection.execute("CREATE TABLE " + _quote(table_name) + " (" + ",".join(definitions) + ")")
        layout = []
        for part_index, (table_name, chunk) in enumerate(zip(table_names, chunks)):
            for column_ordinal, column in enumerate(chunk, start=1):
                storage_kind = ("scaled_integer" if column.precision is not None and column.precision <= 18 else "decimal_text") if column.kind == "decimal" else column.kind
                layout.append((table_id, part_index, table_name, column.id, column_ordinal, storage_kind, column.scale))
        connection.executemany("INSERT INTO copy_layout VALUES(?,?,?,?,?,?,?)", layout)
        connection.execute("CREATE TABLE copy_exceptions (table_id TEXT NOT NULL,row_ordinal INTEGER NOT NULL,column_id TEXT,state TEXT NOT NULL,reason TEXT,decision_id TEXT,superseded_by TEXT)")
        connection.execute("BEGIN")
        for row in rows:
            if not isinstance(row, Mapping):
                raise CopyWriteError("invalid_row")
            ordinal += 1
            values = []
            for column in visible:
                value, storage_kind = _sqlite_value(_row_value(row, column), column)
                values.append(value)
                prior_kind = storage.get(column.id)
                if prior_kind is not None and prior_kind != storage_kind:
                    raise CopyWriteError("inconsistent_storage_kind")
                storage[column.id] = storage_kind
            hashed_row = canonical_json([_row_hash_value(_row_value(row, column), column) for column in visible]).encode("utf-8")
            digest.update(len(hashed_row).to_bytes(8, "big"))
            digest.update(hashed_row)
            for table_name, chunk in zip(table_names, chunks):
                chunk_values = [values[visible.index(column)] for column in chunk]
                names = ("row_ordinal", *(column.name for column in chunk))
                placeholders = ",".join("?" for _ in names)
                pending.append((table_name, (ordinal, *chunk_values), names, placeholders))
            if ordinal % batch_size == 0:
                _flush(connection, pending)
                pending.clear()
                if stage.stat().st_size > largest_copy_bytes:
                    raise CopyWriteError("copy_size_limit")
        if pending:
            _flush(connection, pending)
            pending.clear()
        if expected_count is not None and ordinal != expected_count:
            raise CopyWriteError("count_mismatch")
        connection.commit()
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        connection.close()
        connection = None
        size = stage.stat().st_size
        if size > largest_copy_bytes:
            raise CopyWriteError("copy_size_limit")
        os.replace(stage, target)
        counts = Counts(source=ordinal, accepted=ordinal, superseded=0, rejected=0, excluded=0)
        rows_hash = digest.hexdigest()
        entry = copy_table_template.model_copy(update={
            "counts": counts, "rows_hash": rows_hash,
            "coverage": copy_table_template.coverage.model_copy(update={"copy_complete": True}),
        })
        return CopyWriteResult(table_id, table_names, counts, rows_hash, size, tuple(sorted(storage.items())), consistency_basis, entry)
    except CopyWriteError:
        raise
    except Exception as exc:
        raise CopyWriteError("copy_write_failed") from exc
    finally:
        if connection is not None:
            try:
                connection.rollback()
                connection.close()
            except sqlite3.Error:
                pass
        stage.unlink(missing_ok=True)


def _flush(connection: sqlite3.Connection, pending: list[tuple[Any, ...]]) -> None:
    grouped: dict[tuple[str, tuple[str, ...], str], list[tuple[Any, ...]]] = {}
    for table_name, values, names, placeholders in pending:
        grouped.setdefault((table_name, names, placeholders), []).append(values)
    for (table_name, names, placeholders), values in grouped.items():
        connection.executemany("INSERT INTO " + _quote(table_name) + " (" + ",".join(_quote(name) for name in names) + ") VALUES (" + placeholders + ")", values)


def copy_from_connector(destination: str | Path, *, connector: Any, schema: str, table: str, table_id: str,
                        columns: Sequence[CopyColumn], batch_size: int, timeout_sec: float,
                        largest_copy_bytes: int, max_sqlite_columns: int,
                        copy_table_template: CopyTable) -> CopyWriteResult:
    """Bridge the connector's single-transaction stream to the same bounded writer."""
    visible_names = tuple(column.name for column in columns if not column.private)
    target = Path(destination)
    target.parent.mkdir(parents=True, exist_ok=True)
    expected: int | None = None
    with tempfile.TemporaryFile(mode="w+b", dir=target.parent) as spool:
        def on_rows(batch: Sequence[Mapping[str, Any]]) -> None:
            for item in batch:
                pickle.dump(dict(item), spool, protocol=pickle.HIGHEST_PROTOCOL)
                if spool.tell() > largest_copy_bytes:
                    raise CopyWriteError("copy_size_limit")
        metadata = connector.stream_table(schema=schema, table=table, columns=visible_names, batch_size=batch_size,
                                          timeout_sec=timeout_sec, on_rows=on_rows)
        expected = int(metadata.get("catalog_count", metadata["count"]))
        basis = str(metadata["basis"])
        spool.seek(0)
        def values() -> Iterable[Mapping[str, Any]]:
            while True:
                try:
                    item = pickle.load(spool)
                except EOFError:
                    return
                if not isinstance(item, dict):
                    raise CopyWriteError("invalid_spooled_row")
                yield item
        return write_rows(target, table_id=table_id, columns=columns, rows=values(), batch_size=batch_size,
                          largest_copy_bytes=largest_copy_bytes, max_sqlite_columns=max_sqlite_columns,
                          expected_count=expected, consistency_basis=basis, copy_table_template=copy_table_template)
