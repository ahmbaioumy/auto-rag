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
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from numbers import Number
from typing import Any, Callable, Iterable, Mapping, Sequence

import structlog

from autorag.engine.config import ConfigService, get_engine_setting, get_message
from autorag.engine.sensitive import RELEASE_AGGREGATE, RELEASE_CONTACT, RELEASE_PLAIN, RELEASE_SECRET, build_floor_policy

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


_PII_PATTERNS: list[tuple[str, re.Pattern[str]]] | None = None
_PII_MASK: str = ""
_NUMERIC_ID_CLASS = "digit_run"
_UUID_RE = re.compile(r"(?i)((?<![0-9a-f])[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}(?![0-9a-f]))")


def _pii_patterns() -> tuple[list[tuple[str, re.Pattern[str]]], str]:
    """Floor PII value patterns (email/phone/long digit runs/card) from the engine settings file, compiled once."""
    global _PII_PATTERNS, _PII_MASK
    if _PII_PATTERNS is None:
        svc = ConfigService()
        floor = svc.engine_setting("sensitive_floor", "value_patterns")
        ids = svc.engine_setting("g9_security", "audit_pii_pattern_ids")
        compiled = [(str(i), re.compile(str(floor[i]))) for i in ids]
        compiled.append(("card", re.compile(str(svc.engine_setting("sensitive_floor", "card_pattern")))))
        _PII_MASK = str(svc.engine_setting("discovery_catalog", "mask_token"))
        _PII_PATTERNS = compiled
    return _PII_PATTERNS, _PII_MASK


def _mask_pii(text: str) -> str:
    patterns, token = _pii_patterns()
    parts = _UUID_RE.split(text)
    for index in range(0, len(parts), 2):
        for _cid, pattern in patterns:
            parts[index] = pattern.sub(token, parts[index])
    return "".join(parts)


def _mask_numeric_id(value: int | float) -> Any:
    """Whole numbers that look like customer/phone IDs (long digit runs) are masked, not just text patterns."""
    patterns, token = _pii_patterns()
    text = str(value)
    for cid, pat in patterns:
        if cid == _NUMERIC_ID_CLASS and pat.fullmatch(text):
            return token
    return value


class EngineDigest(str):
    """Digest computed inside the engine and safe to retain through masking."""


def _known_pattern(known: Iterable[str]) -> re.Pattern[str] | None:
    values = sorted({str(k) for k in known if str(k)}, key=len, reverse=True)
    if not values:
        return None
    return re.compile(
        "(?<![A-Za-z0-9])(?:" + "|".join(re.escape(v) for v in values) + ")(?![A-Za-z0-9])", re.IGNORECASE
    )


def scrub_text(text: str, known: Iterable[str] = ()) -> str:
    """Redact secrets and PII patterns, then mask every registered known-sensitive value (hidden names, short IDs)."""
    result = redact_string(text)
    pat = _known_pattern(known)
    if pat is not None:
        result = pat.sub(_pii_patterns()[1], result)
    return result


def redact_string(text: str) -> str:
    """Strip inline credentials, API keys, bearer tokens, connection-string passwords and PII value patterns."""
    result = text
    for pattern, repl in _INLINE_PATTERNS:
        result = pattern.sub(repl, result)
    return _mask_pii(result)


_DUP_SEP = "#"


@dataclass(frozen=True)
class _Known:
    """Registered known-sensitive values (hidden names, short IDs) as a whole-word pattern plus their exact texts."""

    pattern: re.Pattern[str]
    values: frozenset[str]

    def mask_text(self, text: str) -> str:
        return self.pattern.sub(_pii_patterns()[1], text)


def _make_known(values: Iterable[Any]) -> _Known | None:
    texts = frozenset(str(v) for v in values if str(v))
    pat = _known_pattern(texts)
    return _Known(pat, texts) if pat is not None else None


def _mask_key(key: str, known: _Known | None) -> str:
    """Dictionary KEYS are scrubbed too: a canary used as a key must not reach audit.sqlite or a log line."""
    masked = redact_string(key)
    return known.mask_text(masked) if known is not None else masked


def _put_unique(out: dict[str, Any], key: str, value: Any) -> None:
    candidate, count = key, 0
    while candidate in out:
        count += 1
        candidate = f"{key}{_DUP_SEP}{count}"
    out[candidate] = value


