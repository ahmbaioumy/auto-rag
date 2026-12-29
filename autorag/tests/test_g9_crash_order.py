"""G9 fix round 2, N1: real process kills at every point between the ledger write and the end of the COMMIT.

A child process runs one account action and parks at a named point; the parent kills it (TerminateProcess) and reopens the
store. Nobody may be locked out; the action is either finished (redo, audited) or never happened (torn line cut off).
"""

from __future__ import annotations

import sqlite3
import subprocess
import sys
import time
import unittest
from contextlib import closing
from pathlib import Path

from autorag.engine.audit import AuditStore
from autorag.engine.auth_session import AuthError, SessionTokenCodec
from autorag.engine.auth_store import AuthStore
from autorag.tests.test_g9_auth_store import _KEY, _PW, _PW2, _Base

_REPO = Path(__file__).resolve().parents[2]
_WAIT_SEC = 180.0

_CHILD = r'''
import hashlib, sys, time
from pathlib import Path
from unittest.mock import patch

root, point, op = Path(sys.argv[1]), sys.argv[2], sys.argv[3]


def fast(password, salt, iterations, svc):
    return hashlib.sha256(salt + password.encode("utf-8") + str(iterations).encode("ascii")).digest()


patch("autorag.engine.auth_session._derive", fast).start()
from autorag.engine.audit import AuditStore
from autorag.engine.auth_session import SessionTokenCodec
from autorag.engine.auth_store import AuthStore
from autorag.engine.config import ConfigService

svc = ConfigService()
cfg = svc.load()
codec = SessionTokenCodec(b"k" * 32, cfg, config_service=svc, clock=lambda: 2000000.0)
store = AuthStore(root / "auth_acl.sqlite", cfg, config_service=svc, codec=codec,
                  audit_store=AuditStore(root / "audit.sqlite"), ledger_path=root / "revocation_ledger.jsonl",
                  clock=lambda: 2000000.0)


def hook(name):
    if name == point:
        (root / "reached").write_text(name)
        time.sleep(600)


store._fault_hook = hook
if op == "disable":
    store.disable_user("u1")
elif op == "delete":
    store.delete_user("u1")
elif op == "role":
    store.remove_role("u1", "user")
elif op == "reset":
    store.reset_password("u1", "another long passphrase")
elif op == "change":
    store.change_password("u1", "correct horse battery", "another long passphrase")
elif op == "create":
    store.create_user("u2", "correct horse battery", roles=("user",), must_change=False)
'''

_LEDGER_POINTS = ("mid_ledger_write", "after_ledger_fsync", "before_commit", "after_commit")
_REVOKING_OPS = ("disable", "delete", "role", "reset", "change")
_ACTION_OF = {"disable": "disable", "delete": "delete", "role": "role_revoke", "reset": "password_reset", "change": "password_reset"}


