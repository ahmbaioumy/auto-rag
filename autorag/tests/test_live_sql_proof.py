"""Tests for WO-G1-SQL S1 live SQL proof, loader isolation, and single-ConfigService path."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from autorag.engine.config import ConfigError, ConfigService
from autorag.engine.sql_connector import ConnectorSecurityError, ReadOnlySqlConnector
from autorag.engine.sql_guard import validate_and_bound_sql
from autorag.proofs.prove_g1_live_sql import (
    _build_slow_query,
    _count_secret_leaks,
    compare_db_snapshots,
    compare_registry_diff,
    compute_proof_status,
    tds_obfuscate_password,
    validate_slow_query_bounds,
)

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_PROOF_OVERRIDE = _REPO_ROOT / "autorag" / "proofs" / "live_sql_proof_overrides.yaml"


class TestLiveSqlProofAndIsolation(unittest.TestCase):
    def test_proof_override_loader_grep_isolation(self) -> None:
        allowed = {
            (_REPO_ROOT / "autorag" / "proofs" / "prove_g1_live_sql.py").resolve(),
            (_REPO_ROOT / "autorag" / "proofs" / "prove_g2_discovery.py").resolve(),
            (_REPO_ROOT / "autorag" / "proofs" / "prove_g5_refresh.py").resolve(),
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

        if os.environ.get("AUTORAG_LIVE_SQL") != "1" or not is_live_sql_configured(config_service=svc):
            self.skipTest("LIVE_SQL_NOT_CONFIGURED (set AUTORAG_LIVE_SQL=1 when live fixture is active)")

    def test_owner_sql_02_lock_refuses_non_loopback_and_locked_setting(self) -> None:
        from autorag.engine.egress_guard import EgressGuard
        from autorag.tests.fixtures.f1_retail import F1_ALLOWED_TABLES

        svc = ConfigService()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            target_cfg = tmp_dir / "cfg.yaml"
            # Locked key cannot be changed
            with self.assertRaises(ConfigError) as ctx_lock:
                svc.save({"sources": {"owner_sql_02_required": False}}, target_path=target_cfg)
            self.assertIn("sources.owner_sql_02_required", str(ctx_lock.exception))

            # Non-loopback refused on save without proof
            non_loop_conn = {
                "id": "corp1",
                "name": "corp_ro",
                "dialect": "sql_server",
                "server": "10.20.30.40",
                "port": 1433,
                "database": "CorpDB",
                "username": "ro_user",
                "tls_cafile": "ca.pem",
                "expected_hostname": "sql.corp.local",
            }
            with patch("autorag.engine.config.is_owner_sql_02_verified", return_value=False):
                with self.assertRaises(ConfigError) as ctx_save:
                    svc.save({"sources": {"sql_connections": [non_loop_conn]}}, target_path=target_cfg)
                self.assertIn("OWNER-SQL-02", str(ctx_save.exception))

            # Non-loopback refused in for_sql_server without proof
            proof_svc = ConfigService(proof_override_path=_PROOF_OVERRIDE)
            guard = EgressGuard.from_config(proof_svc.load(), config_service=proof_svc)
            with patch("autorag.engine.sql_connector.is_owner_sql_02_verified", return_value=False):
                with self.assertRaises(ConnectorSecurityError) as ctx_conn:
                    ReadOnlySqlConnector.for_sql_server(
                        host="10.20.30.40",
                        port=1433,
                        database="CorpDB",
                        username="ro_user",
                        password="pw",
                        tls_cafile=tmp_dir / "ca.pem",
                        expected_hostname="sql.corp.local",
                        allowed_tables=F1_ALLOWED_TABLES,
                        config_service=proof_svc,
                        egress_guard=guard,
                    )
                self.assertIn("OWNER-SQL-02", str(ctx_conn.exception))

            # FAIL record in proof_owner_sql_02.json -> refused
            proof_file = tmp_dir / "proof_owner_sql_02.json"
            manifest_file = tmp_dir / "offline_manifest.json"
            anchor_file = tmp_dir / "manifest_anchor.sha256"
            proof_file.write_text(json.dumps({"status": "FAIL"}), encoding="utf-8")
            proof_sha = hashlib.sha256(proof_file.read_bytes()).hexdigest().upper()
            manifest_file.write_text(json.dumps({"evidence_anchors": {"OWNER-SQL-02": proof_sha}}), encoding="utf-8")
            anchor_file.write_text(hashlib.sha256(manifest_file.read_bytes()).hexdigest().upper(), encoding="utf-8")

            original_engine_setting = svc.engine_setting

            def _fake_setting(group: str, key: str) -> object:
                if group == "owner_sql_02":
                    return {
                        "proof_path": str(proof_file),
                        "offline_manifest_path": str(manifest_file),
                        "manifest_anchor_path": str(anchor_file),
                    }[key]
                return original_engine_setting(group, key)

            with patch.object(svc, "engine_setting", side_effect=_fake_setting):
                with self.assertRaises(ConfigError):
                    svc.save({"sources": {"sql_connections": [non_loop_conn]}}, target_path=target_cfg)

                # PASS record with tampered/mismatched SHA-256 -> refused
                proof_file.write_text(json.dumps({"status": "PASS"}), encoding="utf-8")
                manifest_file.write_text(
                    json.dumps({"evidence_anchors": {"OWNER-SQL-02": "0" * 64}}),
                    encoding="utf-8",
                )
                anchor_file.write_text(hashlib.sha256(manifest_file.read_bytes()).hexdigest().upper(), encoding="utf-8")
                with self.assertRaises(ConfigError):
                    svc.save({"sources": {"sql_connections": [non_loop_conn]}}, target_path=target_cfg)

                # PASS record + anchored SHA-256 -> allowed
                proof_sha_pass = hashlib.sha256(proof_file.read_bytes()).hexdigest().upper()
                manifest_file.write_text(json.dumps({"evidence_anchors": {"OWNER-SQL-02": proof_sha_pass}}), encoding="utf-8")
                anchor_file.write_text(hashlib.sha256(manifest_file.read_bytes()).hexdigest().upper(), encoding="utf-8")
                saved = svc.save({"sources": {"sql_connections": [non_loop_conn]}}, target_path=target_cfg)
                self.assertEqual(len(saved.get("sources.sql_connections")), 1)

            # Loopback proof-override connection is still allowed even when OWNER-SQL-02 is NOT verified
            with patch("autorag.engine.sql_connector.is_owner_sql_02_verified", return_value=False):
                loop_conn = ReadOnlySqlConnector.for_sql_server(
                    host="127.0.0.1",
                    port=14330,
                    database="AutoRAG_G1_Test",
                    username="autorag_ro",
                    password="pw",
                    tls_cafile=tmp_dir / "ca.pem",
                    expected_hostname="localhost",
                    allowed_tables=F1_ALLOWED_TABLES,
                    config_service=proof_svc,
                    egress_guard=guard,
                )
                self.assertIsNotNone(loop_conn)

    def test_s5_h_real_db_snapshot_and_registry_diff_checkers(self) -> None:
        before_db = [
            {
                "name": "DB_Alpha",
                "state_desc": "ONLINE",
                "recovery_model_desc": "SIMPLE",
                "size_kb": 16384,
                "files": [
                    {"file_id": 1, "name": "DB_Alpha", "type_desc": "ROWS", "size_kb": 8192},
                    {"file_id": 2, "name": "DB_Alpha_log", "type_desc": "LOG", "size_kb": 8192},
                ],
            },
            {
                "name": "DB_Beta",
                "state_desc": "ONLINE",
                "recovery_model_desc": "FULL",
                "size_kb": 8192,
                "files": [
                    {"file_id": 1, "name": "DB_Beta", "type_desc": "ROWS", "size_kb": 8192},
                ],
            },
        ]
        # Identical snapshot -> PASS (no hard-coded 14)
        self.assertTrue(compare_db_snapshots(before_db, json.loads(json.dumps(before_db)))["passed"])

        # Changed per-file size -> FAIL
        changed_size = json.loads(json.dumps(before_db))
        changed_size[0]["files"][0]["size_kb"] = 16384
        self.assertFalse(compare_db_snapshots(before_db, changed_size)["passed"])

        # Changed DB state -> FAIL
        changed_state = json.loads(json.dumps(before_db))
        changed_state[1]["state_desc"] = "RESTORING"
        self.assertFalse(compare_db_snapshots(before_db, changed_state)["passed"])

        # Registry diff: only D1 + Certificate keys may change and must match intended values
        base = r"SOFTWARE\Microsoft\Microsoft SQL Server\MSSQL16.SQLEXPRESS\MSSQLServer"
        saved_reg = [
            {"subkey": base, "values": {"LoginMode": {"kind": "DWord", "value": 2}}},
            {"subkey": rf"{base}\SuperSocketNetLib", "values": {"Certificate": {"kind": "String", "value": ""}, "ForceEncryption": {"kind": "DWord", "value": 0}}},
            {"subkey": rf"{base}\SuperSocketNetLib\Tcp", "values": {"Enabled": {"kind": "DWord", "value": 0}, "ListenOnAllIPs": {"kind": "DWord", "value": 1}}},
            {"subkey": rf"{base}\SuperSocketNetLib\Tcp\IP1", "values": {"IpAddress": {"kind": "String", "value": "192.168.0.10"}, "Enabled": {"kind": "DWord", "value": 1}}},
            {"subkey": rf"{base}\SuperSocketNetLib\Tcp\IP12", "values": {"IpAddress": {"kind": "String", "value": "127.0.0.1"}, "Enabled": {"kind": "DWord", "value": 0}, "TcpPort": {"kind": "String", "value": ""}, "TcpDynamicPorts": {"kind": "String", "value": "0"}}},
            {"subkey": rf"{base}\SuperSocketNetLib\Tcp\IPAll", "values": {"TcpPort": {"kind": "String", "value": ""}, "TcpDynamicPorts": {"kind": "String", "value": "0"}}},
        ]
        thumb = "a" * 40
        curr_good = json.loads(json.dumps(saved_reg))
        curr_good[1]["values"]["Certificate"]["value"] = thumb
        curr_good[2]["values"]["Enabled"]["value"] = 1
        curr_good[2]["values"]["ListenOnAllIPs"]["value"] = 0
        curr_good[3]["values"]["Enabled"]["value"] = 0
        curr_good[4]["values"]["Enabled"]["value"] = 1
        curr_good[4]["values"]["TcpPort"]["value"] = "14330"
        curr_good[4]["values"]["TcpDynamicPorts"]["value"] = ""
        curr_good[5]["values"]["TcpDynamicPorts"]["value"] = ""

        ok_reg = compare_registry_diff(saved_reg, curr_good, loopback_ip_subkey="IP12", target_port=14330, expected_thumbprint=thumb)
        self.assertTrue(ok_reg["passed"], f"Expected PASS, got {ok_reg}")

        # Extra unexpected key changed (ForceEncryption) -> FAIL
        curr_extra = json.loads(json.dumps(curr_good))
        curr_extra[1]["values"]["ForceEncryption"]["value"] = 1
        bad_extra = compare_registry_diff(saved_reg, curr_extra, loopback_ip_subkey="IP12", target_port=14330, expected_thumbprint=thumb)
        self.assertFalse(bad_extra["passed"])
        self.assertTrue(any("ForceEncryption" in d for d in bad_extra["unexpected_diffs"]))

        # Wrong intended value (ListenOnAllIPs still 1) -> FAIL
        curr_wrong = json.loads(json.dumps(curr_good))
        curr_wrong[2]["values"]["ListenOnAllIPs"]["value"] = 1
        bad_wrong = compare_registry_diff(saved_reg, curr_wrong, loopback_ip_subkey="IP12", target_port=14330, expected_thumbprint=thumb)
        self.assertFalse(bad_wrong["passed"])

    def test_g3_slow_query_bounds_validation(self) -> None:
        self.assertFalse(validate_slow_query_bounds(None, min_sec=10.0, max_sec=25.0, query_timeout_sec=30.0)["valid"])
        self.assertFalse(validate_slow_query_bounds(9.9, min_sec=10.0, max_sec=25.0, query_timeout_sec=30.0)["valid"])
        self.assertFalse(validate_slow_query_bounds(25.1, min_sec=10.0, max_sec=25.0, query_timeout_sec=30.0)["valid"])
        self.assertFalse(validate_slow_query_bounds(15.0, min_sec=10.0, max_sec=30.0, query_timeout_sec=30.0)["valid"])
        self.assertTrue(validate_slow_query_bounds(15.0, min_sec=10.0, max_sec=25.0, query_timeout_sec=30.0)["valid"])

    def test_proof_fail_gating_non_loopback_unexpected_refusal_and_h_mismatch(self) -> None:
        base_payload = {
            "non_allowlisted_sockets": 0,
            "listener": {"loopback_only": True},
            "s5_a_tls": {"passed": True},
            "s5_b_negatives": {"passed": True},
            "s5_c_least_privilege": {"passed": True},
            "s5_d_row_counts": {"passed": True},
            "s5_e_write_blocked": {"passed": True},
            "s5_f_halt": {"passed": True},
            "s5_g_leak_and_audit": {"passed": True},
            "s5_h_untouched": {"passed": True},
        }
        self.assertEqual(compute_proof_status(base_payload), "PASS")

        bad_listener = {**base_payload, "listener": {"loopback_only": False}}
        self.assertEqual(compute_proof_status(bad_listener), "FAIL")

        bad_sockets = {**base_payload, "non_allowlisted_sockets": 1}
        self.assertEqual(compute_proof_status(bad_sockets), "FAIL")

        bad_h = {**base_payload, "s5_h_untouched": {"passed": False}}
        self.assertEqual(compute_proof_status(bad_h), "FAIL")

    def test_slow_query_passes_validate_and_bound_sql_tsql(self) -> None:
        svc = ConfigService()
        cfg = svc.load()
        slow_sql = _build_slow_query("ro_slow_probe")
        guarded = validate_and_bound_sql(
            slow_sql,
            allowed_tables=("ro_slow_probe",),
            config=cfg,
            dialect="tsql",
            config_service=svc,
        )
        self.assertIn("ro_slow_probe", guarded.referenced_tables)

    def test_execute_query_writes_result_discarded_on_halt_when_blocked_during_execute(self) -> None:
        from autorag.engine.audit import AuditStore
        from autorag.engine.egress_guard import EgressBlockedError, EgressGuard
        from autorag.tests.fixtures.f1_retail import F1_ALLOWED_TABLES

        svc = ConfigService(proof_override_path=_PROOF_OVERRIDE)
        cfg = svc.load()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ca_pem = tmp_dir / "ca.pem"
            ca_pem.write_text("dummy", encoding="utf-8")
            audit_store = AuditStore(tmp_dir / "audit.sqlite")
            guard = EgressGuard.from_config(cfg, config_service=svc, audit_db_path=tmp_dir / "audit.sqlite")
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
                audit_store=audit_store,
                egress_guard=guard,
            )
            conn._connection_verified = True  # noqa: SLF001
            with patch.object(conn._executor, "_execute", side_effect=EgressBlockedError("halted mid-query")):  # noqa: SLF001
                with self.assertRaises(EgressBlockedError):
                    conn.execute_query("SELECT COUNT(*) AS cnt FROM dim_store")

            with closing(sqlite3.connect(tmp_dir / "audit.sqlite")) as aconn:
                discarded = aconn.execute(
                    "SELECT event_type FROM audit_events WHERE event_type = 'result_discarded_on_halt'"
                ).fetchall()
            self.assertEqual(len(discarded), 1)
            self.assertTrue(audit_store.verify_chain())

    def test_leak_count_catches_plaintext_and_tds_obfuscated_password(self) -> None:
        secret = "SuperSecret_G1_Sql_Pass_987654321!"
        obf = tds_obfuscate_password(secret)
        with tempfile.TemporaryDirectory() as tmp:
            audit_db = Path(tmp) / "audit.sqlite"
            audit_db.write_bytes(b"prefix-" + obf + b"-suffix")
            leaks = _count_secret_leaks(
                secret,
                captured_output="clean stdout",
                captured_logs=f"leaked hex={obf.hex()}",
                audit_db_path=audit_db,
                payload={"ok": True},
            )
            self.assertGreaterEqual(leaks, 2)

            audit_db.write_bytes(b"clean bytes")
            clean = _count_secret_leaks(
                secret,
                captured_output="clean stdout",
                captured_logs="clean logs",
                audit_db_path=audit_db,
                payload={"ok": True},
            )
            self.assertEqual(clean, 0)


if __name__ == "__main__":
    unittest.main()
