"""Tests for WO-G1-SQL S1 live SQL proof, loader isolation, and single-ConfigService path."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from autorag.engine.config import ConfigService

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_PROOF_OVERRIDE = _REPO_ROOT / "autorag" / "proofs" / "live_sql_proof_overrides.yaml"


class TestLiveSqlProofAndIsolation(unittest.TestCase):
    def test_proof_override_loader_grep_isolation(self) -> None:
        allowed = {
            (_REPO_ROOT / "autorag" / "proofs" / "prove_g1_live_sql.py").resolve(),
            (_REPO_ROOT / "autorag" / "tests" / "test_live_sql_proof.py").resolve(),
            (_REPO_ROOT / "autorag" / "tests" / "test_config.py").resolve(),
        }
        config_py = (_REPO_ROOT / "autorag" / "engine" / "config.py").resolve()
        for folder in (_REPO_ROOT / "autorag" / "app", _REPO_ROOT / "autorag" / "engine", _REPO_ROOT / "autorag" / "proofs"):
            if not folder.exists():
                continue
            for py_file in folder.rglob("*.py"):
                resolved = py_file.resolve()
                if resolved in allowed or resolved == config_py:
                    continue
                text = py_file.read_text(encoding="utf-8")
                self.assertNotIn("live_sql_proof_overrides", text, msg=f"Forbidden override reference in {py_file}")
                self.assertNotIn("proof_override_path", text, msg=f"Forbidden proof_override_path in {py_file}")

    def test_single_config_service_instance_on_tds_path(self) -> None:
        from autorag.engine.egress_guard import EgressGuard
        from autorag.engine.sql_connector import ReadOnlySqlConnector
        from autorag.tests.fixtures.f1_retail import F1_ALLOWED_TABLES

        svc = ConfigService(proof_override_path=_PROOF_OVERRIDE)
        cfg = svc.load()

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ca_pem = tmp_dir / "ca.pem"
            ca_pem.write_text("dummy", encoding="utf-8")

            class _FakeCursor:
                def __init__(self) -> None:
                    self._last_sql = ""
                    self.description = [("col",)]

                def execute(self, sql: str, params: object = None) -> None:
                    self._last_sql = sql

                def fetchall(self) -> list[tuple[object, ...]]:
                    if "VALUES ('SELECT')" in self._last_sql:
                        self.description = [("permission_name",), ("has_permission",)]
                        return [
                            ("SELECT", 1),
                            ("INSERT", 0),
                            ("UPDATE", 0),
                            ("DELETE", 0),
                            ("ALTER", 0),
                            ("CONTROL", 0),
                        ]
                    if "'EXECUTE'" in self._last_sql:
                        self.description = [("permission_name",), ("has_permission",)]
                        return [("EXECUTE", 0)]
                    if "CONNECTIONPROPERTY('encrypt_option')" in self._last_sql:
                        self.description = [("encrypt_option",)]
                        return [("TRUE",)]
                    self.description = [("cnt",)]
                    return [(3,)]

                def fetchmany(self, size: int) -> list[tuple[object, ...]]:
                    return self.fetchall()[:size]

                def close(self) -> None:
                    pass

            class _FakeConn:
                def cursor(self) -> _FakeCursor:
                    return _FakeCursor()

                def close(self) -> None:
                    pass

            with patch("autorag.engine.config.ConfigService", side_effect=AssertionError("Fresh ConfigService() forbidden")):
                guard = EgressGuard.from_config(cfg, config_service=svc, audit_db_path=tmp_dir / "audit.sqlite", last_block_path=tmp_dir / "last.json")
                conn = ReadOnlySqlConnector.for_sql_server(
                    host="127.0.0.1",
                    port=14330,
                    database="AutoRAG_G1_Test",
                    username="autorag_ro",
                    password="pw",
                    tls_cafile=ca_pem,
                    expected_hostname="localhost",
                    allowed_tables=F1_ALLOWED_TABLES,
                    config_service=svc,
                    egress_guard=guard,
                )
                with patch("autorag.engine.sql_connector.connect_tds_tls", return_value=_FakeConn()), patch(
                    "autorag.engine.sql_connector.get_tds_tls_protocol_version", return_value="TLSv1.2"
                ):
                    self.assertTrue(conn.test_connection().ok)
                    rows = conn.execute_query("SELECT COUNT(*) AS cnt FROM dim_store")
                    self.assertEqual(rows, [{"cnt": 3}])

    def test_prove_g1_live_sql_not_configured_exits_zero_and_skips(self) -> None:
        from autorag.proofs.prove_g1_live_sql import is_live_sql_configured, run_proof

        svc = ConfigService(proof_override_path=_PROOF_OVERRIDE)
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "proof_g1_live_sql.json"
            with patch("autorag.proofs.prove_g1_live_sql.keyring.get_password", return_value=None):
                result = run_proof(out_path=out_path, config_service=svc)
            self.assertEqual(result["status"], "LIVE_SQL_NOT_CONFIGURED")
            loaded = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(loaded["status"], "LIVE_SQL_NOT_CONFIGURED")

        if not is_live_sql_configured(config_service=svc):
            self.skipTest("LIVE_SQL_NOT_CONFIGURED")


if __name__ == "__main__":
    unittest.main()
