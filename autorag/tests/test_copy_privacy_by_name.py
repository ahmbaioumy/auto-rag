"""The same column name takes the strictest privacy state of all tables."""
from __future__ import annotations

from autorag.engine import discovery
from autorag.engine.config import ConfigService
from autorag.engine.sensitive import build_policy


def _column(name, reason=None):
    return discovery.ColumnInfo(name=name, type_name="nvarchar", nullable=True, ordinal=1, checked=True,
                                sensitive=reason is not None, sensitive_reason=reason)


def _strictest(tables, keys=()):
    service = ConfigService()
    scanner = discovery._Scanner.__new__(discovery._Scanner)
    scanner.policy = build_policy(service.load(), service)
    scanner._strictest_by_name(tables, set(keys))
    return {t.name: {c.name: c for c in t.columns} for t in tables}


def test_private_in_one_table_is_private_in_every_table_with_the_reason_named():
    found = _strictest([
        discovery.TableInfo(schema_name="calls", name="feb", columns=[_column("invented_caller_number", "opaque_id")]),
        discovery.TableInfo(schema_name="calls", name="snapshot", columns=[_column("Invented_Caller_Number")]),
    ])
    column = found["snapshot"]["Invented_Caller_Number"]
    assert column.sensitive and column.sensitive_reason == "opaque_id"
    assert column.sensitive_from == "calls.feb.invented_caller_number"


def test_a_tiny_table_closes_nothing_elsewhere():
    found = _strictest([
        discovery.TableInfo(schema_name="calls", name="tiny", columns=[
            _column("call_date", "too_few_values"), _column("wait_seconds", "too_few_values")]),
        discovery.TableInfo(schema_name="calls", name="month", columns=[_column("call_date"), _column("wait_seconds")]),
    ])
    assert not any(c.sensitive for c in found["month"].values())
    assert found["tiny"]["call_date"].sensitive_reason == "too_few_values"


def test_a_column_private_by_name_is_private_also_with_too_few_rows():
    found = _strictest([discovery.TableInfo(schema_name="calls", name="tiny",
                                            columns=[_column("phone", "too_few_values")])])
    assert found["tiny"]["phone"].sensitive_from == "calls.tiny.phone"
    assert found["tiny"]["phone"].sensitive_reason == "too_few_values"


def test_a_declared_key_is_not_closed_because_another_column_of_that_name_looks_like_an_identifier():
    tables = [discovery.TableInfo(schema_name="main", name="a", columns=[_column("code", "opaque_id")]),
              discovery.TableInfo(schema_name="ext", name="b", columns=[_column("code")])]
    assert not _strictest(tables, keys=[("ext", "b", "code")])["b"]["code"].sensitive
    tables = [discovery.TableInfo(schema_name="main", name="a", columns=[_column("code", "email")]),
              discovery.TableInfo(schema_name="ext", name="b", columns=[_column("code")])]
    assert _strictest(tables, keys=[("ext", "b", "code")])["b"]["code"].sensitive
