"""Structured audit logging (structlog) and audit.sqlite (append-only by triggers + hash chain) with secret/PII redaction."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import structlog

from autorag.engine.config import get_message

_REDACTED = "[REDACTED]"
_COL_KIND = "event" + "_type"
_GENESIS_HASH = "0" * 64
_KIND_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_RULE_ID_RE = re.compile(r"^[A-Z0-9][A-Z0-9_-]{0,63}$")
_ALLOWED_PROTOCOLS = frozenset({"TCP", "UDP", "HTTP", "HTTPS", "TDS", "SQLITE", "KEYRING", "UNKNOWN"})
_HOSTNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,252}$")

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


def _validate_structured_fields(
    *,
    kind: str,
    rule_id: str,
    protocol: str,
    remote_ip: str,
) -> tuple[str, str, str, str]:
    """Enforce strict allow-list/format validation on structured audit fields (no free text)."""
    clean_kind = str(kind)
    if not _KIND_RE.fullmatch(clean_kind):
        raise ValueError(get_message("MSG-AUD-01", kind=repr(kind), pattern=_KIND_RE.pattern))
    clean_rule = str(rule_id)
    if not _RULE_ID_RE.fullmatch(clean_rule):
        raise ValueError(
            get_message("MSG-AUD-02", rule_id=repr(rule_id), pattern=_RULE_ID_RE.pattern)
        )
    clean_proto = str(protocol).upper()
    if clean_proto not in _ALLOWED_PROTOCOLS:
        raise ValueError(
            get_message("MSG-AUD-03", protocol=repr(protocol), allowed=sorted(_ALLOWED_PROTOCOLS))
        )
    try:
        clean_ip = str(ipaddress.ip_address(str(remote_ip)))
    except ValueError as exc:
        candidate = str(remote_ip)
        if not _HOSTNAME_RE.fullmatch(candidate):
            raise ValueError(
                get_message("MSG-AUD-04", remote_ip=repr(remote_ip))
            ) from exc
        clean_ip = candidate
    return clean_kind, clean_rule, clean_proto, clean_ip


def _compute_event_hash(
    *,
    timestamp_utc: str,
    kind: str,
    rule_id: str,
    pid: int,
    protocol: str,
    remote_ip: str,
    remote_port: int,
    details_json: str,
    prev_event_hash: str,
) -> str:
    canonical = json.dumps(
        {
            "timestamp_utc": timestamp_utc,
            _COL_KIND: kind,
            "rule_id": rule_id,
            "pid": int(pid),
            "protocol": protocol,
            "remote_ip": remote_ip,
            "remote_port": int(remote_port),
            "details_json": details_json,
            "prev_event_hash": prev_event_hash,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class AuditStore:
    """SQLite audit log (append-only by triggers + hash chain) with synchronous durability and automatic redaction."""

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
                "details_json TEXT NOT NULL DEFAULT '{}', "
                "prev_event_hash TEXT NOT NULL, "
                "event_hash TEXT NOT NULL)"
            )
            conn.execute(
                "CREATE TRIGGER IF NOT EXISTS trg_audit_no_update "
                "BEFORE UPDATE ON audit_events "
                "BEGIN "
                "SELECT RAISE(ABORT, 'audit_events is append-only by triggers + hash chain; UPDATE forbidden'); "
                "END;"
            )
            conn.execute(
                "CREATE TRIGGER IF NOT EXISTS trg_audit_no_delete "
                "BEFORE DELETE ON audit_events "
                "BEGIN "
                "SELECT RAISE(ABORT, 'audit_events is append-only by triggers + hash chain; DELETE forbidden'); "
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
        clean_kind, clean_rule, clean_proto, clean_ip = _validate_structured_fields(
            kind=kind,
            rule_id=rule_id,
            protocol=protocol,
            remote_ip=remote_ip,
        )
        ts = timestamp_utc or datetime.now(timezone.utc).isoformat()
        safe_details = redact_mapping(details or {}, log_sensitive_text=self.log_sensitive_text)
        details_str = json.dumps(safe_details, sort_keys=True)
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT event_hash FROM audit_events ORDER BY id DESC LIMIT 1"
            ).fetchone()
            prev_hash = str(row[0]) if row is not None else _GENESIS_HASH
            ev_hash = _compute_event_hash(
                timestamp_utc=ts,
                kind=clean_kind,
                rule_id=clean_rule,
                pid=int(pid),
                protocol=clean_proto,
                remote_ip=clean_ip,
                remote_port=int(remote_port),
                details_json=details_str,
                prev_event_hash=prev_hash,
            )
            conn.execute(
                "INSERT INTO audit_events "
                f"(timestamp_utc, {_COL_KIND}, rule_id, pid, protocol, remote_ip, remote_port, "
                "details_json, prev_event_hash, event_hash) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    ts,
                    clean_kind,
                    clean_rule,
                    int(pid),
                    clean_proto,
                    clean_ip,
                    int(remote_port),
                    details_str,
                    prev_hash,
                    ev_hash,
                ),
            )
            conn.commit()

    def verify_chain(self) -> bool:
        """Verify the SHA-256 hash chain across all rows in audit_events."""
        with closing(sqlite3.connect(self.db_path)) as conn:
            rows = conn.execute(
                f"SELECT timestamp_utc, {_COL_KIND}, rule_id, pid, protocol, remote_ip, "
                "remote_port, details_json, prev_event_hash, event_hash "
                "FROM audit_events ORDER BY id ASC"
            ).fetchall()
        expected_prev = _GENESIS_HASH
        for row in rows:
            ts, kind, rule_id, pid, proto, rip, rport, details_str, prev_hash, ev_hash = row
            if not hmac.compare_digest(str(prev_hash), expected_prev):
                return False
            expected_hash = _compute_event_hash(
                timestamp_utc=str(ts),
                kind=str(kind),
                rule_id=str(rule_id),
                pid=int(pid),
                protocol=str(proto),
                remote_ip=str(rip),
                remote_port=int(rport),
                details_json=str(details_str),
                prev_event_hash=expected_prev,
            )
            if not hmac.compare_digest(str(ev_hash), expected_hash):
                return False
            expected_prev = expected_hash
        return True


def record_egress_block(
    audit_db_path: Path | None,
    last_block_path: Path | None,
    payload: dict[str, Any],
    *,
    log_sensitive_text: bool = False,
) -> None:
    """Synchronously flush egress_blocked row to audit.sqlite (append-only by triggers + hash chain) and atomic last_egress_block.json."""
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
