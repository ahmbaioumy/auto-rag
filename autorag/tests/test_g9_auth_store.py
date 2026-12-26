"""G9 S-A: auth_acl.sqlite lifecycle - bootstrap, lockout, revocation, last admin, audit (ACCESS_CONTRACT 5.1/5.3/5.4/7)."""

from __future__ import annotations

import json
import os
import random
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from autorag.engine.audit import AuditStore
from autorag.engine.auth_session import AuthError, SessionTokenCodec
from autorag.engine.auth_store import AuthStore, BootstrapManager
from autorag.engine.config import ConfigService

_PW = "correct horse battery"
_PW2 = "another long passphrase"
_KEY = b"k" * 32


class _Clock:
    def __init__(self) -> None:
        self.t = 2_000_000.0

    def __call__(self) -> float:
        return self.t


def _fast_derive(password: str, salt: bytes, iterations: int, svc: object) -> bytes:
    """Lifecycle tests only: one SHA-256 instead of 600000 PBKDF2 rounds (real parameters are proven in test_g9_session)."""
    import hashlib

    return hashlib.sha256(salt + password.encode("utf-8") + str(iterations).encode("ascii")).digest()


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        patcher = patch("autorag.engine.auth_session._derive", _fast_derive)
        patcher.start()
        self.addCleanup(patcher.stop)
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.svc = ConfigService()
        self.cfg = self.svc.load()
        self.clock = _Clock()
        self.audit = AuditStore(self.root / "audit.sqlite")
        self.codec = SessionTokenCodec(_KEY, self.cfg, config_service=self.svc, clock=self.clock)
        self.store = AuthStore(
            self.root / "auth_acl.sqlite",
            self.cfg,
            config_service=self.svc,
            codec=self.codec,
            audit_store=self.audit,
            ledger_path=self.root / "revocation_ledger.jsonl",
            clock=self.clock,
        )

    def audit_kinds(self) -> list[str]:
        with closing(sqlite3.connect(self.audit.db_path)) as conn:
            return [r[0] for r in conn.execute("SELECT event_type FROM audit_events ORDER BY id")]

    def two_admins(self) -> None:
        self.store.create_user("alice", _PW, roles=("admin",))
        self.store.create_user("root2", _PW, roles=("admin",))


