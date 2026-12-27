"""WO-APP8 A1: the app reads the admin's settings file. Untested when written (builder runs no tests).

RED FIRST: app_main called ConfigService() without a settings path, so a settings file was never read; no file was created; a
broken file could not exist for the app. Real parts: the real ConfigService on a temporary file, the real app_main.run with an
injected server (no web framework)."""

from __future__ import annotations

import logging
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from autorag import app_main
from autorag.engine import path_allow
from autorag.engine.auth_store import InMemoryVault
from autorag.engine.config import ConfigService
from autorag.testsupport import g3_netguard


class _Server:
    def __init__(self, parts: app_main.AppParts) -> None:
        self.parts = parts

    def serve(self) -> None:
        return None

    def shutdown(self) -> None:
        return None


class SettingsFile(unittest.TestCase):
    def setUp(self) -> None:
        net = g3_netguard.sockets_blocked()
        net.__enter__()
        self.addCleanup(net.__exit__, None, None, None)
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root / "admin" / "settings.yaml"
        self.servers: list[_Server] = []

    def _run(self) -> tuple[int, list[str]]:
        def factory(parts: app_main.AppParts) -> _Server:
            self.servers.append(_Server(parts))
            return self.servers[-1]

        with self.assertLogs("autorag.app", level="INFO") as logs:
            logging.getLogger("autorag.app").info("start")
            code = app_main.run(factory, settings_file=self.file, data_dir=self.root, vault=InMemoryVault(),
                                pack_loader=lambda _cfg: ({}, None), watchdog=False)
        return code, logs.output

    def test_the_default_place_is_the_app_folder(self) -> None:
        svc = ConfigService()
        expected = app_main.app_root(svc) / str(svc.engine_setting("app_main", "settings_file"))
        self.assertEqual(app_main.settings_path(None, svc), expected)
        self.assertEqual(app_main.settings_path(self.file, svc), self.file)  # the start option wins

    def test_first_start_creates_a_commented_file_without_secrets_that_gives_the_defaults(self) -> None:
        code, _ = self._run()
        self.assertEqual(code, 0)
        text = self.file.read_text(encoding="utf-8")
        comments = [line for line in text.splitlines() if line.lstrip().startswith("#")]  # indented under their group
        self.assertGreater(len(comments), 50)  # every setting carries its explanation
        base = ConfigService()
        for dotted in base._secret_keys:  # noqa: SLF001 - the schema's secret keys
            self.assertNotIn(dotted.split(".", 1)[1] + ":", text)
        self.assertEqual(ConfigService(user_config_path=self.file).load().to_dict(), base.load().to_dict())

    def test_the_app_uses_the_admins_value(self) -> None:
        app_main.write_default_settings(ConfigService(), self.file)
        doc = yaml.safe_load(self.file.read_text(encoding="utf-8"))
        doc["network"]["engine_port"] = 8799
        self.file.write_text(yaml.safe_dump(doc), encoding="utf-8")
        code, _ = self._run()
        self.assertEqual(code, 0)
        self.assertEqual(self.servers[0].parts.port, 8799)
        self.assertEqual(self.servers[0].parts.config_service.user_config_path, self.file)

    def test_a_broken_file_stops_with_its_line_and_is_kept(self) -> None:
        self.file.parent.mkdir(parents=True)
        broken = "app:\n  timezone: Asia/Dubai\nnetwork: [unclosed\n  engine_port: 1\n"
        self.file.write_text(broken, encoding="utf-8")
        code, logs = self._run()
        self.assertEqual(code, 1)
        self.assertEqual(self.servers, [])  # never started on the defaults
        self.assertTrue(any("settings_file_refused" in line and "line" in line and str(self.file) in line for line in logs), logs)
        self.assertEqual(self.file.read_text(encoding="utf-8"), broken)

    def test_a_value_that_is_not_allowed_stops_with_its_key(self) -> None:
        app_main.write_default_settings(ConfigService(), self.file)
        doc = yaml.safe_load(self.file.read_text(encoding="utf-8"))
        doc["network"]["engine_port"] = "not a port"
        self.file.write_text(yaml.safe_dump(doc), encoding="utf-8")
        code, logs = self._run()
        self.assertEqual(code, 1)
        self.assertTrue(any("settings_file_refused" in line and "engine_port" in line for line in logs), logs)

    def test_a_secret_in_the_file_is_refused(self) -> None:
        app_main.write_default_settings(ConfigService(), self.file)
        doc = yaml.safe_load(self.file.read_text(encoding="utf-8"))
        doc["network"]["client_token"] = "typed-into-the-file"
        self.file.write_text(yaml.safe_dump(doc), encoding="utf-8")
        code, logs = self._run()
        self.assertEqual(code, 1)
        self.assertTrue(all("typed-into-the-file" not in line for line in logs))

    def test_a_relative_path_is_read_from_the_start_folder(self) -> None:
        app_main.write_default_settings(ConfigService(), self.file)
        doc = yaml.safe_load(self.file.read_text(encoding="utf-8"))
        doc["network"]["engine_port"] = 8799
        self.file.write_text(yaml.safe_dump(doc), encoding="utf-8")
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.file.parent)
        self.file = Path(self.file.name)  # relative, as typed after --settings
        code, _ = self._run()
        self.assertEqual(code, 0)
        self.assertEqual(self.servers[0].parts.port, 8799)
        self.assertTrue(self.servers[0].parts.config_service.user_config_path.is_absolute())

    def test_network_and_device_paths_are_refused_without_file_access(self) -> None:
        real_stat = os.stat
        touched: list[str] = []

        def watched(path: object, *args: object, **kwargs: object) -> os.stat_result:
            if "server" in str(path):
                touched.append(str(path))
                raise OSError("no network")
            return real_stat(path, *args, **kwargs)  # type: ignore[arg-type]

        svc = ConfigService()
        with mock.patch("os.stat", watched):
            for raw in (r"\\server\share\settings.yaml", "//server/share/settings.yaml", r"\\?\C:\server\settings.yaml"):
                with self.assertRaises(app_main.SettingsFileError, msg=raw):
                    app_main.settings_path(raw, svc)
        self.assertEqual(touched, [])

    def test_a_mapped_network_drive_is_refused(self) -> None:
        with mock.patch.object(path_allow, "_get_drive_type", return_value=4):  # 4 = DRIVE_REMOTE
            code, logs = self._run()
        self.assertEqual(code, 1)
        self.assertEqual(self.servers, [])
        self.assertFalse(self.file.exists())
        self.assertTrue(any("settings_file_refused" in line and "UI-SETTINGS-FILE-NOT-LOCAL" in line for line in logs), logs)

    def test_the_start_option_is_read(self) -> None:
        self.assertEqual(app_main.start_options(["--settings", str(self.file)]).settings, self.file)
        self.assertTrue(app_main.start_options(["--confirm-review"]).confirm_review)


if __name__ == "__main__":
    unittest.main()
