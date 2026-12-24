"""Red first: the standard app has help text only; recovery runs in its own minimal server."""

from __future__ import annotations

import logging
import tempfile
import unittest
from pathlib import Path
from http import HTTPStatus

from fastapi.testclient import TestClient

from autorag.engine.audit import AuditStore
from autorag.engine.auth_session import SessionTokenCodec, generate_signing_key
from autorag.engine.auth_store import AuthStore
from autorag.engine.config import ConfigService
from autorag.ui.server import create_app


class _Answers:
    def ask(self, principal_id: str, conversation_id: str, question: str):
        return {"text": ""}


class NormalAppRecoveryTests(unittest.TestCase):
    def test_normal_app_has_no_recovery_route_and_shows_owner_launcher_help(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            svc = ConfigService()
            cfg = svc.load()
            host = "{}:{}".format(cfg.get("network.engine_host"), cfg.get("network.engine_port"))
            origin = "http://" + host
            codec = SessionTokenCodec(generate_signing_key(svc), cfg, config_service=svc)
            auth = AuthStore(root / "auth.sqlite", cfg, config_service=svc, codec=codec,
                             audit_store=AuditStore(root / "audit.sqlite"), ledger_path=root / "ledger.jsonl")
            auth.create_user("owner", "A secure test password 42", roles=(auth.admin_role_names()[0],), must_change=False)
            app = create_app(svc, auth, codec, _Answers())
            client = TestClient(app, base_url=origin, follow_redirects=False,
                                client=(str(cfg.get("network.engine_host")), int(cfg.get("network.engine_port"))))
            response = client.get("/recovery", headers={"Host": host})
            self.assertEqual(response.status_code, HTTPStatus.NOT_FOUND)
            page = client.get("/login", headers={"Host": host})
            self.assertIn("administrator lost the password", page.text.lower())


if __name__ == "__main__":
    unittest.main()
