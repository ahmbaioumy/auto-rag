"""G9 fix round 2, N1: a crash or a failed COMMIT must never lock everybody out (ledger intent, redo, abort, torn tail)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from typing import Any
from unittest.mock import patch

from autorag.engine.auth_session import AuthError, SessionTokenCodec
from autorag.engine.auth_store import AuthStore
from autorag.tests.test_g9_auth_store import _PW, _PW2, _Base


class _FlakyConn:
    """Connection proxy whose COMMIT fails a set number of times (None = always) with the real SQLite error text."""

    def __init__(self, conn: sqlite3.Connection, state: dict[str, Any]) -> None:
        self._conn = conn
        self._state = state

    def execute(self, sql: str, *args: Any) -> Any:
        if sql.strip().upper() == "COMMIT":
            left = self._state["fails"]
            if left is None or left > 0:
                if left is not None:
                    self._state["fails"] = left - 1
                self._state["attempts"] += 1
                raise sqlite3.OperationalError("database is locked")
        return self._conn.execute(sql, *args)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


class _FlakyStore(AuthStore):
    commit_state: dict[str, Any] = {"fails": 0, "attempts": 0}

    def _connect(self) -> sqlite3.Connection:
        return _FlakyConn(super()._connect(), self.commit_state)  # type: ignore[return-value]


class _Rec(_Base):
    def reopen(self, db: Path | None = None, cls: type[AuthStore] = AuthStore) -> AuthStore:
        return cls(
            db or self.store.db_path, self.cfg, config_service=self.svc, codec=self.codec, audit_store=self.audit,
            ledger_path=self.root / "revocation_ledger.jsonl", clock=self.clock,
        )

    @property
    def ledger(self) -> Path:
        return self.root / "revocation_ledger.jsonl"

    def snapshot(self, name: str) -> Path:
        snap = self.root / name
        with closing(sqlite3.connect(self.store.db_path)) as src, closing(sqlite3.connect(snap)) as dst:
            src.backup(dst)
        return snap

    def restore(self, snap: Path) -> None:
        with closing(sqlite3.connect(snap)) as src, closing(sqlite3.connect(self.store.db_path)) as dst:
            src.backup(dst)


class TestOneStepRedo(_Rec):
    def test_db_put_back_one_step_gains_nothing_the_step_is_reapplied(self) -> None:
        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",), must_change=False)
        token = self.store.sign_in("u1", _PW)
        snap = self.snapshot("one_step_old.sqlite")
        self.store.disable_user("u1")
        self.restore(snap)  # attacker/backup: the DB is one step older than the ledger
        again = self.reopen()
        with self.assertRaises(AuthError):
            again.sign_in("u1", _PW)
        with self.assertRaises(AuthError):
            again.validate(token)
        self.assertEqual(again.sign_in("alice", _PW) != "", True)
        self.assertIn("ledger_redo", self.audit_kinds())
        self.assertEqual(again.ledger_actions(), [("intent", "disable")])  # the ledger itself is never rolled back

    def test_one_step_old_db_cannot_bring_back_an_old_password(self) -> None:
        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",), must_change=False)
        snap = self.snapshot("before_reset.sqlite")
        self.store.reset_password("u1", _PW2)
        self.restore(snap)
        again = self.reopen()
        with self.assertRaises(AuthError):
            again.sign_in("u1", _PW)
        self.assertTrue(again.sign_in("u1", _PW2))

    def test_two_or_more_steps_behind_is_refused(self) -> None:
        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",), must_change=False)
        snap = self.snapshot("two_old.sqlite")
        self.store.disable_user("u1")
        self.store.revoke_policy("alice")
        self.restore(snap)
        again = self.reopen()
        with self.assertRaises(AuthError) as ctx:
            again.sign_in("alice", _PW)
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-08")
        self.assertEqual(again.ledger_actions(), [("intent", "disable"), ("intent", "policy_revoke")])

    def test_before_value_mismatch_is_refused(self) -> None:
        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",), must_change=False)
        snap = self.snapshot("mismatch.sqlite")
        self.store.create_user("u3", _PW, roles=("user",), must_change=False)  # generation moves on, no ledger entry
        self.store.disable_user("u1")
        self.restore(snap)  # one entry behind, but its "before" values do not match this older DB
        again = self.reopen()
        with self.assertRaises(AuthError) as ctx:
            again.sign_in("alice", _PW)
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-08")

    def test_redo_of_a_different_account_incarnation_is_refused(self) -> None:
        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",), must_change=False)
        snap = self.snapshot("incarnation.sqlite")
        self.store.disable_user("u1")
        self.restore(snap)
        with closing(sqlite3.connect(self.store.db_path)) as conn:
            conn.execute("UPDATE users SET account_id = 'ffffffffffffffffffffffffffffffff' WHERE principal_id = 'u1'")
            conn.commit()
        again = self.reopen()
        with self.assertRaises(AuthError) as ctx:
            again.sign_in("alice", _PW)
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-08")


class TestCommitFailure(_Rec):
    def _store(self, fails: int | None, wait: float = 0.3, interval: float = 0.02) -> _FlakyStore:
        _FlakyStore.commit_state = {"fails": 0, "attempts": 0}
        store = self.reopen(cls=_FlakyStore)  # type: ignore[assignment]
        _FlakyStore.commit_state = {"fails": fails, "attempts": 0}  # only the action under test sees the failures
        store._commit_wait_sec = wait  # type: ignore[attr-defined]
        store._commit_interval_sec = interval  # type: ignore[attr-defined]
        return store  # type: ignore[return-value]

    def test_commit_that_never_succeeds_aborts_the_entry_and_nobody_is_locked_out(self) -> None:
        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",), must_change=False)
        token = self.store.sign_in("u1", _PW)
        flaky = self._store(None)
        with self.assertRaises(AuthError) as ctx:
            flaky.disable_user("u1")
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-13")
        self.assertGreater(_FlakyStore.commit_state["attempts"], 1)  # it waited and retried
        # the entry is closed by a signed aborted record, the chain and the MACs are intact
        self.assertEqual(self.store.ledger_actions(), [("intent", "disable"), ("aborted", "disable")])
        self.assertTrue(self.store.verify_ledger())
        # the action did not happen, everybody can still sign in, and a restart finds nothing to redo
        self.assertEqual(self.store.validate(token).principal_id, "u1")
        _FlakyStore.commit_state = {"fails": 0, "attempts": 0}
        again = self.reopen()
        self.assertTrue(again.sign_in("alice", _PW))
        self.assertTrue(again.sign_in("u1", _PW))
        self.assertNotIn("ledger_redo", self.audit_kinds())
        # the very same action works once the database is available again
        again.disable_user("u1")
        self.assertEqual(again.ledger_actions(), [("intent", "disable"), ("aborted", "disable"), ("intent", "disable")])
        self.assertTrue(again.verify_ledger())

    def test_commit_that_succeeds_after_a_few_tries_completes_the_action(self) -> None:
        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",), must_change=False)
        flaky = self._store(2)
        flaky.disable_user("u1")
        self.assertEqual(_FlakyStore.commit_state["attempts"], 2)
        self.assertEqual(self.store.ledger_actions(), [("intent", "disable")])
        with self.assertRaises(AuthError):
            self.store.sign_in("u1", _PW)

    def test_password_change_commit_failure_keeps_the_old_password(self) -> None:
        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",), must_change=False)
        flaky = self._store(None)
        with self.assertRaises(AuthError) as ctx:
            flaky.change_password("u1", _PW, _PW2)
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-13")
        _FlakyStore.commit_state = {"fails": 0, "attempts": 0}
        self.assertTrue(self.reopen().sign_in("u1", _PW))
        self.assertEqual(self.store.ledger_actions()[-1], ("aborted", "password_reset"))

    def test_a_real_read_lock_held_by_another_connection(self) -> None:
        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",), must_change=False)
        store = self.reopen()
        store._busy_sec = 0.2
        store._commit_wait_sec = 0.6
        store._commit_interval_sec = 0.05
        reader = sqlite3.connect(self.store.db_path, isolation_level=None)
        try:
            reader.execute("BEGIN")
            reader.execute("SELECT COUNT(*) FROM users").fetchone()  # holds a shared lock: COMMIT cannot finish
            with self.assertRaises(AuthError) as ctx:
                store.disable_user("u1")
            self.assertEqual(ctx.exception.message_id, "MSG-SEC-13")
        finally:
            reader.execute("ROLLBACK")
            reader.close()
        self.assertEqual(store.ledger_actions(), [("intent", "disable"), ("aborted", "disable")])
        self.assertTrue(self.reopen().sign_in("alice", _PW))
        self.assertTrue(self.reopen().sign_in("u1", _PW))


class TestLedgerDamage(_Rec):
    def _two_entries(self) -> None:
        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",), must_change=False)
        self.store.disable_user("u1")
        self.store.revoke_policy("alice")

    def test_half_written_last_line_is_cut_off_and_audited(self) -> None:
        self._two_entries()
        raw = self.ledger.read_bytes()
        self.ledger.write_bytes(raw[:-17])  # the last line lost its tail (and its newline)
        again = self.reopen()
        self.assertTrue(again.sign_in("alice", _PW))
        self.assertIn("ledger_tail_cut", self.audit_kinds())
        self.assertEqual(again.ledger_actions(), [("intent", "disable")])
        self.assertTrue(self.ledger.read_bytes().endswith(b"\n"))
        self.assertTrue(again.verify_ledger())

    def test_a_complete_line_without_its_newline_counts_as_torn(self) -> None:
        self._two_entries()
        self.ledger.write_bytes(self.ledger.read_bytes()[:-1])
        again = self.reopen()
        self.assertTrue(again.sign_in("alice", _PW))
        self.assertEqual(again.ledger_actions(), [("intent", "disable")])

    def test_torn_tail_cut_failure_refuses(self) -> None:
        self._two_entries()
        self.ledger.write_bytes(self.ledger.read_bytes()[:-17])
        with patch.object(AuthStore, "_cut_to", return_value=False):
            with self.assertRaises(AuthError) as ctx:
                self.reopen()
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-12")
        self.assertNotIn("ledger_tail_cut", self.audit_kinds())

    def test_torn_tail_fsync_failure_refuses(self) -> None:
        self._two_entries()
        self.ledger.write_bytes(self.ledger.read_bytes()[:-17])
        with patch("autorag.engine.auth_store.os.fsync", side_effect=OSError("simulated fsync failure")):
            with self.assertRaises(AuthError) as ctx:
                self.reopen()
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-12")
        self.assertNotIn("ledger_tail_cut", self.audit_kinds())

    def test_damage_in_the_middle_refuses_everything_and_changes_nothing(self) -> None:
        self._two_entries()
        lines = self.ledger.read_bytes().split(b"\n")
        lines[0] = lines[0].replace(b"u1", b"u7")
        self.ledger.write_bytes(b"\n".join(lines))
        before = self.ledger.read_bytes()
        again = self.reopen()
        for call in (lambda: again.sign_in("alice", _PW), lambda: again.disable_user("root2")):
            with self.assertRaises(AuthError) as ctx:
                call()
            self.assertEqual(ctx.exception.message_id, "MSG-SEC-12")
        self.assertEqual(self.ledger.read_bytes(), before)
        self.assertFalse(again.verify_ledger())

    def test_a_torn_tail_behind_a_damaged_chain_is_not_cut(self) -> None:
        self._two_entries()
        lines = self.ledger.read_bytes().split(b"\n")
        lines[0] = lines[0].replace(b"u1", b"u7")
        self.ledger.write_bytes(b"\n".join(lines)[:-9])
        before = self.ledger.read_bytes()
        with self.assertRaises(AuthError) as ctx:
            self.reopen().sign_in("alice", _PW)
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-12")
        self.assertEqual(self.ledger.read_bytes(), before)

    def test_a_complete_last_line_with_a_wrong_mac_is_damage_not_a_torn_tail(self) -> None:
        self._two_entries()
        lines = self.ledger.read_bytes().split(b"\n")
        rec = json.loads(lines[1])
        rec["principal_id"] = "root2"
        rec["sha256"] = self.store._record_hash(rec)  # an attacker can redo the public hash, not the MAC
        lines[1] = json.dumps(rec, sort_keys=True).encode("utf-8")
        self.ledger.write_bytes(b"\n".join(lines))
        with self.assertRaises(AuthError) as ctx:
            self.reopen().sign_in("alice", _PW)
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-12")

    def test_ledger_signed_with_another_key_is_refused(self) -> None:
        self._two_entries()
        other = SessionTokenCodec(b"z" * 32, self.cfg, config_service=self.svc, clock=self.clock)
        store = AuthStore(self.store.db_path, self.cfg, config_service=self.svc, codec=other, audit_store=self.audit,
                          ledger_path=self.ledger, clock=self.clock)
        with self.assertRaises(AuthError) as ctx:
            store.sign_in("alice", _PW)
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-12")

    def test_password_hash_is_sealed_in_the_ledger(self) -> None:
        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",), must_change=False)
        self.store.reset_password("u1", _PW2)
        with closing(sqlite3.connect(self.store.db_path)) as conn:
            stored = conn.execute("SELECT password_hash FROM users WHERE principal_id = 'u1'").fetchone()[0]
        text = self.ledger.read_text(encoding="utf-8")
        for part in stored.split("$")[1:]:
            self.assertNotIn(part, text)
        self.assertNotIn(hashlib.sha256(_PW2.encode()).hexdigest(), text)


class TestStartupDoesNotLockOut(_Rec):
    def test_other_users_sign_in_after_redo_without_any_manual_step(self) -> None:
        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",), must_change=False)
        snap = self.snapshot("pre.sqlite")
        self.store.disable_user("u1")
        self.restore(snap)
        for name in ("alice", "root2"):
            self.assertTrue(self.reopen().sign_in(name, _PW))
        self.assertEqual(self.audit_kinds().count("ledger_redo"), 1)  # finished once, then consistent


if __name__ == "__main__":
    unittest.main()
