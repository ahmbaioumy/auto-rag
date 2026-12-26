"""Standard-user single_pc startup/wake refresh scheduler (OWN-11 catch_up_on_wake)."""

from __future__ import annotations

import calendar
import errno
import json
import logging
import sqlite3
import ssl
import threading
import uuid
from contextlib import closing, nullcontext
from dataclasses import dataclass, replace
from datetime import date, datetime, time as wall_time, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from autorag.engine import discovery
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_refresh as kr
from autorag.engine import knowledge_store as ks
from autorag.engine import refresh_contract as rc
from autorag.engine.config import ConfigService
from autorag.engine.sql_connector import ConnectorSecurityError, CredentialVaultError

_LOG = logging.getLogger(__name__)

_SCHEDULER_DB_NAME = "scheduler_state.sqlite"
_STATUS_OK = "ok"
_STATUS_MISSED = "missed"
_STATUS_STALE = "stale"
_STATUS_BLOCKED = "blocked"
_MSG_ACC_04 = "MSG-ACC-04"
_MSG_REF_04 = "MSG-REF-04"


@dataclass(frozen=True)
class ScheduledSourceState:
    """Persisted scheduler state for a single refresh source."""

    source_id: str
    next_due_at: str
    last_run_at: str | None
    status: str
    missed_count: int
    last_error_id: str | None


@dataclass(frozen=True)
class StartupCatchUpResult:
    """Outcome of a startup/wake catch-up pass."""

    host_mode: str
    deployment_mode: str
    coalesced_sources: tuple[str, ...]
    publications: dict[str, rc.PublicationResult]
    states: dict[str, ScheduledSourceState]


@dataclass(frozen=True)
class RefreshRun:
    started_at: str
    ended_at: str
    trigger: str
    source_id: str
    result: str
    message_id: str | None
    tables_read: tuple[str, ...]
    tables_changed: tuple[str, ...]
    failure_kind: str = ""
    retryable: bool = False
    changed_items: tuple[str, ...] = ()
    table_rows: tuple[tuple[str, int | None, int | None], ...] = ()  # (table, rows before, rows now); None: not counted


SCHEDULE_DAILY = "daily"
SCHEDULE_EVERY_HOURS = "every_n_hours"
WEEKDAYS = tuple(day.casefold() for day in calendar.day_name)


@dataclass(frozen=True)
class Schedule:
    """When the update is planned, on the wall clock of this computer: once a day, or every N hours from one time to another
    (a second time before the first one means the next morning), on the chosen weekdays (of the day the runs start)."""

    kind: str
    daily_time: str
    every_hours: int = 0
    window_from: str = ""
    window_to: str = ""
    weekdays: tuple[str, ...] = WEEKDAYS

    def times_on(self, day: date) -> tuple[datetime, ...]:
        """The planned (naive, wall-clock) times of the runs that belong to `day`."""
        if self.weekdays and WEEKDAYS[day.weekday()] not in self.weekdays:
            return ()
        if self.kind != SCHEDULE_EVERY_HOURS:
            return (datetime.combine(day, wall_time.fromisoformat(self.daily_time)),)
        moment = datetime.combine(day, wall_time.fromisoformat(self.window_from))
        end = datetime.combine(day, wall_time.fromisoformat(self.window_to))
        if end < moment:
            end += timedelta(days=1)
        planned = []
        while moment <= end:
            planned.append(moment)
            moment += timedelta(hours=self.every_hours)
        return tuple(planned)

    @classmethod
    def from_config(cls, cfg: Any) -> "Schedule":
        return cls(str(cfg.get("refresh.schedule_kind")), str(cfg.get("refresh.daily_time")),
                   int(cfg.get("refresh.every_hours")), str(cfg.get("refresh.window_from")),
                   str(cfg.get("refresh.window_to")), tuple(cfg.get("refresh.weekdays") or ()))


