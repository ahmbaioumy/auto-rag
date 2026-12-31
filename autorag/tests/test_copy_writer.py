from __future__ import annotations

import datetime as dt
import sqlite3
import weakref
from collections.abc import Mapping
from contextlib import closing
from decimal import Decimal

import pytest

from autorag.engine.canonical_copy import CopyTable, Counts
from autorag.engine.copy_writer import (
    CopyBuilder, CopyColumn, CopyWriteError, NOT_ONE_MOMENT, copy_from_connector, register_exact_sum,
)
from autorag.engine.source_package import Coverage, Rights


def _template(table_id, columns):
    return CopyTable(table_id=table_id, schema_hash="a" * 64,
        source_column_ids=tuple(c.id for c in columns if not c.private and not c.reason),
        canonical_column_ids=(), group_id=None, map_hash=None,
        counts=Counts(source=0, accepted=0, superseded=0, rejected=0, excluded=0), rows_hash="a" * 64,
        coverage=Coverage(inventory_complete=True, inventory_hash="a" * 64, units=(), copy_complete=False,
                          schema_complete=True, profiles_complete=False, reasons=()),
        rights=Rights(policy_id="policy", revision="a" * 64, resource_ids=(table_id,), row_scope_id="rows",
                      allowed_roles=("analyst",), deny_roles=(), admin_only=False), data_time_id="time")


def _builder(path, **changes):
    limits = {"batch_size": 127, "largest_copy_bytes": 50_000_000, "max_sqlite_columns": 2000, **changes}
    return CopyBuilder(path, **limits)


def _one(path, columns, rows, table_id="table", **changes):
    with _builder(path, **changes) as copy:
        writer = copy.table(table_id, columns=columns, copy_table_template=_template(table_id, columns))
        writer.add_mappings(rows)
        result = writer.close()
        copy.finish()
    return result


def _query(path, sql):
    with closing(sqlite3.connect(path)) as connection:
        return connection.execute(sql).fetchall()


class _Connector:
    """Stands for the one-transaction stream: `tables` maps a name to rows (tuples in the order asked for)."""

    def __init__(self, tables, *, breaks=None, basis="transaction_snapshot", extra_count=0):
        self.tables, self.breaks, self.basis, self.extra_count = tables, breaks, basis, extra_count
        self.asked = []

    def stream_table(self, *, schema, table, columns, batch_size, timeout_sec, on_rows):
        self.asked.append((table, columns, timeout_sec))
        rows = self.tables[table]
        for start in range(0, len(rows), batch_size):
            if table == self.breaks and start:
                raise ConnectionError("broken")
            on_rows(rows[start:start + batch_size])
        return {"count": len(rows), "catalog_count": len(rows) + self.extra_count, "basis": self.basis}


def _copy_tables(path, connector, names, columns, **changes):
    with _builder(path, **changes) as copy:
        results = [copy_from_connector(copy, connector=connector, schema="dbo", table=name, table_id=name,
                                       columns=columns, timeout_sec=900, copy_table_template=_template(name, columns))
                   for name in names]
        copy.finish()
    return results


ID = (CopyColumn("id", "id", "int"),)


def test_25000_rows_keep_null_zero_and_empty_apart(tmp_path):
    columns = (CopyColumn("id", "id", "int"), CopyColumn("amount", "amount", "decimal", precision=18, scale=9),
               CopyColumn("note", "note", "text"))
    rows = ({"id": i, "amount": None if i == 0 else Decimal("0.000000000"), "note": "" if i == 1 else None}
            for i in range(25000))
    result = _one(tmp_path / "c.sqlite", columns, rows)
    assert result.counts.source == 25000 and result.copy_table.coverage.copy_complete
    assert _query(tmp_path / "c.sqlite", "SELECT c2,c3 FROM t1 WHERE row_ordinal IN (1,2)") == [(None, None), (0, "")]


