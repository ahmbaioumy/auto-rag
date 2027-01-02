"""Background daily updates for the single-PC application, using the existing G5 coordinator."""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any, Callable, Mapping

from autorag.engine import column_model
from autorag.engine import layer_changes as lc
from autorag.engine import answer_model as am
from autorag.engine.app_sources import MSG_SERVER_LOCKED
from autorag.engine import discovery
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_refresh as kr
from autorag.engine import source_review as sr
from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigService
from autorag.engine.knowledge_store import KnowledgeStore, StoreRefusedError
from autorag.engine.refresh_scheduler import (SCHEDULE_DAILY, RefreshRun, RefreshScheduler, Schedule, next_daily_due, next_due,
                                              previous_due)

_LOG = logging.getLogger(__name__)
_MSG_REF_04 = "MSG-REF-04"
_SEEN_FILE = "update_changes_seen.json"  # in the store folder: the notices the admin has opened
SCHEDULE_KEYS = ("schedule_kind", "daily_time", "every_hours", "window_from", "window_to", "weekdays")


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
                       local_timezone: Any = None, schedule: Schedule | None = None) -> bool:
    """Whether a planned run was missed since the last good read; however many were missed, it is made up once."""
    if last_success is None:
        return True
    return now >= next_due(last_success, schedule or Schedule(SCHEDULE_DAILY, daily_time), local_timezone)


def classify_update_failure(kind: str, error_id: str | None = None) -> str:
    if error_id == MSG_SERVER_LOCKED:  # SQL Server switched off by the admin
        return "UI-SOURCE-SQL-LOCKED"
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


def classify_update_action(kind: str, error_id: str | None = None) -> str:
    if error_id == MSG_SERVER_LOCKED:
        return "UI-SOURCE-SQL-SWITCH-LINK"
    actions = {
        "database_unreachable": "UI-ADMIN-UPDATE-ACTION-DATABASE",
        "credentials": "UI-ADMIN-UPDATE-ACTION-CREDENTIALS",
        "certificate": "UI-ADMIN-UPDATE-ACTION-CERTIFICATE",
        "structure_changed": "UI-ADMIN-UPDATE-ACTION-STRUCTURE",
        "disk_full": "UI-ADMIN-UPDATE-ACTION-DISK",
        "stopped": "UI-ADMIN-UPDATE-ACTION-STOPPED",
    }
    return actions.get(kind, "UI-ADMIN-UPDATE-ACTION-UNKNOWN")


@dataclass(frozen=True)
class LostDecision:
    """Something the admin confirmed that no longer fits the data. The record stays stored (it applies again when the column or
    link comes back); it is not used meanwhile."""

    place: str  # "table.column", or "table > table" of a link
    why: str  # "gone" | "changed" (another kind of column now)


def _link_names(store: KnowledgeStore, source_id: str, subject: str, pack: Mapping[str, Any] | None,
                config_service: ConfigService) -> str:
    """The two tables of a link that is gone now, from the newest earlier version that still had it; "" = none has."""
    for generation in sorted(store.generation_ids(), reverse=True):
        try:
            build = gm.current_build(store, source_id, config_service=config_service, pack=pack, generation=generation)
            state = next((s for s in (build.link_states if build is not None else ()) if s.subject == subject), None)
        except Exception as exc:  # noqa: BLE001 - an old version that can not be read names nothing
            _LOG.warning("link_name_not_read err=%s", type(exc).__name__)
            continue
        if state is not None:
            return "{} > {}".format(state.child, state.parent)
    return ""


def lost_decisions(store: KnowledgeStore, source_id: str, pack: Mapping[str, Any] | None,
                   config_service: ConfigService) -> tuple[LostDecision, ...]:
    """Every confirmed figure, kept-hidden column and link of the active generation's records that does not fit its data."""
    generation = store.active_generation()
    snapshot = kb.read_structure(store, generation, source_id) if generation is not None else None
    if snapshot is None:
        return ()
    with store.reader_for(generation) as reader:
        decisions = kb.confirmations_from_items(reader.read_items())
    kinds = {"{}.{}".format(am.physical_name(snapshot.dialect, t.schema_name, t.name), c.name): gm.base_type(c.type_name)
             for t in snapshot.tables for c in t.columns}
    lost = []
    links = [c for c in decisions if c.kind == am.Q_LINK and c.choice == am.ACCEPT]
    for decision in decisions:
        if decision.kind != gm.Q_MEASURE or decision.choice == gm.WITHDRAWN:
            continue
        if decision.subject not in kinds:
            lost.append(LostDecision(decision.subject, "gone"))
        elif decision.column_kind and decision.column_kind != kinds[decision.subject]:
            lost.append(LostDecision(decision.subject, "changed"))
    if links:
        build = gm.current_build(store, source_id, config_service=config_service, pack=pack)
        present = {s.subject for s in build.link_states}
        for decision in links:
            if decision.subject not in present:
                lost.append(LostDecision(_link_names(store, source_id, decision.subject, pack, config_service)
                                         or decision.subject, "gone"))
    return tuple(sorted(set(lost), key=lambda item: (item.place, item.why)))


