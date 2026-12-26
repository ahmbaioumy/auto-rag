"""G9: the owner-only DACL on the bootstrap token never blocks the owner's own backup/upgrade/rename work.

Runs as the real standard user of the test process (no second Windows account exists on a standard-user PC, OWN-19: the
"other user is denied" proof stays the injected-SID test in test_g9_auth_store and a G10 check on a company PC).
"""

from __future__ import annotations

import shutil
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
import os

from autorag.engine.auth_session import AuthError
from autorag.engine.auth_store import AuthStore, BootstrapManager
from autorag.engine.win_owner import current_owner_sid, read_acl, restrict_to_owner
from autorag.tests.test_g9_auth_store import _PW, _Base


class TestWindowsLifecycle(_Base):
    def _mgr(self) -> BootstrapManager:
        return BootstrapManager(self.store, self.root / "bootstrap.token", self.cfg, config_service=self.svc, clock=self.clock)

    def test_owner_reads_copies_and_renames_the_protected_token(self) -> None:
        mgr = self._mgr()
        token = mgr.issue()
        path = self.root / "bootstrap.token"
        sid = current_owner_sid()
        self.assertEqual(read_acl(path)["sids"], [sid])
        self.assertEqual(mgr.reveal_to_launcher(), token)
        backup = self.root / "token.copy"
        shutil.copy2(path, backup)  # a backup tool running as the same user
        self.assertIn(token, backup.read_text(encoding="utf-8"))
        renamed = self.root / "bootstrap.renamed"
        path.rename(renamed)
        self.assertEqual(read_acl(renamed)["sids"], [sid])  # a rename keeps the owner entry and the owner's access
        renamed.rename(path)
        mgr.create_first_admin(token, "alice", _PW)
        self.assertFalse(path.exists())

    def test_owner_can_back_up_and_reopen_database_and_ledger(self) -> None:
        self.two_admins()
        self.store.create_user("u1", _PW, roles=("user",), must_change=False)
        self.store.disable_user("u1")
        dest = self.root / "backup"
        dest.mkdir()
        with closing(sqlite3.connect(self.store.db_path)) as src, closing(sqlite3.connect(dest / "auth_acl.sqlite")) as dst:
            src.backup(dst)
        shutil.copy2(self.store.ledger_path, dest / "revocation_ledger.jsonl")
        reopened = AuthStore(
            dest / "auth_acl.sqlite", self.cfg, config_service=self.svc, codec=self.codec, audit_store=self.audit,
            ledger_path=dest / "revocation_ledger.jsonl", clock=self.clock,
        )
        self.assertTrue(reopened.sign_in("alice", _PW))
        with self.assertRaises(AuthError):
            reopened.sign_in("u1", _PW)
        self.assertTrue(reopened.verify_ledger())

    def test_a_store_of_another_version_is_refused_untouched_on_upgrade(self) -> None:
        self.two_admins()
        before = self.store.db_path.read_bytes()
        with closing(sqlite3.connect(self.store.db_path)) as conn:
            conn.execute("UPDATE meta SET value = value + 1 WHERE key = 'store_version'")
            conn.commit()
        changed = self.store.db_path.read_bytes()
        self.assertNotEqual(before, changed)
        with self.assertRaises(AuthError) as ctx:
            AuthStore(self.store.db_path, self.cfg, config_service=self.svc, codec=self.codec, audit_store=self.audit,
                      ledger_path=self.store.ledger_path, clock=self.clock)
        self.assertEqual(ctx.exception.message_id, "MSG-SEC-11")
        self.assertEqual(self.store.db_path.read_bytes(), changed)  # no migration attempt, nothing rewritten

    def test_sid_changes_are_visible_to_the_launcher_as_a_clean_refusal(self) -> None:
        mgr = BootstrapManager(
            self.store, self.root / "bootstrap.token", self.cfg, config_service=self.svc, clock=self.clock,
            sid_provider=lambda: "S-1-5-21-1-2-3-1001",
        )
        mgr.issue()
        other = BootstrapManager(
            self.store, self.root / "bootstrap.token", self.cfg, config_service=self.svc, clock=self.clock,
            sid_provider=lambda: "S-1-5-21-1-2-3-1002",
        )
        with self.assertRaises(AuthError) as ctx:
            other.reveal_to_launcher()
        self.assertEqual(ctx.exception.message_id, "MSG-ACC-01")


class TestDataFolderAcl(_Base):
    @unittest.skipUnless(os.name == "nt", "Windows DACL inspection requires Windows")
    def test_only_expected_accounts_with_expected_type_and_rights(self) -> None:
        from autorag.engine.win_owner import read_acl

        data_dir = self.root / "data"
        data_dir.mkdir()
        secret_file = data_dir / "secret.bin"
        secret_file.write_bytes(b"test secret")
        restrict_to_owner(data_dir, self.svc)
        restrict_to_owner(secret_file, self.svc)
        owner_sid = current_owner_sid(self.svc)
        win_cfg = self.svc.engine_setting("g9_security", "win32")
        expected = [{
            "sid": owner_sid,
            "ace_type": int(win_cfg["access_allowed_ace_type"]),
            "access_mask": int(win_cfg["file_all_access"]),
        }]
        for path in (data_dir, secret_file):
            acl = read_acl(path, self.svc)
            self.assertEqual(acl["aces"], expected)
            self.assertEqual(acl["entries"], 1)
            self.assertTrue(acl["protected"])


if __name__ == "__main__":
    unittest.main()
