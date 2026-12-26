"""Tests for single config service & string loader (WO-G1 Step 3)."""

from __future__ import annotations

import tempfile
import hashlib
import unittest
from pathlib import Path

import yaml

from autorag.engine.config import ConfigError, ConfigService, EngineConfig


REPO_ROOT = Path(__file__).resolve().parent.parent.parent
KIT_CONFIG_DIR = (
    REPO_ROOT
    / "AutoRAG_Opus_Handoff"
    / "auto_rag_v6_4_agent_kit"
    / "CX_Knowledge_Assistant_Build_Kit"
    / "config"
)



def _metadata(section: str, key: str) -> dict:
    """The declaration of an engine setting (the service itself hands out the value only)."""
    document = yaml.safe_load((REPO_ROOT / "autorag" / "config" / "g1_config.yaml").read_text(encoding="utf-8"))
    return document[section][key]

class TestConfigService(unittest.TestCase):
    def test_measured_parent_key_minimum_is_documented_as_twenty_rows(self) -> None:
        service = ConfigService()
        self.assertEqual(service.engine_setting("join_evidence", "min_parent_rows_for_measured_key"), 20)

    def test_max_empty_value_share_defaults_to_five_percent(self) -> None:
        self.assertEqual(ConfigService().engine_setting("answer", "max_empty_value_share"), 0.05)

    def setUp(self) -> None:
        self.service = ConfigService(
            schema_path=KIT_CONFIG_DIR / "config.schema.yaml",
            defaults_path=KIT_CONFIG_DIR / "default.yaml",
            strings_path=KIT_CONFIG_DIR / "strings.en.yaml",
            v6_defaults_path=KIT_CONFIG_DIR / "v6-defaults.json",
        )

    def test_positive_load_via_pydantic_and_key_count(self) -> None:
        cfg = self.service.load()
        self.assertIsInstance(cfg, EngineConfig)
        self.assertEqual(cfg.get("app.deployment_mode"), "single_pc")
        self.assertEqual(cfg.get("network.engine_host"), "127.0.0.1")
        self.assertEqual(cfg.get("sources.sql_driver"), "pymssql")
        self.assertFalse(cfg.get("sources.python_tds_enabled"))
        self.assertEqual(cfg.get("model.source"), "local")
        self.assertFalse(cfg.get("model.company_api_enabled"))
        # app join: 248 base + 7 (G4) + 5 (G5) + 6 (G6) + 3 join safety (links) + 1 (model-led loop) + 4 (model call limits) + 5 (schedule) = 279
        self.assertEqual(len(self.service.schema_keys), 279)

    def test_legacy_sql_connection_password_is_ignored_then_removed_on_next_save(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "settings.yaml"
            target.write_text(
                "sources:\n  sql_connections:\n    - id: sales\n      dialect: sql_server\n      server: localhost\n      database: sales\n      username: reader\n      password: old-secret\n",
                encoding="utf-8")
            service = ConfigService(schema_path=KIT_CONFIG_DIR / "config.schema.yaml",
                                    defaults_path=KIT_CONFIG_DIR / "default.yaml",
                                    strings_path=KIT_CONFIG_DIR / "strings.en.yaml",
                                    v6_defaults_path=KIT_CONFIG_DIR / "v6-defaults.json",
                                    user_config_path=target)
            cfg = service.load()
            self.assertTrue(service.legacy_connection_password_seen)
            self.assertNotIn("password", cfg.get("sources.sql_connections")[0])
            service.save({"sources": {"sql_connections": [{"id": "sales", "dialect": "sql_server",
                                                              "server": "localhost", "database": "sales",
                                                              "username": "reader", "credential_id": "new-ref"}]}})
            written = target.read_text(encoding="utf-8")  # other settings have "password" in their names
            self.assertNotIn("old-secret", written)
            self.assertNotIn("password", yaml.safe_load(written)["sources"]["sql_connections"][0])
            self.assertFalse(service.legacy_connection_password_seen)

    def test_kit_schema_matches_its_manifest_hash(self) -> None:
        manifest = KIT_CONFIG_DIR.parent.parent / "MANIFEST.sha256"
        expected = next(line.split()[0] for line in manifest.read_text(encoding="utf-8").splitlines()
                        if line.endswith("config/config.schema.yaml"))
        self.assertEqual(hashlib.sha256((KIT_CONFIG_DIR / "config.schema.yaml").read_bytes()).hexdigest(), expected)

    def test_source_progress_poll_is_a_named_setting_with_recommendation_range_and_topic(self) -> None:
        for name in ("progress_poll", "connection_limit"):
            with self.subTest(name=name):
                setting = _metadata("sources_admin", name)
                self.assertEqual(setting["default"], setting["recommended"])
                self.assertGreaterEqual(setting["default"], setting["range"][0])
                self.assertLessEqual(setting["default"], setting["range"][1])
                self.assertEqual(setting["topic"], "source_admin")

    def test_shutdown_wait_is_a_named_setting_with_recommendation_range_and_topic(self) -> None:
        setting = _metadata("app_main", "build_shutdown_wait_seconds")
        self.assertEqual(setting["default"], setting["recommended"])
        self.assertGreaterEqual(setting["default"], setting["range"][0])
        self.assertLessEqual(setting["default"], setting["range"][1])
        self.assertEqual(setting["topic"], "source_admin")

    def test_min_child_values_for_auto_link_is_documented_and_bounded(self) -> None:
        cfg = self.service.load()
        self.assertEqual(cfg.get("auto_build.min_child_values_for_auto_link"), 3)
        meta = self.service._schema["auto_build"]["min_child_values_for_auto_link"]
        self.assertEqual(meta["range"], [1, 100])
        self.assertIn("different", meta["help"].lower())

    def test_numeric_text_key_conversion_share_is_documented_and_never_below_ninety_nine_percent(self) -> None:
        cfg = self.service.load()
        self.assertEqual(cfg.get("auto_build.min_numeric_text_key_conversion_share"), 0.99)
        meta = self.service._schema["auto_build"]["min_numeric_text_key_conversion_share"]
        self.assertEqual(meta["range"], [0.99, 1.0])
        self.assertIn("canonical digits", meta["help"])

    def test_join_discovery_time_budget_is_a_documented_seconds_setting(self) -> None:
        cfg = self.service.load()
        self.assertEqual(cfg.get("auto_build.max_join_discovery_seconds"), 1800)
        meta = self.service._schema["auto_build"]["max_join_discovery_seconds"]
        self.assertEqual(meta["unit"], "seconds")
        self.assertIn("unchecked", meta["help"].lower())


    def test_get_message_loads_msg_off_and_msg_acc(self) -> None:
        msg_off = self.service.get_message("MSG-OFF-01", destination="8.8.8.8:443")
        self.assertIn("8.8.8.8:443", msg_off)
        self.assertIn("offline", msg_off.lower())

        msg_off_03 = self.service.get_message("MSG-OFF-03", config_key="network.engine_host")
        self.assertIn("network.engine_host", msg_off_03)

        msg_acc = self.service.get_message("MSG-ACC-04")
        self.assertIn("credential store", msg_acc.lower())

    def test_rejects_out_of_range_save(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cfg.yaml"
            with self.assertRaises(ConfigError) as ctx:
                self.service.save({"app": {"fiscal_year_start_month": 13}}, target_path=target)
            self.assertIn("fiscal_year_start_month", str(ctx.exception))
            self.assertFalse(target.exists())

    def test_release_check_min_length_hard_max_is_4(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cfg.yaml"
            self.assertEqual(self.service.load().get("privacy.release_check_min_length"), 4)
            for bad in (5, 12, 0):
                with self.assertRaises(ConfigError) as ctx:
                    self.service.save({"privacy": {"release_check_min_length": bad}}, target_path=target)
                self.assertIn("release_check_min_length", str(ctx.exception))
            self.assertFalse(target.exists())
            saved = self.service.save({"privacy": {"release_check_min_length": 4}}, target_path=target)
            self.assertEqual(saved.get("privacy.release_check_min_length"), 4)

    def test_hidden_salt_bytes_floor_is_checked_at_load(self) -> None:
        from unittest import mock

        from autorag.engine import config as cfg_mod

        original = cfg_mod._G1_PATHS_CONFIG.read_text(encoding="utf-8")
        self.assertIn("  hidden_salt_bytes: 16\n", original)
        with tempfile.TemporaryDirectory() as tmp:
            for value, accepted in ((15, False), (16, True)):
                path = Path(tmp) / f"g1_{value}.yaml"
                path.write_text(original.replace("  hidden_salt_bytes: 16\n", f"  hidden_salt_bytes: {value}\n"), encoding="utf-8")
                with mock.patch.object(cfg_mod, "_G1_PATHS_CONFIG", path):
                    if accepted:
                        self.assertIsInstance(ConfigService().load(), EngineConfig)
                    else:
                        with self.assertRaises(ConfigError) as ctx:
                            ConfigService().load()
                        self.assertIn("hidden_salt_bytes", str(ctx.exception))

    def test_rejects_wrong_type_save(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cfg.yaml"
            with self.assertRaises(ConfigError) as ctx:
                self.service.save({"network": {"engine_port": "not-an-int"}}, target_path=target)
            self.assertIn("engine_port", str(ctx.exception))
            self.assertFalse(target.exists())

            with self.assertRaises(ConfigError) as ctx_bool:
                self.service.save({"network": {"engine_port": True}}, target_path=target)
            self.assertIn("engine_port", str(ctx_bool.exception))

    def test_rejects_deployment_mode_not_single_pc(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cfg.yaml"
            with self.assertRaises(ConfigError) as ctx:
                self.service.save({"app": {"deployment_mode": "shared_pc_rdp"}}, target_path=target)
            self.assertIn("deployment_mode", str(ctx.exception))

    def test_rejects_engine_host_not_loopback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cfg.yaml"
            with self.assertRaises(ConfigError) as ctx:
                self.service.save({"network": {"engine_host": "0.0.0.0"}}, target_path=target)
            self.assertIn("engine_host", str(ctx.exception))

    def test_rejects_python_tds_while_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cfg.yaml"
            with self.assertRaises(ConfigError) as ctx:
                self.service.save({"sources": {"sql_driver": "python-tds"}}, target_path=target)
            self.assertIn("python_tds_enabled", str(ctx.exception))

    def test_rejects_company_model_sources_while_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cfg.yaml"
            for mode in ("company_model_api", "local_first_with_company_fallback"):
                with self.assertRaises(ConfigError) as ctx:
                    self.service.save({"model": {"source": mode}}, target_path=target)
                self.assertIn("company_api_enabled", str(ctx.exception))

    def test_rejects_trust_server_certificate_yes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cfg.yaml"
            conn = {
                "id": "c1",
                "name": "ro_sql",
                "dialect": "sql_server",
                "server": "10.0.0.5;TrustServerCertificate=yes",
                "database": "metrics_db",
                "username": "ro_user",
            }
            with self.assertRaises(ConfigError) as ctx:
                self.service.save({"sources": {"sql_connections": [conn]}}, target_path=target)
            self.assertIn("TrustServerCertificate", str(ctx.exception))

    def test_rejects_changing_locked_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cfg.yaml"
            with self.assertRaises(ConfigError) as ctx:
                self.service.save({"roles": {"fail_closed": False}}, target_path=target)
            self.assertIn("roles.fail_closed", str(ctx.exception))

    def test_inert_v6_defaults_json_modes_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            v6_override = Path(tmp) / "v6-defaults.json"
            v6_override.write_text(
                '{"configuration_center": {"defaults": {"network": "private_lan"}}, '
                '"app": {"deployment_mode": "central_server"}, '
                '"network": {"engine_host": "0.0.0.0"}}',
                encoding="utf-8",
            )
            svc = ConfigService(
                schema_path=KIT_CONFIG_DIR / "config.schema.yaml",
                defaults_path=KIT_CONFIG_DIR / "default.yaml",
                strings_path=KIT_CONFIG_DIR / "strings.en.yaml",
                v6_defaults_path=v6_override,
            )
            cfg = svc.load()
            self.assertEqual(cfg.get("app.deployment_mode"), "single_pc")
            self.assertEqual(cfg.get("network.engine_host"), "127.0.0.1")

    def test_valid_save_persists_and_reloads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "saved_config.yaml"
            saved = self.service.save({"app": {"company_name": "Acme Corp"}}, target_path=target)
            self.assertEqual(saved.get("app.company_name"), "Acme Corp")
            self.assertTrue(target.is_file())
            reloaded_svc = ConfigService(
                schema_path=KIT_CONFIG_DIR / "config.schema.yaml",
                defaults_path=KIT_CONFIG_DIR / "default.yaml",
                strings_path=KIT_CONFIG_DIR / "strings.en.yaml",
                user_config_path=target,
            )
            reloaded = reloaded_svc.load()
            self.assertEqual(reloaded.get("app.company_name"), "Acme Corp")
            raw = yaml.safe_load(target.read_text(encoding="utf-8"))
            self.assertEqual(raw["app"]["company_name"], "Acme Corp")

    def test_f3_rejects_resolve_and_check_ip_false(self) -> None:
        cfg = self.service.load()
        self.assertTrue(cfg.get("network.resolve_and_check_ip"))
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cfg.yaml"
            with self.assertRaises(ConfigError) as ctx:
                self.service.save({"network": {"resolve_and_check_ip": False}}, target_path=target)
            self.assertIn("network.resolve_and_check_ip", str(ctx.exception))
            self.assertFalse(target.exists())

    def test_f4_rejects_saving_plaintext_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cfg.yaml"
            with self.assertRaises(ConfigError) as ctx_tok:
                self.service.save({"network": {"client_token": "plain-secret-token"}}, target_path=target)
            self.assertIn("network.client_token", str(ctx_tok.exception))
            self.assertFalse(target.exists())

            conn = {
                "id": "c1",
                "name": "ro_sql",
                "dialect": "sql_server",
                "server": "10.0.0.5",
                "database": "metrics_db",
                "username": "ro_user",
                "password": "plain-password",
            }
            with self.assertRaises(ConfigError) as ctx_pwd:
                self.service.save({"sources": {"sql_connections": [conn]}}, target_path=target)
            self.assertIn("password", str(ctx_pwd.exception).lower())
            self.assertFalse(target.exists())

            site = {
                "name": "intranet",
                "address": "https://intranet.local",
                "username": "u",
                "password": "plain-site-password",
            }
            with self.assertRaises(ConfigError) as ctx_site:
                self.service.save({"web_reader": {"sites": [site]}}, target_path=target)
            self.assertIn("password", str(ctx_site.exception).lower())
            self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()


class TestS1ConfigValidationAndProofUnlock(unittest.TestCase):
    """WO-G1-SQL S1 tests for sql_connections typed validator and proof-only unlock."""

    def setUp(self) -> None:
        self.service = ConfigService(
            schema_path=KIT_CONFIG_DIR / "config.schema.yaml",
            defaults_path=KIT_CONFIG_DIR / "default.yaml",
            strings_path=KIT_CONFIG_DIR / "strings.en.yaml",
            v6_defaults_path=KIT_CONFIG_DIR / "v6-defaults.json",
        )

    def test_only_local_file_sqlite_avoids_sql_server_target_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            local_file = str(Path(tmp) / "source.sqlite")
            safe_sqlite = {"dialect": "sqlite", "server": "local", "database": local_file}
            self.service._validate_sql_connections([safe_sqlite])

            denied = (
                {"dialect": "sqlite", "server": "local", "database": r"\\fileserver\share\source.sqlite"},
                {"dialect": "sqlite", "server": "10.0.0.5", "database": local_file},
                {"dialect": "other", "server": "10.0.0.5", "database": "source.sqlite"},
                {"server": "10.0.0.5", "database": "source.sqlite"},
                {"dialect": "sql_server", "server": "10.0.0.5", "database": "metrics"},
            )
            for connection in denied:
                with self.subTest(connection=connection), self.assertRaises(ConfigError):
                    self.service._validate_sql_connections([connection])

    def test_sqlite_on_mapped_network_or_unknown_drive_is_refused(self) -> None:
        from unittest import mock

        conn = {"dialect": "sqlite", "server": "local", "database": r"Z:\\share\\source.sqlite"}
        for drive_type in (4, 0, 1):
            with self.subTest(drive_type=drive_type), mock.patch(
                "autorag.engine.config._windows_drive_type", return_value=drive_type
            ), self.assertRaises(ConfigError):
                self.service._validate_sql_connections([conn])
        with mock.patch("autorag.engine.config._windows_drive_type", return_value=3):
            self.service._validate_sql_connections([conn])

    def test_sql_connection_typed_validator_and_port_fallback(self) -> None:
        from autorag.engine.config import resolve_sql_connection_port

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cfg.yaml"
            valid_conn = {
                "id": "live1",
                "name": "live_ro",
                "dialect": "sql_server",
                "server": "127.0.0.1",
                "port": 14330,
                "database": "AutoRAG_G1_Test",
                "username": "autorag_ro",
                "tls_cafile": "autorag_staging/sql_test_pki/ca.pem",
                "expected_hostname": "localhost",
            }
            saved = self.service.save({"sources": {"sql_connections": [valid_conn]}}, target_path=target)
            self.assertEqual(resolve_sql_connection_port(saved.get("sources.sql_connections")[0], saved), 14330)

            # Fallback to sources.port when per-connection port is omitted
            no_port_conn = {k: v for k, v in valid_conn.items() if k != "port"}
            saved2 = self.service.save({"sources": {"sql_connections": [no_port_conn]}}, target_path=target)
            self.assertEqual(resolve_sql_connection_port(saved2.get("sources.sql_connections")[0], saved2), 1433)

            # Reject 'host' key
            bad_host_conn = {**valid_conn, "host": "127.0.0.1"}
            with self.assertRaises(ConfigError):
                self.service.save({"sources": {"sql_connections": [bad_host_conn]}}, target_path=target)

            # Reject out-of-range or bool port
            for bad_port in (0, 65536, True, "14330"):
                with self.assertRaises(ConfigError):
                    self.service.save(
                        {"sources": {"sql_connections": [{**valid_conn, "port": bad_port}]}},
                        target_path=target,
                    )

    def test_proof_only_unlock_allowlist_and_safety_floors(self) -> None:
        override_path = REPO_ROOT / "autorag" / "proofs" / "live_sql_proof_overrides.yaml"
        proof_svc = ConfigService(proof_override_path=override_path)
        cfg = proof_svc.load()
        self.assertTrue(cfg.get("sources.sql_server_enabled"))
        self.assertTrue(cfg.get("sources.python_tds_enabled"))
        self.assertEqual(cfg.get("sources.sql_driver"), "python-tds")
        # Other safety floors remain intact
        self.assertEqual(cfg.get("app.deployment_mode"), "single_pc")
        self.assertEqual(cfg.get("network.engine_host"), "127.0.0.1")
        self.assertTrue(cfg.get("sources.require_read_only_account"))

        # Default ConfigService still keeps shipped defaults False
        default_cfg = self.service.load()
        self.assertFalse(default_cfg.get("sources.sql_server_enabled"))
        self.assertFalse(default_cfg.get("sources.python_tds_enabled"))

        # Reject any other key or non-boolean value in proof_override_path
        with tempfile.TemporaryDirectory() as tmp:
            bad1 = Path(tmp) / "bad1.yaml"
            bad1.write_text(
                yaml.safe_dump({"sources": {"sql_server_enabled": True, "python_tds_enabled": True, "require_read_only_account": False}}),
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError):
                ConfigService(proof_override_path=bad1).load()

            bad2 = Path(tmp) / "bad2.yaml"
            bad2.write_text(
                yaml.safe_dump({"sources": {"sql_server_enabled": 1, "python_tds_enabled": True}}),
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError):
                ConfigService(proof_override_path=bad2).load()

            bad3 = Path(tmp) / "bad3.yaml"
            bad3.write_text(
                yaml.safe_dump({"app": {"deployment_mode": "shared_pc_rdp"}}),
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError):
                ConfigService(proof_override_path=bad3).load()


class TestProofConfigCache(unittest.TestCase):
    def test_same_mtime_but_different_size_is_reparsed(self) -> None:
        import os

        from autorag.tools.config_loader import load_proof_config

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cfg.yaml"
            path.write_text("sec:\n  k: 1\n", encoding="utf-8")
            stamp = path.stat().st_mtime_ns
            self.assertEqual(load_proof_config(path)["sec"]["k"], 1)
            path.write_text("sec:\n  k: 22222\n", encoding="utf-8")
            os.utime(path, ns=(stamp, stamp))
            self.assertEqual(load_proof_config(path)["sec"]["k"], 22222)

    def test_relative_and_absolute_paths_share_one_cache_key(self) -> None:
        from autorag.tools import config_loader

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cfg.yaml"
            path.write_text("sec:\n  k: 1\n", encoding="utf-8")
            config_loader._CACHE.clear()  # noqa: SLF001
            config_loader.load_proof_config(path)
            config_loader.load_proof_config(Path(tmp) / "." / "cfg.yaml")
            self.assertEqual(len(config_loader._CACHE), 1)  # noqa: SLF001

    def test_runtime_path_sees_an_edit_of_g1_config_on_disk_even_in_the_same_second(self) -> None:
        """Top-PM condition on the R12 cache: ConfigService (the runtime path) re-reads g1_config.yaml after an edit."""
        import os
        import shutil
        from unittest import mock

        from autorag.engine import config as engine_config

        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "g1_config.yaml"
            shutil.copyfile(engine_config._G1_PATHS_CONFIG, copy)  # noqa: SLF001
            with mock.patch.object(engine_config, "_G1_PATHS_CONFIG", copy):
                svc = ConfigService()
                svc.load()
                before = svc.engine_setting("discovery_catalog", "catalog_page_rows")
                self.assertEqual(before, 1000)
                text = copy.read_text(encoding="utf-8")
                self.assertIn("catalog_page_rows: 1000", text)
                copy.write_text(text.replace("catalog_page_rows: 1000", "catalog_page_rows: 250"), encoding="utf-8")
                self.assertEqual(ConfigService().engine_setting("discovery_catalog", "catalog_page_rows"), 250)
                # same-second edit: the modification time is put back to the previous value, only the size differs
                stamp = copy.stat().st_mtime_ns
                text = copy.read_text(encoding="utf-8")
                copy.write_text(text.replace("catalog_page_rows: 250", "catalog_page_rows: 12345"), encoding="utf-8")
                os.utime(copy, ns=(stamp, stamp))
                self.assertEqual(copy.stat().st_mtime_ns, stamp)
                self.assertEqual(svc.engine_setting("discovery_catalog", "catalog_page_rows"), 12345)
                self.assertEqual(ConfigService().load().get("auto_build.max_candidate_pairs"), 2000)



class TestKnowledgeAuthorityOrderAndAllowed(unittest.TestCase):
    """WO-G3-KNOW S2 item 4 (C7, KNW-AUTH-001) and item 5 (`allowed:` for list[string] keys)."""

    _KEY = "authority_order"

    def setUp(self) -> None:
        self.service = ConfigService()

    def _save(self, order: list[str], target: Path) -> EngineConfig:
        return self.service.save({"knowledge": {self._KEY: order}}, target_path=target)

    def _rejected(self, order: list[str]) -> str:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cfg.yaml"
            with self.assertRaises(ConfigError) as ctx:
                self._save(order, target)
            self.assertFalse(target.exists())
            plain = (self.service.get_message("MSG-KNW-09"), self.service.get_message("MSG-KNW-10"))
            self.assertTrue(any(m in str(ctx.exception) for m in plain), str(ctx.exception))
            return str(ctx.exception)

    def test_a_missing_data_evidence_is_rejected(self) -> None:
        self._rejected(["verified_admin", "installed_pack", "authoritative_document", "model_draft"])

    def test_rejections_are_plain_language_without_raw_codes(self) -> None:
        names = ["verified_admin", "installed_pack", "authoritative_document", "data_evidence"]
        each_once = self._rejected(names + ["verified_admin"])
        self.assertIn(self.service.get_message("MSG-KNW-09"), each_once)
        self.assertNotIn("not_each_name_once", each_once)
        draft_first = self._rejected(["model_draft"] + names)
        self.assertIn(self.service.get_message("MSG-KNW-10"), draft_first)
        self.assertNotIn("draft_not_last", draft_first)

    def test_b_verified_admin_twice_is_rejected(self) -> None:
        self._rejected(["verified_admin", "installed_pack", "verified_admin", "data_evidence", "model_draft"])

    def test_c_model_draft_first_is_rejected(self) -> None:
        self._rejected(["model_draft", "verified_admin", "installed_pack", "authoritative_document", "data_evidence"])

    def test_d_model_draft_above_installed_pack_is_rejected(self) -> None:
        self._rejected(["verified_admin", "model_draft", "installed_pack", "authoritative_document", "data_evidence"])

    def test_e_unknown_name_is_rejected(self) -> None:
        self._rejected(["verified_admin", "installed_pack", "authoritative_document", "data_evidence", "wizard"])

    def test_valid_swap_of_verified_admin_and_installed_pack_is_accepted(self) -> None:
        swapped = ["installed_pack", "verified_admin", "authoritative_document", "data_evidence", "model_draft"]
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cfg.yaml"
            saved = self._save(swapped, target)
            self.assertEqual(saved.get("knowledge.authority_order"), swapped)
            self.assertEqual(yaml.safe_load(target.read_text(encoding="utf-8"))["knowledge"][self._KEY], swapped)

    def test_a_rejection_leaves_the_previous_order_in_place(self) -> None:
        swapped = ["installed_pack", "verified_admin", "authoritative_document", "data_evidence", "model_draft"]
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cfg.yaml"
            self._save(swapped, target)
            before = target.read_text(encoding="utf-8")
            with self.assertRaises(ConfigError):
                self._save(["model_draft", "installed_pack", "verified_admin", "authoritative_document", "data_evidence"], target)
            self.assertEqual(target.read_text(encoding="utf-8"), before)
            svc = ConfigService(user_config_path=target)
            self.assertEqual(svc.load().get("knowledge.authority_order"), swapped)

    def test_list_of_strings_outside_the_allowed_list_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cfg.yaml"
            with self.assertRaises(ConfigError) as ctx:
                self.service.save({"knowledge": {"formula_allowed_functions": ["SUM", "LOWER"]}}, target_path=target)
            self.assertIn("formula_allowed_functions", str(ctx.exception))
            self.assertFalse(target.exists())

    def test_narrowing_the_allowed_list_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            saved = self.service.save({"knowledge": {"formula_allowed_functions": ["SUM", "AVG"]}}, target_path=Path(tmp) / "cfg.yaml")
            self.assertEqual(saved.get("knowledge.formula_allowed_functions"), ["SUM", "AVG"])

    def test_schema_allowed_list_is_readable(self) -> None:
        allowed = self.service.schema_allowed("knowledge.formula_allowed_functions")
        self.assertEqual(set(allowed), {"SUM", "COUNT", "AVG", "MIN", "MAX", "ABS", "NULLIF", "COALESCE", "CAST"})


class TestProofConfigCacheContentHash(unittest.TestCase):
    def test_same_size_same_mtime_but_different_content_is_reparsed(self) -> None:
        import os

        from autorag.tools import config_loader

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cfg.yaml"
            path.write_text("sec:\n  k: 1\n", encoding="utf-8")
            stamp = path.stat().st_mtime_ns
            size = path.stat().st_size
            config_loader._CACHE.clear()  # noqa: SLF001
            self.assertEqual(config_loader.load_proof_config(path)["sec"]["k"], 1)
            path.write_text("sec:\n  k: 2\n", encoding="utf-8")
            os.utime(path, ns=(stamp, stamp))
            self.assertEqual(path.stat().st_size, size)
            self.assertEqual(config_loader.load_proof_config(path)["sec"]["k"], 2)

    def test_cache_stamp_holds_a_sha256_of_the_file(self) -> None:
        import hashlib

        from autorag.tools import config_loader

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cfg.yaml"
            path.write_text("sec:\n  k: 1\n", encoding="utf-8")
            config_loader._CACHE.clear()  # noqa: SLF001
            config_loader.load_proof_config(path)
            stamp = config_loader._CACHE[path.resolve()][0]  # noqa: SLF001
            self.assertIn(hashlib.sha256(path.read_bytes()).hexdigest(), stamp)


class TestStep2RetrievalChunkAndStrings(unittest.TestCase):
    def test_retrieval_chunk_defaults_128_16_parent_350_words_and_save_above_model_cap_refused(self) -> None:
        import json

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model_dir = root / "model"
            model_dir.mkdir()
            (model_dir / "tokenizer.json").write_text(
                json.dumps({"truncation": {"max_length": 128}}),
                encoding="utf-8",
            )
            cfg_path = root / "user.yaml"
            svc = ConfigService(user_config_path=cfg_path)
            cfg = svc.load()
            self.assertEqual(cfg.get("retrieval.chunk_max_tokens"), 128)
            self.assertEqual(cfg.get("retrieval.chunk_overlap_tokens"), 16)
            self.assertEqual(cfg.get("retrieval.parent_max_words"), 350)
            with self.assertRaises(ConfigError) as ctx_dropped:
                cfg.get("retrieval.embedding_max_tokens")
            self.assertIn(
                svc.get_message("MSG-CFG-08", dotted_key="retrieval.embedding_max_tokens"),
                str(ctx_dropped.exception),
            )

            with self.assertRaises(ConfigError) as ctx_cap:
                svc.save(
                    {"retrieval": {"embedding_model_path": str(model_dir), "chunk_max_tokens": 256}},
                    target_path=cfg_path,
                )
            self.assertIn("128", str(ctx_cap.exception))

    def test_strings_msg_doc_13_free_and_valid(self) -> None:
        svc = ConfigService()
        msg = svc.get_message("MSG-DOC-13", words=140, max_words=90)
        self.assertIn("140", msg)
        self.assertIn("90", msg)


class TestFix2fConfigRoundTripAndMigration(unittest.TestCase):
    """WO-G6-SB1 fix2f: save/reload across every group, retired key migration, and locked worker limit."""

    _GROUP_UPDATES: dict[str, tuple[str, object]] = {
        "app": ("company_name", "Fix2f Co"),
        "network": ("egress_scan_interval_ms", 300),
        "sources": ("query_timeout_sec", 45),
        "documents": ("max_file_mb", 60),
        "web_reader": ("default_depth", 3),
        "auto_build": ("sample_rows_shown", 7),
        "knowledge": ("versions_to_keep", 12),
        "refresh": ("retry_count", 4),
        "model": ("request_timeout_sec", 90),
        "conversation": ("chats_kept_per_user", 60),
        "uploads": ("max_file_mb", 25),
        "auth": ("min_password_length", 14),
        "roles": ("scope_column", "team_id"),
        "benchmark": ("alert_drop_pts", 7),
        "evaluation": ("probabilistic_runs", 4),
        "trust": ("inference_min_confidence", 0.9),
        "planner": ("min_coverage_pct", 90),
        "answer": ("self_correction_rounds", 3),
        "retrieval": ("keyword_top_k", 60),
        "privacy": ("log_customer_text", True),
        "temp_files": ("sweep_on_start_hours", 2),
        "plugins": ("max_failures_before_disable", 4),
        "logging": ("keep_days", 45),
        "backup": ("keep_count", 21),
        "features": ("morning_briefing", True),
        "diagnosis": ("min_effect_pct", 0.03),
        "verifier": ("timeout_ms", 6000),
        "discovery": ("output_dir", "discovery_out"),
        "doc_worker": ("wait_poll_sec", 0.1),
        "refresh_capture": ("default_max_pages", 120),
    }

    def setUp(self) -> None:
        self.service = ConfigService(
            schema_path=KIT_CONFIG_DIR / "config.schema.yaml",
            defaults_path=KIT_CONFIG_DIR / "default.yaml",
            strings_path=KIT_CONFIG_DIR / "strings.en.yaml",
            v6_defaults_path=KIT_CONFIG_DIR / "v6-defaults.json",
        )

    def test_save_any_setting_reloads_unchanged_for_every_top_level_group(self) -> None:
        baseline = self.service.load().to_dict()
        self.assertEqual(set(self._GROUP_UPDATES.keys()), set(baseline.keys()))
        for group, (key, value) in self._GROUP_UPDATES.items():
            with self.subTest(group=group, key=key):
                with tempfile.TemporaryDirectory() as tmp:
                    target = Path(tmp) / f"{group}.yaml"
                    saved = self.service.save({group: {key: value}}, target_path=target)
                    self.assertEqual(saved.get(f"{group}.{key}"), value)
                    reloaded = ConfigService(
                        schema_path=KIT_CONFIG_DIR / "config.schema.yaml",
                        defaults_path=KIT_CONFIG_DIR / "default.yaml",
                        strings_path=KIT_CONFIG_DIR / "strings.en.yaml",
                        user_config_path=target,
                    ).load().to_dict()
                    expected = {
                        grp: dict(vals) for grp, vals in baseline.items()
                    }
                    expected[group][key] = value
                    self.assertEqual(reloaded, expected)

    def test_old_file_with_only_retired_key_takes_over_and_drops_old_key_on_save(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "legacy.yaml"
            target.write_text(
                yaml.safe_dump({"knowledge": {"embedding_model_path": "models/legacy_embed"}}),
                encoding="utf-8",
            )
            svc = ConfigService(
                schema_path=KIT_CONFIG_DIR / "config.schema.yaml",
                defaults_path=KIT_CONFIG_DIR / "default.yaml",
                strings_path=KIT_CONFIG_DIR / "strings.en.yaml",
                user_config_path=target,
            )
            loaded = svc.load()
            self.assertEqual(loaded.get("retrieval.embedding_model_path"), "models/legacy_embed")
            svc.save({"app": {"company_name": "Legacy Co"}}, target_path=target)
            raw = yaml.safe_load(target.read_text(encoding="utf-8"))
            self.assertNotIn("embedding_model_path", raw.get("knowledge", {}))
            self.assertEqual(raw["retrieval"]["embedding_model_path"], "models/legacy_embed")
            reloaded = svc.load()
            self.assertEqual(reloaded.get("retrieval.embedding_model_path"), "models/legacy_embed")
            self.assertEqual(reloaded.get("app.company_name"), "Legacy Co")

    def test_old_file_with_both_keys_old_at_former_default_loads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "both_default.yaml"
            target.write_text(
                yaml.safe_dump(
                    {
                        "knowledge": {"embedding_model_path": "models/bge-m3"},
                        "retrieval": {"embedding_model_path": "models/custom_embed"},
                    }
                ),
                encoding="utf-8",
            )
            svc = ConfigService(
                schema_path=KIT_CONFIG_DIR / "config.schema.yaml",
                defaults_path=KIT_CONFIG_DIR / "default.yaml",
                strings_path=KIT_CONFIG_DIR / "strings.en.yaml",
                user_config_path=target,
            )
            loaded = svc.load()
            self.assertEqual(loaded.get("retrieval.embedding_model_path"), "models/custom_embed")
            svc.save({}, target_path=target)
            raw = yaml.safe_load(target.read_text(encoding="utf-8"))
            self.assertNotIn("embedding_model_path", raw.get("knowledge", {}))
            self.assertEqual(raw["retrieval"]["embedding_model_path"], "models/custom_embed")

    def test_old_file_with_both_keys_conflicting_refuses_with_msg_cfg_31(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "both_conflict.yaml"
            target.write_text(
                yaml.safe_dump(
                    {
                        "knowledge": {"embedding_model_path": "models/hand_old"},
                        "retrieval": {"embedding_model_path": "models/hand_new"},
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(ConfigError) as ctx:
                ConfigService(
                    schema_path=KIT_CONFIG_DIR / "config.schema.yaml",
                    defaults_path=KIT_CONFIG_DIR / "default.yaml",
                    strings_path=KIT_CONFIG_DIR / "strings.en.yaml",
                    user_config_path=target,
                ).load()
            err = str(ctx.exception)
            self.assertIn("knowledge.embedding_model_path", err)
            self.assertIn("retrieval.embedding_model_path", err)
            self.assertNotIn("not a safe local folder", err.lower())
            expected_msg = self.service.get_message(
                "MSG-CFG-31",
                old_key="knowledge.embedding_model_path",
                old_val="models/hand_old",
                new_key="retrieval.embedding_model_path",
                new_val="models/hand_new",
            )
            self.assertEqual(err, expected_msg)

    def test_doc_worker_active_process_limit_locked_at_1(self) -> None:
        cfg = self.service.load()
        self.assertEqual(cfg.get("doc_worker.active_process_limit"), 1)
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "cfg.yaml"
            with self.assertRaises(ConfigError) as ctx:
                self.service.save({"doc_worker": {"active_process_limit": 2}}, target_path=target)
            self.assertIn("doc_worker.active_process_limit", str(ctx.exception))
            self.assertFalse(target.exists())