def redact_value(
    value: Any, *, key_name: str = "", log_sensitive_text: bool = False, known: _Known | None = None
) -> Any:
    """Recursively redact sensitive keys, user/PII text, inline secret patterns and registered known values."""
    norm_key = key_name.strip().lower()
    if norm_key in _SENSITIVE_KEYS:
        return _REDACTED
    if not log_sensitive_text and (
        norm_key in _SENSITIVE_TEXT_KEYS or norm_key.endswith(_SENSITIVE_TEXT_SUFFIXES)
    ):
        return _REDACTED

    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            _put_unique(
                out,
                _mask_key(str(k), known),
                redact_value(v, key_name=str(k), log_sensitive_text=log_sensitive_text, known=known),
            )
        return out
    if isinstance(value, (list, tuple)):
        return [redact_value(item, log_sensitive_text=log_sensitive_text, known=known) for item in value]
    if isinstance(value, EngineDigest):
        return str(value)
    if isinstance(value, str):
        text = redact_string(value)
        return known.mask_text(text) if known is not None else text
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if known is not None and str(value) in known.values:
            return _pii_patterns()[1]
        return _mask_numeric_id(value)
    return value


def redact_mapping(
    data: dict[str, Any], *, log_sensitive_text: bool = False, known_values: Iterable[Any] = ()
) -> dict[str, Any]:
    """Return a deep-redacted copy of a mapping (keys and values, nested)."""
    return redact_value(  # type: ignore[no-any-return]
        {str(k): v for k, v in data.items()},
        log_sensitive_text=log_sensitive_text,
        known=_make_known(known_values),
    )


def _mask_released(value: Any, known: _Known | None, key_name: str = "") -> Any:
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            _put_unique(out, _mask_key(str(k), known), _mask_released(v, known, str(k)))
        return out
    if isinstance(value, (list, tuple)):
        return [_mask_released(item, known) for item in value]
    if isinstance(value, EngineDigest):
        return str(value)
    if isinstance(value, str):
        text = redact_string(value)
        return known.mask_text(text) if known is not None else text
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if known is not None and str(value) in known.values:
            return _pii_patterns()[1]
        return _mask_numeric_id(value)
    return value


def _mask_enabled(config: Any | None, config_service: Any | None = None) -> bool:
    """Return True unless privacy.mask_customer_data (from config) is explicitly False."""
    if config is None:
        return True
    from autorag.engine.config import ConfigService

    svc = config_service or ConfigService()
    mask_key = str(svc.engine_setting("discovery_catalog", "mask_config_key"))
    value = config.get(mask_key)
    return True if value is None else bool(value)


def mask_released(
    value: Any,
    known_values: Iterable[Any] = (),
    *,
    config: Any | None = None,
    config_service: Any | None = None,
) -> Any:
    """Deep-mask an object that is about to be released to a user: keys and every nested string/number.

    Same PII/secret/known-value rules as the audit redactor but WITHOUT blanking whole fields by their key name, so a
    legitimate answer field keeps its content (and ordinary numbers stay unchanged). Honours privacy.mask_customer_data
    (default true) when ``config`` is supplied.
    """
    if not _mask_enabled(config, config_service):
        return value
    return _mask_released(value, _make_known(known_values))


def _known_only(value: Any, known: _Known | None) -> Any:
    """Registered hidden names / short IDs only (used when privacy.mask_customer_data is off)."""
    if known is None:
        return value
    if isinstance(value, str):
        return known.mask_text(value)
    if isinstance(value, Number) and not isinstance(value, bool) and str(value) in known.values:
        return _pii_patterns()[1]
    return value


def _release_cell(value: Any, cls: str, known: _Known | None, on: bool, config: Any, svc: Any) -> Any:
    if value is None:
        return None
    token = _pii_patterns()[1]
    if cls == RELEASE_AGGREGATE and isinstance(value, Number) and not isinstance(value, bool):
        return value
    if cls == RELEASE_SECRET:
        return token  # never released, whatever the privacy setting says
    if cls not in (RELEASE_PLAIN, RELEASE_AGGREGATE):  # private data and every unknown class: fail closed
        return token if on else _known_only(value, known)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return token
    if isinstance(value, str):
        # `on` was read once for the whole batch: the setting is not read again for every cell (no `config`)
        return mask_released(value, known.values if known is not None else ()) if on else _known_only(value, known)
    if isinstance(value, Number) and not isinstance(value, bool):
        # Typed plain numbers skip pattern checks; an explicitly registered known value still hides.
        return _known_only(value, known)
    if isinstance(value, (dict, list, tuple)):
        return mask_released(value, known.values if known is not None else (), config=config, config_service=svc) if on else value
    return value  # dates, times, bool


