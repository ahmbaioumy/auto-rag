"""path2c: answer isolation, retry policy, startup coalescing, reasons, settings, and source replacement."""

from __future__ import annotations

import inspect
import threading
import unittest

from autorag.app_main import Answers
from autorag.engine.app_update import UpdateSupervisor, classify_update_failure, retry_wait_seconds, startup_update_due
from autorag.engine.refresh_scheduler import RefreshRun


class Path2cUpdatePolicyTests(unittest.TestCase):
    def test_new_day_allows_daily_run_after_maximum_failures(self) -> None:
        from datetime import datetime

        current = [datetime.fromisoformat("2026-12-24T02:00:00+04:00")]
        failed = RefreshRun("2026-12-24T02:00:00+04:00", "2026-12-24T02:00:00+04:00", "daily", "sales",
                            "failed", "MSG-REF-04", (), (), "database_unreachable", True)
        outcomes = iter((failed, failed, failed, True))
        supervisor = UpdateSupervisor(lambda _trigger, _cancelled: next(outcomes), daily_time="02:00",
                                      poll_seconds=30, stop_join_seconds=1, retry_base_seconds=3,
                                      max_attempts_per_day=3, clock=lambda: current[0])
        for _ in range(3):
            self.assertFalse(supervisor.run_now("daily"))
        current[0] = datetime.fromisoformat("2026-12-25T02:00:00+04:00")
        self.assertTrue(supervisor.run_now("daily"))

    def test_structure_block_expires_and_is_not_restored_next_day(self) -> None:
        from datetime import datetime

        today = datetime.fromisoformat("2026-12-24T02:00:00+04:00")
        next_day = datetime.fromisoformat("2026-12-25T02:00:00+04:00")
        run = RefreshRun(today.isoformat(), today.isoformat(), "daily", "sales", "failed", "MSG-REF-04", (), (),
                         "structure_changed", False, ("main.sales.amount",))
        current = [today]
        supervisor = UpdateSupervisor(lambda _trigger, _cancelled: True if current[0] == next_day else run,
                                      daily_time="02:00", poll_seconds=30,
                                      stop_join_seconds=1, retry_base_seconds=3, max_attempts_per_day=3,
                                      clock=lambda: current[0])
        self.assertFalse(supervisor.run_now("daily"))
        self.assertFalse(supervisor.run_now("retry"))
        current[0] = next_day
        supervisor.restore_history((run,), "sales", next_day)
        self.assertTrue(supervisor.run_now("daily"))

    def test_answers_do_not_take_the_build_update_lock(self) -> None:
        self.assertNotIn("operation_lock", inspect.signature(Answers).parameters)

    def test_retry_wait_grows_and_is_bounded_by_daily_attempt_limit(self) -> None:
        self.assertEqual(retry_wait_seconds(1, 3), 3)
        self.assertEqual(retry_wait_seconds(2, 3), 6)
        self.assertEqual(retry_wait_seconds(3, 3), 12)
        self.assertFalse(retry_wait_seconds(4, 3))

    def test_startup_runs_only_when_daily_time_was_missed(self) -> None:
        from datetime import datetime

        last_good = datetime.fromisoformat("2026-12-24T02:05:00+04:00")
        before_due = datetime.fromisoformat("2026-12-24T02:30:00+04:00")
        after_due = datetime.fromisoformat("2026-12-25T02:10:00+04:00")
        self.assertEqual([startup_update_due(last_good, before_due, "02:00") for _ in range(3)], [False, False, False])
        self.assertTrue(startup_update_due(last_good, after_due, "02:00"))

    def test_update_values_have_config_service_defaults(self) -> None:
        from autorag.engine.config import ConfigService

        service = ConfigService()
        for key in ("refresh.daily_time", "update.history_limit", "update.poll_interval_seconds",
                    "update.stop_join_seconds", "update.retry_max_tries_per_day", "update.retry_base_wait_minutes"):
            group, name = key.split(".", 1)
            value = service.setting_default(key) if group == "refresh" else service.engine_setting(group, name)
            self.assertIsNotNone(value, key)

    def test_failure_kind_has_plain_actionable_reason_without_raw_error(self) -> None:
        reason = classify_update_failure("database_unreachable", "private server text")
        self.assertIn("database", reason.lower())
        self.assertNotIn("private server text", reason)
        self.assertEqual(classify_update_failure("unknown", "private server text"),
                         "UI-ADMIN-UPDATE-REASON-UNKNOWN")

    def test_retryable_failures_schedule_growing_waits_and_stop_at_daily_limit(self) -> None:
        from datetime import datetime

        now = datetime.fromisoformat("2026-12-24T02:00:00+04:00")
        run = RefreshRun(now.isoformat(), now.isoformat(), "daily", "sales", "failed", "MSG-REF-04", (), (),
                         "database_unreachable", True)
        supervisor = UpdateSupervisor(lambda _trigger, _cancelled: run, daily_time="02:00", poll_seconds=30,
                                      stop_join_seconds=1, retry_base_seconds=3, max_attempts_per_day=3,
                                      clock=lambda: now)
        supervisor.run_now("daily")
        self.assertEqual(supervisor._retry_due, now.replace(second=3))
        supervisor.run_now("retry")
        self.assertEqual(supervisor._retry_due, now.replace(second=6))
        supervisor.run_now("retry")
        self.assertIsNone(supervisor._retry_due)

    def test_structure_change_is_not_scheduled_for_retry(self) -> None:
        from datetime import datetime

        now = datetime.fromisoformat("2026-12-24T02:00:00+04:00")
        run = RefreshRun(now.isoformat(), now.isoformat(), "daily", "sales", "failed", "MSG-REF-04", (), (),
                         "structure_changed", False, ("main.sales.amount",))
        supervisor = UpdateSupervisor(lambda _trigger, _cancelled: run, daily_time="02:00", poll_seconds=30,
                                      stop_join_seconds=1, retry_base_seconds=3, max_attempts_per_day=3,
                                      clock=lambda: now)
        supervisor.run_now("daily")
        self.assertIsNone(supervisor._retry_due)
        self.assertFalse(supervisor.run_now("daily"))


if __name__ == "__main__":
    unittest.main()
