"""Red first for the administrator's password-rechecked recovery-code rotation page."""

from __future__ import annotations

import re
import tempfile
import unittest
from http import HTTPStatus
from pathlib import Path

from fastapi.testclient import TestClient

from autorag.engine.audit import AuditStore
from autorag.engine.auth_recovery import RecoveryCodeStore
from autorag.engine.auth_session import SessionTokenCodec, generate_signing_key
from autorag.engine.auth_store import AuthStore
from autorag.engine.config import ConfigService
from autorag.ui.server import create_app


def _sample_phrase(*parts: str) -> str:
    return " ".join(parts)


class _Answers:
    def ask(self, principal_id: str, conversation_id: str, question: str):
        return {"text": ""}


class AdminRecoveryCodeTests(unittest.TestCase):
    def test_pending_code_is_bound_to_session_and_cleared_on_logout(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            svc = ConfigService()
            cfg = svc.load()
            host = "{}:{}".format(cfg.get("network.engine_host"), cfg.get("network.engine_port"))
            origin = "http://" + host
            codec = SessionTokenCodec(generate_signing_key(svc), cfg, config_service=svc)
            auth = AuthStore(root / "auth.sqlite", cfg, config_service=svc, codec=codec,
                             audit_store=AuditStore(root / "audit.sqlite"), ledger_path=root / "ledger.jsonl")
            password = _sample_phrase("A", "secure", "test", "password", "42")
            auth.create_user("owner", password, roles=(auth.admin_role_names()[0],), must_change=False)
            recovery = RecoveryCodeStore(root, config_service=svc)
            app = create_app(svc, auth, codec, _Answers(), recovery_code_store=recovery)
            client = TestClient(app, base_url=origin, follow_redirects=False,
                                client=(str(cfg.get("network.engine_host")), int(cfg.get("network.engine_port"))))
            headers = {"Host": host, "Origin": origin}
            client.get("/login", headers={"Host": host})
            client.post("/login", data={"username": "owner", "password": password,
                           "csrf_token": client.cookies.get("csrf", "")}, headers=headers)
            rotated = client.post("/admin/recovery-code/rotate", data={"password": password,
                                           "csrf_token": client.cookies.get("csrf", "")}, headers=headers)
            code = re.search(r"<pre>([^<]+)</pre>", rotated.text).group(1)
            client.post("/logout", data={"csrf_token": client.cookies.get("csrf", "")}, headers=headers)
            client.get("/login", headers={"Host": host})
            client.post("/login", data={"username": "owner", "password": password,
                           "csrf_token": client.cookies.get("csrf", "")}, headers=headers)
            refused = client.post("/admin/recovery-code/confirm", data={
                "confirmation": recovery.confirmation_suffix(code), "csrf_token": client.cookies.get("csrf", "")}, headers=headers)
            self.assertEqual(refused.status_code, HTTPStatus.BAD_REQUEST)
            self.assertFalse(recovery.read_metadata()["confirmed"])

    def test_admin_can_create_code_after_password_check_and_confirm_it_once(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            svc = ConfigService()
            cfg = svc.load()
            host = "{}:{}".format(cfg.get("network.engine_host"), cfg.get("network.engine_port"))
            origin = "http://" + host
            codec = SessionTokenCodec(generate_signing_key(svc), cfg, config_service=svc)
            auth = AuthStore(root / "auth.sqlite", cfg, config_service=svc, codec=codec,
                             audit_store=AuditStore(root / "audit.sqlite"), ledger_path=root / "ledger.jsonl")
            admin = "owner"
            password = _sample_phrase("A", "secure", "test", "password", "42")
            auth.create_user(admin, password, roles=(auth.admin_role_names()[0],), must_change=False)
            second_admin = "owner2"
            auth.create_user(second_admin, _sample_phrase("Another", "secure", "test", "password", "43"), roles=(auth.admin_role_names()[0],), must_change=False)
            recovery = RecoveryCodeStore(root, config_service=svc)
            app = create_app(svc, auth, codec, _Answers(), recovery_code_store=recovery)
            client = TestClient(app, base_url=origin, follow_redirects=False,
                                client=(str(cfg.get("network.engine_host")), int(cfg.get("network.engine_port"))))
            headers = {"Host": host, "Origin": origin}
            client.get("/login", headers={"Host": host})
            response = client.post("/login", data={"username": admin, "password": password,
                                        "csrf_token": client.cookies.get("csrf", "")}, headers=headers)
            self.assertEqual(response.status_code, HTTPStatus.SEE_OTHER)
            other = TestClient(app, base_url=origin, follow_redirects=False,
                               client=(str(cfg.get("network.engine_host")), int(cfg.get("network.engine_port"))))
            other.get("/login", headers={"Host": host})
            other.post("/login", data={"username": second_admin, "password": _sample_phrase("Another", "secure", "test", "password", "43"),
                           "csrf_token": other.cookies.get("csrf", "")}, headers=headers)
            home = client.get("/admin", headers={"Host": host})
            self.assertIn("has no recovery code", home.text.lower())
            page = client.get("/admin/recovery-code", headers={"Host": host})
            rotated = client.post("/admin/recovery-code/rotate", data={"password": password,
                                           "csrf_token": client.cookies.get("csrf", "")}, headers=headers)
            self.assertEqual(rotated.status_code, HTTPStatus.OK)
            code = re.search(r"<pre>([^<]+)</pre>", rotated.text).group(1)
            self.assertFalse(recovery.read_metadata()["confirmed"])
            second_rotation = other.post("/admin/recovery-code/rotate", data={"password": _sample_phrase("Another", "secure", "test", "password", "43"),
                                               "csrf_token": other.cookies.get("csrf", "")}, headers=headers)
            # PM W2: a rotation with a correct password always works and replaces the earlier open entry.
            self.assertEqual(second_rotation.status_code, HTTPStatus.OK)
            newer = re.search(r"<pre>([^<]+)</pre>", second_rotation.text).group(1)
            self.assertTrue(recovery.verify(newer))
            refused = client.post("/admin/recovery-code/confirm", data={"confirmation": recovery.confirmation_suffix(code),
                                     "csrf_token": client.cookies.get("csrf", "")}, headers=headers)
            self.assertEqual(refused.status_code, HTTPStatus.CONFLICT)
            self.assertFalse(recovery.read_metadata()["confirmed"])
            confirmed = other.post("/admin/recovery-code/confirm", data={"confirmation": recovery.confirmation_suffix(newer),
                                             "csrf_token": other.cookies.get("csrf", "")}, headers=headers)
            self.assertEqual((confirmed.status_code, confirmed.headers.get("location")), (HTTPStatus.SEE_OTHER, "/admin"))
            self.assertTrue(recovery.read_metadata()["confirmed"])


if __name__ == "__main__":
    unittest.main()
