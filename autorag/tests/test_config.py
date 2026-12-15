"""Tests for single config service & string loader (WO-G1 Step 3)."""

from __future__ import annotations

import tempfile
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


class TestConfigService(unittest.TestCase):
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
        self.assertGreaterEqual(len(self.service.schema_keys), 224)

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
