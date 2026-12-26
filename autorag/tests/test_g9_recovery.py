"""G9 round 3 rows 2-4: owner recovery, recovery code rules, untrusted rights, empty store, and crash matrix."""

from __future__ import annotations

import json
import logging
import random
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from typing import Any

from autorag.engine.audit import AuditStore
from autorag.engine.auth_recovery import OwnerRecoveryManager, RecoveryCodeStore, start_again_loss_statement
from autorag.engine.auth_session import AuthError, SessionTokenCodec
from autorag.engine.auth_store import AuthStore, InMemoryVault
from autorag.engine.config import ConfigService

_PW = "CorrectHorse!99"
_PW2 = "BatteryStaple!42"
_OWNER_SID = "S-1-5-21-100-200-300-1001"
_OTHER_SID = "S-1-5-21-100-200-300-1002"


class _Clock:
    def __init__(self, start: float = 1_700_000_000.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t


class _SimulatedCrash(RuntimeError):
    """Raised at a named step boundary to simulate PC power loss."""


class _LogCapture(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


class _RecoveryBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.svc = ConfigService()
        self.cfg = self.svc.load()
        self.clock = _Clock()
        self.vault = InMemoryVault()
        self.audit = AuditStore(self.root / "audit.sqlite")
        self.session_key = b"k" * 32
        self.vault.set(str(self.svc.engine_setting("g9_security", "session_key_slot")), self.session_key.hex())
        self.codec = SessionTokenCodec(self.session_key, self.cfg, config_service=self.svc, clock=self.clock)
        self.store = self._open_store()
        self.code_store = RecoveryCodeStore(self.root, config_service=self.svc, clock=self.clock)
        self.initial_code = self.code_store.create_initial()
        self.mgr = self._make_mgr()

    def _open_store(self, codec: SessionTokenCodec | None = None) -> AuthStore:
        return AuthStore(
            self.root / "auth_acl.sqlite",
            self.cfg,
            config_service=self.svc,
            codec=codec or self.codec,
            audit_store=self.audit,
            ledger_path=self.root / "revocation_ledger.jsonl",
            ledger_vault=self.vault,
            clock=self.clock,
        )

    def _make_mgr(self, *, sid: str = _OWNER_SID, folder_sid: str = _OWNER_SID) -> OwnerRecoveryManager:
        return OwnerRecoveryManager(
            self.store,
            self.vault,
            self.code_store,
            config_service=self.svc,
            clock=self.clock,
            sid_provider=lambda: sid,
            folder_owner_provider=lambda _p: folder_sid,
        )

    def _seed_users(self) -> None:
        self.store.create_user("alice", _PW, roles=("admin",), must_change=False)
        self.store.create_user("bob", _PW, roles=("admin",), must_change=False)
        self.store.create_user("u1", _PW, roles=("user",), must_change=False)

    def _snapshot(self, name: str) -> Path:
        snap = self.root / name
        with closing(sqlite3.connect(self.store.db_path)) as src, closing(sqlite3.connect(snap)) as dst:
            src.backup(dst)
        return snap

    def _restore(self, snap: Path) -> None:
        with closing(sqlite3.connect(snap)) as src, closing(sqlite3.connect(self.store.db_path)) as dst:
            src.backup(dst)

    def _crash_at(self, point: str) -> None:
        def _hook(p: str) -> None:
            if p == point:
                raise _SimulatedCrash(point)

        self.mgr._fault_hook = _hook

    def _audit_rows(self) -> list[tuple[str, str]]:
        with closing(sqlite3.connect(self.audit.db_path)) as conn:
            return [(str(r[0]), str(r[1])) for r in conn.execute("SELECT event_type, details_json FROM audit_events ORDER BY id")]


class TestRecoveryCode(_RecoveryBase):
    def test_code_shown_once_and_long_random(self) -> None:
        self.assertGreaterEqual(len(self.initial_code), 40)
        on_disk = self.code_store.file_path.read_text(encoding="utf-8")
        self.assertNotIn(self.initial_code, on_disk)
        second = RecoveryCodeStore(self.root / "other", config_service=self.svc, clock=self.clock).create_initial()
        self.assertNotEqual(self.initial_code, second)

    def test_stored_as_slow_salted_hash_readable_without_vault(self) -> None:
        doc = json.loads(self.code_store.file_path.read_text(encoding="utf-8"))
        self.assertIn(doc["kdf"], ("scrypt", "pbkdf2_hmac"))
        self.assertIn("salt_b64", doc)
        self.assertIn("hash_b64", doc)
        # Readable even when the vault is completely wiped/empty.
        fresh_code_store = RecoveryCodeStore(self.root, config_service=self.svc, clock=self.clock)
        verified = fresh_code_store.verify(self.initial_code)
        self.assertEqual(verified["version"], doc["version"])

    def test_wrong_codes_grow_wait_never_lock_forever_and_are_audited(self) -> None:
        self._seed_users()
        with self.assertRaises(AuthError):
            self.code_store.verify("wrong-code-1", audit_store=self.audit, account_name="alice")
        doc1 = self.code_store.read_metadata()
        self.assertEqual(doc1["attempts"], 1)
        wait1 = doc1["next_allowed_at"] - self.clock.t
        self.clock.t = doc1["next_allowed_at"] + 0.01
        with self.assertRaises(AuthError):
            self.code_store.verify("wrong-code-2", audit_store=self.audit, account_name="alice")
        doc2 = self.code_store.read_metadata()
        wait2 = doc2["next_allowed_at"] - self.clock.t
        self.assertGreater(wait2, wait1)
        max_wait = float(self.svc.engine_setting("g9_security", "recovery_backoff_max_sec"))
        self.assertLessEqual(wait2, max_wait)
        # After wait passes, the real code STILL works (never locked forever).
        self.clock.t = doc2["next_allowed_at"] + 0.01
        self.assertTrue(self.code_store.verify(self.initial_code))
        rows = self._audit_rows()
        self.assertTrue(any(k == "recovery_code_failed" for k, _ in rows))

    def test_clock_rollback_clamps_wait_never_locks_forever(self) -> None:
        with self.assertRaises(AuthError):
            self.code_store.verify("wrong", audit_store=self.audit, account_name="alice")
        doc = self.code_store.read_metadata()
        max_wait = float(self.svc.engine_setting("g9_security", "recovery_backoff_max_sec"))
        # Simulate clock jumping far into the past.
        self.clock.t = doc["next_allowed_at"] - (max_wait * 10)
        with self.assertRaises(AuthError):
            self.code_store.verify(self.initial_code)
        # Once past max_wait from rollback, still recoverable.
        self.clock.t = doc["next_allowed_at"] + 1.0
        self.assertTrue(self.code_store.verify(self.initial_code))

    def test_new_code_after_use(self) -> None:
        self._seed_users()
        result = self.mgr.recover(self.initial_code, recovering_admin="alice", confirm_new_code=lambda _c: True)
        new_code = result["new_recovery_code"]
        self.assertTrue(new_code)
        self.assertNotEqual(new_code, self.initial_code)
        with self.assertRaises(AuthError):
            self.code_store.verify(self.initial_code)
        self.clock.t = self.code_store.read_metadata()["next_allowed_at"] + 1.0
        self.assertTrue(self.code_store.verify(new_code))

    def test_lost_code_has_no_back_door(self) -> None:
        self._seed_users()
        with self.assertRaises(AuthError):
            self.mgr.recover("", recovering_admin="alice", confirm_new_code=lambda _c: True)
        with self.assertRaises(AuthError):
            self.mgr.recover("lost-code-guess", recovering_admin="alice", confirm_new_code=lambda _c: True)

    def test_kdf_downgrade_refused(self) -> None:
        doc = self.code_store.read_metadata()
        if doc["kdf"] == "scrypt":
            doc["n"] = 2
        else:
            doc["iterations"] = 1
        self.code_store.file_path.write_text(json.dumps(doc), encoding="utf-8")
        with self.assertRaises(AuthError) as ctx:
            self.code_store.verify(self.initial_code)
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-12")

    def test_code_never_in_audit_or_logs_fixed_seeds(self) -> None:
        rng = random.Random(20261222)
        handler = _LogCapture()
        logging.getLogger().addHandler(handler)
        self.addCleanup(logging.getLogger().removeHandler, handler)
        self._seed_users()
        current_code = self.initial_code
        secrets_seen: list[str] = [current_code]
        for _ in range(3):
            bad = f"bad-{rng.getrandbits(128):032x}"
            secrets_seen.append(bad)
            with self.assertRaises(AuthError):
                self.mgr.recover(bad, recovering_admin="alice", confirm_new_code=lambda _c: True)
            doc = self.code_store.read_metadata()
            self.clock.t = doc["next_allowed_at"] + 1.0
            res = self.mgr.recover(current_code, recovering_admin="alice", confirm_new_code=lambda _c: True)
            current_code = res["new_recovery_code"]
            secrets_seen.append(current_code)
        doc_final = self.code_store.read_metadata()
        audit_bytes = self.audit.db_path.read_bytes()
        log_text = "\n".join(handler.lines)
        for s in secrets_seen:
            self.assertNotIn(s.encode("utf-8"), audit_bytes)
            self.assertNotIn(s, log_text)
        self.assertNotIn(doc_final["salt_b64"].encode("utf-8"), audit_bytes)
        self.assertNotIn(doc_final["hash_b64"].encode("utf-8"), audit_bytes)


class TestOwnerRecovery(_RecoveryBase):
    def test_multi_step_behind_recovers_only_with_code(self) -> None:
        self._seed_users()
        snap = self._snapshot("two_behind.sqlite")
        self.store.disable_user("u1")
        self.store.revoke_policy("bob")
        self._restore(snap)
        with self.assertRaises(AuthError) as ctx:
            self.store.sign_in("alice", _PW)
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-08")
        with self.assertRaises(AuthError):
            self.mgr.recover("wrong-code", recovering_admin="alice", confirm_new_code=lambda _c: True)
        doc = self.code_store.read_metadata()
        self.clock.t = doc["next_allowed_at"] + 1.0
        self.mgr.recover(self.initial_code, recovering_admin="alice", confirm_new_code=lambda _c: True)
        reopened = self._open_store(self.mgr.current_session_codec(self.cfg))
        self.assertTrue(reopened.sign_in("alice", _PW))
        self.assertTrue(reopened.must_change_password("alice"))

    def test_wrong_code_changes_nothing_including_after_crash(self) -> None:
        self._seed_users()
        self._crash_at("after_step_3")
        with self.assertRaises(_SimulatedCrash):
            self.mgr.recover(self.initial_code, recovering_admin="alice", confirm_new_code=lambda _c: True)
        before_db = self.store.db_path.read_bytes()
        before_ledger = self.store.ledger_path.read_bytes() if self.store.ledger_path.exists() else b""
        with self.assertRaises(AuthError):
            self.mgr.recover("wrong-code-mid-crash", recovering_admin="alice", confirm_new_code=lambda _c: True)
        self.assertEqual(self.store.db_path.read_bytes(), before_db)
        after_ledger = self.store.ledger_path.read_bytes() if self.store.ledger_path.exists() else b""
        self.assertEqual(after_ledger, before_ledger)

    def test_recovery_ends_all_sessions_and_forces_password_change(self) -> None:
        self._seed_users()
        tok = self.store.sign_in("alice", _PW)
        self.mgr.recover(self.initial_code, recovering_admin="alice", confirm_new_code=lambda _c: True)
        reopened = self._open_store(self.mgr.current_session_codec(self.cfg))
        with self.assertRaises(AuthError):
            reopened.validate(tok)
        self.assertTrue(reopened.must_change_password("alice"))
        self.assertTrue(reopened.must_change_password("bob"))
        self.assertTrue(reopened.must_change_password("u1"))

    def test_recovery_after_ledger_key_replacement(self) -> None:
        self._seed_users()
        self.store.disable_user("u1")
        rogue = "d" * 32
        self.vault.set(f"ledger_key:{rogue}", "cc" * 32)
        self.vault.set("ledger_key_id", rogue)
        with self.assertRaises(AuthError) as ctx:
            self._open_store().sign_in("alice", _PW)
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-12")
        self.mgr.recover(self.initial_code, recovering_admin="alice", confirm_new_code=lambda _c: True)
        reopened = self._open_store(self.mgr.current_session_codec(self.cfg))
        self.assertTrue(reopened.verify_ledger())
        self.assertTrue(reopened.sign_in("alice", _PW))

    def test_backup_restore_needs_code_and_invalidates_revoked_token(self) -> None:
        self._seed_users()
        snap = self._snapshot("backup.sqlite")
        # Issue token at generation > backup, then disable (two steps ahead of backup).
        tok_after = self.store.sign_in("u1", _PW)
        self.store.disable_user("u1")
        self.store.revoke_policy("bob")
        self._restore(snap)
        with self.assertRaises(AuthError) as ctx:
            self.store.validate(tok_after)
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-08")
        self.mgr.recover(self.initial_code, recovering_admin="alice", confirm_new_code=lambda _c: True)
        new_codec = self.mgr.current_session_codec(self.cfg)
        reopened = self._open_store(new_codec)
        with self.assertRaises(AuthError):
            reopened.validate(tok_after)
        self.assertGreater(reopened.session_generation("u1"), 4)

    def test_recovery_audit_fields_and_no_code_in_audit(self) -> None:
        self._seed_users()
        res = self.mgr.recover(self.initial_code, recovering_admin="alice", confirm_new_code=lambda _c: True)
        rows = [(k, json.loads(d)) for k, d in self._audit_rows() if k == "owner_recovery"]
        self.assertEqual(len(rows), 1)
        details = rows[0][1]
        for field in ("timestamp_utc", "action", "admin_account", "old_key_id", "new_key_id", "sessions_ended", "rights_disabled", "result"):
            self.assertIn(field, details)
        self.assertEqual(details["admin_account"], "alice")
        self.assertNotIn(self.initial_code, json.dumps(details))
        self.assertNotIn(res["new_recovery_code"], json.dumps(details))

    def test_rights_disabled_until_admin_confirms_single_recovering_admin(self) -> None:
        self._seed_users()
        self.mgr.recover(self.initial_code, recovering_admin="alice", confirm_new_code=lambda _c: True)
        reopened = self._open_store(self.mgr.current_session_codec(self.cfg))
        self.assertEqual(reopened.trusted_roles("alice"), ["admin"])
        self.assertEqual(reopened.trusted_roles("bob"), [])
        self.assertEqual(reopened.trusted_roles("u1"), [])
        self.assertIn(("bob", "admin"), reopened.untrusted_rights())
        self.assertIn(("u1", "user"), reopened.untrusted_rights())
        self.assertIsNotNone(reopened.last_recovery_at())
        # Recovering admin changes password, then confirms Bob's admin role.
        reopened.change_password("alice", _PW, _PW2)
        tok = reopened.sign_in("alice", _PW2)
        reopened.confirm_right(tok, "bob", "admin")
        self.assertEqual(reopened.trusted_roles("bob"), ["admin"])

    def test_start_again_empty_store_never_opens_old_data(self) -> None:
        self._seed_users()
        sealed = self.mgr.seal_protected("sensitive-row")
        self.assertEqual(self.mgr.unseal_protected(sealed), "sensitive-row")
        res = self.mgr.start_again(confirm_loss=True)
        self.assertEqual(res["loss_statement"], start_again_loss_statement(self.svc))
        self.assertEqual(self.store.user_count(), 0)
        with self.assertRaises(AuthError) as ctx:
            self.mgr.unseal_protected(sealed)
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-12")

    # ---- Crash table tests (one per crash point in design v3 3a55bf9) ---------------------------------------------
    def test_crash_after_step_0_wrong_code(self) -> None:
        self._seed_users()
        with self.assertRaises(AuthError):
            self.mgr.recover("wrong", recovering_admin="alice", confirm_new_code=lambda _c: True)
        self.assertIsNone(self.store.recovery_pending())
        self.assertTrue(self.store.sign_in("alice", _PW))

    def test_crash_after_step_1_vault_staged(self) -> None:
        self._seed_users()
        self._crash_at("after_step_1")
        with self.assertRaises(_SimulatedCrash):
            self.mgr.recover(self.initial_code, recovering_admin="alice", confirm_new_code=lambda _c: True)
        self.assertIsNone(self.store.recovery_pending())
        self.assertTrue(self._open_store().sign_in("alice", _PW))

    def test_crash_after_step_2_tmp_files(self) -> None:
        self._seed_users()
        self._crash_at("after_step_2")
        with self.assertRaises(_SimulatedCrash):
            self.mgr.recover(self.initial_code, recovering_admin="alice", confirm_new_code=lambda _c: True)
        self.assertIsNone(self.store.recovery_pending())
        self.assertTrue(self._open_store().sign_in("alice", _PW))

    def test_crash_after_step_3_finalize_marker(self) -> None:
        self._seed_users()
        self._crash_at("after_step_3")
        with self.assertRaises(_SimulatedCrash):
            self.mgr.recover(self.initial_code, recovering_admin="alice", confirm_new_code=lambda _c: True)
        self.assertTrue(str(self.store.recovery_pending()).startswith("finalize:"))
        with self.assertRaises(AuthError) as ctx:
            self._open_store().sign_in("alice", _PW)
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-12")
        self.mgr._fault_hook = None
        self.mgr.recover(self.initial_code, recovering_admin="alice", confirm_new_code=lambda _c: True)
        self.assertIsNone(self.store.recovery_pending())

    def test_crash_after_step_4_ledger_before_header(self) -> None:
        self._seed_users()
        self._crash_at("after_step_4_ledger")
        with self.assertRaises(_SimulatedCrash):
            self.mgr.recover(self.initial_code, recovering_admin="alice", confirm_new_code=lambda _c: True)
        self.assertTrue(str(self.store.recovery_pending()).startswith("finalize:"))
        self.mgr._fault_hook = None
        self.mgr.recover(self.initial_code, recovering_admin="alice", confirm_new_code=lambda _c: True)
        self.assertIsNone(self.store.recovery_pending())
        self.assertTrue(self._open_store(self.mgr.current_session_codec(self.cfg)).verify_ledger())

    def test_crash_after_step_4_header_before_vault(self) -> None:
        self._seed_users()
        self._crash_at("after_step_4_header")
        with self.assertRaises(_SimulatedCrash):
            self.mgr.recover(self.initial_code, recovering_admin="alice", confirm_new_code=lambda _c: True)
        self.assertTrue(str(self.store.recovery_pending()).startswith("finalize:"))
        self.mgr._fault_hook = None
        self.mgr.recover(self.initial_code, recovering_admin="alice", confirm_new_code=lambda _c: True)
        self.assertIsNone(self.store.recovery_pending())
        self.assertTrue(self._open_store(self.mgr.current_session_codec(self.cfg)).verify_ledger())

    def test_crash_after_step_4_vault_partial(self) -> None:
        self._seed_users()
        self._crash_at("after_step_4_vault")
        with self.assertRaises(_SimulatedCrash):
            self.mgr.recover(self.initial_code, recovering_admin="alice", confirm_new_code=lambda _c: True)
        self.assertTrue(str(self.store.recovery_pending()).startswith("finalize:"))
        self.mgr._fault_hook = None
        self.mgr.recover(self.initial_code, recovering_admin="alice", confirm_new_code=lambda _c: True)
        self.assertIsNone(self.store.recovery_pending())

    def test_crash_after_step_5_before_confirm_keeps_old_code(self) -> None:
        self._seed_users()
        with self.assertRaises(AuthError):
            self.mgr.recover(self.initial_code, recovering_admin="alice", confirm_new_code=lambda _c: False)
        self.assertTrue(str(self.store.recovery_pending()).startswith("finalize:"))
        # Old code is still valid — owner is never locked out.
        self.mgr.recover(self.initial_code, recovering_admin="alice", confirm_new_code=lambda _c: True)
        self.assertIsNone(self.store.recovery_pending())

    def test_crash_after_step_5_after_replace_before_marker(self) -> None:
        self._seed_users()
        captured: list[str] = []
        self._crash_at("after_step_5_replace")
        with self.assertRaises(_SimulatedCrash):
            self.mgr.recover(
                self.initial_code,
                recovering_admin="alice",
                confirm_new_code=lambda c: (captured.append(c), True)[1],
            )
        # Used code is dead; confirmed new code resumes straight through Step 5 without re-rotating.
        self.assertTrue(str(self.store.recovery_pending()).startswith("finalize:"))
        with self.assertRaises(AuthError):
            self.code_store.verify(self.initial_code)
        self.clock.t = self.code_store.read_metadata()["next_allowed_at"] + 1.0
        self.mgr._fault_hook = None
        res = self.mgr.recover(captured[0], recovering_admin="alice", confirm_new_code=lambda _c: False)
        self.assertIsNone(res["new_recovery_code"])
        self.assertIsNone(self.store.recovery_pending())

    def test_crash_after_step_5_code_rotated_marker(self) -> None:
        self._seed_users()
        captured: list[str] = []
        self._crash_at("after_step_5_marker")
        with self.assertRaises(_SimulatedCrash):
            self.mgr.recover(
                self.initial_code,
                recovering_admin="alice",
                confirm_new_code=lambda c: (captured.append(c), True)[1],
            )
        self.assertTrue(str(self.store.recovery_pending()).startswith("code_rotated:"))
        with self.assertRaises(AuthError) as ctx:
            self._open_store().sign_in("alice", _PW)
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-12")
        self.mgr._fault_hook = None
        res = self.mgr.recover(captured[0], recovering_admin="alice", confirm_new_code=lambda _c: False)
        self.assertIsNone(res["new_recovery_code"])
        self.assertIsNone(self.store.recovery_pending())

    def test_crash_after_step_6_db_commit_flushes_audit_on_next_start(self) -> None:
        self._seed_users()
        self._crash_at("after_step_6_db_commit")
        with self.assertRaises(_SimulatedCrash):
            self.mgr.recover(self.initial_code, recovering_admin="alice", confirm_new_code=lambda _c: True)
        self.assertIsNone(self.store.recovery_pending())
        self.assertFalse(any(k == "owner_recovery" for k, _ in self._audit_rows()))
        # Next start flushes recovery_audit_pending automatically.
        reopened = self._open_store(self.mgr.current_session_codec(self.cfg))
        self.assertTrue(reopened.sign_in("alice", _PW))
        self.assertEqual(sum(1 for k, _ in self._audit_rows() if k == "owner_recovery"), 1)


if __name__ == "__main__":
    unittest.main()