def release_rows(
    rows: Sequence[Mapping[str, Any]],
    column_classes: Mapping[str, str],
    known_values: Iterable[Any] = (),
    *,
    config: Any | None = None,
    config_service: Any | None = None,
) -> list[dict[str, Any]]:
    """Mask the rows of a SQL result at the point where they are SHOWN, EXPORTED, LOGGED or sent to a model.

    Decided per column class (sensitive.RELEASE_*): secret = never released (also with masking off); contact_data and
    any column missing from ``column_classes`` = masked while privacy.mask_customer_data is on; plain = text goes through
    mask_released, typed numbers/dates stay unchanged; aggregate (named by the caller) = never changed. Registered hidden
    names stay hidden whatever the setting.
    """
    on = _mask_enabled(config, config_service)
    known = _make_known(known_values)
    secret_policy = build_floor_policy(config_service)
    keys: dict[str, str] = {}  # the column names repeat on every row: each is scrubbed once
    out: list[dict[str, Any]] = []
    for row in rows:
        new: dict[str, Any] = {}
        for k, v in row.items():
            cls = column_classes.get(str(k), RELEASE_CONTACT)
            value_class = secret_policy.value_class(v) if isinstance(v, str) else None
            value_secret = value_class in secret_policy.secret_value_ids or value_class == "card"
            if cls == RELEASE_SECRET or value_secret:
                released = _pii_patterns()[1]
            else:
                released = _release_cell(v, cls, known, on, config, config_service)
            key = keys.get(str(k))
            if key is None:
                key = keys[str(k)] = _mask_key(str(k), known)
            _put_unique(new, key, released)
        out.append(new)
    return out


def make_redacting_processor(
    log_sensitive_text: bool = False, known_values: Iterable[Any] = ()
) -> Callable[..., dict[str, Any]]:
    """Create a structlog processor that strips secrets and user/PII text from every event (same rules as audit)."""
    known = _make_known(known_values)

    def _processor(_logger: Any, _method_name: str, event_dict: dict[str, Any]) -> dict[str, Any]:
        return redact_value(  # type: ignore[no-any-return]
            {str(k): v for k, v in event_dict.items()}, log_sensitive_text=log_sensitive_text, known=known
        )

    return _processor


