"""Background daily updates for the single-PC application, using the existing G5 coordinator."""

from __future__ import annotations

import json
import logging
import threading
from datetime import date, datetime, timedelta
from typing import Any, Callable, Mapping

from autorag.engine import discovery
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_refresh as kr
from autorag.engine import source_review as sr
from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigService
from autorag.engine.knowledge_store import KnowledgeStore
from autorag.engine.refresh_scheduler import RefreshRun, RefreshScheduler, next_daily_due

_LOG = logging.getLogger(__name__)
_MSG_REF_04 = "MSG-REF-04"


def default_daily_time(config_service: ConfigService) -> str:
    return str(config_service.setting_default("refresh.daily_time"))


def retry_wait_seconds(attempt: int, base_seconds: int, max_attempts: int | None = None) -> int | None:
    """Wait after the `attempt`-th failed try of a day; None: no further try (`update.retry_max_tries_per_day`)."""
    if max_attempts is None:
        max_attempts = int(ConfigService().engine_setting("update", "retry_max_tries_per_day"))
    if attempt < 1 or attempt >= max_attempts:
        return None
    return base_seconds * (2 ** (attempt - 1))


def startup_update_due(last_success: datetime | None, now: datetime, daily_time: str,
                       local_timezone: Any = None) -> bool:
    if last_success is None:
        return True
    return now >= next_daily_due(last_success, daily_time, local_timezone)


def classify_update_failure(kind: str, error_id: str | None = None) -> str:
    reasons = {
        "database_unreachable": "UI-ADMIN-UPDATE-REASON-DATABASE",
        "credentials": "UI-ADMIN-UPDATE-REASON-CREDENTIALS",
        "certificate": "UI-ADMIN-UPDATE-REASON-CERTIFICATE",
        "structure_changed": "UI-ADMIN-UPDATE-REASON-STRUCTURE",
        "disk_full": "UI-ADMIN-UPDATE-REASON-DISK",
        "stopped": "UI-ADMIN-UPDATE-REASON-STOPPED",
    }
    if kind in reasons:
        return reasons[kind]
    return "UI-ADMIN-UPDATE-REASON-UNKNOWN"


def classify_update_action(kind: str) -> str:
    actions = {
        "database_unreachable": "UI-ADMIN-UPDATE-ACTION-DATABASE",
        "credentials": "UI-ADMIN-UPDATE-ACTION-CREDENTIALS",
        "certificate": "UI-ADMIN-UPDATE-ACTION-CERTIFICATE",
        "structure_changed": "UI-ADMIN-UPDATE-ACTION-STRUCTURE",
        "disk_full": "UI-ADMIN-UPDATE-ACTION-DISK",
        "stopped": "UI-ADMIN-UPDATE-ACTION-STOPPED",
    }
    return actions.get(kind, "UI-ADMIN-UPDATE-ACTION-UNKNOWN")


