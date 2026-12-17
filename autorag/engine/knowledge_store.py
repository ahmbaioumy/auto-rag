"""Versioned knowledge store: staging -> v<NNN> generations, manifest last, one sqlite meta transaction, commit lock, reader pins."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import time
import uuid
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

import psutil

from autorag.engine import knowledge_model as km
from autorag.engine.audit import AuditStore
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
_STALE_SUFFIX = ".stale-"
_TMP_SUFFIX = ".tmp"

_MSG_NONE_USABLE = "MSG-KNW-46"
_MSG_LOCK_LOST = "MSG-KNW-47"
_MSG_BAD_NAME = "MSG-KNW-48"
_MSG_BACK_REFUSED = "MSG-KNW-06"
_MSG_STORE_VERSION = "MSG-KNW-07"
_MSG_LOCK_BUSY = "MSG-KNW-39"
_MSG_INTEGRITY = "MSG-KNW-40"
_MSG_NO_EARLIER = "MSG-KNW-41"
_MSG_NONE_VERIFIES = "MSG-KNW-42"
_MSG_BUILD_TIMEOUT = "MSG-KNW-43"
_MSG_RENAME_BLOCKED = "MSG-KNW-44"
_MSG_NOT_LISTED = "MSG-KNW-45"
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


class StoreRefusedError(Exception):
    """A store action was refused with a plain-language message (MSG-KNW-*); the saved knowledge is unchanged."""

    def __init__(self, message_id: str, **fields: Any) -> None:
        self.message_id = message_id
        super().__init__(get_message(message_id, **fields))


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


class ProcessProbe:
    """Reads process facts; replaceable in tests."""

    def boot_time(self) -> float:
        return float(psutil.boot_time())

    def create_time(self, pid: int) -> float | None:
        try:
            return float(psutil.Process(pid).create_time())
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            return None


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


class Reader:
    """One pinned generation; every read comes from that generation only."""

    def __init__(self, store: "KnowledgeStore", gen_id: int) -> None:
        self._store = store
        self.gen_id = gen_id

    def read_file(self, name: str) -> bytes:
        return (self._store.gen_dir(self.gen_id) / name).read_bytes()

    def read_items(self) -> list[km.KnowledgeItem]:
        docs = json.loads(self.read_file(ITEMS_FILE_NAME).decode("utf-8"))
        return [km.KnowledgeItem.model_validate(doc) for doc in docs]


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


class KnowledgeStore:
    def __init__(
        self,
        settings: StoreSettings,
        *,
        probe: ProcessProbe | None = None,
        replace_fn: Callable[[Any, Any], None] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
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
        self.staging_root = self.root / STAGING_DIR_NAME
        self._takeovers = 0
        self.root.mkdir(parents=True, exist_ok=True)
        self._local_ip = str(ConfigService().safety_floor("network.engine_host"))
        self._no_port = int(get_engine_setting("audit", "sentinel_no_port"))
        self.audit_store = AuditStore(self.meta_path)
        self._init_meta()

    # ---- paths and small helpers -------------------------------------------------

    def gen_dir(self, gen_id: int) -> Path:
        return self.root / _GEN_DIR_FORMAT.format(gen_id)

    def _poll_seconds(self) -> float:
        return self.settings.rename_retry_wait_ms / 1000.0

    def _kill_point(self, step: int) -> None:
        if self.kill_hook is not None:
            self.kill_hook(step)

    def _audit(self, kind: str, rule_id: str, **details: Any) -> None:
        self.audit_store.record_event(
            kind=kind,
            rule_id=rule_id,
            pid=os.getpid(),
            protocol="SQLITE",
            remote_ip=self._local_ip,
            remote_port=self._no_port,
            details=details,
        )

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
    def _txn(self, lock: dict[str, Any] | None) -> Iterator[sqlite3.Connection]:
        """One meta transaction; the commit lock is re-checked inside it, and the audit chain shares it."""
        with closing(self._conn()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                if lock is not None and not self._lock_still_mine(lock):
                    raise StoreRefusedError(_MSG_LOCK_LOST)
                yield conn
                self._txn_point()
                conn.execute("COMMIT")
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise

    def audit_events(self) -> list[dict[str, Any]]:
        with closing(sqlite3.connect(self.audit_store.db_path)) as conn:
            rows = conn.execute("SELECT * FROM audit_events ORDER BY id ASC").fetchall()
        return [{"kind": str(row[2]), "rule_id": str(row[3]), "details": json.loads(row[8])} for row in rows]

    def verify_audit_chain(self) -> bool:
        return self.audit_store.verify_chain()

    def _conn(self) -> sqlite3.Connection:
        return sqlite3.connect(self.meta_path, timeout=self.settings.commit_lock_wait_sec, isolation_level=None)

    # ---- meta schema and version -------------------------------------------------

    def _init_meta(self) -> None:
        with closing(self._conn()) as conn:
            has_info = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='store_info'").fetchone()
            if has_info is not None:
                row = conn.execute("SELECT value FROM store_info WHERE key='schema_version'").fetchone()
                found = str(row[0]) if row is not None else ""
                if found != str(SCHEMA_VERSION):
                    raise StoreRefusedError(_MSG_STORE_VERSION, store_version=found)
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
                "CREATE TABLE IF NOT EXISTS refresh_checkpoints(run_id TEXT NOT NULL, step TEXT NOT NULL, "
                "saved_at TEXT NOT NULL, PRIMARY KEY(run_id, step))"
            )
            conn.execute("INSERT INTO store_info(key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
            conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            conn.execute("COMMIT")

    # ---- generation queries ------------------------------------------------------

    def active_generation(self) -> int | None:
        with closing(self._conn()) as conn:
            row = conn.execute("SELECT gen_id FROM active_generation WHERE id = 1").fetchone()
        return int(row[0]) if row is not None else None

    def generation_ids(self) -> list[int]:
        with closing(self._conn()) as conn:
            rows = conn.execute("SELECT gen_id FROM generations WHERE state = ? ORDER BY gen_id", (_COMMITTED,)).fetchall()
        return [int(r[0]) for r in rows]

    def watermarks(self, gen_id: int) -> dict[str, str]:
        with closing(self._conn()) as conn:
            rows = conn.execute("SELECT source_key, watermark FROM generation_watermarks WHERE gen_id = ?", (gen_id,)).fetchall()
        return {str(k): str(v) for k, v in rows}

    def staging_dirs(self) -> list[Path]:
        if not self.staging_root.is_dir():
            return []
        return sorted(p for p in self.staging_root.iterdir() if p.is_dir())

    def _disk_generation_numbers(self) -> list[int]:
        found: list[int] = []
        for path in self.root.iterdir():
            match = _GEN_DIR_RE.match(path.name)
            if match and path.is_dir():
                found.append(int(match.group(1)))
        return sorted(found)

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

    def _is_stale(self, record: dict[str, Any]) -> bool:
        tolerance = self.settings.process_time_tolerance_sec
        try:
            pid = int(record["pid"])
            recorded_create = float(record["create_time"])
            recorded_boot = float(record["boot_time"])
        except (KeyError, TypeError, ValueError):
            return True
        created = self.probe.create_time(pid)
        if created is None:
            return True
        if abs(created - recorded_create) > tolerance:
            return True
        return abs(self.probe.boot_time() - recorded_boot) > tolerance

    @staticmethod
    def _read_record(path: Path) -> dict[str, Any] | None:
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return doc if isinstance(doc, dict) else None

    # ---- commit lock (C3) --------------------------------------------------------

    def _try_create_lock(self, record: dict[str, Any]) -> bool:
        try:
            fd = os.open(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except (FileExistsError, PermissionError):
            return False
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(record))
            handle.flush()
            os.fsync(handle.fileno())
        return True

    def _lock_is_stale(self) -> bool | None:
        """True stale, False live, None when the lock file is gone."""
        if not self.lock_path.exists():
            return None
        record = self._read_record(self.lock_path)
        if record is None:
            try:
                age = time.time() - self.lock_path.stat().st_mtime
            except OSError:
                return None
            return age > self.settings.process_time_tolerance_sec
        return self._is_stale(record)

    def _try_takeover(self) -> bool:
        """Atomic takeover of a stale lock; True when the caller should try to create the lock now."""
        stale = self._lock_is_stale()
        if stale is None:
            return True
        if not stale:
            return False
        parked = self.lock_path.with_name(f"{LOCK_FILE_NAME}{_STALE_SUFFIX}{uuid.uuid4().hex}")
        try:
            self._replace(self.lock_path, parked)
        except FileNotFoundError:
            return True
        except PermissionError:
            return False
        if not parked.exists():
            return True
        record = self._read_record(parked)
        still_stale = True if record is None else self._is_stale(record)
        if record is None:
            try:
                still_stale = time.time() - parked.stat().st_mtime > self.settings.process_time_tolerance_sec
            except OSError:
                still_stale = True
        if not still_stale:
            if not self._restore_parked(parked):
                self._audit(
                    "knowledge_lock_restore_failed",
                    "KNW-LOCK-03",
                    previous_pid=int(record["pid"]) if record is not None and "pid" in record else -1,
                )
            return False
        parked.unlink(missing_ok=True)
        self._takeovers += 1
        self._audit(
            "knowledge_lock_takeover",
            "KNW-LOCK-02",
            previous_pid=int(record["pid"]) if record is not None and "pid" in record else -1,
        )
        return True

    def _restore_parked(self, parked: Path) -> bool:
        """Put a wrongly parked live lock back only if its path is still free; never overwrite a newer lock."""
        try:
            try:
                os.link(parked, self.lock_path)
            except FileExistsError:
                parked.unlink(missing_ok=True)
                return False
            except FileNotFoundError:
                return True
            except OSError:
                data = parked.read_bytes()
                fd = os.open(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(fd, "wb") as handle:
                    handle.write(data)
                    handle.flush()
                    os.fsync(handle.fileno())
        except FileNotFoundError:
            return True
        except OSError:
            parked.unlink(missing_ok=True)
            return False
        parked.unlink(missing_ok=True)
        return True

    def _acquire_lock(self) -> dict[str, Any]:
        record = self._own_record()
        deadline = time.monotonic() + self.settings.commit_lock_wait_sec
        while True:
            if self._try_create_lock(record):
                return record
            if self._try_takeover():
                continue
            if time.monotonic() >= deadline:
                raise StoreRefusedError(_MSG_LOCK_BUSY)
            time.sleep(self._poll_seconds())

    def _release_lock(self, record: dict[str, Any]) -> None:
        current = self._read_record(self.lock_path)
        if current is not None and current.get("owner") == record["owner"]:
            self.lock_path.unlink(missing_ok=True)
        for parked in self.root.glob(f"{LOCK_FILE_NAME}{_STALE_SUFFIX}*"):
            parked_record = self._read_record(parked)
            if parked_record is not None and parked_record.get("owner") == record["owner"]:
                parked.unlink(missing_ok=True)

    def _lock_still_mine(self, record: dict[str, Any]) -> bool:
        current = self._read_record(self.lock_path)
        return current is not None and current.get("owner") == record["owner"]

    @contextmanager
    def commit_lock(self) -> Iterator[dict[str, Any]]:
        record = self._acquire_lock()
        try:
            yield record
        except SimulatedKill:
            raise
        except BaseException:
            self._release_lock(record)
            raise
        else:
            self._release_lock(record)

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
        tmp = path.with_name(path.name + _TMP_SUFFIX)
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

    def verify_generation(self, gen_id: int) -> VerifyResult:
        folder = self.gen_dir(gen_id)
        problems: list[str] = []
        manifest_path = folder / MANIFEST_NAME
        if not folder.is_dir() or not manifest_path.is_file():
            return VerifyResult(False, [MANIFEST_NAME])
        with closing(self._conn()) as conn:
            row = conn.execute("SELECT manifest_sha256 FROM generations WHERE gen_id = ?", (gen_id,)).fetchone()
        if row is None or _sha256_file(manifest_path) != str(row[0]):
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

    def publish_items(
        self,
        items: list[km.KnowledgeItem],
        *,
        watermarks: dict[str, str] | None = None,
        build_started_at: float | None = None,
    ) -> PublishResult:
        return self.publish({ITEMS_FILE_NAME: items}, watermarks=watermarks, build_started_at=build_started_at)

    def publish(
        self,
        payload: dict[str, list[km.KnowledgeItem] | bytes],
        *,
        watermarks: dict[str, str] | None = None,
        build_started_at: float | None = None,
    ) -> PublishResult:
        result: PublishResult
        self._check_payload_names(list(payload))
        with self.commit_lock() as lock:
            self._kill_point(_STEP_LOCK)
            self._check_build_time(build_started_at)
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
                for name, data in stamped.items():
                    self._write_file(staging / name, data)
                self._kill_point(_STEP_STAGED)
                files = {name: hashlib.sha256(data).hexdigest() for name, data in stamped.items()}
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
                manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()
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
                )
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

    def _drop_empty_staging_root(self) -> None:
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
        lock: dict[str, Any],
        audit_details: dict[str, Any] | None = None,
    ) -> None:
        with self._txn(lock) as conn:
            parent = conn.execute("SELECT gen_id FROM active_generation WHERE id = 1").fetchone()
            conn.execute(
                "INSERT INTO generations(gen_id, manifest_sha256, committed_at, state) VALUES (?, ?, ?, ?)",
                (gen_id, manifest_sha, _now_iso(), _COMMITTED),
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
            conn.execute("INSERT OR REPLACE INTO active_generation(id, gen_id) VALUES (1, ?)", (gen_id,))
            self._audit_in(conn, "knowledge_publish", "KNW-PUBLISH-01", **(audit_details or {"gen_id": gen_id}))

    def _set_active(self, lock: dict[str, Any], gen_id: int, kind: str, rule_id: str, **details: Any) -> None:
        with self._txn(lock) as conn:
            conn.execute("INSERT OR REPLACE INTO active_generation(id, gen_id) VALUES (1, ?)", (gen_id,))
            self._audit_in(conn, kind, rule_id, **details)

    # ---- readers and pins (B4) ---------------------------------------------------

    @contextmanager
    def reader(self) -> Iterator[Reader]:
        session, gen_id = self._pin(None)
        try:
            yield Reader(self, gen_id)
        finally:
            self._unpin(session)

    @contextmanager
    def reader_for(self, gen_id: int) -> Iterator[Reader]:
        session, pinned = self._pin(gen_id)
        try:
            yield Reader(self, pinned)
        finally:
            self._unpin(session)

    def _pin(self, wanted: int | None) -> tuple[str, int]:
        session = uuid.uuid4().hex
        own = self._own_record()
        with closing(self._conn()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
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
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        return session, gen_id

    def _unpin(self, session: str) -> None:
        with closing(self._conn()) as conn:
            conn.execute("DELETE FROM reader_pins WHERE session_id = ?", (session,))

    def _clear_stale_pins(self) -> int:
        cleared = 0
        with closing(self._conn()) as conn:
            rows = conn.execute("SELECT session_id, gen_id, pid, create_time, boot_time FROM reader_pins").fetchall()
            for session, gen_id, pid, created, boot in rows:
                record = {"pid": pid, "create_time": created, "boot_time": boot}
                if self._is_stale(record):
                    conn.execute("DELETE FROM reader_pins WHERE session_id = ?", (session,))
                    cleared += 1
                    self._audit("knowledge_pin_cleared", "KNW-PIN-01", gen_id=int(gen_id), previous_pid=int(pid))
        return cleared

    def _pinned_generations(self) -> set[int]:
        with closing(self._conn()) as conn:
            rows = conn.execute("SELECT DISTINCT gen_id FROM reader_pins").fetchall()
        return {int(r[0]) for r in rows}

    # ---- rollback, roll-forward, gc ----------------------------------------------

    def _refuse_generation(self, gen_id: int, problems: list[str]) -> None:
        self._audit("knowledge_generation_refused", "KNW-VERIFY-01", gen_id=gen_id, problem_count=len(problems))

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

    def _retry_marked_folders(self) -> None:
        with closing(self._conn()) as conn:
            rows = conn.execute("SELECT gen_id FROM generations WHERE state = ? ORDER BY gen_id", (_DELETED,)).fetchall()
        for (gen_id,) in rows:
            if self.gen_dir(int(gen_id)).exists() and self._delete_folder(int(gen_id)):
                self._audit("knowledge_gc_retried", "KNW-GC-03", gen_id=int(gen_id))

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

    def recover(self) -> RecoveryReport:
        report = RecoveryReport()
        takeovers_before = self._takeovers
        with self.commit_lock() as lock:
            report.lock_takeovers = self._takeovers - takeovers_before
            for leftover in self.root.glob(f"{LOCK_FILE_NAME}{_STALE_SUFFIX}*"):
                leftover.unlink(missing_ok=True)
            for folder in self.staging_dirs():
                count = _count_files(folder)
                self._remove_tree(folder)
                report.staging_deleted += 1
                self._audit("knowledge_staging_deleted", "KNW-STAGING-01", file_count=count)
            self._drop_empty_staging_root()
            self._retry_marked_folders()
            with closing(self._conn()) as conn:
                recorded = {int(r[0]) for r in conn.execute("SELECT gen_id FROM generations").fetchall()}
            for number in self._disk_generation_numbers():
                if number in recorded:
                    continue
                folder = self.gen_dir(number)
                count = _count_files(folder)
                self._remove_tree(folder)
                report.orphans_deleted.append(number)
                self._audit("knowledge_orphan_deleted", "KNW-ORPH-01", gen_id=number, file_count=count)
            report.pins_cleared = self._clear_stale_pins()
            self._verify_active(report, lock)
        return report

    def _verify_active(self, report: RecoveryReport, lock: dict[str, Any]) -> None:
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
