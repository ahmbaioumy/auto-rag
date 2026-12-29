"""D1/D2: the production update service publishes a real SQLite refresh for the app answer path."""

from __future__ import annotations

import copy
import gc
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

import psutil

from autorag import app_main
from autorag.engine.app_update import create_update_service
from autorag.engine.app_update import UpdateSupervisor
from autorag.engine.auth_store import InMemoryVault
from autorag.engine.config import ConfigService
from autorag.engine import source_review as sr
from autorag.tests.test_app6_integrated import _AMOUNT_Q, _App, _PACK, _PASSWORD, _ask, _db, _last_answer, _numbers
from autorag.tests.test_app6_integrated import _sign_in


class ProductionUpdateIntegration(unittest.TestCase):
    def allow_first_build(self, settings: ConfigService, data_dir: Path) -> None:
        from autorag.engine.knowledge_build import BUILD_STATE_FILE

        path = app_main._under(data_dir, settings.load().get("knowledge.store_folder")) / BUILD_STATE_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"local_storage_consent":true}', encoding="utf-8")

    def test_planned_update_requires_yes_only_before_the_first_generation(self) -> None:
        from autorag.engine import knowledge_build as kb

        app = _App(self)
        service = create_update_service(store=app.store, source=app.source, pack=app.pack,
                                        config_service=app.svc, audit=app.audit)
        self.addCleanup(service.stop)
        sentinel = object()
        with mock.patch.object(service.scheduler, "run_refresh", return_value=sentinel) as refresh:
            self.assertFalse(service._run("daily", lambda: False))
            refresh.assert_not_called()
            state_path = app.store.root / kb.BUILD_STATE_FILE
            state_path.write_text('{"local_storage_consent":true}', encoding="utf-8")
            self.assertIs(service._run("daily", lambda: False), sentinel)
            refresh.assert_called_once()

        app.build()
        (app.store.root / kb.BUILD_STATE_FILE).write_text('{"local_storage_consent":false}', encoding="utf-8")
        with mock.patch.object(service.scheduler, "run_refresh", return_value=sentinel) as refresh:
            self.assertIs(service._run("daily", lambda: False), sentinel)
            refresh.assert_called_once()

    def test_build_read_time_suppresses_startup_until_next_daily_due(self) -> None:
        from datetime import datetime

        app = _App(self)
        app.build()
        service = create_update_service(store=app.store, source=app.source, pack=app.pack,
                                        config_service=app.svc, audit=app.audit)
        build_time = datetime.fromisoformat("2026-12-24T02:05:00+04:00")
        self.assertFalse(service._startup_due(datetime.fromisoformat("2026-12-24T02:30:00+04:00"),
                                              app.source.source_id, build_time))
        self.assertTrue(service._startup_due(datetime.fromisoformat("2026-12-25T02:10:00+04:00"),
                                             app.source.source_id, build_time))

    def test_successful_build_read_clears_structure_failure_from_page_and_retry_block(self) -> None:
        from datetime import datetime

        app = _App(self)
        app.build()
        service = create_update_service(store=app.store, source=app.source, pack=app.pack,
                                        config_service=app.svc, audit=app.audit)
        self.addCleanup(service.stop)
        failed_at = datetime.fromisoformat("2026-12-23T02:00:00+04:00").isoformat()
        service.scheduler.record_run(started_at=failed_at, ended_at=failed_at, trigger="daily",
                                     source_id=app.source.source_id, result="failed", message_id="MSG-REF-04",
                                     tables_read=(), tables_changed=(), failure_kind="structure_changed")
        with mock.patch.object(service.supervisor, "start"):
            service.start()
        self.assertFalse(service.supervisor._auto_blocked)
        self.assertIsNone(service.snapshot()["failed"])

    def test_non_structure_publication_failure_keeps_its_kind_when_columns_changed(self) -> None:
        from types import SimpleNamespace

        app = _App(self)
        app.build()
        service = create_update_service(store=app.store, source=app.source, pack=app.pack,
                                        config_service=app.svc, audit=app.audit)
        self.addCleanup(service.stop)
        with closing(sqlite3.connect(app.db)) as conn, conn:
            conn.execute("ALTER TABLE invoice ADD COLUMN note TEXT")
        refusal = SimpleNamespace(published=False, generation=app.store.active_generation(), cursors=(),
                                  run_id="test-run", message_id="MSG-REF-04", failure_kind="disk_full")
        with mock.patch.object(service.scheduler.coordinator, "publish", return_value=refusal):
            run = service.scheduler.run_refresh(app.source.source_id, service.runner, trigger="daily",
                                                daily_time="02:00")
        self.assertEqual(run.failure_kind, "disk_full")
        self.assertIn("main.invoice", run.tables_changed)
        self.assertIn("main.invoice.note", run.changed_items)

    def test_source_change_requests_cancel_without_waiting_for_coordination_lock(self) -> None:
        app = _App(self)
        app.build()
        service = create_update_service(store=app.store, source=app.source, pack=app.pack,
                                        config_service=app.svc, audit=app.audit)
        self.addCleanup(service.stop)
        import threading

        started = threading.Event()
        release = threading.Event()
        returned = threading.Event()

        def hold_lock():
            with app.store.coordination_lock():
                started.set()
                release.wait()

        worker = threading.Thread(target=hold_lock)
        worker.start()
        self.assertTrue(started.wait(timeout=2))
        setter = threading.Thread(target=lambda: (service.set_source(None), returned.set()))
        setter.start()
        self.assertTrue(returned.wait(timeout=2))
        self.assertTrue(service.supervisor.current_cancelled())
        release.set()
        worker.join(timeout=2)
        setter.join(timeout=2)

    def test_run_setup_exception_is_recorded_as_failure(self) -> None:
        app = _App(self)
        app.build()
        service = create_update_service(store=app.store, source=app.source, pack=app.pack,
                                        config_service=app.svc, audit=app.audit)
        self.addCleanup(service.stop)
        with mock.patch.object(service.supervisor, "_run", side_effect=RuntimeError("setup failure")), \
                mock.patch.object(service.scheduler, "record_failure", return_value="failure-row") as record:
            self.assertFalse(service.supervisor.run_now("daily"))
        record.assert_called_once()

    def test_update_service_remeasures_bindings_before_publish(self) -> None:
        app = _App(self)
        app.build()
        service = create_update_service(store=app.store, source=app.source, pack=app.pack,
                                        config_service=app.svc, audit=app.audit)
        self.assertIsNotNone(service)
        self.assertIsNotNone(service.scheduler.coordinator._binding_prover)

    def test_source_can_be_removed_and_replaced_without_rebuilding_service(self) -> None:
        app = _App(self)
        app.build()
        service = create_update_service(store=app.store, source=app.source, pack=app.pack,
                                        config_service=app.svc, audit=app.audit)
        self.assertIsNotNone(service)
        self.addCleanup(service.stop)
        service.set_source(None)
        self.assertIsNone(service.source)
        service.set_source(app.source)
        self.assertIs(service.source, app.source)
        self.assertTrue(callable(service.runner))

    def test_renamed_measure_column_is_withdrawn_after_refresh_proof(self) -> None:
        app = _App(self)
        app.build()
        service = create_update_service(store=app.store, source=app.source, pack=app.pack,
                                        config_service=app.svc, audit=app.audit)
        self.assertIsNotNone(service)
        with closing(sqlite3.connect(app.db)) as conn, conn:
            conn.execute("ALTER TABLE invoice RENAME COLUMN gross TO total_value")
        self.assertTrue(service.supervisor.run_now("by_hand"))
        proof = app_main.kb.read_proof(app.store, app.store.active_generation())
        self.assertIsNotNone(proof)
        self.assertNotIn("gross", {entry.subject for entry in proof.bound})
        self.assertIn("main.invoice", service.scheduler.list_runs()[0].tables_changed)

    def test_ambiguous_row_key_and_broken_measure_are_not_kept_as_proven(self) -> None:
        app = _App(self)
        app.build()
        service = create_update_service(store=app.store, source=app.source, pack=app.pack,
                                        config_service=app.svc, audit=app.audit)
        self.assertIsNotNone(service)
        with closing(sqlite3.connect(app.db)) as conn, conn:
            conn.execute("CREATE TABLE invoice_copy(id INTEGER, net INTEGER, tax INTEGER, gross INTEGER)")
            conn.execute("INSERT INTO invoice_copy SELECT id % 2, net, tax, net FROM invoice")
            conn.execute("DROP TABLE invoice")
            conn.execute("ALTER TABLE invoice_copy RENAME TO invoice")
        self.assertTrue(service.supervisor.run_now("by_hand"))
        proof = app_main.kb.read_proof(app.store, app.store.active_generation())
        self.assertIsNotNone(proof)
        self.assertNotIn("gross", {entry.subject for entry in proof.bound})
        self.assertIn("main.invoice", service.scheduler.list_runs()[0].changed_items)

    def test_daily_time_is_saved_through_config_service(self) -> None:
        app = _App(self)
        app.build()
        service = create_update_service(store=app.store, source=app.source, pack=app.pack,
                                        config_service=app.svc, audit=app.audit)
        self.assertIsNotNone(service)
        self.assertTrue(service.set_daily_time("03:15"))
        self.assertEqual(app.svc.load().get("refresh.daily_time"), "03:15")

    def test_changed_row_and_new_column_are_used_after_production_update(self) -> None:
        app = _App(self)
        app.pack = copy.deepcopy(app.pack)
        app.pack["standard_fields"]["bonus"] = {"type": "amount", "unit": "count", "additivity": "additive"}
        app.pack["kpis"].append({"id": "TOTAL_BONUS", "name": "total bonus", "unit": "count", "formula": "SUM(bonus)"})
        app.pack["answerable_metrics"].append("TOTAL_BONUS")
        app.build()
        app.confirm_review()
        _gate, _entry, answers = app.parts()
        client = app.web(answers)
        _sign_in(self, client, "ann")
        old_amount = app.total("sale", "amount")

        with closing(sqlite3.connect(app.db)) as conn, conn:
            conn.execute("ALTER TABLE sale ADD COLUMN bonus INTEGER")
            conn.execute("UPDATE sale SET amount = amount + 5, bonus = id")
        new_amount = app.total("sale", "amount")
        with closing(sqlite3.connect(app.db)) as conn, conn:
            expected_bonus = conn.execute("SELECT SUM(bonus) FROM sale").fetchone()[0]

        service = create_update_service(store=app.store, source=app.source, pack=app.pack,
                                        config_service=app.svc, audit=app.audit)
        self.assertIsNotNone(service)
        self.assertTrue(service.supervisor.run_now("by_hand"))
        self.assertGreater(new_amount, old_amount)
        self.assertIn("main.sale", service.scheduler.list_runs()[0].tables_changed)

        review = sr.read_reviews(app.store, app.store.active_generation())[app.source.source_id]
        self.assertEqual(service.snapshot()["new_columns"], 1)  # offered, and not answerable before the confirmation
        before = _last_answer(_ask(self, client, "What is total bonus?"))
        self.assertNotIn(expected_bonus, _numbers(before), before)
        self.assertEqual(app_main.confirm_source_review(app.svc, store=app.store, source_id=app.source.source_id,
                                                        expected_fingerprint=review["fingerprint"]), "confirmed")
        amount_answer = _last_answer(_ask(self, client, _AMOUNT_Q))
        bonus_answer = _last_answer(_ask(self, client, "What is total bonus?"))
        self.assertIn(new_amount, _numbers(amount_answer), amount_answer)
        self.assertIn(expected_bonus, _numbers(bonus_answer), bonus_answer)
        service.stop()

    def test_failed_update_keeps_last_generation_and_a_later_success_recovers(self) -> None:
        app = _App(self)
        app.build()
        generation = app.store.active_generation()
        service = create_update_service(store=app.store, source=app.source, pack=app.pack,
                                        config_service=app.svc, audit=app.audit)
        self.assertIsNotNone(service)
        real_runner = service.runner

        def fail(_source_id: str):
            raise RuntimeError("raw connector detail")

        service.runner = fail
        self.assertFalse(service.supervisor.run_now("daily"))  # run_now says whether the run succeeded (as in path2c)
        self.assertEqual(app.store.active_generation(), generation)
        self.assertEqual(service.scheduler.list_runs()[0].result, "failed")
        self.assertEqual(service.scheduler.list_runs()[0].message_id, "MSG-REF-04")
        service.runner = real_runner
        self.assertTrue(service.supervisor.run_now("by_hand"))
        self.assertEqual(service.scheduler.list_runs()[0].result, "ok")
        self.assertGreaterEqual(app.store.active_generation(), generation)
        service.stop()

    def test_real_app_start_wires_update_for_changed_row_and_new_column(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database = _db(root / "source.sqlite")
            settings = ConfigService(user_config_path=root / "settings.yaml")
            settings.save({"sources": {"sql_connections": [{"id": "update_sqlite", "dialect": "sqlite",
                                                              "server": "local", "database": str(database)}]}})
            data_dir = root / "app-data"
            self.allow_first_build(settings, data_dir)
            pack = copy.deepcopy(_PACK)
            pack["standard_fields"]["bonus"] = {"type": "amount", "unit": "count", "additivity": "additive"}
            pack["kpis"].append({"id": "TOTAL_BONUS", "name": "total bonus", "unit": "count", "formula": "SUM(bonus)"})
            pack["answerable_metrics"].append("TOTAL_BONUS")
            totals: dict[str, object] = {}

            class _StartedApp:
                def __init__(self, parts) -> None:
                    self.parts = parts

                def serve(self) -> None:
                    parts = self.parts
                    parts.auth.create_user("owner", _PASSWORD, roles=("admin",), must_change=False)
                    parts.auth.grant_resource("admin", [parts.source.source_id])
                    with closing(sqlite3.connect(database)) as conn, conn:
                        conn.execute("ALTER TABLE sale ADD COLUMN bonus INTEGER")
                        conn.execute("UPDATE sale SET amount = amount + 5, bonus = id")
                        totals["bonus"] = conn.execute("SELECT SUM(bonus) FROM sale").fetchone()[0]
                    totals["update"] = parts.update_service.supervisor.run_now("by_hand")
                    totals["review"] = app_main.confirm_source_review(settings, store=parts.store,
                                                                        source_id=parts.source.source_id)
                    totals["amount"] = _sum(database, "amount")
                    totals["answer_amount"] = parts.answers.ask("owner", "update-check", _AMOUNT_Q).text
                    totals["answer_bonus"] = parts.answers.ask("owner", "update-check", "What is total bonus?").text

                def shutdown(self) -> None:
                    self.parts.answers.close_engines()

            with mock.patch.object(UpdateSupervisor, "start"):
                result = app_main.run(lambda parts: _StartedApp(parts), config_service=settings, data_dir=data_dir,
                                      vault=InMemoryVault(), pack_loader=lambda _cfg: (pack, None), watchdog=False)
            self.assertEqual(result, 0)
            self.assertTrue(totals["update"])
            self.assertEqual(totals["review"], "confirmed")
            self.assertIn(_as_decimal(totals["amount"]), _numbers(str(totals["answer_amount"])))
            self.assertIn(_as_decimal(totals["bonus"]), _numbers(str(totals["answer_bonus"])))

    def test_a_missing_database_file_is_named_as_the_reason_and_the_next_try_succeeds(self) -> None:
        app = _App(self)
        app.build()
        service = create_update_service(store=app.store, source=app.source, pack=app.pack,
                                        config_service=app.svc, audit=app.audit)
        self.addCleanup(service.stop)
        gc.collect()
        away = app.db.with_suffix(".away")
        app.db.rename(away)
        try:
            self.assertFalse(service.supervisor.run_now("by_hand"))
        finally:
            away.rename(app.db)
        self.assertEqual(service.scheduler.list_runs()[0].failure_kind, "database_unreachable")
        self.assertTrue(service.supervisor.run_now("by_hand"))

    def test_a_question_while_the_file_is_gone_says_why_and_the_next_one_works(self) -> None:
        app = _App(self)
        app.build()
        app.confirm_review()
        _gate, _entry, answers = app.parts()
        expected = app.total("sale", "amount")
        self.assertIn(expected, _numbers(answers.ask("ann", "gone", _AMOUNT_Q).text))
        gc.collect()
        away = app.db.with_suffix(".away")
        app.db.rename(away)
        try:
            out = answers.ask("ann", "gone", _AMOUNT_Q)
        finally:
            away.rename(app.db)
        self.assertEqual(out.message_id, "MSG-SEM-64")
        self.assertIn("cannot be reached", out.message)
        self.assertEqual(_numbers(out.message), set())
        self.assertNotIn(app.db.name, out.message)
        self.assertIn(expected, _numbers(answers.ask("ann", "gone", _AMOUNT_Q).text))

    def test_the_app_holds_no_handle_on_the_source_file_between_reads(self) -> None:
        """Started app: first build, a question, an update, a question - then the file can be renamed at once."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database = _db(root / "source.sqlite")
            settings = ConfigService(user_config_path=root / "settings.yaml")
            settings.save({"sources": {"sql_connections": [{"id": "update_sqlite", "dialect": "sqlite",
                                                              "server": "local", "database": str(database)}]}})
            data_dir = root / "app-data"
            self.allow_first_build(settings, data_dir)
            seen: dict[str, object] = {}

            class _StartedApp:
                def __init__(self, parts) -> None:
                    self.parts = parts

                def serve(self) -> None:
                    parts = self.parts
                    parts.auth.create_user("owner", _PASSWORD, roles=("admin",), must_change=False)
                    parts.auth.grant_resource("admin", [parts.source.source_id])
                    app_main.confirm_source_review(settings, store=parts.store, source_id=parts.source.source_id)
                    gc.collect()
                    gc.disable()  # an unclosed connection stays open, as between two collections in the running app
                    try:
                        parts.answers.ask("owner", "handle-check", _AMOUNT_Q)
                        seen["update"] = parts.update_service.supervisor.run_now("by_hand")
                        parts.answers.ask("owner", "handle-check", _AMOUNT_Q)
                        seen["open"] = [f.path for f in psutil.Process().open_files() if f.path.endswith("source.sqlite")]
                        os.replace(database, root / "source.away")
                        os.replace(root / "source.away", database)
                        seen["renamed"] = True
                    finally:
                        gc.enable()

                def shutdown(self) -> None:
                    self.parts.answers.close_engines()

            with mock.patch.object(UpdateSupervisor, "start"):
                result = app_main.run(lambda parts: _StartedApp(parts), config_service=settings, data_dir=data_dir,
                                      vault=InMemoryVault(), pack_loader=lambda _cfg: (copy.deepcopy(_PACK), None),
                                      watchdog=False)
            self.assertEqual(result, 0)
            self.assertTrue(seen["update"])
            self.assertEqual(seen.get("open"), [])
            self.assertTrue(seen.get("renamed"))


def _sum(database: Path, column: str):
    with closing(sqlite3.connect(database)) as conn, conn:
        return conn.execute("SELECT SUM({}) FROM sale".format(column)).fetchone()[0]


def _as_decimal(value):
    from decimal import Decimal

    return Decimal(str(value))


if __name__ == "__main__":
    unittest.main()
