"""WO-APP6 point 4: the first-run page creates the first administrator. Untested when written (builder runs no tests).

RED FIRST (what failed before this step): the server had no route for the first-run page; app_main issued the one-time token
file but the browser only showed the sign-in page, so no first administrator could be created.

Real AuthStore without users, real BootstrapManager (owner-only token file), real web routes.
"""

from __future__ import annotations

import logging
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from autorag.engine.audit import AuditStore
from autorag.engine.auth_session import SessionTokenCodec, generate_signing_key
from autorag.engine.auth_store import AuthStore, BootstrapManager
from autorag.engine.config import ConfigService
from autorag.ui.server import create_app

_HOST = {"Host": "127.0.0.1:8000"}
_POST = {**_HOST, "Origin": "http://127.0.0.1:8000", "Content-Type": "application/x-www-form-urlencoded"}
_PASSWORD = "First admin password 1"


class _Answers:
    def ask(self, principal_id: str, conversation_id: str, question: str) -> dict[str, str]:
        return {"text": ""}


class _Records(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


class FirstRunTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        svc = ConfigService()
        cfg = svc.load()
        codec = SessionTokenCodec(generate_signing_key(svc), cfg, config_service=svc)
        self.auth = AuthStore(root / "auth_acl.sqlite", cfg, config_service=svc, codec=codec, audit_store=AuditStore(root / "audit.sqlite"),
                              ledger_path=root / "revocation_ledger.jsonl")
        self.bootstrap = BootstrapManager(self.auth, root / "first_admin.token", cfg, config_service=svc)
        self.token = self.bootstrap.issue()
        app = create_app(svc, self.auth, codec, _Answers(), bootstrap=self.bootstrap)
        app.state.bound_port = 8000
        self.client = TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False, client=("127.0.0.1", 50123))
        self.records = _Records()
        logging.getLogger().addHandler(self.records)
        self.addCleanup(logging.getLogger().removeHandler, self.records)

    def _submit(self, code: str, user: str = "owner", password: str = _PASSWORD, confirm: str | None = None):
        self.client.get("/first-run", headers=_HOST)
        form = {"setup_code": code, "username": user, "password": password, "confirm": password if confirm is None else confirm,
                "csrf_token": self.client.cookies.get("csrf", "")}
        return self.client.post("/first-run", data=form, headers=_POST)

    def test_sign_in_page_sends_to_first_run_while_no_user_exists(self) -> None:
        page = self.client.get("/login", headers=_HOST)
        self.assertEqual((page.status_code, page.headers.get("location")), (303, "/first-run"))
        form = self.client.get("/first-run", headers=_HOST)
        self.assertEqual(form.status_code, 200)
        self.assertIn('name="setup_code"', form.text)
        self.assertIn('name="csrf_token"', form.text)
        self.assertNotIn(self.token, form.text)  # the code itself is never on a page

    def test_wrong_code_is_refused_and_the_right_code_works_once(self) -> None:
        wrong = self._submit("not-the-code")
        self.assertEqual(wrong.status_code, 400)
        self.assertEqual(self.auth.user_count(), 0)
        right = self._submit(self.token)
        self.assertEqual((right.status_code, right.headers.get("location")), (303, "/login"))
        self.assertEqual(self.auth.user_count(), 1)
        self.assertFalse(self.bootstrap.token_path.exists())  # used once: the file is gone
        again = self.client.post("/first-run", data={"setup_code": self.token, "username": "second", "password": _PASSWORD,
                                                     "confirm": _PASSWORD, "csrf_token": "x"}, headers=_POST)
        self.assertEqual(again.status_code, 409)
        self.assertEqual(self.auth.user_count(), 1)
        closed = self.client.get("/first-run", headers=_HOST)
        self.assertEqual((closed.status_code, closed.headers.get("location")), (303, "/login"))
        self.assertTrue(all(self.token not in line for line in self.records.lines))  # never logged

    def test_csrf_and_confirmation_are_checked(self) -> None:
        self.client.get("/first-run", headers=_HOST)
        forged = self.client.post("/first-run", data={"setup_code": self.token, "username": "owner", "password": _PASSWORD,
                                                      "confirm": _PASSWORD, "csrf_token": "attacker"}, headers=_POST)
        self.assertEqual(forged.status_code, 403)
        mismatch = self._submit(self.token, confirm="something else 1")
        self.assertEqual(mismatch.status_code, 400)
        self.assertEqual(self.auth.user_count(), 0)

    def test_code_in_a_url_and_other_computers_are_refused(self) -> None:
        in_url = self.client.post("/first-run?setup_code=" + self.token, data={}, headers=_POST)
        self.assertEqual(in_url.status_code, 403)
        other = TestClient(self.client.app, base_url="http://127.0.0.1:8000", follow_redirects=False, client=("10.0.0.5", 50124))
        self.assertEqual(other.get("/first-run", headers=_HOST).status_code, 403)
        self.assertEqual(self.auth.user_count(), 0)


if __name__ == "__main__":
    unittest.main()
