"""Read-only SQL connector & least-privilege identity (CORE-DB-01/02, OI-13)."""

from __future__ import annotations

import ipaddress
import os
import re
import secrets
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, Protocol

import keyring
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.pool import NullPool

from autorag.engine.audit import AuditStore
from autorag.engine.config import (
    ConfigService,
    EngineConfig,
    get_message,
    is_loopback_server,
    is_owner_sql_02_verified,
)
from autorag.engine.egress_guard import RELEASE_LOCK, EgressBlockedError, EgressGuard, LoopbackForwarder
from autorag.engine.stop_errors import ModelDeadlineError
from autorag.engine.sql_guard import validate_and_bound_sql
from autorag.engine.tds_tls import connect_tds_tls, get_tds_tls_protocol_version

_FORBIDDEN_SQLSERVER_PERMS: frozenset[str] = frozenset(
    {"INSERT", "UPDATE", "DELETE", "ALTER", "CONTROL", "EXECUTE"}
)

HAS_PERMS_BY_NAME_SQL = (
    "SELECT permission_name, HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', permission_name) AS has_permission "
    "FROM (VALUES ('SELECT'), ('INSERT'), ('UPDATE'), ('DELETE'), ('ALTER'), ('CONTROL')) AS p(permission_name);"
)
EXECUTE_PERM_SQL = (
    "SELECT 'EXECUTE' AS permission_name, "
    "HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'EXECUTE') AS has_permission;"
)
# Rights given below the database level (a schema, a table, a view, a column, a procedure) are not in the two answers above.
# One query over all of the database's own objects; it gives a row only for a right this login holds. Every object is asked,
# not only the tables in use: a login that may change any of them is refused like one that may change the database.
_QUOTED_OBJECT = "QUOTENAME(SCHEMA_NAME(o.schema_id)) + '.' + QUOTENAME(o.name)"
OBJECT_PERMS_SQL = (
    "SELECT DISTINCT found.permission_name, 1 AS has_permission FROM ("
    "SELECT p.permission_name FROM sys.schemas AS s "
    "CROSS JOIN (VALUES ('INSERT'), ('UPDATE'), ('DELETE'), ('ALTER'), ('EXECUTE')) AS p(permission_name) "
    "WHERE EXISTS (SELECT 1 FROM sys.objects AS o WHERE o.schema_id = s.schema_id AND o.is_ms_shipped = 0) "
    "AND HAS_PERMS_BY_NAME(QUOTENAME(s.name), 'SCHEMA', p.permission_name) = 1 "
    "UNION ALL SELECT p.permission_name FROM sys.objects AS o "
    "CROSS JOIN (VALUES ('INSERT'), ('UPDATE'), ('DELETE'), ('ALTER'), ('EXECUTE')) AS p(permission_name) "
    "WHERE o.is_ms_shipped = 0 AND ((o.type IN ('U', 'V') AND p.permission_name <> 'EXECUTE') "
    "OR (o.type IN ('P', 'PC', 'X') AND p.permission_name IN ('EXECUTE', 'ALTER'))) "
    f"AND HAS_PERMS_BY_NAME({_QUOTED_OBJECT}, 'OBJECT', p.permission_name) = 1 "
    "UNION ALL SELECT 'UPDATE' AS permission_name FROM sys.columns AS c JOIN sys.objects AS o ON o.object_id = c.object_id "
    "WHERE o.is_ms_shipped = 0 AND o.type IN ('U', 'V') "
    f"AND HAS_PERMS_BY_NAME({_QUOTED_OBJECT}, 'OBJECT', 'UPDATE', c.name, 'COLUMN') = 1"
    ") AS found;"
)
ENCRYPT_OPTION_SQL = "SELECT CONNECTIONPROPERTY('encrypt_option') AS encrypt_option;"


class ReadStopped(RuntimeError):
    """The admin's Stop ended a running read."""


_RUNNING: set[Callable[[], None]] = set()  # one way to end each table read that is running now
_RUNNING_LOCK = threading.Lock()


def cancel_running_reads() -> int:
    """Stop: every table read of the copy that is running now is ended, also one that waits for the server."""
    with _RUNNING_LOCK:
        running = tuple(_RUNNING)
    for end in running:
        end()
    return len(running)


class Unreadable(str):
    """A stored text that is no UTF-8: it stands here with marks for the unreadable bytes, and is counted, never stopping."""