class UpdateSupervisor:
    """Runs startup, daily, and requested work in one daemon worker without blocking app shutdown."""

    def __init__(self, run: Callable[[str, Callable[[], bool]], Any], *, daily_time: str,
                 poll_seconds: float, stop_join_seconds: float, retry_base_seconds: int,
                 max_attempts_per_day: int, clock: Callable[[], datetime] | None = None,
                 failure_handler: Callable[[str, BaseException], Any] | None = None) -> None:
        self._run = run
        self._failure_handler = failure_handler
        self.daily_time = daily_time
        self.poll_seconds = float(poll_seconds)
        self.stop_join_seconds = float(stop_join_seconds)
        self.retry_base_seconds = int(retry_base_seconds)
        self.max_attempts_per_day = int(max_attempts_per_day)
        self._clock = clock or (lambda: datetime.now().astimezone())
        self._stopping = threading.Event()
        self._wakeup = threading.Event()
        self._run_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._thread_guard = threading.Lock()
        self._enabled = True
        self._startup_due = False
        self._attempt_day: date | None = None
        self._attempts_today = 0
        self._retry_due: datetime | None = None
        self._running_since: datetime | None = None
        self._auto_blocked = False
        self._daily_covered: tuple[date, str] | None = None
        self._cancel_current = threading.Event()

    def _execute_claimed(self, trigger: str) -> bool:
        self._running_since = self._clock()
        try:
            report = self._run(trigger, lambda: self._stopping.is_set() or self._cancel_current.is_set())
            succeeded = getattr(report, "result", None) == "ok" if hasattr(report, "result") else report is not False
            self._record_result(report, succeeded)
            return bool(succeeded)
        except Exception as exc:
            _LOG.warning("update_run_failed error_type=%s", type(exc).__name__)
            if self._failure_handler is not None:
                try:
                    report = self._failure_handler(trigger, exc)
                    self._record_result(report, False)
                except Exception as record_exc:
                    _LOG.error("update_failure_record_failed error_type=%s", type(record_exc).__name__)
            return False
        finally:
            self._running_since = None
            self._run_lock.release()

    @property
    def running_since(self) -> datetime | None:
        return self._running_since

    def cancel_current(self) -> None:
        self._cancel_current.set()

    def current_cancelled(self) -> bool:
        return self._cancel_current.is_set()

    def clear_cancel(self) -> None:
        self._cancel_current.clear()

    def clear_structure_block(self) -> None:
        self._auto_blocked = False
        self._attempts_today = 0
        self._retry_due = None

    def _record_result(self, report: Any, succeeded: bool) -> None:
        now = self._clock()
        if succeeded:
            self._attempt_day, self._attempts_today, self._retry_due = now.date(), 0, None
            self._auto_blocked = False
            return
        if self._attempt_day != now.date():
            self._attempt_day, self._attempts_today = now.date(), 0
        self._attempts_today += 1
        retryable = bool(getattr(report, "retryable", False))
        if getattr(report, "failure_kind", "") == "structure_changed":
            self._auto_blocked = True
        delay = retry_wait_seconds(self._attempts_today, self.retry_base_seconds, self.max_attempts_per_day)
        if retryable and delay is not None and not self._auto_blocked:
            self._retry_due = now + timedelta(seconds=delay)
        else:
            self._retry_due = None

    def run_now(self, trigger: str) -> bool:
        now = self._clock()
        if self._attempt_day != now.date():
            self._attempt_day, self._attempts_today = now.date(), 0
            self._auto_blocked = False
            self._retry_due = None
        if trigger in ("start", "daily", "retry") and (self._auto_blocked or self._attempts_today >= self.max_attempts_per_day):
            return False
        if self._stopping.is_set() or not self._run_lock.acquire(blocking=False):
            return False
        return self._execute_claimed(trigger)

    def request_update(self, trigger: str) -> bool:
        if self._stopping.is_set() or not self._run_lock.acquire(blocking=False):
            return False
        worker = threading.Thread(target=self._execute_claimed, args=(trigger,), daemon=True)
        worker.start()
        return True

    def run_startup(self, now: datetime | None = None) -> bool:
        if now is not None:
            self._clock = lambda: now
        return self.run_now("start")

    def run_daily_if_due(self, now: datetime, due: datetime) -> bool:
        covered = (due.date(), self.daily_time)
        if now < due or covered == self._daily_covered:  # a clock set back by hand reaches the same time a second time
            return False
        self._daily_covered = covered
        return self.run_now("daily")

    def start(self, *, startup_due: bool = True) -> None:
        with self._thread_guard:
            if self._thread is not None and self._thread.is_alive():
                self._startup_due = self._startup_due or startup_due
                self._wakeup.set()
                return
            self._startup_due = startup_due
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()

    def set_enabled(self, enabled: bool, *, startup_due: bool = False) -> None:
        self._enabled = enabled
        if enabled:
            self._startup_due = self._startup_due or startup_due
            self.start(startup_due=startup_due)
        self._wakeup.set()

    def restore_history(self, runs: tuple[RefreshRun, ...], source_id: str, now: datetime) -> None:
        recent = [run for run in runs if run.source_id == source_id]
        for run in recent:  # today's daily time already served before a restart
            ended = datetime.fromisoformat(run.ended_at).astimezone()
            if run.trigger == "daily" and ended.date() == now.date() and ended.strftime("%H:%M") >= self.daily_time:
                self._daily_covered = (now.date(), self.daily_time)
        if not recent or recent[0].result != "failed":
            self._attempt_day, self._attempts_today, self._retry_due, self._auto_blocked = now.date(), 0, None, False
            return
        self._auto_blocked = (recent[0].failure_kind == "structure_changed" and
                              datetime.fromisoformat(recent[0].ended_at).astimezone().date() == now.date())
        failures = []
        for run in recent:
            if run.result == "ok":
                break
            ended = datetime.fromisoformat(run.ended_at).astimezone()
            if ended.date() == now.date():
                failures.append(run)
        self._attempt_day, self._attempts_today = now.date(), len(failures)
        latest = recent[0]
        if latest.retryable and self._attempts_today < self.max_attempts_per_day and not self._auto_blocked:
            delay = retry_wait_seconds(max(1, self._attempts_today), self.retry_base_seconds, self.max_attempts_per_day)
            self._retry_due = now + timedelta(seconds=delay or self.retry_base_seconds)
        else:
            self._retry_due = None

    def _loop(self) -> None:
        while not self._stopping.is_set():
            if self._enabled and self._startup_due:
                self._startup_due = False
                self.run_now("start")
            now = self._clock()
            due = next_daily_due(now, self.daily_time)
            retry_due = self._retry_due if self._retry_due is not None and self._retry_due.date() == now.date() else None
            wake_at = min(due, retry_due) if retry_due is not None else due
            delay = max(0.0, min((wake_at - now).total_seconds(), self.poll_seconds))
            self._wakeup.wait(delay)
            self._wakeup.clear()
            if self._stopping.is_set():
                return
            now = self._clock()
            if not self._enabled:
                continue
            if self._retry_due is not None and self._retry_due.date() == now.date() and now >= self._retry_due:
                retry_due = self._retry_due
                if self.run_now("retry"):
                    continue
                if self._retry_due == retry_due:
                    self._wakeup.wait(self.poll_seconds)
                    self._wakeup.clear()
            if now >= due:
                self.run_daily_if_due(now, due)

    def set_daily_time(self, daily_time: str) -> None:
        self.daily_time = daily_time
        self._wakeup.set()

    def stop(self) -> None:
        self._stopping.set()
        worker = self._thread
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=self.stop_join_seconds)


