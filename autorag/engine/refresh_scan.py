"""Hash-only streaming comparison of the permitted content of a table."""

from __future__ import annotations

import shutil
import sqlite3
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any


_STAGING_DIR = "refresh-scan-staging"
_DB_NAME = "scan.sqlite"
_HEX = frozenset("0123456789abcdef")


def _require_fingerprint(value: str) -> str:
    if type(value) is not str or len(value) != 64 or not set(value) <= _HEX:
        raise ValueError("refresh_fingerprint_required")
    return value


def clear_scan_staging(data_root: str | Path) -> None:
    """Remove this app's previous scan staging folder, including a folder left by process termination."""
    root = Path(data_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    staging = root / _STAGING_DIR
    if staging.is_symlink():
        staging.unlink()
    elif staging.exists():
        resolved = staging.resolve()
        if resolved.parent != root:
            raise ValueError("refresh_staging_outside_data_root")
        shutil.rmtree(staging)


@dataclass(frozen=True)
class ScanResult:
    inserted: tuple[str, ...] = ()
    changed: tuple[str, ...] = ()
    deleted: tuple[str, ...] = ()
    changed_months: tuple[str, ...] = ()
    added: Counter | None = None
    removed: Counter | None = None


@dataclass(frozen=True)
class ScanSummary:
    inserted_count: int
    changed_count: int
    deleted_count: int
    changed_months: tuple[str, ...]


def _stage(data_root: str | Path) -> tuple[Path, Path]:
    clear_scan_staging(data_root)
    folder = Path(data_root).resolve() / _STAGING_DIR
    folder.mkdir()
    return folder, folder / _DB_NAME


def _insert_batches(db: sqlite3.Connection, sql: str, rows: Iterable[tuple[Any, ...]], batch_size: int) -> None:
    if type(batch_size) is not int or batch_size < 1:
        raise ValueError("invalid_refresh_batch_size")
    batch = []
    for row in rows:
        batch.append(row)
        if len(batch) >= batch_size:
            db.executemany(sql, batch)
            batch.clear()
    if batch:
        db.executemany(sql, batch)


def compare_keyed(previous: Iterable[tuple[str, str, str | None]],
                  current: Iterable[tuple[str, str, str | None]], *,
                  data_root: str | Path, batch_size: int) -> ScanResult:
    """Fixture convenience wrapper; both inputs contain key hash, row-content hash, and month only."""
    inserted, changed, deleted = [], [], []
    summary = scan_keyed(previous, current, on_insert=inserted.append, on_change=changed.append,
                         on_delete=deleted.append, data_root=data_root, batch_size=batch_size)
    return ScanResult(tuple(inserted), tuple(changed), tuple(deleted), summary.changed_months)


def scan_keyed(previous: Iterable[tuple[str, str, str | None]],
               current: Iterable[tuple[str, str, str | None]], *,
               on_insert: Callable[[str], Any], on_change: Callable[[str], Any],
               on_delete: Callable[[str], Any], data_root: str | Path, batch_size: int) -> ScanSummary:
    """Compare only SHA-256 fingerprints. Private or public source values never enter scan staging."""
    folder, database = _stage(data_root)
    inserted_count = changed_count = deleted_count = 0
    months = set()
    db = sqlite3.connect(database)
    try:
        db.execute("CREATE TABLE old_rows (key_hash TEXT PRIMARY KEY,content_hash TEXT NOT NULL,month TEXT)")
        db.execute("CREATE TABLE new_rows (key_hash TEXT PRIMARY KEY,content_hash TEXT NOT NULL,month TEXT)")

        def validated(rows: Iterable[tuple[str, str, str | None]]) -> Iterable[tuple[str, str, str | None]]:
            for key_hash, content_hash, month in rows:
                yield _require_fingerprint(key_hash), _require_fingerprint(content_hash), month

        for table, rows in (("old_rows", previous), ("new_rows", current)):
            _insert_batches(db, f"INSERT INTO {table} VALUES (?,?,?)", validated(rows), batch_size)

        for key_hash, month in db.execute(
            "SELECT n.key_hash,n.month FROM new_rows n LEFT JOIN old_rows o ON o.key_hash=n.key_hash "
            "WHERE o.key_hash IS NULL ORDER BY n.key_hash"):
            on_insert(key_hash)
            inserted_count += 1
            if month:
                months.add(month)
        for key_hash, new_month, old_month in db.execute(
            "SELECT n.key_hash,n.month,o.month FROM new_rows n JOIN old_rows o ON o.key_hash=n.key_hash "
            "WHERE n.content_hash<>o.content_hash ORDER BY n.key_hash"):
            on_change(key_hash)
            changed_count += 1
            if new_month:
                months.add(new_month)
            if old_month:
                months.add(old_month)
        for key_hash, month in db.execute(
            "SELECT o.key_hash,o.month FROM old_rows o LEFT JOIN new_rows n ON n.key_hash=o.key_hash "
            "WHERE n.key_hash IS NULL ORDER BY o.key_hash"):
            on_delete(key_hash)
            deleted_count += 1
            if month:
                months.add(month)
        return ScanSummary(inserted_count, changed_count, deleted_count, tuple(sorted(months)))
    finally:
        db.close()
        shutil.rmtree(folder, ignore_errors=True)


def compare_multiset(previous: Iterable[str], current: Iterable[str], *,
                     data_root: str | Path, batch_size: int) -> ScanResult:
    """Fixture convenience wrapper over hash-only multiset rows."""
    added, removed = Counter(), Counter()
    scan_multiset(previous, current, on_added=lambda row, count: added.update({row: count}),
                  on_removed=lambda row, count: removed.update({row: count}),
                  data_root=data_root, batch_size=batch_size)
    return ScanResult(added=added, removed=removed)


def scan_multiset(previous: Iterable[str], current: Iterable[str], *,
                  on_added: Callable[[str, int], Any], on_removed: Callable[[str, int], Any],
                  data_root: str | Path, batch_size: int) -> tuple[int, int]:
    """Compare row-hash multiplicities in disk-backed SQLite and stream differences to callbacks."""
    folder, database = _stage(data_root)
    db = sqlite3.connect(database)
    try:
        db.execute("CREATE TABLE rows (side TEXT NOT NULL,row_hash TEXT NOT NULL)")
        for side, rows in (("old", previous), ("new", current)):
            _insert_batches(db, "INSERT INTO rows VALUES (?,?)",
                            ((side, _require_fingerprint(row_hash)) for row_hash in rows), batch_size)
        db.execute("CREATE TABLE counts AS SELECT row_hash,SUM(side='old') AS old_count," 
                   "SUM(side='new') AS new_count FROM rows GROUP BY row_hash")
        added_count = removed_count = 0
        for row_hash, count in db.execute("SELECT row_hash,new_count-old_count FROM counts WHERE new_count>old_count"):
            on_added(row_hash, count)
            added_count += count
        for row_hash, count in db.execute("SELECT row_hash,old_count-new_count FROM counts WHERE old_count>new_count"):
            on_removed(row_hash, count)
            removed_count += count
        return added_count, removed_count
    finally:
        db.close()
        shutil.rmtree(folder, ignore_errors=True)