class TestLockoutAndSession(_Base):
    def test_five_failures_lock_sixth_attempt_msg_acc_03(self) -> None:
        self.store.create_user("north_mgr", _PW, roles=("user",))
        limit = int(self.cfg.get("auth.lockout_after_failures"))
        for _ in range(limit):
            with self.assertRaises(AuthError) as ctx:
                self.store.sign_in("north_mgr", "wrong password here")
            self.assertEqual(ctx.exception.message_id, "MSG-ACC-01")
        with self.assertRaises(AuthError) as ctx:
            self.store.sign_in("north_mgr", _PW)
        self.assertEqual(ctx.exception.message_id, "MSG-ACC-03")
        self.assertIn("account_locked", self.audit_kinds())
        self.clock.t += float(self.cfg.get("auth.lockout_duration_min")) * 60 + 1
        self.assertTrue(self.store.sign_in("north_mgr", _PW))

    def test_unlock_clears_lockout_and_bumps_generation(self) -> None:
        self.store.create_user("u1", _PW, roles=("user",))
        for _ in range(int(self.cfg.get("auth.lockout_after_failures"))):
            with self.assertRaises(AuthError):
                self.store.sign_in("u1", "wrong password here")
        before = self.store.session_generation("u1")
        self.store.reset_password("u1", _PW2)
        self.assertEqual(self.store.session_generation("u1"), before + 1)
        self.assertTrue(self.store.sign_in("u1", _PW2))

    def test_unknown_user_generic_denial_and_login_events(self) -> None:
        with self.assertRaises(AuthError) as ctx:
            self.store.sign_in("nobody", _PW)
        self.assertEqual(ctx.exception.message_id, "MSG-ACC-01")
        self.store.create_user("u1", _PW, roles=("user",))
        self.store.sign_in("u1", _PW)
        kinds = self.audit_kinds()
        for want in ("login_failure", "login_success", "user_created"):
            self.assertIn(want, kinds)

    def test_session_valid_then_disable_invalidates_immediately(self) -> None:
        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",), must_change=False)
        token = self.store.sign_in("u1", _PW)
        self.assertEqual(self.store.validate(token).principal_id, "u1")
        epoch = self.store.acl_epoch()
        self.store.disable_user("u1")
        self.assertEqual(self.store.acl_epoch(), epoch + 1)
        with self.assertRaises(AuthError) as ctx:
            self.store.validate(token)
        self.assertEqual(ctx.exception.message_id, "MSG-ACC-02")
        with self.assertRaises(AuthError):
            self.store.sign_in("u1", _PW)
        self.assertIn("user_disabled", self.audit_kinds())

    def test_reset_role_change_delete_invalidate_tokens(self) -> None:
        self.two_admins()
        for action in ("reset", "role", "delete"):
            pid = "t_" + action
            self.store.create_user(pid, _PW, roles=("user",), must_change=False)
            token = self.store.sign_in(pid, _PW)
            if action == "reset":
                self.store.reset_password(pid, _PW2)
            elif action == "role":
                self.store.remove_role(pid, "user")
            else:
                self.store.delete_user(pid)
            with self.assertRaises(AuthError):
                self.store.validate(token)

    def test_short_reset_password_refused(self) -> None:
        self.store.create_user("u1", _PW, roles=("user",))
        with self.assertRaises(AuthError) as ctx:
            self.store.reset_password("u1", "short")
        self.assertIn("auth.min_password_length", str(ctx.exception))
        with self.assertRaises(AuthError):
            self.store.create_user("u2", "short", roles=("user",))

    def test_first_login_must_change_flag_from_config(self) -> None:
        self.store.create_user("u1", _PW, roles=("user",))
        self.assertTrue(self.store.must_change_password("u1"))
        self.store.change_password("u1", _PW, _PW2)
        self.assertFalse(self.store.must_change_password("u1"))
        with self.assertRaises(AuthError):
            self.store.change_password("u1", "not the password!!", _PW)

    def test_change_password_refused_when_locked_out(self) -> None:
        self.store.create_user("u1", _PW, roles=("user",), must_change=False)
        for _ in range(int(self.cfg.get("auth.lockout_after_failures"))):
            with self.assertRaises(AuthError):
                self.store.sign_in("u1", "wrong password here")
        with self.assertRaises(AuthError) as ctx:
            self.store.change_password("u1", _PW, _PW2)
        self.assertEqual(ctx.exception.message_id, "MSG-ACC-03")
        self.assertTrue(self.store.must_change_password("u1") is False)
        with self.assertRaises(AuthError) as ctx2:
            self.store.sign_in("u1", _PW)
        self.assertEqual(ctx2.exception.message_id, "MSG-ACC-03")

    def test_change_password_rechecks_authorization_inside_single_transaction(self) -> None:
        self.store.create_user("u1", _PW, roles=("user",), must_change=False)
        generation_before = self.store.session_generation("u1")

        def disable_during_hash(password, cfg, *, config_service=None):
            self.store.disable_user("u1")
            from autorag.engine.auth_session import hash_password as real_hash_password

            return real_hash_password(password, cfg, config_service=config_service)

        with patch("autorag.engine.auth_store.hash_password", side_effect=disable_during_hash):
            with self.assertRaises(AuthError):
                self.store.change_password("u1", _PW, _PW2)
        self.assertEqual(self.store.session_generation("u1"), generation_before)
        self.assertTrue(self.store.sign_in("u1", _PW))

    def test_interleaved_reset_disable_recreate_never_overwrites_change_password(self) -> None:
        rng = random.Random(7307)
        scenarios = ["reset", "disable", "recreate"]
        rng.shuffle(scenarios)
        for index, scenario in enumerate(scenarios):
            principal = f"race_user_{index}"
            interleaved_password = f"interleaved change phrase {rng.randrange(10000, 99999)}"
            change_password = f"change request phrase {rng.randrange(10000, 99999)}"
            self.store.create_user(principal, _PW, roles=("user",), must_change=False)
            from autorag.engine.auth_session import hash_password as real_hash_password

            fired = [False]

            def interleave(password, cfg, *, config_service=None):
                if not fired[0]:
                    fired[0] = True
                    if scenario == "reset":
                        self.store.reset_password(principal, interleaved_password)
                    elif scenario == "disable":
                        self.store.disable_user(principal)
                    else:
                        self.store.delete_user(principal)
                        self.store.create_user(principal, interleaved_password, roles=("user",), must_change=False)
                return real_hash_password(password, cfg, config_service=config_service)

            with patch("autorag.engine.auth_store.hash_password", side_effect=interleave):
                with self.assertRaises(AuthError):
                    self.store.change_password(principal, _PW, change_password)
            with self.assertRaises(AuthError):
                self.store.sign_in(principal, change_password)

    def test_change_password_with_token_validates_inside_transaction(self) -> None:
        self.store.create_user("u1", _PW, roles=("user",), must_change=False)
        stale = self.codec.issue("u1", self.store.session_generation("u1") - 1)
        with patch.object(self.store, "validate", return_value=SimpleNamespace(principal_id="u1")):
            with self.assertRaises(AuthError):
                self.store.change_password_with_token(stale, _PW, _PW2)