class UpdateSupervisor:
    """Runs startup, daily, and requested work in one daemon worker without blocking app shutdown."""

    def __init__(self, run: Callable[[str, Callable[[], bool]], Any], *, daily_time: str,
                 poll_seconds: float, stop_join_seconds: float, retry_base_seconds: int,
                 max_attempts_per_day: int, clock: Callable[[], datetime] | None = None,
                 failure_handler: Callable[[str, BaseException], Any] | None = None,
                 schedule: Schedule | None = None) -> None:
        self._run = run
        self._failure_handler = failure_handler
        self.schedule = schedule or Schedule(SCHEDULE_DAILY, daily_time)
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
        self._attempt_slot: datetime | None = None  # the planned run the attempts below belong to
        self._attempts_today = 0
        self._retry_due: datetime | None = None
        self._running_since: datetime | None = None
        self._auto_blocked = False
        self._daily_covered: datetime | None = None  # the planned time already run (wall clock)
        self._seen_up_to: datetime | None = None  # the latest planned run the loop has seen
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

    @property
    def daily_time(self) -> str:
        return self.schedule.daily_time

    def _slot(self, now: datetime) -> datetime:
        return previous_due(now, self.schedule)

    def _new_slot(self, slot: datetime) -> None:
        """A new planned run: its tries are counted from none."""
        if self._attempt_slot != slot:
            self._attempt_slot, self._attempts_today = slot, 0
            self._auto_blocked = False
            self._retry_due = None

    def _record_result(self, report: Any, succeeded: bool) -> None:
        now = self._clock()
        if succeeded:
            self._attempt_slot, self._attempts_today, self._retry_due = self._slot(now), 0, None
            self._auto_blocked = False
            return
        self._new_slot(self._slot(now))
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
        self._new_slot(self._slot(self._clock()))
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

    def request_within_limits(self, trigger: str) -> bool:
        """`request_update` for a run nobody ordered by hand: never past the wait after a failed try or the daily limit of
        tries. True = a run is going on or was started."""
        if self._run_lock.locked():
            return True
        now = self._clock()
        self._new_slot(self._slot(now))
        if self._auto_blocked or self._attempts_today >= self.max_attempts_per_day:
            return False
        if self._attempts_today and (self._retry_due is None or now < self._retry_due):
            return False
        return self.request_update(trigger) or self._run_lock.locked()

    def run_startup(self, now: datetime | None = None) -> bool:
        if now is not None:
            self._clock = lambda: now
        return self.run_now("start")

    def run_daily_if_due(self, now: datetime, due: datetime) -> bool:
        covered = due.replace(tzinfo=None)
        if now < due:
            return False
        if covered == self._daily_covered:  # a clock set back by hand reaches the same time a second time
            self._seen_up_to = due
            return False
        if self._run_lock.locked():  # nothing starts while one runs; the planned run stays due and is made up after it
            return False
        self._daily_covered, self._seen_up_to = covered, due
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
        slot = self._slot(now)
        for run in recent:  # the latest planned run already served before a restart
            if run.trigger == "daily" and datetime.fromisoformat(run.ended_at).astimezone() >= slot:
                self._daily_covered = slot.replace(tzinfo=None)
        if not recent or recent[0].result != "failed":
            self._attempt_slot, self._attempts_today, self._retry_due, self._auto_blocked = slot, 0, None, False
            return
        failures = []
        for run in recent:
            if run.result == "ok":
                break
            if datetime.fromisoformat(run.ended_at).astimezone() >= slot:
                failures.append(run)
        latest = recent[0]
        self._attempt_slot, self._attempts_today = slot, len(failures)
        self._auto_blocked = latest.failure_kind == "structure_changed" and bool(failures)
        if latest.retryable and failures and self._attempts_today < self.max_attempts_per_day and not self._auto_blocked:
            delay = retry_wait_seconds(self._attempts_today, self.retry_base_seconds, self.max_attempts_per_day)
            self._retry_due = now + timedelta(seconds=delay or self.retry_base_seconds)
        else:
            self._retry_due = None

    def next_run(self, now: datetime) -> datetime:
        return next_due(now, self.schedule)

    def _loop(self) -> None:
        self._seen_up_to = self._slot(self._clock())
        while not self._stopping.is_set():
            if self._enabled and self._startup_due:
                self._startup_due = False
                self.run_now("start")
            now = self._clock()
            due = self.next_run(now)
            wake_at = min(due, self._retry_due) if self._retry_due is not None else due
            delay = max(0.0, min((wake_at - now).total_seconds(), self.poll_seconds))
            self._wakeup.wait(delay)
            self._wakeup.clear()
            if self._stopping.is_set():
                return
            now = self._clock()
            if not self._enabled:
                continue
            latest = self._slot(now)
            if latest > self._seen_up_to:  # however many planned runs passed (sleep, a long update): one run
                if self.run_daily_if_due(now, latest):
                    continue
                if latest == self._seen_up_to:  # started and failed: its own pause decides when it is tried again
                    continue
                self._wakeup.wait(self.poll_seconds)
                self._wakeup.clear()
                continue
            if self._retry_due is not None and now >= self._retry_due:
                retry_due = self._retry_due
                if self.run_now("retry"):
                    continue
                if self._retry_due == retry_due:
                    self._wakeup.wait(self.poll_seconds)
                    self._wakeup.clear()

    def set_daily_time(self, daily_time: str) -> None:
        self.set_schedule(replace(self.schedule, daily_time=daily_time))

    def set_schedule(self, schedule: Schedule) -> None:
        """A changed schedule plans from now on; it never starts a run for a time that lies behind."""
        self.schedule = schedule
        self._seen_up_to = previous_due(self._clock(), schedule)
        self._wakeup.set()

    def stop(self) -> None:
        self._stopping.set()
        worker = self._thread
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=self.stop_join_seconds)


