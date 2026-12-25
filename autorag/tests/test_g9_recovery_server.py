"""Red first for the separately launched administrator recovery server."""

from __future__ import annotations

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from http import HTTPStatus
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from autorag.engine.audit import AuditStore
from autorag.engine.auth_recovery import RecoveryCodeStore
from autorag.engine.auth_session import AuthError, SessionTokenCodec, generate_signing_key
from autorag.engine.auth_recovery import OwnerRecoveryManager
from autorag.engine.auth_store import AuthStore, BootstrapManager, InMemoryVault
from autorag.engine.config import ConfigService
from autorag.ui.recovery_server import create_recovery_app


def _sample_phrase(*parts: str) -> str:
    return " ".join(parts)


class RecoveryServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.svc = ConfigService()
        self.cfg = self.svc.load()
        self.host = "{}:{}".format(self.cfg.get("network.engine_host"), self.cfg.get("network.engine_port"))
        self.origin = "http://" + self.host
        self.codec = SessionTokenCodec(generate_signing_key(self.svc), self.cfg, config_service=self.svc)
        self.auth = AuthStore(self.root / "auth.sqlite", self.cfg, config_service=self.svc, codec=self.codec,
                              audit_store=AuditStore(self.root / "audit.sqlite"), ledger_path=self.root / "ledger.jsonl")
        self.auth.create_user("owner", _sample_phrase("A", "secure", "test", "password", "42"), roles=(self.auth.admin_role_names()[0],), must_change=False)
        self.code_store = RecoveryCodeStore(self.root, config_service=self.svc)
        self.code = self.code_store.create_initial()
        self.launch = BootstrapManager(self.auth, self.root / "launch.token", self.cfg, config_service=self.svc)
        self.launch_token = self.launch.issue_recovery_start_token()
        self.owner = OwnerRecoveryManager(self.auth, InMemoryVault(), self.code_store, config_service=self.svc,
                                          sid_provider=lambda: "test-owner", folder_owner_provider=lambda _path: "test-owner")
        app = create_recovery_app(self.svc, self.auth, self.code_store, self.launch, self.launch_token, self.owner)
        self.client = TestClient(app, base_url=self.origin, follow_redirects=False,
                                 client=(str(self.cfg.get("network.engine_host")), int(self.cfg.get("network.engine_port"))))

    def test_server_exposes_only_recovery_page_and_requires_start_token_once(self) -> None:
        page = self.client.get("/", headers={"Host": self.host})
        self.assertEqual(page.status_code, HTTPStatus.OK)
        self.assertIn("start_token", page.text)
        self.assertNotIn("administrator_name", page.text)
        self.assertEqual(self.client.get("/login", headers={"Host": self.host}).status_code, HTTPStatus.NOT_FOUND)
        csrf = self.client.cookies.get("csrf_token", "")
        headers = {"Host": self.host, "Origin": self.origin}
        response = self.client.post("/open", data={"start_token": self.launch_token, "csrf_token": csrf}, headers=headers)
        self.assertEqual(response.status_code, HTTPStatus.OK)
        self.assertIn("administrator_name", response.text)
        again = self.client.post("/open", data={"start_token": self.launch_token, "csrf_token": csrf}, headers=headers)
        self.assertEqual(again.status_code, HTTPStatus.FORBIDDEN)

    def test_other_windows_owner_is_refused_before_recovery_action(self) -> None:
        other_owner = OwnerRecoveryManager(self.auth, InMemoryVault(), self.code_store, config_service=self.svc,
                                           sid_provider=lambda: "other-owner", folder_owner_provider=lambda _path: "data-owner")
        with self.assertRaises(AuthError):
            other_owner.check_windows_owner()

    def test_recovery_changes_only_target_admin_and_rotates_code(self) -> None:
        self.auth.create_user("user1", "A secure user password 43", roles=("user",), must_change=False)
        old_session = self.auth.sign_in("owner", _sample_phrase("A", "secure", "test", "password", "42"))
        old_rights = self.auth.trusted_roles("user1")
        page = self.client.get("/", headers={"Host": self.host})
        csrf = self.client.cookies.get("csrf_token", "")
        headers = {"Host": self.host, "Origin": self.origin}
        self.client.post("/open", data={"start_token": self.launch_token, "csrf_token": csrf}, headers=headers)
        response = self.client.post("/recover", data={"administrator_name": "owner", "recovery_code": self.code,
                                      "password": _sample_phrase("A", "replacement", "password", "44"), "confirm": _sample_phrase("A", "replacement", "password", "44"),
                                      "csrf_token": self.client.cookies.get("csrf_token", "")},
                                    headers=headers)
        self.assertEqual(response.status_code, HTTPStatus.OK)
        self.assertNotIn(self.code, self.code_store.file_path.read_text(encoding="utf-8"))
        with self.assertRaises(AuthError):
            self.auth.validate(old_session)
        self.assertEqual(self.auth.trusted_roles("user1"), old_rights)
        with self.assertRaises(AuthError):
            self.code_store.verify(self.code)

    def test_two_requests_with_same_code_allow_one_password_reset(self) -> None:
        def recover(password: str) -> str:
            return self.owner.recover_account_password(self.code, "owner", password)

        with ThreadPoolExecutor() as pool:
            futures = [pool.submit(recover, _sample_phrase("A", "replacement", "password", "44")), pool.submit(recover, "Another replacement password 45")]
        succeeded = [future for future in futures if future.exception() is None]
        self.assertEqual(len(succeeded), 1)

    def test_crash_after_password_reset_keeps_audit_and_old_valid_code(self) -> None:
        def crash(point: str) -> None:
            if point == "after_account_password_reset":
                raise RuntimeError("simulated recovery crash")

        self.owner._fault_hook = crash
        with self.assertRaises(RuntimeError):
            self.owner.recover_account_password(self.code, "owner", _sample_phrase("A", "replacement", "password", "44"))
        self.assertTrue(self.auth.sign_in("owner", _sample_phrase("A", "replacement", "password", "44")))
        self.assertTrue(self.code_store.verify(self.code))
        self.assertTrue(self.auth.verify_ledger())

    def test_crash_at_each_recovery_boundary_preserves_a_valid_code(self) -> None:
        password = _sample_phrase("A", "secure", "test", "password", "42")
        points = ("after_account_code_verified", "after_account_password_reset",
                  "after_account_code_staged", "after_account_code_commit")
        for point in points:
            with self.subTest(point=point):
                code = self.code_store.create_initial()
                captured: list[str] = []
                stage = self.code_store.stage_rotated_code

                def capture(key_id: str):
                    result = stage(key_id)
                    captured.append(result[0])
                    return result

                def crash(current: str) -> None:
                    if current == point:
                        raise RuntimeError("simulated recovery crash")

                self.owner._fault_hook = crash
                with patch.object(self.code_store, "stage_rotated_code", side_effect=capture):
                    with self.assertRaises(RuntimeError):
                        self.owner.recover_account_password(code, "owner", _sample_phrase("Another", "recovery", "password", "45"))
                self.owner._fault_hook = None
                self.assertTrue(self.auth.verify_ledger())
                self.assertTrue(self.auth.sign_in("owner", password if point == points[0] else _sample_phrase("Another", "recovery", "password", "45")))
                if point == points[-1]:
                    self.assertTrue(self.code_store.verify(captured[0]))
                else:
                    self.assertTrue(self.code_store.verify(code))
                if point != points[0]:
                    password = _sample_phrase("Another", "recovery", "password", "45")

    def test_wrong_name_and_wrong_code_have_same_response(self) -> None:
        now = [1_700_000_000.0]
        self.code_store.clock = lambda: now[0]
        headers = {"Host": self.host, "Origin": self.origin}
        self.client.get("/", headers={"Host": self.host})
        csrf = self.client.cookies.get("csrf_token", "")
        self.client.post("/open", data={"start_token": self.launch_token, "csrf_token": csrf}, headers=headers)
        csrf = self.client.cookies.get("csrf_token", "")
        base = {"password": _sample_phrase("A", "replacement", "password", "44"), "confirm": _sample_phrase("A", "replacement", "password", "44"), "csrf_token": csrf}
        wrong_code = self.client.post("/recover", data={**base, "administrator_name": "owner", "recovery_code": "wrong"}, headers=headers)
        now[0] = float(self.code_store.read_metadata()["next_allowed_at"]) + 1
        wrong_name = self.client.post("/recover", data={**base, "administrator_name": "missing", "recovery_code": self.code}, headers=headers)
        self.assertEqual((wrong_code.status_code, wrong_code.text), (wrong_name.status_code, wrong_name.text))

if __name__ == "__main__":
    unittest.main()