def _planned_around(now: datetime, schedule: Schedule, local_timezone: Any) -> list[datetime]:
    """Every planned run of the week before and the week after `now`, aware. Naive local conversion lets the OS apply the
    date's DST rule; a wall-clock time is planned once per day, also when the clock shows it twice or never."""
    if now.tzinfo is None:
        raise ValueError(_MSG_REF_04)
    today = (now.astimezone() if local_timezone is None else now.astimezone(local_timezone)).date()
    planned = []
    for offset in range(-len(WEEKDAYS) - 1, len(WEEKDAYS) + 2):
        for moment in schedule.times_on(today + timedelta(days=offset)):
            planned.append(moment.astimezone() if local_timezone is None else moment.replace(tzinfo=local_timezone))
    return planned


def next_due(now: datetime, schedule: Schedule, local_timezone: Any = None) -> datetime:
    """The first planned run after `now`."""
    return min(moment for moment in _planned_around(now, schedule, local_timezone) if moment > now)


def previous_due(now: datetime, schedule: Schedule, local_timezone: Any = None) -> datetime:
    """The latest planned run at or before `now`."""
    return max(moment for moment in _planned_around(now, schedule, local_timezone) if moment <= now)


def next_daily_due(now: datetime, daily_time: str, local_timezone: Any = None) -> datetime:
    """The next run of a plain daily time."""
    return next_due(now, Schedule(SCHEDULE_DAILY, daily_time), local_timezone)


def _snapshot_table_names(snapshot: Any) -> tuple[str, ...]:
    if snapshot is None:
        return ()
    return tuple(sorted("{}.{}".format(table.schema_name, table.name) for table in snapshot.tables))


def _table_rows(previous: Any, current: Any) -> tuple[tuple[str, int | None, int | None], ...]:
    def counts(snapshot: Any) -> dict[str, int | None]:
        if snapshot is None:
            return {}
        return {"{}.{}".format(table.schema_name, table.name): table.row_count for table in snapshot.tables}

    before, now = counts(previous), counts(current)
    return tuple((name, before.get(name), now[name]) for name in sorted(now))


class _ChosenTableMissing(Exception):
    """A table the admin chose is not in the database: a version without it would answer nothing, so none is made and the
    last good one stays in use."""

    failure_kind = "structure_changed"


def _require_chosen_tables(capture: Any) -> None:
    spots = getattr(capture.structure, "blind_spots", ()) or ()
    if any(spot.reason_id == discovery.SELECTED_TABLE_MISSING for spot in spots):
        raise _ChosenTableMissing()


def _changed_table_names(previous: Any, current: Any) -> tuple[str, ...]:
    def signature(snapshot: Any) -> dict[str, tuple[Any, ...]]:
        if snapshot is None:
            return {}
        result: dict[str, tuple[Any, ...]] = {}
        for table in snapshot.tables:
            name = "{}.{}".format(table.schema_name, table.name)
            columns = tuple(sorted((column.name, column.type_name) for column in table.columns))
            keys = tuple(sorted(tuple(sorted(key)) for key in (*table.unique_keys, *table.indexes)))
            result[name] = (columns, tuple(table.primary_key), keys)
        return result

    before, after = signature(previous), signature(current)
    return tuple(sorted(name for name in before.keys() | after.keys() if before.get(name) != after.get(name)))


def _changed_item_names(previous: Any, current: Any) -> tuple[str, ...]:
    def tables(snapshot: Any) -> dict[str, Any]:
        if snapshot is None:
            return {}
        return {"{}.{}".format(table.schema_name, table.name): table for table in snapshot.tables}

    before, after = tables(previous), tables(current)
    changed: list[str] = []
    for name in before.keys() | after.keys():
        if name not in before or name not in after:
            changed.append(name)
            continue
        old_columns = {column.name: column.type_name for column in before[name].columns}
        new_columns = {column.name: column.type_name for column in after[name].columns}
        changed.extend("{}.{}".format(name, column) for column in old_columns.keys() | new_columns.keys()
                       if old_columns.get(column) != new_columns.get(column))
        old_keys = (tuple(before[name].primary_key), tuple(sorted(tuple(sorted(key)) for key in
                    (*before[name].unique_keys, *before[name].indexes))))
        new_keys = (tuple(after[name].primary_key), tuple(sorted(tuple(sorted(key)) for key in
                    (*after[name].unique_keys, *after[name].indexes))))
        if old_keys != new_keys:
            changed.append(name)
    return tuple(sorted(set(changed)))