def test_all_tables_stand_in_one_file_and_are_calculated_together(tmp_path):
    names = [f"month_{i:02d}" for i in range(24)]  # SQLite attaches only about 10 files
    connector = _Connector({name: [(i,), (i + 1,)] for i, name in enumerate(names)})
    _copy_tables(tmp_path / "c.sqlite", connector, names, ID)
    union = " UNION ALL ".join(f"SELECT c1 FROM t{i}" for i in range(1, 25))
    assert _query(tmp_path / "c.sqlite", f"SELECT COUNT(*),SUM(c1) FROM ({union})") == [(48, 576)]
    assert _query(tmp_path / "c.sqlite", "SELECT source_name,rows FROM copy_tables WHERE table_id='month_23'") == [
        ("dbo.month_23", 2)]
    assert [path.name for path in tmp_path.iterdir()] == ["c.sqlite"]


def test_a_break_in_table_17_leaves_the_old_copy_untouched(tmp_path):
    names = [f"m{i}" for i in range(20)]
    _copy_tables(tmp_path / "c.sqlite", _Connector({name: [(1,)] for name in names}), names, ID)
    before = (tmp_path / "c.sqlite").read_bytes()
    broken = _Connector({name: [(2,), (3,)] for name in names}, breaks="m16")
    with pytest.raises(ConnectionError):
        _copy_tables(tmp_path / "c.sqlite", broken, names, ID, batch_size=1)
    assert (tmp_path / "c.sqlite").read_bytes() == before
    assert [path.name for path in tmp_path.iterdir()] == ["c.sqlite"]


def test_count_mismatch_refuses_and_keeps_the_old_copy(tmp_path):
    _copy_tables(tmp_path / "c.sqlite", _Connector({"a": [(8,)]}), ["a"], ID)
    with pytest.raises(CopyWriteError, match="count_mismatch"):
        _copy_tables(tmp_path / "c.sqlite", _Connector({"a": [(9,)]}, extra_count=1), ["a"], ID)
    assert _query(tmp_path / "c.sqlite", "SELECT c1 FROM t1") == [(8,)]


def test_rows_go_straight_into_the_staging_file_with_the_copy_time_limit(tmp_path):
    progress, stages = [], []

    def note(name, rows):
        progress.append(rows)
        stages.append(sorted(path.suffix for path in tmp_path.iterdir()))

    connector = _Connector({"a": [(i,) for i in range(1000)]})
    _copy_tables(tmp_path / "c.sqlite", connector, ["a"], ID, batch_size=400, on_progress=note)
    assert progress[:3] == [400, 800, 1000]
    assert all(files == [".sqlite"] for files in stages)  # one staging file, no second file of the rows
    assert connector.asked[0][2] == 900


def test_names_that_differ_only_in_case_are_two_columns(tmp_path):
    columns = (CopyColumn("1", "Code", "text"), CopyColumn("2", "code", "text"),
               CopyColumn("3", "row_ordinal", "int"))
    _one(tmp_path / "c.sqlite", columns, [{"1": "a", "2": "b", "3": 7}])
    assert _query(tmp_path / "c.sqlite", "SELECT c1,c2,c3,row_ordinal FROM t1") == [("a", "b", 7, 1)]
    assert _query(tmp_path / "c.sqlite", "SELECT column_name,physical_column FROM copy_layout ORDER BY column_ordinal") == [
        ("Code", "c1"), ("code", "c2"), ("row_ordinal", "c3")]


def test_completeness_and_consistency_basis_stand_side_by_side(tmp_path):
    result, = _copy_tables(tmp_path / "c.sqlite", _Connector({"a": [(1,)]}), ["a"], ID)
    assert result.copy_table.coverage.copy_complete
    assert "consistency_basis:transaction_snapshot" in result.copy_table.coverage.reasons
    assert _query(tmp_path / "c.sqlite", "SELECT copy_complete,consistency_basis FROM copy_tables") == [
        (1, "transaction_snapshot")]


