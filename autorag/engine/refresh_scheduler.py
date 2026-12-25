"""Standard-user single_pc startup/wake refresh scheduler (OWN-11 catch_up_on_wake)."""

from __future__ import annotations

import sqlite3
import threading
from contextlib import closing, nullcontext
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_refresh as kr
from autorag.engine import knowledge_store as ks
from autorag.engine import refresh_contract as rc
from autorag.engine.config import ConfigService
from autorag.engine.sql_connector import CredentialVaultError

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


class RefreshScheduler:
    """Persists per-source schedules and runs coalesced catch-up on startup/wake."""

    def __init__(
        self,
        store: ks.KnowledgeStore,
        coordinator: kr.RefreshCoordinator,
        *,
        config_service: ConfigService | None = None,
        state_db_path: Path | str | None = None,
    ) -> None:
        self.store = store
        self.coordinator = coordinator
        self._config_service = config_service or ConfigService()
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
            conn.execute("COMMIT")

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