def _text(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return Unreadable(raw.decode("utf-8", errors="replace"))


class ConnectorSecurityError(PermissionError):
    """Raised when a connector violates read-only, least-privilege, or disabled-feature policy."""


def _switched_off_error(svc: ConfigService) -> ConnectorSecurityError:
    """The refusal while SQL Server is switched off; its message id is what the daily update reports as the reason."""
    error = ConnectorSecurityError(svc.get_message("MSG-SQL-04"))
    error.message_id = "MSG-REP-CLI-locked"  # type: ignore[attr-defined]
    return error


class CredentialVaultError(RuntimeError):
    """Raised when the OS credential vault is locked or unavailable (MSG-ACC-04)."""


_FAILURE_KINDS = {"AUTHENTICATION_FAILED": "credentials", "CERTIFICATE_VERIFY_FAILED": "certificate"}


class QueryTooSlow(TimeoutError):
    """A statement that was stopped because it ran longer than sources.query_timeout_sec."""


def _on_the_clock(executor: Any, timeout: float,
                  statement: Callable[[float, list[bool]], list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Run one statement; a failure after its time limit is a slow statement, however the driver words it."""
    deadline = time.monotonic() + float(timeout)
    sent: list[bool] = []  # filled once the database was reached: a failure before that is not a slow statement
    try:
        return statement(deadline, sent)
    except (EgressBlockedError, ConnectorSecurityError, QueryTooSlow):
        raise
    except Exception as exc:
        if sent and time.monotonic() >= deadline and executor._egress_guard.is_healthy():
            raise QueryTooSlow(executor._config_service.get_message("MSG-SQL-31")) from exc
        raise


def _connection_error_code(exc: Exception, config_service: ConfigService | None = None) -> str:
    """Return a safe category for the admin source test; never return a driver message."""
    if getattr(exc, "error_code", None):  # a refusal of this app that already says which it is
        return str(exc.error_code)
    cause = getattr(exc, "orig", None)
    text_value = (str(exc) + " " + str(cause or "")).casefold()
    svc = config_service or ConfigService()
    if any(str(term) in text_value for term in svc.engine_setting("connection_errors", "login_markers")):
        return "AUTHENTICATION_FAILED"
    if any(str(word) in text_value for word in svc.engine_setting("connection_errors", "certificate_markers")):
        return "CERTIFICATE_VERIFY_FAILED"
    return "CONNECTION_FAILED"


@dataclass(frozen=True)
class ConnectionStatus:
    """Trustworthy structured status returned by ReadOnlySqlConnector.test_connection()."""

    ok: bool
    dialect: str
    read_only_enforced: bool
    principal_checked: bool
    message: str
    error_code: str | None = None
    failure_kind: str | None = None


@dataclass(frozen=True)
class _ProbeResult:
    ok: bool
    read_only_enforced: bool
    principal_checked: bool
    error_code: str | None = None
    encrypt_option: str | None = None
    tls_version: str | None = None


class _SqlExecutor(Protocol):
    def _probe(self) -> _ProbeResult: ...

    def _execute(
        self,
        sql: str,
        params: Mapping[str, Any] | None,
        timeout: float,
        *,
        max_rows: int | None = None,
    ) -> list[dict[str, Any]]: ...

    def close(self) -> None: ...


def check_sqlserver_least_privilege(
    rows: Iterable[Mapping[str, Any]],
    *,
    config_service: ConfigService | None = None,
) -> None:
    """Enforce HAS_PERMS_BY_NAME contract: reject any principal with write/DDL/control/execute rights."""
    saw_select = False
    row_count = 0
    for row in rows:
        row_count += 1
        perm = str(row.get("permission_name", "")).strip().upper()
        raw_has = row.get("has_permission", 0)
        has_perm = bool(int(raw_has)) if isinstance(raw_has, (int, float, str)) else bool(raw_has)
        if perm in _FORBIDDEN_SQLSERVER_PERMS and has_perm:
            msg = (
                config_service.get_message("MSG-SQL-01", perm=perm)
                if config_service is not None
                else get_message("MSG-SQL-01", perm=perm)
            )
            error = ConnectorSecurityError(msg)
            error.error_code = "WRITE_PERMISSION"  # type: ignore[attr-defined]  # the admin reads "may change data"
            raise error
        if perm == "SELECT" and has_perm:
            saw_select = True

    if row_count == 0 or not saw_select:
        msg = (
            config_service.get_message("MSG-SQL-02")
            if config_service is not None
            else get_message("MSG-SQL-02")
        )
        raise ConnectorSecurityError(msg)


def _verify_sqlite_read_only_conn(conn: Any, config_service: ConfigService) -> bool:
    """Verify SQLite read-only mode using query_only and a unique rolled-back write probe."""
    conn.execute(text("SELECT 1")).scalar()
    query_only = conn.execute(text("PRAGMA query_only")).scalar()
    uri_mode_ro = bool(getattr(conn, "info", {}).get("sqlite_uri_mode_ro"))
    token_bytes = int(config_service.engine_setting("sql_connector", "sqlite_probe_token_bytes"))
    probe_name = f"__autorag_ro_probe_{secrets.token_hex(token_bytes)}"
    savepoint = f"autorag_ro_{secrets.token_hex(token_bytes)}"
    try:
        conn.execute(text(f'SAVEPOINT "{savepoint}"'))
        conn.execute(text(f'CREATE TABLE "{probe_name}" (x INTEGER)'))
    except Exception as exc:
        sqlite_error = exc if isinstance(exc, sqlite3.Error) else getattr(exc, "orig", None)
        if not isinstance(sqlite_error, sqlite3.Error):
            return False
        message = str(sqlite_error).lower()
        readonly_text = str(config_service.engine_setting("sql_connector", "sqlite_readonly_error_text"))
        if readonly_text not in message and "query_only" not in message:
            return False
        return query_only == 1 or uri_mode_ro
    finally:
        try:
            conn.execute(text(f'ROLLBACK TO SAVEPOINT "{savepoint}"'))
            conn.execute(text(f'RELEASE SAVEPOINT "{savepoint}"'))
        except Exception:
            pass
    return False


class SqliteSqlAlchemyExecutor:
    """Internal executor backed by SQLAlchemy (SQLite mode=ro and SQLAlchemy mocks)."""

    def __init__(
        self,
        *,
        engine: Engine,
        dialect: str,
        config: EngineConfig,
        egress_guard: EgressGuard,
        config_service: ConfigService,
    ) -> None:
        self._engine = engine
        self._dialect = dialect
        self._config = config
        self._egress_guard = egress_guard
        self._config_service = config_service

    def _verify_sqlserver_conn(self, conn: Any) -> None:
        conn.execute(text("SELECT 1")).scalar()
        perm_rows = list(conn.execute(text(HAS_PERMS_BY_NAME_SQL)).mappings().all())
        perm_rows += list(conn.execute(text(OBJECT_PERMS_SQL)).mappings().all())
        check_sqlserver_least_privilege(perm_rows, config_service=self._config_service)

    def _probe(self) -> _ProbeResult:
        with self._engine.connect() as conn:
            if self._dialect == "sqlite":
                ro_enforced = _verify_sqlite_read_only_conn(conn, self._config_service)
                self._egress_guard.ensure_healthy()
                if not ro_enforced:
                    return _ProbeResult(
                        ok=False,
                        read_only_enforced=False,
                        principal_checked=False,
                        error_code="READ_ONLY_NOT_ENFORCED",
                    )
                return _ProbeResult(ok=True, read_only_enforced=True, principal_checked=False)

            self._verify_sqlserver_conn(conn)
            self._egress_guard.ensure_healthy()
            return _ProbeResult(ok=True, read_only_enforced=True, principal_checked=True)

    def _execute(
        self,
        sql: str,
        params: Mapping[str, Any] | None,
        timeout: float,
        *,
        max_rows: int | None = None,
    ) -> list[dict[str, Any]]:
        return _on_the_clock(self, timeout, lambda deadline, sent: self._run_statement(
            sql, params, timeout, max_rows, deadline, sent))

    def _run_statement(self, sql: str, params: Mapping[str, Any] | None, timeout: float, max_rows: int | None,
                       deadline: float, sent: list[bool]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        with self._engine.connect() as conn:
            if self._dialect != "sqlite":
                self._verify_sqlserver_conn(conn)
                self._egress_guard.ensure_healthy()
            raw_conn = getattr(conn.connection, "driver_connection", None) or getattr(
                conn.connection, "connection", None
            )
            if self._dialect == "sqlite" and isinstance(raw_conn, sqlite3.Connection):
                steps = int(self._config_service.engine_setting("sql_connector", "sqlite_progress_handler_steps"))
                raw_conn.set_progress_handler(
                    lambda: 1 if (time.monotonic() > deadline or not self._egress_guard.is_healthy()) else 0,
                    steps,
                )
            sent.append(True)
            try:
                exec_conn = (
                    conn if self._dialect == "sqlite" else conn.execution_options(timeout=float(timeout))
                )
                result = exec_conn.execute(text(sql), dict(params or {}))
                if max_rows is not None:
                    rows = [dict(row) for row in result.mappings().fetchmany(max_rows)]
                else:
                    rows = [dict(row) for row in result.mappings().fetchall()]
            except Exception:
                if not self._egress_guard.is_healthy():
                    rows.clear()
                    self._egress_guard.ensure_healthy()
                raise
            finally:
                if self._dialect == "sqlite" and isinstance(raw_conn, sqlite3.Connection):
                    raw_conn.set_progress_handler(None, 0)

        if not self._egress_guard.is_healthy():
            rows.clear()
            self._egress_guard.ensure_healthy()
        if time.monotonic() > deadline:
            rows.clear()
            raise QueryTooSlow(self._config_service.get_message("MSG-SQL-31"))
        return rows

    def _execute_fixed(self, sql: str, timeout: float) -> list[dict[str, Any]]:
        """Run one engine-built catalog statement as-is (no bind parsing) on the read-only SQLite connection."""
        deadline = time.monotonic() + float(timeout)
        with self._engine.connect() as conn:
            raw_conn = getattr(conn.connection, "driver_connection", None) or getattr(
                conn.connection, "connection", None
            )
            if isinstance(raw_conn, sqlite3.Connection):
                steps = int(self._config_service.engine_setting("sql_connector", "sqlite_progress_handler_steps"))
                raw_conn.set_progress_handler(
                    lambda: 1 if (time.monotonic() > deadline or not self._egress_guard.is_healthy()) else 0,
                    steps,
                )
            try:
                rows = [dict(row) for row in conn.exec_driver_sql(sql).mappings().fetchall()]
            finally:
                if isinstance(raw_conn, sqlite3.Connection):
                    raw_conn.set_progress_handler(None, 0)
        if not self._egress_guard.is_healthy():
            rows.clear()
            self._egress_guard.ensure_healthy()
        return rows

    def close(self) -> None:
        self._engine.dispose()


def bind_named_params(sql: str, names: Collection[str]) -> str:
    """Rewrite `:name` to pytds `%(name)s` ONLY in code text.

    Quoted string literals ('..'), quoted identifiers (".." and [..]), `--` and `/* */` comments are copied
    byte for byte, so a placeholder-looking text inside them is never bound. Values are never put into the text.
    """
    out: list[str] = []
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]
        if ch in ("'", '"', "["):
            close = "]" if ch == "[" else ch
            j = i + 1
            while j < n:
                if sql[j] == close:
                    if j + 1 < n and sql[j + 1] == close:
                        j += 2
                        continue
                    break
                j += 1
            end = min(j + 1, n)
        elif ch == "-" and sql.startswith("--", i):
            nl_at = sql.find("\n", i)
            end = n if nl_at < 0 else nl_at
        elif ch == "/" and sql.startswith("/*", i):
            depth, j = 1, i + 2
            while j < n and depth:
                if sql.startswith("/*", j):
                    depth, j = depth + 1, j + 2
                elif sql.startswith("*/", j):
                    depth, j = depth - 1, j + 2
                else:
                    j += 1
            end = j
        elif ch == ":" and (i == 0 or sql[i - 1] != ":") and not sql.startswith("::", i):
            m = re.match(r"[A-Za-z_][A-Za-z0-9_]*\b", sql[i + 1 :])
            if m and m.group(0) in names:
                out.append(f"%({m.group(0)})s")
                i += 1 + m.end()
                continue
            end = i + 1
        else:
            end = i + 1
        out.append(sql[i:end].replace("%", "%%"))
        i = end
    return "".join(out)


# Catalogue facts of one table (engine-built, parameters bound). The base type decides how a value is read; a user-defined
# alias type is read as its base type.
_COPY_CATALOGUE_SQL = (
    "SELECT o.object_id AS object_id, CONVERT(nvarchar(40),o.create_date,127) AS create_date, "
    "c.column_id AS column_id,c.name AS column_name,ISNULL(b.name,t.name) AS native_type_name,c.precision AS precision, "
    "c.scale AS scale,c.max_length AS declared_length,c.collation_name AS collation "
    "FROM sys.objects o JOIN sys.schemas s ON s.schema_id=o.schema_id "
    "JOIN sys.columns c ON c.object_id=o.object_id JOIN sys.types t ON t.user_type_id=c.user_type_id "
    "LEFT JOIN sys.types b ON b.user_type_id=c.system_type_id "
    "WHERE s.name=:schema AND o.name=:table AND o.type='U' ORDER BY c.column_id"
)
_ABOUT_SQL = (
    "SELECT c.name AS nm, CONVERT(nvarchar(4000), ep.value) AS txt FROM sys.extended_properties ep "
    "JOIN sys.objects o ON o.object_id=ep.major_id JOIN sys.schemas s ON s.schema_id=o.schema_id "
    "LEFT JOIN sys.columns c ON c.object_id=ep.major_id AND c.column_id=ep.minor_id "
    "WHERE ep.class=1 AND ep.name=:prop AND s.name=:schema AND o.name=:table"
)
_COMPUTED_SQL = (
    "SELECT c.name AS nm, c.definition AS def FROM sys.computed_columns c JOIN sys.objects o ON o.object_id=c.object_id "
    "JOIN sys.schemas s ON s.schema_id=o.schema_id WHERE s.name=:schema AND o.name=:table"
)
_RULES_SQL = (
    "SELECT s.name AS sch, o.name AS nm, RTRIM(o.type) AS typ, m.definition AS def FROM sys.objects o "
    "JOIN sys.schemas s ON s.schema_id=o.schema_id LEFT JOIN sys.sql_modules m ON m.object_id=o.object_id "
    "WHERE o.is_ms_shipped=0 AND o.type IN ('V','P','FN','IF','TF','TR') "
    "UNION ALL SELECT s.name, o.name + '.' + c.name, 'CC', c.definition FROM sys.computed_columns c "
    "JOIN sys.objects o ON o.object_id=c.object_id JOIN sys.schemas s ON s.schema_id=o.schema_id WHERE o.is_ms_shipped=0"
)
_DEFINITIONS_SEEN_SQL = "SELECT HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'VIEW DEFINITION') AS seen"
_RULE_KINDS = {"V": "view", "P": "procedure", "FN": "function", "IF": "function", "TF": "function", "TR": "trigger",
               "CC": "computed column"}

# Types that Python cannot hold exactly are turned into text by the server, with every digit (time has 7 places,
# Python has 6).
_COPY_AS_TEXT = {
    "date": "CONVERT(char(10),{0},23)", "datetime": "CONVERT(varchar(33),{0},126)",
    "smalldatetime": "CONVERT(varchar(33),{0},126)", "datetime2": "CONVERT(varchar(33),{0},126)",
    "datetimeoffset": "CONVERT(varchar(40),{0},121)", "time": "CONVERT(varchar(16),{0})",
    "uniqueidentifier": "CONVERT(char(36),{0})", "xml": "CONVERT(nvarchar(max),{0})",
}


def _copy_expression(quoted: str, native_type: str) -> str:
    form = _COPY_AS_TEXT.get(native_type)
    return quoted if form is None else form.format(quoted) + " AS " + quoted


class TdsReadOnlyExecutor:
    """Internal read-only SQL Server executor using python-tds over connect_tds_tls + LoopbackForwarder."""

    def __init__(
        self,
        *,
        host: str,
        port: int,
        database: str,
        username: str,
        password: str | Callable[[], str | None] | None,
        tls_cafile: str | Path | None,
        expected_hostname: str,
        config: EngineConfig,
        egress_guard: EgressGuard,
        config_service: ConfigService,
    ) -> None:
        self._host = host
        self._port = int(port)
        self._database = database
        self._username = username
        self._password = password
        self._tls_cafile = tls_cafile
        self._expected_hostname = expected_hostname
        self._config = config
        self._egress_guard = egress_guard
        self._config_service = config_service
        self.last_encrypt_option: str | None = None
        self.last_tls_version: str | None = None
        self.last_cleartext_login7_count: int = 0
        self.last_client_bytes_after_handshake: int = 0
        # A live calculation sets these: how to end its statement, and the databases to read from one moment
        self.on_open: Callable[[Callable[[], None]], None] | None = None
        self.snapshot_of: tuple[str, ...] = ()
        self.snapshot_used = False

    @contextmanager
    def _open_connection(self, timeout: float, login_timeout: float | None = None) -> Iterator[Any]:
        login_timeout = timeout if login_timeout is None else login_timeout
        self._egress_guard.ensure_healthy()
        engine_host = str(self._config.get("network.engine_host"))
        if self._host == engine_host:
            try:
                ipaddress.IPv4Address(self._host)
            except ipaddress.AddressValueError:
                pinned_ip = self._egress_guard.resolve_host_ipv4(self._host, self._port)
            else:
                pinned_ip = self._host
        else:
            pinned_ip = self._egress_guard.resolve_host_ipv4(self._host, self._port)
        # the address the name really leads to, not the name: until OWNER-SQL-02 only a server on this computer
        if not ipaddress.ip_address(pinned_ip).is_loopback and not is_owner_sql_02_verified(self._config_service):
            raise ConnectorSecurityError(self._config_service.get_message("MSG-SQL-32", server=self._host))
        with LoopbackForwarder(
            pinned_ip,
            self._port,
            connect_timeout_sec=login_timeout,
            config_service=self._config_service,
            egress_guard=self._egress_guard,
        ) as fwd:
            self._egress_guard.allow_loopback_port(fwd.listen_port)
            if pinned_ip == engine_host:
                self._egress_guard.allow_loopback_port(self._port)
            conn = connect_tds_tls(
                forwarder_host=fwd.listen_host,
                forwarder_port=fwd.listen_port,
                server_hostname=self._expected_hostname,
                cafile=self._tls_cafile,
                user=self._username,
                password=self._password() if callable(self._password) else self._password,
                database=self._database,
                login_timeout=login_timeout,
                timeout=timeout,
                config_service=self._config_service,
                egress_guard=self._egress_guard,
            )
            try:
                yield conn
            finally:
                try:
                    conn.close()
                except Exception:
                    pass
                self.last_cleartext_login7_count = fwd.cleartext_login7_count
                self.last_client_bytes_after_handshake = fwd.client_bytes_after_handshake

    def _verify_connection(self, conn: Any) -> tuple[str | None, str | None]:
        cur = conn.cursor()
        try:
            cur.execute(HAS_PERMS_BY_NAME_SQL)
            perm_rows = [
                {"permission_name": r[0], "has_permission": r[1]} for r in cur.fetchall()
            ]
            cur.execute(EXECUTE_PERM_SQL)
            exec_rows = [
                {"permission_name": r[0], "has_permission": r[1]} for r in cur.fetchall()
            ]
            cur.execute(OBJECT_PERMS_SQL)
            object_rows = [
                {"permission_name": r[0], "has_permission": r[1]} for r in cur.fetchall()
            ]
            check_sqlserver_least_privilege(
                perm_rows + exec_rows + object_rows, config_service=self._config_service
            )
            cur.execute(ENCRYPT_OPTION_SQL)
            enc_rows = cur.fetchall()
            enc_opt = str(enc_rows[0][0]) if enc_rows and enc_rows[0] else None
        finally:
            try:
                cur.close()
            except Exception:
                pass
        tls_ver = get_tds_tls_protocol_version(conn)
        self.last_encrypt_option = enc_opt
        self.last_tls_version = tls_ver
        return enc_opt, tls_ver

    def _probe(self) -> _ProbeResult:
        timeout = float(self._config.get("sources.query_timeout_sec"))
        with self._open_connection(timeout) as conn:
            enc_opt, tls_ver = self._verify_connection(conn)
            self._egress_guard.ensure_healthy()
            return _ProbeResult(
                ok=True,
                read_only_enforced=True,
                principal_checked=True,
                encrypt_option=enc_opt,
                tls_version=tls_ver,
            )

    def _execute(
        self,
        sql: str,
        params: Mapping[str, Any] | None,
        timeout: float,
        *,
        max_rows: int | None = None,
    ) -> list[dict[str, Any]]:
        return _on_the_clock(self, timeout, lambda _deadline, sent: self._run_statement(sql, params, timeout, max_rows, sent))

    def _run_statement(self, sql: str, params: Mapping[str, Any] | None, timeout: float, max_rows: int | None,
                       sent: list[bool]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        with self._open_connection(timeout) as conn:
            self._verify_connection(conn)
            self._egress_guard.ensure_healthy()
            if self.on_open is not None:
                self.on_open(conn.close)
            cur = conn.cursor()
            sent.append(True)
            try:
                self.snapshot_used = False
                if self.snapshot_of:  # only where every database already allows it: the app changes no setting
                    names = {f"d{index}": name for index, name in enumerate(self.snapshot_of)}
                    cur.execute("SELECT COUNT(*) FROM sys.databases WHERE snapshot_isolation_state = 1 AND name IN ("
                                + ",".join(f"%({key})s" for key in names) + ")", names)
                    if int(cur.fetchone()[0]) == len(names):
                        cur.execute("SET TRANSACTION ISOLATION LEVEL SNAPSHOT")
                        self.snapshot_used = True
                if params:
                    param_dict = dict(params)
                    bound_sql = bind_named_params(sql, param_dict)
                    cur.execute(bound_sql, param_dict)
                else:
                    cur.execute(sql)
                fetched = cur.fetchmany(max_rows) if max_rows is not None else cur.fetchall()
                cols = [str(col[0]) for col in (cur.description or ())]
                rows = [dict(zip(cols, row)) for row in fetched]
            except Exception:
                if not self._egress_guard.is_healthy():
                    rows.clear()
                    self._egress_guard.ensure_healthy()
                raise
            finally:
                try:
                    cur.close()
                except Exception:
                    pass
        if not self._egress_guard.is_healthy():
            rows.clear()
            self._egress_guard.ensure_healthy()
        return rows

    def close(self) -> None:
        pass


class ReadOnlySqlConnector:
    """Unconditionally read-only SQL connector backed by _SqlExecutor and Step 6 sql_guard."""

    def __init__(
        self,
        *,
        engine: Engine | None = None,
        dialect: str,
        allowed_tables: Collection[str],
        config: EngineConfig,
        egress_guard: EgressGuard,
        config_service: ConfigService | None = None,
        audit_store: AuditStore | None = None,
        principal_checked: bool = False,
        executor: _SqlExecutor | None = None,
        live_switch_off: Callable[[], bool] | None = None,
    ) -> None:
        svc = config_service or ConfigService()
        if not isinstance(config, EngineConfig):
            raise ConnectorSecurityError(svc.get_message("MSG-SQL-27"))
        if not isinstance(egress_guard, EgressGuard):
            raise ConnectorSecurityError(svc.get_message("MSG-SQL-28"))

        dialect_norm = str(dialect).strip().lower()
        engine_dialect = str(getattr(getattr(engine, "dialect", None), "name", "") or "").strip().lower()
        if dialect_norm != "sqlite" or (engine_dialect and engine_dialect != "sqlite"):
            if not bool(config.get("sources.sql_server_enabled")):
                raise ConnectorSecurityError(svc.get_message("MSG-SQL-04"))
        if dialect_norm not in ("sqlite", "tsql", "mssql"):
            raise ConnectorSecurityError(svc.get_message("MSG-SQL-04"))

        self._engine = engine
        self._dialect = dialect_norm
        self._allowed_tables = tuple(allowed_tables)
        self._config_service = svc
        self._config = config
        self._live_switch_off = live_switch_off
        self._audit_store = audit_store
        # Always starts unchecked until verified against the live connection.
        self._principal_checked = False
        self._connection_verified = False
        self._egress_guard = egress_guard
        self.statement_timeout_sec: float | None = None  # lowers the query timeout for one statement
        self._hold_snapshot = False  # the tables of a copy are read in one transaction
        self._held: tuple[Any, ...] | None = None  # (what to leave, connection, cursor, the source has a snapshot)
        if executor is not None:
            self._executor: _SqlExecutor = executor
        else:
            if engine is None:
                raise ConnectorSecurityError(svc.get_message("MSG-SQL-27"))
            self._executor = SqliteSqlAlchemyExecutor(
                engine=engine,
                dialect=dialect_norm,
                config=config,
                egress_guard=egress_guard,
                config_service=svc,
            )

    @property
    def dialect(self) -> str:
        return self._dialect

    def server_switched_off(self) -> bool:
        """A SQL Server connector while SQL Server connections are off, also when switched off after it was made."""
        if self._dialect == "sqlite":
            return False
        if not bool(self._config.get("sources.sql_server_enabled")):
            return True
        return self._live_switch_off is not None and self._live_switch_off()

    def _require_switched_on(self) -> None:
        if self.server_switched_off():
            raise _switched_off_error(self._config_service)

    @property
    def allowed_tables(self) -> tuple[str, ...]:
        return self._allowed_tables

    def _audit(
        self,
        *,
        kind: str,
        rule_id: str,
        details: dict[str, Any] | None = None,
        before_commit: Callable[[], None] | None = None,
    ) -> None:
        if self._audit_store is None:
            if before_commit is not None:
                before_commit()
            return
        protocol = "SQLITE" if self._dialect == "sqlite" else "TDS"
        self._audit_store.record_event(
            kind=kind,
            rule_id=rule_id,
            pid=os.getpid(),
            protocol=protocol,
            remote_ip=str(self._config.get("network.engine_host")),
            remote_port=int(self._config_service.engine_setting("audit", "sentinel_no_port")),
            details=details or {},
            before_commit=before_commit,
        )

    @classmethod
    def for_sqlite(
        cls,
        db_path: Path | str,
        *,
        allowed_tables: Collection[str],
        config_service: ConfigService | None = None,
        audit_store: AuditStore | None = None,
        egress_guard: Any | None = None,
    ) -> ReadOnlySqlConnector:
        """Create a SQLAlchemy connector opening SQLite strictly in mode=ro."""
        svc = config_service or ConfigService()
        cfg = svc.load()
        timeout_sec = float(cfg.get("sources.query_timeout_sec"))
        resolved = Path(db_path).resolve()
        if not resolved.is_file():
            missing = FileNotFoundError(svc.get_message("MSG-SQL-03", db_path=resolved))
            missing.failure_kind = "database_unreachable"  # the daily update names this reason and tries again
            raise missing

        ro_uri = f"{resolved.as_uri()}?mode=ro"

        def _connect_ro() -> sqlite3.Connection:
            conn = sqlite3.connect(ro_uri, uri=True, timeout=timeout_sec)
            conn.text_factory = _text  # one value that is no UTF-8 never stops a reading
            return conn

        engine = create_engine("sqlite://", creator=_connect_ro, poolclass=NullPool)

        @event.listens_for(engine, "connect")
        def _enforce_query_only(dbapi_conn: Any, connection_record: Any) -> None:
            connection_record.info["sqlite_uri_mode_ro"] = True
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA query_only = ON")
            cursor.close()

        resolved_guard = (
            egress_guard
            if egress_guard is not None
            else EgressGuard.from_config(cfg, config_service=svc)
        )
        return cls(
            engine=engine,
            dialect="sqlite",
            allowed_tables=allowed_tables,
            config=cfg,
            egress_guard=resolved_guard,
            config_service=svc,
            audit_store=audit_store,
            principal_checked=False,
        )

    @classmethod
    def for_sql_server(
        cls,
        *,
        host: str,
        database: str,
        username: str,
        password: str | Callable[[], str | None] | None = None,
        allowed_tables: Collection[str],
        port: int | None = None,
        tls_cafile: str | Path | None = None,
        expected_hostname: str | None = None,
        config_service: ConfigService | None = None,
        audit_store: AuditStore | None = None,
        egress_guard: Any | None = None,
    ) -> ReadOnlySqlConnector:
        """Create a read-only TDS SQL Server connector when all three TDS gates are enabled."""
        if egress_guard is not None:
            egress_guard.ensure_healthy()
        svc = config_service or ConfigService()
        cfg = svc.load()
        resolved_port = int(port) if port is not None else int(cfg.get("sources.port"))
        if not cfg.get("sources.sql_server_enabled"):
            if audit_store is not None:
                audit_store.record_event(
                    kind="sql_connect_blocked",
                    rule_id="CORE-DB-SQLSERVER-DISABLED",
                    pid=os.getpid(),
                    protocol="TDS",
                    remote_ip=host,
                    remote_port=resolved_port,
                    details={
                        "database": database,
                        "username": username,
                        "reason": "sources.sql_server_enabled is false",
                    },
                )
            raise _switched_off_error(svc)
        if not (
            bool(cfg.get("sources.python_tds_enabled"))
            and str(cfg.get("sources.sql_driver")) == "python-tds"
        ):
            if audit_store is not None:
                audit_store.record_event(
                    kind="sql_connect_blocked",
                    rule_id="CORE-DB-SQLSERVER-DRIVER-GATED",
                    pid=os.getpid(),
                    protocol="TDS",
                    remote_ip=host,
                    remote_port=resolved_port,
                    details={
                        "database": database,
                        "username": username,
                        "sql_driver": str(cfg.get("sources.sql_driver")),
                        "python_tds_enabled": bool(cfg.get("sources.python_tds_enabled")),
                    },
                )
            raise ConnectorSecurityError(svc.get_message("MSG-SQL-05"))

        if (
            not is_loopback_server(host)
            and bool(cfg.get("sources.owner_sql_02_required"))
            and not is_owner_sql_02_verified(svc)
        ):
            if audit_store is not None:
                audit_store.record_event(
                    kind="sql_connect_blocked",
                    rule_id="CORE-DB-OWNER-SQL-02",
                    pid=os.getpid(),
                    protocol="TDS",
                    remote_ip=host,
                    remote_port=resolved_port,
                    details={
                        "database": database,
                        "username": username,
                        "reason": "owner_sql_02_required",
                    },
                )
            raise ConnectorSecurityError(svc.get_message("MSG-SQL-32", server=host))

        resolved_guard = (
            egress_guard
            if egress_guard is not None
            else EgressGuard.from_config(cfg, config_service=svc)
        )
        executor = TdsReadOnlyExecutor(
            host=host,
            port=resolved_port,
            database=database,
            username=username,
            password=password,
            tls_cafile=tls_cafile,
            expected_hostname=expected_hostname or host,
            config=cfg,
            egress_guard=resolved_guard,
            config_service=svc,
        )
        return cls(
            engine=None,
            dialect="tsql",
            allowed_tables=allowed_tables,
            config=cfg,
            egress_guard=resolved_guard,
            config_service=svc,
            audit_store=audit_store,
            principal_checked=False,
            executor=executor,
            live_switch_off=lambda: not bool(svc.load().get("sources.sql_server_enabled")),
        )

    @staticmethod
    def fetch_vault_secret(
        *,
        service_name: str,
        username: str,
        config_service: ConfigService | None = None,
        audit_store: AuditStore | None = None,
    ) -> str:
        """Retrieve credential from OS keyring, failing closed with MSG-ACC-04 if unavailable."""
        svc = config_service or ConfigService()
        try:
            secret = keyring.get_password(service_name, username)
        except Exception as exc:
            if audit_store is not None:
                audit_store.record_event(
                    kind="vault_unavailable",
                    rule_id="MSG-ACC-04",
                    pid=os.getpid(),
                    protocol="KEYRING",
                    remote_ip=str(svc.safety_floor("network.engine_host")),
                    remote_port=int(svc.engine_setting("audit", "sentinel_no_port")),
                    details={"service_name": service_name, "username": username, "error": type(exc).__name__},
                )
            raise CredentialVaultError(svc.get_message("MSG-ACC-04")) from exc

        if not secret:
            if audit_store is not None:
                audit_store.record_event(
                    kind="vault_missing_secret",
                    rule_id="MSG-ACC-04",
                    pid=os.getpid(),
                    protocol="KEYRING",
                    remote_ip=str(svc.safety_floor("network.engine_host")),
                    remote_port=int(svc.engine_setting("audit", "sentinel_no_port")),
                    details={"service_name": service_name, "username": username},
                )
            raise CredentialVaultError(svc.get_message("MSG-ACC-04"))
        return secret

    def test_connection(self) -> ConnectionStatus:
        """Execute a live read-only probe via the single executor gate path."""
        self._egress_guard.ensure_healthy()
        self._connection_verified = False
        try:
            self._require_switched_on()

            probe = self._executor._probe()  # noqa: SLF001
            self._egress_guard.ensure_healthy()
            if not probe.ok or not probe.read_only_enforced:
                self._principal_checked = False
                self._connection_verified = False
                self._audit(
                    kind="sql_test_connection_failed",
                    rule_id="CORE-DB-01",
                    details={"ok": False, "dialect": self._dialect, "reason": probe.error_code or "probe_failed"},
                )
                return ConnectionStatus(
                    ok=False,
                    dialect=self._dialect,
                    read_only_enforced=False,
                    principal_checked=False,
                    message=self._config_service.get_message("MSG-SQL-29"),
                    error_code=probe.error_code or "READ_ONLY_NOT_ENFORCED",
                )

            self._principal_checked = probe.principal_checked
            correlation_id = uuid.uuid4().hex
            audit_details: dict[str, Any] = {
                "ok": True,
                "dialect": self._dialect,
                "read_only_enforced": True,
                "principal_checked": probe.principal_checked,
                "correlation_id": correlation_id,
            }
            if probe.encrypt_option is not None:
                audit_details["encrypt_option"] = probe.encrypt_option
            if probe.tls_version is not None:
                audit_details["tls_version"] = probe.tls_version
            self._audit(
                kind="sql_test_connection",
                rule_id="CORE-DB-01",
                details=audit_details,
            )
            try:
                self._egress_guard.ensure_healthy()
            except EgressBlockedError:
                self._audit(
                    kind="result_discarded_on_halt",
                    rule_id="CORE-DB-01",
                    details={"correlation_id": correlation_id, "reason": "EGRESS_HALTED"},
                )
                raise
            self._connection_verified = True
            return ConnectionStatus(
                ok=True,
                dialect=self._dialect,
                read_only_enforced=True,
                principal_checked=probe.principal_checked,
                message=self._config_service.get_message("MSG-SQL-06"),
            )
        except EgressBlockedError:
            raise
        except Exception as exc:
            self._principal_checked = False
            self._connection_verified = False
            self._audit(
                kind="sql_test_connection_failed",
                rule_id="CORE-DB-01",
                details={"ok": False, "dialect": self._dialect, "error": type(exc).__name__},
            )
            return ConnectionStatus(
                ok=False,
                dialect=self._dialect,
                read_only_enforced=False,
                principal_checked=False,
                message=self._config_service.get_message("MSG-SQL-07", error_type=type(exc).__name__),
                error_code=_connection_error_code(exc, self._config_service),
                failure_kind=_FAILURE_KINDS.get(_connection_error_code(exc, self._config_service), "database_unreachable"),
            )

    def database_unreachable(self) -> bool:
        """True when the database can not be reached now (file gone, server off). Read-only probe; unlike `test_connection`
        it leaves the verified state as it is, so the next question works as soon as the database is back."""
        self._egress_guard.ensure_healthy()
        try:
            self._executor._probe()  # noqa: SLF001
        except EgressBlockedError:
            raise
        except Exception as exc:  # noqa: BLE001 - classified like the connection test
            code = _connection_error_code(exc, self._config_service)
            return _FAILURE_KINDS.get(code, "database_unreachable") == "database_unreachable"
        return False

    def watch_statements(self, on_open: Callable[[Callable[[], None]], None], snapshot_of: Sequence[str]) -> None:
        """`on_open` gets the way to end each following statement; `snapshot_of`: databases to read from one moment."""
        if isinstance(self._executor, TdsReadOnlyExecutor):
            self._executor.on_open, self._executor.snapshot_of = on_open, tuple(snapshot_of)

    @property
    def snapshot_used(self) -> bool:
        return bool(getattr(self._executor, "snapshot_used", False))

    def execute_query(
        self,
        sql: str,
        params: Mapping[str, Any] | None = None,
        *,
        deadline: float | None = None,
    ) -> list[dict[str, Any]]:
        """Validate SQL unconditionally via Step 6 sql_guard and execute read-only via one gate path."""
        self._egress_guard.ensure_healthy()
        if deadline is not None and time.monotonic() >= deadline:
            raise ModelDeadlineError(self._config_service.get_message("MSG-OFF-05"))
        if not self._connection_verified:
            raise ConnectorSecurityError(
                self._config_service.get_message("MSG-SQL-07", error_type="verification_required")
            )
        self._require_switched_on()
        guarded = validate_and_bound_sql(
            sql,
            allowed_tables=self._allowed_tables,
            config=self._config,
            dialect=self._dialect,
            config_service=self._config_service,
        )
        correlation_id = uuid.uuid4().hex
        timeout = float(guarded.timeout_sec)
        if self.statement_timeout_sec is not None:
            timeout = min(timeout, self.statement_timeout_sec)  # a caller's time budget can only shorten the limit
        try:
            rows = self._executor._execute(  # noqa: SLF001
                guarded.sql,
                params,
                timeout,
                max_rows=guarded.max_rows,
            )
        except EgressBlockedError:
            self._audit(
                kind="result_discarded_on_halt",
                rule_id="CORE-DB-02",
                details={"correlation_id": correlation_id, "reason": "EGRESS_HALTED"},
            )
            raise
        if self.server_switched_off():  # switched off while the statement ran: its rows are not handed on
            rows.clear()
            self._require_switched_on()
        # The engine works on the real, typed rows. Masking happens where rows are SHOWN/EXPORTED/LOGGED/sent to a
        # model: audit.release_rows (by column class), never inside the connector.
        halted: EgressBlockedError | None = None
        deadline_hit = False
        with RELEASE_LOCK:  # ONE lock: checks -> audit (pre-commit deadline check) -> post-audit check -> return
            if deadline is not None and time.monotonic() >= deadline:
                deadline_hit = True
            else:
                try:
                    self._egress_guard.ensure_healthy()
                except EgressBlockedError as exc:
                    halted = exc
            if halted is None and not deadline_hit:
                def _check_deadline_before_commit() -> None:
                    if deadline is not None and time.monotonic() >= deadline:
                        raise ModelDeadlineError(self._config_service.get_message("MSG-OFF-05"))

                try:
                    self._audit(
                        kind="sql_query_executed",
                        rule_id="CORE-DB-02",
                        details={
                            "dialect": self._dialect,
                            "tables": list(guarded.referenced_tables),
                            "row_count": len(rows),
                            "correlation_id": correlation_id,
                        },
                        before_commit=_check_deadline_before_commit,
                    )
                except ModelDeadlineError:
                    deadline_hit = True
                else:
                    if deadline is not None and time.monotonic() >= deadline:
                        deadline_hit = True
                    else:
                        try:  # post-audit check: a halt that landed during the audit write discards the rows
                            self._egress_guard.ensure_healthy()
                        except EgressBlockedError as exc:
                            halted = exc
                        else:
                            return rows
        rows.clear()
        if halted is not None:
            self._audit(
                kind="result_discarded_on_halt",
                rule_id="CORE-DB-02",
                details={"correlation_id": correlation_id, "reason": "EGRESS_HALTED"},
            )
            raise halted
        self._audit(
            kind="result_discarded_on_stop",
            rule_id="CORE-DB-02",
            details={"correlation_id": correlation_id, "reason": "deadline_exceeded"},
        )
        raise ModelDeadlineError(self._config_service.get_message("MSG-OFF-05"))

    def _copy_guard(self, schema: str, table: str) -> None:
        """The same gate for reading a table's catalogue and for copying its rows."""
        self._egress_guard.ensure_healthy()
        if not self._connection_verified:
            raise ConnectorSecurityError(self._config_service.get_message("MSG-SQL-07", error_type="verification_required"))
        if not schema or not table:
            raise ConnectorSecurityError(self._config_service.get_message("MSG-SQL-27"))
        allowed = {str(value).casefold() for value in self._allowed_tables}
        if f"{schema}.{table}".casefold() not in allowed and table.casefold() not in allowed:
            raise ConnectorSecurityError(self._config_service.get_message("MSG-SQL-24"))
        if self._dialect != "sqlite" and not bool(self._config.get("sources.sql_server_enabled")):
            raise ConnectorSecurityError(self._config_service.get_message("MSG-SQL-04"))

    @staticmethod
    def _catalogue_rows(cursor: Any, schema: str, table: str) -> list[dict[str, Any]]:
        cursor.execute(bind_named_params(_COPY_CATALOGUE_SQL, ("schema", "table")), {"schema": schema, "table": table})
        names = tuple(str(item[0]) for item in (cursor.description or ()))
        return [dict(zip(names, row)) for row in cursor.fetchall()]

    def read_table_catalogue(self, *, schema: str, table: str) -> dict[str, Any]:
        """Column facts and native identities of one allowlisted table. Catalogue only, never a row."""
        self._copy_guard(schema, table)
        timeout = float(self._config.get("sources.query_timeout_sec"))
        try:
            if isinstance(self._executor, TdsReadOnlyExecutor):
                with self._executor._open_connection(timeout) as connection:
                    self._executor._verify_connection(connection)
                    self._egress_guard.ensure_healthy()
                    cursor = connection.cursor()
                    try:
                        result = self._catalogue_rows(cursor, schema, table)
                    finally:
                        cursor.close()
            elif isinstance(self._executor, SqliteSqlAlchemyExecutor):
                with self._executor._engine.connect() as connection:
                    quoted = '"' + table.replace('"', '""') + '"'
                    result = [{"object_id": None, "create_date": None, "column_id": row[0], "column_name": row[1],
                               "native_type_name": row[2], "precision": None, "scale": None, "declared_length": None,
                               "collation": None}
                              for row in connection.exec_driver_sql("PRAGMA table_xinfo(" + quoted + ")").fetchall()]
            else:
                raise ConnectorSecurityError(self._config_service.get_message("MSG-SQL-27"))
            self._egress_guard.ensure_healthy()
        except (EgressBlockedError, ConnectorSecurityError):
            raise
        except Exception as exc:
            raise ConnectorSecurityError(self._config_service.get_message("MSG-SQL-31")) from exc
        table_native = None
        if result and result[0].get("object_id") is not None:
            table_native = f"object:{result[0]['object_id']};create:{result[0]['create_date']}"
        catalogue = tuple({**row, "table_native_key": table_native, "native_key": (
            f"object:{row['object_id']};create:{row['create_date']};column:{row['column_id']}"
            if row.get("object_id") is not None else None)} for row in result)
        self._audit(kind="sql_catalogue_read", rule_id="CORE-DB-02", details={"table": table})
        return {"catalogue": catalogue, "table_native_key": table_native}

    def _fixed_tds(self, statement: str, names: tuple[str, ...], values: dict[str, Any]) -> list[dict[str, Any]]:
        """One fixed catalogue SELECT of this file over a verified read-only connection."""
        with self._executor._open_connection(float(self._config.get("sources.query_timeout_sec"))) as connection:
            self._executor._verify_connection(connection)
            self._egress_guard.ensure_healthy()
            cursor = connection.cursor()
            try:
                cursor.execute(bind_named_params(statement, names), values)
                heads = tuple(str(item[0]) for item in (cursor.description or ()))
                return [dict(zip(heads, row)) for row in cursor.fetchall()]
            finally:
                cursor.close()

    def read_about(self, *, schema: str, table: str) -> dict[str, Any]:
        """What the source says about one allowlisted table: its description, those of its columns, and the computed
        columns the app does not read, each with the key of its reason. A database file has none of these."""
        self._copy_guard(schema, table)
        about: dict[str, Any] = {"table": None, "columns": {}, "left_out": []}
        if not isinstance(self._executor, TdsReadOnlyExecutor):
            return about
        from autorag.engine.discovery import _QUALIFIED_CALL, _SQL_NOISE  # late: discovery imports this module

        place = {"schema": schema, "table": table}
        prop = str(self._config_service.engine_setting("discovery_catalog", "comment_property_name"))
        for row in self._fixed_tds(_ABOUT_SQL, ("prop", "schema", "table"), {"prop": prop, **place}):
            if row["nm"] is None:
                about["table"] = str(row["txt"])
            else:
                about["columns"][str(row["nm"])] = str(row["txt"])
        for row in self._fixed_tds(_COMPUTED_SQL, ("schema", "table"), place):
            if row["def"] is None:
                about["left_out"].append((str(row["nm"]), "computed_unreadable"))
            elif _QUALIFIED_CALL.search(_SQL_NOISE.sub(" ", str(row["def"]))):
                about["left_out"].append((str(row["nm"]), "computed_function"))
        self._audit(kind="sql_catalogue_read", rule_id="CORE-DB-02", details={"table": table})
        return about

    def read_rules(self) -> list[tuple[str, str, str | None]]:
        """(kind, object name, SQL text) of the views, procedures, functions, triggers and computed columns the database
        shows this sign-in. Text None: the object is there, its text is not readable. Nothing is run or calculated."""
        self._egress_guard.ensure_healthy()
        if not self._connection_verified:
            raise ConnectorSecurityError(self._config_service.get_message("MSG-SQL-07", error_type="verification_required"))
        found: list[tuple[str, str, str | None]] = []
        if isinstance(self._executor, TdsReadOnlyExecutor):
            for row in self._fixed_tds(_RULES_SQL, (), {}):
                found.append((_RULE_KINDS[str(row["typ"])], f"{row['sch']}.{row['nm']}",
                              None if row["def"] is None else str(row["def"])))
            if not self._fixed_tds(_DEFINITIONS_SEEN_SQL, (), {})[0]["seen"]:
                found.append(("procedure, function, trigger", "(any not listed here)", None))
        else:
            allowed = {str(value).casefold().rpartition(".")[2] for value in self._allowed_tables}
            with self._executor._engine.connect() as connection:
                for kind, name, body in connection.exec_driver_sql(
                        "SELECT type, name, sql FROM sqlite_master WHERE type IN ('table', 'view', 'trigger') "
                        "AND name NOT LIKE 'sqlite_%'").fetchall():
                    if kind != "table":
                        found.append((str(kind), str(name), body))
                    elif str(name).casefold() in allowed:
                        quoted = '"' + str(name).replace('"', '""') + '"'
                        found += [("computed column", f"{name}.{row[1]}", body) for row in
                                  connection.exec_driver_sql("PRAGMA table_xinfo(" + quoted + ")").fetchall()
                                  if row[-1] in (2, 3)]
        self._egress_guard.ensure_healthy()
        self._audit(kind="sql_catalogue_read", rule_id="CORE-DB-02", details={"rules": len(found)})
        return found

    def stream_table(
        self,
        *,
        schema: str,
        table: str,
        columns: Sequence[str],
        batch_size: int,
        timeout_sec: float,
        on_rows: Callable[[Sequence[Sequence[Any]]], None],
    ) -> dict[str, Any]:
        """Count and stream one allowlisted table over one read-only connection, inside one transaction.

        `on_rows` gets batches of rows, each in the order of `columns`. `timeout_sec` is the limit of the COPY of this
        table (its own setting), not the limit of a question's query. The server's and database's settings are only
        read: snapshot isolation is used when the database already allows it, else read committed and the basis says so.
        """
        self._copy_guard(schema, table)
        if not callable(on_rows) or batch_size < 1 or timeout_sec <= 0:
            raise ConnectorSecurityError(self._config_service.get_message("MSG-SQL-27"))
        timeout = float(timeout_sec)
        deadline = time.monotonic() + timeout
        tsql = self._dialect != "sqlite"
        quote = (lambda value: "[" + value.replace("]", "]]") + "]") if tsql else (
            lambda value: '"' + value.replace('"', '""') + '"')
        relation = quote(schema) + "." + quote(table)
        count_sql = f"SELECT {'COUNT_BIG' if tsql else 'COUNT'}(1) FROM {relation}"
        correlation_id = uuid.uuid4().hex
        basis = "unestablished"
        expected = rows_read = 0
        callback_error: BaseException | None = None

        stop = threading.Event()
        ending: list[Callable[[], None]] = []

        def end() -> None:
            stop.set()
            for close in ending:
                try:
                    close()
                except Exception:  # noqa: BLE001 - it is being ended
                    pass

        def check() -> None:
            if stop.is_set():
                raise ReadStopped("read_stopped")
            self._egress_guard.ensure_healthy()
            if time.monotonic() >= deadline:
                raise ModelDeadlineError(self._config_service.get_message("MSG-OFF-05"))

        def consume(cursor: Any, projection: list[str]) -> None:
            nonlocal expected, rows_read, callback_error
            check()
            cursor.execute(count_sql)
            expected = int(cursor.fetchone()[0])
            check()
            cursor.execute("SELECT " + (",".join(projection) or "1") + " FROM " + relation)
            while True:
                check()
                batch = cursor.fetchmany(batch_size)
                if not batch:
                    return
                try:
                    on_rows(batch if projection else [()] * len(batch))
                except BaseException as exc:
                    callback_error = exc
                    raise
                rows_read += len(batch)

        with _RUNNING_LOCK:
            _RUNNING.add(end)
        try:
            if isinstance(self._executor, TdsReadOnlyExecutor):
                if self._held is None:
                    login = float(self._config.get("sources.query_timeout_sec"))
                    leave = self._executor._open_connection(timeout, login_timeout=login)
                    connection = leave.__enter__()
                    try:
                        self._executor._verify_connection(connection)
                        cursor = connection.cursor()
                        # Asked first: SET ... SNAPSHOT succeeds even where it is not allowed; the first read then fails.
                        cursor.execute("SELECT snapshot_isolation_state FROM sys.databases WHERE database_id = DB_ID()")
                        state = cursor.fetchone()
                        snapshot = state is not None and int(state[0]) == 1
                        cursor.execute("SET TRANSACTION ISOLATION LEVEL " + ("SNAPSHOT" if snapshot else "READ COMMITTED"))
                        cursor.execute("BEGIN TRANSACTION")
                    except BaseException:
                        leave.__exit__(None, None, None)
                        raise
                    self._held = (leave, connection, cursor, snapshot)
                _leave, connection, cursor, snapshot = self._held
                ending.append(connection.close)  # ends a read that waits for the server
                check()
                types = {str(row["column_name"]): str(row["native_type_name"]).casefold()
                         for row in self._catalogue_rows(cursor, schema, table)}
                consume(cursor, [_copy_expression(quote(name), types.get(name, "")) for name in columns])
                basis = "transaction_snapshot" if snapshot else "unestablished"
            elif isinstance(self._executor, SqliteSqlAlchemyExecutor):
                if self._held is None:
                    leave = self._executor._engine.connect()
                    raw = leave.__enter__().connection.driver_connection
                    cursor = raw.cursor()
                    cursor.execute("BEGIN")
                    self._held = (leave, raw, cursor, True)
                _leave, raw, cursor, _snapshot = self._held
                ending.append(raw.interrupt)
                steps = int(self._config_service.engine_setting("sql_connector", "sqlite_progress_handler_steps"))
                raw.set_progress_handler(
                    lambda: 1 if stop.is_set() or time.monotonic() >= deadline
                    or not self._egress_guard.is_healthy() else 0, steps)
                try:
                    consume(cursor, [quote(name) for name in columns])
                finally:
                    raw.set_progress_handler(None, 0)
                basis = "transaction_snapshot"  # one read transaction of the file
            else:
                raise ConnectorSecurityError(self._config_service.get_message("MSG-SQL-27"))
            if not self._hold_snapshot:
                self._end_snapshot()
            self._egress_guard.ensure_healthy()
        except (EgressBlockedError, ConnectorSecurityError):
            self._end_snapshot()
            raise
        except BaseException as exc:
            self._end_snapshot()
            if stop.is_set():
                raise ReadStopped("read_stopped") from exc
            if callback_error is not None:
                raise callback_error
            if not isinstance(exc, Exception):
                raise
            raise ConnectorSecurityError(self._config_service.get_message("MSG-SQL-31")) from exc
        finally:
            with _RUNNING_LOCK:
                _RUNNING.discard(end)
        self._audit(kind="sql_table_streamed", rule_id="CORE-DB-02", details={
            "correlation_id": correlation_id, "dialect": self._dialect, "table": table,
            "rows_read": rows_read, "count_match": rows_read == expected,
        })
        return {"count": rows_read, "catalog_count": expected, "basis": basis, "consistency_token": None}

    def hold_snapshot(self) -> None:
        """Every table streamed from now until `close` is read in one transaction: one moment where the source has a
        snapshot."""
        self._hold_snapshot = True

    def _end_snapshot(self) -> None:
        held, self._held = self._held, None
        if held is None:
            return
        leave, raw, cursor, _snapshot = held
        for end in (cursor.close, getattr(raw, "rollback", None), lambda: leave.__exit__(None, None, None)):
            if end is None:
                continue
            try:
                end()
            except Exception:  # noqa: BLE001 - the connection is given up either way
                pass

    def close(self) -> None:
        """Close the underlying executor."""
        self._hold_snapshot = False
        self._end_snapshot()
        self._executor.close()


@dataclass(frozen=True)
class CatalogObject:
    schema: str
    name: str
    kind: str  # table | view
    sql: str | None


@dataclass(frozen=True)
class CatalogColumn:
    name: str
    type_name: str
    nullable: bool
    ordinal: int
    pk_position: int


@dataclass(frozen=True)
class CatalogKey:
    kind: str  # primary | unique
    name: str | None
    columns: tuple[str, ...]


@dataclass(frozen=True)
class CatalogForeignKey:
    columns: tuple[str, ...]
    ref_table: str
    ref_columns: tuple[str, ...]


@dataclass(frozen=True)
class CatalogIndex:
    name: str
    unique: bool
    columns: tuple[str, ...]


def _sqlite_ident(name: str) -> str:
    """Quote one identifier for a fixed SQLite statement: wrap in double quotes, double any embedded quote."""
    return '"' + str(name).replace('"', '""') + '"'


_SQLITE_SCHEMA_PRAGMAS = frozenset({"database_list"})
_SQLITE_MASTER_TABLES = frozenset({"sqlite_master", "sqlite_schema"})


class SqliteCatalogReader:
    """Narrow read-only SQLite catalog adapter (WO-G2-DISC B4a).

    Design decision (guard bypass, for auditors): this class does NOT go through sql_guard. No SQL text comes
    from outside: every statement is built here from (a) the fixed `sqlite_master` SELECT or (b) one PRAGMA name
    from a fixed allowlist with one quoted identifier argument. It runs on the connector's existing
    `mode=ro` + `query_only` connection, inside the egress guard, and every call is audited (counts only).
    """

    def __init__(self, connector: ReadOnlySqlConnector, before_query: Callable[[], None] | None = None) -> None:
        svc = connector._config_service  # noqa: SLF001
        if connector._dialect != "sqlite" or not isinstance(connector._executor, SqliteSqlAlchemyExecutor):  # noqa: SLF001
            raise ConnectorSecurityError(svc.get_message("MSG-DISC-03"))
        self._connector = connector
        self._svc = svc
        self._allowed_pragmas = frozenset(
            str(p) for p in svc.engine_setting("discovery_catalog", "sqlite_pragmas")
        )
        self._schema_pragma = str(svc.engine_setting("discovery_catalog", "sqlite_schema_pragma"))
        self._master = str(svc.engine_setting("discovery_catalog", "sqlite_master_table"))
        for value, fixed in ((self._schema_pragma, _SQLITE_SCHEMA_PRAGMAS), (self._master, _SQLITE_MASTER_TABLES)):
            if value not in fixed:
                raise ConnectorSecurityError(svc.get_message("MSG-DISC-04", pragma=value))
        self._timeout = float(connector._config.get("sources.query_timeout_sec"))  # noqa: SLF001
        self.queries_run = 0
        self._before_query = before_query

    def _run(self, sql: str, op: str) -> list[dict[str, Any]]:
        conn = self._connector
        conn._egress_guard.ensure_healthy()  # noqa: SLF001
        if not conn._connection_verified:  # noqa: SLF001
            raise ConnectorSecurityError(self._svc.get_message("MSG-SQL-07", error_type="verification_required"))
        if self._before_query is not None:
            self._before_query()
        self.queries_run += 1
        rows = conn._executor._execute_fixed(sql, self._timeout)  # noqa: SLF001
        conn._audit(  # noqa: SLF001
            kind="discovery_catalog_read",
            rule_id=str(self._svc.engine_setting("discovery_catalog", "audit_rule_id")),
            details={"op": op, "row_count": len(rows)},
        )
        conn._egress_guard.ensure_healthy()  # noqa: SLF001
        return rows

    def _pragma(self, name: str, schema: str, arg: str | None = None) -> list[dict[str, Any]]:
        if name not in self._allowed_pragmas:
            raise ConnectorSecurityError(self._svc.get_message("MSG-DISC-04", pragma=name))
        call = f"PRAGMA {_sqlite_ident(schema)}.{name}"
        if arg is not None:
            call += f"({_sqlite_ident(arg)})"
        return self._run(call, name)

    def list_schemas(self) -> list[str]:
        rows = self._run(f"PRAGMA {self._schema_pragma}", self._schema_pragma)
        return [str(r["name"]) for r in rows]

    def list_objects(self, schema: str = "main") -> list[CatalogObject]:
        master = f"{_sqlite_ident(schema)}.{self._master}"
        rows = self._run(
            f"SELECT type, name, sql FROM {master} WHERE type IN ('table', 'view') "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name",
            "objects",
        )
        return [CatalogObject(schema, str(r["name"]), str(r["type"]), r["sql"]) for r in rows]

    def list_columns(self, table: str, schema: str = "main") -> list[CatalogColumn]:
        # table_xinfo also names the computed (generated) columns; `hidden` 1 is a virtual table's own inner column
        rows = [r for r in self._pragma("table_xinfo", schema, table) if int(r.get("hidden") or 0) != 1]
        return [
            CatalogColumn(
                str(r["name"]),
                str(r["type"] or ""),
                not bool(r["notnull"]) and not r["pk"],
                int(r["cid"]) + 1,
                int(r["pk"]),
            )
            for r in rows
        ]

    def list_keys(self, table: str, schema: str = "main") -> list[CatalogKey]:
        pk = sorted((c for c in self.list_columns(table, schema) if c.pk_position > 0), key=lambda c: c.pk_position)
        keys = [CatalogKey("primary", None, tuple(c.name for c in pk))] if pk else []
        for idx in self._pragma("index_list", schema, table):
            # origin "u" = UNIQUE constraint, "c" = CREATE UNIQUE INDEX. A partial index only proves uniqueness for some rows,
            # and an index on an expression has no plain column name, so neither counts as a key.
            if not bool(idx["unique"]) or str(idx["origin"]) not in ("u", "c") or bool(idx.get("partial")):
                continue
            names = [r["name"] for r in self._pragma("index_info", schema, str(idx["name"]))]
            if names and all(n is not None for n in names):
                keys.append(CatalogKey("unique", str(idx["name"]), tuple(str(n) for n in names)))
        return keys

    def list_foreign_keys(self, table: str, schema: str = "main") -> list[CatalogForeignKey]:
        grouped: dict[int, list[dict[str, Any]]] = {}
        for r in self._pragma("foreign_key_list", schema, table):
            grouped.setdefault(int(r["id"]), []).append(r)
        out: list[CatalogForeignKey] = []
        for fk_id in sorted(grouped):
            parts = sorted(grouped[fk_id], key=lambda r: int(r["seq"]))
            ref_table = str(parts[0]["table"])
            ref_cols = [r["to"] for r in parts]
            if any(c is None for c in ref_cols):
                ref_pk = sorted(
                    (c for c in self.list_columns(ref_table, schema) if c.pk_position > 0),
                    key=lambda c: c.pk_position,
                )
                ref_cols = [c.name for c in ref_pk][: len(parts)]
            out.append(
                CatalogForeignKey(
                    tuple(str(r["from"]) for r in parts), ref_table, tuple(str(c) for c in ref_cols)
                )
            )
        return out

    def list_indexes(self, table: str, schema: str = "main") -> list[CatalogIndex]:
        out: list[CatalogIndex] = []
        for idx in self._pragma("index_list", schema, table):
            cols = tuple(
                str(r["name"])
                for r in self._pragma("index_info", schema, str(idx["name"]))
                if r["name"] is not None
            )
            out.append(CatalogIndex(str(idx["name"]), bool(idx["unique"]), cols))
        return out

    def view_sql(self, view: str, schema: str = "main") -> str | None:
        for obj in self.list_objects(schema):
            if obj.kind == "view" and obj.name == view:
                return obj.sql
        return None