def _failure_kind(exc: BaseException) -> str:
    classified = getattr(exc, "failure_kind", None)
    if classified in ("database_unreachable", "credentials", "certificate", "structure_changed"):
        return str(classified)
    if isinstance(exc, InterruptedError):
        return "stopped"
    if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
        return "disk_full"
    if isinstance(exc, CredentialVaultError):
        return "credentials"
    if isinstance(exc, ssl.SSLError) or "certificate" in type(exc).__name__.casefold():
        return "certificate"
    if isinstance(exc, (ConnectionError, TimeoutError, sqlite3.Error)):
        return "database_unreachable"
    if isinstance(exc, ConnectorSecurityError):
        return "unknown"
    return "unknown"
class RefreshScheduler:
    """Persists per-source schedules and runs coalesced catch-up on startup/wake."""

    def __init__(
        self,
        store: ks.KnowledgeStore,
        coordinator: kr.RefreshCoordinator,
        *,
        config_service: ConfigService | None = None,
        state_db_path: Path | str | None = None,
        history_limit: int | None = None,
    ) -> None:
        self.store = store
        self.coordinator = coordinator
        self._config_service = config_service or ConfigService()
        self._history_limit = int(history_limit) if history_limit is not None else int(self._config_service.engine_setting("update", "history_limit"))
        self.state_db_path = Path(state_db_path) if state_db_path is not None else (store.root / _SCHEDULER_DB_NAME)
        self.state_db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    def _conn(self) -> sqlite3.Connection:
        return sqlite3.connect(self.state_db_path, isolation_level=None)

    def _init_db(self) -> None:
        with self._lock, closing(self._conn()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS scheduler_state("
                "source_id TEXT PRIMARY KEY, "
                "next_due_at TEXT NOT NULL, "
                "last_run_at TEXT, "
                "status TEXT NOT NULL, "
                "missed_count INTEGER NOT NULL DEFAULT 0, "
                "last_error_id TEXT)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS update_runs("
                "run_sequence INTEGER PRIMARY KEY AUTOINCREMENT, "
                "started_at TEXT NOT NULL, ended_at TEXT NOT NULL, trigger TEXT NOT NULL, source_id TEXT NOT NULL, "
                "result TEXT NOT NULL, message_id TEXT, tables_read TEXT NOT NULL, tables_changed TEXT NOT NULL, "
                "failure_kind TEXT NOT NULL DEFAULT '', retryable INTEGER NOT NULL DEFAULT 0, changed_items TEXT NOT NULL DEFAULT '[]')"
            )
            conn.execute("CREATE TABLE IF NOT EXISTS update_run_rows(run_sequence INTEGER PRIMARY KEY, table_rows TEXT NOT NULL)")
            conn.execute("COMMIT")

    @staticmethod
    def run_record(started_at: str, ended_at: str, trigger: str, source_id: str, result: str,
                   message_id: str | None, tables_read: tuple[str, ...], tables_changed: tuple[str, ...],
                   failure_kind: str = "", retryable: bool = False,
                   changed_items: tuple[str, ...] = (), table_rows: tuple[Any, ...] = ()) -> RefreshRun:
        return RefreshRun(started_at, ended_at, trigger, source_id, result, message_id, tables_read, tables_changed,
                          failure_kind, retryable, changed_items, table_rows)

    def record_run(self, *, started_at: str, ended_at: str, trigger: str, source_id: str, result: str,
                   message_id: str | None, tables_read: tuple[str, ...], tables_changed: tuple[str, ...],
                   failure_kind: str = "", retryable: bool = False, changed_items: tuple[str, ...] = (),
                   table_rows: tuple[Any, ...] = ()) -> RefreshRun:
        row = self.run_record(started_at, ended_at, trigger, source_id, result, message_id,
                              tuple(dict.fromkeys(tables_read)), tuple(dict.fromkeys(tables_changed)),
                              failure_kind, retryable, tuple(dict.fromkeys(changed_items)), tuple(table_rows))
        with self._lock, closing(self._conn()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("INSERT INTO update_runs(started_at, ended_at, trigger, source_id, result, message_id, tables_read, tables_changed, failure_kind, retryable, changed_items) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (row.started_at, row.ended_at, row.trigger, row.source_id, row.result, row.message_id,
                          json.dumps(row.tables_read, ensure_ascii=False), json.dumps(row.tables_changed, ensure_ascii=False),
                          row.failure_kind, int(row.retryable), json.dumps(row.changed_items, ensure_ascii=False)))
            conn.execute("INSERT INTO update_run_rows(run_sequence, table_rows) VALUES (last_insert_rowid(), ?)",
                         (json.dumps(row.table_rows, ensure_ascii=False),))
            conn.execute("DELETE FROM update_runs WHERE run_sequence NOT IN "
                         "(SELECT run_sequence FROM update_runs ORDER BY run_sequence DESC LIMIT ?)", (self._history_limit,))
            conn.execute("DELETE FROM update_run_rows WHERE run_sequence NOT IN (SELECT run_sequence FROM update_runs)")
            conn.execute("COMMIT")
        return row

    def list_runs(self) -> tuple[RefreshRun, ...]:
        with self._lock, closing(self._conn()) as conn:
            rows = conn.execute("SELECT started_at, ended_at, trigger, source_id, result, message_id, tables_read, tables_changed, failure_kind, retryable, changed_items, table_rows "
                                "FROM update_runs LEFT JOIN update_run_rows USING (run_sequence) ORDER BY run_sequence DESC LIMIT ?", (self._history_limit,)).fetchall()
        return tuple(self.run_record(str(start), str(end), str(trigger), str(source), str(result),
                                     str(message) if message is not None else None,
                                     tuple(str(item) for item in json.loads(read)),
                                     tuple(str(item) for item in json.loads(changed)), str(kind), bool(retryable),
                                     tuple(str(item) for item in json.loads(details)),
                                     tuple((str(t), b, n) for t, b, n in json.loads(counted or "[]")))
                     for start, end, trigger, source, result, message, read, changed, kind, retryable, details, counted in rows)

    def record_failure(self, source_id: str, *, trigger: str, daily_time: str, exc: BaseException,
                       schedule: Schedule | None = None) -> RefreshRun:
        ended = datetime.now().astimezone()
        kind = _failure_kind(exc)
        message_id = str(getattr(exc, "message_id", None) or _MSG_REF_04)
        if kind == "unknown":
            _LOG.error("update_failed message_id=%s", message_id)
        row = self.record_run(started_at=ended.isoformat(), ended_at=ended.isoformat(), trigger=trigger,
                              source_id=source_id, result="failed", message_id=message_id, tables_read=(),
                              tables_changed=(), failure_kind=kind, retryable=(kind == "database_unreachable"))
        self.register_schedule(source_id, next_due_at=next_due(ended, schedule or Schedule(SCHEDULE_DAILY, daily_time)),
                               status=_STATUS_STALE)
        with self._lock, closing(self._conn()) as conn:
            conn.execute("UPDATE scheduler_state SET last_run_at = ?, missed_count = ?, last_error_id = ? WHERE source_id = ?",
                         (ended.astimezone(timezone.utc).isoformat(), 1, message_id, source_id))
        return row

    def run_refresh(self, source_id: str, runner: Callable[[str], rc.SourceCapture], *, trigger: str,
                    daily_time: str, now: datetime | None = None, cancelled: Callable[[], bool] | None = None,
                    after_publish: Callable[[str], None] | None = None, schedule: Schedule | None = None) -> RefreshRun:
        """Capture and publish one source under the shared Build lock; a cancellation before publish keeps the active generation.
        `after_publish`: what still belongs to a successful update. The run is recorded (listed as finished) only after it."""
        from autorag.engine import knowledge_build as kb
        from autorag.engine import knowledge_refresh as kr

        started = now or datetime.now().astimezone()
        previous = None
        captured: list[rc.SourceCapture] = []
        message_id: str | None = None
        failure_kind = ""
        published = False
        try:
            with kr.source_operation_lock(self.store):
                previous = kb.read_structure(self.store, self.store.active_generation(), source_id)
                if cancelled is not None and cancelled():
                    raise InterruptedError()
                capture = runner(source_id)
                captured.append(capture)
                _require_chosen_tables(capture)
                if cancelled is not None and cancelled():
                    raise InterruptedError()
                run_id = "update-{}-{}".format(source_id, uuid.uuid4().hex)
                report = self.coordinator.publish([capture], run_id, cancelled=cancelled)
                published = bool(report.published)
                message_id = report.message_id
                failure_kind = str(getattr(report, "failure_kind", "") or "")
                if not published:
                    message_id = message_id or _MSG_REF_04
                elif after_publish is not None:
                    after_publish(source_id)
        except Exception as exc:
            message_id = str(getattr(exc, "message_id", None) or _MSG_REF_04)
            failure_kind = _failure_kind(exc)

        ended = datetime.now().astimezone()
        table_names = _snapshot_table_names(captured[0].structure) if captured else ()
        changed_tables = _changed_table_names(previous, captured[0].structure) if captured else ()
        changed_items = _changed_item_names(previous, captured[0].structure) if captured else ()
        if not published and not failure_kind:
            failure_kind = "unknown"
        if not published and failure_kind == "unknown":
            _LOG.error("update_failed message_id=%s", message_id or _MSG_REF_04)
        result = "ok" if published else "failed"
        row = self.record_run(started_at=started.isoformat(), ended_at=ended.isoformat(), trigger=trigger,
                              source_id=source_id, result=result, message_id=message_id,
                              tables_read=table_names, tables_changed=changed_tables, failure_kind=failure_kind,
                              retryable=(failure_kind == "database_unreachable"), changed_items=changed_items,
                              table_rows=_table_rows(previous, captured[0].structure) if published and captured else ())
        due = next_due(ended, schedule or Schedule(SCHEDULE_DAILY, daily_time))
        self.register_schedule(source_id, next_due_at=due, status=_STATUS_OK if published else _STATUS_STALE)
        with self._lock, closing(self._conn()) as conn:
            conn.execute("UPDATE scheduler_state SET last_run_at = ?, missed_count = ?, last_error_id = ? WHERE source_id = ?",
                         (ended.astimezone(timezone.utc).isoformat(), 0 if published else 1, None if published else message_id, source_id))
        return row

    @staticmethod
    def _row_to_state(row: tuple[object, ...]) -> ScheduledSourceState:
        source_id, next_due_at, last_run_at, status, missed_count, last_error_id = row
        return ScheduledSourceState(
            source_id=str(source_id),
            next_due_at=str(next_due_at),
            last_run_at=str(last_run_at) if last_run_at is not None else None,
            status=str(status),
            missed_count=int(missed_count),
            last_error_id=str(last_error_id) if last_error_id is not None else None,
        )

    def register_schedule(
        self,
        source_id: str,
        *,
        next_due_at: datetime,
        status: str = _STATUS_OK,
    ) -> ScheduledSourceState:
        due_iso = next_due_at.astimezone(timezone.utc).isoformat()
        with self._lock, closing(self._conn()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO scheduler_state(source_id, next_due_at, last_run_at, status, missed_count, last_error_id) "
                "VALUES (?, ?, NULL, ?, 0, NULL) "
                "ON CONFLICT(source_id) DO UPDATE SET next_due_at = excluded.next_due_at, status = excluded.status",
                (source_id, due_iso, status),
            )
            row = conn.execute(
                "SELECT source_id, next_due_at, last_run_at, status, missed_count, last_error_id "
                "FROM scheduler_state WHERE source_id = ?",
                (source_id,),
            ).fetchone()
            conn.execute("COMMIT")
        assert row is not None
        return self._row_to_state(row)

    def record_missed_run(self, source_id: str, *, missed_at: datetime) -> ScheduledSourceState:
        missed_iso = missed_at.astimezone(timezone.utc).isoformat()
        with self._lock, closing(self._conn()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT source_id FROM scheduler_state WHERE source_id = ?",
                (source_id,),
            ).fetchone()
            if existing is None:
                conn.execute(
                    "INSERT INTO scheduler_state(source_id, next_due_at, last_run_at, status, missed_count, last_error_id) "
                    "VALUES (?, ?, NULL, ?, 1, ?)",
                    (source_id, missed_iso, _STATUS_MISSED, _MSG_REF_04),
                )
            else:
                conn.execute(
                    "UPDATE scheduler_state SET status = ?, missed_count = missed_count + 1, "
                    "last_error_id = ? WHERE source_id = ?",
                    (_STATUS_MISSED, _MSG_REF_04, source_id),
                )
            row = conn.execute(
                "SELECT source_id, next_due_at, last_run_at, status, missed_count, last_error_id "
                "FROM scheduler_state WHERE source_id = ?",
                (source_id,),
            ).fetchone()
            conn.execute("COMMIT")
        assert row is not None
        return self._row_to_state(row)

    def get_state(self, source_id: str) -> ScheduledSourceState | None:
        with self._lock, closing(self._conn()) as conn:
            row = conn.execute(
                "SELECT source_id, next_due_at, last_run_at, status, missed_count, last_error_id "
                "FROM scheduler_state WHERE source_id = ?",
                (source_id,),
            ).fetchone()
        return self._row_to_state(row) if row is not None else None

    def list_states(self) -> dict[str, ScheduledSourceState]:
        with self._lock, closing(self._conn()) as conn:
            rows = conn.execute(
                "SELECT source_id, next_due_at, last_run_at, status, missed_count, last_error_id "
                "FROM scheduler_state ORDER BY source_id"
            ).fetchall()
        return {str(r[0]): self._row_to_state(r) for r in rows}

    def due_sources(self, now: datetime) -> list[str]:
        eval_now = now.astimezone(timezone.utc)
        states = self.list_states()
        due: list[str] = []
        for src_id, st in states.items():
            if st.missed_count > 0 or st.status in (_STATUS_MISSED, _STATUS_STALE, _STATUS_BLOCKED):
                due.append(src_id)
                continue
            due_dt = datetime.fromisoformat(st.next_due_at)
            if due_dt.tzinfo is None:
                due_dt = due_dt.replace(tzinfo=timezone.utc)
            if due_dt <= eval_now:
                due.append(src_id)
        return due

    def on_startup_or_wake(
        self,
        runner: Callable[[str], rc.SourceCapture],
        *,
        now: datetime | None = None,
        poll_wait_hours: float | None = None,
    ) -> StartupCatchUpResult:
        with kr.source_operation_lock(self.coordinator.store):
            return self._on_startup_or_wake_locked(runner, now=now, poll_wait_hours=poll_wait_hours)

    def _on_startup_or_wake_locked(
        self,
        runner: Callable[[str], rc.SourceCapture],
        *,
        now: datetime | None = None,
        poll_wait_hours: float | None = None,
    ) -> StartupCatchUpResult:
        cfg = self._config_service.load()
        host_mode = str(cfg.get("refresh.host_mode"))
        deployment_mode = str(cfg.get("app.deployment_mode"))
        eval_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        step_hours = float(poll_wait_hours) if poll_wait_hours is not None else float(cfg.get("refresh.sql_max_age_hours"))

        if host_mode != "catch_up_on_wake" or deployment_mode != "single_pc":
            return StartupCatchUpResult(
                host_mode=host_mode,
                deployment_mode=deployment_mode,
                coalesced_sources=(),
                publications={},
                states=self.list_states(),
            )

        due = self.due_sources(eval_now)
        if not due:
            return StartupCatchUpResult(
                host_mode=host_mode,
                deployment_mode=deployment_mode,
                coalesced_sources=(),
                publications={},
                states=self.list_states(),
            )

        # F13: persist stale/blocked BEFORE invoking due work; keep until success.
        with self._lock, closing(self._conn()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            for src_id in due:
                conn.execute(
                    "UPDATE scheduler_state SET "
                    "status = iif(status = ?, ?, ?), "
                    "last_error_id = COALESCE(last_error_id, ?) "
                    "WHERE source_id = ?",
                    (_STATUS_BLOCKED, _STATUS_BLOCKED, _STATUS_STALE, _MSG_REF_04, src_id),
                )
            conn.execute("COMMIT")

        failure_kinds: dict[str, tuple[str, str]] = {}

        def _guarded_runner(src_id: str) -> rc.SourceCapture:
            try:
                return runner(src_id)
            except (CredentialVaultError, PermissionError) as exc:
                msg_id = getattr(exc, "message_id", None) or _MSG_ACC_04
                failure_kinds[src_id] = (_STATUS_BLOCKED, str(msg_id))
                raise
            except Exception:
                failure_kinds[src_id] = (_STATUS_STALE, _MSG_REF_04)
                raise

        pubs = self.coordinator.catch_up_missed_runs(due, _guarded_runner)
        next_due = (eval_now + timedelta(hours=step_hours)).isoformat()
        now_iso = eval_now.isoformat()

        with self._lock, closing(self._conn()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            for src_id in due:
                pub = pubs.get(src_id)
                if pub is not None and pub.published:
                    conn.execute(
                        "UPDATE scheduler_state SET last_run_at = ?, next_due_at = ?, status = ?, "
                        "missed_count = 0, last_error_id = NULL WHERE source_id = ?",
                        (now_iso, next_due, _STATUS_OK, src_id),
                    )
                else:
                    fail_status, err_id = failure_kinds.get(src_id, (_STATUS_STALE, _MSG_REF_04))
                    conn.execute(
                        "UPDATE scheduler_state SET status = ?, missed_count = MAX(missed_count, 1), "
                        "last_error_id = ? WHERE source_id = ?",
                        (fail_status, err_id, src_id),
                    )
            conn.execute("COMMIT")

        return StartupCatchUpResult(
            host_mode=host_mode,
            deployment_mode=deployment_mode,
            coalesced_sources=tuple(due),
            publications=pubs,
            states=self.list_states(),
        )


def _no_runner_configured(source_id: str) -> rc.SourceCapture:
    """Fail closed: no source runner was given, so nothing is read; the source stays stale (MSG-REF-04), never 'ok'."""
    raise RuntimeError()


def run_startup_or_wake(
    store_root: Path | str,
    *,
    source: kb.KnowledgeSource | None,
    pack: Mapping[str, Any] | None,
    source_runner: Callable[[str], rc.SourceCapture] | None = None,
    runner_factory: Callable[[kr.RefreshCoordinator, ConfigService], Callable[[str], rc.SourceCapture]] | None = None,
    config_service: ConfigService | None = None,
    now: datetime | None = None,
    poll_wait_hours: float | None = None,
) -> StartupCatchUpResult:
    """F12: Production engine startup/wake entrypoint invoking RefreshScheduler. `source` and `pack`: the app's data source and
    domain pack, as `build_knowledge` gets them (`knowledge_build.production_coordinator`)."""
    svc = config_service or ConfigService()
    settings = replace(ks.StoreSettings.from_config(svc), store_folder=str(store_root))
    store = ks.KnowledgeStore(settings)
    coord = kb.production_coordinator(store, svc, source=source, pack=pack)
    sched = RefreshScheduler(store, coord, config_service=svc)
    if source_runner is not None and runner_factory is not None:
        raise ValueError()
    # A factory gets the coordinator built here, so a runner can share its capture notes (hidden columns, discovery).
    if runner_factory is not None:
        runner = runner_factory(coord, svc)
    else:
        runner = source_runner if source_runner is not None else _no_runner_configured
    with source.network() if source is not None else nullcontext():  # the prover reads the source, as in build_knowledge
        return sched.on_startup_or_wake(runner, now=now, poll_wait_hours=poll_wait_hours)