class AppUpdateService:
    """The app-owned scheduler facade shared by the update page and the background worker."""

    def __init__(self, *, store: KnowledgeStore, scheduler: RefreshScheduler, source: kb.KnowledgeSource | None,
                 runner: Callable[[str], Any] | None, config_service: ConfigService, audit: AuditStore,
                 pack: Mapping[str, Any] | None) -> None:
        self.store, self.scheduler, self.source = store, scheduler, source
        self.runner, self.config_service, self.audit, self.pack = runner, config_service, audit, pack
        self._pending: tuple[Any, Any] | None = None
        self._pending_guard = threading.Lock()
        daily_time = str(config_service.load().get("refresh.daily_time"))
        config = config_service.load()
        self.supervisor = UpdateSupervisor(self._run, daily_time=daily_time,
                                           poll_seconds=float(config_service.engine_setting("update", "poll_wait_seconds")),
                                           stop_join_seconds=float(config_service.engine_setting("update", "stop_join_seconds")),
                                           retry_base_seconds=int(timedelta(minutes=int(config_service.engine_setting(
                                               "update", "retry_base_wait_minutes"))).total_seconds()),
                                           max_attempts_per_day=int(config_service.engine_setting("update", "retry_max_tries_per_day")),
                                           failure_handler=self._record_unhandled_failure)

    def _pack_now(self) -> Any:
        """The pack of the database in use now (None = none)."""
        from autorag.engine import app_sources

        return app_sources.assigned_pack(self.config_service.load(), self.config_service, self.pack) or None

    def _offer_new_columns(self, source_id: str) -> None:
        """The data is already updated; a failure here only means the new columns are offered at the next update (they stay
        unusable meanwhile)."""
        try:
            with kr.source_operation_lock(self.store):
                kb.offer_new_columns(self.store, source_id, self._pack_now(), self.config_service)
        except Exception as exc:  # noqa: BLE001
            _LOG.error("new_columns_not_listed err=%s", type(exc).__name__)

    def _new_column_count(self, generation: int | None) -> int:
        if generation is None or self.source is None:
            return 0
        sid = self.source.source_id
        try:
            review = sr.read_reviews(self.store, generation).get(sid)
            if not review:
                return 0
            with self.store.reader_for(generation) as reader:
                accepted = sr.accepted(reader.read_items(), sid)
            return sr.pending_new(review, accepted, kb.read_hidden_names(self.store, generation))
        except (OSError, ValueError, KeyError) as exc:
            _LOG.error("new_columns_not_counted err=%s", type(exc).__name__)
            return 0

    def _record_unhandled_failure(self, trigger: str, exc: BaseException) -> RefreshRun | bool:
        source = self.source
        if source is None:
            return False
        return self.scheduler.record_failure(source.source_id, trigger=trigger,
                                             daily_time=self.supervisor.daily_time, exc=exc)

    def _run(self, trigger: str, cancelled: Callable[[], bool]) -> RefreshRun:
        daily_time, source = self.supervisor.daily_time, None
        try:
            daily_time = str(self.config_service.load().get("refresh.daily_time"))
            with self.store.coordination_lock():
                self._apply_pending()
                source, runner = self.source, self.runner
                if source is None or runner is None:
                    return False
                with source.network():
                    run = self.scheduler.run_refresh(source.source_id, runner, trigger=trigger, daily_time=daily_time,
                                                     cancelled=cancelled, after_publish=self._offer_new_columns)
                return run
        except Exception as exc:
            source = source or self.source
            if source is None:
                return False
            return self.scheduler.record_failure(source.source_id, trigger=trigger, daily_time=daily_time, exc=exc)

    def start(self) -> None:
        if self.source is not None:
            now = datetime.now().astimezone()
            self._restore_history(self.source.source_id, now)
            self.supervisor.start(startup_due=self._startup_due(now, self.source.source_id))

    def _restore_history(self, source_id: str, now: datetime) -> None:
        """Attempts and blocks of the stored runs; a "structure changed" failure older than the last Build no longer counts."""
        runs = self.scheduler.list_runs()
        latest_failure = next((run for run in runs if run.source_id == source_id and run.result == "failed"), None)
        active_read = self._active_read_time(source_id)
        if (latest_failure is not None and latest_failure.failure_kind == "structure_changed" and
                active_read is not None and active_read >= datetime.fromisoformat(latest_failure.ended_at).astimezone()):
            self.supervisor.clear_structure_block()
            runs = tuple(run for run in runs if run.result != "failed" or
                         datetime.fromisoformat(run.ended_at).astimezone() > active_read)
        self.supervisor.restore_history(runs, source_id, now)

    def stop(self) -> None:
        self.supervisor.stop()

    def request_update(self) -> bool:
        if self.source is None:
            return False
        return self.supervisor.request_update("by_hand")

    def set_daily_time(self, daily_time: str) -> bool:
        try:
            self.config_service.save({"refresh": {"daily_time": daily_time}})
        except Exception:
            return False
        self.supervisor.set_daily_time(daily_time)
        return True

    def reset_daily_time(self) -> bool:
        return self.set_daily_time(default_daily_time(self.config_service))

    def set_source(self, source: kb.KnowledgeSource | None) -> None:
        """The last call wins. Source and runner change at once, so a thread still waiting for the shared lock can only start
        the newest source, or nothing after a removal; the running update is cancelled and never waited for."""
        coordinator, runner = None, None
        if source is not None:
            pack = self._pack_now()
            coordinator = kb.production_coordinator(self.store, self.config_service, source=source, pack=pack)
            runner = build_source_runner(source, self.store, self.config_service, self.audit, pack, coordinator)
        with self._pending_guard:
            self.source, self.runner, self._pending = source, runner, (source, coordinator)
            self.supervisor.cancel_current()
        threading.Thread(target=self._apply_under_lock, daemon=True).start()

    def _apply_under_lock(self) -> None:
        with self.store.coordination_lock():
            self._apply_pending()

    def _apply_pending(self) -> None:
        """What may change only while no update publishes (the caller holds the shared lock)."""
        with self._pending_guard:
            pending, self._pending = self._pending, None
            if pending is None:
                return
            self.supervisor.clear_cancel()
        source, coordinator = pending
        if source is None:
            self.supervisor.set_enabled(False)
            self.supervisor.clear_structure_block()
            return
        self.scheduler.coordinator = coordinator
        now = datetime.now().astimezone()
        self._restore_history(source.source_id, now)
        self.supervisor.set_enabled(True, startup_due=self._startup_due(now, source.source_id))

    def _active_read_time(self, source_id: str) -> datetime | None:
        generation = self.store.active_generation()
        if generation is None:
            return None
        try:
            with self.store.reader_for(generation) as reader:
                raw = reader.read_file(kb.READ_TIMES_FILE)
            value = json.loads(raw.decode("utf-8")).get(source_id)
            return datetime.fromisoformat(value).astimezone() if value else None
        except (OSError, ValueError, AttributeError, TypeError):
            return None

    def _startup_due(self, now: datetime, source_id: str, active_read_at: datetime | None = None) -> bool:
        daily_time = str(self.config_service.load().get("refresh.daily_time"))
        latest_success = next((run for run in self.scheduler.list_runs()
                               if run.source_id == source_id and run.result == "ok"), None)
        last_success = datetime.fromisoformat(latest_success.ended_at) if latest_success is not None else None
        active_read = active_read_at or self._active_read_time(source_id)
        if active_read is not None and (last_success is None or active_read > last_success):
            last_success = active_read
        latest_run = next((run for run in self.scheduler.list_runs() if run.source_id == source_id), None)
        if latest_run is not None and latest_run.result == "failed" and latest_run.ended_at[:10] == now.date().isoformat():
            return False
        return startup_update_due(last_success, now, daily_time)

    def snapshot(self) -> dict[str, Any]:
        daily_time = str(self.config_service.load().get("refresh.daily_time"))
        now = datetime.now().astimezone()
        generation = self.store.active_generation()
        active_data: dict[str, Any] = {"generation": generation, "read_at": None, "tables": ()}
        if generation is not None and self.source is not None:
            structure = kb.read_structure(self.store, generation, self.source.source_id)
            active_data["tables"] = tuple(sorted("{}.{}".format(t.schema_name, t.name) for t in structure.tables)) if structure else ()
            try:
                with self.store.reader_for(generation) as reader:
                    raw = reader.read_file(kb.READ_TIMES_FILE)
                active_data["read_at"] = json.loads(raw.decode("utf-8")).get(self.source.source_id)
            except (OSError, ValueError, AttributeError):
                active_data["read_at"] = None
        runs = self.scheduler.list_runs()
        running_since = self.supervisor.running_since  # read after the runs: a run listed here and still busy is not finished
        if running_since is not None:
            runs = tuple(run for run in runs if datetime.fromisoformat(run.started_at) < running_since)
        failure = runs[0] if runs and runs[0].result == "failed" else None
        if failure is not None and self.source is not None:
            active_read = self._active_read_time(self.source.source_id)
            if active_read is not None and active_read >= datetime.fromisoformat(failure.ended_at).astimezone():
                failure = None
        return {"daily_time": daily_time, "next_run": next_daily_due(now, daily_time).isoformat(),
                "runs": runs, "failed": failure, "active_data": active_data,
                "daily_time_default": default_daily_time(self.config_service),
                "new_columns": self._new_column_count(generation),
                "running_since": running_since.isoformat() if running_since is not None else None}


