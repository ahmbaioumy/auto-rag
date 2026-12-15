"""Synthetic read-only SQL connector & least-privilege identity (CORE-DB-01/02, OI-13)."""

from __future__ import annotations

import os
import secrets
import sqlite3
import time
import uuid
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import keyring
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.pool import NullPool

from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigService, EngineConfig, get_engine_setting, get_message
from autorag.engine.egress_guard import EgressBlockedError, EgressGuard
from autorag.engine.sql_guard import validate_and_bound_sql

_FORBIDDEN_SQLSERVER_PERMS: frozenset[str] = frozenset(
    {"INSERT", "UPDATE", "DELETE", "ALTER", "CONTROL"}
)

HAS_PERMS_BY_NAME_SQL = (
    "SELECT permission_name, HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', permission_name) AS has_permission "
    "FROM (VALUES ('SELECT'), ('INSERT'), ('UPDATE'), ('DELETE'), ('ALTER'), ('CONTROL')) AS p(permission_name);"
)


class ConnectorSecurityError(PermissionError):
    """Raised when a connector violates read-only, least-privilege, or disabled-feature policy."""


class CredentialVaultError(RuntimeError):
    """Raised when the OS credential vault is locked or unavailable (MSG-ACC-04)."""


@dataclass(frozen=True)
class ConnectionStatus:
    """Trustworthy structured status returned by ReadOnlySqlConnector.test_connection()."""

    ok: bool
    dialect: str
    read_only_enforced: bool
    principal_checked: bool
    message: str
    error_code: str | None = None


def check_sqlserver_least_privilege(rows: Iterable[Mapping[str, Any]]) -> None:
    """Enforce HAS_PERMS_BY_NAME contract: reject any principal with write/DDL/control rights."""
    saw_select = False
    row_count = 0
    for row in rows:
        row_count += 1
        perm = str(row.get("permission_name", "")).strip().upper()
        raw_has = row.get("has_permission", 0)
        has_perm = bool(int(raw_has)) if isinstance(raw_has, (int, float, str)) else bool(raw_has)
        if perm in _FORBIDDEN_SQLSERVER_PERMS and has_perm:
            raise ConnectorSecurityError(get_message("MSG-SQL-01", perm=perm))
        if perm == "SELECT" and has_perm:
            saw_select = True

    if row_count == 0 or not saw_select:
        raise ConnectorSecurityError(get_message("MSG-SQL-02"))


