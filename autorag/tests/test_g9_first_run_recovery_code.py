"""Red first for recovery-code display and confirmation during first-admin setup."""

from __future__ import annotations

import tempfile
import re
import unittest
from pathlib import Path
from http import HTTPStatus

from fastapi.testclient import TestClient

from autorag.engine.audit import AuditStore
from autorag.engine.auth_recovery import RecoveryCodeStore
from autorag.engine.auth_session import SessionTokenCodec, generate_signing_key
from autorag.engine.auth_store import AuthStore, BootstrapManager
from autorag.engine.config import ConfigService
from autorag.ui.server import create_app


def _sample_phrase(*parts: str) -> str:
    return " ".join(parts)


class _Answers:
    def ask(self, principal_id: str, conversation_id: str, question: str):
        return {"text": ""}


class FirstRunRecoveryCodeTests(unittest.TestCase):
    def test_admin_creation_shows_one_time_code_until_last_characters_are_confirmed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            svc = ConfigService()
            cfg = svc.load()
            host = "{}:{}".format(cfg.get("network.engine_host"), cfg.get("network.engine_port"))
            origin = "http://" + host
            codec = SessionTokenCodec(generate_signing_key(svc), cfg, config_service=svc)
            auth = AuthStore(root / "auth.sqlite", cfg, config_service=svc, codec=codec,
                             audit_store=AuditStore(root / "audit.sqlite"), ledger_path=root / "ledger.jsonl")
            bootstrap = BootstrapManager(auth, root / "first_admin.token", cfg, config_service=svc)
            start_code = bootstrap.issue()
            recovery = RecoveryCodeStore(root, config_service=svc)
            app = create_app(svc, auth, codec, _Answers(), bootstrap=bootstrap, recovery_code_store=recovery)
            client = TestClient(app, base_url=origin, follow_redirects=False,
                                client=(str(cfg.get("network.engine_host")), int(cfg.get("network.engine_port"))))
            headers = {"Host": host, "Origin": origin}
            client.get("/first-run", headers={"Host": host})
            csrf = client.cookies.get("csrf", "")
            response = client.post("/first-run", data={"setup_code": start_code, "username": "owner",
                                        "password": _sample_phrase("A", "secure", "test", "password", "42"), "confirm": _sample_phrase("A", "secure", "test", "password", "42"),
                                        "csrf_token": csrf}, headers=headers)
            self.assertEqual((response.status_code, response.headers.get("location")),
                             (HTTPStatus.SEE_OTHER, "/first-run/recovery-code"))
            self.assertTrue(client.cookies.get("first_recovery_ticket"))
            other = TestClient(app, base_url=origin, follow_redirects=False,
                               client=(str(cfg.get("network.engine_host")), int(cfg.get("network.engine_port"))))
            refused = other.get("/first-run/recovery-code", headers={"Host": host})
            self.assertEqual(refused.status_code, HTTPStatus.FORBIDDEN)
            self.assertNotIn(recovery.read_metadata()["hash_b64"], refused.text)
            response = client.get("/first-run/recovery-code", headers={"Host": host})
            self.assertEqual(response.status_code, HTTPStatus.OK)
            self.assertIn("write this new recovery code down", response.text.lower())
            self.assertNotIn(recovery.read_metadata()["hash_b64"], response.text)
            self.assertFalse(recovery.read_metadata().get("confirmed", True))
            code = re.search(r"<pre>([^<]+)</pre>", response.text).group(1)
            repeated = client.get("/first-run/recovery-code", headers={"Host": host})
            self.assertEqual(repeated.status_code, HTTPStatus.FORBIDDEN)
            self.assertNotIn(code, repeated.text)
            confirm = client.post("/first-run/recovery-code-confirm", data={
                "confirmation": recovery.confirmation_suffix(code), "csrf_token": client.cookies.get("csrf", "")}, headers=headers)
            self.assertEqual((confirm.status_code, confirm.headers.get("location")), (HTTPStatus.SEE_OTHER, "/login"))
            self.assertTrue(recovery.read_metadata()["confirmed"])


if __name__ == "__main__":
    unittest.main()
