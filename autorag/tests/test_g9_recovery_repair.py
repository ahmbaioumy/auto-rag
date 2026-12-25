"""Red first for the PM's recovery points W1-W4 and for what a real browser and a person meet on the recovery pages."""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sqlite3
import tempfile
import unittest
from contextlib import closing
from http import HTTPStatus
from pathlib import Path
from typing import Any
from unittest.mock import patch

import uvicorn
from fastapi.testclient import TestClient

from autorag import app_main
from autorag.engine.audit import AuditStore
from autorag.engine.auth_recovery import RecoveryCodeStore
from autorag.engine.auth_session import SessionTokenCodec, generate_signing_key
from autorag.engine.auth_store import AuthStore, InMemoryVault
from autorag.engine.config import ConfigService
from autorag.ui.server import create_app


def _sample_phrase(*parts: str) -> str:
    return " ".join(parts)


FIRST = _sample_phrase("A", "secure", "test", "password", "42")
SECOND = _sample_phrase("Another", "secure", "test", "password", "43")
CHOSEN = _sample_phrase("A", "replacement", "password", "44")


class _Answers:
    def ask(self, principal_id: str, conversation_id: str, question: str):
        return {"text": ""}

    def can_release(self, *args: Any, **kwargs: Any) -> bool:
        return True


def _events(audit_file: Path) -> str:
    with closing(sqlite3.connect(audit_file)) as conn:
        return "".join(str(row) for row in conn.execute("SELECT * FROM audit_events"))


class _Installation:
    """An installation as app_main makes it, in a throwaway user data folder."""

    def __init__(self, case: unittest.TestCase) -> None:
        tmp = tempfile.TemporaryDirectory()
        case.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        svc = ConfigService()
        env = str(svc.engine_setting("discovery_report", "default_base_env"))
        patcher = patch.dict(os.environ, {env: str(self.base)})
        patcher.start()
        case.addCleanup(patcher.stop)
        self.root = app_main.app_root(svc)
        self.root.mkdir(parents=True)
        self.settings = app_main.settings_path(None, svc)
        self.svc = app_main.settings_service(self.settings)
        self.cfg = self.svc.load()
        self.audit_file = app_main.audit_log_folder(self.cfg, self.root) / str(self.svc.engine_setting("app_main", "audit_file"))
        self.audit_file.parent.mkdir(parents=True, exist_ok=True)
        self.vault = InMemoryVault()
        self.auth = AuthStore(self.root / str(self.svc.engine_setting("app_main", "auth_file")), self.cfg,
                              config_service=self.svc, codec=app_main._codec(self.vault, self.cfg, self.svc),
                              audit_store=AuditStore(self.audit_file), ledger_vault=self.vault)
        self.auth.create_user("owner", FIRST, roles=(self.auth.admin_role_names()[0],), must_change=False)
        self.codes = RecoveryCodeStore(self.root, config_service=self.svc)

    def files(self) -> set[str]:
        return {str(path.relative_to(self.base)) for path in self.base.rglob("*")}


class RecoveryStartTests(unittest.TestCase):
    def test_recovery_events_are_in_the_apps_own_audit_file(self) -> None:
        here = _Installation(self)
        code = here.codes.create_initial()
        host = str(here.cfg.get("network.engine_host"))
        address = "{}:{}".format(host, here.cfg.get("network.engine_port"))
        headers = {"Host": address, "Origin": "http://" + address}
        printed = io.StringIO()
        seen: list[int] = []

        def serve(server: Any, sockets: Any = None) -> None:
            client = TestClient(server.config.app, base_url=headers["Origin"], follow_redirects=False,
                                client=(host, int(here.cfg.get("network.engine_port"))))
            client.get("/", headers=headers)
            token = json.loads((here.root / str(here.svc.engine_setting("app_main", "first_admin_token_file")))
                               .read_text(encoding="utf-8"))["token"]
            client.post("/open", data={"start_token": token, "csrf_token": client.cookies.get("csrf_token", "")}, headers=headers)
            page = client.post("/recover", data={"administrator_name": "owner", "recovery_code": code, "password": CHOSEN,
                               "confirm": CHOSEN, "csrf_token": client.cookies.get("csrf_token", "")}, headers=headers)
            shown = re.search(r"<pre>([^<]+)</pre>", page.text).group(1)
            done = client.post("/confirm", data={"confirmation": here.codes.confirmation_suffix(shown),
                               "csrf_token": client.cookies.get("csrf_token", "")}, headers=headers)
            seen.append(done.status_code)

        with patch("autorag.engine.auth_store.KeyringVault", lambda _name: here.vault), \
                patch.object(uvicorn.Server, "run", serve), contextlib.redirect_stdout(printed):
            self.assertEqual(app_main.run_recovery_server(), 0)
        self.assertEqual(seen, [HTTPStatus.OK])
        events = _events(here.audit_file)
        for word in ("recovery_start_opened", "recovery_password_reset_started", "password_reset",
                     "recovery_code_changed", "recovery_code_confirmed"):
            self.assertIn(word, events)
        self.assertNotIn(code, events)
        self.assertIn("/", printed.getvalue())
        self.assertIn(address, printed.getvalue())  # the person is told where to go

    def test_other_windows_owner_leaves_nothing_behind(self) -> None:
        here = _Installation(self)
        here.codes.create_initial()
        before = here.files()
        vaults: list[str] = []
        printed = io.StringIO()
        with patch("autorag.engine.auth_store.KeyringVault", lambda name: vaults.append(name) or InMemoryVault()), \
                patch("autorag.engine.auth_recovery.current_owner_sid", lambda _svc: "somebody-else"), \
                contextlib.redirect_stdout(printed):
            self.assertEqual(app_main.run_recovery_server(), 1)
        self.assertEqual(vaults, [])
        self.assertEqual(here.files(), before)
        self.assertIn("Windows account", printed.getvalue())
        self.assertIn("recovery_start_refused_owner", _events(here.audit_file))

    def test_installation_without_a_code_gets_a_plain_sentence(self) -> None:
        here = _Installation(self)
        printed = io.StringIO()
        with patch("autorag.engine.auth_store.KeyringVault", lambda _name: here.vault), \
                patch.object(uvicorn.Server, "run", lambda *a, **k: None), contextlib.redirect_stdout(printed):
            self.assertEqual(app_main.run_recovery_server(), 1)
        self.assertIn("no recovery code", printed.getvalue().lower())


class RecoveryPageTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.svc = ConfigService()
        self.cfg = self.svc.load()
        self.host = str(self.cfg.get("network.engine_host"))
        address = "{}:{}".format(self.host, self.cfg.get("network.engine_port"))
        self.headers = {"Host": address, "Origin": "http://" + address}
        self.codec = SessionTokenCodec(generate_signing_key(self.svc), self.cfg, config_service=self.svc)
        self.auth = AuthStore(self.root / "auth.sqlite", self.cfg, config_service=self.svc, codec=self.codec,
                              audit_store=AuditStore(self.root / "audit.sqlite"), ledger_path=self.root / "ledger.jsonl")
        self.codes = RecoveryCodeStore(self.root, config_service=self.svc)

    def client(self, app: Any) -> TestClient:
        return TestClient(app, base_url=self.headers["Origin"], follow_redirects=False,
                          client=(self.host, int(self.cfg.get("network.engine_port"))))

    def admin(self, app: Any, name: str, password: str) -> TestClient:
        client = self.client(app)
        client.get("/login", headers=self.headers)
        client.post("/login", data={"username": name, "password": password, "csrf_token": client.cookies.get("csrf", "")},
                    headers=self.headers)
        return client

    def rotate(self, client: TestClient, password: str) -> tuple[str, str]:
        page = client.post("/admin/recovery-code/rotate", data={"password": password,
                           "csrf_token": client.cookies.get("csrf", "")}, headers=self.headers)
        self.assertEqual(page.status_code, HTTPStatus.OK)
        return (re.search(r"<pre>([^<]+)</pre>", page.text).group(1),
                re.search(r'name="rotation" value="([^"]+)"', page.text).group(1))

    def confirm(self, client: TestClient, code: str, rotation: str) -> Any:
        return client.post("/admin/recovery-code/confirm", data={"confirmation": self.codes.confirmation_suffix(code),
                           "rotation": rotation, "csrf_token": client.cookies.get("csrf", "")}, headers=self.headers)

    def two_admins(self) -> Any:
        for name, password in (("owner", FIRST), ("owner2", SECOND)):
            self.auth.create_user(name, password, roles=(self.auth.admin_role_names()[0],), must_change=False)
        return create_app(self.svc, self.auth, self.codec, _Answers(), recovery_code_store=self.codes)

    def test_a_second_administrator_can_always_rotate_and_the_first_is_told(self) -> None:
        app = self.two_admins()
        one, two = self.admin(app, "owner", FIRST), self.admin(app, "owner2", SECOND)
        old = self.rotate(one, FIRST)
        new = self.rotate(two, SECOND)
        late = self.confirm(one, *old)
        self.assertEqual(late.status_code, HTTPStatus.CONFLICT)
        self.assertIn("This code was replaced by a newer one.", late.text)
        self.assertEqual(self.confirm(two, *new).status_code, HTTPStatus.SEE_OTHER)
        self.assertTrue(self.codes.verify(new[0]))

    def test_the_same_administrator_can_rotate_twice(self) -> None:
        app = self.two_admins()
        one = self.admin(app, "owner", FIRST)
        old = self.rotate(one, FIRST)
        new = self.rotate(one, FIRST)
        late = self.confirm(one, *old)
        self.assertEqual(late.status_code, HTTPStatus.CONFLICT)
        self.assertIn("This code was replaced by a newer one.", late.text)
        self.assertEqual(self.confirm(one, *new).status_code, HTTPStatus.SEE_OTHER)

    def test_wrong_confirmation_on_the_admin_page_can_be_typed_again(self) -> None:
        app = self.two_admins()
        one = self.admin(app, "owner", FIRST)
        code, rotation = self.rotate(one, FIRST)
        wrong = one.post("/admin/recovery-code/confirm", data={"confirmation": "x", "rotation": rotation,
                         "csrf_token": one.cookies.get("csrf", "")}, headers=self.headers)
        self.assertEqual(wrong.status_code, HTTPStatus.BAD_REQUEST)
        self.assertIn('name="confirmation"', wrong.text)
        self.assertEqual(self.confirm(one, code, rotation).status_code, HTTPStatus.SEE_OTHER)

    def test_wrong_confirmation_at_first_start_offers_sign_in(self) -> None:
        from autorag.engine.auth_store import BootstrapManager

        launch = BootstrapManager(self.auth, self.root / "first.token", self.cfg, config_service=self.svc)
        token = launch.issue()
        app = create_app(self.svc, self.auth, self.codec, _Answers(), bootstrap=launch, recovery_code_store=self.codes)
        client = self.client(app)
        client.get("/first-run", headers=self.headers)
        client.post("/first-run", data={"setup_code": token, "username": "owner", "password": FIRST, "confirm": FIRST,
                    "csrf_token": client.cookies.get("csrf", "")}, headers=self.headers)
        shown = client.get("/first-run/recovery-code", headers=self.headers)
        self.assertEqual(shown.status_code, HTTPStatus.OK)
        wrong = client.post("/first-run/recovery-code-confirm", data={"confirmation": "x",
                            "csrf_token": client.cookies.get("csrf", "")}, headers=self.headers)
        self.assertEqual(wrong.status_code, HTTPStatus.BAD_REQUEST)
        self.assertIn('href="/login"', wrong.text)
        self.assertIn("new recovery code", wrong.text)

    def test_administrator_sees_the_missing_code_after_sign_in(self) -> None:
        app = self.two_admins()
        self.auth.create_user("plain", CHOSEN, roles=("user",), must_change=False)
        admin_page = self.admin(app, "owner", FIRST).get("/chat", headers=self.headers)
        self.assertIn('href="/admin/recovery-code"', admin_page.text)
        user_page = self.admin(app, "plain", CHOSEN).get("/chat", headers=self.headers)
        self.assertNotIn("/admin/recovery-code", user_page.text)

    def recovery(self) -> tuple[TestClient, str]:
        from autorag.engine.auth_recovery import OwnerRecoveryManager
        from autorag.engine.auth_store import BootstrapManager
        from autorag.ui.recovery_server import create_recovery_app

        self.auth.create_user("owner", FIRST, roles=(self.auth.admin_role_names()[0],), must_change=False)
        code = self.codes.create_initial()
        launch = BootstrapManager(self.auth, self.root / "launch.token", self.cfg, config_service=self.svc)
        token = launch.issue_recovery_start_token()
        owner = OwnerRecoveryManager(self.auth, InMemoryVault(), self.codes, config_service=self.svc,
                                     sid_provider=lambda: "test-owner", folder_owner_provider=lambda _path: "test-owner")
        client = self.client(create_recovery_app(self.svc, self.auth, self.codes, launch, token, owner))
        client.get("/", headers=self.headers)
        wrong = client.post("/open", data={"start_token": "x", "csrf_token": client.cookies.get("csrf_token", "")},
                            headers=self.headers)
        self.assertIn('name="start_token"', wrong.text)
        client.post("/open", data={"start_token": token, "csrf_token": client.cookies.get("csrf_token", "")},
                    headers=self.headers)
        return client, code

    def test_recovery_pages_let_a_real_browser_send_its_origin(self) -> None:
        client, _code = self.recovery()
        self.assertEqual(client.get("/", headers=self.headers).headers["referrer-policy"], "same-origin")

    def test_a_refused_recovery_entry_keeps_the_form(self) -> None:
        client, code = self.recovery()

        def send(name: str, value: str, first: str, again: str) -> Any:
            return client.post("/recover", data={"administrator_name": name, "recovery_code": value, "password": first,
                               "confirm": again, "csrf_token": client.cookies.get("csrf_token", "")}, headers=self.headers)

        for page in (send("owner", code, CHOSEN, SECOND), send("owner", code, "weak", "weak"),
                     send("owner", "wrong", CHOSEN, CHOSEN)):
            self.assertEqual(page.status_code, HTTPStatus.BAD_REQUEST)
            self.assertIn('name="administrator_name"', page.text)
        self.codes.clock = lambda: float(self.codes.read_metadata()["next_allowed_at"]) + 1
        shown = send("owner", code, CHOSEN, CHOSEN)
        self.assertEqual(shown.status_code, HTTPStatus.OK)
        new = re.search(r"<pre>([^<]+)</pre>", shown.text).group(1)
        bad = client.post("/confirm", data={"confirmation": "x", "csrf_token": client.cookies.get("csrf_token", "")},
                          headers=self.headers)
        self.assertIn('name="confirmation"', bad.text)
        self.assertNotIn(new, bad.text)


if __name__ == "__main__":
    unittest.main()
