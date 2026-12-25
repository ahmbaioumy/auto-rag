"""WO-APP3 point F: the source comes from `sources.sql_connections`; answer tables come from the snapshot (and selected_tables)."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path
from typing import Any

from autorag.engine import app_sources as src
from autorag.engine import discovery
from autorag.engine.audit import AuditStore
from autorag.tests.test_g2_discovery import _SVC


class _Cfg:
    def __init__(self, **values: Any) -> None:
        self.values = {"sources.sql_connections": [], "sources.selected_tables": [], "sources.sql_server_enabled": False,
                       "sources.python_tds_enabled": False, **values}

    def get(self, key: str) -> Any:
        return self.values[key]


def _snapshot(*names: str) -> discovery.Snapshot:
    cols = [discovery.ColumnInfo(name="n", type_name="INTEGER", nullable=True, ordinal=0, checked=True)]
    return discovery.Snapshot(dialect="sqlite", tables=[discovery.TableInfo(schema_name="main", name=n, columns=cols) for n in names])


class SourceFromSettings(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "cc.sqlite"
        conn = sqlite3.connect(self.db)
        conn.execute("CREATE TABLE calls (n INTEGER)")
        conn.commit()
        conn.close()
        self.audit = AuditStore(self.root / "audit.sqlite")

    def test_no_entry_is_refused(self) -> None:
        with self.assertRaises(src.SourceRefused) as caught:
            src.knowledge_source(_Cfg(), _SVC, audit=self.audit, egress=None)  # type: ignore[arg-type]
        self.assertEqual(caught.exception.message_id, "MSG-REP-CLI-need-source")

    def test_sqlite_entry_reads_the_file(self) -> None:
        entry = {"id": "cc_poc", "dialect": "sqlite", "server": "local", "database": str(self.db)}
        source = src.knowledge_source(_Cfg(**{"sources.sql_connections": [entry]}), _SVC, audit=self.audit, egress=None)  # type: ignore[arg-type]
        self.assertEqual(source.source_id, "cc_poc")
        connector = source.connect(["calls"])
        self.addCleanup(connector.close)
        connector.test_connection()  # no query before the read-only check (MSG-SQL-07 otherwise), as every caller does
        self.assertEqual(connector.execute_query("SELECT COUNT(*) AS c FROM calls")[0]["c"], 0)

    def test_missing_file_is_refused(self) -> None:
        entry = {"id": "cc_poc", "dialect": "sqlite", "server": "local", "database": str(self.root / "none.sqlite")}
        with self.assertRaises(src.SourceRefused) as caught:
            src.knowledge_source(_Cfg(**{"sources.sql_connections": [entry]}), _SVC, audit=self.audit, egress=None)  # type: ignore[arg-type]
        self.assertEqual(caught.exception.message_id, "MSG-REP-CLI-file-missing")

    def test_sqlite_inside_app_data_is_refused_at_startup(self) -> None:
        app_data = self.root / "app-data"
        app_data.mkdir()
        protected_db = app_data / "users.sqlite"
        protected_db.write_bytes(self.db.read_bytes())
        entry = {"id": "cc_poc", "dialect": "sqlite", "server": "local", "database": str(protected_db)}
        with self.assertRaises(src.SourceRefused) as caught:
            src.knowledge_source(_Cfg(**{"sources.sql_connections": [entry]}), _SVC, audit=self.audit,
                                 egress=None, data_root=app_data)  # type: ignore[arg-type]
        self.assertEqual(caught.exception.message_id, "UI-SOURCE-PROTECTED-PATH")

    def test_sql_server_needs_the_locks_open(self) -> None:
        entry = {"id": "s", "server": "127.0.0.1", "database": "d", "username": "u"}
        with self.assertRaises(src.SourceRefused) as caught:
            src.knowledge_source(_Cfg(**{"sources.sql_connections": [entry]}), _SVC, audit=self.audit, egress=None)  # type: ignore[arg-type]
        self.assertEqual(caught.exception.message_id, "MSG-REP-CLI-locked")

    def test_sql_server_must_be_local(self) -> None:
        entry = {"id": "s", "server": "10.1.2.3", "database": "d", "username": "u"}
        cfg = _Cfg(**{"sources.sql_connections": [entry], "sources.sql_server_enabled": True, "sources.python_tds_enabled": True})
        with self.assertRaises(src.SourceRefused) as caught:
            src.knowledge_source(cfg, _SVC, audit=self.audit, egress=None)  # type: ignore[arg-type]
        self.assertEqual(caught.exception.message_id, "MSG-REP-CLI-not-local")

    def test_answer_tables_from_snapshot_and_selection(self) -> None:
        snap = _snapshot("calls", "agents")
        self.assertEqual(src.answer_tables(_Cfg(), None), ())
        self.assertEqual(set(src.answer_tables(_Cfg(), snap)), {"calls", "agents"})
        self.assertEqual(src.answer_tables(_Cfg(**{"sources.selected_tables": ["CALLS", "other"]}), snap), ("calls",))
        self.assertEqual(src.answer_tables(_Cfg(**{"sources.selected_tables": [src.NO_TABLES_SELECTED]}), snap), ())


if __name__ == "__main__":
    unittest.main()
