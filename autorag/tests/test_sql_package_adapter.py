from __future__ import annotations

import datetime as dt

from autorag.engine.discovery import BlindSpot, ColumnInfo, Snapshot, TableInfo
from autorag.engine.sql_package_adapter import CatalogColumn, package_snapshot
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
    catalogue = {("dbo", "calls", "call_id"): CatalogColumn(precision=None, scale=None, declared_length=40, collation="Latin1_General_100_CI_AS"),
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