def build_source_runner(source: kb.KnowledgeSource, store: KnowledgeStore, config_service: ConfigService,
                        audit: AuditStore, pack: Mapping[str, Any] | None,
                        coordinator: kr.RefreshCoordinator) -> Callable[[str], Any]:
    """Use the same scan, join proposal, import, and structure capture sequence as knowledge_build."""
    def capture(source_id: str):
        cfg = config_service.load()
        if source_id != source.source_id:
            raise ValueError(_MSG_REF_04)
        snapshot, _evidence, imported = kb.scan_and_import(source, config_service, cfg, audit)
        return coordinator.build_structure_capture(source.source_id, snapshot, imported.items,
                                                   str(snapshot.content_sha256 or discovery.snapshot_content_sha256(snapshot)))
    return capture


def create_update_service(*, store: KnowledgeStore, source: kb.KnowledgeSource | None, pack: Mapping[str, Any] | None,
                          config_service: ConfigService, audit: AuditStore) -> AppUpdateService:
    coordinator = kb.production_coordinator(store, config_service, source=source, pack=pack)
    scheduler = RefreshScheduler(store, coordinator, config_service=config_service,
                                 history_limit=int(config_service.engine_setting("update", "history_limit")))
    runner = build_source_runner(source, store, config_service, audit, pack, coordinator) if source is not None else None
    return AppUpdateService(store=store, scheduler=scheduler, source=source, runner=runner,
                            config_service=config_service, audit=audit, pack=pack)
