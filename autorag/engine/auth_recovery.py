"""Owner-checked recovery primitives, recovery code rules, and empty-store reset (G9 round 3).

The recovery-only web adapter is in ``autorag.ui.recovery_server``; the normal app never mounts it.
Zero code material (plaintext, hash, salt, length, prefix, derived bytes) ever reaches audit or logs.
Every temp file gets ``restrict_to_owner`` BEFORE any bytes are written (mirroring ``BootstrapManager.issue``).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import stat
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from autorag.engine.audit import AuditStore
from autorag.engine.auth_session import (
    MSG_LEDGER_DAMAGED,
    AuthError,
    SessionTokenCodec,
    deny,
    refuse,
    verify_password,
)
from autorag.engine.auth_store import (
    _DATA_IDENTITY_KEY,
    _EPOCH_KEY,
    _GEN_KEY,
    _LAST_RECOVERY_AT_KEY,
    _RECOVERY_AUDIT_PENDING_KEY,
    _RECOVERY_PENDING_KEY,
    _RULE_ID,
    _SECTION,
    AuthStore,
    _write_owner_file,
)
from autorag.engine.config import ConfigService, EngineConfig
from autorag.engine.win_owner import current_owner_sid, path_owner_sid, restrict_to_owner

_PENDING_FINALIZE_PREFIX = "finalize:"
_PENDING_CODE_ROTATED_PREFIX = "code_rotated:"

def start_again_loss_statement(config_service: ConfigService | None = None) -> str:
    """Return the configured loss disclosure shown before an empty-store reset (OWN-10)."""
    svc = config_service or ConfigService()
    return str(svc.engine_setting(_SECTION, "start_again_loss_statement"))


def _create_owner_tmp(tmp_path: Path, data: bytes, svc: ConfigService) -> Path:
    """Create ``tmp_path`` empty, apply owner-only DACL BEFORE writing bytes, write, flush and fsync."""
    tmp_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, stat.S_IRUSR | stat.S_IWUSR)
    os.close(fd)
    restrict_to_owner(tmp_path, svc)
    with tmp_path.open("wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    return tmp_path


class RecoveryCodeStore:
    """Salted slow-hash recovery code file stored outside the OS vault with owner-only DACL and locked backoff."""

    def __init__(
        self,
        data_dir: Path,
        *,
        config_service: ConfigService | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.svc = config_service or ConfigService()
        self.clock = clock
        self.file_path = self.data_dir / str(self.svc.engine_setting(_SECTION, "recovery_code_file"))
        self.lock_path = self.data_dir / str(self.svc.engine_setting(_SECTION, "recovery_code_lock_file"))
        self._version = int(self.svc.engine_setting(_SECTION, "recovery_code_version"))
        self._code_bytes = int(self.svc.engine_setting(_SECTION, "recovery_code_bytes"))
        self._salt_bytes = int(self.svc.engine_setting(_SECTION, "recovery_salt_bytes"))
        self._kdf_default = str(self.svc.engine_setting(_SECTION, "recovery_kdf"))
        self._kdf_fallback = str(self.svc.engine_setting(_SECTION, "recovery_kdf_fallback"))
        self._scrypt_n = int(self.svc.engine_setting(_SECTION, "recovery_scrypt_n"))
        self._scrypt_r = int(self.svc.engine_setting(_SECTION, "recovery_scrypt_r"))
        self._scrypt_p = int(self.svc.engine_setting(_SECTION, "recovery_scrypt_p"))
        self._scrypt_dklen = int(self.svc.engine_setting(_SECTION, "recovery_scrypt_dklen"))
        self._min_n = int(self.svc.engine_setting(_SECTION, "recovery_scrypt_min_n"))
        self._min_r = int(self.svc.engine_setting(_SECTION, "recovery_scrypt_min_r"))
        self._min_p = int(self.svc.engine_setting(_SECTION, "recovery_scrypt_min_p"))
        self._min_dklen = int(self.svc.engine_setting(_SECTION, "recovery_scrypt_min_dklen"))
        self._pbkdf2_iters = int(self.svc.engine_setting(_SECTION, "recovery_pbkdf2_iterations"))
        self._min_pbkdf2_iters = int(self.svc.engine_setting(_SECTION, "recovery_pbkdf2_min_iterations"))
        self._backoff_base = float(self.svc.engine_setting(_SECTION, "recovery_backoff_base_sec"))
        self._backoff_max = float(self.svc.engine_setting(_SECTION, "recovery_backoff_max_sec"))
        self._lock_timeout = float(self.svc.engine_setting(_SECTION, "recovery_lock_timeout_sec"))
        self._lock_poll = float(self.svc.engine_setting(_SECTION, "recovery_lock_poll_sec"))
        self._thread_lock = threading.RLock()
        self._lock_depth = threading.local()

    @contextmanager
    def _code_lock(self) -> Iterator[None]:
        """Exclusive local lockfile (owner-only) serializing Step 0 wrong-code backoff updates."""
        with self._thread_lock:
            depth = int(getattr(self._lock_depth, "value", 0))
            if depth:
                self._lock_depth.value = depth + 1
                try:
                    yield
                finally:
                    self._lock_depth.value = depth
                return
            self.lock_path.parent.mkdir(parents=True, exist_ok=True)
            from autorag.engine.knowledge_store import KnowledgeStore

            fd = os.open(self.lock_path, os.O_RDWR | os.O_CREAT, stat.S_IRUSR | stat.S_IWUSR)
            try:
                restrict_to_owner(self.lock_path, self.svc)
                deadline = time.monotonic() + self._lock_timeout
                while True:
                    try:
                        KnowledgeStore._os_lock(fd)
                        break
                    except OSError:
                        if time.monotonic() >= deadline:
                            raise deny(self.svc)
                        time.sleep(self._lock_poll)
            except BaseException:
                os.close(fd)
                raise
            self._lock_depth.value = 1
            try:
                yield
            finally:
                self._lock_depth.value = 0
                try:
                    KnowledgeStore._os_unlock(fd)
                finally:
                    os.close(fd)

    def _use_scrypt(self) -> bool:
        return self._kdf_default == "scrypt" and hasattr(hashlib, "scrypt")

    def _derive(self, code: str, salt: bytes, doc: dict[str, Any]) -> bytes:
        kdf = str(doc.get("kdf"))
        raw = code.encode("utf-8")
        if kdf == "scrypt":
            if not hasattr(hashlib, "scrypt"):
                raise refuse(self.svc, MSG_LEDGER_DAMAGED)
            n = int(doc["n"])
            r = int(doc["r"])
            p = int(doc["p"])
            dklen = int(doc["dklen"])
            if n < self._min_n or r < self._min_r or p < self._min_p or dklen < self._min_dklen:
                raise refuse(self.svc, MSG_LEDGER_DAMAGED)
            return hashlib.scrypt(raw, salt=salt, n=n, r=r, p=p, dklen=dklen)
        if kdf == self._kdf_fallback:
            iters = int(doc["iterations"])
            dklen = int(doc["dklen"])
            if iters < self._min_pbkdf2_iters or dklen < self._min_dklen:
                raise refuse(self.svc, MSG_LEDGER_DAMAGED)
            return hashlib.pbkdf2_hmac("sha256", raw, salt, iters, dklen=dklen)
        raise refuse(self.svc, MSG_LEDGER_DAMAGED)

    def _build_doc(self, code: str, *, rotated_for_recovery_id: str = "") -> dict[str, Any]:
        salt = secrets.token_bytes(self._salt_bytes)
        if self._use_scrypt():
            params: dict[str, Any] = {
                "kdf": "scrypt",
                "n": self._scrypt_n,
                "r": self._scrypt_r,
                "p": self._scrypt_p,
                "dklen": self._scrypt_dklen,
            }
        else:
            params = {
                "kdf": self._kdf_fallback,
                "iterations": self._pbkdf2_iters,
                "dklen": self._scrypt_dklen,
            }
        digest = self._derive(code, salt, params)
        return {
            "version": self._version,
            **params,
            "salt_b64": base64.b64encode(salt).decode("ascii"),
            "hash_b64": base64.b64encode(digest).decode("ascii"),
            "attempts": 0,
            "next_allowed_at": 0.0,
            "rotated_for_recovery_id": rotated_for_recovery_id,
            "confirmed": False,
        }

    def read_metadata(self) -> dict[str, Any]:
        try:
            doc = json.loads(self.file_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise deny(self.svc) from exc
        if not isinstance(doc, dict) or doc.get("version") != self._version:
            raise refuse(self.svc, MSG_LEDGER_DAMAGED)
        return doc

    def needs_confirmation(self) -> bool:
        """Report whether the current protected recovery code still awaits owner confirmation."""
        doc = self.read_metadata() if self.file_path.exists() else {}
        return bool(doc) and doc.get("confirmed", True) is False

    def mark_confirmed(self, candidate: str) -> None:
        """Mark the current code confirmed after its owner retypes the displayed code."""
        with self._code_lock():
            doc = self.read_metadata()
            try:
                salt = base64.b64decode(str(doc["salt_b64"]), validate=True)
                expected = base64.b64decode(str(doc["hash_b64"]), validate=True)
            except (KeyError, TypeError, ValueError, binascii.Error) as exc:
                raise refuse(self.svc, MSG_LEDGER_DAMAGED) from exc
            if not hmac.compare_digest(self._derive(candidate, salt, doc), expected):
                raise deny(self.svc)
            doc["confirmed"] = True
            _write_owner_file(self.file_path, json.dumps(doc, sort_keys=True).encode("utf-8") + b"\n", self.svc)

    def confirmation_suffix(self, code: str) -> str:
        """Return the configured-length suffix used only to confirm that a displayed code was saved."""
        return code[-int(self.svc.engine_setting(_SECTION, "recovery_code_confirm_chars")):]

    def create_initial(self) -> str:
        """Create the first recovery code file at setup; returns plaintext code ONCE."""
        code = secrets.token_urlsafe(self._code_bytes)
        doc = self._build_doc(code)
        _write_owner_file(self.file_path, json.dumps(doc, sort_keys=True).encode("utf-8") + b"\n", self.svc)
        return code

    def stage_rotated_code(self, new_key_id: str) -> tuple[str, Path]:
        """Generate a fresh recovery code and write it to recovery_code.json.tmp (owner-only before bytes, fsynced)."""
        code = secrets.token_urlsafe(self._code_bytes)
        doc = self._build_doc(code, rotated_for_recovery_id=new_key_id)
        tmp_path = self.file_path.with_name(f"{self.file_path.name}.tmp")
        _create_owner_tmp(tmp_path, json.dumps(doc, sort_keys=True).encode("utf-8") + b"\n", self.svc)
        return code, tmp_path

    def commit_staged_code(self, tmp_path: Path) -> None:
        os.replace(tmp_path, self.file_path)

    def _audit_wrong_try(self, audit_store: AuditStore | None, account_name: str, attempts: int) -> None:
        if audit_store is None:
            return
        # Zero code material: never plaintext, hash, salt, length, prefix, or derived bytes.
        audit_store.record_event(
            kind="recovery_code_failed",
            rule_id=_RULE_ID,
            pid=os.getpid(),
            protocol="SQLITE",
            remote_ip=str(self.svc.safety_floor("network.engine_host")),
            remote_port=int(self.svc.engine_setting("audit", "sentinel_no_port")),
            details={"action": "owner_recovery", "account": account_name, "attempts": attempts, "result": "denied"},
        )

    def _record_failed_code(self, doc: dict[str, Any], audit_store: AuditStore | None, account_name: str) -> None:
        attempts = int(doc.get("attempts", 0)) + 1
        wait = min(self._backoff_base * (2 ** (attempts - 1)), self._backoff_max)
        doc["attempts"] = attempts
        doc["next_allowed_at"] = self.clock() + wait
        _write_owner_file(self.file_path, json.dumps(doc, sort_keys=True).encode("utf-8") + b"\n", self.svc)
        self._audit_wrong_try(audit_store, account_name, attempts)

    def record_verified_mismatch(self, *, audit_store: AuditStore | None, account_name: str) -> None:
        """Count a valid code paired with an unknown or ineligible account as a failed recovery attempt."""
        with self._code_lock():
            self._record_failed_code(self.read_metadata(), audit_store, account_name)

    def verify(
        self,
        candidate: str,
        *,
        audit_store: AuditStore | None = None,
        account_name: str = "",
    ) -> dict[str, Any]:
        """Verify recovery code under exclusive lockfile with clamped doubling backoff; wrong code never mutates store."""
        if not isinstance(candidate, str) or not candidate:
            with self._code_lock():
                doc = self.read_metadata()
                self._record_failed_code(doc, audit_store, account_name)
            raise deny(self.svc)
        with self._code_lock():
            doc = self.read_metadata()
            now = self.clock()
            next_allowed = float(doc.get("next_allowed_at", 0.0))
            if next_allowed > now:
                # Clamp wait to <= max_wait so a backward clock jump can never lock forever.
                clamped_wait = min(next_allowed - now, self._backoff_max)
                if clamped_wait > 0:
                    raise deny(self.svc)
            try:
                salt = base64.b64decode(str(doc["salt_b64"]), validate=True)
                expected = base64.b64decode(str(doc["hash_b64"]), validate=True)
            except (KeyError, TypeError, ValueError, binascii.Error) as exc:
                raise refuse(self.svc, MSG_LEDGER_DAMAGED) from exc
            got = self._derive(candidate, salt, doc)
            if not hmac.compare_digest(got, expected):
                self._record_failed_code(doc, audit_store, account_name)
                raise deny(self.svc)
            return doc

    def replace_with_password(self, store: AuthStore, principal_id: str, password: str) -> str:
        """Replace the recovery code after valid administrator password verification; return plaintext once."""
        with closing(store._connect()) as conn:  # noqa: SLF001
            row = store._user(conn, principal_id)  # noqa: SLF001
        if row is None or not row["active"]:
            raise deny(self.svc)
        if not verify_password(password, str(row["password_hash"]), store.cfg, config_service=self.svc):
            raise deny(self.svc)
        new_code = secrets.token_urlsafe(self._code_bytes)
        doc = self._build_doc(new_code)
        with self._code_lock():
            _write_owner_file(self.file_path, json.dumps(doc, sort_keys=True).encode("utf-8") + b"\n", self.svc)
        return new_code


def check_windows_owner(
    folder: Path,
    svc: ConfigService,
    sid_provider: Callable[[], str] | None = None,
    folder_owner_provider: Callable[[Path], str] | None = None,
) -> str:
    """Refuse unless the running Windows user owns `folder`; reads nothing inside it and needs no store or password vault."""
    caller_sid = str(sid_provider() if sid_provider else current_owner_sid(svc))
    folder_sid = str(folder_owner_provider(folder) if folder_owner_provider else path_owner_sid(folder, svc))
    if not hmac.compare_digest(caller_sid.encode("utf-8"), folder_sid.encode("utf-8")):
        raise deny(svc)
    return caller_sid


class OwnerRecoveryManager:
    """Owner-checked per-account recovery and the crash-safe empty-store reset flow."""

    def __init__(
        self,
        store: AuthStore,
        vault: Any,
        code_store: RecoveryCodeStore,
        *,
        config_service: ConfigService | None = None,
        clock: Callable[[], float] = time.time,
        sid_provider: Callable[[], str] | None = None,
        folder_owner_provider: Callable[[Path], str] | None = None,
    ) -> None:
        self.store = store
        self.vault = vault
        self.code_store = code_store
        self.svc = config_service or ConfigService()
        self.clock = clock
        self._sid = sid_provider or (lambda: current_owner_sid(self.svc))
        self._folder_owner = folder_owner_provider or (lambda p: path_owner_sid(p, self.svc))
        self._key_prefix = str(self.svc.engine_setting(_SECTION, "ledger_key_prefix"))
        self._active_key_slot = str(self.svc.engine_setting(_SECTION, "ledger_active_key_id_slot"))
        self._session_key_slot = str(self.svc.engine_setting(_SECTION, "session_key_slot"))
        self._session_pending_slot = str(self.svc.engine_setting(_SECTION, "session_key_pending_slot"))
        self._data_key_prefix = str(self.svc.engine_setting(_SECTION, "data_key_prefix"))
        self._ledger_key_bytes = int(self.svc.engine_setting(_SECTION, "ledger_key_bytes"))
        self._ledger_key_id_bytes = int(self.svc.engine_setting(_SECTION, "ledger_key_id_bytes"))
        self._session_key_bytes = int(self.svc.engine_setting(_SECTION, "signing_key_bytes"))
        self._data_id_bytes = int(self.svc.engine_setting(_SECTION, "data_identity_bytes"))
        self._nonce_bytes = int(self.svc.engine_setting(_SECTION, "ledger_seal_nonce_bytes"))
        self._fault_hook: Callable[[str], None] | None = None

    def _fault(self, point: str) -> None:
        if self._fault_hook is not None:
            self._fault_hook(point)

    def _now_iso(self) -> str:
        return datetime.fromtimestamp(self.clock(), tz=timezone.utc).isoformat()

    def _check_windows_owner(self) -> str:
        return check_windows_owner(self.store.db_path.parent, self.svc, self._sid, self._folder_owner)

    def check_windows_owner(self) -> str:
        """Verify that this process owns the auth data directory before a recovery-only action."""
        return self._check_windows_owner()

    def recover_account_password(self, code: str, principal_id: str, password: str) -> str:
        """Reset one active administrator and rotate its recovery code under the existing code lock.

        Crash order: verify code; reset password (which writes its signed ledger and audit event transaction); stage
        and commit new protected code. A crash before the last step leaves the old valid code in place.
        No path commits a new password before AuthStore has committed its signed reset and audit event.
        """
        self._check_windows_owner()
        with self.code_store._code_lock():  # noqa: SLF001 - serialize verification, password reset and code rotation
            with closing(self.store._connect()) as conn:  # noqa: SLF001
                row = conn.execute(
                    "SELECT 1 FROM users u JOIN user_roles ur ON ur.principal_id = u.principal_id "
                    "JOIN roles r ON r.name = ur.role_name "
                    "WHERE u.principal_id = ? AND u.active = 1 AND r.can_admin = 1 AND ur.untrusted = 0",
                    (principal_id,),
                ).fetchone()
            try:
                self.code_store.verify(code, audit_store=self.store.audit_store, account_name=principal_id)
            except AuthError:
                self.store._verify_or_dummy(None, password)  # noqa: SLF001 - equalize recovery failure work
                raise
            self._fault("after_account_code_verified")
            if row is None:
                self.store._verify_or_dummy(None, password)  # noqa: SLF001 - unknown and ineligible names do equal work
                self.code_store.record_verified_mismatch(audit_store=self.store.audit_store, account_name=principal_id)
                raise deny(self.svc)
            # Written BEFORE the reset: a crash can never leave a new password that no audit row names.
            self.store._audit("owner_recovery", principal_id, action="recovery_password_reset_started")  # noqa: SLF001
            self.store.reset_password(principal_id, password, must_change=False)
            self._fault("after_account_password_reset")
            new_code, staged = self.code_store.stage_rotated_code("")
            self._fault("after_account_code_staged")
            self.code_store.commit_staged_code(staged)
            self.store._audit("owner_recovery", principal_id, action="recovery_code_changed")  # noqa: SLF001
            self._fault("after_account_code_commit")
            return new_code

    def _ledger_max_gen_seq(self) -> int:
        if not self.store.ledger_path.exists():
            return 0
        try:
            raw = self.store.ledger_path.read_text(encoding="utf-8")
        except OSError:
            return 0
        gens: list[int] = []
        for line in raw.splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            val = rec.get("gen_seq")
            if isinstance(val, int) and not isinstance(val, bool):
                gens.append(val)
        return max(gens, default=0)

    def _parse_pending(self, pending: str | None) -> tuple[str | None, str | None]:
        if not pending:
            return None, None
        if pending.startswith(_PENDING_FINALIZE_PREFIX):
            return "finalize", pending[len(_PENDING_FINALIZE_PREFIX) :]
        if pending.startswith(_PENDING_CODE_ROTATED_PREFIX):
            return "code_rotated", pending[len(_PENDING_CODE_ROTATED_PREFIX) :]
        raise refuse(self.svc, MSG_LEDGER_DAMAGED)

    def _stage_ledger_and_header_tmps(self, new_key_id: str) -> tuple[Path, Path]:
        ledger_tmp = self.store.ledger_path.with_name(f"{self.store.ledger_path.name}.tmp")
        header_tmp = self.store.ledger_header_path.with_name(f"{self.store.ledger_header_path.name}.tmp")
        _create_owner_tmp(ledger_tmp, b"", self.svc)
        header_doc = {"store_version": self.store._store_version, "initial_key_id": new_key_id}  # noqa: SLF001
        _create_owner_tmp(header_tmp, json.dumps(header_doc, sort_keys=True).encode("utf-8") + b"\n", self.svc)
        return ledger_tmp, header_tmp

    def recover(
        self,
        recovery_code: str,
        *,
        recovering_admin: str,
        confirm_new_code: Callable[[str], bool],
    ) -> dict[str, Any]:
        """Execute (or resume) the local owner recovery flow (design v3 Steps 0-6)."""
        # Step 0: Windows owner SID check + locked recovery code verification with clamped backoff.
        self._check_windows_owner()
        code_doc = self.code_store.verify(
            recovery_code, audit_store=self.store.audit_store, account_name=recovering_admin
        )
        self._fault("after_step_0")

        old_key_id = str(self.vault.get(self._active_key_slot) or "")
        phase, pending_key_id = self._parse_pending(self.store.recovery_pending())
        now_iso = self._now_iso()
        sessions_ended = 0
        rights_disabled = 0

        if phase is None:
            # Step 1: stage new per-id ledger key and fresh pending session signing key in vault.
            new_key_id = secrets.token_hex(self._ledger_key_id_bytes)
            new_ledger_key = secrets.token_bytes(self._ledger_key_bytes).hex()
            new_session_key = secrets.token_bytes(self._session_key_bytes).hex()
            self.vault.set(f"{self._key_prefix}{new_key_id}", new_ledger_key)
            self.vault.set(self._session_pending_slot, new_session_key)
            self._fault("after_step_1")

            # Step 2: write fresh empty ledger + header to owner-only *.tmp files (fsynced).
            ledger_tmp, header_tmp = self._stage_ledger_and_header_tmps(new_key_id)
            self._fault("after_step_2")

            # Step 3: single DB transaction advances epoch/gen_seq, ends sessions, disables all rights except
            # the single designated recovering admin, sets must_change=1, and writes finalize:<new_key_id>.
            ledger_max_gen = self._ledger_max_gen_seq()
            with closing(self.store._connect()) as conn:  # noqa: SLF001
                conn.execute("BEGIN IMMEDIATE")
                try:
                    admin_row = conn.execute(
                        "SELECT 1 FROM users u JOIN user_roles ur ON ur.principal_id = u.principal_id "
                        "JOIN roles r ON r.name = ur.role_name "
                        "WHERE u.principal_id = ? AND r.can_admin = 1",
                        (recovering_admin,),
                    ).fetchone()
                    if admin_row is None:
                        raise deny(self.svc)
                    conn.execute("UPDATE meta SET value = value + 1 WHERE key = ?", (_EPOCH_KEY,))
                    current_gen = int(conn.execute("SELECT value FROM meta WHERE key = ?", (_GEN_KEY,)).fetchone()[0])
                    if ledger_max_gen > current_gen:
                        conn.execute("UPDATE meta SET value = ? WHERE key = ?", (ledger_max_gen, _GEN_KEY))
                    users = conn.execute("SELECT principal_id FROM users ORDER BY principal_id").fetchall()
                    for row in users:
                        pid = str(row[0])
                        next_gen = self.store._next_generation(conn)  # noqa: SLF001
                        conn.execute(
                            "UPDATE users SET session_generation = ?, must_change = 1, failed_attempts = 0, locked_until = 0 "
                            "WHERE principal_id = ?",
                            (next_gen, pid),
                        )
                        sessions_ended += 1
                    # Mark ALL rights untrusted except the single recovering admin's admin role(s).
                    conn.execute("UPDATE user_roles SET untrusted = 1")
                    conn.execute(
                        "UPDATE user_roles SET untrusted = 0 WHERE principal_id = ? AND role_name IN "
                        "(SELECT name FROM roles WHERE can_admin = 1)",
                        (recovering_admin,),
                    )
                    rights_disabled = int(
                        conn.execute("SELECT COUNT(*) FROM user_roles WHERE untrusted = 1").fetchone()[0]
                    )
                    self.store._set_meta_text(conn, _LAST_RECOVERY_AT_KEY, now_iso)  # noqa: SLF001
                    self.store._set_meta_text(conn, "recovery_old_key_id", old_key_id)  # noqa: SLF001
                    self.store._set_meta_text(conn, _RECOVERY_PENDING_KEY, f"{_PENDING_FINALIZE_PREFIX}{new_key_id}")  # noqa: SLF001
                    conn.execute("COMMIT")
                except BaseException:
                    try:
                        if conn.in_transaction:
                            conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                    raise
            phase = "finalize"
            self._fault("after_step_3")
        else:
            assert pending_key_id is not None
            new_key_id = pending_key_id
            ledger_tmp = self.store.ledger_path.with_name(f"{self.store.ledger_path.name}.tmp")
            header_tmp = self.store.ledger_header_path.with_name(f"{self.store.ledger_header_path.name}.tmp")
            with closing(self.store._connect()) as conn:  # noqa: SLF001
                saved_old = self.store._get_meta_text(conn, "recovery_old_key_id")  # noqa: SLF001
                if saved_old is not None:
                    old_key_id = saved_old
                sessions_ended = int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])
                rights_disabled = int(conn.execute("SELECT COUNT(*) FROM user_roles WHERE untrusted = 1").fetchone()[0])

        if phase == "finalize":
            # Step 4 (idempotent; Neon's order: replace .jsonl.tmp BEFORE .header.tmp).
            header = self.store._read_header()  # noqa: SLF001
            header_key_id = header.get("initial_key_id") if header is not None else None
            if header_key_id != new_key_id:
                if not ledger_tmp.exists() or not header_tmp.exists():
                    ledger_tmp, header_tmp = self._stage_ledger_and_header_tmps(new_key_id)
                os.replace(ledger_tmp, self.store.ledger_path)
                self._fault("after_step_4_ledger")
                os.replace(header_tmp, self.store.ledger_header_path)
                self._fault("after_step_4_header")
            if self.vault.get(self._active_key_slot) != new_key_id:
                self.vault.set(self._active_key_slot, new_key_id)
            pending_session = self.vault.get(self._session_pending_slot)
            if pending_session is not None:
                self.vault.set(self._session_key_slot, pending_session)
                self.vault.delete(self._session_pending_slot)
            self._fault("after_step_4_vault")

            # Step 5: rotate recovery code ONLY after explicit owner confirmation/re-entry.
            new_code: str | None = None
            if code_doc.get("rotated_for_recovery_id") != new_key_id:
                new_code, code_tmp = self.code_store.stage_rotated_code(new_key_id)
                if not confirm_new_code(new_code):
                    code_tmp.unlink(missing_ok=True)
                    raise deny(self.svc)
                self.code_store.commit_staged_code(code_tmp)
                self._fault("after_step_5_replace")
            with closing(self.store._connect()) as conn:  # noqa: SLF001
                conn.execute("BEGIN IMMEDIATE")
                self.store._set_meta_text(conn, _RECOVERY_PENDING_KEY, f"{_PENDING_CODE_ROTATED_PREFIX}{new_key_id}")  # noqa: SLF001
                conn.execute("COMMIT")
            self._fault("after_step_5_marker")
        else:
            new_code = None

        # Step 6: clear recovery_pending and persist recovery_audit_pending in the same DB transaction;
        # then flush recovery_audit_pending to AuditStore and clear it only after AuditStore commits.
        audit_details = {
            "timestamp_utc": now_iso,
            "action": "owner_recovery",
            "admin_account": recovering_admin,
            "old_key_id": old_key_id,
            "new_key_id": new_key_id,
            "sessions_ended": sessions_ended,
            "rights_disabled": rights_disabled,
            "result": "ok",
        }
        with closing(self.store._connect()) as conn:  # noqa: SLF001
            conn.execute("BEGIN IMMEDIATE")
            self.store._del_meta_text(conn, _RECOVERY_PENDING_KEY)  # noqa: SLF001
            self.store._set_meta_text(conn, _RECOVERY_AUDIT_PENDING_KEY, json.dumps(audit_details, sort_keys=True))  # noqa: SLF001
            conn.execute("COMMIT")
        self._fault("after_step_6_db_commit")
        self.store.flush_recovery_audit_pending()
        self._fault("after_step_6_audit")

        return {
            "new_key_id": new_key_id,
            "new_recovery_code": new_code,
            "last_recovery_at": now_iso,
            "sessions_ended": sessions_ended,
            "rights_disabled": rights_disabled,
        }

    def current_session_codec(self, cfg: EngineConfig) -> SessionTokenCodec:
        raw_hex = self.vault.get(self._session_key_slot)
        if not isinstance(raw_hex, str) or not raw_hex:
            raise deny(self.svc)
        return SessionTokenCodec(bytes.fromhex(raw_hex), cfg, config_service=self.svc, clock=self.clock)

    def ensure_data_identity(self) -> str:
        """Ensure the store carries a random data_identity_id and matching vault key data_key:<id>."""
        identity = self.store.data_identity_id()
        if identity is None:
            identity = secrets.token_hex(self._data_id_bytes)
            key_hex = secrets.token_bytes(self._ledger_key_bytes).hex()
            self.vault.set(f"{self._data_key_prefix}{identity}", key_hex)
            with closing(self.store._connect()) as conn:  # noqa: SLF001
                conn.execute("BEGIN IMMEDIATE")
                self.store._set_meta_text(conn, _DATA_IDENTITY_KEY, identity)  # noqa: SLF001
                conn.execute("COMMIT")
        return identity

    def seal_protected(self, plaintext: str) -> str:
        identity = self.ensure_data_identity()
        raw_hex = self.vault.get(f"{self._data_key_prefix}{identity}")
        if not isinstance(raw_hex, str) or not raw_hex:
            raise refuse(self.svc, MSG_LEDGER_DAMAGED)
        nonce = secrets.token_bytes(self._nonce_bytes)
        aad = identity.encode("ascii")
        ct = AESGCM(bytes.fromhex(raw_hex)).encrypt(nonce, plaintext.encode("utf-8"), aad)
        return base64.b64encode(nonce + ct).decode("ascii")

    def unseal_protected(self, blob_b64: str) -> str:
        identity = self.store.data_identity_id()
        if not identity:
            raise refuse(self.svc, MSG_LEDGER_DAMAGED)
        raw_hex = self.vault.get(f"{self._data_key_prefix}{identity}")
        if not isinstance(raw_hex, str) or not raw_hex:
            raise refuse(self.svc, MSG_LEDGER_DAMAGED)
        try:
            blob = base64.b64decode(blob_b64, validate=True)
            nonce, body = blob[: self._nonce_bytes], blob[self._nonce_bytes :]
            return AESGCM(bytes.fromhex(raw_hex)).decrypt(nonce, body, identity.encode("ascii")).decode("utf-8")
        except (ValueError, binascii.Error, InvalidTag) as exc:
            raise refuse(self.svc, MSG_LEDGER_DAMAGED) from exc

    def start_again(self, *, confirm_loss: bool) -> dict[str, Any]:
        """Crash-safe empty-store reset with a new data identity; old data keys are deleted from vault."""
        self._check_windows_owner()
        if not confirm_loss:
            raise deny(self.svc)
        old_data_id = self.store.data_identity_id()
        old_ledger_id = self.vault.get(self._active_key_slot)
        new_data_id = secrets.token_hex(self._data_id_bytes)
        new_ledger_id = secrets.token_hex(self._ledger_key_id_bytes)
        new_ledger_key = secrets.token_bytes(self._ledger_key_bytes).hex()
        new_session_key = secrets.token_bytes(self._session_key_bytes).hex()
        new_data_key = secrets.token_bytes(self._ledger_key_bytes).hex()

        self.vault.set(f"{self._data_key_prefix}{new_data_id}", new_data_key)
        self.vault.set(f"{self._key_prefix}{new_ledger_id}", new_ledger_key)
        self.vault.set(self._active_key_slot, new_ledger_id)
        self.vault.set(self._session_key_slot, new_session_key)

        ledger_tmp, header_tmp = self._stage_ledger_and_header_tmps(new_ledger_id)
        os.replace(ledger_tmp, self.store.ledger_path)
        os.replace(header_tmp, self.store.ledger_header_path)

        with closing(self.store._connect()) as conn:  # noqa: SLF001
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM user_roles")
            conn.execute("DELETE FROM users")
            conn.execute("UPDATE meta SET value = 0 WHERE key IN (?, ?)", (_EPOCH_KEY, _GEN_KEY))
            self.store._del_meta_text(conn, _RECOVERY_PENDING_KEY)  # noqa: SLF001
            self.store._del_meta_text(conn, _RECOVERY_AUDIT_PENDING_KEY)  # noqa: SLF001
            self.store._del_meta_text(conn, _LAST_RECOVERY_AT_KEY)  # noqa: SLF001
            self.store._set_meta_text(conn, _DATA_IDENTITY_KEY, new_data_id)  # noqa: SLF001
            conn.execute("COMMIT")

        new_code = self.code_store.create_initial()
        if old_data_id:
            self.vault.delete(f"{self._data_key_prefix}{old_data_id}")
        if old_ledger_id and old_ledger_id != new_ledger_id:
            self.vault.delete(f"{self._key_prefix}{old_ledger_id}")

        return {
            "loss_statement": start_again_loss_statement(self.svc),
            "new_data_identity_id": new_data_id,
            "new_ledger_key_id": new_ledger_id,
            "new_recovery_code": new_code,
        }
