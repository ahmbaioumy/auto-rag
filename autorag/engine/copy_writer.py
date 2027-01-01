"""The complete local copy: ONE SQLite file per generation, shared by SQL, CSV and Excel row streams.

All tables of all sources of a generation go into one staging file, which replaces the last good copy once, at the end.
A break anywhere leaves the old copy as it was. Tables and columns get short safe names (t1, c1); the real names stand
in `copy_layout` and `copy_tables`, so columns that differ only in upper and lower case are two columns.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import math
import os
import sqlite3
import tempfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Context, Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from autorag.engine import private_codes
from autorag.engine.canonical_copy import CopyTable, Counts
from autorag.engine.egress_guard import EgressBlockedError
from autorag.engine.knowledge_model import canonical_json

_DIGITS = 100  # working precision for exact decimals; SQL Server's largest is 38
_EXACT = Context(prec=_DIGITS)
_INT_LIMIT = 2 ** 63


# the note of a copy the admin chose although its table kept changing: its rows are not from one common moment
NOT_ONE_MOMENT = "not_one_common_moment"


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
    native: str = ""
    reason: str = ""  # why the column is not copied; "" with private=False means it is copied
    coded: bool = False  # a private column that is copied as one-way codes, never as its values

    @property
    def copied(self) -> bool:
        return self.coded or not (self.private or self.reason)


@dataclass(frozen=True)
class CopyWriteResult:
    table_id: str
    table_names: tuple[str, ...]
    counts: Counts
    rows_hash: str
    storage_kinds: tuple[tuple[str, str], ...]
    consistency_basis: str
    copy_table: CopyTable


_SCALED_PLACES = 9  # the most decimal places a value is kept with as a whole number


def exact_keeping(values: Iterable[Any]) -> tuple[str, int]:
    """How numbers of a column with no declared decimal places are kept so that none loses anything: ("scaled_integer", the
    places the stored values really have), else ("float64", places) when every one is exactly the binary number it was read
    from, else ("decimal_text", places). Every value is looked at, never a sample."""
    places, largest, binary = 0, Decimal(0), True
    for value in values:
        number = Decimal(str(value))
        places = max(places, -int(number.normalize(_EXACT).as_tuple().exponent))
        largest = max(largest, abs(number))
        binary = binary and Decimal(repr(float(number))) == number
    if places <= _SCALED_PLACES and largest.scaleb(places, _EXACT) < _INT_LIMIT:
        return "scaled_integer", places
    return ("float64" if binary else "decimal_text"), places


def storage_kind(column: CopyColumn) -> str:
    """How a column is stored. Fixed by the declared type, before the first row."""
    if column.coded:
        return private_codes.STORAGE
    if column.kind == "decimal":
        fits = column.native in ("money", "smallmoney") or (column.precision is not None and column.precision <= 18)
        return "scaled_integer" if fits and column.scale is not None else "decimal_text"
    return column.kind


_SQLITE_TYPE = {"bool": "INTEGER", "int": "INTEGER", "float64": "REAL", "binary": "BLOB", "scaled_integer": "INTEGER"}


def _converter(column: CopyColumn, secret: bytes | None = None) -> Callable[[Any], Any]:
    """One function per column, chosen once. NULL stays NULL; a value that would lose something is refused."""
    kind = storage_kind(column)
    if kind == private_codes.STORAGE:  # the value is turned into its code here and goes nowhere else
        return lambda value: None if value is None else private_codes.code(secret, value)

    def integer(value: Any) -> int:
        if type(value) is bool and column.kind == "bool":
            return int(value)
        if type(value) is not int or not -_INT_LIMIT <= value < _INT_LIMIT:
            raise CopyWriteError("invalid_integer")
        return value

    def decimal(value: Any) -> Decimal:
        try:
            number = value if type(value) is Decimal else Decimal(str(value))
        except (InvalidOperation, ValueError) as exc:
            raise CopyWriteError("invalid_decimal") from exc
        if not number.is_finite():
            raise CopyWriteError("non_finite_decimal")
        return number

    def scaled(value: Any) -> int:
        shifted = decimal(value).scaleb(column.scale, _EXACT)
        whole = int(shifted)
        if whole != shifted:
            raise CopyWriteError("decimal_scale_loss")
        if not -_INT_LIMIT <= whole < _INT_LIMIT:
            raise CopyWriteError("decimal_too_large")
        return whole

    def real(value: Any) -> float:
        if type(value) not in (int, float) or not math.isfinite(value):
            raise CopyWriteError("invalid_float")
        return float(value)

    def binary(value: Any) -> bytes:
        if not isinstance(value, (bytes, bytearray, memoryview)):
            raise CopyWriteError("invalid_binary")
        return bytes(value)

    def temporal(value: Any) -> str:
        if isinstance(value, (dt.date, dt.time)):
            return value.isoformat()
        if type(value) is not str:
            raise CopyWriteError("invalid_temporal")
        return value

    def text(value: Any) -> str:
        if not isinstance(value, str):
            raise CopyWriteError("invalid_text")
        return value

    convert = {"bool": integer, "int": integer, "scaled_integer": scaled,
               "decimal_text": lambda value: format(decimal(value), "f"), "float64": real, "binary": binary,
               "date": temporal, "time": temporal, "datetime": temporal}.get(kind, text)
    return lambda value: None if value is None else convert(value)


class CopyTableWriter:
    """One table of the copy. Rows go straight into the staging file, batch by batch; none is kept."""

    def __init__(self, owner: "CopyBuilder", *, table_id: str, name: str, columns: Sequence[CopyColumn],
                 template: CopyTable):
        self.owner, self.table_id, self.name, self.template = owner, table_id, name, template
        self.columns = tuple(column for column in columns if column.copied)
        if template.table_id != table_id or set(template.source_column_ids) != {column.id for column in self.columns}:
            raise CopyWriteError("copy_table_template_mismatch")
        if len({column.id for column in self.columns}) != len(self.columns):
            raise CopyWriteError("duplicate_copy_column")
        self.source_names = tuple(column.name for column in self.columns)
        self.rows = 0
        secret = owner.secret() if any(column.coded for column in self.columns) else None
        self._converters = tuple(_converter(column, secret) for column in self.columns)
        self._binary = tuple(index for index, column in enumerate(self.columns) if column.kind == "binary")
        self._digest = hashlib.sha256()
        self._digest.update(canonical_json([[column.id, storage_kind(column), column.scale]
                                            for column in self.columns]).encode("utf-8"))
        connection = owner.connection
        number = owner.next_number()
        width = owner.max_sqlite_columns - 1
        count = len(self.columns)
        self._slices = tuple((start, min(start + width, count)) for start in range(0, count, width)) or ((0, 0),)
        self.table_names = tuple(f"t{number}" if len(self._slices) == 1 else f"t{number}_p{part}"
                                 for part in range(1, len(self._slices) + 1))
        self._inserts = []
        for part, (table_name, (start, end)) in enumerate(zip(self.table_names, self._slices)):
            physical = [f"c{index + 1}" for index in range(start, end)]
            definitions = ["row_ordinal INTEGER PRIMARY KEY"]
            definitions += [f"{short} {_SQLITE_TYPE.get(storage_kind(column), 'TEXT')}"
                            for short, column in zip(physical, self.columns[start:end])]
            connection.execute(f"CREATE TABLE {table_name} ({','.join(definitions)})")
            self._inserts.append(f"INSERT INTO {table_name} VALUES ({','.join('?' * (end - start + 1))})")
            connection.executemany("INSERT INTO copy_layout VALUES(?,?,?,?,?,?,?,?,?)", [
                (table_id, part, table_name, column.id, column.name, start + offset + 1, short,
                 storage_kind(column), column.scale)
                for offset, (short, column) in enumerate(zip(physical, self.columns[start:end]))])
        connection.executemany("INSERT INTO copy_not_copied VALUES(?,?,?,?)", [
            (table_id, name, column.name, column.reason or "private")
            for column in columns if not column.copied])

    def add(self, batch: Iterable[Sequence[Any]]) -> None:
        """Rows as sequences in the order of `source_names`."""
        converters, width = self._converters, len(self._converters)
        ready: list[list[Any]] = []
        for row in batch:
            if len(row) != width:
                raise CopyWriteError("row_column_missing")
            values = [convert(value) for convert, value in zip(converters, row)]
            self.rows += 1
            hashed = values
            if self._binary:
                hashed = list(values)
                for index in self._binary:
                    if hashed[index] is not None:
                        hashed[index] = base64.b64encode(hashed[index]).decode("ascii")
            data = canonical_json(hashed).encode("utf-8", "surrogatepass")
            self._digest.update(len(data).to_bytes(8, "big"))
            self._digest.update(data)
            values.insert(0, self.rows)
            ready.append(values)
        connection = self.owner.connection
        if len(self._slices) == 1:
            connection.executemany(self._inserts[0], ready)
        else:
            for insert, (start, end) in zip(self._inserts, self._slices):
                connection.executemany(insert, [[row[0], *row[start + 1:end + 1]] for row in ready])
        self.owner.check_size()
        if self.owner.on_progress is not None:
            self.owner.on_progress(self.name, self.rows)

    def add_mappings(self, rows: Iterable[Mapping[str, Any]]) -> None:
        """Typed rows by column id or name (CSV, Excel). Taken one batch at a time."""
        batch: list[list[Any]] = []
        for row in rows:
            if not isinstance(row, Mapping):
                raise CopyWriteError("invalid_row")
            try:
                batch.append([row[column.id] if column.id in row else row[column.name] for column in self.columns])
            except KeyError as exc:
                raise CopyWriteError("row_column_missing") from exc
            if len(batch) >= self.owner.batch_size:
                self.add(batch)
                batch = []
        self.add(batch)

    def discard(self) -> None:
        """Take this table out of the staging file again, to read it once more."""
        connection = self.owner.connection
        for name in self.table_names:
            connection.execute(f"DROP TABLE {name}")
        for table in ("copy_layout", "copy_not_copied"):
            connection.execute(f"DELETE FROM {table} WHERE table_id=?", (self.table_id,))

    def close(self, *, expected_count: int | None = None, consistency_basis: str = "unestablished") -> CopyWriteResult:
        """All rows are there or the whole copy is refused. `copy_complete` says that and nothing else; how consistent the
        reading was stands beside it."""
        if expected_count is not None and self.rows != expected_count:
            raise CopyWriteError("count_mismatch")
        rows_hash = self._digest.hexdigest()
        counts = Counts(source=self.rows, accepted=self.rows, superseded=0, rejected=0, excluded=0)
        coverage = self.template.coverage
        entry = self.template.model_copy(update={"counts": counts, "rows_hash": rows_hash, "coverage": coverage.model_copy(
            update={"copy_complete": True,
                    "reasons": tuple(dict.fromkeys((*coverage.reasons, f"consistency_basis:{consistency_basis}")))})})
        self.owner.connection.execute("INSERT INTO copy_tables VALUES(?,?,?,?,?,1)",
                                      (self.table_id, self.name, self.rows, rows_hash, consistency_basis))
        kinds = tuple((column.id, storage_kind(column)) for column in self.columns)
        return CopyWriteResult(self.table_id, self.table_names, counts, rows_hash, kinds, consistency_basis, entry)


class CopyBuilder:
    """`with CopyBuilder(...) as copy:` open and fill the tables, then `copy.finish()`. Without `finish`, or after an
    error, the staging file is thrown away and the last good copy stays."""

    def __init__(self, destination: str | Path, *, batch_size: int, largest_copy_bytes: int, max_sqlite_columns: int,
                 on_progress: Callable[[str, int], None] | None = None):
        if batch_size < 1 or largest_copy_bytes < 1 or max_sqlite_columns < 2:
            raise CopyWriteError("invalid_copy_limits")
        self.destination = Path(destination)
        self.batch_size, self.largest_copy_bytes = batch_size, largest_copy_bytes
        self.max_sqlite_columns, self.on_progress = max_sqlite_columns, on_progress
        self.connection: sqlite3.Connection
        self._stage: Path | None = None
        self._number = 0
        self._secret: bytes | None = None
        self._rules_read: set[int] = set()

    def add_source_text(self, connector: Any, *, schema: str, table: str, table_id: str,
                        columns: Sequence[CopyColumn]) -> None:
        """What the source says about this table (descriptions, columns it cannot give) and, once for each database, the
        SQL text of its rules. A part that cannot be read is named as not copied; it never stops the copy."""
        about, rules = getattr(connector, "read_about", None), getattr(connector, "read_rules", None)
        if callable(about):
            try:
                found = about(schema=schema, table=table)
            except EgressBlockedError:
                raise
            except Exception:  # noqa: BLE001 - named below
                self.not_copied(f"{schema}.{table}", "descriptions_not_read")
            else:
                ids = {column.name: column.id for column in columns}
                said = [(table_id, None, found["table"])] if found["table"] else []
                said += [(table_id, ids[name], text) for name, text in found["columns"].items() if name in ids]
                self.connection.executemany("INSERT INTO copy_about VALUES(?,?,?)", said)
                for name, reason in found["left_out"]:
                    if name not in ids:
                        self.not_copied(f"{schema}.{table}", reason, name)
        if callable(rules) and id(connector) not in self._rules_read:
            self._rules_read.add(id(connector))
            try:
                listed = rules()
            except EgressBlockedError:
                raise
            except Exception:  # noqa: BLE001 - named below
                self.not_copied(f"{schema}: SQL text of views and rules", "text_not_readable")
                return
            for kind, name, body in listed:
                if body is None:
                    self.not_copied(f"{kind} {name}", "text_not_readable")
                else:
                    self.connection.execute("INSERT OR IGNORE INTO copy_rules VALUES(?,?,?)", (kind, name, body))

    def secret(self) -> bytes:
        """The key of the one-way codes, made at the first Build; the copy keeps only which key it was."""
        if self._secret is None:
            self._secret = private_codes.key(create=True)
            self.connection.execute("INSERT INTO copy_key VALUES(?)", (private_codes.fingerprint(self._secret),))
        return self._secret

    def __enter__(self) -> "CopyBuilder":
        self.destination.parent.mkdir(parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(prefix="copy-stage-", suffix=".sqlite", dir=self.destination.parent)
        os.close(handle)
        self._stage = Path(name)
        self.connection = sqlite3.connect(self._stage)
        # The staging file is thrown away on any failure, so it needs no journal; it is flushed to disk before it replaces.
        self.connection.execute("PRAGMA journal_mode=OFF")
        self.connection.execute("PRAGMA synchronous=OFF")
        self.connection.execute("BEGIN")
        for statement in (
            "CREATE TABLE copy_tables (table_id TEXT PRIMARY KEY,source_name TEXT NOT NULL,rows INTEGER NOT NULL,"
            "rows_hash TEXT NOT NULL,consistency_basis TEXT NOT NULL,copy_complete INTEGER NOT NULL)",
            "CREATE TABLE copy_layout (table_id TEXT NOT NULL,part_index INTEGER NOT NULL,physical_table TEXT NOT NULL,"
            "column_id TEXT NOT NULL,column_name TEXT NOT NULL,column_ordinal INTEGER NOT NULL,"
            "physical_column TEXT NOT NULL,storage_kind TEXT NOT NULL,scale INTEGER,PRIMARY KEY(table_id,column_id))",
            "CREATE TABLE copy_key (fingerprint TEXT NOT NULL)",
            "CREATE TABLE copy_about (table_id TEXT NOT NULL,column_id TEXT,text TEXT NOT NULL)",
            "CREATE TABLE copy_rules (kind TEXT NOT NULL,object TEXT NOT NULL,body TEXT NOT NULL,"
            "PRIMARY KEY(kind,object,body))",
            "CREATE TABLE copy_not_copied (table_id TEXT,source_name TEXT NOT NULL,column_name TEXT,reason TEXT NOT NULL)",
            "CREATE TABLE copy_exceptions (table_id TEXT NOT NULL,row_ordinal INTEGER NOT NULL,column_id TEXT,"
            "state TEXT NOT NULL,reason TEXT,decision_id TEXT,superseded_by TEXT)",
        ):
            self.connection.execute(statement)
        return self

    def __exit__(self, *_error: Any) -> None:
        if self._stage is not None:
            self.connection.close()
            self._stage.unlink(missing_ok=True)
            self._stage = None

    def next_number(self) -> int:
        self._number += 1
        return self._number

    def check_size(self) -> None:
        pages = self.connection.execute("PRAGMA page_count").fetchone()[0]
        size = self.connection.execute("PRAGMA page_size").fetchone()[0]
        if pages * size > self.largest_copy_bytes:
            raise CopyWriteError("copy_size_limit")

    def table(self, table_id: str, *, columns: Sequence[CopyColumn], copy_table_template: CopyTable,
              name: str = "") -> CopyTableWriter:
        try:
            return CopyTableWriter(self, table_id=table_id, name=name or table_id, columns=columns,
                                   template=copy_table_template)
        except sqlite3.Error as exc:
            raise CopyWriteError("copy_write_failed") from exc

    def not_copied(self, source_name: str, reason: str, column_name: str | None = None) -> None:
        """A selected thing that is not in the copy is named with the reason (a view, for example)."""
        self.connection.execute("INSERT INTO copy_not_copied VALUES(NULL,?,?,?)", (source_name, column_name, reason))

    def finish(self) -> int:
        """Replace the last good copy, once. Returns the file size."""
        assert self._stage is not None
        self.check_size()
        self.connection.commit()
        self.connection.close()
        with open(self._stage, "rb+") as handle:
            os.fsync(handle.fileno())
        size = self._stage.stat().st_size
        try:
            os.replace(self._stage, self.destination)
        except OSError as exc:
            raise CopyWriteError("copy_in_use") from exc
        self._stage = None
        return size


def copy_from_connector(copy: CopyBuilder, *, connector: Any, schema: str, table: str, table_id: str,
                        columns: Sequence[CopyColumn], timeout_sec: float, copy_table_template: CopyTable,
                        name: str = "", change_retries: int = 0, accept_unaligned: bool = False) -> CopyWriteResult:
    """One table from the connector's stream, written while it is read. All tables of one connector are read in one
    transaction where the source has a snapshot.

    Equal row counts are no proof of one moment: values can change. Without a snapshot the copy is refused with
    "source_changed_during_copy", as is a table whose row count kept changing (read again `change_retries` times). Only the
    admin's own choice (`accept_unaligned`) takes the reading, and then its consistency basis says it is not one moment."""
    hold = getattr(connector, "hold_snapshot", None)
    if callable(hold):
        hold()
    copy.add_source_text(connector, schema=schema, table=table, table_id=table_id, columns=columns)
    for attempt in range(change_retries + 1):
        writer = copy.table(table_id, columns=columns, copy_table_template=copy_table_template,
                            name=name or f"{schema}.{table}")
        metadata = connector.stream_table(schema=schema, table=table, columns=writer.source_names,
                                          batch_size=copy.batch_size, timeout_sec=timeout_sec, on_rows=writer.add)
        expected = int(metadata.get("catalog_count", metadata["count"]))
        basis = str(metadata["basis"])
        if writer.rows == expected:
            if basis != "unestablished":
                return writer.close(expected_count=expected, consistency_basis=basis)
            if accept_unaligned:
                return writer.close(expected_count=expected, consistency_basis=NOT_ONE_MOMENT)
            raise CopyWriteError("source_changed_during_copy")
        if attempt == change_retries:
            break
        writer.discard()
    if accept_unaligned:
        return writer.close(consistency_basis=NOT_ONE_MOMENT)
    raise CopyWriteError("source_changed_during_copy" if change_retries else "count_mismatch")


class _ExactSum:
    """SUM without a silent overflow or a float: whole numbers and decimal text, any size."""

    def __init__(self) -> None:
        self.total = Decimal(0)
        self.seen = False

    def step(self, value: Any) -> None:
        if value is not None:
            self.total = _EXACT.add(self.total, Decimal(str(value)))
            self.seen = True

    def finalize(self) -> str | None:
        return format(self.total, "f") if self.seen else None


def register_exact_sum(connection: sqlite3.Connection) -> None:
    """`exact_sum(column)`: the sum as text. SQLite's own SUM stops with an error above 63 bits, and would add decimal
    text as floating point."""
    connection.create_aggregate("exact_sum", 1, _ExactSum)
