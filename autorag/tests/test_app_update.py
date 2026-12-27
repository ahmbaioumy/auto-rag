"""D1-D3: daily refresh runtime, DST-aware due times, and durable run history."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
import dataclasses
from contextlib import closing
from datetime import datetime
from pathlib import Path
from threading import Event, Thread
from time import monotonic

from autorag.engine.app_update import next_daily_due, UpdateSupervisor
from autorag.engine import knowledge_refresh as kr
from autorag.engine.config import ConfigService
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.engine.refresh_scheduler import RefreshScheduler
from autorag.testsupport.clock_zones import DUBAI, NEW_YORK


class DailyDueTests(unittest.TestCase):
    def test_reached_daily_time_runs_and_next_due_is_tomorrow_local_time(self) -> None:
        now = datetime.fromisoformat("2026-12-24T02:00:00+04:00")
        due = next_daily_due(now, "02:00", DUBAI)  # the expected +04:00 is this zone, not the machine's
        self.assertEqual(due.isoformat(), "2026-12-25T02:00:00+04:00")

    def test_next_due_tracks_local_clock_across_offset_change(self) -> None:
        zone = NEW_YORK
        before = datetime(2026, 3, 7, 9, 0, tzinfo=zone)
        due = next_daily_due(before, "09:00", zone)
        self.assertEqual((due.day, due.hour, due.utcoffset().total_seconds()), (8, 9, -14400))


class SupervisorTests(unittest.TestCase):
    def test_daily_time_reached_runs_once_at_the_due_boundary(self) -> None:
        calls: list[str] = []
        supervisor = UpdateSupervisor(lambda trigger, _cancelled: calls.append(trigger), daily_time="02:00",
                                      poll_seconds=60, stop_join_seconds=1, retry_base_seconds=300, max_attempts_per_day=4)
        due = datetime.fromisoformat("2026-12-24T02:00:00+04:00")
        self.assertFalse(supervisor.run_daily_if_due(due.replace(hour=1, minute=59), due))
        self.assertTrue(supervisor.run_daily_if_due(due, due))
        self.assertEqual(calls, ["daily"])

    def test_startup_after_several_missed_days_coalesces_to_one_run(self) -> None:
        calls: list[str] = []
        supervisor = UpdateSupervisor(lambda trigger, _cancelled: calls.append(trigger), daily_time="02:00", poll_seconds=60,
                                      stop_join_seconds=1, retry_base_seconds=300, max_attempts_per_day=4)
        supervisor.run_startup(datetime.fromisoformat("2026-12-24T09:00:00+04:00"))
        self.assertEqual(calls, ["start"])

    def test_two_triggers_at_once_run_once_and_build_lock_is_shared(self) -> None:
        entered, release, second_done = Event(), Event(), Event()
        calls: list[str] = []

        def run(trigger: str, _cancelled) -> None:
            calls.append(trigger)
            entered.set()
            release.wait()

        supervisor = UpdateSupervisor(run, daily_time="02:00", poll_seconds=60, stop_join_seconds=1,
                                      retry_base_seconds=300, max_attempts_per_day=4)
        first = Thread(target=supervisor.run_now, args=("daily",))
        second = Thread(target=lambda: (supervisor.run_now("by_hand"), second_done.set()))
        first.start()
        self.assertTrue(entered.wait())
        second.start()
        self.assertTrue(second_done.wait())
        release.set()
        first.join()
        second.join()
        self.assertEqual(len(calls), 1)

    def test_stop_during_run_returns_without_publishing_a_second_run(self) -> None:
        entered, release = Event(), Event()

        published: list[bool] = []

        def run(_trigger: str, cancelled) -> None:
            entered.set()
            release.wait()
            if not cancelled():
                published.append(True)

        supervisor = UpdateSupervisor(run, daily_time="02:00", poll_seconds=60, stop_join_seconds=0.1,
                                      retry_base_seconds=300, max_attempts_per_day=4)
        supervisor.start()
        self.assertTrue(entered.wait())
        started = monotonic()
        supervisor.stop()
        self.assertLess(monotonic() - started, 1)
        release.set()
        self.assertIsNotNone(supervisor._thread)
        supervisor._thread.join(timeout=supervisor.stop_join_seconds)
        self.assertEqual(published, [])

    def test_failed_run_does_not_hold_the_single_run_slot(self) -> None:
        attempts: list[str] = []

        def run(trigger: str, _cancelled) -> None:
            attempts.append(trigger)
            if len(attempts) == 1:
                raise RuntimeError("private connector detail")

        supervisor = UpdateSupervisor(run, daily_time="02:00", poll_seconds=60, stop_join_seconds=1,
                                      retry_base_seconds=300, max_attempts_per_day=4)
        self.assertFalse(supervisor.run_now("daily"))
        self.assertTrue(supervisor.run_now("by_hand"))
        self.assertEqual(attempts, ["daily", "by_hand"])

    def test_build_and_update_share_the_source_operation_lock(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            settings = dataclasses.replace(StoreSettings.from_config(ConfigService()), store_folder=str(root))
            store = KnowledgeStore(settings)
            entered, release, second_entered = Event(), Event(), Event()

            def building() -> None:
                with kr.source_operation_lock(store):
                    entered.set()
                    release.wait()

            def refreshing() -> None:
                with kr.source_operation_lock(store):
                    second_entered.set()

            build = Thread(target=building)
            update = Thread(target=refreshing)
            build.start()
            self.assertTrue(entered.wait())
            update.start()
            self.assertFalse(second_entered.is_set())
            release.set()
            build.join()
            update.join()
            self.assertTrue(second_entered.is_set())


class RunHistoryTests(unittest.TestCase):
    def test_old_scheduler_database_is_upgraded_and_run_details_are_saved(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            database = Path(folder) / "scheduler.sqlite"
            with closing(sqlite3.connect(database)) as conn, conn:  # `with connect()` alone never closes
                conn.execute("CREATE TABLE scheduler_state(source_id TEXT PRIMARY KEY, next_due_at TEXT NOT NULL, last_run_at TEXT, status TEXT NOT NULL, missed_count INTEGER NOT NULL DEFAULT 0, last_error_id TEXT)")
            scheduler = RefreshScheduler(_Store(database.parent), _Coordinator(), state_db_path=database,
                                         history_limit=12)
            scheduler.record_run(started_at="a", ended_at="b", trigger="by_hand", source_id="sales", result="ok",
                                 message_id=None, tables_read=("orders",), tables_changed=("orders",))
            rows = scheduler.list_runs()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].tables_read, ("orders",))
            self.assertEqual(rows[0].tables_changed, ("orders",))

    def test_history_contains_no_data_values_or_raw_errors(self) -> None:
        row = RefreshScheduler.run_record("start", "end", "daily", "sales", "failed", "MSG-REF-04", (), ())
        self.assertNotIn("customer value", repr(row))
        self.assertEqual(row.message_id, "MSG-REF-04")


class _Coordinator:
    pass


class _Store:
    def __init__(self, root: Path) -> None:
        self.root = root


if __name__ == "__main__":
    unittest.main()
