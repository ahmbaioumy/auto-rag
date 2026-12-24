"""WO-APP3 point H: app_main starts in the ordered steps with an injected server factory (no FastAPI), shows the first-run page
when no user exists, binds 127.0.0.1, never logs a secret and stops cleanly. Untested when written (builder runs no tests)."""

from __future__ import annotations

import logging
import sqlite3
import tempfile
import unittest
from pathlib import Path
from typing import Any

from autorag import app_main
from autorag.engine.auth_store import InMemoryVault
from autorag.engine.config import SETTINGS_LOCK, ConfigService
from autorag.testsupport import g3_netguard


class _Server:
    def __init__(self, parts: app_main.AppParts, log: list[str]) -> None:
        self.parts, self.log = parts, log

    def serve(self) -> None:
        self.log.append("serve")

    def shutdown(self) -> None:
        self.log.append("shutdown")


def _with(cfg: Any, **sections: dict[str, Any]) -> Any:
    update = {name: getattr(cfg, name).model_copy(update=values) for name, values in sections.items()}
    return cfg.model_copy(update=update)


def _fixed(cfg: Any) -> ConfigService:
    """A settings service whose saved settings are `cfg` (the build's G5 owner rule reads the configured source from load())."""

    class _Svc(ConfigService):
        def load(self, overrides: Any = None):  # type: ignore[override]
            return cfg

    return _Svc()


class AppMainTests(unittest.TestCase):
    def setUp(self) -> None:
        net = g3_netguard.sockets_blocked()
        net.__enter__()
        self.addCleanup(net.__exit__, None, None, None)
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.svc = ConfigService()
        self.vault = InMemoryVault()
        self.servers: list[_Server] = []
        self.log: list[str] = []

    def _factory(self, parts: app_main.AppParts) -> _Server:
        server = _Server(parts, self.log)
        self.servers.append(server)
        return server

    def _run(self, cfg: Any, svc: ConfigService | None = None) -> tuple[int, list[str], list[str]]:
        steps: list[str] = []
        with self.assertLogs("autorag.app", level="INFO") as logs:
            logging.getLogger("autorag.app").info("start")
            code = app_main.run(self._factory, config_service=svc or self.svc, config=cfg, data_dir=self.root, vault=self.vault,
                                pack_loader=lambda _cfg: ({}, None), watchdog=False, on_step=steps.append)
        return code, steps, logs.output

    def test_first_start_order_first_run_and_clean_stop(self) -> None:
        code, steps, logs = self._run(self.svc.load())
        self.assertEqual(code, 0)
        self.assertEqual(steps, list(app_main.STEPS))
        (server,) = self.servers
        self.assertTrue(server.parts.first_run)
        self.assertEqual(server.parts.host, "127.0.0.1")
        self.assertEqual(self.log, ["serve", "shutdown"])
        # the chat page refuses a stored answer without these two (one rights state per page): the real start has both
        self.assertIsNotNone(server.parts.answers.rights_epoch())
        self.assertIs(server.parts.answers.coordination_lock(), SETTINGS_LOCK)
        token_file = self.root / str(self.svc.engine_setting("app_main", "first_admin_token_file"))
        self.assertTrue(token_file.exists())
        secret = token_file.read_text(encoding="utf-8")
        for line in logs:  # neither the token file content nor the session key reach the log
            self.assertNotIn(secret, line)
            self.assertNotIn(str(self.vault.get(str(self.svc.engine_setting("g9_security", "session_key_slot")))), line)
        # no source in the settings: the chat answers with the existing refusal, never a number
        self.assertEqual(server.parts.answers.ask("ann", "c1", "What is AHT?").message_id, "MSG-REP-CLI-need-source")

    def test_sqlite_source_builds_the_first_generation(self) -> None:
        db = self.root / "cc.sqlite"
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE calls (call_id INTEGER PRIMARY KEY, handled INTEGER)")
        conn.executemany("INSERT INTO calls VALUES (?, ?)", [(i, i % 3) for i in range(1, 30)])
        conn.commit()
        conn.close()
        entry = {"id": "cc_poc", "dialect": "sqlite", "server": "local", "database": str(db)}
        cfg = _with(self.svc.load(), sources={"sql_connections": [entry]})
        svc = _fixed(cfg)
        code, steps, _ = self._run(cfg, svc)
        self.assertEqual((code, steps), (0, list(app_main.STEPS)))
        parts = self.servers[0].parts
        built = parts.store.active_generation()
        self.assertIsNotNone(built)
        self.assertEqual(parts.source.source_id, "cc_poc")
        # WO-APP5 point 2: the documented admin call accepts the build's review in the app's own store, without a new build
        self.assertEqual(app_main.confirm_source_review(svc, data_dir=self.root), "confirmed")
        self.assertGreater(parts.store.active_generation(), built)

    def test_a_failing_server_factory_stops_with_1_and_logs_only_the_step(self) -> None:
        def broken(_parts: app_main.AppParts) -> _Server:
            raise OSError("port in use")

        with self.assertLogs("autorag.app", level="ERROR") as logs:
            code = app_main.run(broken, config_service=self.svc, config=self.svc.load(), data_dir=self.root, vault=self.vault,
                                pack_loader=lambda _cfg: ({}, None), watchdog=False)
        self.assertEqual(code, 1)
        self.assertIn("start_failed step=server error_type=OSError", logs.output[-1])


if __name__ == "__main__":
    unittest.main()
