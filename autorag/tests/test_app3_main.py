"""WO-APP3 point H: app_main starts in the ordered steps with an injected server factory (no FastAPI), shows the first-run page
when no user exists, binds 127.0.0.1, never logs a secret and stops cleanly. Untested when written (builder runs no tests)."""

from __future__ import annotations

import contextlib
import json
import logging
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import Mock

from autorag import app_main
from autorag.engine import knowledge_build as kb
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
        db = self.root.parent / (self.root.name + "-cc.sqlite")  # outside the app's data folder (files in it are refused)
        self.addCleanup(lambda: db.unlink(missing_ok=True))
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE calls (call_id INTEGER PRIMARY KEY, handled INTEGER)")
        conn.executemany("INSERT INTO calls VALUES (?, ?)", [(i, i % 3) for i in range(1, 30)])
        conn.commit()
        conn.close()
        entry = {"id": "cc_poc", "dialect": "sqlite", "server": "local", "database": str(db)}
        cfg = _with(self.svc.load(), sources={"sql_connections": [entry]})
        svc = _fixed(cfg)
        state_path = app_main._under(self.root, cfg.get("knowledge.store_folder")) / kb.BUILD_STATE_FILE
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps({"local_storage_consent": True}), encoding="utf-8")
        code, steps, _ = self._run(cfg, svc)
        self.assertEqual((code, steps), (0, list(app_main.STEPS)))
        parts = self.servers[0].parts
        built = parts.store.active_generation()
        self.assertIsNotNone(built)
        self.assertEqual(parts.source.source_id, "cc_poc")
        # WO-APP5 point 2: the documented admin call accepts the build's review in the app's own store, without a new build
        self.assertEqual(app_main.confirm_source_review(svc, data_dir=self.root), "confirmed")
        self.assertGreater(parts.store.active_generation(), built)

    def test_first_generation_is_not_read_or_built_without_storage_yes(self) -> None:
        db = self.root.parent / (self.root.name + "-no-consent.sqlite")
        self.addCleanup(lambda: db.unlink(missing_ok=True))
        with contextlib.closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("CREATE TABLE calls (call_id INTEGER PRIMARY KEY, handled INTEGER)")
        entry = {"id": "cc_poc", "dialect": "sqlite", "server": "local", "database": str(db)}
        cfg = _with(self.svc.load(), sources={"sql_connections": [entry]})
        code, _steps, _logs = self._run(cfg, _fixed(cfg))
        self.assertEqual(code, 0)
        self.addCleanup(self.servers[-1].parts.answers.close_engines)
        self.assertIsNone(self.servers[-1].parts.store.active_generation())
        state_path = app_main._under(self.root, cfg.get("knowledge.store_folder")) / kb.BUILD_STATE_FILE
        self.assertFalse(state_path.exists())

    def test_existing_generation_survives_startup_without_a_new_storage_yes(self) -> None:
        db = self.root.parent / (self.root.name + "-existing.sqlite")
        self.addCleanup(lambda: db.unlink(missing_ok=True))
        with contextlib.closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("CREATE TABLE calls (call_id INTEGER PRIMARY KEY, handled INTEGER)")
        entry = {"id": "cc_poc", "dialect": "sqlite", "server": "local", "database": str(db)}
        cfg = _with(self.svc.load(), sources={"sql_connections": [entry]})
        state_path = app_main._under(self.root, cfg.get("knowledge.store_folder")) / kb.BUILD_STATE_FILE
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps({"local_storage_consent": True}), encoding="utf-8")
        first, _steps, _logs = self._run(cfg, _fixed(cfg))
        self.assertEqual(first, 0)
        self.addCleanup(self.servers[-1].parts.answers.close_engines)
        generation = self.servers[-1].parts.store.active_generation()
        state_path.write_text(json.dumps({"local_storage_consent": False}), encoding="utf-8")
        second, _steps, _logs = self._run(cfg, _fixed(cfg))
        self.assertEqual(second, 0)
        self.addCleanup(self.servers[-1].parts.answers.close_engines)
        self.assertEqual(self.servers[-1].parts.store.active_generation(), generation)

    def test_restart_recovers_in_progress_source_build_step(self) -> None:
        import contextlib
        from autorag.engine import knowledge_build
        from autorag.ui.sources_pages import SourcesController

        store = Mock(root=self.root)
        store.active_generation.return_value = 4
        store.coordination_lock.return_value = contextlib.nullcontext()
        for step in knowledge_build.STEPS:
            with self.subTest(step=step):
                (self.root / knowledge_build.BUILD_STATE_FILE).write_text(
                    '{"state":"running","step":"' + step + '","previous_generation":2}', encoding="utf-8")
                controller = SourcesController(self.svc, store=store)
                self.assertEqual(controller.state()["state"], "stopped")

    def test_shared_recovery_restores_or_refuses_every_interrupted_step(self) -> None:
        from autorag.engine import knowledge_build

        class Store:
            def __init__(self, root: Path, active: int | None) -> None:
                self.root, self.active = root, active

            def active_generation(self):
                return self.active

            def activate(self, generation: int) -> None:
                self.active = generation

            def coordination_lock(self):
                return __import__("contextlib").nullcontext()

        for step in knowledge_build.STEPS:
            with self.subTest(step=step):
                (self.root / knowledge_build.BUILD_STATE_FILE).write_text(
                    '{"state":"running","step":"' + step + '","previous_generation":4}', encoding="utf-8")
                store = Store(self.root, 9)
                self.assertTrue(knowledge_build.recover_interrupted_build(store))
                self.assertEqual(store.active_generation(), 4)
                (self.root / knowledge_build.BUILD_STATE_FILE).write_text(
                    '{"state":"running","step":"' + step + '","previous_generation":null}', encoding="utf-8")
                self.assertFalse(knowledge_build.recover_interrupted_build(Store(self.root, None)))

    def test_real_startup_recovers_no_base_build_before_creating_answers(self) -> None:
        from autorag.engine import knowledge_build

        db = self.root.parent / (self.root.name + "-crashed-build.sqlite")
        self.addCleanup(lambda: db.unlink(missing_ok=True))
        with contextlib.closing(sqlite3.connect(db)) as connection, connection:
            connection.execute("CREATE TABLE calls (call_id INTEGER PRIMARY KEY, handled INTEGER)")
        entry = {"id": "cc_poc", "dialect": "sqlite", "server": "local", "database": str(db)}
        cfg = _with(self.svc.load(), sources={"sql_connections": [entry]})
        svc = _fixed(cfg)
        store_root = app_main._under(self.root, cfg.get("knowledge.store_folder"))
        store_root.mkdir(parents=True, exist_ok=True)
        for step in knowledge_build.STEPS:
            (store_root / knowledge_build.BUILD_STATE_FILE).write_text(
                '{"state":"running","step":"' + step + '","previous_generation":null}', encoding="utf-8")
            code, _steps, _logs = self._run(cfg, svc)
            self.assertEqual(code, 0)
            parts = self.servers[-1].parts
            self.assertIsNone(parts.source)
            self.assertEqual(parts.answers.ask("ann", "c1", "What is AHT?").message_id, "UI-SOURCE-NOT-CONNECTED")

    def test_real_startup_answers_pin_the_restored_previous_generation(self) -> None:
        db = self.root.parent / (self.root.name + "-previous-build.sqlite")
        self.addCleanup(lambda: db.unlink(missing_ok=True))
        with contextlib.closing(sqlite3.connect(db)) as connection, connection:
            connection.execute("CREATE TABLE calls (call_id INTEGER PRIMARY KEY, handled INTEGER)")
        entry = {"id": "cc_poc", "dialect": "sqlite", "server": "local", "database": str(db)}
        cfg = _with(self.svc.load(), sources={"sql_connections": [entry]})
        svc = _fixed(cfg)
        state_path = app_main._under(self.root, cfg.get("knowledge.store_folder")) / kb.BUILD_STATE_FILE
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps({"local_storage_consent": True}), encoding="utf-8")
        code, _steps, _logs = self._run(cfg, svc)
        self.assertEqual(code, 0)
        self.addCleanup(self.servers[-1].parts.answers.close_engines)
        store = self.servers[-1].parts.store
        previous = store.active_generation()
        self.assertIsNotNone(previous)
        partial = store.publish_items([], expected_generation=previous, keep_active_files=True)
        self.assertNotEqual(partial.gen_id, previous)
        (store.root / "source_build_state.json").write_text(
            '{"state":"running","step":"bindings","previous_generation":' + str(previous) + '}', encoding="utf-8")

        code, _steps, _logs = self._run(cfg, svc)
        self.assertEqual(code, 0)
        self.addCleanup(self.servers[-1].parts.answers.close_engines)
        parts = self.servers[-1].parts  # the app is closed again, so its own entry point, not the closed answers
        self.assertEqual(parts.store.active_generation(), previous)
        self.assertEqual(parts.entrypoint.pin(None).generation, previous)

    def test_close_engines_uses_answer_counter_without_operation_lock(self) -> None:
        import inspect

        engine = MockEngine()
        answers = app_main.Answers(engine, None)
        answers.close_engines()
        self.assertEqual(engine._connector.close_count, 1)
        self.assertNotIn("operation_lock", inspect.signature(app_main.Answers).parameters)

    def test_stop_and_wait_requests_stop_and_returns_after_its_bound(self) -> None:
        from autorag.ui.sources_pages import SourcesController

        controller = SourcesController(Mock())
        controller._run_lock.acquire()
        try:
            self.assertFalse(controller.stop_and_wait(0.01))
            self.assertTrue(controller._stop.is_set())
        finally:
            controller._run_lock.release()


    def test_source_components_share_the_admin_gate_and_generation_catalogue_provider(self) -> None:
        from unittest.mock import patch

        store, source, gate, auth = Mock(layer_sources={}), Mock(source_id="sales"), Mock(), Mock()
        store.active_generation.return_value = 4
        store.layer_sources = {}  # the knowledge layer registers each source on the store
        engine = Mock()
        engine._catalogue_for = Mock()
        with patch.object(app_main.kb, "read_hidden_names", return_value=()), \
                patch.object(app_main.kb, "read_structure", return_value=None), \
                patch.object(app_main.kl, "refresh"), \
                patch.object(app_main, "AuthAcl", return_value=Mock()), \
                patch.object(app_main.kref, "AnswerOrchestrator", return_value=Mock()), \
                patch.object(app_main.af, "build_engine", return_value=engine):
            built_engine, _entrypoint, admin = app_main.build_source_components(
                source, store=store, config=self.svc.load(), config_service=self.svc, pack={}, egress=Mock(),
                audit=Mock(), gate=gate, auth=auth)
        self.assertIs(built_engine, engine)
        self.assertIs(admin._gate, gate)
        self.assertIs(admin._model_provider, engine._catalogue_for)

    def test_a_failing_server_factory_stops_with_1_and_logs_only_the_step(self) -> None:
        def broken(_parts: app_main.AppParts) -> _Server:
            raise OSError("port in use")

        with self.assertLogs("autorag.app", level="ERROR") as logs:
            code = app_main.run(broken, config_service=self.svc, config=self.svc.load(), data_dir=self.root, vault=self.vault,
                                pack_loader=lambda _cfg: ({}, None), watchdog=False)
        self.assertEqual(code, 1)
        self.assertIn("start_failed step=server error_type=OSError", logs.output[-1])

    def test_disconnect_retires_active_connector_until_answer_finishes(self) -> None:
        started, finish = threading.Event(), threading.Event()
        connector = MockConnector()

        class Engine:
            _connector = connector

            def answer(self, question: str, principal_id: str):
                started.set()
                finish.wait()
                return app_main.ae.Answer("refused", message_id="MSG-SEM-15")

        answers = app_main.Answers(Engine(), None)
        worker = threading.Thread(target=answers.ask, args=("admin", "conversation", "hello"))
        worker.start()
        self.assertTrue(started.wait())
        disconnected = threading.Event()
        closer = threading.Thread(target=lambda: (answers.disconnect("UI-SOURCE-NOT-CONNECTED"), disconnected.set()))
        closer.start()
        disconnected_without_waiting = disconnected.wait(0.2)
        self.assertEqual(connector.close_count, 0)
        finish.set()
        worker.join()
        closer.join()
        self.assertTrue(disconnected_without_waiting)
        self.assertEqual(connector.close_count, 1)
        self.assertEqual(answers.ask("admin", "conversation", "hello").message_id, "UI-SOURCE-NOT-CONNECTED")

    def test_questions_continue_on_the_old_engine_while_build_holds_operation_lock(self) -> None:
        operation = threading.Lock()
        structure_published, proof_finished = threading.Event(), threading.Event()
        observed: list[str] = []

        def build() -> None:
            with operation:
                structure_published.set()
                proof_finished.wait()

        class Engine:
            def answer(self, question: str, principal_id: str):
                observed.append(principal_id + ":" + question)
                return app_main.ae.Answer("ready", message_id="MSG-SEM-15")

        answers = app_main.Answers(Engine(), None)
        builder = threading.Thread(target=build)
        builder.start()
        self.assertTrue(structure_published.wait())
        replies = []
        responders = [threading.Thread(target=lambda user=user, index=index: replies.append(
            answers.ask(user, "conversation", str(index)).text))
            for index, user in enumerate(("ann", "bob", "ann", "bob", "ann"))]
        for responder in responders:
            responder.start()
        for responder in responders:
            responder.join(10)  # they would wait for the lock for ever; 0.2 s failed on a loaded runner
        blocked = [responder.is_alive() for responder in responders]
        proof_finished.set()
        for responder in responders:
            responder.join()
        self.assertEqual(len(replies), 5)
        self.assertFalse(any(blocked))
        self.assertEqual(len(observed), 5)
        builder.join()
        self.assertEqual(set(observed), {"ann:0", "bob:1", "ann:2", "bob:3", "ann:4"})

    def test_source_pair_swap_during_answer_retries_without_releasing_old_pair(self) -> None:
        entered, continue_old = threading.Event(), threading.Event()
        calls: list[tuple[str, int | None]] = []

        class Engine:
            def __init__(self, name: str, slow: bool = False) -> None:
                self.name, self.slow = name, slow
            def answer(self, question: str, principal_id: str, generation: int | None = None):
                calls.append((self.name, generation))
                if self.slow:
                    entered.set()
                    continue_old.wait()
                return app_main.ae.Answer("ready", text=self.name)

        first, second = Engine("old", True), Engine("new")
        store = Mock()
        store.active_generation.return_value = 8
        answers = app_main.Answers(first, None, store=store)
        replies: list[str] = []
        worker = threading.Thread(target=lambda: replies.append(answers.ask(
            "ann", "c", "total", source_change_pending=True).text))
        worker.start()
        self.assertTrue(entered.wait())
        store.active_generation.return_value = 9
        answers.replace_engine(second, None, generation=9)
        continue_old.set()
        worker.join()
        self.assertEqual(replies, ["new"])
        self.assertEqual(calls, [("old", 8), ("new", 9)])

    def test_two_users_calculate_at_the_same_time(self) -> None:
        both_entered, finish = threading.Barrier(2), threading.Event()
        class Engine:
            def answer(self, question: str, principal_id: str):
                both_entered.wait(timeout=2)
                finish.set()
                return app_main.ae.Answer("ready", text=principal_id)
        answers = app_main.Answers(Engine(), None)
        replies: list[str] = []
        workers = [threading.Thread(target=lambda user=user: replies.append(
            answers.ask(user, "c", "total").text)) for user in ("ann", "bob")]
        for worker in workers: worker.start()
        for worker in workers: worker.join()
        self.assertTrue(finish.is_set())
        self.assertCountEqual(replies, ["ann", "bob"])


class MockEngine:
    def __init__(self) -> None:
        self._connector = MockConnector()

    def answer(self, question: str, principal_id: str):
        return app_main.ae.Answer("refused", message_id="MSG-SEM-15")


class MockConnector:
    def __init__(self) -> None:
        self.close_count = 0

    def close(self) -> None:
        self.close_count += 1


if __name__ == "__main__":
    unittest.main()
