"""auth_acl.sqlite: local accounts, roles, lockout, revocation ledger and bootstrap token (WO-G9-SEC S-A, ACCESS_CONTRACT 5).

Sole runtime authority for local sign-in and session validity. Every admin-reducing change runs inside one
BEGIN IMMEDIATE transaction. Before COMMIT the change is written to a signed, hash-chained ledger as an INTENT that
holds everything needed to finish it (redo). Outcomes:

* crash/power loss between ledger fsync and COMMIT: the next start finds the ledger exactly one entry ahead, the chain
  and MACs valid and the database still at the entry's "before" values, and finishes that entry (audited);
* COMMIT that cannot finish within the configured limit: the entry is closed by a signed "aborted" entry, the action
  fails and everybody else keeps working;
* a half-written LAST ledger line is cut off (audited) only when every earlier line is valid; any other damage, a
  database two or more steps behind, or a "before" mismatch refuses everything (MSG-SEC-08 / MSG-SEC-12).

The ledger is never rolled back. A password hash needed for a redo is sealed (AES-GCM, key derived from the vault key).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import math
import os
import secrets
import sqlite3
import stat
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from autorag.engine.audit import AuditStore
from autorag.engine.auth_session import (
    MSG_EXISTS,
    MSG_LAST_ADMIN,
    MSG_LEDGER_DAMAGED,
    MSG_LOCKED,
    MSG_NOT_SAVED,
    MSG_PASSWORD_CHANGE,
    MSG_REVOKED,
    MSG_ROLE_IN_USE,
    MSG_ROLLBACK,
    MSG_STORE_VERSION,
    AuthError,
    SessionClaims,
    SessionTokenCodec,
    check_new_password,
    deny,
    hash_password,
    refuse,
    verify_password,
)
from autorag.engine.config import ConfigService, EngineConfig
from autorag.engine.win_owner import current_owner_sid, restrict_to_owner

_SECTION = "g9_security"
_EPOCH_KEY = "acl_epoch"
_SEEDED_KEY = "roles_seeded"
_GEN_KEY = "gen_seq"
_VERSION_KEY = "store_version"
_RECOVERY_PENDING_KEY = "recovery_pending"
_RECOVERY_AUDIT_PENDING_KEY = "recovery_audit_pending"
_LAST_RECOVERY_AT_KEY = "last_recovery_at"
_DATA_IDENTITY_KEY = "data_identity_id"
_TABLES_SEEN_KEY = "rights_tables_seen:"
_RULE_ID = "CORE-AUTH-01"
_CAUSE_LOCKED = "locked"
_RESET_ACTION = "password_reset"
_KIND_INTENT = "intent"
_KIND_ABORTED = "aborted"
_KIND_HANDOVER = "key_handover"
_HANDOVER_ACTION = "ledger_key_change"
_LEDGER_FIELDS = (
    "store_version", "kind", "principal_id", "account_id", "action", "before_epoch", "before_gen_seq",
    "acl_epoch", "gen_seq", "arg", "closes", "timestamp", "prev_sha256",
)
_LEDGER_KEYS = frozenset(_LEDGER_FIELDS) | {"sha256", "mac"}
_INT_FIELDS = ("before_epoch", "before_gen_seq", "acl_epoch", "gen_seq")
_EFFECT_ALLOW, _EFFECT_DENY = "allow", "deny"  # the values of policy_gate.Effect
_ACTION_KINDS = {
    "disable": ("user_disabled", True),
    "delete": ("user_deleted", True),
    "role_revoke": ("role_changed", True),
    "policy_revoke": ("role_changed", True),
    "grant_revoke": ("grant_revoked", True),  # a role loses resource rights (app join step B); ledgered like every revocation
    _RESET_ACTION: ("password_reset", False),
}


def denied_resources(db_path: Path) -> tuple[str, ...]:
    """The resource ids some role is denied, read only; none when there is no rights database yet. Any other failure raises."""
    if not Path(db_path).is_file():
        return ()
    with closing(sqlite3.connect(f"{Path(db_path).resolve().as_uri()}?mode=ro", uri=True)) as conn:
        return tuple(str(row[0]) for row in conn.execute("SELECT resource_id FROM role_grants WHERE effect = ?", (_EFFECT_DENY,)))


def derive_key(secret: bytes, label: str) -> bytes:
    """Domain-separated 32-byte key derived from a vault secret (matches SessionTokenCodec.derive)."""
    return hmac.new(secret, b"derive\0" + label.encode("ascii"), hashlib.sha256).digest()


def _write_owner_file(path: Path, data: bytes, svc: ConfigService) -> None:
    """Write ``path`` atomically with owner-only DACL applied to the temp file BEFORE any bytes are written."""
    tmp = path.with_name(f"{path.name}.tmp")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, stat.S_IRUSR | stat.S_IWUSR)
    os.close(fd)
    restrict_to_owner(tmp, svc)
    with tmp.open("wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


class InMemoryVault:
    """In-memory key vault with the same get/set/delete interface as KeyringVault (used in offline tests)."""

    def __init__(self) -> None:
        self._data: dict[str, str] = {}

    def get(self, slot: str) -> str | None:
        return self._data.get(slot)

    def set(self, slot: str, value: str) -> None:
        self._data[slot] = value

    def delete(self, slot: str) -> None:
        self._data.pop(slot, None)


class KeyringVault:
    """OS keyring-backed key vault (service name from g9_security.keyring_service)."""

    def __init__(self, service_name: str) -> None:
        self._service = service_name

    def get(self, slot: str) -> str | None:
        import keyring

        return keyring.get_password(self._service, slot)

    def set(self, slot: str, value: str) -> None:
        import keyring

        keyring.set_password(self._service, slot, value)

    def delete(self, slot: str) -> None:
        import keyring

        try:
            keyring.delete_password(self._service, slot)
        except Exception:
            pass


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


class AuthStore:
    """Local account store with lockout, session generations, role dependencies and a durable revocation ledger."""

    def __init__(
        self,
        db_path: Path,
        cfg: EngineConfig,
        *,
        config_service: ConfigService | None = None,
        codec: SessionTokenCodec | None = None,
        audit_store: AuditStore | None = None,
        ledger_path: Path | None = None,
        ledger_vault: Any | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.db_path = Path(db_path)
        self.cfg = cfg
        self.svc = config_service or ConfigService()
        self.codec = codec
        self.audit_store = audit_store
        self.deny_listener: Callable[[list[str]], None] | None = None  # told of every new DENY, after it stands
        self.ledger_path = Path(ledger_path) if ledger_path is not None else self.db_path.with_name("revocation_ledger.jsonl")
        self.ledger_header_path = self.ledger_path.with_name(f"{self.ledger_path.name}.header")
        self.ledger_vault = ledger_vault
        self._ledger_key_prefix = str(self.svc.engine_setting(_SECTION, "ledger_key_prefix"))
        self._active_key_slot = str(self.svc.engine_setting(_SECTION, "ledger_active_key_id_slot"))
        self._ledger_key_bytes = int(self.svc.engine_setting(_SECTION, "ledger_key_bytes"))
        self._ledger_key_id_bytes = int(self.svc.engine_setting(_SECTION, "ledger_key_id_bytes"))
        self.clock = clock
        self._dummy_hash: str | None = None
        self._store_version = int(self.svc.engine_setting(_SECTION, "store_version"))
        self._busy_sec = float(self.svc.engine_setting(_SECTION, "db_busy_timeout_sec"))
        self._commit_wait_sec = float(self.svc.engine_setting(_SECTION, "commit_wait_limit_sec"))
        self._commit_pause_sec = float(self.svc.engine_setting(_SECTION, "commit_retry_pause_sec"))
        self._nonce_bytes = int(self.svc.engine_setting(_SECTION, "ledger_seal_nonce_bytes"))
        self._tl = threading.local()
        self._abort_lock = threading.Lock()
        self._unclosed_abort: dict[str, Any] | None = None
        self._cut_lock = threading.Lock()
        self._cut_fsync_pending = False
        self._cut_report_offset: int | None = None
        self._fault_hook: Callable[[str], None] | None = None  # test seam: named points between ledger write and COMMIT
        self._ensure_initial_ledger_key()
        self._init_schema()
        try:
            self._ensure_consistent()  # at start: finish a ledger entry that is exactly one step ahead
        except AuthError as exc:
            if exc.message_id == MSG_STORE_VERSION:
                raise
            # any other refusal is raised again by every operation; the object stays usable for the refusal itself

    # ---- plumbing -------------------------------------------------------------------------------------------
    def _fault(self, point: str) -> None:
        hook = self._fault_hook
        if hook is not None:
            hook(point)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=self._busy_sec, isolation_level=None)
        conn.row_factory = sqlite3.Row
        return conn

    def _defer_audit(self, kind: str, principal_id: str, **extra: Any) -> None:
        pending = getattr(self._tl, "audits", None)
        if pending is None:
            pending = self._tl.audits = []
        pending.append((kind, principal_id, extra))

    def _flush_audits(self) -> None:
        pending = getattr(self._tl, "audits", None) or []
        self._tl.audits = []
        for kind, principal_id, extra in pending:
            self._audit(kind, principal_id, **extra)

    @contextmanager
    def _tx(self, *, reconcile: bool = True) -> Iterator[sqlite3.Connection]:
        with closing(self._connect()) as conn:
            try:
                conn.execute("BEGIN IMMEDIATE")
            except sqlite3.Error as exc:
                raise refuse(self.svc, MSG_NOT_SAVED) from exc
            self._tl.intent = None
            self._tl.audits = []
            try:
                if reconcile:
                    self._reconcile(conn)
                yield conn
            except BaseException:
                self._abort_open_intent(conn)
                self._tl.audits = []
                try:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            self._commit(conn)
            self._tl.intent = None
            self._fault("after_commit")
            self._flush_audits()

    def _commit(self, conn: sqlite3.Connection) -> None:
        """COMMIT with bounded retries; if it cannot finish the open ledger entry is closed as aborted and the action fails."""
        self._fault("before_commit")
        give_up = time.monotonic() + self._commit_wait_sec
        failure: BaseException | None = None
        while True:
            try:
                conn.execute("COMMIT")
                return
            except sqlite3.Error as exc:
                failure = exc
            if not conn.in_transaction or time.monotonic() >= give_up:
                break
            time.sleep(self._commit_pause_sec)
        self._abort_open_intent(conn)
        self._tl.audits = []
        try:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise refuse(self.svc, MSG_NOT_SAVED) from failure

    def _ensure_initial_ledger_key(self) -> None:
        """When a vault is attached to a fresh store, create the first per-id ledger key and active pointer."""
        if self.ledger_vault is None:
            return
        if self.ledger_vault.get(self._active_key_slot) is not None:
            return
        if self.ledger_header_path.exists() or self.ledger_path.exists():
            return
        key_id = secrets.token_hex(self._ledger_key_id_bytes)
        key_hex = secrets.token_bytes(self._ledger_key_bytes).hex()
        self.ledger_vault.set(f"{self._ledger_key_prefix}{key_id}", key_hex)
        self.ledger_vault.set(self._active_key_slot, key_id)

    def _read_header(self) -> dict[str, Any] | None:
        if not self.ledger_header_path.exists():
            return None
        try:
            data = json.loads(self.ledger_header_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise self._damaged(exc) from exc
        if not isinstance(data, dict) or not _is_int(data.get("store_version")):
            raise self._damaged()
        return data

    def _write_ledger_header(self, initial_key_id: str | None = None) -> None:
        """Persist store_version (and immutable initial_key_id when using a vault) with owner-only DACL before bytes."""
        doc: dict[str, Any] = {"store_version": self._store_version}
        if initial_key_id is not None:
            doc["initial_key_id"] = initial_key_id
        elif self.ledger_vault is not None:
            active = self.ledger_vault.get(self._active_key_slot)
            if not active:
                raise self._damaged()
            doc["initial_key_id"] = str(active)
        payload = json.dumps(doc, sort_keys=True).encode("utf-8") + b"\n"
        _write_owner_file(self.ledger_header_path, payload, self.svc)

    def _check_ledger_header(self, db_version: int) -> None:
        """Verify the ledger header marker matches the DB version marker; mismatch is MSG-SEC-12."""
        data = self._read_header()
        if data is None:
            return
        if int(data["store_version"]) != db_version:
            raise self._damaged()

    def _check_version(self, conn: sqlite3.Connection) -> None:
        """No migration code: a store without this app's version marker (older, newer or unmarked) is refused untouched."""
        try:
            row = conn.execute("SELECT value FROM meta WHERE key = ?", (_VERSION_KEY,)).fetchone()
        except sqlite3.OperationalError:
            row = None
        if row is None or int(row[0]) != self._store_version:
            raise refuse(self.svc, MSG_STORE_VERSION)
        self._check_ledger_header(int(row[0]))

    def _init_schema(self) -> None:
        with self._tx(reconcile=False) as conn:
            known = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            if known:  # an existing store must carry exactly this version; nothing is created or altered in it
                self._check_version(conn)
            else:
                self._check_ledger_header(self._store_version)
            conn.execute(
                "CREATE TABLE IF NOT EXISTS users (principal_id TEXT PRIMARY KEY, account_id TEXT NOT NULL, password_hash TEXT NOT NULL, "
                "active INTEGER NOT NULL, failed_attempts INTEGER NOT NULL, locked_until REAL NOT NULL, "
                "session_generation INTEGER NOT NULL, must_change INTEGER NOT NULL)"
            )
            conn.execute("CREATE TABLE IF NOT EXISTS roles (name TEXT PRIMARY KEY, can_admin INTEGER NOT NULL)")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS user_roles (principal_id TEXT NOT NULL, role_name TEXT NOT NULL, "
                "untrusted INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (principal_id, role_name))"
            )
            # resource rights per role (app join step B: the one store of grants; AclStore and PolicyGate read them from here).
            # Deny by default: a resource without an ALLOW row of one of the user's trusted roles is never readable.
            conn.execute(
                "CREATE TABLE IF NOT EXISTS role_grants (role_name TEXT NOT NULL, resource_id TEXT NOT NULL, effect TEXT NOT NULL, "
                "PRIMARY KEY (role_name, resource_id))"
            )
            conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value INTEGER NOT NULL)")
            conn.execute("CREATE TABLE IF NOT EXISTS meta_text (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            conn.execute("INSERT OR IGNORE INTO meta (key, value) VALUES (?, 0)", (_EPOCH_KEY,))
            conn.execute("INSERT OR IGNORE INTO meta (key, value) VALUES (?, 0)", (_GEN_KEY,))
            conn.execute("INSERT OR IGNORE INTO meta (key, value) VALUES (?, ?)", (_VERSION_KEY, self._store_version))
            seeded = conn.execute("SELECT value FROM meta WHERE key = ?", (_SEEDED_KEY,)).fetchone()
            if seeded is None:
                for item in self.cfg.get("roles.definitions") or []:
                    conn.execute(
                        "INSERT OR IGNORE INTO roles (name, can_admin) VALUES (?, ?)",
                        (str(item["name"]), int(bool(item.get("can_admin")))),
                    )
                conn.execute("INSERT INTO meta (key, value) VALUES (?, 1)", (_SEEDED_KEY,))
            if not self.ledger_header_path.exists():
                self._write_ledger_header()

    def _audit(self, kind: str, principal_id: str, **extra: Any) -> None:
        if self.audit_store is None:
            return
        self.audit_store.record_event(
            kind=kind,
            rule_id=_RULE_ID,
            pid=os.getpid(),
            protocol="SQLITE",
            remote_ip=str(self.svc.safety_floor("network.engine_host")),
            remote_port=int(self.svc.engine_setting("audit", "sentinel_no_port")),
            details={"principal_id": principal_id, **extra},
        )

    def _now_iso(self) -> str:
        return datetime.fromtimestamp(self.clock(), tz=timezone.utc).isoformat()

    # ---- signed revocation ledger ---------------------------------------------------------------------------------
    def _damaged(self, cause: BaseException | None = None) -> AuthError:
        return refuse(self.svc, MSG_LEDGER_DAMAGED)

    def _ledger_secret(self, key_id: str | None = None) -> bytes:
        assert self.ledger_vault is not None
        kid = key_id if key_id is not None else self.ledger_vault.get(self._active_key_slot)
        if not isinstance(kid, str) or not kid:
            raise self._damaged()
        raw_hex = self.ledger_vault.get(f"{self._ledger_key_prefix}{kid}")
        if not isinstance(raw_hex, str) or not raw_hex:
            raise self._damaged()
        try:
            secret = bytes.fromhex(raw_hex)
        except ValueError as exc:
            raise self._damaged(exc) from exc
        if len(secret) < self._ledger_key_bytes:
            raise self._damaged()
        return secret

    def active_ledger_key_id(self) -> str:
        """Current active ledger key id from the vault (raises MSG-SEC-12 if missing)."""
        if self.ledger_vault is None:
            raise self._damaged()
        kid = self.ledger_vault.get(self._active_key_slot)
        if not isinstance(kid, str) or not kid:
            raise self._damaged()
        return kid

    def _mac_key(self, key_id: str | None = None) -> bytes:
        if self.ledger_vault is not None:
            return derive_key(self._ledger_secret(key_id), "ledger-mac")
        if self.codec is None:
            raise deny(self.svc)
        return self.codec.derive("ledger-mac")

    def _seal_key(self, key_id: str | None = None) -> bytes:
        if self.ledger_vault is not None:
            return derive_key(self._ledger_secret(key_id), "ledger-seal")
        if self.codec is None:
            raise deny(self.svc)
        return self.codec.derive("ledger-seal")

    @staticmethod
    def _record_hash(rec: dict[str, Any]) -> str:
        body = {k: rec[k] for k in _LEDGER_FIELDS}
        return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()

    def _record_mac(self, sha256_hex: str, key_id: str | None = None) -> str:
        return hmac.new(self._mac_key(key_id), sha256_hex.encode("ascii"), hashlib.sha256).hexdigest()

    def _verify_record(self, rec: Any, prev: str, *, key_id: str | None = None) -> str | None:
        if not isinstance(rec, dict) or rec.get("store_version") != self._store_version:
            raise refuse(self.svc, MSG_STORE_VERSION)
        if set(rec) != _LEDGER_KEYS or rec["prev_sha256"] != prev or rec["kind"] not in (_KIND_INTENT, _KIND_ABORTED, _KIND_HANDOVER):
            raise self._damaged()
        if not all(_is_int(rec[k]) for k in _INT_FIELDS) or not isinstance(rec["arg"], dict):
            raise self._damaged()
        if not all(isinstance(rec[k], str) for k in ("sha256", "mac", "closes", "principal_id", "account_id", "action")):
            raise self._damaged()
        if not hmac.compare_digest(rec["sha256"], self._record_hash(rec)):
            raise self._damaged()
        if not hmac.compare_digest(rec["mac"], self._record_mac(rec["sha256"], key_id=key_id)):
            raise self._damaged()
        if rec["kind"] == _KIND_HANDOVER:
            if rec["before_epoch"] != rec["acl_epoch"] or rec["before_gen_seq"] != rec["gen_seq"]:
                raise self._damaged()
            old_id = rec["arg"].get("old_key_id")
            new_id = rec["arg"].get("new_key_id")
            if not isinstance(old_id, str) or not old_id or not isinstance(new_id, str) or not new_id:
                raise self._damaged()
            if key_id is not None and old_id != key_id:
                raise self._damaged()
            return new_id
        return key_id

    def _read_ledger(self, *, allow_handover_promote: bool = False) -> tuple[list[dict[str, Any]], int | None]:
        """Valid records plus the byte offset of an unterminated last line (None if there is none).

        Raises on damage anywhere else. Pure read: cutting a torn tail happens only under the write lock (`_reconcile`).
        When ``ledger_vault`` is attached, walks from ``header.initial_key_id`` through every signed ``key_handover``
        and requires the final active key id to equal vault ``ledger_key_id`` (else MSG-SEC-12).
        """
        active_key_id: str | None = None
        if self.ledger_vault is not None:
            header = self._read_header()
            if header is not None and isinstance(header.get("initial_key_id"), str) and header["initial_key_id"]:
                active_key_id = str(header["initial_key_id"])
            else:
                active_key_id = self.active_ledger_key_id()
        if not self.ledger_path.exists():
            if self.ledger_vault is not None:
                if active_key_id != self.active_ledger_key_id():
                    raise self._damaged()
            return [], None
        try:
            raw = self.ledger_path.read_bytes()
        except OSError as exc:
            raise self._damaged(exc) from exc
        torn: int | None = None
        if raw and not raw.endswith(b"\n"):
            torn = raw.rfind(b"\n") + 1
            raw = raw[:torn]
        records: list[dict[str, Any]] = []
        prev = str(self.svc.engine_setting(_SECTION, "ledger_genesis"))
        for line in raw.split(b"\n"):
            if not line.strip():
                continue
            try:
                rec = json.loads(line.decode("utf-8"))
            except (ValueError, UnicodeDecodeError) as exc:
                raise self._damaged(exc) from exc
            active_key_id = self._verify_record(rec, prev, key_id=active_key_id)
            prev = str(rec["sha256"])
            records.append(rec)
        if self.ledger_vault is not None:
            vault_active = self.active_ledger_key_id()
            if active_key_id != vault_active:
                if (
                    allow_handover_promote
                    and records
                    and records[-1]["kind"] == _KIND_HANDOVER
                    and records[-1]["arg"].get("old_key_id") == vault_active
                    and records[-1]["arg"].get("new_key_id") == active_key_id
                    and self.ledger_vault.get(f"{self._ledger_key_prefix}{active_key_id}") is not None
                ):
                    self.ledger_vault.set(self._active_key_slot, str(active_key_id))
                else:
                    raise self._damaged()
        return records, torn

    def rotate_ledger_key(self) -> str:
        """Planned ledger key change: stage new key in vault, fsync signed handover under old key, then switch pointer."""
        if self.ledger_vault is None:
            raise self._damaged()
        with self._tx() as conn:
            old_key_id = self.active_ledger_key_id()
            new_key_id = secrets.token_hex(self._ledger_key_id_bytes)
            new_key_hex = secrets.token_bytes(self._ledger_key_bytes).hex()
            self.ledger_vault.set(f"{self._ledger_key_prefix}{new_key_id}", new_key_hex)
            pinned = (self._epoch(conn), self._generation_seq(conn))
            self._append_ledger(
                _KIND_HANDOVER,
                "",
                "",
                _HANDOVER_ACTION,
                pinned,
                pinned,
                {"old_key_id": old_key_id, "new_key_id": new_key_id},
            )
            self._fault("after_handover_fsync")
            self.ledger_vault.set(self._active_key_slot, new_key_id)
        return new_key_id

    def verify_ledger(self) -> bool:
        """True when every complete ledger record hashes, chains and carries a valid MAC (a torn last line is not counted)."""
        try:
            self._read_ledger()
        except AuthError:
            return False
        return True

    def ledger_actions(self) -> list[tuple[str, str]]:
        """(kind, action) of every ledger record, oldest first (read-only view for tests and the admin audit page)."""
        records, _torn = self._read_ledger()
        return [(str(r["kind"]), str(r["action"])) for r in records]

    # sealed password hash (only needed by a redo; bound to the ledger key when a vault is attached)
    def _seal(self, account_id: str, action: str, epoch: int, plain: str) -> str:
        nonce = secrets.token_bytes(self._nonce_bytes)
        aad = f"{account_id}|{action}|{epoch}".encode("utf-8")
        return base64.b64encode(nonce + AESGCM(self._seal_key()).encrypt(nonce, plain.encode("utf-8"), aad)).decode("ascii")

    def _unseal(self, rec: dict[str, Any]) -> str:
        try:
            blob = base64.b64decode(str(rec["arg"]["sealed_hash"]), validate=True)
            nonce, body = blob[: self._nonce_bytes], blob[self._nonce_bytes :]
            aad = f"{rec['account_id']}|{rec['action']}|{rec['acl_epoch']}".encode("utf-8")
            return AESGCM(self._seal_key()).decrypt(nonce, body, aad).decode("utf-8")
        except (KeyError, TypeError, ValueError, binascii.Error, InvalidTag) as exc:
            raise self._damaged(exc) from exc

    def _append_ledger(
        self,
        kind: str,
        principal_id: str,
        account_id: str,
        action: str,
        before: tuple[int, int],
        after: tuple[int, int],
        arg: dict[str, Any],
        closes: str = "",
    ) -> dict[str, Any]:
        """Append one signed record and fsync it (called with the database write lock held)."""
        records, torn = self._read_ledger()
        if torn is not None:
            raise self._damaged()
        prev = str(records[-1]["sha256"]) if records else str(self.svc.engine_setting(_SECTION, "ledger_genesis"))
        rec: dict[str, Any] = {
            "store_version": self._store_version,
            "kind": kind,
            "principal_id": principal_id,
            "account_id": account_id,
            "action": action,
            "before_epoch": before[0],
            "before_gen_seq": before[1],
            "acl_epoch": after[0],
            "gen_seq": after[1],
            "arg": arg,
            "closes": closes,
            "timestamp": self._now_iso(),
            "prev_sha256": prev,
        }
        rec["sha256"] = self._record_hash(rec)
        rec["mac"] = self._record_mac(rec["sha256"])
        data = (json.dumps(rec, sort_keys=True) + "\n").encode("utf-8")
        size_before = self.ledger_path.stat().st_size if self.ledger_path.exists() else 0
        half = max(1, len(data) // 2)
        try:
            with self.ledger_path.open("ab") as handle:
                handle.write(data[:half])
                handle.flush()
                self._fault("mid_ledger_write")
                handle.write(data[half:])
                handle.flush()
                os.fsync(handle.fileno())
        except OSError as exc:
            cut_ok = self._cut_to(size_before)
            actual_size = self.ledger_path.stat().st_size if self.ledger_path.exists() else 0
            if not cut_ok and actual_size == size_before:
                # File is back at size_before, only fsync failed: mark fsync pending without a torn-tail audit offset.
                with self._cut_lock:
                    self._cut_fsync_pending = True
            if kind == _KIND_INTENT and not cut_ok and actual_size != size_before:
                self._tl.intent = rec  # may be on disk: the abort path closes it with a signed record
            raise deny(self.svc) from exc
        self._fault("after_ledger_fsync")
        return rec

    def _cut_to(self, size: int) -> bool:
        """Remove our own failed/torn tail; True when the file is back to `size` bytes."""
        try:
            with self.ledger_path.open("r+b") as handle:
                handle.truncate(size)
                handle.flush()
                os.fsync(handle.fileno())
            return True
        except OSError:
            return False

    def _fsync_ledger(self) -> bool:
        """Fsync the ledger file without changing its contents; True when safe on disk (or absent)."""
        if not self.ledger_path.exists():
            return True
        try:
            with self.ledger_path.open("r+b") as handle:
                os.fsync(handle.fileno())
            return True
        except OSError:
            return False

    def _append_intent(
        self,
        conn: sqlite3.Connection,
        principal_id: str,
        account_id: str,
        action: str,
        before: tuple[int, int],
        arg: dict[str, Any],
    ) -> None:
        after = (self._epoch(conn), self._generation_seq(conn))
        self._tl.intent = self._append_ledger(_KIND_INTENT, principal_id, account_id, action, before, after, arg)

    def _abort_open_intent(self, conn: sqlite3.Connection | None = None) -> None:
        """Close this transaction's ledger entry with a signed 'aborted' record under the DB write lock.

        If SQLite auto-rolled back during COMMIT (so ``conn.in_transaction`` is False), re-acquire ``BEGIN IMMEDIATE``
        before appending the abort entry so no concurrent writer can interleave. If writing the abort fails, mark
        ``self._unclosed_abort`` so all writes refuse with MSG-SEC-13 and the open intent is never silently redone.
        """
        rec = getattr(self._tl, "intent", None)
        if rec is None:
            return
        self._tl.intent = None
        before = (int(rec["before_epoch"]), int(rec["before_gen_seq"]))
        reacquired = False
        if conn is not None and not conn.in_transaction:
            try:
                conn.execute("BEGIN IMMEDIATE")
                reacquired = True
            except sqlite3.Error:
                with self._abort_lock:
                    self._unclosed_abort = rec
                return
        try:
            self._append_ledger(_KIND_ABORTED, rec["principal_id"], rec["account_id"], rec["action"], before, before, {}, rec["sha256"])
        except (AuthError, OSError):
            with self._abort_lock:
                self._unclosed_abort = rec
        finally:
            if reacquired and conn is not None:
                try:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass

    def _close_unclosed_abort_or_refuse(self) -> None:
        """If an earlier abort could not be written, try to write it first; refuse with MSG-SEC-13 until it succeeds."""
        with self._abort_lock:
            pending = self._unclosed_abort
        if pending is None:
            return
        before = (int(pending["before_epoch"]), int(pending["before_gen_seq"]))
        try:
            self._append_ledger(
                _KIND_ABORTED,
                pending["principal_id"],
                pending["account_id"],
                pending["action"],
                before,
                before,
                {},
                pending["sha256"],
            )
        except (AuthError, OSError) as exc:
            raise refuse(self.svc, MSG_NOT_SAVED) from exc
        with self._abort_lock:
            if self._unclosed_abort is pending:
                self._unclosed_abort = None

    def _consistent_read_only(self, conn: sqlite3.Connection) -> bool:
        self._check_version(conn)
        if self._get_meta_text(conn, _RECOVERY_PENDING_KEY):
            return False
        if self._get_meta_text(conn, _RECOVERY_AUDIT_PENDING_KEY):
            return False
        with self._abort_lock:
            if self._unclosed_abort is not None:
                return False
        with self._cut_lock:
            if self._cut_fsync_pending:
                return False
        records, torn = self._read_ledger()
        if torn is not None:
            return False
        if not records:
            return True
        last = records[-1]
        return self._epoch(conn) >= int(last["acl_epoch"]) and self._generation_seq(conn) >= int(last["gen_seq"])

    def _ensure_consistent(self) -> None:
        with closing(self._connect()) as conn:
            if self._consistent_read_only(conn):
                return
        with self._tx():  # reconciles under the write lock: finishes a one-step-ahead entry, cuts a torn tail, or refuses
            pass

    def _reconcile(self, conn: sqlite3.Connection) -> None:
        """Called right after BEGIN IMMEDIATE: DB and ledger must agree, or exactly one valid entry is finished."""
        self._check_version(conn)
        if self._get_meta_text(conn, _RECOVERY_PENDING_KEY):
            raise self._damaged()
        self._flush_recovery_audit_pending(conn)
        self._close_unclosed_abort_or_refuse()
        records, torn = self._read_ledger(allow_handover_promote=True)
        with self._cut_lock:
            fsync_pending = self._cut_fsync_pending
            report_offset = self._cut_report_offset
        if torn is not None:  # chain up to the torn line is valid (checked by _read_ledger): cut at the FRESH offset
            if not self._cut_to(torn):
                with self._cut_lock:
                    self._cut_fsync_pending = True
                    if self._cut_report_offset is None:
                        self._cut_report_offset = torn
                raise self._damaged()
            with self._cut_lock:
                self._cut_fsync_pending = False
                self._cut_report_offset = None
            self._defer_audit("ledger_tail_cut", "", cut_at_byte=report_offset if report_offset is not None else torn)
        elif fsync_pending:  # no torn tail: never truncate; fsync the file as it is
            if not self._fsync_ledger():
                raise self._damaged()
            with self._cut_lock:
                self._cut_fsync_pending = False
                self._cut_report_offset = None
            if report_offset is not None:
                self._defer_audit("ledger_tail_cut", "", cut_at_byte=report_offset)
        if not records:
            return
        last = records[-1]
        epoch, gen = self._epoch(conn), self._generation_seq(conn)
        if epoch >= int(last["acl_epoch"]) and gen >= int(last["gen_seq"]):
            return
        if last["kind"] == _KIND_INTENT and epoch == int(last["before_epoch"]) and gen == int(last["before_gen_seq"]):
            self._redo(conn, last)
            return
        raise AuthError(MSG_ROLLBACK, self.svc.get_message(MSG_ROLLBACK))

    def _redo(self, conn: sqlite3.Connection, rec: dict[str, Any]) -> None:
        """Finish the one ledger entry that is ahead of the database (idempotent: the same final state every time)."""
        pid, account_id, action = str(rec["principal_id"]), str(rec["account_id"]), str(rec["action"])
        if action == "grant_revoke":  # a role-level revocation names no account
            role = str(rec["arg"].get("role"))
            for resource in rec["arg"].get("resources") or ():
                conn.execute("DELETE FROM role_grants WHERE role_name = ? AND resource_id = ?", (role, str(resource)))
            conn.execute("UPDATE meta SET value = ? WHERE key = ?", (int(rec["acl_epoch"]), _EPOCH_KEY))
            kind, _revokes = _ACTION_KINDS[action]
            self._defer_audit("ledger_redo", pid, action=action, acl_epoch=int(rec["acl_epoch"]))
            self._defer_audit(kind, pid, acl_epoch=int(rec["acl_epoch"]), role=role)
            self._defer_audit("acl_revoked", pid, acl_epoch=int(rec["acl_epoch"]), action=action)
            return
        row = self._user(conn, pid)
        if row is None or str(row["account_id"]) != account_id:
            raise AuthError(MSG_ROLLBACK, self.svc.get_message(MSG_ROLLBACK))
        gen = int(rec["gen_seq"])
        if action == "disable":
            conn.execute("UPDATE users SET active = 0 WHERE principal_id = ?", (pid,))
        elif action == "delete":
            conn.execute("DELETE FROM user_roles WHERE principal_id = ?", (pid,))
            conn.execute("DELETE FROM users WHERE principal_id = ?", (pid,))
        elif action == "role_revoke":
            conn.execute("DELETE FROM user_roles WHERE principal_id = ? AND role_name = ?", (pid, str(rec["arg"].get("role"))))
        elif action == _RESET_ACTION:
            conn.execute(
                "UPDATE users SET password_hash = ?, must_change = ?, failed_attempts = 0, locked_until = 0 WHERE principal_id = ?",
                (self._unseal(rec), int(bool(rec["arg"].get("must_change"))), pid),
            )
        elif action != "policy_revoke":
            raise self._damaged()
        if action != "delete":
            conn.execute("UPDATE users SET session_generation = ? WHERE principal_id = ?", (gen, pid))
        conn.execute("UPDATE meta SET value = ? WHERE key = ?", (int(rec["acl_epoch"]), _EPOCH_KEY))
        conn.execute("UPDATE meta SET value = ? WHERE key = ?", (gen, _GEN_KEY))
        kind, revokes = _ACTION_KINDS[action]
        self._defer_audit("ledger_redo", pid, action=action, acl_epoch=int(rec["acl_epoch"]))
        self._defer_audit(kind, pid, acl_epoch=int(rec["acl_epoch"]))
        if revokes:
            self._defer_audit("acl_revoked", pid, acl_epoch=int(rec["acl_epoch"]), action=action)

    # ---- reads --------------------------------------------------------------------------------------------------
    @staticmethod
    def _epoch(conn: sqlite3.Connection) -> int:
        return int(conn.execute("SELECT value FROM meta WHERE key = ?", (_EPOCH_KEY,)).fetchone()[0])

    def one_user_per_role_set(self) -> list[str]:
        """One active user for every different set of roles: people with the same roles have the same rights."""
        with closing(self._connect()) as conn:
            users = [str(r[0]) for r in conn.execute("SELECT principal_id FROM users WHERE active = 1 ORDER BY principal_id")]
            held: dict[str, list[str]] = {}
            for user, role, untrusted in conn.execute(
                    "SELECT principal_id, role_name, untrusted FROM user_roles ORDER BY role_name"):
                held.setdefault(str(user), []).append(f"{role}/{untrusted}")
        first: dict[tuple[str, ...], str] = {}
        for user in users:
            if user in held:
                first.setdefault(tuple(held[user]), user)
        return list(first.values())

    def acl_epoch(self) -> int:
        with closing(self._connect()) as conn:
            return self._epoch(conn)

    @staticmethod
    def _generation_seq(conn: sqlite3.Connection) -> int:
        return int(conn.execute("SELECT value FROM meta WHERE key = ?", (_GEN_KEY,)).fetchone()[0])

    @staticmethod
    def _next_generation(conn: sqlite3.Connection) -> int:
        """Globally increasing session generation: never reused by another account or by a recreated principal."""
        conn.execute("UPDATE meta SET value = value + 1 WHERE key = ?", (_GEN_KEY,))
        return int(conn.execute("SELECT value FROM meta WHERE key = ?", (_GEN_KEY,)).fetchone()[0])

    def account_id(self, principal_id: str) -> str:
        """Immutable random identifier of the account incarnation (a recreated name gets a new one)."""
        with closing(self._connect()) as conn:
            row = self._user(conn, principal_id)
            if row is None:
                raise deny(self.svc)
            return str(row["account_id"])

    def _user(self, conn: sqlite3.Connection, principal_id: str) -> sqlite3.Row | None:
        return conn.execute("SELECT * FROM users WHERE principal_id = ?", (principal_id,)).fetchone()

    def session_generation(self, principal_id: str) -> int:
        with closing(self._connect()) as conn:
            row = self._user(conn, principal_id)
            if row is None:
                raise deny(self.svc)
            return int(row["session_generation"])

    def must_change_password(self, principal_id: str) -> bool:
        with closing(self._connect()) as conn:
            row = self._user(conn, principal_id)
            return bool(row["must_change"]) if row is not None else False

    def user_count(self) -> int:
        with closing(self._connect()) as conn:
            return int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])

    def tables_seen(self, source_id: str) -> frozenset[str] | None:
        """The tables of a source that the rights page offered when rights were last saved; None = never saved."""
        with closing(self._connect()) as conn:
            raw = self._get_meta_text(conn, _TABLES_SEEN_KEY + source_id)
        return None if raw is None else frozenset(json.loads(raw))

    def note_tables_seen(self, source_id: str, paths: Iterable[str]) -> None:
        with self._tx() as conn:
            self._set_meta_text(conn, _TABLES_SEEN_KEY + source_id, json.dumps(sorted(paths)))

    @staticmethod
    def _get_meta_text(conn: sqlite3.Connection, key: str) -> str | None:
        try:
            row = conn.execute("SELECT value FROM meta_text WHERE key = ?", (key,)).fetchone()
        except sqlite3.OperationalError:
            return None
        return str(row[0]) if row is not None else None

    @staticmethod
    def _set_meta_text(conn: sqlite3.Connection, key: str, value: str) -> None:
        conn.execute(
            "INSERT INTO meta_text (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    @staticmethod
    def _del_meta_text(conn: sqlite3.Connection, key: str) -> None:
        try:
            conn.execute("DELETE FROM meta_text WHERE key = ?", (key,))
        except sqlite3.OperationalError:
            pass

    def _flush_recovery_audit_pending(self, conn: sqlite3.Connection) -> None:
        """Flush meta_text.recovery_audit_pending to AuditStore and clear it only after AuditStore commits."""
        raw = self._get_meta_text(conn, _RECOVERY_AUDIT_PENDING_KEY)
        if not raw:
            return
        if self.audit_store is None:
            return
        try:
            details = json.loads(raw)
        except ValueError:
            return
        if not isinstance(details, dict):
            return
        self.audit_store.record_event(
            kind="owner_recovery",
            rule_id=_RULE_ID,
            pid=os.getpid(),
            protocol="SQLITE",
            remote_ip=str(self.svc.safety_floor("network.engine_host")),
            remote_port=int(self.svc.engine_setting("audit", "sentinel_no_port")),
            details=details,
        )
        self._del_meta_text(conn, _RECOVERY_AUDIT_PENDING_KEY)

    def flush_recovery_audit_pending(self) -> None:
        """Public helper called at the end of Step 6 recovery to flush the pending audit row."""
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._flush_recovery_audit_pending(conn)
                conn.execute("COMMIT")
            except BaseException:
                try:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise

    def recovery_pending(self) -> str | None:
        with closing(self._connect()) as conn:
            return self._get_meta_text(conn, _RECOVERY_PENDING_KEY)

    def last_recovery_at(self) -> str | None:
        with closing(self._connect()) as conn:
            return self._get_meta_text(conn, _LAST_RECOVERY_AT_KEY)

    def data_identity_id(self) -> str | None:
        with closing(self._connect()) as conn:
            return self._get_meta_text(conn, _DATA_IDENTITY_KEY)

    def untrusted_rights(self) -> list[tuple[str, str]]:
        """Return (principal_id, role_name) pairs currently marked untrusted/disabled after recovery."""
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT principal_id, role_name FROM user_roles WHERE untrusted = 1 ORDER BY principal_id, role_name"
            ).fetchall()
            return [(str(r[0]), str(r[1])) for r in rows]

    def trusted_roles(self, principal_id: str) -> list[str]:
        """Return only trusted (enabled) role names for ``principal_id``."""
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT role_name FROM user_roles WHERE principal_id = ? AND untrusted = 0 ORDER BY role_name",
                (principal_id,),
            ).fetchall()
            return [str(r[0]) for r in rows]

    def confirm_right(self, admin_token: str, principal_id: str, role_name: str) -> None:
        """Re-enable one untrusted right after recovery; caller must hold a valid token for a trusted active admin."""
        claims = self.validate(admin_token)
        with self._tx() as conn:
            is_trusted_admin = conn.execute(
                "SELECT 1 FROM users u JOIN user_roles ur ON ur.principal_id = u.principal_id "
                "JOIN roles r ON r.name = ur.role_name "
                "WHERE u.principal_id = ? AND u.active = 1 AND ur.untrusted = 0 AND r.can_admin = 1",
                (claims.principal_id,),
            ).fetchone()
            if is_trusted_admin is None:
                raise deny(self.svc)
            cur = conn.execute(
                "UPDATE user_roles SET untrusted = 0 WHERE principal_id = ? AND role_name = ? AND untrusted = 1",
                (principal_id, role_name),
            )
            if cur.rowcount != 1:
                raise deny(self.svc)
        self._audit("right_confirmed", principal_id, confirmed_by=claims.principal_id, role=role_name)

    @staticmethod
    def _admin_count(conn: sqlite3.Connection) -> int:
        return int(
            conn.execute(
                "SELECT COUNT(DISTINCT u.principal_id) FROM users u JOIN user_roles ur ON ur.principal_id = u.principal_id "
                "JOIN roles r ON r.name = ur.role_name WHERE u.active = 1 AND r.can_admin = 1 AND ur.untrusted = 0"
            ).fetchone()[0]
        )

    def first_admin(self) -> str:
        """One active administrator ("" = none): work in the background reads with these rights."""
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT u.principal_id FROM users u JOIN user_roles ur ON ur.principal_id = u.principal_id "
                "JOIN roles r ON r.name = ur.role_name WHERE u.active = 1 AND r.can_admin = 1 AND ur.untrusted = 0 "
                "ORDER BY u.principal_id LIMIT 1").fetchone()
        return str(row[0]) if row else ""

    def active_admin_count(self) -> int:
        with closing(self._connect()) as conn:
            return self._admin_count(conn)

    def role_names(self) -> list[str]:
        with closing(self._connect()) as conn:
            return [str(r[0]) for r in conn.execute("SELECT name FROM roles ORDER BY name")]

    def is_admin(self, principal_id: str) -> bool:
        """An active user with a trusted administrator role."""
        with closing(self._connect()) as conn:
            return conn.execute(
                "SELECT 1 FROM users u JOIN user_roles ur ON ur.principal_id = u.principal_id JOIN roles r ON r.name = ur.role_name "
                "WHERE u.principal_id = ? AND u.active = 1 AND ur.untrusted = 0 AND r.can_admin = 1", (principal_id,)
            ).fetchone() is not None

    def audit_admin_action(self, actor: str, action: str, target: str) -> None:
        """One audit row per change made on the admin pages: who (the signed-in admin), what, on which user or role. Names only."""
        self._audit("admin_action", actor, action=action, target=target, acl_epoch=self.acl_epoch())

    def admin_role_names(self) -> list[str]:
        with closing(self._connect()) as conn:
            return [str(r[0]) for r in conn.execute("SELECT name FROM roles WHERE can_admin = 1 ORDER BY name")]

    # ---- roles ----------------------------------------------------------------------------------------------------
    def ensure_role(self, name: str, *, can_admin: bool = False) -> None:
        with self._tx() as conn:
            added = conn.execute("INSERT OR IGNORE INTO roles (name, can_admin) VALUES (?, ?)", (name, int(can_admin))).rowcount
        if added:
            self._audit("role_created", "", role=name, can_admin=bool(can_admin))

    def _role_in_use(self, conn: sqlite3.Connection, name: str) -> bool:
        """Users OR resource rules attached (MSG-SEC-03): a role recreated under the same name never inherits old grants."""
        return (conn.execute("SELECT 1 FROM user_roles WHERE role_name = ?", (name,)).fetchone() is not None
                or conn.execute("SELECT 1 FROM role_grants WHERE role_name = ?", (name,)).fetchone() is not None)

    def delete_role(self, name: str) -> None:
        with self._tx() as conn:
            if self._role_in_use(conn, name):
                raise AuthError(MSG_ROLE_IN_USE, self.svc.get_message(MSG_ROLE_IN_USE, role=name))
            conn.execute("DELETE FROM roles WHERE name = ?", (name,))

    def rename_role(self, old: str, new: str) -> None:
        with self._tx() as conn:
            if self._role_in_use(conn, old):
                raise AuthError(MSG_ROLE_IN_USE, self.svc.get_message(MSG_ROLE_IN_USE, role=old))
            conn.execute("UPDATE roles SET name = ? WHERE name = ?", (new, old))

    # ---- accounts --------------------------------------------------------------------------------------------------
    def create_user(
        self,
        principal_id: str,
        password: str,
        *,
        roles: Iterable[str] = (),
        must_change: bool | None = None,
        require_empty: bool = False,
    ) -> None:
        stored = hash_password(password, self.cfg, config_service=self.svc)
        force = bool(self.cfg.get("auth.force_password_change_on_first_login")) if must_change is None else must_change
        try:
            with self._tx() as conn:
                if require_empty and int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]) > 0:
                    raise deny(self.svc)
                conn.execute(
                    "INSERT INTO users (principal_id, account_id, password_hash, active, failed_attempts, "
                    "locked_until, session_generation, must_change) VALUES (?, ?, ?, 1, 0, 0, ?, ?)",
                    (principal_id, secrets.token_hex(int(self.svc.engine_setting(_SECTION, "account_id_bytes"))),
                     stored, self._next_generation(conn), int(force)),
                )
                for role in roles:
                    known = conn.execute("SELECT 1 FROM roles WHERE name = ?", (role,)).fetchone()
                    if known is None:
                        raise deny(self.svc)
                    conn.execute("INSERT INTO user_roles (principal_id, role_name) VALUES (?, ?)", (principal_id, role))
        except sqlite3.IntegrityError as exc:
            raise AuthError(MSG_EXISTS, self.svc.get_message(MSG_EXISTS, principal_id=principal_id)) from exc
        self._audit("user_created", principal_id, acl_epoch=self.acl_epoch())

    def _verify_or_dummy(self, row: sqlite3.Row | None, password: str) -> bool:
        if row is None:
            if self._dummy_hash is None:
                self._dummy_hash = hash_password(secrets.token_urlsafe(int(self.cfg.get("auth.min_password_length"))), self.cfg, config_service=self.svc)
            verify_password(password, self._dummy_hash, self.cfg, config_service=self.svc)
            return False
        return verify_password(password, str(row["password_hash"]), self.cfg, config_service=self.svc)

    def sign_in(self, principal_id: str, password: str) -> str:
        """Return a session token or raise MSG-ACC-01 (wrong/unknown/disabled) / MSG-ACC-03 (locked)."""
        if self.codec is None:
            raise deny(self.svc)
        now = self.clock()
        failure = False
        locked_minutes = 0
        token = ""
        newly_locked = False
        with self._tx() as conn:  # reconciles first: a one-step-ahead ledger entry is finished before anybody signs in
            row = self._user(conn, principal_id)
            if row is not None and row["active"] and float(row["locked_until"]) > now:
                locked_minutes = int(math.ceil((float(row["locked_until"]) - now) / timedelta(minutes=1).total_seconds()))
            elif self._verify_or_dummy(row, password) and row is not None and row["active"]:
                conn.execute(
                    "UPDATE users SET failed_attempts = 0, locked_until = 0 WHERE principal_id = ?", (principal_id,)
                )
                token = self.codec.issue(principal_id, int(row["session_generation"]))
            else:
                failure = True
                if row is not None and row["active"]:
                    failed = int(row["failed_attempts"]) + 1
                    if failed >= int(self.cfg.get("auth.lockout_after_failures")):
                        until = now + timedelta(minutes=int(self.cfg.get("auth.lockout_duration_min"))).total_seconds()
                        conn.execute(
                            "UPDATE users SET failed_attempts = 0, locked_until = ? WHERE principal_id = ?",
                            (until, principal_id),
                        )
                        newly_locked = True
                    else:
                        conn.execute("UPDATE users SET failed_attempts = ? WHERE principal_id = ?", (failed, principal_id))
        if locked_minutes:
            self._audit("login_failure", principal_id, cause=_CAUSE_LOCKED)
            raise AuthError(MSG_LOCKED, self.svc.get_message(MSG_LOCKED, minutes=locked_minutes))
        if failure:
            self._audit("login_failure", principal_id)
            if newly_locked:
                self._audit("account_locked", principal_id)
            raise deny(self.svc)
        self._audit("login_success", principal_id)
        return token

    def validate(self, token: str, *, for_password_change: bool = False) -> SessionClaims:
        """Authoritative session check on every call: signature, expiry, deletion, active, lock, first-login change, generation.

        A user who must change the password gets a token that is accepted only with `for_password_change=True`.
        """
        if self.codec is None:
            raise deny(self.svc)
        claims = self.codec.peek(token)
        self._ensure_consistent()
        with closing(self._connect()) as conn:
            row = self._user(conn, claims.principal_id)
        revoked = AuthError(MSG_REVOKED, self.svc.get_message(MSG_REVOKED))
        if row is None or not row["active"]:
            raise revoked
        verified = self.codec.verify(token, current_generation=int(row["session_generation"]))
        now = self.clock()
        if float(row["locked_until"]) > now:
            minutes = int(math.ceil((float(row["locked_until"]) - now) / timedelta(minutes=1).total_seconds()))
            raise AuthError(MSG_LOCKED, self.svc.get_message(MSG_LOCKED, minutes=minutes))
        if row["must_change"] and not for_password_change:
            raise AuthError(MSG_PASSWORD_CHANGE, self.svc.get_message(MSG_PASSWORD_CHANGE))
        return verified

    def change_password_with_token(self, token: str, old_password: str, new_password: str) -> None:
        """The only action a first-login (must-change) token may perform."""
        if self.codec is None:
            raise deny(self.svc)
        claims = self.codec.peek(token)
        self._change_password(claims.principal_id, old_password, new_password, token=token)

    def _require_user(self, conn: sqlite3.Connection, principal_id: str) -> sqlite3.Row:
        row = self._user(conn, principal_id)
        if row is None:
            raise deny(self.svc)
        return row

    def _guard_last_admin(self, conn: sqlite3.Connection, before: int) -> None:
        if before > 0 and self._admin_count(conn) == 0:
            raise AuthError(MSG_LAST_ADMIN, self.svc.get_message(MSG_LAST_ADMIN))

    def _revoke(
        self,
        principal_id: str,
        action: str,
        change: Callable[[sqlite3.Connection], None],
        kind: str,
        arg: dict[str, Any] | None = None,
    ) -> None:
        """Atomic revocation: change + epoch/generation bump + ledger INTENT + last-admin guard in one transaction."""
        with self._tx() as conn:
            account_id = str(self._require_user(conn, principal_id)["account_id"])
            before = self._admin_count(conn)
            before_versions = (self._epoch(conn), self._generation_seq(conn))
            change(conn)
            epoch = self._epoch(conn) + 1
            conn.execute("UPDATE meta SET value = ? WHERE key = ?", (epoch, _EPOCH_KEY))
            conn.execute(
                "UPDATE users SET session_generation = ? WHERE principal_id = ?",
                (self._next_generation(conn), principal_id),
            )
            self._guard_last_admin(conn, before)
            self._append_intent(conn, principal_id, account_id, action, before_versions, dict(arg or {}))
        self._audit(kind, principal_id, acl_epoch=epoch)
        self._audit("acl_revoked", principal_id, acl_epoch=epoch, action=action)

    def disable_user(self, principal_id: str) -> None:
        self._revoke(
            principal_id,
            "disable",
            lambda c: c.execute("UPDATE users SET active = 0 WHERE principal_id = ?", (principal_id,)),
            "user_disabled",
        )

    def delete_user(self, principal_id: str) -> None:
        def _delete(conn: sqlite3.Connection) -> None:
            conn.execute("DELETE FROM user_roles WHERE principal_id = ?", (principal_id,))
            conn.execute("DELETE FROM users WHERE principal_id = ?", (principal_id,))

        self._revoke(principal_id, "delete", _delete, "user_deleted")

    def remove_role(self, principal_id: str, role: str) -> None:
        def _remove(conn: sqlite3.Connection) -> None:
            cur = conn.execute(
                "DELETE FROM user_roles WHERE principal_id = ? AND role_name = ?", (principal_id, role)
            )
            if cur.rowcount == 0:
                raise deny(self.svc)

        self._revoke(principal_id, "role_revoke", _remove, "role_changed", {"role": role})

    def revoke_policy(self, principal_id: str) -> None:
        self._revoke(principal_id, "policy_revoke", lambda c: None, "role_changed")

    # ---- resource rights (app join step B) -------------------------------------------------------------------------
    def grant_resource(self, role_name: str, resource_ids: Iterable[str], *, deny_rule: bool = False) -> int:
        """Give (or, with `deny_rule`, explicitly take away) a role's right to resources; the ACL epoch advances, so every cached
        answer made under the old rights is stale. Unknown role = refused. Returns the new epoch."""
        resources = [str(r) for r in resource_ids if str(r)]
        effect = _EFFECT_DENY if deny_rule else _EFFECT_ALLOW
        with self._tx() as conn:
            if conn.execute("SELECT 1 FROM roles WHERE name = ?", (role_name,)).fetchone() is None or not resources:
                raise deny(self.svc)
            for resource in resources:
                conn.execute("INSERT OR REPLACE INTO role_grants (role_name, resource_id, effect) VALUES (?, ?, ?)",
                             (role_name, resource, effect))
            epoch = self._epoch(conn) + 1
            conn.execute("UPDATE meta SET value = ? WHERE key = ?", (epoch, _EPOCH_KEY))
        self._audit("grant_added", "", acl_epoch=epoch, role=role_name, effect=effect)
        if deny_rule and self.deny_listener is not None:
            self.deny_listener(resources)
        return epoch

    def revoke_resource(self, role_name: str, resource_ids: Iterable[str]) -> int:
        """Remove a role's rules on resources. A revocation: epoch bump + ledger INTENT in the same transaction (a restored older
        database is refused by the ledger check, so a removed right never comes back). Returns the new epoch."""
        resources = sorted({str(r) for r in resource_ids if str(r)})
        with self._tx() as conn:
            before = (self._epoch(conn), self._generation_seq(conn))
            for resource in resources:
                conn.execute("DELETE FROM role_grants WHERE role_name = ? AND resource_id = ?", (role_name, resource))
            epoch = before[0] + 1
            conn.execute("UPDATE meta SET value = ? WHERE key = ?", (epoch, _EPOCH_KEY))
            self._append_intent(conn, "", "", "grant_revoke", before, {"role": role_name, "resources": resources})
        self._audit("grant_revoked", "", acl_epoch=epoch, role=role_name)
        self._audit("acl_revoked", "", acl_epoch=epoch, action="grant_revoke")
        return epoch

    def policy_snapshot(self) -> tuple[int, list[tuple[str, bool, tuple[str, ...]]], list[tuple[str, str, str]]]:
        """(epoch, users as (principal, active, trusted roles), rules as (role, resource, effect)) read in ONE transaction, so the
        rights and their epoch always belong together."""
        with closing(self._connect()) as conn:
            conn.execute("BEGIN")
            try:
                epoch = self._epoch(conn)
                users = [(str(r[0]), bool(r[1])) for r in conn.execute("SELECT principal_id, active FROM users ORDER BY principal_id")]
                roles: dict[str, list[str]] = {}
                for pid, role in conn.execute(
                        "SELECT principal_id, role_name FROM user_roles WHERE untrusted = 0 ORDER BY principal_id, role_name"):
                    roles.setdefault(str(pid), []).append(str(role))
                rules = [(str(r[0]), str(r[1]), str(r[2])) for r in conn.execute(
                    "SELECT role_name, resource_id, effect FROM role_grants ORDER BY role_name, resource_id")]
            finally:
                conn.execute("ROLLBACK")
        return epoch, [(pid, active, tuple(roles.get(pid, ()))) for pid, active in users], rules

    def reset_password(self, principal_id: str, new_password: str, *, must_change: bool | None = None) -> None:
        """Admin reset: password floor enforced, lockout cleared, session generation and ACL epoch advance. `must_change` None =
        the setting auth.force_password_change_on_first_login; the admin page passes True (a temporary password)."""
        check_new_password(new_password, self.cfg, self.svc)
        stored = hash_password(new_password, self.cfg, config_service=self.svc)
        force = bool(self.cfg.get("auth.force_password_change_on_first_login")) if must_change is None else must_change
        self._set_password(principal_id, stored, force)
        self._audit("password_reset", principal_id, acl_epoch=self.acl_epoch())

    def unlock_user(self, principal_id: str) -> None:
        with self._tx() as conn:
            self._require_user(conn, principal_id)
            conn.execute("UPDATE users SET failed_attempts = 0, locked_until = 0 WHERE principal_id = ?", (principal_id,))

    def change_password(self, principal_id: str, old_password: str, new_password: str) -> None:
        self._change_password(principal_id, old_password, new_password)

    def _change_password(
        self, principal_id: str, old_password: str, new_password: str, *, token: str | None = None
    ) -> None:
        if self.codec is None:
            raise deny(self.svc)
        with self._tx() as conn:
            row = self._user(conn, principal_id)
            if row is None or not row["active"]:
                raise deny(self.svc)
            now = self.clock()
            if float(row["locked_until"]) > now:
                minutes = int(math.ceil((float(row["locked_until"]) - now) / timedelta(minutes=1).total_seconds()))
                raise AuthError(MSG_LOCKED, self.svc.get_message(MSG_LOCKED, minutes=minutes))
            if token is not None:
                claims = self.codec.verify(token, current_generation=int(row["session_generation"]))
                if claims.principal_id != principal_id:
                    raise deny(self.svc)
            if not verify_password(old_password, str(row["password_hash"]), self.cfg, config_service=self.svc):
                raise deny(self.svc)
            check_new_password(new_password, self.cfg, self.svc)
            stored = hash_password(new_password, self.cfg, config_service=self.svc)
            account_id = str(row["account_id"])
            before_versions = (self._epoch(conn), self._generation_seq(conn))
            generation = self._next_generation(conn)
            cur = conn.execute(
                "UPDATE users SET password_hash = ?, must_change = 0, failed_attempts = 0, locked_until = 0, "
                "session_generation = ? WHERE principal_id = ? AND account_id = ? AND active = 1",
                (stored, generation, principal_id, account_id),
            )
            if cur.rowcount != 1:
                raise deny(self.svc)
            conn.execute("UPDATE meta SET value = value + 1 WHERE key = ?", (_EPOCH_KEY,))
            epoch = self._epoch(conn)
            arg = {"sealed_hash": self._seal(account_id, _RESET_ACTION, epoch, stored), "must_change": False}
            self._append_intent(conn, principal_id, account_id, _RESET_ACTION, before_versions, arg)
        self._audit("password_reset", principal_id, acl_epoch=epoch)

    def _set_password(self, principal_id: str, stored: str, must_change: bool) -> None:
        if self.codec is None:
            raise deny(self.svc)
        with self._tx() as conn:
            account_id = str(self._require_user(conn, principal_id)["account_id"])
            before_versions = (self._epoch(conn), self._generation_seq(conn))
            conn.execute(
                "UPDATE users SET password_hash = ?, must_change = ?, failed_attempts = 0, locked_until = 0, "
                "session_generation = ? WHERE principal_id = ?",
                (stored, int(must_change), self._next_generation(conn), principal_id),
            )
            conn.execute("UPDATE meta SET value = value + 1 WHERE key = ?", (_EPOCH_KEY,))
            epoch = self._epoch(conn)
            # the hash is sealed (never the password): only a redo after a crash needs it
            arg = {"sealed_hash": self._seal(account_id, _RESET_ACTION, epoch, stored), "must_change": bool(must_change)}
            self._append_intent(conn, principal_id, account_id, _RESET_ACTION, before_versions, arg)


