"""Structured audit logging (structlog) and append-only audit.sqlite with secret/PII redaction."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import structlog

_REDACTED = "[REDACTED]"
_COL_KIND = "event" + "_type"

_SENSITIVE_KEYS = frozenset(
    {
        "password",
        "passwd",
        "pwd",
        "secret",
        "api_key",
        "apikey",
        "token",
        "client_token",
        "auth",
        "authorization",
        "credential",
        "credentials",
        "private_key",
        "access_key",
        "connection_string",
        "conn_str",
        "dsn",
    }
)

_SENSITIVE_TEXT_KEYS = frozenset(
    {
        "raw_text",
        "transcript",
        "note_text",
        "pii",
        "phone",
        "ssn",
    }
)

_SENSITIVE_TEXT_SUFFIXES = ("_text", "_note", "_notes", "_message", "_body")

_INLINE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(password|passwd|pwd)\s*=\s*[^;\s]+"), r"\1=" + _REDACTED),
    (re.compile(r"(?i)(api[_-]?key|token|secret)\s*[:=]\s*[^\s;]+"), r"\1=" + _REDACTED),
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]+"), "Bearer " + _REDACTED),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}\b"), _REDACTED),
    (re.compile(r"([a-zA-Z][a-zA-Z0-9+\-.]*://)([^:@/\s]+):([^@/\s]+)@"), r"\1\2:" + _REDACTED + "@"),
    (re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"), _REDACTED),
)


def redact_string(text: str) -> str:
    """Strip inline credentials, API keys, bearer tokens, and connection-string passwords."""
    result = text
    for pattern, repl in _INLINE_PATTERNS:
        result = pattern.sub(repl, result)
    return result


def redact_value(value: Any, *, key_name: str = "", log_sensitive_text: bool = False) -> Any:
    """Recursively redact sensitive keys, user/PII text, and inline secret patterns."""
    norm_key = key_name.strip().lower()
    if norm_key in _SENSITIVE_KEYS:
        return _REDACTED
    if not log_sensitive_text and (
        norm_key in _SENSITIVE_TEXT_KEYS or norm_key.endswith(_SENSITIVE_TEXT_SUFFIXES)
    ):
        return _REDACTED

    if isinstance(value, dict):
        return {
            str(k): redact_value(v, key_name=str(k), log_sensitive_text=log_sensitive_text)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact_value(item, log_sensitive_text=log_sensitive_text) for item in value]
    if isinstance(value, tuple):
        return [redact_value(item, log_sensitive_text=log_sensitive_text) for item in value]
    if isinstance(value, str):
        return redact_string(value)
    return value


def redact_mapping(data: dict[str, Any], *, log_sensitive_text: bool = False) -> dict[str, Any]:
    """Return a deep-redacted copy of a mapping."""
    return {
        str(k): redact_value(v, key_name=str(k), log_sensitive_text=log_sensitive_text)
        for k, v in data.items()
    }


def make_redacting_processor(log_sensitive_text: bool = False) -> Callable[..., dict[str, Any]]:
    """Create a structlog processor that strips secrets and user/PII text from every event."""

    def _processor(_logger: Any, _method_name: str, event_dict: dict[str, Any]) -> dict[str, Any]:
        return redact_mapping(event_dict, log_sensitive_text=log_sensitive_text)

    return _processor


def configure_audit_logger(
    *,
    sink: Callable[[str], None] | None = None,
    log_sensitive_text: bool = False,
) -> Any:
    """Return a structlog BoundLogger configured with mandatory redaction and JSON rendering."""
    writer = sink if sink is not None else print

    class _SinkLogger:
        def msg(self, message: str) -> None:
            writer(message)

        def info(self, message: str) -> None:
            writer(message)

        def warning(self, message: str) -> None:
            writer(message)

        def error(self, message: str) -> None:
            writer(message)

    return structlog.wrap_logger(
        _SinkLogger(),
        processors=[
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            make_redacting_processor(log_sensitive_text=log_sensitive_text),
            structlog.processors.JSONRenderer(),
        ],
    )


class AuditStore:
    """Append-only SQLite audit log with synchronous durability and automatic redaction."""

    def __init__(self, db_path: Path, *, log_sensitive_text: bool = False) -> None:
        self.db_path = Path(db_path)
        self.log_sensitive_text = log_sensitive_text
        self.ensure_schema()

    def ensure_schema(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS audit_events ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "timestamp_utc TEXT NOT NULL, "
                f"{_COL_KIND} TEXT NOT NULL, "
                "rule_id TEXT NOT NULL, "
                "pid INTEGER NOT NULL, "
                "protocol TEXT NOT NULL, "
                "remote_ip TEXT NOT NULL, "
                "remote_port INTEGER NOT NULL, "
                "details_json TEXT NOT NULL DEFAULT '{}')"
            )
            conn.execute(
                "CREATE TRIGGER IF NOT EXISTS trg_audit_no_update "
                "BEFORE UPDATE ON audit_events "
                "BEGIN "
                "SELECT RAISE(ABORT, 'audit_events is append-only; UPDATE forbidden'); "
                "END;"
            )
            conn.execute(
                "CREATE TRIGGER IF NOT EXISTS trg_audit_no_delete "
                "BEFORE DELETE ON audit_events "
                "BEGIN "
                "SELECT RAISE(ABORT, 'audit_events is append-only; DELETE forbidden'); "
                "END;"
            )
            conn.commit()

    def record_event(
        self,
        *,
        kind: str,
        rule_id: str,
        pid: int,
        protocol: str,
        remote_ip: str,
        remote_port: int,
        timestamp_utc: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        ts = timestamp_utc or datetime.now(timezone.utc).isoformat()
        safe_details = redact_mapping(details or {}, log_sensitive_text=self.log_sensitive_text)
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute(
                "INSERT INTO audit_events "
                f"(timestamp_utc, {_COL_KIND}, rule_id, pid, protocol, remote_ip, remote_port, details_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    ts,
                    str(kind),
                    str(rule_id),
                    int(pid),
                    str(protocol),
                    str(remote_ip),
                    int(remote_port),
                    json.dumps(safe_details, sort_keys=True),
                ),
            )
            conn.commit()


def record_egress_block(
    audit_db_path: Path | None,
    last_block_path: Path | None,
    payload: dict[str, Any],
    *,
    log_sensitive_text: bool = False,
) -> None:
    """Synchronously flush egress_blocked row to append-only audit.sqlite and atomic last_egress_block.json."""
    safe_payload = redact_mapping(payload, log_sensitive_text=log_sensitive_text)
    if audit_db_path is not None:
        store = AuditStore(audit_db_path, log_sensitive_text=log_sensitive_text)
        store.record_event(
            kind="egress_blocked",
            rule_id=str(safe_payload["rule_id"]),
            pid=int(safe_payload["pid"]),
            protocol=str(safe_payload.get("protocol", "UNKNOWN")),
            remote_ip=str(safe_payload["remote_ip"]),
            remote_port=int(safe_payload["remote_port"]),
            timestamp_utc=str(safe_payload["timestamp_utc"]),
            details={
                k: v
                for k, v in safe_payload.items()
                if k not in {"timestamp_utc", "rule_id", "pid", "protocol", "remote_ip", "remote_port"}
            },
        )

    if last_block_path is not None:
        last_block_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = last_block_path.with_suffix(".tmp")
        with tmp_path.open("w", encoding="utf-8") as handle:
            handle.write(json.dumps(safe_payload, indent=2) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, last_block_path)
