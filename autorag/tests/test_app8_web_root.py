"""WO-APP8 A2: "/" leads to first-run, sign-in or chat, whichever fits; an unknown address gets a friendly page. Untested when
written (builder runs no tests). RED FIRST: "/" and every unknown address answered with the framework's bare 404 text.
Real AuthStore, real BootstrapManager, real web routes."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from autorag.engine.audit import AuditStore
from autorag.engine.auth_session import SessionTokenCodec, generate_signing_key
from autorag.engine.auth_store import AuthStore, BootstrapManager
from autorag.engine.config import ConfigService
from autorag.ui.server import _text, create_app

_HOST = {"Host": "127.0.0.1:8000"}
_POST = {**_HOST, "Origin": "http://127.0.0.1:8000", "Content-Type": "application/x-www-form-urlencoded"}
_PASSWORD = "Root page password 12"


class _Answers:
    def ask(self, principal_id: str, conversation_id: str, question: str) -> dict[str, str]:
        return {"text": ""}


def real_app(case: unittest.TestCase, *, users: bool) -> tuple[TestClient, AuthStore, ConfigService]:
    tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    case.addCleanup(tmp.cleanup)
    root = Path(tmp.name)
    svc = ConfigService()
    cfg = svc.load()
    codec = SessionTokenCodec(generate_signing_key(svc), cfg, config_service=svc)
    auth = AuthStore(root / "auth_acl.sqlite", cfg, config_service=svc, codec=codec, audit_store=AuditStore(root / "audit.sqlite"),
                     ledger_path=root / "revocation_ledger.jsonl")
    bootstrap = BootstrapManager(auth, root / "first_admin.token", cfg, config_service=svc)
    if users:
        auth.ensure_role("analyst")
        auth.create_user("ann", _PASSWORD, roles=("analyst",), must_change=False)
    else:
        bootstrap.issue()
    app = create_app(svc, auth, codec, _Answers(), bootstrap=bootstrap)
    app.state.bound_port = 8000
    return TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False, client=("127.0.0.1", 50200)), auth, svc


class RootAndUnknown(unittest.TestCase):
    def test_root_leads_to_first_run_while_no_user_exists(self) -> None:
        client, _, _ = real_app(self, users=False)
        page = client.get("/", headers=_HOST)
        self.assertEqual((page.status_code, page.headers.get("location")), (303, "/first-run"))

    def test_root_leads_to_sign_in_and_after_it_to_chat(self) -> None:
        client, _, _ = real_app(self, users=True)
        page = client.get("/", headers=_HOST)
        self.assertEqual((page.status_code, page.headers.get("location")), (303, "/login"))
        client.get("/login", headers=_HOST)
        sent = client.post("/login", data={"username": "ann", "password": _PASSWORD, "csrf_token": client.cookies["csrf"]}, headers=_POST)
        self.assertEqual(sent.status_code, 303)
        page = client.get("/", headers=_HOST)
        self.assertEqual((page.status_code, page.headers.get("location")), (303, "/chat"))

    def test_an_unknown_address_gets_a_friendly_page(self) -> None:
        client, _, svc = real_app(self, users=True)
        page = client.get("/no/such/page", headers=_HOST)
        self.assertEqual(page.status_code, 404)
        self.assertIn(_text(svc, "UI-PAGE-NOT-FOUND"), page.text)
        self.assertIn('href="/"', page.text)
        self.assertNotIn('{"detail"', page.text)
        self.assertEqual(page.headers.get("referrer-policy"), "same-origin")


if __name__ == "__main__":
    unittest.main()