class TestLastAdminAndRoles(_Base):
    def test_sole_admin_cannot_be_disabled_deleted_or_demoted(self) -> None:
        self.store.create_user("alice", _PW, roles=("admin",))
        epoch = self.store.acl_epoch()
        for op in (
            lambda: self.store.disable_user("alice"),
            lambda: self.store.delete_user("alice"),
            lambda: self.store.remove_role("alice", "admin"),
        ):
            with self.assertRaises(AuthError) as ctx:
                op()
            self.assertEqual(ctx.exception.message_id, "MSG-SEC-04")
        self.assertEqual(self.store.acl_epoch(), epoch)
        self.assertEqual(self.store.active_admin_count(), 1)

    def test_concurrent_disable_of_two_admins_leaves_one(self) -> None:
        self.two_admins()
        results: list[object] = []
        barrier = threading.Barrier(2)

        def _go(pid: str) -> None:
            barrier.wait()
            try:
                self.store.disable_user(pid)
                results.append("ok")
            except AuthError as exc:
                results.append(exc.message_id)

        threads = [threading.Thread(target=_go, args=(p,)) for p in ("alice", "root2")]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)
        self.assertEqual(sorted(map(str, results)), ["MSG-SEC-04", "ok"])
        self.assertEqual(self.store.active_admin_count(), 1)

    def test_role_with_dependents_cannot_be_deleted_or_renamed(self) -> None:
        self.store.create_user("north_mgr", _PW, roles=("user",))
        for op in (lambda: self.store.delete_role("user"), lambda: self.store.rename_role("user", "staff")):
            with self.assertRaises(AuthError) as ctx:
                op()
            self.assertEqual(ctx.exception.message_id, "MSG-SEC-03")
        self.store.ensure_role("empty_role")
        self.store.rename_role("empty_role", "renamed_role")
        self.store.delete_role("renamed_role")


