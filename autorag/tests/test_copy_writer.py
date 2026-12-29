from __future__ import annotations

import sqlite3
import weakref
from collections.abc import Mapping
from decimal import Decimal

import pytest

from autorag.engine.copy_writer import CopyColumn, CopyWriteError, copy_from_connector, write_rows
from autorag.engine.canonical_copy import CopyTable, Counts
from autorag.engine.source_package import Coverage, Rights


def _template(table_id, columns):
    return CopyTable(table_id=table_id, schema_hash="a" * 64, source_column_ids=tuple(column.id for column in columns if not column.private),
        canonical_column_ids=(), group_id=None, map_hash=None,
        counts=Counts(source=0, accepted=0, superseded=0, rejected=0, excluded=0), rows_hash="a" * 64,
        coverage=Coverage(inventory_complete=True, inventory_hash="a" * 64, units=(), copy_complete=False,
                          schema_complete=True, profiles_complete=False, reasons=()),
        rights=Rights(policy_id="policy", revision="a" * 64, resource_ids=(table_id,), row_scope_id="rows",
                      allowed_roles=("analyst",), deny_roles=(), admin_only=False), data_time_id="time")


def test_25000_rows_stream_without_collection_and_preserve_null_zero_empty(tmp_path):
    seen = 0
    def rows():
        nonlocal seen
        for index in range(25000):
            seen += 1
            yield {"id": index, "amount": None if index == 0 else Decimal("0.000000000"), "note": "" if index == 1 else None}
    destination = tmp_path / "copy.sqlite"
    columns = (CopyColumn("id", "id", "int"), CopyColumn("amount", "amount", "decimal", precision=38, scale=9), CopyColumn("note", "note", "text"))
    result = write_rows(destination, table_id="table", columns=columns,
        rows=rows(), batch_size=127, largest_copy_bytes=10000000, max_sqlite_columns=50,
        copy_table_template=_template("table", columns))
    with sqlite3.connect(destination) as connection:
        values = connection.execute('SELECT amount,note FROM "table" WHERE row_ordinal IN (1,2)').fetchall()
    assert result.counts.source == 25000 and seen == 25000
    assert result.copy_table.counts.source == 25000
    assert values == [(None, None), (0, "")]


def test_decimal_38_9_is_exact_when_integer_storage_would_overflow(tmp_path):
    destination = tmp_path / "copy.sqlite"
    columns = (CopyColumn("amount", "amount", "decimal", precision=38, scale=9),)
    write_rows(destination, table_id="table", columns=columns,
               rows=({"amount": Decimal("12345678901234567890123456789.123456789")},), batch_size=3,
               largest_copy_bytes=1000000, max_sqlite_columns=50, copy_table_template=_template("table", columns))
    with sqlite3.connect(destination) as connection:
        stored = connection.execute('SELECT amount FROM "table"').fetchone()[0]
        scale = connection.execute("SELECT scale FROM copy_layout WHERE column_id='amount'").fetchone()[0]
    assert stored == "12345678901234567890123456789.123456789"
    assert scale == 9


def test_private_column_is_not_selected_or_written(tmp_path):
    destination = tmp_path / "copy.sqlite"
    column = CopyColumn("secret", "secret", "text", private=True)
    columns = (column, CopyColumn("safe", "safe", "int"))
    write_rows(destination, table_id="table", columns=columns,
               rows=({"secret": "sensitive", "safe": 1},), batch_size=2,
               largest_copy_bytes=1000000, max_sqlite_columns=50, copy_table_template=_template("table", columns))
    with sqlite3.connect(destination) as connection:
        sql = connection.execute("SELECT sql FROM sqlite_master WHERE type='table'").fetchone()[0]
        assert "secret" not in sql


def test_failure_discards_stage_and_keeps_last_good_copy(tmp_path):
    destination = tmp_path / "copy.sqlite"
    columns = (CopyColumn("id", "id", "int"),)
    write_rows(destination, table_id="table", columns=columns, rows=({"id": 8},),
               batch_size=2, largest_copy_bytes=1000000, max_sqlite_columns=50, copy_table_template=_template("table", columns))
    def broken_rows():
        yield {"id": 9}
        raise RuntimeError("broken")
    with pytest.raises(CopyWriteError):
        write_rows(destination, table_id="table", columns=columns, rows=broken_rows(),
                   batch_size=2, largest_copy_bytes=1000000, max_sqlite_columns=50, copy_table_template=_template("table", columns))
    with sqlite3.connect(destination) as connection:
        assert connection.execute('SELECT id FROM "table"').fetchall() == [(8,)]