def test_every_type_arrives_exactly(tmp_path):
    values = {
        "dec38": ("decimal", 38, 9, "decimal", Decimal("12345678901234567890123456789.123456789")),
        "tiny": ("decimal", 38, 9, "decimal", Decimal("-0.000000001")),
        "money": ("decimal", 19, 4, "money", Decimal("-922337203685477.5808")),
        "big": ("int", 19, 0, "bigint", -(2 ** 63)),
        "float": ("float64", 53, 0, "float", 1.7976931348623157e308),
        "bit": ("bool", 1, 0, "bit", True),
        "date": ("date", 10, 0, "date", "0001-01-01"),
        "time": ("time", 16, 7, "time", "23:59:59.9999999"),
        "dt2": ("datetime", 27, 7, "datetime2", "9999-12-31T23:59:59.9999999"),
        "dto": ("datetime", 34, 7, "datetimeoffset", "2025-05-21 10:11:12.1234567 +03:00"),
        "guid": ("text", 0, 0, "uniqueidentifier", "6F9619FF-8B86-D011-B42D-00CF4FC964FF"),
        "long": ("text", 0, 0, "nvarchar", "مرحبا" * 20000),
        "bytes": ("binary", 0, 0, "varbinary", b"\x00\xff\x10"),
        "when": ("datetime", 23, 3, "datetime", dt.datetime(2025, 5, 21, 1, 2, 3, 4000)),
    }
    columns = tuple(CopyColumn(name, name, kind, precision=p, scale=s, native=native)
                    for name, (kind, p, s, native, _value) in values.items())
    _one(tmp_path / "c.sqlite", columns, [{name: item[4] for name, item in values.items()}])
    row = _query(tmp_path / "c.sqlite", "SELECT * FROM t1")[0][1:]
    stored = dict(zip(values, row))
    assert stored["dec38"] == "12345678901234567890123456789.123456789"
    assert stored["tiny"] == "-0.000000001"
    assert stored["money"] == -(2 ** 63) and stored["big"] == -(2 ** 63) and stored["bit"] == 1
    assert stored["when"] == "2025-05-21T01:02:03.004000"
    for name in ("float", "date", "time", "dt2", "dto", "guid", "long", "bytes"):
        assert stored[name] == values[name][4], name


def test_sums_above_63_bits_are_never_silent(tmp_path):
    columns = (CopyColumn("n", "n", "int"), CopyColumn("d", "d", "decimal", precision=38, scale=9))
    _one(tmp_path / "c.sqlite", columns,
         [{"n": 2 ** 62, "d": Decimal("12345678901234567890.000000001")} for _ in range(3)])
    with closing(sqlite3.connect(tmp_path / "c.sqlite")) as connection:
        with pytest.raises(sqlite3.OperationalError, match="overflow"):
            connection.execute("SELECT SUM(c1) FROM t1").fetchall()
        register_exact_sum(connection)
        assert connection.execute("SELECT exact_sum(c1),exact_sum(c2) FROM t1").fetchone() == (
            str(3 * 2 ** 62), "37037036703703703670.000000003")


def test_columns_that_are_not_copied_are_named_with_the_reason(tmp_path):
    columns = (CopyColumn("s", "secret", "text", private=True), CopyColumn("g", "place", "text", reason="type_not_supported"),
               CopyColumn("safe", "safe", "int"))
    connector = _Connector({"a": [(1,)]})
    _copy_tables(tmp_path / "c.sqlite", connector, ["a"], columns)
    assert connector.asked[0][1] == ("safe",)  # a private column is never selected
    assert _query(tmp_path / "c.sqlite", "SELECT column_name,reason FROM copy_not_copied") == [
        ("secret", "private"), ("place", "type_not_supported")]


def test_a_table_with_every_column_private_keeps_its_row_count(tmp_path):
    columns = (CopyColumn("s", "secret", "text", private=True),)
    result, = _copy_tables(tmp_path / "c.sqlite", _Connector({"a": [(), (), ()]}), ["a"], columns)
    assert result.counts.source == 3


