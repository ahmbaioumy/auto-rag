"""The daily update against the wall clock (clock changes, sleep, a clock set back) and the order of quick source changes."""

from __future__ import annotations

import threading
import time
import unittest
from datetime import datetime, timedelta, timezone, tzinfo
from unittest import mock

from autorag.engine import app_update
from autorag.engine.app_update import UpdateSupervisor, create_update_service, startup_update_due
from autorag.engine.refresh_scheduler import next_daily_due
from autorag.tests.test_app6_integrated import _App
from autorag.testsupport.clock_zones import BERLIN as _BERLIN, DUBAI as _DUBAI

_DAILY = "02:30"


def _utc(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=timezone.utc)


def _starts(zone: tzinfo, first: datetime, hours: int) -> list[datetime]:
    """An app started every ten minutes; each start that finds a missed time runs and succeeds at once."""
    last, ran = first, []
    for step in range(1, hours * 6 + 1):
        now = (first + timedelta(minutes=10 * step)).astimezone(zone)
        if startup_update_due(last.astimezone(zone), now, _DAILY, zone):
            ran.append(now)
            last = now
    return ran


class DailyTimeAgainstTheClock(unittest.TestCase):
    def test_a_time_that_does_not_exist_or_exists_twice_runs_once_that_day(self) -> None:
        cases = (("forward", _BERLIN, _utc(2026, 3, 28, 22, 0), (2026, 3, 29)),
                 ("back", _BERLIN, _utc(2026, 10, 24, 22, 0), (2026, 10, 25)),
                 ("no change", _DUBAI, _utc(2026, 3, 28, 20, 0), (2026, 3, 29)))
        for label, zone, first, day in cases:
            with self.subTest(label):
                ran = _starts(zone, first, 12)
                self.assertEqual([(r.year, r.month, r.day) for r in ran], [day])
                after = next_daily_due(ran[0], _DAILY, zone)
                self.assertEqual(after.date(), ran[0].date() + timedelta(days=1))

    def test_a_start_after_sleep_past_the_time_runs_soon_and_once(self) -> None:
        for zone in (_BERLIN, _DUBAI):
            last = datetime(2026, 6, 1, 2, 30, 5, tzinfo=zone)
            woke = datetime(2026, 6, 3, 9, 0, tzinfo=zone)
            self.assertTrue(startup_update_due(last, woke, _DAILY, zone))
            self.assertFalse(startup_update_due(woke, woke + timedelta(minutes=10), _DAILY, zone))

    def _supervisor(self, runs: list[str]) -> UpdateSupervisor:
        return UpdateSupervisor(lambda trigger, _cancelled: runs.append(trigger) is None, daily_time=_DAILY, poll_seconds=30,
                                stop_join_seconds=1, retry_base_seconds=60, max_attempts_per_day=3,
                                clock=lambda: datetime(2026, 6, 1, 2, 30, tzinfo=_DUBAI))

    def test_a_clock_set_back_by_hand_gives_no_second_daily_run(self) -> None:
        runs: list[str] = []
        supervisor = self._supervisor(runs)
        due = datetime(2026, 6, 1, 2, 30, tzinfo=_DUBAI)
        self.assertTrue(supervisor.run_daily_if_due(due, due))
        self.assertFalse(supervisor.run_daily_if_due(due + timedelta(seconds=30), due))  # the same time reached again
        self.assertEqual(runs, ["daily"])

    def test_a_new_daily_time_on_the_same_day_still_runs(self) -> None:
        runs: list[str] = []
        supervisor = self._supervisor(runs)
        due = datetime(2026, 6, 1, 2, 30, tzinfo=_DUBAI)
        supervisor.run_daily_if_due(due, due)
        supervisor.set_daily_time("03:00")
        later = due.replace(hour=3, minute=0)
        self.assertTrue(supervisor.run_daily_if_due(later, later))


class SourceChangesInQuickOrder(unittest.TestCase):
    def _service(self):
        app = _App(self)
        app.build()
        service = create_update_service(store=app.store, source=app.source, pack=app.pack,
                                        config_service=app.svc, audit=app.audit)
        self.addCleanup(service.stop)
        return app, service

    def _settle(self, service) -> None:
        end = time.monotonic() + 20
        while time.monotonic() < end and service.supervisor.current_cancelled():
            time.sleep(0.05)

    def test_the_last_change_wins_even_when_the_threads_run_in_the_wrong_order(self) -> None:
        app, service = self._service()
        waiting: list = []

        class Held:
            def __init__(self, target, args=(), daemon=None):
                waiting.append((target, args))

            def start(self) -> None:
                return None

        with mock.patch.object(app_update.threading, "Thread", Held):
            service.set_source(app.source)
            service.set_source(None)
        for target, args in reversed(waiting):  # the second change's thread gets the lock first
            target(*args)
        self.assertIsNone(service.source)
        self.assertIsNone(service.runner)

    def test_no_update_starts_after_removal_from_a_thread_that_was_still_waiting(self) -> None:
        app, service = self._service()
        before = len(service.scheduler.list_runs())
        with app.store.coordination_lock():  # the replacement thread waits; this thread is "the one that was waiting"
            service.set_source(None)
            self.assertFalse(service.supervisor.run_now("by_hand"))
            self.assertEqual(len(service.scheduler.list_runs()), before)

    def test_a_structure_failure_older_than_the_build_does_not_block_after_a_source_change(self) -> None:
        app, service = self._service()
        failed_at = (service._active_read_time(app.source.source_id) - timedelta(seconds=1)).isoformat()
        service.scheduler.record_run(started_at=failed_at, ended_at=failed_at, trigger="daily",
                                     source_id=app.source.source_id, result="failed", message_id="MSG-REF-04",
                                     tables_read=(), tables_changed=(), failure_kind="structure_changed")
        with mock.patch.object(service.supervisor, "start"):
            service.set_source(app.source)
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline and any(t is not threading.current_thread() and t.daemon and t.is_alive()
                                                      for t in threading.enumerate()):
                time.sleep(0.05)
        self.assertFalse(service.supervisor._auto_blocked)


if __name__ == "__main__":
    unittest.main()