class ReadOnlySqlConnector:
    """Unconditionally read-only SQL connector backed by SQLAlchemy and Step 6 sql_guard."""

    def __init__(
        self,
        *,
        engine: Engine,
        dialect: str,
        allowed_tables: Collection[str],
        config: EngineConfig,
        egress_guard: EgressGuard,
        config_service: ConfigService | None = None,
        audit_store: AuditStore | None = None,
        principal_checked: bool = False,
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
        self._audit_store = audit_store
        # Always starts unchecked until verified against the live connection.
        self._principal_checked = False
        self._connection_verified = False
        self._egress_guard = egress_guard

    def _audit(
        self,
        *,
        kind: str,
        rule_id: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        if self._audit_store is None:
            return
        self._audit_store.record_event(
            kind=kind,
            rule_id=rule_id,
            pid=os.getpid(),
            protocol=self._dialect.upper(),
            remote_ip=str(self._config.get("network.engine_host")),
            remote_port=int(get_engine_setting("audit", "sentinel_no_port")),
            details=details or {},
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
            raise FileNotFoundError(svc.get_message("MSG-SQL-03", db_path=resolved))

        ro_uri = f"{resolved.as_uri()}?mode=ro"

        def _connect_ro() -> sqlite3.Connection:
            return sqlite3.connect(ro_uri, uri=True, timeout=timeout_sec)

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
        password: str | None = None,
        allowed_tables: Collection[str],
        config_service: ConfigService | None = None,
        audit_store: AuditStore | None = None,
        egress_guard: Any | None = None,
    ) -> ReadOnlySqlConnector:
        """Refuse live SQL Server connections while sources.sql_server_enabled is false."""
        if egress_guard is not None:
            egress_guard.ensure_healthy()
        svc = config_service or ConfigService()
        cfg = svc.load()
        if not cfg.get("sources.sql_server_enabled"):
            if audit_store is not None:
                audit_store.record_event(
                    kind="sql_connect_blocked",
                    rule_id="CORE-DB-SQLSERVER-DISABLED",
                    pid=os.getpid(),
                    protocol="TDS",
                    remote_ip=host,
                    remote_port=int(svc.engine_setting("sql_connector", "default_sqlserver_port")),
                    details={
                        "database": database,
                        "username": username,
                        "reason": "sources.sql_server_enabled is false",
                    },
                )
            raise ConnectorSecurityError(svc.get_message("MSG-SQL-04"))
        raise ConnectorSecurityError(svc.get_message("MSG-SQL-05"))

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
                    remote_port=int(get_engine_setting("audit", "sentinel_no_port")),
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
                    remote_port=int(get_engine_setting("audit", "sentinel_no_port")),
                    details={"service_name": service_name, "username": username},
                )
            raise CredentialVaultError(svc.get_message("MSG-ACC-04"))
        return secret

    @staticmethod
    def _verify_sqlite_read_only(conn: Any) -> bool:
        """Verify SQLite read-only mode using query_only and a unique rolled-back write probe."""
        conn.execute(text("SELECT 1")).scalar()
        query_only = conn.execute(text("PRAGMA query_only")).scalar()
        uri_mode_ro = bool(getattr(conn, "info", {}).get("sqlite_uri_mode_ro"))
        token_bytes = int(get_engine_setting("sql_connector", "sqlite_probe_token_bytes"))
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
            readonly_text = str(get_engine_setting("sql_connector", "sqlite_readonly_error_text"))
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

    def _verify_sqlserver_least_privilege(self, conn: Any) -> None:
        """Execute HAS_PERMS_BY_NAME on live SQL Server connection and enforce least privilege."""
        conn.execute(text("SELECT 1")).scalar()
        perm_rows = conn.execute(text(HAS_PERMS_BY_NAME_SQL)).mappings().all()
        check_sqlserver_least_privilege(perm_rows)
        self._principal_checked = True

    def test_connection(self) -> ConnectionStatus:
        """Execute a live read-only probe and derive read_only_enforced / principal_checked from real checks."""
        self._egress_guard.ensure_healthy()
        self._connection_verified = False
        try:
            if self._dialect != "sqlite" and not bool(self._config.get("sources.sql_server_enabled")):
                raise ConnectorSecurityError(self._config_service.get_message("MSG-SQL-04"))

            with self._engine.connect() as conn:
                if self._dialect == "sqlite":
                    ro_enforced = self._verify_sqlite_read_only(conn)
                    self._egress_guard.ensure_healthy()
                    if not ro_enforced:
                        self._connection_verified = False
                        self._audit(
                            kind="sql_test_connection_failed",
                            rule_id="CORE-DB-01",
                            details={"ok": False, "dialect": self._dialect, "reason": "writable_sqlite"},
                        )
                        return ConnectionStatus(
                            ok=False,
                            dialect=self._dialect,
                            read_only_enforced=False,
                            principal_checked=False,
                            message=self._config_service.get_message("MSG-SQL-29"),
                            error_code="READ_ONLY_NOT_ENFORCED",
                        )
                    correlation_id = uuid.uuid4().hex
                    self._audit(
                        kind="sql_test_connection",
                        rule_id="CORE-DB-01",
                        details={
                            "ok": True,
                            "dialect": self._dialect,
                            "read_only_enforced": True,
                            "correlation_id": correlation_id,
                        },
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
                        principal_checked=False,
                        message=get_message("MSG-SQL-06"),
                    )

                self._verify_sqlserver_least_privilege(conn)
                self._egress_guard.ensure_healthy()
                correlation_id = uuid.uuid4().hex
                self._audit(
                    kind="sql_test_connection",
                    rule_id="CORE-DB-01",
                    details={
                        "ok": True,
                        "dialect": self._dialect,
                        "read_only_enforced": True,
                        "principal_checked": True,
                        "correlation_id": correlation_id,
                    },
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
                    principal_checked=True,
                    message=get_message("MSG-SQL-06"),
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
                message=get_message("MSG-SQL-07", error_type=type(exc).__name__),
                error_code="CONNECTION_FAILED",
            )

    def execute_query(
        self,
        sql: str,
        params: Mapping[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Validate SQL unconditionally via Step 6 sql_guard and execute read-only."""
        self._egress_guard.ensure_healthy()
        if not self._connection_verified:
            raise ConnectorSecurityError(
                self._config_service.get_message("MSG-SQL-07", error_type="verification_required")
            )
        if self._dialect != "sqlite" and not bool(self._config.get("sources.sql_server_enabled")):
            raise ConnectorSecurityError(self._config_service.get_message("MSG-SQL-04"))
        guarded = validate_and_bound_sql(
            sql,
            allowed_tables=self._allowed_tables,
            config=self._config,
            dialect=self._dialect,
        )
        deadline = time.monotonic() + float(guarded.timeout_sec)

        rows: list[dict[str, Any]] = []
        with self._engine.connect() as conn:
            if self._dialect != "sqlite":
                self._verify_sqlserver_least_privilege(conn)
                self._egress_guard.ensure_healthy()
            raw_conn = getattr(conn.connection, "driver_connection", None) or getattr(
                conn.connection, "connection", None
            )
            if self._dialect == "sqlite" and isinstance(raw_conn, sqlite3.Connection):
                raw_conn.set_progress_handler(
                    lambda: 1 if (time.monotonic() > deadline or not self._egress_guard.is_healthy()) else 0,
                    int(get_engine_setting("sql_connector", "sqlite_progress_handler_steps")),
                )
            try:
                exec_conn = conn if self._dialect == "sqlite" else conn.execution_options(timeout=float(guarded.timeout_sec))
                result = exec_conn.execute(text(guarded.sql), dict(params or {}))
                rows = [dict(row) for row in result.mappings().fetchmany(guarded.max_rows)]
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
            raise TimeoutError(self._config_service.get_message("MSG-SQL-31"))

        correlation_id = uuid.uuid4().hex
        self._audit(
            kind="sql_query_executed",
            rule_id="CORE-DB-02",
            details={
                "dialect": self._dialect,
                "tables": list(guarded.referenced_tables),
                "row_count": len(rows),
                "correlation_id": correlation_id,
            },
        )
        try:
            self._egress_guard.ensure_healthy()
        except EgressBlockedError:
            rows.clear()
            self._audit(
                kind="result_discarded_on_halt",
                rule_id="CORE-DB-02",
                details={"correlation_id": correlation_id, "reason": "EGRESS_HALTED"},
            )
            raise
        return rows

    def close(self) -> None:
        """Dispose the underlying SQLAlchemy engine."""
        self._engine.dispose()
