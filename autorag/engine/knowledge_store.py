"""Versioned knowledge store: staging -> v<NNN> generations, manifest last, one sqlite meta transaction, commit lock, reader pins."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import pickle
import re
import shutil
import sqlite3
import threading
import time
import uuid
import functools
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Collection, Iterator, Mapping

import psutil

if os.name == "nt":
    import msvcrt
else:
    import fcntl

from autorag.engine import knowledge_model as km
from autorag.engine.audit import AuditStore, EngineDigest
from autorag.engine.config import ConfigService, _resolve_repo_path, get_engine_setting, get_message

SCHEMA_VERSION = 1
# internal layout constants (PUBLICATION_CONTRACT §1–2 format; not admin settings, OWN-10 n/a)
MANIFEST_NAME = "manifest.json"
ITEMS_FILE_NAME = "items.json"
STAGING_DIR_NAME = "staging"
LOCK_FILE_NAME = "meta.commit.lock"
META_FILE_NAME = "meta.sqlite"
_GEN_DIR_RE = re.compile(r"^v(\d+)$")
_GEN_DIR_FORMAT = "v{:03d}"
_TMP_DIR_NAME = ".tmp"
_LOCK_BYTE_OFFSET = 1 << 24
_OPERATION_LOCK_SUFFIX = ".source-operation.lock"
_OPERATION_LOCKS: dict[str, threading.RLock] = {}
_OPERATION_LOCKS_GUARD = threading.Lock()
_OPERATION_DEPTH = threading.local()

_MSG_NONE_USABLE = "MSG-KNW-46"
_MSG_REF_04 = "MSG-REF-04"  # a refresh cancelled before its commit
_MSG_LOCK_LOST = "MSG-KNW-47"
_MSG_BAD_NAME = "MSG-KNW-48"
_MSG_CHANGED_MEANWHILE = "MSG-SEC-13"  # nearest kit text: "could not confirm that your change was saved ... try again"
_MSG_BACK_REFUSED = "MSG-KNW-06"
_MSG_STORE_VERSION = "MSG-KNW-07"
_MSG_LOCK_BUSY = "MSG-KNW-39"
_MSG_ADMIN_ID = "MSG-KNW-49"
_MSG_DUPLICATE_ITEM_ID = "MSG-KNW-50"
_MSG_INTEGRITY = "MSG-KNW-40"
_MSG_NO_EARLIER = "MSG-KNW-41"
_MSG_NONE_VERIFIES = "MSG-KNW-42"
_MSG_BUILD_TIMEOUT = "MSG-KNW-43"
_MSG_RENAME_BLOCKED = "MSG-KNW-44"
_MSG_NOT_LISTED = "MSG-KNW-45"
_MSG_UNREADABLE_ITEM = "MSG-KNW-51"
_MSG_UNEXPECTED = "MSG-KNW-52"
_MSG_POST_COMMIT = "MSG-KNW-55"
_MSG_PRIVACY = "MSG-PRV-01"
_STEP_LOCK = 1
_STEP_STAGED = 2
_STEP_MANIFEST = _STEP_STAGED + 1
_STEP_RENAMED = _STEP_MANIFEST + 1
_STEP_META = _STEP_RENAMED + 1
_STEP_RELEASED = _STEP_META + 1
_COMMITTED = "committed"
_DELETED = "deleted"
_SQL_OK = "ok"
_SQL_UNSUPPORTED = "unsupported"
_ALIVE = "alive"
_DEAD = "dead"
_UNKNOWN = "unknown"
_ORPHAN_TABLE_SQL = (
    "CREATE TABLE IF NOT EXISTS orphan_intents(gen_id INTEGER PRIMARY KEY, file_count INTEGER NOT NULL, recorded_at TEXT NOT NULL)"
)
_SOURCE_CURSORS_TABLE_SQL = (
    "CREATE TABLE IF NOT EXISTS source_cursors(source_id TEXT PRIMARY KEY, cursor TEXT, watermark TEXT, updated_at TEXT NOT NULL, run_id TEXT NOT NULL)"
)


def _shown_id(item_id: str, hidden_names: Collection[str] | None) -> str:
    if hidden_names is None:
        return get_message("MSG-KRP-HIDDEN-FIELD")
    return km.redact_hidden(item_id, hidden_names)


class StoreRefusedError(km.KnowledgeRefusedError):
    """A store action was refused with a plain-language message (MSG-KNW-*); the saved knowledge is unchanged."""


def _store_boundary(func: Callable[..., Any]) -> Callable[..., Any]:
    """The owner boundary of every store entry an owner action reaches: an unexpected error becomes the fixed MSG-KNW-52 refusal."""
    return km.owner_boundary(StoreRefusedError, _MSG_UNEXPECTED)(func)


class SimulatedKill(BaseException):
    """Test hook only: models a process kill (skips every cleanup and the lock release)."""

    def __init__(self, step: int) -> None:
        super().__init__(step)
        self.step = step


@dataclass(frozen=True)
class StoreSettings:
    store_folder: str
    commit_lock_wait_sec: int
    rename_retry_count: int
    rename_retry_wait_ms: int
    process_time_tolerance_sec: int
    versions_to_keep: int
    max_build_hours: int

    @classmethod
    def from_config(cls, service: ConfigService | None = None) -> "StoreSettings":
        cfg = (service or ConfigService()).load()
        return cls(
            store_folder=str(cfg.get("knowledge.store_folder")),
            commit_lock_wait_sec=int(cfg.get("knowledge.commit_lock_wait_sec")),
            rename_retry_count=int(cfg.get("knowledge.rename_retry_count")),
            rename_retry_wait_ms=int(cfg.get("knowledge.rename_retry_wait_ms")),
            process_time_tolerance_sec=int(cfg.get("knowledge.process_time_tolerance_sec")),
            versions_to_keep=int(cfg.get("knowledge.versions_to_keep")),
            max_build_hours=int(cfg.get("auto_build.max_build_hours")),
        )


def resolve_store_root(settings: StoreSettings) -> Path:
    return _resolve_repo_path(settings.store_folder)


class ProcessUnreadable(Exception):
    """The operating system would not say whether a process is alive."""


class ProcessProbe:
    """Reads process facts; replaceable in tests. None = confirmed gone; ProcessUnreadable = cannot inspect."""

    def boot_time(self) -> float:
        return float(psutil.boot_time())

    def create_time(self, pid: int) -> float | None:
        try:
            return float(psutil.Process(pid).create_time())
        except (psutil.NoSuchProcess, psutil.ZombieProcess):
            return None
        except psutil.AccessDenied as exc:
            raise ProcessUnreadable(pid) from exc


@dataclass(frozen=True)
class VerifyResult:
    ok: bool
    problems: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class PublishResult:
    gen_id: int
    manifest_sha256: str
    files: list[str]


@dataclass(frozen=True)
class SwitchResult:
    from_gen: int | None
    to_gen: int
    skipped: list[int] = field(default_factory=list)


@dataclass
class RecoveryReport:
    staging_deleted: int = 0
    orphans_deleted: list[int] = field(default_factory=list)
    lock_takeovers: int = 0
    pins_cleared: int = 0
    refused: list[int] = field(default_factory=list)
    fell_back_to: int | None = None


@dataclass
class _HeldLock:
    record: dict[str, Any]
    fd: int | None
    committed: bool = False


_LAYER_NAME = "layer.json"  # knowledge_layer.FILE
_LARGE_FILES = ("topic.sqlite", "topic_facts.sqlite")  # carried from disk, never read into memory


class Reader:
    """One pinned generation; every read comes from that generation only."""

    def __init__(self, store: "KnowledgeStore", gen_id: int) -> None:
        self._store = store
        self.gen_id = gen_id

    @_store_boundary
    def read_file(self, name: str) -> bytes:
        return (self._store.gen_dir(self.gen_id) / name).read_bytes()

    @_store_boundary
    def read_items(self) -> list[km.KnowledgeItem]:
        try:
            raw = self.read_file(ITEMS_FILE_NAME)  # read every time: a changed or swapped file has another digest
            key = (str(self._store.gen_dir(self.gen_id)), self.gen_id, hashlib.sha256(raw).digest())
            kept = getattr(self._store, "parsed_items", None)
            if kept is not None and kept[0] == key:
                return pickle.loads(kept[1])  # noqa: S301 - bytes this process made below, never read from disk
            docs = json.loads(raw.decode("utf-8"))
            items = [km.KnowledgeItem.model_validate(doc) for doc in docs]
            if hasattr(self._store, "parsed_items"):  # one file only; each caller gets its own objects
                self._store.parsed_items = (key, pickle.dumps(items, pickle.HIGHEST_PROTOCOL))
            return items
        except km.KnowledgeRefusedError:
            raise
        except Exception as exc:
            raise StoreRefusedError(_MSG_UNREADABLE_ITEM) from exc


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 16), b""):
            digest.update(block)
    return digest.hexdigest()


def _count_files(path: Path) -> int:
    return sum(1 for p in path.rglob("*") if p.is_file())


def items_to_bytes(items: list[km.KnowledgeItem]) -> bytes:
    docs = [item.model_dump(mode="json") for item in sorted(items, key=lambda i: i.item_id)]
    return km.canonical_json(docs).encode("utf-8")


def _busy_refused(func: Callable[..., Any]) -> Callable[..., Any]:
    """A locked or busy sqlite file becomes the plain MSG-KNW-39 refusal instead of a raw error."""

    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return func(*args, **kwargs)
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                raise StoreRefusedError(_MSG_LOCK_BUSY) from exc
            raise

    return wrapper


class KnowledgeStore:
    @_store_boundary
    def __init__(
        self,
        settings: StoreSettings,
        *,
        probe: ProcessProbe | None = None,
        replace_fn: Callable[[Any, Any], None] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.derive: Callable[[Path, int, Mapping[str, str]], dict[str, bytes]] | None = None  # knowledge_layer.attach
        self.layer_sources: dict[str, Any] = {}
        self.parsed_items: tuple[tuple[str, int, bytes], bytes] | None = None  # `Reader.read_items`
        self._words_parent: dict[int, int] = {}  # generation -> the one it came from, when only learned words are new
        self.settings = settings
        self.root = resolve_store_root(settings)
        self.probe = probe or ProcessProbe()
        self._replace = replace_fn or os.replace
        self._clock = clock or time.time
        self.kill_hook: Callable[[int], None] | None = None
        self.txn_hook: Callable[[], None] | None = None
        self.gc_hook: Callable[[int], None] | None = None
        self.meta_path = self.root / META_FILE_NAME
        self.lock_path = self.root / LOCK_FILE_NAME
        self.operation_lock_path = self.lock_path.with_name(self.lock_path.name + _OPERATION_LOCK_SUFFIX)
        self.staging_root = self.root / STAGING_DIR_NAME
        self._takeovers = 0
        self.root.mkdir(parents=True, exist_ok=True)
        self._local_ip = str(ConfigService().safety_floor("network.engine_host"))
        self._no_port = int(get_engine_setting("audit", "sentinel_no_port"))
        self.audit_store = _busy_refused(AuditStore)(
            self.meta_path, busy_timeout_sec=self.settings.commit_lock_wait_sec
        )
        self._init_meta()

    # ---- paths and small helpers -------------------------------------------------

    def note_words_only(self, parent: int, child: int) -> None:
        """Only the learner calls this: `child` is `parent` plus words the AI learned. Kept in memory: unknown = a change."""
        if child > parent:
            self._words_parent[child] = parent

    def only_words_since(self, began: int, now: int) -> bool:
        """Whether every generation after `began` up to `now` came from learning words (a Build or a person's word: False)."""
        while None not in (began, now) and now > began and now in self._words_parent:
            now = self._words_parent[now]
        return now == began

    def gen_dir(self, gen_id: int) -> Path:
        return self.root / _GEN_DIR_FORMAT.format(gen_id)

    def _poll_seconds(self) -> float:
        return self.settings.rename_retry_wait_ms / 1000.0

    def _kill_point(self, step: int) -> None:
        if self.kill_hook is not None:
            self.kill_hook(step)

    def _audit(self, kind: str, rule_id: str, **details: Any) -> None:
        try:
            self.audit_store.record_event(
                kind=kind,
                rule_id=rule_id,
                pid=os.getpid(),
                protocol="SQLITE",
                remote_ip=self._local_ip,
                remote_port=self._no_port,
                details=details,
            )
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                raise StoreRefusedError(_MSG_LOCK_BUSY) from exc
            raise

    def _audit_in(self, conn: sqlite3.Connection, kind: str, rule_id: str, **details: Any) -> None:
        self.audit_store.append_event(
            conn,
            kind=kind,
            rule_id=rule_id,
            pid=os.getpid(),
            protocol="SQLITE",
            remote_ip=self._local_ip,
            remote_port=self._no_port,
            details=details,
        )

    def _txn_point(self) -> None:
        if self.txn_hook is not None:
            self.txn_hook()

    @contextmanager
    def _txn(self, lock: _HeldLock | None) -> Iterator[sqlite3.Connection]:
        """One meta transaction; the commit lock is re-checked inside it, and the audit chain shares it."""
        with closing(self._conn()) as conn:
            try:
                conn.execute("BEGIN IMMEDIATE")
                if lock is not None and not self._lock_still_mine(lock):
                    raise StoreRefusedError(_MSG_LOCK_LOST)
                yield conn
                self._txn_point()
                conn.execute("COMMIT")
            except sqlite3.OperationalError as exc:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                    raise StoreRefusedError(_MSG_LOCK_BUSY) from exc
                raise
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise

    @_store_boundary
    @_busy_refused
    def audit_events(self) -> list[dict[str, Any]]:
        with closing(
            sqlite3.connect(
                self.audit_store.db_path,
                timeout=self.settings.commit_lock_wait_sec,
            )
        ) as conn:
            rows = conn.execute("SELECT * FROM audit_events ORDER BY id ASC").fetchall()
        return [{"kind": str(row[2]), "rule_id": str(row[3]), "details": json.loads(row[8])} for row in rows]

    @_store_boundary
    def verify_audit_chain(self) -> bool:
        return self.audit_store.verify_chain()

    def _conn(self) -> sqlite3.Connection:
        return sqlite3.connect(self.meta_path, timeout=self.settings.commit_lock_wait_sec, isolation_level=None)

    # ---- meta schema and version -------------------------------------------------

    @_busy_refused
    def _init_meta(self) -> None:
        with closing(self._conn()) as conn:
            has_info = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='store_info'").fetchone()
            if has_info is not None:
                row = conn.execute("SELECT value FROM store_info WHERE key='schema_version'").fetchone()
                found = str(row[0]) if row is not None else ""
                if found != str(SCHEMA_VERSION):
                    raise StoreRefusedError(_MSG_STORE_VERSION, store_version=found)
                conn.execute(_ORPHAN_TABLE_SQL)
                conn.execute(_SOURCE_CURSORS_TABLE_SQL)
                return
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("CREATE TABLE IF NOT EXISTS store_info(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS generations(gen_id INTEGER PRIMARY KEY, manifest_sha256 TEXT NOT NULL, "
                "committed_at TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'committed')"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS active_generation(id INTEGER PRIMARY KEY CHECK (id = 1), gen_id INTEGER NOT NULL)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS generation_watermarks(gen_id INTEGER NOT NULL, source_key TEXT NOT NULL, "
                "watermark TEXT NOT NULL, PRIMARY KEY(gen_id, source_key))"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS reader_pins(gen_id INTEGER NOT NULL, session_id TEXT PRIMARY KEY, pid INTEGER NOT NULL, "
                "create_time REAL NOT NULL, boot_time REAL NOT NULL, pinned_at TEXT NOT NULL)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS refresh_runs(run_id TEXT PRIMARY KEY, started_at TEXT NOT NULL, state TEXT NOT NULL)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS refresh_run_generations(run_id TEXT PRIMARY KEY, gen_id INTEGER NOT NULL)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS refresh_checkpoints(run_id TEXT NOT NULL, step TEXT NOT NULL, "
                "saved_at TEXT NOT NULL, PRIMARY KEY(run_id, step))"
            )
            conn.execute(_ORPHAN_TABLE_SQL)
            conn.execute(_SOURCE_CURSORS_TABLE_SQL)
            conn.execute("INSERT INTO store_info(key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
            conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            conn.execute("COMMIT")

    # ---- generation queries ------------------------------------------------------

    @_store_boundary
    @_busy_refused
    def active_generation(self) -> int | None:
        with closing(self._conn()) as conn:
            row = conn.execute("SELECT gen_id FROM active_generation WHERE id = 1").fetchone()
        return int(row[0]) if row is not None else None

    @_store_boundary
    @_busy_refused
    def generation_ids(self) -> list[int]:
        with closing(self._conn()) as conn:
            rows = conn.execute("SELECT gen_id FROM generations WHERE state = ? ORDER BY gen_id", (_COMMITTED,)).fetchall()
        return [int(r[0]) for r in rows]

    @_store_boundary
    @_busy_refused
    def watermarks(self, gen_id: int) -> dict[str, str]:
        with closing(self._conn()) as conn:
            rows = conn.execute("SELECT source_key, watermark FROM generation_watermarks WHERE gen_id = ?", (gen_id,)).fetchall()
        return {str(k): str(v) for k, v in rows}

    @_store_boundary
    @_busy_refused
    def source_cursors(self) -> dict[str, tuple[str | None, str | None, str]]:
        """Return {source_id: (cursor, watermark, run_id)} from the durable source_cursors table."""
        with closing(self._conn()) as conn:
            rows = conn.execute("SELECT source_id, cursor, watermark, run_id FROM source_cursors").fetchall()
        return {str(sid): (cur, wm, str(rid)) for sid, cur, wm, rid in rows}

    @_store_boundary
    @_busy_refused
    def record_refresh_run(self, run_id: str, state: str) -> None:
        """Persist a refresh run status without modifying generation or source_cursors."""
        with closing(self._conn()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT OR REPLACE INTO refresh_runs(run_id, started_at, state) VALUES (?, ?, ?)",
                (run_id, _now_iso(), state),
            )
            conn.execute("COMMIT")

    @_store_boundary
    def staging_dirs(self) -> list[Path]:
        if not self.staging_root.is_dir():
            return []
        return sorted(p for p in self.staging_root.iterdir() if p.is_dir() and p.name != _TMP_DIR_NAME)

    def _disk_generation_numbers(self) -> list[int]:
        found: list[int] = []
        for path in self.root.iterdir():
            match = _GEN_DIR_RE.match(path.name)
            if match and path.is_dir():
                found.append(int(match.group(1)))
        return sorted(found)

    @_busy_refused
    def _next_gen_id(self) -> int:
        with closing(self._conn()) as conn:
            row = conn.execute("SELECT MAX(gen_id) FROM generations").fetchone()
        recorded = int(row[0]) if row is not None and row[0] is not None else 0
        on_disk = self._disk_generation_numbers()
        return max(recorded, on_disk[-1] if on_disk else 0) + 1

    # ---- process staleness (C3) --------------------------------------------------

    def _own_record(self) -> dict[str, Any]:
        return {
            "pid": os.getpid(),
            "create_time": float(psutil.Process().create_time()),
            "boot_time": float(psutil.boot_time()),
            "owner": uuid.uuid4().hex,
        }

    def _liveness(self, record: dict[str, Any]) -> str:
        tolerance = self.settings.process_time_tolerance_sec
        try:
            pid = int(record["pid"])
            recorded_create = float(record["create_time"])
            recorded_boot = float(record["boot_time"])
        except (KeyError, TypeError, ValueError):
            return _DEAD
        if abs(self.probe.boot_time() - recorded_boot) > tolerance:
            return _DEAD
        try:
            created = self.probe.create_time(pid)
        except ProcessUnreadable:
            return _UNKNOWN
        if created is None or abs(created - recorded_create) > tolerance:
            return _DEAD
        return _ALIVE

    def _is_stale(self, record: dict[str, Any]) -> bool:
        return self._liveness(record) == _DEAD

    @staticmethod
    def _read_record(path: Path) -> dict[str, Any] | None:
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return doc if isinstance(doc, dict) else None

    # ---- commit lock (C3, realised by an OS file lock: PM ruling R-S3-1) ---------

    @staticmethod
    def _os_lock(fd: int) -> None:
        os.lseek(fd, _LOCK_BYTE_OFFSET, os.SEEK_SET)
        try:
            if os.name == "nt":
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.lseek(fd, 0, os.SEEK_SET)

    @staticmethod
    def _os_unlock(fd: int) -> None:
        try:
            os.lseek(fd, _LOCK_BYTE_OFFSET, os.SEEK_SET)
            if os.name == "nt":
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass

    @staticmethod
    def _read_fd_record(fd: int) -> dict[str, Any] | None:
        os.lseek(fd, 0, os.SEEK_SET)
        raw = os.read(fd, 1 << 16)
        if not raw.strip():
            return None
        try:
            doc = json.loads(raw.decode("utf-8"))
        except ValueError:
            return {}
        return doc if isinstance(doc, dict) else {}

    @_store_boundary
    def lock_holder(self) -> dict[str, Any] | None:
        """The record written by the current holder (for reports); the OS lock, not this file, decides who holds."""
        return self._read_record(self.lock_path)

    def _try_lock(self) -> _HeldLock | None:
        try:
            fd = os.open(self.lock_path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0))
        except PermissionError:
            return None
        try:
            self._os_lock(fd)
        except OSError:
            os.close(fd)
            return None
        try:
            previous = self._read_fd_record(fd)
            record = self._own_record()
            os.ftruncate(fd, 0)
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(fd, json.dumps(record).encode("utf-8"))
            os.fsync(fd)
            if previous is not None and self._is_stale(previous):
                self._takeovers += 1
                self._audit(
                    "knowledge_lock_takeover",
                    "KNW-LOCK-02",
                    previous_pid=int(previous["pid"]) if "pid" in previous else -1,
                )
            return _HeldLock(record, fd)
        except BaseException:
            self._os_unlock(fd)
            os.close(fd)
            raise

    def _acquire_lock(self) -> _HeldLock:
        deadline = time.monotonic() + self.settings.commit_lock_wait_sec
        while True:
            held = self._try_lock()
            if held is not None:
                return held
            if time.monotonic() >= deadline:
                raise StoreRefusedError(_MSG_LOCK_BUSY)
            time.sleep(self._poll_seconds())

    def _close_lock(self, held: _HeldLock, *, clear_record: bool) -> None:
        fd, held.fd = held.fd, None
        if fd is None:
            return
        if clear_record:
            try:
                os.ftruncate(fd, 0)
            except OSError:
                pass
        self._os_unlock(fd)
        os.close(fd)

    def _release_lock(self, held: _HeldLock) -> None:
        self._close_lock(held, clear_record=True)

    def _audit_lock_cleanup_failure(self, held: _HeldLock, error: BaseException) -> None:
        try:
            self._audit(
                "knowledge_lock_cleanup_failed",
                "KNW-LOCK-CLEANUP-01",
                committed=held.committed,
                error_type=type(error).__name__,
            )
        except Exception:
            pass

    def _drop_lock_unreleased(self, held: _HeldLock) -> None:
        self._close_lock(held, clear_record=False)

    def _lock_still_mine(self, held: _HeldLock) -> bool:
        if not isinstance(held, _HeldLock) or held.fd is None:
            return False
        try:
            mine = os.fstat(held.fd)
            there = os.stat(self.lock_path)
        except OSError:
            return False
        return (mine.st_dev, mine.st_ino) == (there.st_dev, there.st_ino)

    @contextmanager
    def commit_lock(self) -> Iterator[_HeldLock]:
        held = self._acquire_lock()
        try:
            yield held
        except SimulatedKill:
            self._drop_lock_unreleased(held)
            raise
        except BaseException as body_error:
            try:
                self._release_lock(held)
            except Exception as cleanup_error:
                self._audit_lock_cleanup_failure(held, cleanup_error)
                if held.committed:
                    raise StoreRefusedError(_MSG_POST_COMMIT) from body_error
                raise body_error
            if held.committed:
                raise StoreRefusedError(_MSG_POST_COMMIT) from body_error
            raise
        else:
            try:
                self._release_lock(held)
            except Exception as exc:
                self._audit_lock_cleanup_failure(held, exc)
                if held.committed:
                    raise StoreRefusedError(_MSG_POST_COMMIT) from exc
                raise

    @contextmanager
    def coordination_lock(self) -> Iterator[None]:
        """Cross-process lock shared by source builds, refresh publication, and connection changes."""
        key = str(self.operation_lock_path.resolve())
        with _OPERATION_LOCKS_GUARD:
            local_lock = _OPERATION_LOCKS.setdefault(key, threading.RLock())
        with local_lock:
            depths = getattr(_OPERATION_DEPTH, "paths", None)
            if depths is None:
                depths = {}
                _OPERATION_DEPTH.paths = depths
            if depths.get(key, 0):
                depths[key] += 1
                try:
                    yield
                finally:
                    depths[key] -= 1
                return
            try:
                fd = os.open(self.operation_lock_path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0))
            except OSError as exc:
                raise StoreRefusedError(_MSG_LOCK_BUSY) from exc
            deadline = time.monotonic() + self.settings.commit_lock_wait_sec
            while True:
                try:
                    self._os_lock(fd)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        os.close(fd)
                        raise StoreRefusedError(_MSG_LOCK_BUSY)
                    time.sleep(self._poll_seconds())
            depths[key] = 1
            try:
                yield
            finally:
                depths.pop(key, None)
                self._os_unlock(fd)
                os.close(fd)

    # ---- file helpers ------------------------------------------------------------

    def _replace_with_retry(self, src: Path, dst: Path) -> None:
        for attempt in range(self.settings.rename_retry_count + 1):
            try:
                self._replace(src, dst)
                return
            except PermissionError:
                if attempt < self.settings.rename_retry_count:
                    time.sleep(self._poll_seconds())
        raise StoreRefusedError(_MSG_RENAME_BLOCKED)

    def _write_file(self, path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_dir = self.staging_root / _TMP_DIR_NAME
        tmp_dir.mkdir(parents=True, exist_ok=True)
        tmp = tmp_dir / uuid.uuid4().hex
        with tmp.open("wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        self._replace_with_retry(tmp, path)

    @staticmethod
    def _fsync_dir(path: Path) -> str:
        try:
            fd = os.open(path, os.O_RDONLY)
        except OSError:
            return _SQL_UNSUPPORTED
        try:
            os.fsync(fd)
        except OSError:
            return _SQL_UNSUPPORTED
        finally:
            os.close(fd)
        return _SQL_OK

    def _check_build_time(self, started_at: float | None) -> None:
        if started_at is None:
            return
        limit = timedelta(hours=self.settings.max_build_hours).total_seconds()
        if self._clock() - started_at > limit:
            self._audit("knowledge_build_timeout", "KNW-BUILD-01", max_build_hours=self.settings.max_build_hours)
            raise StoreRefusedError(_MSG_BUILD_TIMEOUT)

    def _remove_tree(self, path: Path) -> None:
        shutil.rmtree(path, ignore_errors=False)

    # ---- verification ------------------------------------------------------------

    @_store_boundary
    def verify_generation(self, gen_id: int) -> VerifyResult:
        folder = self.gen_dir(gen_id)
        with closing(self._conn()) as conn:
            row = conn.execute("SELECT manifest_sha256 FROM generations WHERE gen_id = ?", (gen_id,)).fetchone()
        return self._verify_folder(folder, str(row[0]) if row is not None else None)

    def _verify_folder(self, folder: Path, expected_manifest_sha: str | None) -> VerifyResult:
        problems: list[str] = []
        manifest_path = folder / MANIFEST_NAME
        if not folder.is_dir() or not manifest_path.is_file():
            return VerifyResult(False, [MANIFEST_NAME])
        if expected_manifest_sha is None or _sha256_file(manifest_path) != expected_manifest_sha:
            problems.append(MANIFEST_NAME)
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            listed = dict(manifest["files"])
        except (OSError, ValueError, KeyError, TypeError):
            return VerifyResult(False, problems or [MANIFEST_NAME])
        present = {
            p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()
        } - {MANIFEST_NAME}
        for name, digest in sorted(listed.items()):
            path = folder / name
            if not path.is_file():
                problems.append(name)
            elif _sha256_file(path) != digest:
                problems.append(name)
        for extra in sorted(present - set(listed)):
            problems.append(extra)
        return VerifyResult(not problems, problems)

    # ---- publish (A3: six numbered steps) ---------------------------------------

    @_store_boundary
    def publish_items(
        self,
        items: list[km.KnowledgeItem],
        *,
        watermarks: dict[str, str] | None = None,
        build_started_at: float | None = None,
        hidden_names: Collection[str] | None = None,
        files: Mapping[str, bytes] | None = None,
        expected_generation: int | None = None,
        keep_active_files: bool = False,
    ) -> PublishResult:
        """`keep_active_files`: every file of the active generation that `files` does not replace is carried into the new one, read
        under the commit lock (with `expected_generation`, checked under the same lock first); the watermarks are the active ones,
        updated by `watermarks`.
        `hidden_names` redacts the item id in a refusal message; left out (None), the id is hidden altogether (fail closed).
        `files`: extra named files of the same generation (e.g. the discovery snapshot); names are checked like every payload name.
        `expected_generation`: the generation the caller read; another one active at commit time (checked under the commit lock)
        refuses with MSG-SEC-13 and changes nothing, so a concurrent build or confirmation is never overwritten."""
        from autorag.engine import knowledge_import as ki  # late import: keeps the store free of the import module's load cost

        def carry(previous: list[km.KnowledgeItem]) -> list[km.KnowledgeItem]:
            if expected_generation is not None and self.active_generation() != expected_generation:
                raise StoreRefusedError(_MSG_CHANGED_MEANWHILE)
            try:
                carried = ki.carry_admin_items(previous, items)
            except ki.AdminIdClash as clash:
                raise StoreRefusedError(_MSG_ADMIN_ID, item_id=_shown_id(clash.item_id, hidden_names)) from None
            seen: set[str] = set()
            for item in carried:
                if item.item_id in seen:
                    raise StoreRefusedError(_MSG_DUPLICATE_ITEM_ID, item_id=_shown_id(item.item_id, hidden_names))
                seen.add(item.item_id)
            return ki.mark_admin_conflicts(carried)

        extra = dict(files or {})
        carried_large: dict[str, Path] = {}
        if keep_active_files and (active := self.active_generation()) is not None:
            carried_large = {name: self.gen_dir(active) / name for name in self.active_file_names()
                             if name in _LARGE_FILES and name not in extra}
        if any(name.lower() == ITEMS_FILE_NAME.lower() or not isinstance(data, bytes) for name, data in extra.items()):
            raise StoreRefusedError(_MSG_BAD_NAME)
        merge = None
        if keep_active_files:
            def merge(
                _existing: list[km.KnowledgeItem], existing_marks: dict[str, str], read_active_file: Callable[[str], bytes | None],
            ) -> tuple[dict[str, list[km.KnowledgeItem] | bytes], dict[str, str]]:
                if expected_generation is not None and self.active_generation() != expected_generation:
                    raise StoreRefusedError(_MSG_CHANGED_MEANWHILE)
                kept: dict[str, list[km.KnowledgeItem] | bytes] = {}
                for name in self.active_file_names():
                    if name in extra or name in carried_large:
                        continue
                    data = read_active_file(name)
                    if data is not None:
                        kept[name] = data
                return {**kept, **extra, ITEMS_FILE_NAME: items}, {**existing_marks, **(watermarks or {})}
        return self.publish({ITEMS_FILE_NAME: items, **extra}, watermarks=watermarks, build_started_at=build_started_at, _carry=carry,
                            _merge=merge, streamed=carried_large)

    def is_derived(self, name: str) -> bool:
        """A file this store calculates itself from a new generation."""
        return name == _LAYER_NAME

    def active_file_names(self) -> tuple[str, ...]:
        """The files the active generation lists, without the manifest and the items file (empty when nothing is published).
        Read under the commit lock by every publisher that carries files, so a newer generation can not slip in between."""
        active = self.active_generation()
        if active is None:
            return ()
        listed = json.loads((self.gen_dir(active) / MANIFEST_NAME).read_text(encoding="utf-8")).get("files", {})
        return tuple(sorted(str(n) for n in listed if str(n) not in (MANIFEST_NAME, ITEMS_FILE_NAME)))

    def _active_items(self) -> list[km.KnowledgeItem]:
        if self.active_generation() is None:
            return []
        with self.reader() as reader:
            return reader.read_items()

    @_store_boundary
    def publish(
        self,
        payload: dict[str, list[km.KnowledgeItem] | bytes],
        *,
        watermarks: dict[str, str] | None = None,
        build_started_at: float | None = None,
        _carry: Callable[[list[km.KnowledgeItem]], list[km.KnowledgeItem]] | None = None,
        _merge: Callable[
            [list[km.KnowledgeItem], dict[str, str], Callable[[str], bytes | None]],
            tuple[dict[str, list[km.KnowledgeItem] | bytes], dict[str, str]],
        ] | None = None,
        _before_commit: Callable[[], bool] | None = None,
        source_cursors: list[Any] | tuple[Any, ...] | None = None,
        run_id: str | None = None,
        streamed: Mapping[str, Path] | None = None,
    ) -> PublishResult:
        """`streamed`: large files of the generation, copied from disk and never held in memory. One that can not be
        written stops the publish; the active generation stays."""
        result: PublishResult
        large = dict(streamed or {})
        if _merge is None:
            self._check_payload_names([*payload, *large])
        with self.commit_lock() as lock:
            self._kill_point(_STEP_LOCK)
            self._check_build_time(build_started_at)
            if run_id is not None:
                with closing(self._conn()) as conn:
                    conn.execute(
                        "CREATE TABLE IF NOT EXISTS refresh_run_generations(run_id TEXT PRIMARY KEY, gen_id INTEGER NOT NULL)"
                    )
                    row = conn.execute(
                        "SELECT r.state, g.gen_id FROM refresh_runs r "
                        "LEFT JOIN refresh_run_generations g ON g.run_id = r.run_id "
                        "WHERE r.run_id = ?",
                        (run_id,),
                    ).fetchone()
                    if row is not None and str(row[0]) == "succeeded":
                        existing_gen = int(row[1]) if row[1] is not None else self.active_generation()
                        if existing_gen is not None:
                            folder = self.gen_dir(existing_gen)
                            manifest = json.loads((folder / MANIFEST_NAME).read_text(encoding="utf-8"))
                            self._audit("knowledge_publish_idempotent_replay", "KNW-PUBLISH-REPLAY-01", gen_id=existing_gen, run_id=run_id)
                            return PublishResult(
                                existing_gen,
                                hashlib.sha256((folder / MANIFEST_NAME).read_bytes()).hexdigest(),
                                sorted(manifest["files"]),
                            )
            if _merge is not None:
                active_for_merge = self.active_generation()
                existing_items = self._active_items()
                existing_marks = self.watermarks(active_for_merge) if active_for_merge is not None else {}

                def _read_active_file(name: str) -> bytes | None:
                    if active_for_merge is None:
                        return None
                    gen_folder = self.gen_dir(active_for_merge)
                    manifest_path = gen_folder / MANIFEST_NAME
                    listed: dict[str, Any] = {}
                    if manifest_path.is_file():
                        listed = json.loads(manifest_path.read_text(encoding="utf-8")).get("files", {})
                    path = gen_folder / name
                    if name in listed:
                        if not path.is_file():
                            raise StoreRefusedError(_MSG_PRIVACY)
                        return path.read_bytes()
                    return path.read_bytes() if path.is_file() else None

                payload, watermarks = _merge(existing_items, existing_marks, _read_active_file)
                self._check_payload_names([*payload, *large])
            if _carry is not None:
                payload = {**payload, ITEMS_FILE_NAME: _carry(self._active_items())}
            active = self.active_generation()
            requested_items = payload.get(ITEMS_FILE_NAME)
            if active is not None and isinstance(requested_items, list):
                current_items = self._active_items()
                same_items = items_to_bytes([i.model_copy(update={"version": 0}) for i in requested_items]) == items_to_bytes(
                    [i.model_copy(update={"version": 0}) for i in current_items]
                )
                current_marks = self.watermarks(active)
                same_marks = all(current_marks.get(k) == v for k, v in (watermarks or {}).items())
                if same_items and same_marks and set(payload) - {_LAYER_NAME} == {ITEMS_FILE_NAME} and not large and source_cursors is None and run_id is None:
                    folder = self.gen_dir(active)
                    manifest = json.loads((folder / MANIFEST_NAME).read_text(encoding="utf-8"))
                    self._audit("knowledge_publish_no_change", "KNW-PUBLISH-NO-CHANGE-01", gen_id=active)
                    return PublishResult(active, hashlib.sha256((folder / MANIFEST_NAME).read_bytes()).hexdigest(), sorted(manifest["files"]))
            gen_id = self._next_gen_id()
            staging = self.staging_root / uuid.uuid4().hex
            final = self.gen_dir(gen_id)
            recorded = False
            renamed = False
            try:
                staging.mkdir(parents=True)
                stamped = {
                    name: (
                        items_to_bytes([i.model_copy(update={"version": gen_id}) for i in body])
                        if not isinstance(body, bytes)
                        else body
                    )
                    for name, body in payload.items()
                }
                stamped.pop(_LAYER_NAME, None)  # a carried layer belongs to the generation before: made again below
                for name, data in stamped.items():
                    self._write_file(staging / name, data)
                files = {name: hashlib.sha256(data).hexdigest() for name, data in stamped.items()}
                for name, source in large.items():
                    target = staging / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(source, target)
                    with open(target, "rb+") as written:
                        os.fsync(written.fileno())
                    files[name] = _sha256_file(target)
                for name, data in self._derived(staging, gen_id, files).items():
                    self._write_file(staging / name, data)
                    files[name] = hashlib.sha256(data).hexdigest()
                self._kill_point(_STEP_STAGED)
                manifest_bytes = km.canonical_json(
                    {"schema_version": SCHEMA_VERSION, "gen_id": gen_id, "files": files}
                ).encode("utf-8")
                self._write_file(staging / MANIFEST_NAME, manifest_bytes)
                fsync_staging = self._fsync_dir(staging)
                self._kill_point(_STEP_MANIFEST)
                self._check_build_time(build_started_at)
                self._replace_with_retry(staging, final)
                renamed = True
                fsync_root = self._fsync_dir(self.root)
                self._kill_point(_STEP_RENAMED)
                manifest_sha = EngineDigest(hashlib.sha256(manifest_bytes).hexdigest())
                if not self._verify_folder(final, manifest_sha).ok:
                    raise StoreRefusedError(_MSG_INTEGRITY, generation=gen_id)
                if _before_commit is not None and not _before_commit():
                    raise StoreRefusedError(_MSG_REF_04)
                self._commit_meta(
                    gen_id,
                    manifest_sha,
                    watermarks or {},
                    lock,
                    {
                        "gen_id": gen_id,
                        "manifest_sha256": manifest_sha,
                        "file_count": len(files),
                        "dir_fsync": _SQL_OK if fsync_staging == _SQL_OK and fsync_root == _SQL_OK else _SQL_UNSUPPORTED,
                    },
                    source_cursors=source_cursors,
                    run_id=run_id,
                )
                lock.committed = True
                recorded = True
                self._kill_point(_STEP_META)
            except Exception:
                if staging.exists():
                    self._remove_tree(staging)
                if renamed and not recorded and final.exists():
                    self._remove_tree(final)
                self._drop_empty_staging_root()
                raise
            self._drop_empty_staging_root()
            result = PublishResult(gen_id=gen_id, manifest_sha256=manifest_sha, files=sorted(files))
        self._kill_point(_STEP_RELEASED)
        return result

    def _derived(self, staging: Path, gen_id: int, files: Mapping[str, str]) -> dict[str, bytes]:
        """Files calculated from the new generation itself (the knowledge layer). One that fails is left out: it never blocks
        a publish, and its reader calculates instead."""
        if self.derive is None:
            return {}
        try:
            return self.derive(staging, gen_id, files)
        except Exception:  # noqa: BLE001
            logging.getLogger(__name__).warning("derived_file_not_made", exc_info=True)
            return {}

    def _drop_empty_staging_root(self) -> None:
        try:
            (self.staging_root / _TMP_DIR_NAME).rmdir()
        except OSError:
            pass
        try:
            self.staging_root.rmdir()
        except OSError:
            pass

    def _check_payload_names(self, names: list[str]) -> None:
        seen: set[str] = set()
        for name in names:
            parts = name.split("/")
            bad = (
                any(part in ("", ".", "..") or part != part.rstrip(". ") for part in parts)
                or "\\" in name
                or ":" in name
                or parts[0].casefold() == _TMP_DIR_NAME.casefold()
                or name.lower() == MANIFEST_NAME.lower()
                or name.lower() in seen
            )
            if bad:
                raise StoreRefusedError(_MSG_BAD_NAME)
            seen.add(name.lower())
        for name in seen:
            parts = name.split("/")
            if any("/".join(parts[:cut]) in seen for cut in range(1, len(parts))):
                raise StoreRefusedError(_MSG_BAD_NAME)

    def _commit_meta(
        self,
        gen_id: int,
        manifest_sha: str,
        watermarks: dict[str, str],
        lock: _HeldLock,
        audit_details: dict[str, Any] | None = None,
        *,
        source_cursors: list[Any] | tuple[Any, ...] | None = None,
        run_id: str | None = None,
    ) -> None:
        now_iso = _now_iso()
        with self._txn(lock) as conn:
            parent = conn.execute("SELECT gen_id FROM active_generation WHERE id = 1").fetchone()
            conn.execute(
                "INSERT INTO generations(gen_id, manifest_sha256, committed_at, state) VALUES (?, ?, ?, ?)",
                (gen_id, manifest_sha, now_iso, _COMMITTED),
            )
            if parent is not None:
                conn.execute(
                    "INSERT INTO generation_watermarks(gen_id, source_key, watermark) "
                    "SELECT ?, source_key, watermark FROM generation_watermarks WHERE gen_id = ?",
                    (gen_id, int(parent[0])),
                )
            for source_key, mark in watermarks.items():
                conn.execute(
                    "INSERT OR REPLACE INTO generation_watermarks(gen_id, source_key, watermark) VALUES (?, ?, ?)",
                    (gen_id, source_key, mark),
                )
            if source_cursors is not None and run_id is not None:
                for cur in source_cursors:
                    conn.execute(
                        "INSERT OR REPLACE INTO source_cursors(source_id, cursor, watermark, updated_at, run_id) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (cur.source_id, cur.cursor, cur.watermark, now_iso, run_id),
                    )
            if run_id is not None:
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS refresh_run_generations(run_id TEXT PRIMARY KEY, gen_id INTEGER NOT NULL)"
                )
                conn.execute(
                    "INSERT OR REPLACE INTO refresh_runs(run_id, started_at, state) VALUES (?, ?, ?)",
                    (run_id, now_iso, "succeeded"),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO refresh_run_generations(run_id, gen_id) VALUES (?, ?)",
                    (run_id, gen_id),
                )
            conn.execute("INSERT OR REPLACE INTO active_generation(id, gen_id) VALUES (1, ?)", (gen_id,))
            self._audit_in(conn, "knowledge_publish", "KNW-PUBLISH-01", **(audit_details or {"gen_id": gen_id}))

    def _set_active(self, lock: _HeldLock, gen_id: int, kind: str, rule_id: str, **details: Any) -> None:
        with self._txn(lock) as conn:
            conn.execute("INSERT OR REPLACE INTO active_generation(id, gen_id) VALUES (1, ?)", (gen_id,))
            self._audit_in(conn, kind, rule_id, **details)
        lock.committed = True

    # ---- readers and pins (B4) ---------------------------------------------------

    @contextmanager
    @_store_boundary
    def reader(self) -> Iterator[Reader]:
        session, gen_id = self._pin_or_refuse(None)
        with self._release_pin(session):
            yield Reader(self, gen_id)

    @contextmanager
    @_store_boundary
    def reader_for(self, gen_id: int) -> Iterator[Reader]:
        session, pinned = self._pin_or_refuse(gen_id)
        with self._release_pin(session):
            yield Reader(self, pinned)

    @_store_boundary
    def _pin_or_refuse(self, wanted: int | None) -> tuple[str, int]:
        return self._pin(wanted)

    def _pin(self, wanted: int | None) -> tuple[str, int]:
        session = uuid.uuid4().hex
        own = self._own_record()
        with closing(self._conn()) as conn:
            try:
                conn.execute("BEGIN IMMEDIATE")
                if wanted is None:
                    row = conn.execute("SELECT gen_id FROM active_generation WHERE id = 1").fetchone()
                    if row is None:
                        raise StoreRefusedError(_MSG_BACK_REFUSED, reason=get_message(_MSG_NO_EARLIER))
                    gen_id = int(row[0])
                else:
                    row = conn.execute(
                        "SELECT gen_id FROM generations WHERE gen_id = ? AND state = ?", (wanted, _COMMITTED)
                    ).fetchone()
                    if row is None:
                        raise StoreRefusedError(_MSG_BACK_REFUSED, reason=get_message(_MSG_NOT_LISTED))
                    gen_id = int(row[0])
                conn.execute(
                    "INSERT INTO reader_pins(gen_id, session_id, pid, create_time, boot_time, pinned_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (gen_id, session, own["pid"], own["create_time"], own["boot_time"], _now_iso()),
                )
                conn.execute("COMMIT")
            except sqlite3.OperationalError as exc:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                    raise StoreRefusedError(_MSG_LOCK_BUSY) from exc
                raise
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
        return session, gen_id

    @contextmanager
    def _release_pin(self, session: str) -> Iterator[None]:
        """Drop the pin when the body ends; a refused drop never hides the body's own error (the stale sweep clears the pin)."""
        try:
            yield
        except BaseException:
            try:
                self._unpin(session)
            except StoreRefusedError:
                try:
                    self._audit("knowledge_pin_release_refused", "KNW-PIN-02", unpin_refused=1)
                except Exception:
                    # Cleanup and its audit are best-effort; never hide the caller's failure.
                    pass
            raise
        self._unpin(session)

    @_store_boundary
    def _unpin(self, session: str) -> None:
        try:
            with closing(self._conn()) as conn:
                conn.execute("DELETE FROM reader_pins WHERE session_id = ?", (session,))
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                raise StoreRefusedError(_MSG_LOCK_BUSY) from exc
            raise

    def _clear_stale_pins(self) -> int:
        cleared = 0
        try:
            with closing(self._conn()) as conn:
                rows = conn.execute("SELECT session_id, gen_id, pid, create_time, boot_time FROM reader_pins").fetchall()
                for session, gen_id, pid, created, boot in rows:
                    record = {"pid": pid, "create_time": created, "boot_time": boot}
                    if self._liveness(record) == _DEAD:
                        conn.execute("DELETE FROM reader_pins WHERE session_id = ?", (session,))
                        cleared += 1
                        self._audit("knowledge_pin_cleared", "KNW-PIN-01", gen_id=int(gen_id), previous_pid=int(pid))
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                raise StoreRefusedError(_MSG_LOCK_BUSY) from exc
            raise
        return cleared

    @_busy_refused
    def _pinned_generations(self) -> set[int]:
        with closing(self._conn()) as conn:
            rows = conn.execute("SELECT DISTINCT gen_id FROM reader_pins").fetchall()
        return {int(r[0]) for r in rows}

    # ---- rollback, roll-forward, gc ----------------------------------------------

    def _refuse_generation(self, gen_id: int, problems: list[str]) -> None:
        self._audit("knowledge_generation_refused", "KNW-VERIFY-01", gen_id=gen_id, problem_count=len(problems))

    @_store_boundary
    def rollback(self) -> SwitchResult:
        with self.commit_lock() as lock:
            current = self.active_generation()
            if current is None:
                raise StoreRefusedError(_MSG_BACK_REFUSED, reason=get_message(_MSG_NO_EARLIER))
            older = [g for g in self.generation_ids() if g < current]
            if not older:
                raise StoreRefusedError(_MSG_BACK_REFUSED, reason=get_message(_MSG_NO_EARLIER))
            skipped: list[int] = []
            for candidate in sorted(older, reverse=True):
                check = self.verify_generation(candidate)
                if check.ok:
                    self._set_active(
                        lock,
                        candidate,
                        "knowledge_rollback",
                        "KNW-ROLLBACK-01",
                        from_gen=current,
                        to_gen=candidate,
                        skipped=skipped,
                    )
                    return SwitchResult(current, candidate, skipped)
                skipped.append(candidate)
                self._refuse_generation(candidate, check.problems)
            raise StoreRefusedError(_MSG_BACK_REFUSED, reason=get_message(_MSG_NONE_VERIFIES))

    @_store_boundary
    def activate(self, gen_id: int) -> SwitchResult:
        with self.commit_lock() as lock:
            if gen_id not in self.generation_ids():
                raise StoreRefusedError(_MSG_BACK_REFUSED, reason=get_message(_MSG_NOT_LISTED))
            check = self.verify_generation(gen_id)
            if not check.ok:
                self._refuse_generation(gen_id, check.problems)
                raise StoreRefusedError(_MSG_INTEGRITY, generation=gen_id)
            current = self.active_generation()
            self._set_active(lock, gen_id, "knowledge_activate", "KNW-ROLLFWD-01", from_gen=current, to_gen=gen_id)
            return SwitchResult(current, gen_id)

    def _delete_folder(self, gen_id: int) -> bool:
        folder = self.gen_dir(gen_id)
        if not folder.exists():
            return True
        try:
            self._remove_tree(folder)
        except OSError:
            self._audit("knowledge_gc_delete_failed", "KNW-GC-02", gen_id=gen_id)
            return False
        return True

    @_busy_refused
    def _retry_marked_folders(self) -> None:
        with closing(self._conn()) as conn:
            rows = conn.execute("SELECT gen_id FROM generations WHERE state = ? ORDER BY gen_id", (_DELETED,)).fetchall()
        for (gen_id,) in rows:
            if self.gen_dir(int(gen_id)).exists() and self._delete_folder(int(gen_id)):
                self._audit("knowledge_gc_retried", "KNW-GC-03", gen_id=int(gen_id))

    @_store_boundary
    def gc(self) -> list[int]:
        deleted: list[int] = []
        with self.commit_lock() as lock:
            self._clear_stale_pins()
            self._retry_marked_folders()
            committed = self.generation_ids()
            active = self.active_generation()
            keep = set(sorted(committed, reverse=True)[: self.settings.versions_to_keep])
            if active is not None:
                keep.add(active)
                older = [g for g in committed if g < active]
                if older:
                    keep.add(max(older))
            keep |= self._pinned_generations()
            for gen_id in committed:
                if gen_id in keep:
                    continue
                if self.gc_hook is not None:
                    self.gc_hook(gen_id)
                marked = False
                with self._txn(lock) as conn:
                    pinned = conn.execute("SELECT 1 FROM reader_pins WHERE gen_id = ?", (gen_id,)).fetchone()
                    if pinned is None:
                        conn.execute(
                            "UPDATE generations SET state = ? WHERE gen_id = ? AND state = ?",
                            (_DELETED, gen_id, _COMMITTED),
                        )
                        self._audit_in(conn, "knowledge_gc_deleted", "KNW-GC-01", gen_id=gen_id)
                        marked = True
                if marked:
                    deleted.append(gen_id)
                    self._delete_folder(gen_id)
        return deleted

    # ---- startup sweep -----------------------------------------------------------

    @_store_boundary
    def recover(self) -> RecoveryReport:
        report = RecoveryReport()
        takeovers_before = self._takeovers
        with self.commit_lock() as lock:
            report.lock_takeovers = self._takeovers - takeovers_before
            for folder in self.staging_dirs():
                count = _count_files(folder)
                self._remove_tree(folder)
                report.staging_deleted += 1
                self._audit("knowledge_staging_deleted", "KNW-STAGING-01", file_count=count)
            shutil.rmtree(self.staging_root / _TMP_DIR_NAME, ignore_errors=True)
            self._drop_empty_staging_root()
            self._retry_marked_folders()
            self._finish_orphans(report, lock)
            report.pins_cleared = self._clear_stale_pins()
            self._verify_active(report, lock)
        return report

    @_busy_refused
    def _finish_orphans(self, report: RecoveryReport, lock: _HeldLock) -> None:
        with closing(self._conn()) as conn:
            recorded = {int(r[0]) for r in conn.execute("SELECT gen_id FROM generations").fetchall()}
            intents = {int(r[0]) for r in conn.execute("SELECT gen_id FROM orphan_intents").fetchall()}
        for number in sorted(intents):
            if number not in recorded and self.gen_dir(number).exists():
                self._remove_tree(self.gen_dir(number))
                report.orphans_deleted.append(number)
            self._drop_intent(number)
        for number in self._disk_generation_numbers():
            if number in recorded or number in intents:
                continue
            folder = self.gen_dir(number)
            count = _count_files(folder)
            with self._txn(lock) as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO orphan_intents(gen_id, file_count, recorded_at) VALUES (?, ?, ?)",
                    (number, count, _now_iso()),
                )
                self._audit_in(conn, "knowledge_orphan_deleted", "KNW-ORPH-01", gen_id=number, file_count=count)
            self._remove_tree(folder)
            report.orphans_deleted.append(number)
            self._drop_intent(number)

    @_busy_refused
    def _drop_intent(self, number: int) -> None:
        with closing(self._conn()) as conn:
            conn.execute("DELETE FROM orphan_intents WHERE gen_id = ?", (number,))

    def _verify_active(self, report: RecoveryReport, lock: _HeldLock) -> None:
        current = self.active_generation()
        if current is None:
            return
        check = self.verify_generation(current)
        if check.ok:
            return
        report.refused.append(current)
        self._refuse_generation(current, check.problems)
        for candidate in sorted((g for g in self.generation_ids() if g < current), reverse=True):
            attempt = self.verify_generation(candidate)
            if attempt.ok:
                self._set_active(
                    lock, candidate, "knowledge_active_fallback", "KNW-VERIFY-02", from_gen=current, to_gen=candidate
                )
                report.fell_back_to = candidate
                return
            report.refused.append(candidate)
            self._refuse_generation(candidate, attempt.problems)
        raise StoreRefusedError(_MSG_NONE_USABLE)
