"""HTTP behavior tests for the loopback login and chat adapter."""
from __future__ import annotations

import asyncio
import re
import time
import unittest
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

import httpx
import yaml
from fastapi.testclient import TestClient

from autorag.engine.auth_session import AuthError
from autorag.ui.server import _text, create_app, serve


_UI = Path(__file__).parents[1] / "ui"
_STRINGS = yaml.safe_load((_UI / "strings.proposal.yaml").read_text(encoding="utf-8"))
_SETTINGS = yaml.safe_load((_UI / "settings.proposal.yaml").read_text(encoding="utf-8"))


class Config:
    def get_message(self, key: str, **values: object) -> str:
        if key == "MSG-ACC-02":
            return "This session has ended."
        return _STRINGS[key].format(**values)

    def safety_floor(self, key: str) -> str:
        return "127.0.0.1"

    def engine_setting(self, section: str, key: str) -> object:
        return _SETTINGS[section][key]


@dataclass
class Claims:
    principal_id: str
    session_generation: int
    issued_at: int


_STARTED = int(time.time())  # one value per run: a token says the same issue time at every read, as a real one does


class Sessions:
    def derive(self, label: str) -> bytes:
        return b"unit-test-only-secret"

    def peek(self, token: str) -> Claims:
        if not token.startswith("valid-token-"):
            raise AuthError("MSG-ACC-01", "denied")
        return Claims("alice", 1, _STARTED + int(token.rsplit("-", 1)[1]))

    def verify(self, token: str, *, current_generation: int) -> Claims:
        claims = self.peek(token)
        if current_generation != claims.session_generation:
            raise AuthError("MSG-ACC-02", "session ended")
        return claims

    def touch(self, token: str, *, current_generation: int) -> str:
        return token


class AuthConfig:
    def get(self, key: str) -> int:
        return 12


class Auth:
    def __init__(self) -> None:
        self.generation = 1
        self.sequence = 0
        self.expire = False
        self.cfg = AuthConfig()

    def sign_in(self, principal_id: str, password: str) -> str:
        if (principal_id, password) != ("alice", "correct password"):
            raise AuthError("MSG-ACC-01", "denied")
        self.sequence += 1
        return "valid-token-{}".format(self.sequence)

    def must_change_password(self, principal_id: str) -> bool:
        return False

    def validate(self, token: str, *, for_password_change: bool = False) -> Claims:
        claims = Sessions().peek(token)
        if self.expire or claims.session_generation != self.generation:
            raise AuthError("MSG-ACC-02", "session ended")
        return claims

    def session_generation(self, principal_id: str) -> int:
        return self.generation

    def change_password_with_token(self, token: str, old_password: str, new_password: str) -> None:
        return None


@dataclass
class SourceLine:
    measure: str
    source: str
    tables: tuple[str, ...]
    period: str
    filters: str
    read_at: str


class Answers:
    def __init__(self) -> None:
        self.principal_ids: list[str] = []
        self.allow_release = True
        self.delay = 0.0
        self.fail = False
        self.answer: object = {"text": "<script>alert(1)</script>", "sources": ["source <img>"],
                               "period": "2026", "reading_time": "1 minute", "steps": "checked totals", "choices": []}

    def ask(self, principal_id: str, conversation_id: str, question: str) -> object:
        if self.delay:
            time.sleep(self.delay)
        if self.fail:
            raise RuntimeError("question secret and value secret")
        self.principal_ids.append(principal_id)
        return self.answer

    def can_release(self, principal_id: str, answer: object) -> bool:
        return self.allow_release and principal_id == "alice"


class Status:
    def get_status(self, principal_id: str) -> dict[str, object]:
        return {"engine": "running", "model": "available", "sources": [
            {"source": "Sales", "health": "healthy", "last_reading_time": "recent read"}]}


class Bootstrap:
    token_path = "setup-code-file"

    def __init__(self) -> None:
        self.open = True
        self.created = 0

    def required(self) -> bool:
        return self.open

    def create_first_admin(self, code: str, username: str, password: str) -> None:
        self.created += 1