class AppUpdateService:
    """The app-owned scheduler facade shared by the update page and the background worker."""

    also: Any = None  # the PDF files' updater: "Update now" and a changed schedule reach it too

    def __init__(self, *, store: KnowledgeStore, scheduler: RefreshScheduler, source: kb.KnowledgeSource | None,
                 runner: Callable[[str], Any] | None, config_service: ConfigService, audit: AuditStore,
                 pack: Mapping[str, Any] | None) -> None:
        self.store, self.scheduler, self.source = store, scheduler, source
        self.runner, self.config_service, self.audit, self.pack = runner, config_service, audit, pack
        self._pending: tuple[Any, Any] | None = None
        self._pending_guard = threading.Lock()
        self._lost: tuple[int, tuple[LostDecision, ...]] | None = None  # (generation, found): looked up once per version
        schedule = Schedule.from_config(config_service.load())
        self.supervisor = UpdateSupervisor(self._run, daily_time=schedule.daily_time, schedule=schedule,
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

    def summary(self, generation: int | None) -> dict[str, int]:
        """What the last update found changed: {"tables", "new", "waiting"}; {} = no update yet."""
        if generation is None:
            return {}
        try:
            if not (self.store.gen_dir(generation) / lc.SUMMARY_FILE).exists():
                return {}
            with self.store.reader_for(generation) as reader:
                return {k: int(v) for k, v in json.loads(reader.read_file(lc.SUMMARY_FILE).decode("utf-8")).items()}
        except (OSError, ValueError, AttributeError) as exc:
            _LOG.error("update_summary_not_read err=%s", type(exc).__name__)
            return {}

    def lost(self, generation: int | None) -> tuple[LostDecision, ...]:
        """`lost_decisions` of the version in use, hidden names never named."""
        if generation is None or self.source is None:
            return ()
        if self._lost is None or self._lost[0] != generation:
            try:
                found = lost_decisions(self.store, self.source.source_id, self._pack_now(), self.config_service)
                hidden = kb.read_hidden_names(self.store, generation)
                found = tuple(item for item in found
                              if not any(sr.redacted(part, hidden) for part in item.place.replace(" > ", ".").split(".")))
            except Exception as exc:  # noqa: BLE001 - the page must open; the next look tries again
                _LOG.error("lost_decisions_not_listed err=%s", type(exc).__name__)
                return ()
            self._lost = (generation, found)
        return self._lost[1]

    def changes(self) -> tuple[LostDecision, ...]:
        """What the admin still has to look at: the confirmed choices that no longer fit and were not seen yet."""
        found = self.lost(self.store.active_generation())
        try:
            seen = json.loads((self.store.root / _SEEN_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            seen = []
        return tuple(item for item in found if [item.place, item.why] not in seen)

    def changes_seen(self) -> None:
        """The admin pressed the button. Only the notice goes; the confirmations stay as they are."""
        found = self.lost(self.store.active_generation())
        (self.store.root / _SEEN_FILE).write_text(json.dumps([[item.place, item.why] for item in found]), encoding="utf-8")

    def _record_unhandled_failure(self, trigger: str, exc: BaseException) -> RefreshRun | bool:
        source = self.source
        if source is None:
            return False
        return self.scheduler.record_failure(source.source_id, trigger=trigger, schedule=self.supervisor.schedule,
                                             daily_time=self.supervisor.daily_time, exc=exc)

    layer: Any = None  # refresh_wire.LayerUpdates: the daily update of a published layer
    before_run: Any = None  # called at the start of every update

    def layer_id(self) -> str:
        """The id of the published layer the daily update works on; "" while there is none."""
        return self.layer.source_id() if self.layer is not None else ""

    def _run_layer(self, ident: str, trigger: str, cancelled: Callable[[], bool]) -> RefreshRun:
        started = datetime.now().astimezone()
        made = self.layer.run(cancelled)
        failed = made.result in ("failed", "stopped")
        return self.scheduler.record_run(
            started_at=started.isoformat(), ended_at=datetime.now().astimezone().isoformat(), trigger=trigger,
            source_id=ident, result="failed" if failed else "ok", message_id="MSG-REF-04" if failed else None,
            tables_read=tuple(dict.fromkeys(made.tables_read)), tables_changed=tuple(dict.fromkeys(made.tables_changed)),
            failure_kind="stopped" if made.result == "stopped" else
            {"UI-UPDATE-SOURCE-FAILED": "database_unreachable", "UI-UPDATE-DISK": "disk_full"}.get(made.key, "unknown")
            if failed else ("waiting_for_answer" if made.result in ("question", "waiting") else ""),
            retryable=made.key == "UI-UPDATE-SOURCE-FAILED")

    def _publish_waiting(self) -> None:
        """The admin's waiting decisions are published with the daily reading. The reading runs either way; a refusal is
        logged, and the data page says so (`knowledge_build.draft_refused`)."""
        if self.before_run is None:
            return
        try:
            said = self.before_run()
        except Exception as exc:  # noqa: BLE001 - they stay waiting
            _LOG.error("draft_not_published err=%s", type(exc).__name__)
            return
        if said not in (None, "saved"):
            _LOG.error("draft_not_published id=%s", said)

    def _run(self, trigger: str, cancelled: Callable[[], bool]) -> RefreshRun:
        schedule, source = self.supervisor.schedule, None
        daily_time = schedule.daily_time
        self._publish_waiting()
        ident = self.layer_id()
        if ident:
            return self._run_layer(ident, trigger, cancelled)
        if self.store.active_generation() is None and not kb.local_storage_consent_recorded(self.store):
            return False
        try:
            with self.store.coordination_lock():
                self._apply_pending()
                source, runner = self.source, self.runner
                if source is None or runner is None:
                    return False
                with source.network():
                    run = self.scheduler.run_refresh(source.source_id, runner, trigger=trigger, daily_time=daily_time,
                                                     cancelled=cancelled, after_publish=self._offer_new_columns,
                                                     schedule=schedule)
                return run
        except Exception as exc:
            source = source or self.source
            if source is None:
                return False
            return self.scheduler.record_failure(source.source_id, trigger=trigger, daily_time=daily_time, exc=exc,
                                                 schedule=schedule)

    def recover_store(self) -> None:
        """What a publish left behind when the app was killed in the middle of it (else the next one can not be made). The
        version in use is not touched."""
        try:
            with self.store.coordination_lock():
                self.store.recover()
        except Exception as exc:  # noqa: BLE001 - the app still starts; the failed update says why
            _LOG.error("store_not_recovered err=%s", type(exc).__name__)

    def start(self) -> None:
        self.recover_store()
        ident = self.source.source_id if self.source is not None else self.layer_id()
        if ident:
            now = datetime.now().astimezone()
            self._restore_history(ident, now)
            self.supervisor.start(startup_due=self._startup_due(now, ident))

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
        if self.source is None and not self.layer_id():
            return False
        if self.also is not None:
            self.also.request_now()
        return self.supervisor.request_update("by_hand")

    def set_schedule(self, values: Mapping[str, Any]) -> bool:
        """Saves the `refresh.*` schedule settings given; a value the settings refuse saves nothing."""
        try:
            saved = self.config_service.save({"refresh": dict(values)})
        except Exception:
            return False
        schedule = Schedule.from_config(saved)
        self.supervisor.set_schedule(schedule)
        if self.also is not None:
            self.also.set_schedule(schedule)
        return True

    def set_daily_time(self, daily_time: str) -> bool:
        return self.set_schedule({"daily_time": daily_time})

    def reset_daily_time(self) -> bool:
        return self.set_daily_time(default_daily_time(self.config_service))

    def reset_schedule(self) -> bool:
        return self.set_schedule({key: self.config_service.setting_default("refresh." + key) for key in SCHEDULE_KEYS})

    built_layer = False  # the data in use comes from a published Build: no daily reading of it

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
            ident = self.layer_id()
            self.supervisor.set_enabled(bool(ident))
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
        except (OSError, ValueError, AttributeError, TypeError, StoreRefusedError):
            return None

    def _startup_due(self, now: datetime, source_id: str, active_read_at: datetime | None = None) -> bool:
        schedule = Schedule.from_config(self.config_service.load())
        latest_success = next((run for run in self.scheduler.list_runs()
                               if run.source_id == source_id and run.result == "ok"), None)
        last_success = datetime.fromisoformat(latest_success.ended_at) if latest_success is not None else None
        active_read = active_read_at or self._active_read_time(source_id)
        if active_read is not None and (last_success is None or active_read > last_success):
            last_success = active_read
        latest_run = next((run for run in self.scheduler.list_runs() if run.source_id == source_id), None)
        if latest_run is not None and latest_run.result == "failed" and \
                datetime.fromisoformat(latest_run.ended_at).astimezone() >= previous_due(now, schedule):
            return False  # the latest planned run was tried: its retries decide, not the start
        return startup_update_due(last_success, now, schedule.daily_time, schedule=schedule)

    def snapshot(self) -> dict[str, Any]:
        schedule = Schedule.from_config(self.config_service.load())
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
        published_at = next((run.ended_at for run in runs if run.result == "ok"), None)
        layer = None
        if self.layer_id():
            layer = self.layer.status()
            active_data["read_at"], published_at = layer.get("data_read_at"), layer.get("published_at")
            failure = None  # the layer's own sentence says it
        return {"layer": layer, "daily_time": schedule.daily_time, "schedule": schedule, "next_run": next_due(now, schedule).isoformat(),
                "runs": runs, "failed": failure, "active_data": active_data,
                "published_at": published_at,
                "daily_time_default": default_daily_time(self.config_service),
                "new_columns": self._new_column_count(generation), "changes": self.changes(),
                "summary": self.summary(generation),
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


def collect_columns(service: AppUpdateService, config_service: ConfigService) -> tuple[str, list[dict[str, Any]]]:
    """person9: one scan that writes nothing and notes, per table, the open columns the model may be asked about.
    (dialect of the source, tables)."""
    source = service.source
    if source is None:
        return "", []
    with column_model.collecting() as found, source.network():
        catalog = source.connect(list(source.catalog_tables))
        config = config_service.load()
        snapshot = discovery.scan(catalog, data_connector_factory=source.connect, config_service=config_service, config=config,
                                  selected_tables=config.get("sources.selected_tables") or None, write_output=False)
    return snapshot.dialect, found


def create_update_service(*, store: KnowledgeStore, source: kb.KnowledgeSource | None, pack: Mapping[str, Any] | None,
                          config_service: ConfigService, audit: AuditStore) -> AppUpdateService:
    coordinator = kb.production_coordinator(store, config_service, source=source, pack=pack)
    scheduler = RefreshScheduler(store, coordinator, config_service=config_service,
                                 history_limit=int(config_service.engine_setting("update", "history_limit")))
    runner = build_source_runner(source, store, config_service, audit, pack, coordinator) if source is not None else None
    return AppUpdateService(store=store, scheduler=scheduler, source=source, runner=runner,
                            config_service=config_service, audit=audit, pack=pack)