class TestRevocationLedger(_Base):
    def test_ledger_record_and_hash_chain(self) -> None:
        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",))
        self.store.disable_user("u1")
        self.store.revoke_policy("alice")
        lines = (self.root / "revocation_ledger.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        recs = [json.loads(x) for x in lines]
        self.assertEqual([r["action"] for r in recs], ["disable", "policy_revoke"])
        for r in recs:
            self.assertEqual(sorted(r), ["account_id", "acl_epoch", "action", "arg", "before_epoch", "before_gen_seq", "closes", "gen_seq", "kind", "mac", "prev_sha256", "principal_id", "sha256", "store_version", "timestamp"])
        self.assertEqual(recs[1]["prev_sha256"], recs[0]["sha256"])
        self.assertTrue(self.store.verify_ledger())
        tampered = lines[0].replace("u1", "u9")
        (self.root / "revocation_ledger.jsonl").write_text(tampered + "\n" + lines[1] + "\n", encoding="utf-8")
        self.assertFalse(self.store.verify_ledger())

    def test_failed_ledger_write_fails_closed_rolls_back_and_leaves_no_entry(self) -> None:
        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",), must_change=False)
        token = self.store.sign_in("u1", _PW)
        epoch = self.store.acl_epoch()
        ledger = self.root / "revocation_ledger.jsonl"
        before = ledger.read_bytes() if ledger.exists() else b""
        with patch("autorag.engine.auth_store.os.fsync", side_effect=OSError("disk full")):
            with self.assertRaises(AuthError) as ctx:
                self.store.disable_user("u1")
        self.assertEqual(ctx.exception.message_id, "MSG-ACC-01")
        self.assertEqual(self.store.acl_epoch(), epoch)
        self.assertEqual(self.store.validate(token).principal_id, "u1")
        after = ledger.read_bytes() if ledger.exists() else b""
        self.assertEqual(after, before)  # the failed entry was cut off again: nothing can be redone later
        self.assertEqual(self.store.validate(token).principal_id, "u1")

    def test_unreadable_ledger_refuses_with_the_damaged_log_message(self) -> None:
        self.two_admins()
        bad = self.root / "ledger_dir"
        bad.mkdir()  # a directory where the ledger file should be
        store2 = AuthStore(
            self.root / "auth_acl.sqlite", self.cfg, config_service=self.svc, codec=self.codec,
            audit_store=self.audit, ledger_path=bad, clock=self.clock,
        )
        with self.assertRaises(AuthError) as ctx:
            store2.disable_user("alice")
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-12")

    def test_restart_cannot_resurrect_revoked_access(self) -> None:
        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",), must_change=False)
        token = self.store.sign_in("u1", _PW)
        self.store.disable_user("u1")
        reopened = AuthStore(
            self.root / "auth_acl.sqlite", self.cfg, config_service=self.svc, codec=self.codec,
            audit_store=self.audit, ledger_path=self.root / "revocation_ledger.jsonl", clock=self.clock,
        )
        with self.assertRaises(AuthError):
            reopened.validate(token)

    def test_restored_older_db_detected_by_ledger(self) -> None:
        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",))
        snapshot = self.root / "old.sqlite"
        with closing(sqlite3.connect(self.store.db_path)) as src, closing(sqlite3.connect(snapshot)) as dst:
            src.backup(dst)
        self.store.disable_user("u1")
        self.store.revoke_policy("alice")  # two steps behind (one step is finished by redo)
        reopened = AuthStore(
            snapshot, self.cfg, config_service=self.svc, codec=self.codec,
            audit_store=self.audit, ledger_path=self.root / "revocation_ledger.jsonl", clock=self.clock,
        )
        with self.assertRaises(AuthError):
            reopened.sign_in("u1", _PW)


class TestAccountIdentity(_Base):
    def test_every_account_gets_immutable_random_id(self) -> None:
        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",))
        first = self.store.account_id("u1")
        self.assertEqual(len(first), 32)
        self.assertNotEqual(first, self.store.account_id("alice"))
        self.store.reset_password("u1", _PW2)
        self.store.disable_user("u1")
        self.assertEqual(self.store.account_id("u1"), first)

    def test_deleted_then_recreated_principal_rejects_the_old_token(self) -> None:
        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",), must_change=False)
        old_id = self.store.account_id("u1")
        old_token = self.store.sign_in("u1", _PW)
        old_generation = self.store.session_generation("u1")
        self.store.delete_user("u1")
        self.store.create_user("u1", _PW, roles=("user",), must_change=False)
        self.assertNotEqual(self.store.account_id("u1"), old_id)
        self.assertGreater(self.store.session_generation("u1"), old_generation)
        with self.assertRaises(AuthError) as ctx:
            self.store.validate(old_token)
        self.assertEqual(ctx.exception.message_id, "MSG-ACC-02")
        self.assertEqual(self.store.validate(self.store.sign_in("u1", _PW)).principal_id, "u1")

    def test_generations_never_repeat_across_accounts_and_resets(self) -> None:
        seen: list[int] = []
        for name in ("a1", "a2", "a3"):
            self.store.create_user(name, _PW, roles=("user",))
            seen.append(self.store.session_generation(name))
        self.store.reset_password("a1", _PW2)
        seen.append(self.store.session_generation("a1"))
        self.assertEqual(len(set(seen)), len(seen))
        self.assertEqual(seen, sorted(seen))


class TestResetLedger(_Base):
    def _snapshot(self) -> Path:
        snap = self.root / "snap.sqlite"
        with closing(sqlite3.connect(self.store.db_path)) as src, closing(sqlite3.connect(snap)) as dst:
            src.backup(dst)
        return snap

    def _reopen(self, db: Path) -> AuthStore:
        return AuthStore(
            db, self.cfg, config_service=self.svc, codec=self.codec, audit_store=self.audit,
            ledger_path=self.root / "revocation_ledger.jsonl", clock=self.clock,
        )

    def test_password_reset_is_ledgered_with_versions_and_no_secret(self) -> None:
        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",))
        self.store.reset_password("u1", _PW2)
        ledger_file = self.root / "revocation_ledger.jsonl"
        self.assertTrue(ledger_file.exists())
        text = ledger_file.read_text(encoding="utf-8")
        rec = json.loads(text.splitlines()[-1])
        self.assertEqual(rec["action"], "password_reset")
        self.assertEqual(rec["kind"], "intent")
        self.assertIn("sealed_hash", rec["arg"])
        with closing(sqlite3.connect(self.store.db_path)) as conn:
            stored = conn.execute("SELECT password_hash FROM users WHERE principal_id = 'u1'").fetchone()[0]
        self.assertNotIn(stored.split("$")[2], text)  # the salt of the stored hash never appears in the clear
        self.assertEqual(rec["acl_epoch"], self.store.acl_epoch())
        self.assertEqual(rec["gen_seq"], self.store.session_generation("u1"))
        self.assertEqual(rec["account_id"], self.store.account_id("u1"))
        for secret in (_PW, _PW2, "pbkdf2"):
            self.assertNotIn(secret, text)
        self.assertTrue(self.store.verify_ledger())

    def test_db_older_than_a_password_reset_refuses_sign_in_and_sessions(self) -> None:
        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",))
        snap = self._snapshot()
        self.store.reset_password("u1", _PW2)
        self.store.revoke_policy("alice")  # two steps behind: a one-step-old DB is finished by redo (test_g9_ledger_recovery)
        old = self._reopen(snap)
        for call in (lambda: old.sign_in("u1", _PW), lambda: old.validate(self.codec.issue("u1", 1))):
            with self.assertRaises(AuthError) as ctx:
                call()
            self.assertEqual(ctx.exception.message_id, "MSG-SEC-08")
            self.assertIn("older", str(ctx.exception))

    def test_db_older_than_a_delete_recreate_cannot_reuse_generations(self) -> None:
        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",))
        token = self.store.sign_in("u1", _PW)
        snap = self._snapshot()
        self.store.delete_user("u1")
        self.store.revoke_policy("alice")  # two steps behind
        old = self._reopen(snap)
        with self.assertRaises(AuthError) as ctx:
            old.validate(token)
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-08")


class TestRestrictedSessions(_Base):
    def test_must_change_token_can_only_change_the_password(self) -> None:
        self.store.create_user("u1", _PW, roles=("user",))
        token = self.store.sign_in("u1", _PW)
        with self.assertRaises(AuthError) as ctx:
            self.store.validate(token)
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-09")
        self.assertEqual(self.store.validate(token, for_password_change=True).principal_id, "u1")
        self.store.change_password_with_token(token, _PW, _PW2)
        with self.assertRaises(AuthError):  # old token died with the generation bump
            self.store.validate(token, for_password_change=True)
        fresh = self.store.sign_in("u1", _PW2)
        self.assertEqual(self.store.validate(fresh).principal_id, "u1")

    def test_change_with_token_still_needs_the_old_password(self) -> None:
        self.store.create_user("u1", _PW, roles=("user",))
        token = self.store.sign_in("u1", _PW)
        with self.assertRaises(AuthError):
            self.store.change_password_with_token(token, "not the password!!", _PW2)

    def test_locked_account_session_is_refused_even_with_a_valid_token(self) -> None:
        self.store.create_user("u1", _PW, roles=("user",), must_change=False)
        token = self.store.sign_in("u1", _PW)
        self.assertEqual(self.store.validate(token).principal_id, "u1")
        for _ in range(int(self.cfg.get("auth.lockout_after_failures"))):
            with self.assertRaises(AuthError):
                self.store.sign_in("u1", "wrong password here")
        with self.assertRaises(AuthError) as ctx:
            self.store.validate(token)
        self.assertEqual(ctx.exception.message_id, "MSG-ACC-03")
        self.clock.t += float(self.cfg.get("auth.lockout_duration_min")) * 60 + 1
        self.assertEqual(self.store.validate(token).principal_id, "u1")

    def test_validate_checks_deletion_and_generation_every_call(self) -> None:
        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",), must_change=False)
        token = self.store.sign_in("u1", _PW)
        for _ in range(3):
            self.store.validate(token)
        self.store.reset_password("u1", _PW2)
        self.store.change_password("u1", _PW2, _PW)  # clears must_change after the reset
        with self.assertRaises(AuthError):
            self.store.validate(token)
        token2 = self.store.sign_in("u1", _PW)
        self.store.delete_user("u1")
        with self.assertRaises(AuthError) as ctx:
            self.store.validate(token2)
        self.assertEqual(ctx.exception.message_id, "MSG-ACC-02")


class TestStoreVersion(_Base):
    """N2: no migration code; a store without this app's version marker is refused and left untouched."""

    def _open(self, db: Path, ledger: Path | None = None) -> AuthStore:
        return AuthStore(
            db, self.cfg, config_service=self.svc, codec=self.codec, audit_store=self.audit,
            ledger_path=ledger or self.root / "revocation_ledger.jsonl", clock=self.clock,
        )

    def test_new_store_carries_the_version_marker(self) -> None:
        with closing(sqlite3.connect(self.store.db_path)) as conn:
            value = conn.execute("SELECT value FROM meta WHERE key = 'store_version'").fetchone()[0]
        self.assertEqual(value, int(self.svc.engine_setting("g9_security", "store_version")))

    def test_old_store_without_marker_is_refused_and_not_touched(self) -> None:
        old = self.root / "old_store.sqlite"
        with closing(sqlite3.connect(old)) as conn:  # the pre-fix layout: no account_id, no marker
            conn.execute("CREATE TABLE users (principal_id TEXT PRIMARY KEY, password_hash TEXT NOT NULL, active INTEGER NOT NULL, "
                         "failed_attempts INTEGER NOT NULL, locked_until REAL NOT NULL, session_generation INTEGER NOT NULL, must_change INTEGER NOT NULL)")
            conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value INTEGER NOT NULL)")
            conn.execute("INSERT INTO meta (key, value) VALUES ('acl_epoch', 3)")
            conn.commit()
        before = old.read_bytes()
        with self.assertRaises(AuthError) as ctx:
            self._open(old)
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-11")
        self.assertEqual(old.read_bytes(), before)

    def test_store_with_unknown_version_is_refused_at_open_and_on_later_use(self) -> None:
        with closing(sqlite3.connect(self.store.db_path)) as conn:
            conn.execute("UPDATE meta SET value = 99 WHERE key = 'store_version'")
            conn.commit()
        with self.assertRaises(AuthError) as ctx:
            self._open(self.store.db_path)
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-11")
        with self.assertRaises(AuthError) as ctx2:  # the already open store notices the swap too
            self.store.sign_in("nobody", _PW)
        self.assertEqual(ctx2.exception.message_id, "MSG-SEC-11")

    def test_ledger_record_of_another_version_is_refused(self) -> None:
        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",))
        self.store.disable_user("u1")
        ledger = self.root / "revocation_ledger.jsonl"
        recs = [json.loads(x) for x in ledger.read_text(encoding="utf-8").splitlines()]
        recs[0].pop("store_version")  # what an old-format ledger looks like
        ledger.write_text("\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")
        with self.assertRaises(AuthError) as ctx:
            self.store.sign_in("alice", _PW)
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-11")

    def test_marker_written_in_db_and_ledger(self) -> None:
        expected = int(self.svc.engine_setting("g9_security", "store_version"))
        with closing(sqlite3.connect(self.store.db_path)) as conn:
            db_version = conn.execute("SELECT value FROM meta WHERE key = 'store_version'").fetchone()[0]
        header = json.loads(self.store.ledger_header_path.read_text(encoding="utf-8"))
        self.assertEqual(db_version, expected)
        self.assertEqual(header["store_version"], expected)

    def test_other_version_refused_msg_sec_11_before_schema_change(self) -> None:
        other_version = int(self.svc.engine_setting("g9_security", "store_version")) + 1
        other = self.root / "other_version.sqlite"
        with closing(sqlite3.connect(other)) as conn:
            conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value INTEGER NOT NULL)")
            conn.execute("INSERT INTO meta (key, value) VALUES ('store_version', ?)", (other_version,))
            conn.commit()
        before = other.read_bytes()
        with self.assertRaises(AuthError) as ctx:
            self._open(other, self.root / "other_version_ledger.jsonl")
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-11")
        self.assertEqual(other.read_bytes(), before)

    def test_marker_mismatch_refused_msg_sec_12(self) -> None:
        other_version = int(self.svc.engine_setting("g9_security", "store_version")) + 1
        self.store.ledger_header_path.write_text(
            json.dumps({"store_version": other_version}) + "\n",
            encoding="utf-8",
        )
        with self.assertRaises(AuthError) as ctx:
            self._open(self.store.db_path)
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-12")
        with self.assertRaises(AuthError) as ctx2:
            self.store.sign_in("nobody", _PW)
        self.assertEqual(ctx2.exception.message_id, "MSG-SEC-12")