class MissingCatalogue:
    def get_message(self, key: str, **values: object) -> str:
        raise KeyError(key)


class WebUiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.auth = Auth()
        self.sessions = Sessions()
        self.answers = Answers()
        self.app = create_app(Config(), self.auth, self.sessions, self.answers)
        self.app.state.bound_port = 8000
        self.client = TestClient(self.app, base_url="http://127.0.0.1:8000", follow_redirects=False)

    def headers(self, csrf: bool = True, origin: str = "http://127.0.0.1:8000") -> dict[str, str]:
        result = {"Host": "127.0.0.1:8000", "Origin": origin}
        if csrf:
            result["Content-Type"] = "application/x-www-form-urlencoded"
        return result

    def login(self, client: TestClient | None = None) -> str:
        client = client or self.client
        client.get("/login")
        csrf = client.cookies["csrf"]
        response = client.post("/login", data={"username": "alice", "password": "correct password", "csrf_token": csrf}, headers=self.headers())
        self.assertEqual(response.status_code, 303)
        return client.cookies["session"]

    def test_login_correct_and_wrong_password(self) -> None:
        self.assertTrue(self.login())
        self.client.cookies.clear()
        self.client.get("/login")
        bad = self.client.post("/login", data={"username": "alice", "password": "wrong", "csrf_token": self.client.cookies["csrf"]}, headers=self.headers())
        self.assertEqual(bad.status_code, 401)

    def test_no_session_and_get_host_guard(self) -> None:
        self.assertEqual(self.client.get("/chat").headers["location"], "/login")
        bad = self.client.get("/login", headers={"Host": "evil.test"})
        self.assertEqual(bad.status_code, 400)
        wrong_port = self.client.get("/login", headers={"Host": "localhost:8001"})
        self.assertEqual(wrong_port.status_code, 400)

    def test_password_change_uses_the_session_bound_csrf_value(self) -> None:
        self.login()
        page = self.client.get("/password-change")
        token = self.client.cookies["csrf"]
        self.assertIn('name="csrf_token" value="{}"'.format(token), page.text)
        changed = self.client.post("/password-change", data={"csrf_token": token, "current_password": "old",
                                    "password": "new password", "confirm": "new password"}, headers=self.headers())
        self.assertEqual(changed.status_code, 303)

    def test_csrf_is_session_bound_and_html_escaped(self) -> None:
        self.login()
        csrf = self.client.cookies["csrf"]
        no_token = self.client.post("/ask", data={"question": "x"}, headers=self.headers())
        self.assertEqual(no_token.status_code, 403)
        rejected = self.client.post("/ask", data={"question": "x", "csrf_token": "attacker"}, headers=self.headers())
        self.assertEqual(rejected.status_code, 403)
        self.client.cookies.set("csrf", "attacker", domain="127.0.0.1", path="/")
        forged_pair = self.client.post("/ask", data={"question": "x", "csrf_token": "attacker"}, headers=self.headers())
        self.assertEqual(forged_pair.status_code, 403)
        self.client.cookies.set("csrf", '" autofocus onfocus="alert(1)', domain="127.0.0.1", path="/")
        page = self.client.get("/chat")
        self.assertIn("&quot; autofocus", page.text)
        self.assertNotIn('value="" autofocus', page.text)
        self.assertTrue(csrf)

    def test_post_forgery_and_expired_htmx_session_redirect_whole_page(self) -> None:
        self.login()
        csrf = self.client.cookies["csrf"]
        bad_origin = self.client.post("/ask", data={"question": "x", "csrf_token": csrf}, headers=self.headers(origin="http://evil.test"))
        self.assertEqual(bad_origin.status_code, 403)
        bad_host = self.client.post("/ask", data={"question": "x", "csrf_token": csrf}, headers={"Host": "evil.test", "Origin": "http://evil.test"})
        self.assertEqual(bad_host.status_code, 400)
        self.auth.expire = True
        expired = self.client.post("/ask", data={"question": "x", "csrf_token": csrf}, headers={**self.headers(), "HX-Request": "true"})
        self.assertEqual(expired.status_code, 204)
        self.assertEqual(expired.headers["hx-redirect"], "/login")

    def test_forged_principal_is_ignored_and_answer_text_is_escaped(self) -> None:
        self.login()
        result = self.client.post("/ask", data={"question": "<script>q</script>", "principal_id": "bob", "conversation_id": "", "csrf_token": self.client.cookies["csrf"]}, headers={**self.headers(), "X-Principal-ID": "bob"})
        self.assertEqual(self.answers.principal_ids, ["alice"])
        self.assertNotIn("<script>", result.text)
        self.assertIn("&lt;script&gt;", result.text)
        self.assertNotIn("<img>", result.text)

    def test_htmx_followup_preserves_transcript_and_updates_conversation_and_history(self) -> None:
        self.login()
        csrf = self.client.cookies["csrf"]
        first = self.client.post("/ask", data={"question": "first turn", "csrf_token": csrf}, headers=self.headers())
        found = re.search(r'id="conversation-id"[^>]*value="([^"]+)"', first.text)
        self.assertIsNotNone(found)
        ident = found.group(1)
        second = self.client.post("/ask", data={"question": "second turn", "conversation_id": ident, "csrf_token": csrf}, headers={**self.headers(), "HX-Request": "true"})
        self.assertIn('id="conversation-id"', second.text)
        self.assertIn('value="{}"'.format(ident), second.text)
        self.assertIn('hx-swap-oob="outerHTML"', second.text)
        self.assertIn('id="history-list" hx-swap-oob="innerHTML"', second.text)
        self.assertIn("first turn", second.text)
        self.assertIn("second turn", second.text)
        # Plain form navigation must render the complete transcript and carry the id forward.
        third = self.client.post("/ask", data={"question": "third turn", "conversation_id": ident, "csrf_token": csrf}, headers=self.headers())
        self.assertIn("first turn", third.text)
        self.assertIn("second turn", third.text)
        self.assertIn("third turn", third.text)
        self.assertIn('id="conversation-id" type="hidden" name="conversation_id" value="{}"'.format(ident), third.text)

    def test_foreign_conversation_matches_unknown(self) -> None:
        self.login()
        csrf = self.client.cookies["csrf"]
        own = self.client.post("/ask", data={"question": "first", "csrf_token": csrf}, headers=self.headers())
        found = re.search(r'id="conversation-id"[^>]*value="([^"]+)"', own.text)
        self.assertIsNotNone(found)
        self.app.state.history.items[found.group(1)].owner = "bob"
        unknown = self.client.post("/ask", data={"question": "next", "conversation_id": "missing", "csrf_token": csrf}, headers=self.headers())
        foreign = self.client.post("/ask", data={"question": "next", "conversation_id": found.group(1), "csrf_token": csrf}, headers=self.headers())
        self.assertEqual((foreign.status_code, foreign.text), (unknown.status_code, unknown.text))

    def test_changed_rights_hide_stored_answer(self) -> None:
        self.login()
        csrf = self.client.cookies["csrf"]
        created = self.client.post("/ask", data={"question": "first", "csrf_token": csrf}, headers=self.headers())
        found = re.search(r'id="conversation-id"[^>]*value="([^"]+)"', created.text)
        self.assertIsNotNone(found)
        self.answers.allow_release = False
        page = self.client.get("/chat", params={"conversation_id": found.group(1)})
        self.assertIn("no longer available under your current access", page.text)
        self.assertNotIn("&lt;script&gt;alert(1)", page.text)

    def test_logout_revokes_copied_cookie_without_revoking_another_session(self) -> None:
        copied = self.login()
        other = TestClient(self.app, base_url="http://localhost:8000", follow_redirects=False)
        other_token = self.login(other)
        csrf = self.client.cookies["csrf"]
        self.client.post("/logout", data={"csrf_token": csrf}, headers=self.headers())
        self.client.cookies.set("session", copied, domain="127.0.0.1", path="/")
        self.assertEqual(self.client.get("/chat").headers["location"], "/login")
        self.assertEqual(other.get("/chat", headers={"Host": "localhost:8000"}).status_code, 200)
        self.assertNotEqual(copied, other_token)

    def test_status_unknown_without_provider_and_uses_injected_provider(self) -> None:
        self.login()
        unknown = self.client.get("/status")
        self.assertIn("Unknown", unknown.text)
        self.assertNotIn("Ready", unknown.text)
        app = create_app(Config(), Auth(), Sessions(), Answers(), Status())
        app.state.bound_port = 8000
        provider = TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False)
        self.login(provider)
        status = provider.get("/status")
        self.assertIn("running", status.text)
        self.assertIn("Sales", status.text)
        self.assertIn("recent read", status.text)

    def test_question_limits_empty_and_body_size_are_configured(self) -> None:
        self.login()
        headers = self.headers()
        csrf = self.client.cookies["csrf"]
        empty = self.client.post("/ask", data={"question": "   ", "csrf_token": csrf}, headers=headers)
        long = self.client.post("/ask", data={"question": "x" * 201, "csrf_token": csrf}, headers=headers)
        huge = self.client.post("/ask", data={"question": "x" * 1100, "csrf_token": csrf}, headers=headers)
        self.assertEqual(empty.status_code, 422)
        self.assertEqual(long.status_code, 413)
        self.assertEqual(huge.status_code, 413)

    def test_answer_exception_is_generic_and_logs_no_question_or_values(self) -> None:
        self.login()
        self.answers.fail = True
        with self.assertLogs("autorag.ui.server", level="ERROR") as captured:
            result = self.client.post("/ask", data={"question": "secret question", "csrf_token": self.client.cookies["csrf"]}, headers=self.headers())
        self.assertEqual(result.status_code, 500)
        self.assertIn("Reference:", result.text)
        self.assertNotIn("secret question", result.text)
        self.assertNotIn("value secret", result.text)
        self.assertNotIn("secret question", "\n".join(captured.output))
        self.assertNotIn("value secret", "\n".join(captured.output))

    def test_source_lines_show_measure_source_tables_period_filters_and_reading_time(self) -> None:
        self.login()
        self.answers.answer = {"text": "result", "source_lines": [SourceLine("Sales measure", "Sales DB", ("orders",), "Year", "region = East", "2026-12-23 10:00")]}
        response = self.client.post("/ask", data={"question": "show sales", "csrf_token": self.client.cookies["csrf"]}, headers=self.headers())
        for field in ("Sales measure", "Sales DB", "orders", "Year", "region = East", "2026-12-23 10:00"):
            self.assertIn(field, response.text)
        self.assertNotIn("Not provided", response.text)

    def test_proposal_text_fallback_and_missing_key_failure(self) -> None:
        self.assertEqual(_text(MissingCatalogue(), "UI-APP-TITLE"), _STRINGS["UI-APP-TITLE"])
        with self.assertLogs("autorag.ui.server", level="ERROR") as logs:  # never a page error: the id is shown and logged
            self.assertEqual(_text(MissingCatalogue(), "UI-NOT-IN-EITHER-CATALOGUE"), "UI-NOT-IN-EITHER-CATALOGUE")
        self.assertEqual(logs.output, ["ERROR:autorag.ui.server:ui_text_missing key=UI-NOT-IN-EITHER-CATALOGUE"])

    def test_every_page_and_error_response_sends_same_origin_referrer_policy(self) -> None:
        """"no-referrer" made real Chromium send "Origin: null" on form posts, so every sign-in was refused (run 51457864458)."""
        setup = create_app(Config(), Auth(), Sessions(), Answers(), bootstrap=Bootstrap())
        setup.state.bound_port = 8000
        first = TestClient(setup, base_url="http://127.0.0.1:8000", follow_redirects=False, client=("127.0.0.1", 50123))
        responses = {"first-run page": first.get("/first-run"), "sign-in to first-run": first.get("/login"),
                     "sign-in page": self.client.get("/login")}
        responses["sign-in failed"] = self.client.post("/login", data={"username": "alice", "password": "wrong",
            "csrf_token": self.client.cookies["csrf"]}, headers=self.headers())
        responses["chat without session"] = self.client.get("/chat")
        self.login()
        csrf = self.client.cookies["csrf"]
        for path in ("/password-change", "/chat", "/status", "/no-such-page", "/static/app.css"):
            responses[path] = self.client.get(path)
        responses["answer"] = self.client.post("/ask", data={"question": "x", "csrf_token": csrf}, headers=self.headers())
        responses["refused"] = self.client.post("/ask", data={"question": "x"}, headers=self.headers())
        responses["htmx refused"] = self.client.post("/ask", data={"question": "x"}, headers={**self.headers(), "HX-Request": "true"})
        responses["empty question"] = self.client.post("/ask", data={"question": " ", "csrf_token": csrf}, headers=self.headers())
        responses["too large"] = self.client.post("/ask", data={"question": "x" * 1100, "csrf_token": csrf}, headers=self.headers())
        responses["foreign host"] = self.client.get("/login", headers={"Host": "evil.test"})
        for name, response in responses.items():
            with self.subTest(name):
                self.assertEqual(response.headers.get_list("referrer-policy"), ["same-origin"])

    def test_form_posts_refuse_null_missing_and_foreign_origin_and_accept_the_own_origin(self) -> None:
        own = "http://127.0.0.1:8000"
        bootstrap = Bootstrap()
        app = create_app(Config(), self.auth, self.sessions, self.answers, bootstrap=bootstrap)
        app.state.bound_port = 8000
        # The fake session's issued_at follows the clock: freeze it, so only the Origin decides between 403 and accepted.
        clock = mock.patch("time.time", return_value=time.time())
        clock.start()
        self.addCleanup(clock.stop)
        forms = {
            "/first-run": ({"setup_code": "code", "username": "owner", "password": "p", "confirm": "p"}, 303),
            "/login": ({"username": "alice", "password": "correct password"}, 303),
            "/password-change": ({"current_password": "old", "password": "new", "confirm": "new"}, 303),
            "/ask": ({"question": "x"}, 200),
            "/logout": ({}, 303),
        }
        for path, (fields, accepted) in forms.items():
            client = TestClient(app, base_url=own, follow_redirects=False, client=("127.0.0.1", 50123))
            bootstrap.open = path == "/first-run"
            if path in ("/first-run", "/login"):
                client.get(path)
            else:
                self.login(client)
            data = {**fields, "csrf_token": client.cookies["csrf"]}
            base = {"Host": "127.0.0.1:8000", "Content-Type": "application/x-www-form-urlencoded"}
            asked = len(self.answers.principal_ids)
            for origin in ("null", None, "http://evil.test", "http://127.0.0.1:8001", "https://127.0.0.1:8000"):
                with self.subTest(path=path, origin=origin):
                    headers = base if origin is None else {**base, "Origin": origin}
                    self.assertEqual(client.post(path, data=data, headers=headers).status_code, 403)
            self.assertEqual(len(self.answers.principal_ids), asked)
            self.assertEqual(bootstrap.created, 0 if path == "/first-run" else 1)
            with self.subTest(path=path, origin=own):
                self.assertEqual(client.post(path, data=data, headers={**base, "Origin": own}).status_code, accepted)

    def test_other_bind_address_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            serve(self.app, 8000, "0.0.0.0")

    def test_slow_ask_does_not_delay_login(self) -> None:
        async def scenario() -> None:
            self.answers.delay = 0.3
            transport = httpx.ASGITransport(app=self.app)
            first = httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000")
            second = httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000")
            headers = self.headers()
            await first.get("/login", headers=headers)
            await first.post("/login", data={"username": "alice", "password": "correct password", "csrf_token": first.cookies["csrf"]}, headers=headers)
            await second.get("/login", headers=headers)
            ask = asyncio.create_task(first.post("/ask", data={"question": "wait", "csrf_token": first.cookies["csrf"]}, headers={**headers, "HX-Request": "true"}))
            started = time.perf_counter()
            result = await second.post("/login", data={"username": "alice", "password": "correct password", "csrf_token": second.cookies["csrf"]}, headers=headers)
            elapsed = time.perf_counter() - started
            self.assertEqual(result.status_code, 303)
            self.assertLess(elapsed, 0.2)
            await ask
            await first.aclose()
            await second.aclose()

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