def test_count_mismatch_refuses_and_keeps_old_copy(tmp_path):
    destination = tmp_path / "copy.sqlite"
    columns = (CopyColumn("id", "id", "int"),)
    write_rows(destination, table_id="table", columns=columns, rows=({"id": 8},),
               batch_size=2, largest_copy_bytes=1000000, max_sqlite_columns=50, copy_table_template=_template("table", columns))
    with pytest.raises(CopyWriteError):
        write_rows(destination, table_id="table", columns=columns, rows=({"id": 9},),
                   batch_size=2, largest_copy_bytes=1000000, max_sqlite_columns=50, expected_count=2,
                   copy_table_template=_template("table", columns))
    with sqlite3.connect(destination) as connection:
        assert connection.execute('SELECT id FROM "table"').fetchall() == [(8,)]


def test_connector_stream_does_not_select_private_columns_and_preserves_consistency_basis(tmp_path):
    class FakeConnector:
        def stream_table(self, *, schema, table, columns, batch_size, timeout_sec, on_rows):
            assert columns == ("safe",)
            on_rows(({"safe": 7}, {"safe": 8}))
            return {"count": 2, "catalog_count": 2, "basis": "transaction_snapshot"}
    columns = (CopyColumn("private-id", "secret", "text", private=True), CopyColumn("safe-id", "safe", "int"))
    result = copy_from_connector(tmp_path / "copy.sqlite", connector=FakeConnector(), schema="dbo", table="calls",
        table_id="table", columns=columns, batch_size=2, timeout_sec=30,
        largest_copy_bytes=1000000, max_sqlite_columns=50, copy_table_template=_template("table", columns))
    assert result.counts.source == 2
    assert result.consistency_basis == "transaction_snapshot"


def test_all_private_columns_stream_only_row_occurrences(tmp_path):
    class FakeConnector:
        def stream_table(self, *, schema, table, columns, batch_size, timeout_sec, on_rows):
            assert columns == ()
            on_rows(({}, {}, {}))
            return {"count": 3, "catalog_count": 3, "basis": "unestablished"}
    columns = (CopyColumn("private-id", "secret", "text", private=True),)
    result = copy_from_connector(tmp_path / "copy.sqlite", connector=FakeConnector(), schema="dbo", table="calls",
        table_id="table", columns=columns, batch_size=2, timeout_sec=30, largest_copy_bytes=1000000,
        max_sqlite_columns=50, copy_table_template=_template("table", columns))
    assert result.counts.source == 3


def test_writer_does_not_collect_source_row_objects(tmp_path):
    class Row(Mapping):
        __slots__ = ("values", "__weakref__")
        def __init__(self, ordinal): self.values = {"id": ordinal}
        def __getitem__(self, key): return self.values[key]
        def __iter__(self): return iter(self.values)
        def __len__(self): return len(self.values)

    class GuardedRows:
        def __init__(self): self.references = []
        def __iter__(self): return self
        def __next__(self):
            if len(self.references) >= 5000: raise StopIteration
            if sum(reference() is not None for reference in self.references) > 1:
                raise AssertionError("writer retained prior source rows")
            row = Row(len(self.references))
            self.references.append(weakref.ref(row))
            return row

    columns = (CopyColumn("id", "id", "int"),)
    result = write_rows(tmp_path / "copy.sqlite", table_id="table", columns=columns,
        rows=GuardedRows(), batch_size=23, largest_copy_bytes=1000000, max_sqlite_columns=50,
        copy_table_template=_template("table", columns))
    assert result.counts.source == 5000


def test_wide_copy_splits_physical_tables_on_shared_row_ordinal(tmp_path):
    columns = tuple(CopyColumn(f"column-{index}", f"field_{index}", "int") for index in range(5))
    rows = ({f"column-{index}": index for index in range(5)}, {f"column-{index}": index + 10 for index in range(5)})
    result = write_rows(tmp_path / "wide.sqlite", table_id="wide", columns=columns, rows=rows,
        batch_size=2, largest_copy_bytes=1000000, max_sqlite_columns=3,
        copy_table_template=_template("wide", columns))
    assert len(result.table_names) == 3
    with sqlite3.connect(tmp_path / "wide.sqlite") as connection:
        ordinals = [connection.execute(f"SELECT row_ordinal FROM \"{name}\"").fetchall() for name in result.table_names]
        layout = connection.execute("SELECT COUNT(*) FROM copy_layout").fetchone()[0]
    assert ordinals == [[(1,), (2,)]] * 3
    assert layout == 5