_OWNER = "S-1-5-21-111-222-333-1001"
_OTHER = "S-1-5-21-111-222-333-1002"


class TestBootstrap(_Base):
    def _mgr(self, sid: str | None = _OWNER) -> BootstrapManager:
        provider = (lambda: sid) if sid is not None else None
        return BootstrapManager(
            self.store, self.root / "bootstrap.token", self.cfg, config_service=self.svc, clock=self.clock,
            sid_provider=provider,
        )

    def test_owner_sid_comes_from_process_token_and_dacl_is_owner_only(self) -> None:
        from autorag.engine.win_owner import current_owner_sid, read_acl

        mgr = self._mgr(None)  # default provider = the process token
        token = mgr.issue()
        sid = current_owner_sid()
        self.assertTrue(sid)
        acl = read_acl(self.root / "bootstrap.token")
        self.assertEqual(acl["sids"], [sid])
        self.assertEqual(acl["entries"], 1)
        self.assertTrue(acl["protected"])
        self.assertEqual(json.loads((self.root / "bootstrap.token").read_text(encoding="utf-8"))["owner"], sid)
        mgr.create_first_admin(token, "alice", _PW)
        self.assertFalse((self.root / "bootstrap.token").exists())

    def test_no_caller_supplied_owner_anywhere(self) -> None:
        import inspect

        for fn in (BootstrapManager.issue, BootstrapManager.reveal_to_launcher, BootstrapManager.create_first_admin):
            self.assertNotIn("owner_id", inspect.signature(fn).parameters)

    def test_token_lifecycle_create_first_admin_and_delete(self) -> None:
        mgr = self._mgr()
        self.assertTrue(mgr.required())
        token = mgr.issue()
        self.assertTrue((self.root / "bootstrap.token").is_file())
        mgr.create_first_admin(token, "alice", _PW)
        self.assertFalse((self.root / "bootstrap.token").exists())
        self.assertFalse(mgr.required())
        self.assertEqual(self.store.active_admin_count(), 1)
        with self.assertRaises(AuthError):
            mgr.create_first_admin(token, "mallory", _PW)

    def test_other_windows_user_denied_zero_bytes_revealed(self) -> None:
        owner = self._mgr(_OWNER)
        token = owner.issue()
        other = self._mgr(_OTHER)
        for call in (lambda: other.reveal_to_launcher(), lambda: other.create_first_admin(token, "alice", _PW)):
            with self.assertRaises(AuthError) as ctx:
                call()
            self.assertEqual(ctx.exception.message_id, "MSG-ACC-01")
            self.assertNotIn(token, str(ctx.exception))
        self.assertEqual(self.store.active_admin_count(), 0)
        self.assertTrue(owner.reveal_to_launcher())

    def test_wrong_token_and_expiry_refused(self) -> None:
        mgr = self._mgr()
        token = mgr.issue()
        with self.assertRaises(AuthError) as ctx:
            mgr.create_first_admin("x" * len(token), "alice", _PW)
        self.assertNotIn(token, str(ctx.exception))
        self.clock.t += float(self.cfg.get("auth.bootstrap_token_ttl_min")) * 60 + 1
        with self.assertRaises(AuthError):
            mgr.create_first_admin(token, "alice", _PW)
        self.assertEqual(self.store.active_admin_count(), 0)

    def test_concurrent_bootstrap_creates_exactly_one_admin(self) -> None:
        mgr = self._mgr()
        token = mgr.issue()
        outcomes: list[str] = []
        barrier = threading.Barrier(4)

        def _go(name: str) -> None:
            barrier.wait()
            try:
                mgr.create_first_admin(token, name, _PW)
                outcomes.append("ok")
            except AuthError as exc:
                outcomes.append(exc.message_id)

        threads = [threading.Thread(target=_go, args=("admin%d" % i,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        self.assertEqual(outcomes.count("ok"), 1)
        self.assertEqual(self.store.user_count(), 1)

    def test_first_admin_succeeds_while_another_attempt_holds_the_token_file_open(self) -> None:
        # fix 2g: the race behind the one-time "0 != 1" above. On Windows a reader in _load() blocks the winner's unlink;
        # the admin was created, so the call must still report success and the token file is removed afterwards.
        mgr = self._mgr()
        token = mgr.issue()
        reader = open(mgr.token_path, "rb")  # noqa: SIM115 - held open on purpose, like a concurrent _load()
        release = threading.Timer(0.3, reader.close)
        release.start()
        try:
            mgr.create_first_admin(token, "admin0", _PW)
        finally:
            release.join(5)
            reader.close()
        self.assertEqual(self.store.user_count(), 1)
        self.assertFalse(mgr.token_path.exists())
        with self.assertRaises(AuthError):
            mgr.create_first_admin(token, "admin1", _PW)
        self.assertEqual(self.store.user_count(), 1)

    def test_issue_refused_once_users_exist(self) -> None:
        mgr = self._mgr()
        mgr.issue()
        self.store.create_user("alice", _PW, roles=("admin",))
        with self.assertRaises(AuthError):
            mgr.issue()


if __name__ == "__main__":
    unittest.main()
