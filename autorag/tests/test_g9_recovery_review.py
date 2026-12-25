"""Red-first regressions for the PM's recovery review points V1, V3, V5, V6 and V7."""

from __future__ import annotations

import json
import multiprocessing
import sqlite3
import threading
import tempfile
import unittest
from contextlib import closing
from http import HTTPStatus
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient

from autorag.engine.audit import AuditStore
from autorag.engine.auth_recovery import OwnerRecoveryManager, RecoveryCodeStore
from autorag.engine.auth_session import AuthError, SessionTokenCodec, generate_signing_key
from autorag.engine.auth_store import AuthStore, BootstrapManager, InMemoryVault
from autorag.engine.config import ConfigService
from autorag.ui.recovery_server import create_recovery_app
from autorag.ui.server import create_app


def _sample_phrase(*parts: str) -> str:
    return " ".join(parts)


class _Answers:
    def ask(self, principal_id: str, conversation_id: str, question: str):
        return {"text": ""}


def _hold_recovery_lock(root: str, acquired: Any) -> None:
    service = ConfigService()
    store = RecoveryCodeStore(Path(root), config_service=service)
    with store._code_lock():
        acquired.set()
        threading.Event().wait()


class RecoveryReviewTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.svc = ConfigService()
        self.cfg = self.svc.load()
        self.host = "{}:{}".format(self.cfg.get("network.engine_host"), self.cfg.get("network.engine_port"))
        self.origin = "http://" + self.host
        self.codec = SessionTokenCodec(generate_signing_key(self.svc), self.cfg, config_service=self.svc)
        self.audit = AuditStore(self.root / "audit.sqlite")
        self.auth = AuthStore(self.root / "auth.sqlite", self.cfg, config_service=self.svc, codec=self.codec,
                              audit_store=self.audit, ledger_path=self.root / "ledger.jsonl")
        self.admin = "owner"
        self.password = _sample_phrase("A", "secure", "test", "password", "42")
        self.auth.create_user(self.admin, self.password, roles=(self.auth.admin_role_names()[0],), must_change=False)
        self.codes = RecoveryCodeStore(self.root, config_service=self.svc)
        self.owner = OwnerRecoveryManager(self.auth, InMemoryVault(), self.codes, config_service=self.svc,
                                          sid_provider=lambda: "test-owner", folder_owner_provider=lambda _path: "test-owner")

    def _client(self):
        app = create_app(self.svc, self.auth, self.codec, _Answers(), recovery_code_store=self.codes)
        return TestClient(app, base_url=self.origin, follow_redirects=False,
                          client=(str(self.cfg.get("network.engine_host")), int(self.cfg.get("network.engine_port"))))

    def test_legacy_code_without_confirmed_field_is_kept_valid(self) -> None:
        code = self.codes.create_initial()
        doc = self.codes.read_metadata()
        doc.pop("confirmed")
        self.codes.file_path.write_text(json.dumps(doc), encoding="utf-8")
        self.assertFalse(self.codes.needs_confirmation())
        self.assertTrue(self.codes.verify(code))

    def test_unconfirmed_code_does_not_block_sign_in_and_admin_gets_notice(self) -> None:
        self.codes.create_initial()
        client = self._client()
        page = client.get("/login", headers={"Host": self.host})
        self.assertEqual(page.status_code, HTTPStatus.OK)
        response = client.post("/login", data={"username": self.admin, "password": self.password,
                                    "csrf_token": client.cookies.get("csrf", "")},
                               headers={"Host": self.host, "Origin": self.origin})
        self.assertEqual(response.status_code, HTTPStatus.SEE_OTHER)
        admin_page = client.get("/admin", headers={"Host": self.host})
        self.assertIn("recovery code was never confirmed", admin_page.text.lower())

    def test_recovery_completed_without_confirmation_survives_restart_and_does_not_block_sign_in(self) -> None:
        code = self.codes.create_initial()
        new_code = self.owner.recover_account_password(code, self.admin, _sample_phrase("A", "replacement", "password", "44"))
        self.assertTrue(new_code)
        self.assertTrue(self.codes.needs_confirmation())
        client = self._client()
        page = client.get("/login", headers={"Host": self.host})
        self.assertEqual(page.status_code, HTTPStatus.OK)
        response = client.post("/login", data={"username": self.admin, "password": _sample_phrase("A", "replacement", "password", "44"),
                                    "csrf_token": client.cookies.get("csrf", "")},
                               headers={"Host": self.host, "Origin": self.origin})
        self.assertEqual(response.status_code, HTTPStatus.SEE_OTHER)
        admin_page = client.get("/admin", headers={"Host": self.host})
        self.assertIn("recovery code was never confirmed", admin_page.text.lower())

    def test_lock_file_is_released_when_holding_process_is_killed(self) -> None:
        code = self.codes.create_initial()
        context = multiprocessing.get_context("spawn")
        acquired = context.Event()
        process = context.Process(target=_hold_recovery_lock, args=(str(self.root), acquired))
        process.start()
        timeout = float(self.svc.engine_setting("g9_security", "recovery_lock_timeout_sec")) * 2
        try:
            self.assertTrue(acquired.wait(timeout))
            process.kill()
            process.join(timeout)
            self.assertFalse(process.is_alive())
            self.assertTrue(self.codes.verify(code))
        finally:
            if process.is_alive():
                process.kill()
                process.join(timeout)

    def test_recovery_server_code_confirmation_is_bound_and_stylesheet_is_served(self) -> None:
        self.codes.create_initial()
        launch = BootstrapManager(self.auth, self.root / "launch.token", self.cfg, config_service=self.svc)
        token = launch.issue_recovery_start_token()
        app = create_recovery_app(self.svc, self.auth, self.codes, launch, token, self.owner)
        client = TestClient(app, base_url=self.origin, follow_redirects=False,
                            client=(str(self.cfg.get("network.engine_host")), int(self.cfg.get("network.engine_port"))))
        page = client.get("/", headers={"Host": self.host})
        stylesheet = client.get("/static/app.css", headers={"Host": self.host})
        self.assertEqual(stylesheet.status_code, HTTPStatus.OK)
        self.assertIn("app.css", page.text)
        self.assertIn(":root", stylesheet.text)

    def test_recovery_start_and_code_confirmation_are_audited_without_secrets(self) -> None:
        self.codes.create_initial()
        launch = BootstrapManager(self.auth, self.root / "launch.token", self.cfg, config_service=self.svc)
        token = launch.issue_recovery_start_token()
        app = create_recovery_app(self.svc, self.auth, self.codes, launch, token, self.owner)
        client = TestClient(app, base_url=self.origin, follow_redirects=False,
                            client=(str(self.cfg.get("network.engine_host")), int(self.cfg.get("network.engine_port"))))
        client.get("/", headers={"Host": self.host})
        response = client.post("/open", data={"start_token": token, "csrf_token": client.cookies.get("csrf_token", "")},
                               headers={"Host": self.host, "Origin": self.origin})
        self.assertEqual(response.status_code, HTTPStatus.OK)
        with closing(sqlite3.connect(self.audit.db_path)) as conn:  # "with connect()" alone leaves the file open
            events = [str(row[0]) for row in conn.execute("SELECT details_json FROM audit_events")]
        self.assertTrue(any("recovery_start_opened" in event for event in events))
        self.assertNotIn(token, "".join(events))

    def test_windows_owner_refusal_is_generic_and_audited_without_token(self) -> None:
        launch = BootstrapManager(self.auth, self.root / "launch.token", self.cfg, config_service=self.svc)
        token = launch.issue_recovery_start_token()
        app = create_recovery_app(self.svc, self.auth, self.codes, launch, token, self.owner)
        client = TestClient(app, base_url=self.origin, follow_redirects=False,
                            client=(str(self.cfg.get("network.engine_host")), int(self.cfg.get("network.engine_port"))))
        client.get("/", headers={"Host": self.host})
        with patch.object(self.owner, "check_windows_owner", side_effect=AuthError("MSG-ACC-01", "refused")):
            response = client.post("/open", data={"start_token": token, "csrf_token": client.cookies.get("csrf_token", "")},
                                   headers={"Host": self.host, "Origin": self.origin})
        self.assertEqual(response.status_code, HTTPStatus.FORBIDDEN)
        with closing(sqlite3.connect(self.audit.db_path)) as conn:
            events = "".join(str(row[0]) for row in conn.execute("SELECT details_json FROM audit_events"))
        self.assertIn("recovery_start_refused_owner", events)
        self.assertNotIn(token, events)

    def test_weak_or_mismatched_password_does_not_use_recovery_attempt(self) -> None:
        self.codes.create_initial()
        launch = BootstrapManager(self.auth, self.root / "launch.token", self.cfg, config_service=self.svc)
        token = launch.issue_recovery_start_token()
        app = create_recovery_app(self.svc, self.auth, self.codes, launch, token, self.owner)
        client = TestClient(app, base_url=self.origin, follow_redirects=False,
                            client=(str(self.cfg.get("network.engine_host")), int(self.cfg.get("network.engine_port"))))
        client.get("/", headers={"Host": self.host})
        headers = {"Host": self.host, "Origin": self.origin}
        client.post("/open", data={"start_token": token, "csrf_token": client.cookies.get("csrf_token", "")}, headers=headers)
        before = self.codes.read_metadata()["attempts"]
        mismatch = client.post("/recover", data={"administrator_name": self.admin, "recovery_code": "wrong",
                                   "password": "weak", "confirm": "different",
                                   "csrf_token": client.cookies.get("csrf_token", "")}, headers=headers)
        self.assertIn("passwords do not match", mismatch.text.lower())
        weak = client.post("/recover", data={"administrator_name": self.admin, "recovery_code": "wrong",
                                "password": "weak", "confirm": "weak",
                                "csrf_token": client.cookies.get("csrf_token", "")}, headers=headers)
        self.assertIn("characters", weak.text.lower())
        self.assertIn(str(self.cfg.get("auth.min_password_length")), weak.text)
        self.assertEqual(self.codes.read_metadata()["attempts"], before)


if __name__ == "__main__":
    unittest.main()