def configure_audit_logger(
    *,
    sink: Callable[[str], None] | None = None,
    log_sensitive_text: bool = False,
    known_values: Iterable[Any] = (),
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
            make_redacting_processor(log_sensitive_text=log_sensitive_text, known_values=known_values),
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

    def __init__(
        self,
        db_path: Path,
        *,
        log_sensitive_text: bool = False,
        busy_timeout_sec: float | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.log_sensitive_text = log_sensitive_text
        self.busy_timeout_sec = busy_timeout_sec
        self._known_sensitive: set[str] = set()
        self.ensure_schema()

    def add_sensitive_values(self, values: Iterable[Any]) -> None:
        """Register exact values (hidden table/document names, short customer IDs) that must never be written."""
        self._known_sensitive.update(str(v) for v in values if str(v))

    def mask_released(
        self,
        value: Any,
        *,
        config: Any | None = None,
        config_service: Any | None = None,
    ) -> Any:
        """Mask an answer object right before release (registered hidden names and short IDs included)."""
        return mask_released(value, self._known_sensitive, config=config, config_service=config_service)

    def release_rows(
        self,
        rows: Sequence[Mapping[str, Any]],
        column_classes: Mapping[str, str],
        *,
        config: Any | None = None,
        config_service: Any | None = None,
    ) -> list[dict[str, Any]]:
        """Release result rows by column class (registered hidden names and short IDs included)."""
        return release_rows(rows, column_classes, self._known_sensitive, config=config, config_service=config_service)

    def scrub(self, text: str) -> str:
        """Scrub free text (exception strings) with the same rules as audit details."""
        return scrub_text(text, self._known_sensitive)

    def _connect(self) -> sqlite3.Connection:
        if self.busy_timeout_sec is None:
            return sqlite3.connect(self.db_path)
        return sqlite3.connect(self.db_path, timeout=self.busy_timeout_sec)

    def _create_chained_table_and_triggers(self, conn: sqlite3.Connection) -> None:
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

    def ensure_schema(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn:
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute("BEGIN IMMEDIATE")
            try:
                has_table = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='audit_events'"
                ).fetchone()
                if has_table is not None:
                    cols = {
                        str(row[1])
                        for row in conn.execute("PRAGMA table_info(audit_events)").fetchall()
                    }
                    if "prev_event_hash" not in cols or "event_hash" not in cols:
                        cur = conn.execute("SELECT * FROM audit_events ORDER BY rowid ASC")
                        col_names = [str(d[0]) for d in (cur.description or ())]
                        legacy_rows = [list(r) for r in cur.fetchall()]
                        legacy_count = len(legacy_rows)
                        legacy_canonical = json.dumps(
                            {"columns": col_names, "rows": legacy_rows},
                            default=str,
                            sort_keys=True,
                            separators=(",", ":"),
                        )
                        legacy_sha256 = EngineDigest(hashlib.sha256(legacy_canonical.encode("utf-8")).hexdigest())

                        utc_tag = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                        legacy_table = f"audit_events_legacy_{utc_tag}"
                        suffix = 1
                        while (
                            conn.execute(
                                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                                (legacy_table,),
                            ).fetchone()
                            is not None
                        ):
                            legacy_table = f"audit_events_legacy_{utc_tag}_{suffix}"
                            suffix += 1

                        conn.execute("DROP TRIGGER IF EXISTS trg_audit_no_update")
                        conn.execute("DROP TRIGGER IF EXISTS trg_audit_no_delete")
                        rename_stmt = " ".join(
                            ["ALTER TABLE", "audit_events", "RENAME TO", f'"{legacy_table}"']
                        )
                        conn.execute(rename_stmt)
                        for op in ("INSERT", "UPDATE", "DELETE"):
                            conn.execute(
                                f'CREATE TRIGGER "trg_{legacy_table}_no_{op.lower()}" '
                                f'BEFORE {op} ON "{legacy_table}" '
                                "BEGIN "
                                "SELECT RAISE(ABORT, 'legacy audit table is read-only'); "
                                "END;"
                            )

                        self._create_chained_table_and_triggers(conn)
                        ts = datetime.now(timezone.utc).isoformat()
                        details_str = json.dumps(
                            {
                                "legacy_table": legacy_table,
                                "legacy_row_count": legacy_count,
                                "legacy_sha256": legacy_sha256,
                            },
                            sort_keys=True,
                        )
                        local_ip = str(ConfigService().safety_floor("network.engine_host"))
                        ev_hash = _compute_event_hash(
                            timestamp_utc=ts,
                            kind="schema_migration",
                            rule_id="AUDIT-MIGRATE-01",
                            pid=os.getpid(),
                            protocol="SQLITE",
                            remote_ip=local_ip,
                            remote_port=int(get_engine_setting("audit", "sentinel_no_port")),
                            details_json=details_str,
                            prev_event_hash=_GENESIS_HASH,
                        )
                        conn.execute(
                            "INSERT INTO audit_events "
                            f"(timestamp_utc, {_COL_KIND}, rule_id, pid, protocol, remote_ip, remote_port, "
                            "details_json, prev_event_hash, event_hash) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (
                                ts,
                                "schema_migration",
                                "AUDIT-MIGRATE-01",
                                os.getpid(),
                                "SQLITE",
                                local_ip,
                                0,
                                details_str,
                                _GENESIS_HASH,
                                ev_hash,
                            ),
                        )
                        conn.commit()
                        return

                self._create_chained_table_and_triggers(conn)
                conn.commit()
            except Exception:
                conn.rollback()
                raise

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
        before_commit: Callable[[], None] | None = None,
    ) -> None:
        with closing(self._connect()) as conn:
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute("BEGIN IMMEDIATE")
            self.append_event(
                conn,
                kind=kind,
                rule_id=rule_id,
                pid=pid,
                protocol=protocol,
                remote_ip=remote_ip,
                remote_port=remote_port,
                timestamp_utc=timestamp_utc,
                details=details,
            )
            if before_commit is not None:
                try:
                    before_commit()
                except BaseException:
                    conn.rollback()
                    raise
            conn.commit()

    def append_event(
        self,
        conn: sqlite3.Connection,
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
        """Append one chained event inside a transaction the caller already opened (no BEGIN/COMMIT here)."""
        clean_kind, clean_rule, clean_proto, clean_ip = _validate_structured_fields(
            kind=kind,
            rule_id=rule_id,
            protocol=protocol,
            remote_ip=remote_ip,
        )
        ts = timestamp_utc or datetime.now(timezone.utc).isoformat()
        safe_details = redact_mapping(
            details or {}, log_sensitive_text=self.log_sensitive_text, known_values=self._known_sensitive
        )
        details_str = json.dumps(safe_details)  # the stored text keeps the caller's key order (the chain hashes this text as stored)

        row = conn.execute("SELECT event_hash FROM audit_events ORDER BY id DESC LIMIT 1").fetchone()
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

    def verify_chain(self) -> bool:
        """Verify the SHA-256 hash chain across all rows in audit_events."""
        with closing(self._connect()) as conn:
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