def test_1200_columns_arrive(tmp_path):
    columns = tuple(CopyColumn(f"id{i}", f"field_{i}", "int") for i in range(1200))
    _one(tmp_path / "c.sqlite", columns, [{f"id{i}": i for i in range(1200)}])
    assert _query(tmp_path / "c.sqlite", "SELECT c1,c1200 FROM t1") == [(0, 1199)]


def test_wide_copy_splits_physical_tables_on_shared_row_ordinal(tmp_path):
    columns = tuple(CopyColumn(f"c{i}", f"field_{i}", "int") for i in range(5))
    result = _one(tmp_path / "w.sqlite", columns, [{f"c{i}": i for i in range(5)}] * 2, max_sqlite_columns=3)
    assert len(result.table_names) == 3
    assert [_query(tmp_path / "w.sqlite", f"SELECT row_ordinal FROM {name}") for name in result.table_names] == [
        [(1,), (2,)]] * 3


def test_copy_larger_than_allowed_is_refused(tmp_path):
    with pytest.raises(CopyWriteError, match="copy_size_limit"):
        _one(tmp_path / "c.sqlite", ID, ({"id": i} for i in range(100000)), largest_copy_bytes=100000)
    assert not list(tmp_path.iterdir())


def test_writer_does_not_collect_source_row_objects(tmp_path):
    class Row(Mapping):
        __slots__ = ("values", "__weakref__")
        def __init__(self, ordinal): self.values = {"id": ordinal}
        def __getitem__(self, key): return self.values[key]
        def __iter__(self): return iter(self.values)
        def __len__(self): return len(self.values)

    references = []

    def rows():
        for index in range(5000):
            if sum(reference() is not None for reference in references) > 1:
                raise AssertionError("writer retained prior source rows")
            row = Row(index)
            references.append(weakref.ref(row))
            yield row

    assert _one(tmp_path / "c.sqlite", ID, rows(), batch_size=23).counts.source == 5000


class _Changing(_Connector):
    """The table loses a row while it is read, `times` times."""

    def __init__(self, tables, times):
        super().__init__(tables, basis="unestablished")
        self.times = times

    def stream_table(self, **asked):
        metadata = super().stream_table(**asked)
        if self.times:
            self.times -= 1
            metadata["catalog_count"] += 1
        return metadata


def _changing_copy(path, times, **choice):
    with _builder(path) as copy:
        result = copy_from_connector(copy, connector=_Changing({"t": [(1,), (2,)]}, times), schema="dbo", table="t",
                                     table_id="t", columns=ID, timeout_sec=900,
                                     copy_table_template=_template("t", ID), **choice)
        copy.finish()
    return result


def test_a_table_that_changed_is_read_again(tmp_path):
    result = _changing_copy(tmp_path / "c.sqlite", 2, change_retries=2, accept_unaligned=True)
    assert result.counts.source == 2 and result.consistency_basis == NOT_ONE_MOMENT
    assert _query(tmp_path / "c.sqlite", "SELECT COUNT(*) FROM copy_layout") == [(1,)]
    assert len(_query(tmp_path / "c.sqlite", "SELECT name FROM sqlite_master WHERE name LIKE 't%'")) == 1


def test_a_table_that_keeps_changing_is_refused_unless_the_admin_takes_it_with_the_note(tmp_path):
    with pytest.raises(CopyWriteError, match="source_changed_during_copy"):
        _changing_copy(tmp_path / "c.sqlite", 9, change_retries=2)
    assert not (tmp_path / "c.sqlite").exists()
    result = _changing_copy(tmp_path / "c.sqlite", 9, change_retries=2, accept_unaligned=True)
    assert result.consistency_basis == NOT_ONE_MOMENT
    assert _query(tmp_path / "c.sqlite", "SELECT consistency_basis FROM copy_tables") == [(NOT_ONE_MOMENT,)]