class BootstrapManager:
    """One-time first-admin token (ACCESS_CONTRACT 5.1): owner-bound, expiring, single use, never shown to a browser.

    The owner is the OS user of the running process (SID read from the process token); callers cannot name an owner.
    The token file gets an owner-only DACL and the DACL can be read back (`win_owner.read_acl`).
    """

    def __init__(
        self,
        store: AuthStore,
        token_path: Path,
        cfg: EngineConfig,
        *,
        config_service: ConfigService | None = None,
        clock: Callable[[], float] = time.time,
        sid_provider: Callable[[], str] | None = None,
    ) -> None:
        self.store = store
        self.token_path = Path(token_path)
        self.cfg = cfg
        self.svc = config_service or ConfigService()
        self.clock = clock
        self._sid = sid_provider or (lambda: current_owner_sid(self.svc))

    def required(self) -> bool:
        return self.store.user_count() == 0

    def setup_message(self) -> str:
        """MSG-ACC-05 text for the owner launcher (the wizard itself belongs to G8)."""
        return self.svc.get_message("MSG-ACC-05", minutes=int(self.cfg.get("auth.bootstrap_token_ttl_min")))

    def issue(self) -> str:
        """Create a fresh token file readable only by the owning OS user; refuses once any user exists."""
        if not self.required():
            raise deny(self.svc)
        token = secrets.token_urlsafe(int(self.svc.engine_setting(_SECTION, "bootstrap_token_bytes")))
        expires = self.clock() + timedelta(minutes=int(self.cfg.get("auth.bootstrap_token_ttl_min"))).total_seconds()
        payload = json.dumps({"owner": self._sid(), "token": token, "expires_at": expires})
        fd = os.open(self.token_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, stat.S_IRUSR | stat.S_IWUSR)
        os.close(fd)
        restrict_to_owner(self.token_path, self.svc)  # DACL first: the secret is written only after it is owner-only
        with open(self.token_path, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        return token

    def _load(self) -> str:
        try:
            doc = json.loads(self.token_path.read_text(encoding="utf-8"))
            owner_ok = hmac.compare_digest(str(doc["owner"]).encode("utf-8"), str(self._sid()).encode("utf-8"))
            expired = float(doc["expires_at"]) < self.clock()
            token = str(doc["token"])
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise deny(self.svc) from exc
        if not owner_ok:
            raise deny(self.svc)
        if expired:
            self._discard_token()
            raise deny(self.svc)
        return token

    def _discard_token(self) -> None:
        """Remove the used or expired token file. On Windows a concurrent attempt that is reading it in _load() holds it
        open for a moment and unlink fails (sharing violation): retry for a bounded time, then leave it. A left-over
        token can do nothing: once an admin exists, create_first_admin() is refused (require_empty) and so is issue()."""
        end = time.monotonic() + float(self.svc.engine_setting(_SECTION, "commit_wait_limit_sec"))
        pause = float(self.svc.engine_setting(_SECTION, "commit_retry_pause_sec"))
        while True:
            try:
                self.token_path.unlink(missing_ok=True)
                return
            except PermissionError:
                if time.monotonic() >= end:
                    return
                time.sleep(pause)

    def reveal_to_launcher(self) -> str:
        """Only the owner launcher (same OS user as the token) gets the token; anyone else gets MSG-ACC-01 and zero bytes."""
        return self._load()

    def create_first_admin(self, presented_token: str, principal_id: str, password: str) -> None:
        expected = self._load()
        if not hmac.compare_digest(str(presented_token).encode("utf-8"), expected.encode("utf-8")):
            raise deny(self.svc)
        # emptiness is re-checked inside the creation transaction, so concurrent attempts create exactly one admin
        self.store.create_user(
            principal_id, password, roles=self.store.admin_role_names()[:1], must_change=False, require_empty=True
        )
        self._discard_token()  # the admin exists now: a failing unlink must not turn this success into an error
