"""Windows task registration adapter and existing app-start catch-up policy."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from autorag.engine.refresh_scheduler import RefreshScheduler, Schedule, next_due


@dataclass(frozen=True)
class ScheduleRegistration:
    available: bool
    catch_up_on_start: bool
    reason: str


def register_daily_task(task_name: str, executable: str, daily_time: str,
                        runner: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> ScheduleRegistration:
    """Register an interactive-user task; failure leaves the app-start catch-up path authoritative."""
    command = ["schtasks", "/Create", "/TN", task_name, "/SC", "DAILY", "/ST", daily_time,
               "/TR", executable, "/F", "/RL", "LIMITED", "/IT"]
    try:
        result = runner(command, capture_output=True, check=False, text=True)
    except OSError:
        return ScheduleRegistration(False, True, "task_registration_unavailable")
    return ScheduleRegistration(result.returncode == 0, True,
                                "registered" if result.returncode == 0 else "task_registration_unavailable")


def register_configured_task(task_name: str, executable: str, config_service: object,
                             runner: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> ScheduleRegistration:
    """Use the existing refresh settings as the Windows task clock source."""
    schedule = Schedule.from_config(config_service.load())
    return register_daily_task(task_name, executable, schedule.daily_time, runner)


def catch_up_due(last_success: datetime | None, now: datetime, schedule: Schedule) -> bool:
    """Coalesce missed schedule points into one startup refresh, using the app's existing due-time semantics."""
    return last_success is None or now >= next_due(last_success, schedule, now.tzinfo)


def run_startup_catch_up(scheduler: RefreshScheduler, runner: Callable[[str], object], now: datetime) -> object:
    """Delegate catch-up and durable leasing to the existing scheduler implementation."""
    return scheduler.on_startup_or_wake(runner, now=now)