class TestCrashOrder(_Base):
    def _open(self, root: Path) -> AuthStore:
        return AuthStore(
            root / "auth_acl.sqlite", self.cfg, config_service=self.svc,
            codec=SessionTokenCodec(_KEY, self.cfg, config_service=self.svc, clock=self.clock),
            audit_store=AuditStore(root / "audit.sqlite"), ledger_path=root / "revocation_ledger.jsonl", clock=self.clock,
        )

    def _kill_at(self, root: Path, op: str, point: str) -> None:
        proc = subprocess.Popen(
            [sys.executable, "-B", "-c", _CHILD, str(root), point, op], cwd=str(_REPO),
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )
        reached = root / "reached"
        give_up = time.monotonic() + _WAIT_SEC
        try:
            while not reached.exists():
                if proc.poll() is not None:
                    err = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
                    self.fail(f"child ended before {point}: {err[-800:]}")
                if time.monotonic() > give_up:
                    self.fail(f"child never reached {point}")
                time.sleep(0.05)
        finally:
            proc.kill()
            proc.wait(timeout=60)
            if proc.stderr:
                proc.stderr.close()
        reached.unlink()

    def _kinds(self, root: Path) -> list[str]:
        with closing(sqlite3.connect(root / "audit.sqlite")) as conn:
            return [r[0] for r in conn.execute("SELECT event_type FROM audit_events ORDER BY id")]

    def _world(self, name: str) -> tuple[Path, str]:
        root = self.root / name
        root.mkdir()
        store = self._open(root)
        store.create_user("alice", _PW, roles=("admin",), must_change=False)
        store.create_user("root2", _PW, roles=("admin",), must_change=False)
        store.create_user("u1", _PW, roles=("user",), must_change=False)
        return root, store.sign_in("u1", _PW)

    def _role_count(self, root: Path) -> int:
        with closing(sqlite3.connect(root / "auth_acl.sqlite")) as conn:
            return int(conn.execute("SELECT COUNT(*) FROM user_roles WHERE principal_id = 'u1'").fetchone()[0])

    def _assert_world(self, root: Path, op: str, point: str, old_token: str) -> None:
        applied = point != "mid_ledger_write"  # a torn line means the action never reached the database
        again = self._open(root)
        # nobody is locked out, whatever happened
        self.assertTrue(again.sign_in("alice", _PW))
        self.assertTrue(again.sign_in("root2", _PW))
        self.assertTrue(again.verify_ledger())
        redone = point in ("after_ledger_fsync", "before_commit")
        kinds = self._kinds(root)
        self.assertEqual(kinds.count("ledger_redo"), 1 if redone else 0)
        self.assertEqual(kinds.count("ledger_tail_cut"), 1 if point == "mid_ledger_write" else 0)
        self.assertEqual(again.ledger_actions(), [("intent", _ACTION_OF[op])] if applied else [])  # never rolled back, never doubled
        if op == "disable":
            self._signs_in(again, "u1", _PW, not applied)
        elif op == "delete":
            self.assertEqual(again.user_count(), 3 if not applied else 2)
        elif op == "role":
            self.assertEqual(self._role_count(root), 1 if not applied else 0)
        elif op in ("reset", "change"):
            self._signs_in(again, "u1", _PW2, applied)
            self._signs_in(again, "u1", _PW, not applied)
            if op == "change":
                self.assertFalse(again.must_change_password("u1"))
        if applied:
            with self.assertRaises(AuthError):
                again.validate(old_token)  # sessions of the changed account ended
        else:
            self.assertEqual(again.validate(old_token).principal_id, "u1")
        # a second restart finds nothing left to do
        third = self._open(root)
        self.assertTrue(third.sign_in("alice", _PW))
        self.assertEqual(self._kinds(root).count("ledger_redo"), 1 if redone else 0)

    def _signs_in(self, store: AuthStore, name: str, password: str, expected: bool) -> None:
        if expected:
            self.assertTrue(store.sign_in(name, password))
        else:
            with self.assertRaises(AuthError):
                store.sign_in(name, password)

    def test_kill_at_every_point_for_revoking_actions(self) -> None:
        for op in _REVOKING_OPS:
            for point in _LEDGER_POINTS:
                with self.subTest(op=op, point=point):
                    root, token = self._world(f"{op}_{point}")
                    self._kill_at(root, op, point)
                    self._assert_world(root, op, point, token)

    def test_kill_during_account_creation_leaves_everyone_signed_in(self) -> None:
        for point, exists in (("before_commit", False), ("after_commit", True)):
            with self.subTest(point=point):
                root, _token = self._world(f"create_{point}")
                self._kill_at(root, "create", point)
                again = self._open(root)
                self.assertTrue(again.sign_in("alice", _PW))
                self.assertTrue(again.sign_in("u1", _PW))
                self._signs_in(again, "u2", _PW, exists)
                self.assertEqual(again.ledger_actions(), [])
                self.assertNotIn("ledger_redo", self._kinds(root))

    def test_after_a_redo_the_old_password_stays_dead_and_the_new_one_works_from_the_sealed_hash(self) -> None:
        root, _token = self._world("sealed")
        self._kill_at(root, "reset", "before_commit")
        again = self._open(root)
        self._signs_in(again, "u1", _PW, False)
        self._signs_in(again, "u1", _PW2, True)


if __name__ == "__main__":
    unittest.main()
