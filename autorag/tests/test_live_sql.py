"""The generated statement passes the app's own SQL guard and keeps its exact parts (no server needed; the figures are
proven on SQL Server by scripts/coredata/live_check.py)."""
from __future__ import annotations

import datetime as dt
import sqlite3
from contextlib import closing

import pytest

from autorag.engine import generated_measures as gm
from autorag.engine.live_contract import LiveRefusal, SourceColumn, SourceTable
from autorag.engine.live_sql import Ask, Member, compile_live
from autorag.engine.sql_guard import validate_and_bound_sql
from autorag.tests import topic_calls as tc

NATIVE = {"INTEGER": "bigint", "REAL": "decimal", "DATE": "date", "TEXT": "nvarchar"}


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    folder = tmp_path_factory.mktemp("live")
    _copy, found = tc.copy(folder, 100)
    approved = tc.approved(found)
    tables = {}
    for database, path in tc.sources(folder / "again", 100).items():
        with closing(sqlite3.connect(path)) as db:
            for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                if (database, name) not in found:
                    continue
                table_id, ids = found[(database, name)]
                kinds = {row[1]: row[2].upper() for row in db.execute(f'PRAGMA table_info("{name}")')}
                tables[table_id] = SourceTable(table_id, database, name, {
                    ids[c]: SourceColumn(c, NATIVE[k], 9 if k == "REAL" else None, 2 if k == "REAL" else None)
                    for c, k in kinds.items() if c in ids})
    members = [Member(tables[m.table_id], m.source_id, "calls", m.period_start.date(), m.period_end.date(), m.source_id)
               for m in approved.map.group.members if m.state == "approved"]
    lists = {t.table_id: (t.source_id, "calls") for rule in approved.lookups for t in rule.targets}
    return approved, tables, members, lists


@pytest.mark.parametrize("ask", [
    Ask(gm.ROWS), Ask(gm.DIFFERENT, "caller_id"), Ask(gm.OP_SUM, "wait_seconds", start=dt.date(2025, 1, 1),
                                                       end=dt.date(2025, 12, 1)),
    Ask(gm.OP_AVG, "talk_seconds", groups=("month",)), Ask(gm.ROWS, filters=(("service_class", "=", "priority"),)),
    Ask(gm.OP_MAX, "talk_seconds", groups=("channel", "year")),
], ids=lambda a: f"{a.operation}-{len(a.filters)}{len(a.groups)}")
def test_the_statement_passes_the_guard(built, ask):
    approved, tables, members, lists = built
    statement = compile_live(approved, tables, members, lists, ask)
    allowed = [f"{m.database}.{m.schema}.{m.table.name}" for m in members]
    allowed += [f"{database}.{schema}.{tables[i].name}" for i, (database, schema) in lists.items()]
    guarded = validate_and_bound_sql(statement.sql, allowed_tables=allowed, dialect="tsql")
    assert len(members) == 24 and len(guarded.referenced_tables) >= 24
    assert "COLLATE Latin1_General_100_BIN2" in guarded.sql and "NOLOCK" not in guarded.sql.upper()
    # the guard writes the statement again: what keeps figures exact must still be there
    assert guarded.sql.count("DATALENGTH(") == statement.sql.count("DATALENGTH("), guarded.sql[:3000]
    assert "COUNT_BIG(" in guarded.sql, guarded.sql[-3000:]


def test_linked_names_are_joined_in_the_source(built):
    approved, tables, members, lists = built
    queue = next(c.id for rule in approved.lookups for c in rule.columns if c.name == "queue_name")
    statement = compile_live(approved, tables, members, lists, Ask(gm.ROWS, filters=((queue, "=", "Billing"),)))
    assert "LEFT JOIN lk0" in statement.sql and "manylink" in statement.sql


def test_a_table_outside_the_allowed_list_is_refused(built):
    approved, tables, members, lists = built
    statement = compile_live(approved, tables, members, lists, Ask(gm.ROWS))
    with pytest.raises(ValueError):
        validate_and_bound_sql(statement.sql, allowed_tables=["call_lab_2024.calls.calls_2024_01"], dialect="tsql")


def test_a_unit_that_changes_by_date_is_refused_with_its_reason(built):
    approved, tables, members, lists = built
    group = approved.map.group
    dated = group.mappings[0].model_copy(update={"effective_from": dt.datetime(2024, 1, 1, tzinfo=dt.timezone.utc)})
    execution = approved.map.model_copy(update={"group": group.model_copy(update={"mappings": (dated, *group.mappings[1:])})})
    with pytest.raises(LiveRefusal) as found:
        compile_live(approved.__class__(map=execution, lookups=approved.lookups), tables, members, lists, Ask(gm.ROWS))
    assert found.value.code == "DATED_MAPPING_UNSUPPORTED"
