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
from autorag.engine.auth_store import AuthStore, InMemoryVault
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
                self.reopen().sign_in("alice", _PW)
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-12")
        self.assertNotIn("ledger_tail_cut", self.audit_kinds())

    def test_torn_tail_fsync_failure_refuses(self) -> None:
        self._two_entries()
        self.ledger.write_bytes(self.ledger.read_bytes()[:-17])
        with patch("autorag.engine.auth_store.os.fsync", side_effect=OSError("simulated fsync failure")):
            with self.assertRaises(AuthError) as ctx:
                self.reopen().sign_in("alice", _PW)
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-12")
        self.assertNotIn("ledger_tail_cut", self.audit_kinds())

    def test_torn_tail_fsync_failure_refuses_twice_then_recovers_with_one_audit(self) -> None:
        self._two_entries()
        raw = self.ledger.read_bytes()[:-17]
        expected_offset = raw.rfind(b"\n") + 1
        self.ledger.write_bytes(raw)
        with patch("autorag.engine.auth_store.os.fsync", side_effect=OSError("simulated fsync failure")):
            store = self.reopen()
            for _ in range(2):
                with self.assertRaises(AuthError) as ctx:
                    store.sign_in("alice", _PW)
                self.assertEqual(ctx.exception.message_id, "MSG-SEC-12")
            self.assertNotIn("ledger_tail_cut", self.audit_kinds())
        self.assertTrue(store.sign_in("alice", _PW))
        self.assertEqual(self.audit_kinds().count("ledger_tail_cut"), 1)
        with closing(sqlite3.connect(self.audit.db_path)) as conn:
            row = conn.execute(
                "SELECT details_json FROM audit_events WHERE event_type = 'ledger_tail_cut' ORDER BY id DESC LIMIT 1"
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(json.loads(str(row[0]))["cut_at_byte"], expected_offset)

    def test_torn_tail_fsync_failure_two_threads(self) -> None:
        import threading

        self._two_entries()
        raw = self.ledger.read_bytes()[:-17]
        expected_offset = raw.rfind(b"\n") + 1
        self.ledger.write_bytes(raw)
        with patch("autorag.engine.auth_store.os.fsync", side_effect=OSError("simulated fsync failure")):
            store = self.reopen()
            with self.assertRaises(AuthError) as ctx:
                store.sign_in("alice", _PW)
            self.assertEqual(ctx.exception.message_id, "MSG-SEC-12")
            self.assertNotIn("ledger_tail_cut", self.audit_kinds())
        barrier = threading.Barrier(2)
        results: list[str] = []
        errors: list[BaseException] = []

        def _worker() -> None:
            barrier.wait()
            try:
                tok = store.sign_in("alice", _PW)
                results.append(tok)
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        t1 = threading.Thread(target=_worker)
        t2 = threading.Thread(target=_worker)
        t1.start()
        t2.start()
        t1.join(30)
        t2.join(30)
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        self.assertEqual(self.audit_kinds().count("ledger_tail_cut"), 1)
        with closing(sqlite3.connect(self.audit.db_path)) as conn:
            row = conn.execute(
                "SELECT details_json FROM audit_events WHERE event_type = 'ledger_tail_cut' ORDER BY id DESC LIMIT 1"
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(json.loads(str(row[0]))["cut_at_byte"], expected_offset)

    def test_torn_tail_fsync_failure_other_store_appends_nothing_lost(self) -> None:
        self._two_entries()
        raw = self.ledger.read_bytes()[:-17]
        expected_offset = raw.rfind(b"\n") + 1
        self.ledger.write_bytes(raw)
        with patch("autorag.engine.auth_store.os.fsync", side_effect=OSError("simulated fsync failure")):
            store1 = self.reopen()
            with self.assertRaises(AuthError) as ctx:
                store1.sign_in("alice", _PW)
            self.assertEqual(ctx.exception.message_id, "MSG-SEC-12")
        # A second AuthStore on the same files (fsync works) reconciles, signs in, and appends one more admin change.
        store2 = self.reopen()
        self.assertTrue(store2.sign_in("alice", _PW))
        store2.disable_user("root2")
        ledger_after_store2 = self.ledger.read_bytes()
        # Using the first store again MUST NOT truncate any valid record appended by store2.
        self.assertTrue(store1.sign_in("alice", _PW))
        self.assertEqual(self.ledger.read_bytes(), ledger_after_store2)
        self.assertTrue(store1.verify_ledger())
        with self.assertRaises(AuthError):
            store1.sign_in("root2", _PW)
        with closing(sqlite3.connect(self.audit.db_path)) as conn:
            row = conn.execute(
                "SELECT details_json FROM audit_events WHERE event_type = 'ledger_tail_cut' ORDER BY id DESC LIMIT 1"
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(json.loads(str(row[0]))["cut_at_byte"], expected_offset)

    def test_append_fsync_and_cut_failure_preserves_aborted_record(self) -> None:
        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",), must_change=False)
        before_actions = self.store.ledger_actions()
        calls = {"fsync": 0}

        def _fail_first_fsync(fd: int) -> None:
            calls["fsync"] += 1
            if calls["fsync"] <= 2:
                raise OSError("simulated fsync failure on append and cut")

        with (
            patch("autorag.engine.auth_store.os.fsync", side_effect=_fail_first_fsync),
            patch.object(self.store, "_cut_to", side_effect=lambda _size: False),
        ):
            with self.assertRaises(AuthError):
                self.store.disable_user("u1")
        # Disk works again: no complete record removed, ledger verifies, and the next admin change succeeds.
        after_bytes = self.ledger.read_bytes()
        self.assertTrue(self.store.verify_ledger())
        self.assertGreaterEqual(len(self.store.ledger_actions()), len(before_actions))
        self.assertEqual(self.ledger.read_bytes(), after_bytes)
        self.store.disable_user("root2")
        self.assertTrue(self.store.verify_ledger())
        self.assertNotIn("ledger_tail_cut", self.audit_kinds())
        with self.assertRaises(AuthError):
            self.store.sign_in("root2", _PW)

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


class _AutoRollbackConn:
    """Connection proxy simulating SQLite auto-rollback on COMMIT (in_transaction becomes False before abort runs)."""

    def __init__(self, conn: sqlite3.Connection, state: dict[str, Any]) -> None:
        self._conn = conn
        self._state = state

    def execute(self, sql: str, *args: Any) -> Any:
        norm = sql.strip().upper()
        if norm == "BEGIN IMMEDIATE":
            self._state["begin_count"] = self._state.get("begin_count", 0) + 1
        if norm == "COMMIT" and self._state["rollback_once"]:
            self._state["rollback_once"] = False
            self._conn.execute("ROLLBACK")
            raise sqlite3.OperationalError("simulated auto-rollback on commit")
        return self._conn.execute(sql, *args)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


class _AutoRollbackStore(AuthStore):
    state: dict[str, Any] = {"rollback_once": False}

    def _connect(self) -> sqlite3.Connection:
        return _AutoRollbackConn(super()._connect(), self.state)  # type: ignore[return-value]


class TestRedoAbort(_Rec):
    """Row 6: abort entry re-takes BEGIN IMMEDIATE after auto-rollback; failed abort blocks writes and never redoes."""

    def test_commit_autorollback_abort_written_under_write_lock_with_concurrent_writer(self) -> None:
        import threading

        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",), must_change=False)
        self.store.create_user("u2", _PW, roles=("user",), must_change=False)
        _AutoRollbackStore.state = {"rollback_once": False, "begin_count": 0}
        rolling = self.reopen(cls=_AutoRollbackStore)
        _AutoRollbackStore.state = {"rollback_once": True, "begin_count": 0}
        rolling._commit_wait_sec = 0.2
        rolling._commit_interval_sec = 0.05
        other = self.reopen()
        seen_in_tx: list[int] = []
        real_append = AuthStore._append_ledger

        def _spy_append(store_self: AuthStore, kind: str, *args: Any, **kwargs: Any) -> dict[str, Any]:
            if kind == "aborted":
                # Must have re-taken BEGIN IMMEDIATE after auto-rollback before appending the abort record.
                seen_in_tx.append(int(_AutoRollbackStore.state.get("begin_count", 0)))
            return real_append(store_self, kind, *args, **kwargs)

        errors: list[BaseException] = []

        def _concurrent() -> None:
            try:
                other.disable_user("u2")
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        with patch.object(AuthStore, "_append_ledger", _spy_append):
            th = threading.Thread(target=_concurrent)
            with self.assertRaises(AuthError) as ctx:
                rolling.disable_user("u1")
            th.start()
            th.join(30)
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-13")
        self.assertEqual(errors, [])
        self.assertGreaterEqual(seen_in_tx[0], 2)  # initial BEGIN IMMEDIATE + re-acquired BEGIN IMMEDIATE for abort
        self.assertTrue(self.reopen().verify_ledger())
        self.assertTrue(self.reopen().sign_in("alice", _PW))
        self.assertTrue(self.reopen().sign_in("u1", _PW))  # aborted change was never applied

    def test_abort_write_failure_refuses_all_writes_never_redoes_after_sec_13(self) -> None:
        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",), must_change=False)
        _FlakyStore.commit_state = {"fails": 0, "attempts": 0}
        flaky = self.reopen(cls=_FlakyStore)
        _FlakyStore.commit_state = {"fails": None, "attempts": 0}
        flaky._commit_wait_sec = 0.1
        flaky._commit_interval_sec = 0.05
        real_append = flaky._append_ledger

        def _fail_abort(kind: str, *args: Any, **kwargs: Any) -> dict[str, Any]:
            if kind == "aborted":
                raise OSError("simulated disk full on abort")
            return real_append(kind, *args, **kwargs)

        with patch.object(flaky, "_append_ledger", side_effect=_fail_abort):
            with self.assertRaises(AuthError) as ctx:
                flaky.disable_user("u1")
            self.assertEqual(ctx.exception.message_id, "MSG-SEC-13")
            # While the abort cannot be written, every write refuses with MSG-SEC-13 and never redoes the intent.
            with self.assertRaises(AuthError) as ctx2:
                flaky.disable_user("root2")
            self.assertEqual(ctx2.exception.message_id, "MSG-SEC-13")
        # Once the disk is writable again, the pending abort is closed BEFORE any new write and u1 is NOT disabled.
        _FlakyStore.commit_state = {"fails": 0, "attempts": 0}
        flaky.disable_user("root2")
        self.assertTrue(flaky.verify_ledger())
        self.assertTrue(self.reopen().sign_in("u1", _PW))
        self.assertIn(("aborted", "disable"), flaky.ledger_actions())

    def test_failed_abort_entry_is_signed_and_chained(self) -> None:
        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",), must_change=False)
        _FlakyStore.commit_state = {"fails": 0, "attempts": 0}
        flaky = self.reopen(cls=_FlakyStore)
        _FlakyStore.commit_state = {"fails": None, "attempts": 0}
        flaky._commit_wait_sec = 0.1
        flaky._commit_interval_sec = 0.05
        with self.assertRaises(AuthError) as ctx:
            flaky.disable_user("u1")
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-13")
        recs = [json.loads(line) for line in self.ledger.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(recs), 2)
        intent, aborted = recs[0], recs[1]
        self.assertEqual(intent["kind"], "intent")
        self.assertEqual(aborted["kind"], "aborted")
        self.assertEqual(aborted["prev_sha256"], intent["sha256"])
        self.assertEqual(aborted["closes"], intent["sha256"])
        self.assertTrue(flaky.verify_ledger())


class TestLedgerKey(_Rec):
    """Row 1: per-key-id ledger keys in the vault, independent of the session key, with signed key_handover."""

    def _vault_store(self, vault: InMemoryVault, codec: SessionTokenCodec | None = None) -> AuthStore:
        return AuthStore(
            self.store.db_path, self.cfg, config_service=self.svc, codec=codec or self.codec,
            audit_store=self.audit, ledger_path=self.root / "vault_ledger.jsonl", ledger_vault=vault, clock=self.clock,
        )

    def test_session_key_rotation_keeps_ledger_valid(self) -> None:
        vault = InMemoryVault()
        store = self._vault_store(vault)
        store.create_user("alice", _PW, roles=("admin",), must_change=False)
        store.create_user("root2", _PW, roles=("admin",), must_change=False)
        store.create_user("u1", _PW, roles=("user",), must_change=False)
        store.disable_user("u1")
        self.assertTrue(store.verify_ledger())
        rotated_codec = SessionTokenCodec(b"s" * 32, self.cfg, config_service=self.svc, clock=self.clock)
        reopened = self._vault_store(vault, codec=rotated_codec)
        self.assertTrue(reopened.verify_ledger())
        self.assertTrue(reopened.sign_in("alice", _PW))

    def test_pending_redo_seal_survives_session_key_rotation(self) -> None:
        vault = InMemoryVault()
        store = self._vault_store(vault)
        store.create_user("alice", _PW, roles=("admin",), must_change=False)
        store.create_user("u1", _PW, roles=("user",), must_change=False)
        snap = self.snapshot("pre_reset_vault.sqlite")
        store.reset_password("u1", _PW2)
        self.restore(snap)
        rotated_codec = SessionTokenCodec(b"r" * 32, self.cfg, config_service=self.svc, clock=self.clock)
        reopened = self._vault_store(vault, codec=rotated_codec)
        self.assertTrue(reopened.sign_in("u1", _PW2))

    def test_planned_key_change_writes_signed_handover_entry(self) -> None:
        vault = InMemoryVault()
        store = self._vault_store(vault)
        store.create_user("alice", _PW, roles=("admin",), must_change=False)
        store.create_user("root2", _PW, roles=("admin",), must_change=False)
        store.create_user("u1", _PW, roles=("user",), must_change=False)
        store.disable_user("u1")
        old_id = store.active_ledger_key_id()
        new_id = store.rotate_ledger_key()
        self.assertNotEqual(old_id, new_id)
        self.assertTrue(store.verify_ledger())
        ledger_file = self.root / "vault_ledger.jsonl"
        recs = [json.loads(line) for line in ledger_file.read_text(encoding="utf-8").splitlines() if line.strip()]
        handover = recs[-1]
        self.assertEqual(handover["kind"], "key_handover")
        self.assertEqual(handover["arg"], {"old_key_id": old_id, "new_key_id": new_id})
        self.assertEqual(handover["before_epoch"], handover["acl_epoch"])
        self.assertEqual(handover["before_gen_seq"], handover["gen_seq"])
        header = json.loads(store.ledger_header_path.read_text(encoding="utf-8"))
        self.assertEqual(header["initial_key_id"], old_id)
        # Subsequent entries signed under new key also verify cleanly from initial_key_id
        store.disable_user("root2")
        self.assertTrue(self._vault_store(vault).verify_ledger())

    def test_key_change_without_handover_refuses_msg_sec_12(self) -> None:
        vault = InMemoryVault()
        store = self._vault_store(vault)
        store.create_user("alice", _PW, roles=("admin",), must_change=False)
        store.create_user("root2", _PW, roles=("admin",), must_change=False)
        store.create_user("u1", _PW, roles=("user",), must_change=False)
        store.disable_user("u1")
        rogue_id = "f" * 32
        vault.set(f"ledger_key:{rogue_id}", "ab" * 32)
        vault.set("ledger_key_id", rogue_id)
        with self.assertRaises(AuthError) as ctx:
            self._vault_store(vault).sign_in("alice", _PW)
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-12")

    def test_handover_crash_before_pointer_update_auto_promotes_on_reconcile(self) -> None:
        vault = InMemoryVault()
        store = self._vault_store(vault)
        store.create_user("alice", _PW, roles=("admin",), must_change=False)
        old_id = store.active_ledger_key_id()

        def _crash(point: str) -> None:
            if point == "after_handover_fsync":
                raise RuntimeError("simulated power loss before vault pointer update")

        store._fault_hook = _crash
        with self.assertRaises(RuntimeError):
            store.rotate_ledger_key()
        self.assertEqual(store.active_ledger_key_id(), old_id)
        reopened = self._vault_store(vault)
        self.assertTrue(reopened.sign_in("alice", _PW))
        self.assertNotEqual(reopened.active_ledger_key_id(), old_id)
        self.assertTrue(reopened.verify_ledger())


if __name__ == "__main__":
    unittest.main()
