from __future__ import annotations

import datetime as dt
import re

from autorag.engine import discovery
from autorag.engine.config import ConfigService
from autorag.engine.discovery import BlindSpot, ColumnInfo, Snapshot, TableInfo
from autorag.engine.sql_package_adapter import CatalogColumn, apply_mapped_privacy, copy_columns, package_snapshot
from autorag.engine.source_package import Rights
from autorag.engine.source_registry import SourceRegistry


def test_snapshot_produces_table_with_three_privacy_states_and_type_evidence(tmp_path):
    snapshot = Snapshot(dialect="tsql", tables=[TableInfo(schema_name="dbo", name="calls", row_count=4,
        columns=[ColumnInfo(name="call_id", type_name="text", declared_type_name="nvarchar", nullable=False,
                            ordinal=1, sensitive=True, sensitive_reason="identity"),
                 ColumnInfo(name="call_date", type_name="date", declared_type_name="nvarchar", nullable=True,
                            ordinal=2, checked=True, date_form="iso_day", looks="text"),
                 ColumnInfo(name="wait", type_name="decimal", declared_type_name="decimal", nullable=True,
                            ordinal=3, checked=False)])],
        blind_spots=[BlindSpot(reason_id="profiling_capped", message="profile capped", schema_name="dbo", table="calls")])
    catalogue = {("dbo", "calls", "call_id"): CatalogColumn(precision=0, scale=0, declared_length=40, collation="Latin1_General_100_CI_AS"),
                 ("dbo", "calls", "call_date"): CatalogColumn(precision=None, scale=None, declared_length=10, collation="Latin1_General_100_CI_AS"),
                 ("dbo", "calls", "wait"): CatalogColumn(precision=38, scale=9, declared_length=17, collation=None)}
    rights = Rights(policy_id="policy", revision="a" * 64, resource_ids=(), row_scope_id="rows",
                    allowed_roles=("analyst",), deny_roles=(), admin_only=False)
    packages = package_snapshot(snapshot, registry=SourceRegistry(tmp_path / "ids.sqlite"), server_name="server",
                                database_name="db", rights=rights, catalogue=catalogue,
                                captured_at=dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc))
    package = packages[0]
    columns = {column.resource.name: column for column in package.payload.columns}
    assert columns["call_id"].privacy == "private"
    assert columns["call_date"].type.kind == "text"
    assert columns["call_date"].type.native_name == "nvarchar"
    assert columns["call_date"].comment
    assert columns["wait"].privacy == "unclassified"
    assert columns["wait"].type.precision == 38 and columns["wait"].type.scale == 9
    assert package.coverage.units


def test_unmatched_blind_spot_marks_selected_table_incomplete(tmp_path):
    snapshot = Snapshot(dialect="tsql", tables=[TableInfo(schema_name="dbo", name="calls")],
                        blind_spots=[BlindSpot(reason_id="catalog_unreadable", message="unreadable", schema_name="dbo", table="calls")])
    rights = Rights(policy_id="policy", revision="a" * 64, resource_ids=(), row_scope_id="rows",
                    allowed_roles=(), deny_roles=(), admin_only=False)
    package = package_snapshot(snapshot, registry=SourceRegistry(tmp_path / "ids.sqlite"), server_name="s",
                                database_name="d", rights=rights, catalogue={},
                                captured_at=dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc))[0]
    assert not package.coverage.schema_complete
    assert any(unit.state == "unreadable" for unit in package.coverage.units)


RIGHTS = Rights(policy_id="policy", revision="a" * 64, resource_ids=(), row_scope_id="rows", allowed_roles=(),
                deny_roles=(), admin_only=False)


def _packages(tmp_path, columns_by_table, **options):
    snapshot = Snapshot(dialect="tsql", tables=[TableInfo(schema_name="dbo", name=name, columns=columns)
                                                for name, columns in columns_by_table.items()])
    return package_snapshot(snapshot, registry=SourceRegistry(tmp_path / "ids.sqlite"), server_name="s",
                            database_name="d", rights=RIGHTS, catalogue={},
                            captured_at=dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc), **options)


def _column(name, **facts):
    return ColumnInfo(name=name, type_name="nvarchar", nullable=True, ordinal=1, checked=True, **facts)


def test_too_few_rows_is_unclassified_and_only_the_admin_opens_a_private_column(tmp_path):
    tables = {"calls": [_column("call_id", sensitive=True, sensitive_reason="opaque_id")],
              "tiny": [_column("call_date", sensitive=True, sensitive_reason="too_few_values")]}
    calls, tiny = _packages(tmp_path, tables)
    assert calls.payload.columns[0].privacy == "private"
    assert tiny.payload.columns[0].privacy == "unclassified" and "please confirm" in tiny.payload.columns[0].comment
    assert copy_columns(tiny)[0].coded and copy_columns(tiny)[0].copied  # one-way codes, never the values
    opened = _packages(tmp_path, tables, opened_columns=frozenset({("dbo", "calls", "call_id")}))[0]
    assert opened.payload.columns[0].privacy == "public" and "administrator" in opened.payload.columns[0].comment


def test_columns_mapped_to_one_meaning_take_the_strictest_state(tmp_path):
    packages = _packages(tmp_path, {"a": [_column("caller_number", sensitive=True, sensitive_reason="opaque_id")],
                                    "b": [_column("line_of_caller")]})
    ids = tuple(package.payload.columns[0].resource.id for package in packages)
    closed = apply_mapped_privacy(packages, (ids,))[1]
    assert closed.payload.columns[0].privacy == "private"
    assert closed.payload.columns[0].comment == "same meaning as a.caller_number"
    assert closed.payload.profiles[0].method == "none" and closed.package_hash != packages[1].package_hash


def test_a_table_wider_than_a_catalogue_page_keeps_every_column():
    columns = [{"oid": 5, "cid": i} for i in range(1, 8)] + [{"oid": 9, "cid": 1}]

    class Connector:
        def execute_query(self, sql):
            after = re.search(r"c\.object_id = (\d+) AND c\.column_id > (\d+)", sql)
            if after:
                found = [r for r in columns if r["oid"] == int(after[1]) and r["cid"] > int(after[2])]
            else:
                found = [r for r in columns if r["oid"] > int(re.search(r"c\.object_id > (\d+)", sql)[1])]
            return found[:3]

    scanner = discovery._Scanner.__new__(discovery._Scanner)
    scanner.page_rows, scanner.svc = 3, ConfigService()
    scanner.budget = type("Budget", (), {"take": lambda self: None})()
    raw = discovery._RawCatalog()
    assert scanner._paged(Connector(), "columns", raw) == columns and not raw.truncated
    # any other catalogue list that one object fills is still said to be possibly incomplete
    class Indexes:
        def execute_query(self, sql):
            return [{"oid": 5}] * 3 if "i.object_id > 0" in sql else []

    raw = discovery._RawCatalog()
    scanner._paged(Indexes(), "indexes", raw)
    assert raw.truncated
