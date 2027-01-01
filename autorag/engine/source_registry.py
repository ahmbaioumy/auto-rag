"""Durable application identities for source paths and proven native objects."""

from __future__ import annotations

import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


class RegistryError(ValueError):
    """Stable registry error without source values in its text."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


@dataclass(frozen=True)
class RegisteredIdentity:
    id: str
    incarnation: str
    kind: str
    path: tuple[str, ...]
    native_key: str | None


class SourceRegistry:
    """Small SQLite registry. Caller marks a scope before replacing its active inventory."""

    KINDS = frozenset({"source", "server", "database", "schema", "table", "column", "document", "sheet", "region",
                       "decision", "package", "copy-table", "assembly", "key", "link", "time", "capture",
                       "incarnation", "content", "span"})  # the last three: what a file adapter names

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with self._connection() as connection:
                connection.execute("CREATE TABLE IF NOT EXISTS identities (identity_id TEXT PRIMARY KEY, incarnation TEXT NOT NULL, kind TEXT NOT NULL, path_key TEXT NOT NULL, native_key TEXT, active INTEGER NOT NULL)")
                connection.execute("CREATE UNIQUE INDEX IF NOT EXISTS identities_path_active ON identities(kind,path_key) WHERE active=1")
                connection.execute("CREATE TABLE IF NOT EXISTS opened_columns (name_key TEXT PRIMARY KEY, who TEXT NOT NULL, at TEXT NOT NULL)")
                connection.execute("CREATE TABLE IF NOT EXISTS closed_columns (name_key TEXT PRIMARY KEY, who TEXT NOT NULL, at TEXT NOT NULL)")
                connection.execute("CREATE UNIQUE INDEX IF NOT EXISTS identities_native_active ON identities(kind,native_key) WHERE active=1 AND native_key IS NOT NULL")
        except sqlite3.Error as exc:
            raise RegistryError("registry_unavailable") from exc

    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=30, isolation_level="IMMEDIATE")
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    @contextmanager
    def _connection(self):
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def opened_names(self) -> dict[str, tuple[str, str]]:
        """column name key -> (who, when) of the private columns the administrator opened for the next copy."""
        with self._connection() as connection:
            return {key: (who, at) for key, who, at in connection.execute("SELECT name_key,who,at FROM opened_columns")}

    def closed_names(self) -> dict[str, tuple[str, str]]:
        """column name key -> (who, when) of the columns the administrator closed for the next copy."""
        with self._connect() as connection:
            return {key: (who, at) for key, who, at in connection.execute("SELECT name_key,who,at FROM closed_columns")}

    def set_closed(self, name_key: str, who: str, at: str, closed: bool) -> None:
        with self._lock, self._connect() as connection:
            if closed:
                connection.execute("INSERT OR REPLACE INTO closed_columns VALUES(?,?,?)", (name_key, who, at))
            else:
                connection.execute("DELETE FROM closed_columns WHERE name_key=?", (name_key,))

    def set_opened(self, name_key: str, who: str, at: str, opened: bool) -> None:
        with self._connection() as connection:
            if opened:
                connection.execute("INSERT OR REPLACE INTO opened_columns VALUES(?,?,?)", (name_key, who, at))
            else:
                connection.execute("DELETE FROM opened_columns WHERE name_key=?", (name_key,))

    @staticmethod
    def _path_key(path: tuple[str, ...]) -> str:
        if type(path) is not tuple or not path or any(type(part) is not str or not part for part in path):
            raise RegistryError("invalid_identity_path")
        return "\x1f".join(path)

    def get_id(self, kind: str, path: tuple[str, ...], native_key: str | None = None) -> str:
        return self.get_identity(kind, path, native_key=native_key).id

    def get_identity(self, kind: str, path: tuple[str, ...], native_key: str | None = None) -> RegisteredIdentity:
        if kind not in self.KINDS or (native_key is not None and (type(native_key) is not str or not native_key)):
            raise RegistryError("invalid_identity_request")
        key = self._path_key(path)
        try:
            with self._connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                by_path = connection.execute("SELECT identity_id,incarnation,native_key,active FROM identities WHERE kind=? AND path_key=?", (kind, key)).fetchone()
                if by_path and by_path[3] and (native_key is None or by_path[2] == native_key):
                    return RegisteredIdentity(by_path[0], by_path[1], kind, path, by_path[2])
                if by_path and by_path[3] and by_path[2] is None and native_key is not None:
                    known_native = connection.execute("SELECT identity_id,incarnation FROM identities WHERE kind=? AND native_key=? AND active=1", (kind, native_key)).fetchone()
                    if known_native is None:
                        connection.execute("UPDATE identities SET native_key=? WHERE identity_id=?", (native_key, by_path[0]))
                        return RegisteredIdentity(by_path[0], by_path[1], kind, path, native_key)
                    connection.execute("UPDATE identities SET active=0 WHERE identity_id=?", (by_path[0],))
                if by_path and by_path[3]:
                    connection.execute("UPDATE identities SET active=0 WHERE identity_id=?", (by_path[0],))
                if native_key is not None:
                    by_native = connection.execute("SELECT identity_id,incarnation,path_key FROM identities WHERE kind=? AND native_key=? AND active=1", (kind, native_key)).fetchone()
                    if by_native:
                        connection.execute("UPDATE identities SET active=0 WHERE kind=? AND path_key=? AND active=1", (kind, key))
                        connection.execute("UPDATE identities SET path_key=? WHERE identity_id=?", (key, by_native[0]))
                        return RegisteredIdentity(by_native[0], by_native[1], kind, path, native_key)
                identity_id, incarnation = str(uuid.uuid4()), str(uuid.uuid4())
                connection.execute("INSERT INTO identities(identity_id,incarnation,kind,path_key,native_key,active) VALUES(?,?,?,?,?,1)",
                                   (identity_id, incarnation, kind, key, native_key))
                return RegisteredIdentity(identity_id, incarnation, kind, path, native_key)
        except sqlite3.Error as exc:
            raise RegistryError("registry_write_failed") from exc

    def retire(self, kind: str, path: tuple[str, ...]) -> None:
        if kind not in self.KINDS:
            raise RegistryError("invalid_identity_request")
        try:
            with self._connection() as connection:
                connection.execute("UPDATE identities SET active=0 WHERE kind=? AND path_key=?", (kind, self._path_key(path)))
        except sqlite3.Error as exc:
            raise RegistryError("registry_write_failed") from exc

    def reconcile_scope(self, kind: str, scope: tuple[str, ...], seen_paths: Iterable[tuple[str, ...]]) -> None:
        if kind not in self.KINDS or not scope:
            raise RegistryError("invalid_identity_scope")
        seen = {self._path_key(path) for path in seen_paths}
        prefix = "\x1f".join(scope) + "\x1f"
        try:
            with self._connection() as connection:
                rows = connection.execute("SELECT path_key FROM identities WHERE kind=? AND active=1", (kind,)).fetchall()
                for (path_key,) in rows:
                    if path_key.startswith(prefix) and path_key not in seen:
                        connection.execute("UPDATE identities SET active=0 WHERE kind=? AND path_key=?", (kind, path_key))
        except sqlite3.Error as exc:
            raise RegistryError("registry_write_failed") from exc
