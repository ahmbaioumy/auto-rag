"""HTTP behavior tests for the loopback login and chat adapter."""
from __future__ import annotations

from typing import Any

import asyncio
import json
import re
import threading
import tempfile
import time
import unittest
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from unittest import mock

import httpx
import yaml
from fastapi.testclient import TestClient

from autorag.engine.auth_session import AuthError, SessionTokenCodec
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressBlockedError
from autorag.engine.periods import included_days
from autorag.engine.value_kind import is_amount
from autorag.ui.render import render_app_shell
from autorag.ui.server import _answer_html, _shell, _step_facts, _text, create_app, serve, step_states


_UI = Path(__file__).parents[1] / "ui"
_STRINGS = yaml.safe_load((_UI / "strings.proposal.yaml").read_text(encoding="utf-8"))
_PATH_LINE_ONLY = "<details><summary>How I got this</summary><p>Answered without AI</p></details>"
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
    token_id: str = ""


_ISSUED: dict[str, int] = {}  # token -> its one issue time (set at sign-in; the real codec carries it inside the token)


class AnswerWordingRenderingTests(unittest.TestCase):
    def test_worded_result_is_shown_after_plain_answer_with_label(self) -> None:
        shown = _answer_html("question", {"text": "plain result", "worded_text": "checked wording"}, Config())
        plain_at = shown.index("plain result")
        label_at = shown.index(_STRINGS["UI-WORDED-RESULT-LABEL"])
        wording_at = shown.index("checked wording")
        self.assertLess(plain_at, label_at)
        self.assertLess(label_at, wording_at)

    def test_empty_wording_keeps_existing_answer_rendering(self) -> None:
        shown = _answer_html("question", {"text": "plain result"}, Config())
        self.assertNotIn(_STRINGS["UI-WORDED-RESULT-LABEL"], shown)

    def test_answer_action_is_one_accessible_copy_button(self) -> None:
        shown = _answer_html("question", {"text": "plain result"}, Config())
        self.assertEqual(shown.count('class="answer-actions"'), 1)
        self.assertIn('aria-label="Copy answer"', shown)
        self.assertIn('title="Copy answer"', shown)
        self.assertIn('data-copy-answer="plain result"', shown)

    def test_saved_answer_actions_keep_date_retry_input_and_local_feedback_notice(self) -> None:
        shown = _answer_html("choice label", {"text": "plain result"}, Config(), "chat-id", "csrf",
                             ordinal=4, created_at="2026-12-29T12:00:00+00:00", retry_question="original choice",
                             feedback_enabled=True)
        self.assertIn('action="/ask"', shown)
        self.assertIn('value="original choice"', shown)
        self.assertIn('action="/feedback"', shown)
        self.assertNotIn('name="note" value="up"', shown)
        self.assertIn('name="ordinal" value="4"', shown)
        self.assertIn("administrator viewing is off", shown)
        self.assertIn("2026", shown)


class Sessions:
    def derive(self, label: str) -> bytes:
        return b"unit-test-only-secret"

    def peek(self, token: str) -> Claims:
        if not token.startswith("valid-token-"):
            raise AuthError("MSG-ACC-01", "denied")
        return Claims("alice", 1, _ISSUED.setdefault(token, int(time.time())), token)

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
        self.admin = False
        self.cfg = AuthConfig()

    def is_admin(self, principal_id: str) -> bool:
        return self.admin

    def sign_in(self, principal_id: str, password: str) -> str:
        if (principal_id, password) != ("alice", "correct password"):
            raise AuthError("MSG-ACC-01", "denied")
        self.sequence += 1
        token = "valid-token-{}".format(self.sequence)
        _ISSUED[token] = int(time.time())
        return token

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
        self.document_search_requests: list[bool] = []
        self.allow_release = True
        self.delay = 0.0
        self.fail = False
        self.answer: object = {"text": "<script>alert(1)</script>", "sources": ["source <img>"],
                               "period": "2026", "reading_time": "1 minute", "steps": "checked totals", "choices": []}
        self.rights_version = 1
        self.rights_lock = threading.RLock()

    def ask(self, principal_id: str, conversation_id: str, question: str, *, search_documents: bool = False) -> object:
        if self.delay:
            time.sleep(self.delay)
        if self.fail:
            raise RuntimeError("question secret and value secret")
        self.principal_ids.append(principal_id)
        self.document_search_requests.append(search_documents)
        return self.answer

    def can_release(self, principal_id: str, answer: object) -> bool:
        return self.allow_release and principal_id == "alice"

    def rights_epoch(self) -> int:
        return self.rights_version

    def coordination_lock(self):
        return self.rights_lock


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
        self.client = TestClient(self.app, base_url="http://127.0.0.1:8000", follow_redirects=False, client=("127.0.0.1", 50123))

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

    def test_setup_states_use_the_services_and_persisted_publish_inputs(self) -> None:
        class Sources:
            def active_id(self): return "source-a"
            def selected_for(self, source_id): return ["sales"]
            def state(self): return {"state": "ready"}

        class Store:
            def active_generation(self): return "build-a"

        class Knowledge:
            store = Store()
            def review(self, principal): return {"open": False, "columns": (), "bindings": ()}

        class Model:
            def snapshot(self): return {"state": "ready"}

        class Update:
            def snapshot(self): return {"runs": [mock.Mock(source_id="source-a", result="ok")]}

        class Published:
            def snapshot(self): return {"published": True}

        ready = {"ai_tested": True, "data_built_read": True, "step_4a": True,
                 "update_succeeded": True, "user_with_rights": True}
        with mock.patch("autorag.ui.server.admin_choice", return_value=True):
            facts = _step_facts(Config(), Sources(), Knowledge(), Model(), Update(), Published(), lambda: ready, "alice")
            states = step_states(facts)
            pending_review = type("PendingReview", (), {"store": Store(),
                "review": lambda self, principal: {"open": True, "columns": (), "bindings": ()}})()
            pending = step_states(_step_facts(Config(), Sources(), pending_review, Model(), Update(), Published(),
                                              lambda: ready, "alice"))
            missing = step_states(_step_facts(Config(), Sources(), Knowledge(), Model(), Update(), None, None, "alice"))
        self.assertTrue(all(item["state"] == "done" for item in states))
        self.assertEqual([item["state"] for item in pending[2:]], ["open", "locked", "locked", "locked"])
        self.assertEqual([item["state"] for item in missing[3:]], ["open", "locked", "locked"])
        self.assertTrue(all(item["reason"] for item in missing))
        untested_model = type("UntestedModel", (), {"snapshot": lambda self: {"state": "not_chosen"}})()
        with mock.patch("autorag.ui.server.admin_choice", return_value=True):
            untested = step_states(_step_facts(Config(), Sources(), Knowledge(), untested_model, Update(),
                                               Published(), lambda: ready, "alice"))
        self.assertEqual(untested[0]["state"], "open")
        starting_model = type("StartingModel", (), {"snapshot": lambda self: {"state": "starting"}})()
        failed_model = type("FailedModel", (), {"snapshot": lambda self: {"state": "failed", "reason_id": "UI-ADMIN-MODEL-TEST-FAILED"}})()
        with mock.patch("autorag.ui.server.admin_choice", return_value=True):
            starting = step_states(_step_facts(Config(), Sources(), Knowledge(), starting_model, Update(),
                                                Published(), lambda: ready, "alice"))
            failed = step_states(_step_facts(Config(), Sources(), Knowledge(), failed_model, Update(),
                                              Published(), lambda: ready, "alice"))
        self.assertEqual(starting[0]["state"], "working")
        self.assertEqual(failed[0]["state"], "problem")
        building_sources = type("BuildingSources", (), {"active_id": lambda self: "source-a",
            "selected_for": lambda self, source_id: ["sales"],
            "state": lambda self: {"state": "running", "step_text": "UI-SOURCE-BUILD-READING"}})()
        with mock.patch("autorag.ui.server.admin_choice", return_value=True):
            building = step_states(_step_facts(Config(), building_sources, Knowledge(), Model(), Update(),
                                               Published(), lambda: ready, "alice"))
        self.assertEqual([item["state"] for item in building[2:]], ["working", "locked", "locked", "locked"])
        failed_sources = type("FailedSources", (), {"active_id": lambda self: "source-a",
            "selected_for": lambda self, source_id: ["sales"],
            "state": lambda self: {"state": "failed", "reason": "UI-SOURCE-BUILD-NO-BASE"}})()
        with mock.patch("autorag.ui.server.admin_choice", return_value=True):
            failed_build = step_states(_step_facts(Config(), failed_sources, Knowledge(), Model(), Update(),
                                                   Published(), lambda: ready, "alice"))
        self.assertEqual(failed_build[2]["state"], "problem")
        self.assertEqual(failed_build[2]["reason"], "UI-SOURCE-BUILD-NO-BASE")
        self.assertEqual([item["state"] for item in failed_build[3:]], ["locked", "locked", "locked"])
        self.auth.admin = True
        with mock.patch("autorag.ui.server.admin_choice", return_value=True):
            app = create_app(Config(), self.auth, self.sessions, self.answers, admin=Knowledge(), sources=Sources(),
                             update_service=Update(), model_service=Model(), publish_state=Published(),
                             publish_readiness=lambda: ready)
            app.state.bound_port = 8000
            client = TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False, client=("127.0.0.1", 50123))
            self.login(client)
            page = client.get("/chat").text
            setup = client.get("/admin").text
        self.assertIn("1. Choose the AI — Done", page)
        self.assertIn("6. Users and publish — Done", page)
        self.assertIn(_STRINGS["w2.screen.it_works"], setup)

    def test_frame_contrast_and_dark_palette(self) -> None:
        css = (_UI / "static" / "app.css").read_text(encoding="utf-8")
        self.assertIn("color-scheme: dark", css)
        self.assertIn("menu-toggle[open]", css)
        colors = dict(re.findall(r"--([a-z-]+):\s*(#[0-9a-fA-F]{6})", css.split("}", 1)[0]))

        def luminance(hex_color):
            values = [int(hex_color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
            linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in values]
            return sum(value * weight for value, weight in zip(linear, (0.2126, 0.7152, 0.0722)))

        def ratio(first, second):
            high, low = sorted((luminance(first), luminance(second)), reverse=True)
            return (high + 0.05) / (low + 0.05)

        for foreground, background in (("text", "bg"), ("muted", "side"), ("accent", "bg"),
                                       ("on-accent", "button"), ("warn", "warn-soft"), ("ok", "ok-soft")):
            self.assertGreaterEqual(ratio(colors[foreground], colors[background]), 4.5)

    def test_user_shell_contains_only_user_destinations_and_admin_shell_has_setup_menu(self) -> None:
        user = _shell(Config(), role="user")
        admin = _shell(Config(), role="admin", states=step_states({}))
        self.assertEqual([item["href"] for item in user["navigation"]],
                         ["/chat", "/chat#history-list", "/words", "/status", "/password-change", "/logout"])
        self.assertEqual([item["href"] for item in admin["navigation"][:7]],
                         ["/admin", "/admin/model", "/admin/sources", "/admin/data", "/admin/setup/check",
                          "/admin/update", "/admin/setup/publish"])
        self.assertEqual(admin["navigation"][7]["href"], "/admin/users")
        self.assertEqual([item["label"] for item in admin["navigation"][-6:]],
                         [_STRINGS["w2.screen.new_chat"], _STRINGS["UI-MEAN-TITLE"], _STRINGS["UI-STATUS"],
                          _STRINGS["w2.screen.settings"], _STRINGS["UI-HELP"], _STRINGS["UI-LOGOUT"]])
        model_items = [item for item in admin["navigation"] if item.get("current")]
        self.assertEqual([item["href"] for item in model_items if item.get("href") == "/admin/model"], [])
        self.assertEqual(sum(bool(item.get("current")) for item in admin["navigation"]), 0)
        current_model = _shell(Config(), current="/admin/model", role="admin", states=step_states({}))
        self.assertEqual([item["href"] for item in current_model["navigation"] if item.get("current")],
                         ["/admin/model"])
        self.assertIn(_STRINGS["w2.screen.state.open"], admin["navigation"][1]["label"])
        self.assertIn(_STRINGS["w2.screen.state.locked"], admin["navigation"][2]["label"])
        self.assertIn(_STRINGS["UI-SETUP-NOT-READY"], admin["navigation"][2]["title"])
        self.assertTrue(_shell(Config(), current="/admin/sources", role="admin", states=step_states({}))
                        ["navigation"][2]["current"])
        html = render_app_shell(admin, "<h1>Setup</h1>")
        self.assertIn(_STRINGS["UI-SETUP-NOT-READY"], html)
        self.assertNotIn('href="/admin/check"', html)
        self.assertIn('class="menu-toggle"', html)
        self.assertIn(_STRINGS["w2.screen.hide_menu"], html)
        self.assertIn('class="menu-number">1</span>', html)
        self.assertIn('class="menu-state" data-state="open">Open</span>', html)
        self.assertIn('data-state="locked"', html)
        user_html = render_app_shell(user, "<h1>Chat</h1>")
        self.assertIn('class="menu-toggle"', user_html)
        self.assertIn('data-icon="new-chat"', user_html)
        self.assertIn('method="post" action="/logout"', user_html)
        self.assertNotIn('href="/logout"', user_html)
        admin_html = render_app_shell(admin, "<h1>Setup</h1>")
        self.assertIn('method="post" action="/logout"', admin_html)
        self.assertNotIn('href="/logout"', admin_html)

    def test_unpublished_user_gets_a_calm_page_with_sign_out(self) -> None:
        from autorag.engine.publish_state import PublishState
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as folder:
            state = PublishState(Path(folder) / "publish.json")
            app = create_app(Config(), self.auth, self.sessions, self.answers, publish_state=state)
            app.state.bound_port = 8000
            client = TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False,
                                client=("127.0.0.1", 50123))
            self.login(client)
            response = client.get("/chat", headers=self.headers())
            self.assertEqual(response.status_code, 503)
            self.assertIn(_STRINGS["UI-PUBLISH-CLOSED"], response.text)
            self.assertIn('method="post" action="/logout"', response.text)
            self.assertNotIn('class="error-card"', response.text)

    def test_setup_cards_have_step_specific_copy_and_only_the_first_open_action_is_active(self) -> None:
        self.auth.admin = True
        self.login()
        setup = self.client.get("/admin").text
        for key in ("model", "data", "build", "check", "update", "publish"):
            self.assertIn(_STRINGS["w2.screen.card." + key], setup)
        self.assertEqual(setup.count('class="button-link"'), 1)
        self.assertIn('class="secondary" disabled', setup)
        self.assertIn(_STRINGS["w2.screen.first_finish"].format(number=1), setup)
        self.assertIn("1. " + _STRINGS["UI-SETUP-MODEL"], setup)
        self.assertNotIn("1. 1.", setup)

    def test_recorded_publication_does_not_hide_reopened_earlier_steps(self) -> None:
        states = step_states({"publish": {"done": True}})
        self.assertEqual(states[-1]["state"], "locked")
        self.assertEqual(states[-1]["reason"], "UI-SETUP-NOT-READY")

    def test_chat_has_single_menu_actions_full_width_composer_and_no_empty_document_search(self) -> None:
        self.auth.admin = True
        self.login()
        page = self.client.get("/chat").text
        self.assertEqual(page.count('class="menu-name">{}</span>'.format(_STRINGS["w2.screen.new_chat"])), 1)
        self.assertEqual(page.count('class="menu-name">{}</span>'.format(_STRINGS["UI-LOGOUT"])), 1)
        self.assertIn('class="composer"', page)
        self.assertIn('<label for="question">{}</label>'.format(_STRINGS["UI-QUESTION"]), page)
        self.assertNotIn('name="search_documents"', page)

    def test_chat_offers_document_search_only_when_the_source_reports_documents(self) -> None:
        from types import SimpleNamespace

        app = create_app(Config(), self.auth, self.sessions, self.answers,
                         sources=SimpleNamespace(pdf_resources=lambda: [("doc", "guide.pdf")]))
        app.state.bound_port = 8000
        client = TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False,
                            client=("127.0.0.1", 50124))
        client.get("/login")
        client.post("/login", data={"username": "alice", "password": "correct password",
                                     "csrf_token": client.cookies["csrf"]}, headers=self.headers())
        self.assertIn('name="search_documents"', client.get("/chat").text)

    def test_app_title_comes_from_the_existing_catalogue_setting(self) -> None:
        self.assertEqual(_shell(Config())["app_title"], _STRINGS["UI-APP-TITLE"])
        self.assertEqual(_STRINGS["UI-APP-TITLE"], "Heronix")

    def test_setup_copy_leads_with_ai_and_uses_demo_step_names(self) -> None:
        self.assertTrue(_SETTINGS["ai"]["answers_questions"]["default"])
        self.assertTrue(_SETTINGS["ai"]["answers_questions"]["recommended"])
        self.assertEqual(_STRINGS["UI-SETUP-MODEL"], "Choose the AI")
        self.assertEqual(_STRINGS["UI-SETUP-DATA"], "Connect your data")
        self.assertEqual(_STRINGS["UI-SETUP-BUILD"], "Build the knowledge")
        self.assertEqual(_STRINGS["UI-SETUP-UPDATE"], "Plan the updates")
        self.assertNotIn("chat also works without it", _STRINGS["UI-SETUP-MODEL-HELP"].lower())
        self.assertNotIn("answers without the AI", _STRINGS["UI-ADMIN-PROFILE-USED-SLOW"])

    def test_user_is_refused_by_server_on_admin_and_non_user_addresses(self) -> None:
        self.login()
        for path in ("/admin", "/admin/model", "/status", "/help", "/login", "/first-run"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 403)
                self.assertIn('aria-label="Main navigation"', response.text)
        self.assertEqual(self.client.get("/chat").status_code, 200)

    def test_user_can_stop_ai_and_unknown_addresses_keep_user_frame(self) -> None:
        self.login()
        stopped = self.client.post("/ai/without", data={"csrf_token": self.client.cookies["csrf"]}, headers=self.headers())
        self.assertEqual(stopped.status_code, 204)
        missing = self.client.get("/not-an-app-address")
        self.assertEqual(missing.status_code, 404)
        self.assertIn(_STRINGS["w2.screen.new_chat"], missing.text)

    def test_admin_unknown_address_keeps_live_setup_menu(self) -> None:
        self.auth.admin = True
        self.login()
        missing = self.client.get("/not-an-app-address")
        self.assertEqual(missing.status_code, 404)
        self.assertIn("1. Choose the AI", missing.text)
        self.assertIn("6. Users and publish", missing.text)

    def test_admin_host_refusal_keeps_live_setup_menu(self) -> None:
        self.auth.admin = True
        self.login()
        refused = self.client.get("/chat", headers={"Host": "evil.test"})
        self.assertEqual(refused.status_code, 400)
        self.assertIn("1. Choose the AI", refused.text)

    def test_admin_state_facts_are_lazy_and_static_has_no_frame_cost(self) -> None:
        self.auth.admin = True
        self.login()
        with mock.patch("autorag.ui.server._step_facts", wraps=_step_facts) as facts:
            before_static = time.perf_counter()
            static = self.client.get("/static/app.css")
            static_ms = (time.perf_counter() - before_static) * 1000
            self.assertEqual(static.status_code, 200)
            facts.assert_not_called()
            polled = self.client.get("/admin/model", headers={"HX-Request": "true"})
            self.assertEqual(polled.status_code, 200)
            facts.assert_not_called()
            before_admin = time.perf_counter()
            page = self.client.get("/admin")
            admin_ms = (time.perf_counter() - before_admin) * 1000
            self.assertEqual(page.status_code, 200)
            self.assertGreater(facts.call_count, 0)
            print("admin frame timing: static {:.2f} ms; poll excluded; admin {:.2f} ms".format(static_ms, admin_ms))

    def test_user_route_access_uses_endpoint_ownership_markers(self) -> None:
        expected = {("GET", "/"): True, ("GET", "/chat"): True, ("GET", "/first-run"): False,
                    ("GET", "/help"): False, ("GET", "/login"): False, ("GET", "/logout"): True,
                    ("GET", "/password-change"): True, ("GET", "/status"): False,
                    ("GET", "/wording"): True, ("GET", "/words"): True,
                    ("POST", "/ai/without"): True, ("POST", "/ask"): True,
                    ("POST", "/first-run"): False, ("POST", "/login"): False,
                    ("POST", "/logout"): True, ("POST", "/password-change"): True,
                    ("POST", "/words/forget"): True}
        routes = {(method, route.path): route.endpoint for route in self.client.app.routes
                  for method in getattr(route, "methods", ())}
        for address, permitted in expected.items():
            with self.subTest(address=address):
                self.assertEqual(getattr(routes[address], "user_access", False), permitted)
        self.login()
        self.assertEqual(self.client.get("/words").status_code, 200)
        self.assertEqual(self.client.get("/status").status_code, 403)
        self.assertEqual(self.client.get("/not-an-app-address").status_code, 404)

    def test_signed_out_addresses_redirect_and_admin_sign_in_lands_on_setup(self) -> None:
        for path in ("/", "/chat", "/admin", "/admin/model", "/help", "/status", "/words", "/logout"):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path, follow_redirects=False).headers.get("location"), "/login")
        self.assertEqual(self.client.get("/login").status_code, 200)
        self.assertEqual(self.client.get("/wording").status_code, 204)
        self.auth.admin = True
        self.client.get("/login")
        result = self.client.post("/login", data={"username": "alice", "password": "correct password",
                                                   "csrf_token": self.client.cookies["csrf"]}, headers=self.headers())
        self.assertEqual(result.headers.get("location"), "/admin")
        page = self.client.get("/chat")
        self.assertEqual(page.status_code, 200)
        self.assertIn(_STRINGS["w2.screen.state.open"], page.text)
        self.assertIn(_STRINGS["UI-HELP"], page.text)
        self.assertEqual(self.client.get("/status").status_code, 200)
        self.assertEqual(self.client.get("/help").status_code, 200)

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

    def test_chat_exposes_document_search_choice_and_passes_only_the_explicit_choice(self) -> None:
        from types import SimpleNamespace

        documents = SimpleNamespace(pdf_resources=lambda: ({"name": "manual.pdf"},))
        self.app = create_app(Config(), self.auth, self.sessions, self.answers, sources=documents)
        self.app.state.bound_port = 8000
        self.client = TestClient(self.app, base_url="http://127.0.0.1:8000", follow_redirects=False,
                                 client=("127.0.0.1", 50123))
        self.login()
        page = self.client.get("/chat")
        self.assertIn('name="search_documents"', page.text)
        csrf = self.client.cookies["csrf"]
        selected = self.client.post("/ask", data={"question": "manual wording", "search_documents": "1",
                                                   "csrf_token": csrf}, headers=self.headers())
        self.assertEqual(selected.status_code, 200)
        self.assertEqual(self.answers.document_search_requests, [True])
        self.assertIn(_STRINGS["w2.screen.my_chats"], selected.text)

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

    def test_notes_follow_the_released_number_on_chat_reload_and_history(self) -> None:
        self.login()
        long_name = "Quarterly regional distribution measure " * 10
        notes = tuple("Check {} {} before using this number.".format(long_name, index)
                      for index in range(1, 6))
        self.answers.answer = {"text": "Long named measure: 742", "note_texts": notes + (notes[0],),
                               "answer_notes": ("note identity",)}
        result = self._ask_htmx("how many").text
        self.assertIn('<span class="number-value">742</span>', result)
        self.assertIn(_STRINGS["UI-ANSWER-NOTES"], result)
        for note in notes:
            self.assertIn(note, result)
        article = result.split("<article>", 1)[1].split("</article>", 1)[0]
        self.assertEqual(article.count(notes[0]), 1)
        self.assertLess(article.index("number-value"), article.index(_STRINGS["UI-ANSWER-NOTES"]))
        self.assertNotIn("<details", article.replace(_PATH_LINE_ONLY, ""))
        conversation_id = re.search(r'id="conversation-id"[^>]*value="([^"]+)"', result).group(1)
        reloaded = self.client.get("/chat", params={"conversation_id": conversation_id}).text
        self.assertIn(notes[-1], reloaded)

    def test_notes_are_escaped_and_refusal_notes_are_visible_outside_the_foldout(self) -> None:
        self.login()
        hostile = "Verify <img src=x onerror=alert(1)> before use."
        self.answers.answer = {"text": "Not available", "message_id": "MSG-X-01", "note_texts": (hostile,),
                               "answer_notes": ("note identity",)}
        page = self._ask_htmx("why").text
        self.assertIn("Verify &lt;img src=x onerror=alert(1)&gt; before use.", page)
        self.assertNotIn("<img src=x", page)
        article = page.split("<article>", 1)[1].split("</article>", 1)[0]
        self.assertLess(article.index(_STRINGS["UI-PLEASE-NOTE"]), article.index('<details class="for-it"'))
        self.assertNotIn(_STRINGS["UI-ANSWER-NOTES"], article)  # a refusal has no number to have notes for

    def test_notes_show_under_a_table_answer_of_a_breakdown(self) -> None:
        self.login()
        note = "These groups have entries only for part of the period: Site B."
        self.answers.answer = {"text": "Site A: 12\nSite B: 34", "note_texts": (note,)}
        article = self._ask_htmx("by site").text.split("<article>", 1)[1].split("</article>", 1)[0]
        self.assertIn('class="answer-table"', article)
        self.assertLess(article.index("answer-table"), article.index(note))

    def test_a_saved_answer_with_notes_is_plain_data_and_shows_again(self) -> None:
        self.login()
        note = "The newest day has no rows for 2 accounts."
        self.answers.answer = {"text": "amount: 12", "note_texts": (note,), "answer_notes": (object(),)}
        created = self._ask_htmx("how many").text
        ident = re.search(r'id="conversation-id"[^>]*value="([^"]+)"', created).group(1)
        history = self.app.state.history
        saved = history.owned("alice", ident).turns[0].answer
        self.assertNotIn("answer_notes", saved)  # the engine's note objects are never saved or shown
        read_back = json.loads(json.dumps(saved))  # written and read: only finished sentences and plain values
        history.items[ident].turns[0].answer = read_back
        page = self.client.get("/chat", params={"conversation_id": ident}).text
        self.assertIn(note, page)

    def test_answer_is_shown_at_once_and_its_text_follows(self) -> None:
        self.login()
        self.answers.answer = {"text": "amount: 4", "release_id": "rel-1"}
        self.answers.wording_waits = lambda release_id, principal: True
        self.answers.word = lambda principal, release_id: "Four is what was counted."
        created = self._ask_htmx("how many").text
        self.assertIn('hx-get="/wording?conversation_id=', created)
        self.assertNotIn("Four is what was counted.", created)
        address = re.search(r'hx-get="([^"]+)"', created.split('class="ai-result-wording"')[1]).group(1).replace("&amp;", "&")
        self.assertIn("Four is what was counted.", self.client.get(address).text)
        self.assertEqual(self.client.get(address).text, "<div></div>")

    def test_next_question_ends_an_unfinished_text(self) -> None:
        self.login()
        self.answers.answer = {"text": "amount: 4", "release_id": "rel-1"}
        self.answers.wording_waits = lambda release_id, principal: True
        self.answers.word = lambda principal, release_id: "late"
        created = self._ask_htmx("first").text
        ident = re.search(r'id="conversation-id"[^>]*value="([^"]+)"', created).group(1)
        self.answers.answer = {"text": "amount: 5", "release_id": "rel-2"}
        self.answers.wording_waits = lambda release_id, principal: False
        self.client.post("/ask", data={"question": "second", "conversation_id": ident,
                                       "csrf_token": self.client.cookies["csrf"]}, headers=self.headers())
        self.assertEqual(self.client.get("/wording", params={"conversation_id": ident, "release_id": "rel-1"}).text,
                         "<div></div>")

    def test_changed_rights_hide_both_number_and_its_notes(self) -> None:
        self.login()
        self.answers.answer = {"text": "Restricted amount: 987", "note_texts": ("Restricted note sentence.",)}
        csrf = self.client.cookies["csrf"]
        created = self.client.post("/ask", data={"question": "first", "csrf_token": csrf}, headers=self.headers())
        found = re.search(r'id="conversation-id"[^>]*value="([^"]+)"', created.text)
        self.assertIsNotNone(found)
        self.assertIn("Restricted note sentence.", created.text)
        self.answers.allow_release = False
        page = self.client.get("/chat", params={"conversation_id": found.group(1)}).text
        self.assertNotIn("Restricted amount", page)
        self.assertNotIn("Restricted note sentence.", page)

    def test_old_saved_answer_without_note_fields_still_opens(self) -> None:
        self.login()
        created = self._ask_htmx("legacy").text
        found = re.search(r'id="conversation-id"[^>]*value="([^"]+)"', created)
        self.assertIsNotNone(found)
        conversation_id = found.group(1)
        turn = self.app.state.history.owned("alice", conversation_id).turns[0]
        turn.answer = {"text": "Legacy value: 12", "sources": [], "period": "", "reading_time": "", "steps": ""}
        page = self.client.get("/chat", params={"conversation_id": conversation_id}).text
        self.assertIn('<span class="number-value">12</span>', page)
        self.assertNotIn(_STRINGS["UI-ANSWER-NOTES"], page)

    def test_half_open_periods_show_the_last_counted_day_in_answer_and_sources(self) -> None:
        self.login()
        self.answers.answer = {"text": "amount: 4", "period": ["2025-03-31", "2025-04-01"],
                               "source_lines": [SourceLine("amount", "warehouse", ("table",),
                                                            "2025-03-31", "", "")]}
        page = self._ask_htmx("how many").text
        self.assertIn("31 Mar 2025", page)
        self.assertNotIn("1 Apr 2025", page)
        self.assertNotIn("31 Mar 2025 - 31 Mar 2025", page)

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

    def test_logout_still_holds_when_the_clock_has_moved(self) -> None:
        copied = self.login()
        other = TestClient(self.app, base_url="http://localhost:8000", follow_redirects=False)
        self.login(other)
        self.client.post("/logout", data={"csrf_token": self.client.cookies["csrf"]}, headers=self.headers())
        later = time.time() + 5
        with mock.patch("time.time", return_value=later):
            self.client.cookies.set("session", copied, domain="127.0.0.1", path="/")
            self.assertEqual(self.client.get("/chat").headers["location"], "/login")
            self.assertEqual(other.get("/chat", headers={"Host": "localhost:8000"}).status_code, 200)

    def test_logout_with_the_real_session_class_refuses_only_the_copied_session(self) -> None:
        svc = ConfigService()
        codec = SessionTokenCodec(b"k" * 32, svc.load(), config_service=svc)

        class RealSessions(Auth):
            def sign_in(self, principal_id: str, password: str) -> str:
                return codec.issue(principal_id, 1)

            def validate(self, token: str, *, for_password_change: bool = False) -> object:
                return codec.verify(token, current_generation=1)

        app = create_app(Config(), RealSessions(), codec, Answers())
        app.state.bound_port = 8000
        first = TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False)
        second = TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False)
        copied, kept = self.login(first), self.login(second)
        self.assertNotEqual(copied, kept)
        first.post("/logout", data={"csrf_token": first.cookies["csrf"]}, headers=self.headers())
        first.cookies.set("session", copied, domain="127.0.0.1", path="/")
        self.assertEqual(first.get("/chat").headers["location"], "/login")
        self.assertEqual(second.get("/chat").status_code, 200)

    def test_user_words_page_and_forget_are_limited_to_the_persons_rows(self) -> None:
        calls: list[tuple[Any, ...]] = []

        def meanings_call(name: str, *args: Any) -> Any:
            calls.append((name, *args))
            if name == "unseen":
                return 3
            return [{"id": 7, "phrase": "<takings>", "means": "Total", "state": "in_use"}] if name == "saved" else True

        self.answers.meanings_call = meanings_call  # type: ignore[attr-defined]
        self.login()
        page = self.client.get("/words").text
        self.assertIn("&lt;takings&gt;", page)
        self.assertIn(_STRINGS["UI-MEAN-STATE-in_use"] if "UI-MEAN-STATE-in_use" in _STRINGS else "In use.", page)
        sent = self.client.post("/words/forget", data={"id": "7", "csrf_token": self.client.cookies["csrf"]},
                                headers=self.headers())
        self.assertEqual(sent.status_code, 303)
        self.assertEqual(calls[-1], ("forget", "alice", 7))
        self.assertIn("3 entries you can no longer see: forget them", page)
        self.client.post("/words/forget", data={"id": "unseen", "csrf_token": self.client.cookies["csrf"]},
                         headers=self.headers())
        self.assertEqual(calls[-1], ("forget_unseen", "alice"))

    def test_every_authenticated_route_rejects_a_saved_cookie_after_logout_with_real_sessions(self) -> None:
        svc = ConfigService()
        codec = SessionTokenCodec(b"k" * 32, svc.load(), config_service=svc)

        class RealSessions(Auth):
            def sign_in(self, principal_id: str, password: str) -> str:
                return codec.issue(principal_id, 1)

            def validate(self, token: str, *, for_password_change: bool = False) -> object:
                return codec.verify(token, current_generation=1)

            def change_password_with_token(self, token: str, old_password: str, new_password: str) -> None:
                self.changed = getattr(self, "changed", 0) + 1

        real_auth = RealSessions()
        app = create_app(Config(), real_auth, codec, Answers())
        app.state.bound_port = 8000
        expected_routes = {
            ("GET", "/first-run"), ("POST", "/first-run"), ("GET", "/login"), ("POST", "/login"),
            ("GET", "/password-change"), ("POST", "/password-change"), ("GET", "/logout"), ("POST", "/logout"),
            ("GET", "/chat"), ("POST", "/ask"), ("GET", "/status"), ("POST", "/ai/without"), ("GET", "/help"), ("GET", "/wording"),
            ("GET", "/words"), ("POST", "/words/forget"),
            ("POST", "/chat/rename"), ("POST", "/chat/delete"), ("POST", "/feedback"),
        }
        admin_posts = ("/admin/users/first", "/admin/users/create", "/admin/users/reset", "/admin/users/block", "/admin/users/import",
                       "/admin/roles/create", "/admin/rights", "/admin/data/confirm", "/admin/data/column",
                       "/admin/data/recommended", "/admin/data/figures/decide", "/admin/data/figures/all",
                       "/admin/data/figures/change", "/admin/data/binding", "/admin/data/link", "/admin/data/way", "/admin/data/complete", "/admin/update/run",
                       "/admin/update/schedule", "/admin/update/changes", "/admin/update/missing", "/admin/update/missing-rows", "/admin/model/folder", "/admin/model/test", "/admin/model/settings", "/admin/model/sql-server",
                       "/admin/understood/ai-columns", "/admin/understood/answer", "/admin/understood/change", "/admin/understood/learn", "/admin/understood/pause", "/admin/understood/sums", "/admin/understood/names",
                       "/admin/understood/take-back", "/admin/understood/pair", "/admin/understood/share",
                       "/admin/understood/unpublish", "/admin/setup/check", "/admin/setup/own-number",
                       "/admin/model/answers",
                       "/admin/report-rules/add", "/admin/report-rules/answer", "/admin/report-rules/publish",
                       "/admin/metadata-list/upload", "/admin/metadata-list/decide",
                       *("/admin/build-review/" + name for name in ("answer", "batch", "rows", "private", "finish", "publish", "retry", "use-anyway", "kept")))
        core = "/admin/core-settings"
        admin_posts += tuple(core + tail for tail in ("/group/{group}", "/reset", "/confirm", "/instructions", "/import"))
        admin_gets = ("/admin", "/admin/users", "/admin/data", "/admin/update", "/admin/update/status", "/admin/model",
                      "/admin/understood", "/admin/setup/check", "/admin/setup/publish",
                      "/admin/build-review", "/admin/build-review/private", "/admin/chat-feedback",
                      "/admin/report-rules", "/admin/report-rules/add",
                      "/admin/metadata-list", "/admin/metadata-list/export.csv", "/admin/metadata-list/export.xlsx")
        admin_gets += tuple(core + tail for tail in ("", "/group/{group}", "/instructions", "/file", "/export"))
        expected_routes |= {("GET", "/"), *(("GET", path) for path in admin_gets), *(("POST", path) for path in admin_posts)}
        actual_routes = {(method, route.path) for route in app.routes if getattr(route, "methods", None)
                         for method in route.methods - {"HEAD", "OPTIONS"}}
        self.assertEqual(actual_routes, expected_routes)
        client = TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False, client=("127.0.0.1", 50123))
        saved_session = self.login(client)
        saved_csrf = client.cookies["csrf"]
        client.post("/logout", data={"csrf_token": saved_csrf}, headers=self.headers())
        routes = (
            ("GET", "/chat", None), ("GET", "/status", None), ("GET", "/wording", None),
            ("GET", "/password-change", None), ("GET", "/words", None), ("POST", "/words/forget", {"id": "1"}),
            ("POST", "/ask", {"question": "x"}), ("POST", "/ai/without", {}),
            ("POST", "/chat/rename", {}), ("POST", "/chat/delete", {}), ("POST", "/feedback", {}),
            ("POST", "/password-change", {"current_password": "old", "password": "new", "confirm": "new"}),
            ("GET", "/logout", None), ("POST", "/logout", {}),
            ("GET", "/", None), *(("GET", path, None) for path in admin_gets), *(("POST", path, {}) for path in admin_posts),
        )
        for method, path, fields in routes:
            with self.subTest(method=method, path=path):
                client.cookies.set("session", saved_session, domain="127.0.0.1", path="/")
                client.cookies.set("csrf", saved_csrf, domain="127.0.0.1", path="/")
                data = None if fields is None else {**fields, "csrf_token": saved_csrf}
                result = client.request(method, path, data=data, headers=self.headers())
                self.assertIn(result.status_code, (204, 303))
                self.assertEqual(result.headers.get("location", "/login"), "/login")
                self.assertEqual(getattr(real_auth, "changed", 0), 0)

    def test_network_guard_stop_uses_its_fixed_card_without_inner_details(self) -> None:
        self.login()
        self.answers.ask = mock.Mock(side_effect=EgressBlockedError("secret address and policy detail"))
        expected = _STRINGS["UI-SAFETY-STOPPED"]
        for htmx in (False, True):
            result = self.client.post("/ask", data={"question": "x", "csrf_token": self.client.cookies["csrf"]},
                                      headers={**self.headers(), **({"HX-Request": "true"} if htmx else {})})
            self.assertEqual(result.status_code, 503)
            self.assertIn('class="safety-stop card" role="alert"', result.text)
            self.assertIn(expected, result.text)
            self.assertNotIn("secret address", result.text)
            self.assertNotIn(_STRINGS["UI-ERROR-NEXT-GENERIC"], result.text)
            self.assertNotIn("data-copy-details", result.text)

    def test_transcript_rechecks_all_turns_when_rights_epoch_changes(self) -> None:
        self.login()
        first = self.client.post("/ask", data={"question": "first turn", "csrf_token": self.client.cookies["csrf"]},
                                 headers=self.headers())
        ident = re.search(r'id="conversation-id"[^>]*value="([^"]+)"', first.text).group(1)
        second = self.client.post("/ask", data={"question": "second turn", "conversation_id": ident,
                                                "csrf_token": self.client.cookies["csrf"]}, headers=self.headers())
        self.assertEqual(second.status_code, 200)
        seen: list[str] = []
        original = self.answers.can_release

        def changing(principal_id: str, answer: object) -> bool:
            seen.append(str(answer.get("text", "")))
            allowed = original(principal_id, answer)
            if len(seen) == 1:
                self.answers.rights_version += 1
            return allowed

        self.answers.can_release = changing
        page = self.client.get("/chat", params={"conversation_id": ident})
        self.assertEqual(len(seen), 4)
        self.assertIn("first turn", page.text)
        self.assertIn("second turn", page.text)

    def test_transcript_stays_refused_if_rights_keep_changing_during_all_checks(self) -> None:
        self.login()
        first = self.client.post("/ask", data={"question": "sensitive first", "csrf_token": self.client.cookies["csrf"]},
                                 headers=self.headers())
        ident = re.search(r'id="conversation-id"[^>]*value="([^"]+)"', first.text).group(1)
        self.client.post("/ask", data={"question": "sensitive second", "conversation_id": ident,
                                      "csrf_token": self.client.cookies["csrf"]}, headers=self.headers())
        self.answers.can_release = lambda principal_id, answer: (setattr(self.answers, "rights_version",
                                                                           self.answers.rights_version + 1) or True)
        page = self.client.get("/chat", params={"conversation_id": ident})
        self.assertNotIn("<script>alert(1)</script>", page.text)
        self.assertEqual(page.text.count(_STRINGS["UI-ANSWER-NO-LONGER-AVAILABLE"]), 2)

    def test_a_page_without_one_rights_state_is_refused_not_shown(self) -> None:
        self.login()
        first = self.client.post("/ask", data={"question": "one", "csrf_token": self.client.cookies["csrf"]},
                                 headers=self.headers())
        ident = re.search(r'id="conversation-id"[^>]*value="([^"]+)"', first.text).group(1)
        for name, value in (("rights_epoch", None), ("coordination_lock", None), ("rights_epoch", lambda: None),
                            ("coordination_lock", lambda: None)):
            with self.subTest(name=name, value=value):
                setattr(self.answers, name, value)
                page = self.client.get("/chat", params={"conversation_id": ident}).text
                self.assertNotIn("&lt;script&gt;alert(1)", page)
                self.assertIn(_STRINGS["UI-ANSWER-NO-LONGER-AVAILABLE"], page)
                delattr(self.answers, name)

    def test_a_held_rights_lock_does_not_stop_other_pages(self) -> None:
        async def scenario() -> None:
            transport = httpx.ASGITransport(app=self.app)
            first = httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000")
            second = httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000")
            headers = self.headers()
            await first.get("/login", headers=headers)
            await first.post("/login", data={"username": "alice", "password": "correct password",
                                             "csrf_token": first.cookies["csrf"]}, headers=headers)
            asked = await first.post("/ask", data={"question": "one", "csrf_token": first.cookies["csrf"]}, headers=headers)
            ident = re.search(r'id="conversation-id"[^>]*value="([^"]+)"', asked.text).group(1)
            held = threading.Event()

            def hold() -> None:
                with self.answers.rights_lock:
                    held.set()
                    time.sleep(1.0)

            holder = threading.Thread(target=hold)
            holder.start()
            held.wait(5)
            started = time.perf_counter()  # before the waiting page starts: a frozen server must count
            waiting = asyncio.create_task(first.get("/chat", params={"conversation_id": ident}))
            await asyncio.sleep(0.05)
            other = await second.get("/login", headers=headers)
            elapsed = time.perf_counter() - started
            self.assertEqual(other.status_code, 200)
            self.assertLess(elapsed, 0.5)
            self.assertEqual((await waiting).status_code, 200)
            holder.join()
            await first.aclose()
            await second.aclose()

        asyncio.run(scenario())

    def test_reading_time_uses_period_style_and_mobile_history_wraps(self) -> None:
        from autorag.ui.server import _local_time

        self.assertEqual(_local_time(Config(), "2026-12-24T06:36:00"), "24 Dec 2026, 06:36")

        class OtherMonths(Config):  # OWN-27: the month names are a text, not code
            def get_message(self, key: str, **values: object) -> str:
                return "m1 m2 m3 m4 m5 m6 m7 m8 m9 m10 m11 m12" if key == "UI-MONTHS" else super().get_message(key, **values)

        self.assertEqual(_local_time(OtherMonths(), "2026-12-24T06:36:00"), "24 m12 2026, 06:36")
        css = (_UI / "static" / "chat.css").read_text(encoding="utf-8")
        mobile = css.split("@media (max-width: 44rem)", 1)[1]
        self.assertRegex(mobile, r"#history-list\s*\{[^}]*flex-wrap:\s*wrap")
        self.assertNotIn("overflow-x", mobile)

    def test_the_period_names_the_last_included_day_for_a_month_a_year_and_one_day(self) -> None:
        self.login()
        for period, shown, last in ((("2025-03-01", "2025-04-01"), "1 Mar 2025 - 31 Mar 2025", "2025-03-31"),
                                    (("2025-01-01", "2026-01-01"), "1 Jan 2025 - 31 Dec 2025", "2025-12-31"),
                                    (("2024-02-28", "2024-03-01"), "28 Feb 2024 - 29 Feb 2024", "2024-02-29"),
                                    (("2025-03-05", "2025-03-06"), "5 Mar 2025", "2025-03-05")):
            with self.subTest(period=period):
                self.answers.answer = {"text": "things: 7", "period": period}
                page = self._ask_htmx("how many").text
                self.assertIn("<dd>{}</dd>".format(shown), page.split("<article>")[-1])
                self.assertEqual(included_days(*period)[1], last)

    def test_numbers_get_thousands_separators_and_times_are_readable(self) -> None:
        self.login()
        self.answers.answer = {"text": "things: 52786", "amounts": ["things"], "reading_time": "2026-12-24T01:50:51+00:00"}
        page = self._ask_htmx("how many").text
        self.assertIn('<span class="number-value">52,786</span>', page)
        self.assertRegex(page, r"<dd>24 Dec 2026, \d\d:\d\d</dd>")
        self.assertNotIn("T01:50:51", page)
        for raw_text, shown in (("things: -1234567.5", "-1,234,567.5"), ("share: 15.3879", "15.3879"), ("n: 999", "999")):
            self.answers.answer = {"text": raw_text, "amounts": [raw_text.split(":")[0]]}
            self.assertIn('<span class="number-value">{}</span>'.format(shown), self._ask_htmx("how many").text)

    def test_a_value_that_is_not_an_amount_is_never_grouped(self) -> None:
        self.login()
        for answer in ({"text": "newest year: 2025"}, {"text": "newest year: 2025", "amounts": ["things"]},
                       {"text": "newest year: 2025\nthings: 52786", "amounts": ["things"]}):
            self.answers.answer = answer
            page = self._ask_htmx("which").text
            self.assertIn(">2025<", page)
            self.assertNotIn("2,025", page)
        self.assertIn(">52,786<", page)
        for formula, amount in (("SUM(units)", True), ("COUNT(*)", True), ("COUNT(DISTINCT depot_id)", True),
                                ("SUM(charge) / SUM(units)", True), ("units", True), ("MAX(ship_year)", False),
                                ("MIN(item_id)", False), ("SUM(depot_id)", False), ("depot_id", False), ("SUM((", False)):
            with self.subTest(formula=formula):
                self.assertIs(is_amount(formula, ["depot_id"]), amount)

    def test_a_server_fault_shows_a_card_that_does_not_blame_sign_in(self) -> None:
        self.login()
        self.answers.fail = True
        for htmx in (True, False):
            headers = {**self.headers(), **({"HX-Request": "true"} if htmx else {})}
            result = self.client.post("/ask", data={"question": "x", "csrf_token": self.client.cookies["csrf"]}, headers=headers)
            self.assertEqual(result.status_code, 500)
            self.assertIn('class="error-card" role="alert"', result.text)
            self.assertIn(_STRINGS["UI-ERROR-WHY-SERVER"], result.text)
            self.assertNotIn(_STRINGS["UI-ERROR-WHY-GENERIC"], result.text)
            self.assertEqual(not htmx, 'aria-label="Main navigation"><a href="/chat" aria-label="New conversation" title="New conversation" aria-current="page"' in result.text)

    def test_a_failed_question_leaves_no_empty_conversation_in_the_list(self) -> None:
        self.login()
        self.answers.fail = True
        self._ask_htmx("broken")
        self.assertNotIn('<ul id="history-list"></ul>', self.client.get("/chat").text)

    def test_a_fault_outside_the_answer_call_is_a_card_too(self) -> None:
        self.login()
        with mock.patch.object(self.app.state.history, "for_principal", side_effect=RuntimeError("inner secret")):
            result = self.client.get("/chat")
        self.assertEqual(result.status_code, 500)
        self.assertIn('class="error-card"', result.text)
        self.assertNotIn("inner secret", result.text)

    def test_after_a_password_change_the_sign_in_page_says_why(self) -> None:
        self.login()
        token = self.client.cookies["csrf"]
        fields = {"csrf_token": token, "current_password": "old", "password": "new", "confirm": "new"}
        with mock.patch.object(self.auth, "change_password_with_token",
                               side_effect=lambda *args: setattr(self.auth, "generation", 2)):
            changed = self.client.post("/password-change", data=fields, headers=self.headers())
        self.assertEqual(changed.headers["location"], "/login?notice=password-changed")
        self.assertIn(_STRINGS["UI-PASSWORD-CHANGED"], self.client.get(changed.headers["location"]).text)
        self.assertNotIn(_STRINGS["UI-PASSWORD-CHANGED"], self.client.get("/login").text)

    def test_status_unknown_without_provider_and_uses_injected_provider(self) -> None:
        self.auth.admin = True
        self.login()
        unknown = self.client.get("/status")
        self.assertIn("Unknown", unknown.text)
        self.assertNotIn("Ready", unknown.text)
        provider_auth = Auth()
        provider_auth.admin = True
        app = create_app(Config(), provider_auth, Sessions(), Answers(), Status())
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

    def test_an_offered_reading_longer_than_the_question_limit_can_be_pressed(self) -> None:
        self.login()
        reading = "the number of rows, " * 15  # longer than a person may write, and offered by the app itself
        reading = reading.strip()
        self.answers.answer = {"text": "Is this what you mean?", "choices": [reading], "sources": [], "period": "",
                               "reading_time": "", "steps": ""}
        first = self._ask_htmx("show it").text
        ident = re.search(r'name="conversation_id" value="([^"]+)"', first).group(1)
        csrf = self.client.cookies["csrf"]
        pressed = self.client.post("/ask", data={"question": reading, "conversation_id": ident, "csrf_token": csrf},
                                   headers=self.headers())
        other = self.client.post("/ask", data={"question": reading + " x", "conversation_id": ident, "csrf_token": csrf},
                                 headers=self.headers())
        self.assertEqual(pressed.status_code, 200)
        self.assertEqual(other.status_code, 413)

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

    def _ask_htmx(self, question: str) -> httpx.Response:
        return self.client.post("/ask", data={"question": question, "csrf_token": self.client.cookies["csrf"]},
                                headers={**self.headers(), "HX-Request": "true"})

    def test_persistent_chat_reopens_with_active_release_service_and_feedback_is_hidden_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            auth = Auth()
            auth.db_path = Path(folder) / "auth.sqlite3"
            auth._busy_sec = 10
            answers = Answers()
            answers.answer = {"text": "Saved answer", "period": "2026-12-29", "release_id": "test-release"}
            app = create_app(Config(), auth, Sessions(), answers)
            app.state.bound_port = 8000
            client = TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False,
                                client=("127.0.0.1", 50124))
            self.login(client)
            created = client.post("/ask", data={"question": "Persist this question", "csrf_token": client.cookies["csrf"]},
                                  headers=self.headers())
            self.assertIn("Saved answer", created.text)
            ident = re.search(r'id="conversation-id"[^>]*value="([^"]+)"', created.text).group(1)
            csrf = client.cookies["csrf"]
            rated = client.post("/feedback", data={"conversation_id": ident, "ordinal": "1", "vote": "up",
                                                   "note": "Useful", "csrf_token": csrf}, headers=self.headers())
            self.assertEqual(rated.status_code, 303)
            app_after_restart = create_app(Config(), auth, Sessions(), answers)
            app_after_restart.state.bound_port = 8000
            reopened = TestClient(app_after_restart, base_url="http://127.0.0.1:8000", follow_redirects=False,
                                  client=("127.0.0.1", 50125))
            self.login(reopened)
            page = reopened.get("/chat", params={"conversation_id": ident})
            self.assertIn("Persist this question", page.text)
            self.assertIn("Saved answer", page.text)
            self.assertIn("Useful", page.text)
            self.assertIn("2026", page.text)
            self.assertIn('action="/chat/delete"', reopened.get("/chat").text)
            renamed = reopened.post("/chat/rename", data={"conversation_id": ident, "title": "A named chat",
                                                           "csrf_token": reopened.cookies["csrf"]}, headers=self.headers())
            self.assertEqual(renamed.status_code, 303)
            self.assertIn("A named chat", reopened.get("/chat").text)
            auth.admin = True
            self.login(reopened)
            admin = reopened.get("/admin/chat-feedback")
            self.assertIn("administrator viewing is off", admin.text)
            self.assertNotIn("Persist this question", admin.text)
            answers.private_text = str.upper  # stands for the app's privacy filter
            with mock.patch.dict(_SETTINGS, {"chat_history": {"max_turns": 500, "retention_days": 365,
                                                              "feedback_admin_visible": True}}):
                self.assertNotIn("USEFUL", reopened.get("/admin/chat-feedback").text)  # sent while viewing was off
                self.login(reopened)
                reopened.post("/feedback", data={"conversation_id": ident, "ordinal": "1", "vote": "down", "note": "Seen now",
                                                 "csrf_token": reopened.cookies["csrf"]}, headers=self.headers())
                shown = reopened.get("/admin/chat-feedback").text
                self.assertIn("SEEN NOW", shown)
                self.assertIn("PERSIST THIS QUESTION", shown)
            deleted = reopened.post("/chat/delete", data={"conversation_id": ident,
                                                            "csrf_token": reopened.cookies["csrf"]}, headers=self.headers())
            self.assertEqual(deleted.status_code, 303)
            self.assertIsNone(app_after_restart.state.history.owned("alice", ident))

    def test_a_question_back_is_not_an_answer_and_has_no_empty_fields(self) -> None:
        self.login()
        self.answers.answer = {"text": "Which one do you mean?", "choices": ["First one", "Second one"], "sources": [],
                               "period": "", "reading_time": "", "steps": ""}
        page = self._ask_htmx("show it").text
        for absent in (">Answer<", "Period", "Reading time", "Sources", "<details", "<dt>"):
            self.assertNotIn(absent, page)
        text_at, first_at = page.index("Which one do you mean?"), page.index('value="First one"')
        self.assertLess(text_at, first_at)  # the choices are buttons directly under the question
        self.assertNotRegex(page[page.index('<div class="choices">'):page.index("</article>")], r"<p[ >]")  # not the icon's <path>

    def test_a_refusal_is_not_an_answer_and_has_no_empty_fields(self) -> None:
        self.login()
        self.answers.answer = {"text": "You may not see that.", "message_id": "MSG-X-01", "sources": [], "period": "",
                               "reading_time": "", "steps": ""}
        page = self._ask_htmx("show it").text
        self.assertIn(_STRINGS["UI-NOT-ANSWERED"], page)
        self.assertRegex(page, r'<details class="for-it"><summary>[^<]+</summary><p class="message-id"><code>MSG-X-01<')  # folded
        self.assertEqual(page.split("<article>")[1].split("</article>")[0].count("MSG-X-01"), 1)
        for absent in (">Answer<", "Period", "Reading time", "Sources", "<dt>"):
            self.assertNotIn(absent, page)

    def test_an_answer_shows_only_the_fields_it_has(self) -> None:
        self.login()
        self.answers.answer = {"text": "things: 7"}
        page = self._ask_htmx("how many").text
        self.assertIn('<span class="number-value">7</span>', page)
        self.assertIn(_PATH_LINE_ONLY, page)  # PM 25 Dec: every answer says which path answered, and nothing else
        page = page.replace(_PATH_LINE_ONLY, "")
        for absent in ("Period", "Reading time", "Sources", "<details", "<dt>", "Not provided"):
            self.assertNotIn(absent, page)

    def test_two_values_become_a_table_and_the_source_period_is_the_one_shown(self) -> None:
        self.login()
        line = SourceLine("things", "store", ("t",), "2025-03-01 - 2025-03-31", "none", "2026-12-23T10:05:09+00:00")
        self.answers.answer = {"text": "things: 7\nother <b>: 8", "source_lines": [line], "period": ["2025-03-01", "2025-04-01"]}
        page = self._ask_htmx("how many").text
        self.assertIn('<th scope="row">other &lt;b&gt;</th><td>8</td>', page)
        card = page[page.index('class="source-card"'):page.index("</dl>")]
        self.assertIn("1 Mar 2025 - 31 Mar 2025", card)
        self.assertNotIn("Apr 2025", card)  # the engine's end date is the first day outside the period
        local = datetime.fromisoformat("2026-12-23T10:05:09+00:00").astimezone()  # this computer's time
        self.assertIn("{} {}".format(local.day, local.strftime("%b %Y, %H:%M")), card)

    def test_the_conversation_id_is_never_a_visible_field(self) -> None:
        self.login()
        for page in (self._ask_htmx("first").text, self.client.get("/chat").text):
            fields = re.findall(r'<input[^>]*name="conversation_id"[^>]*>', page)
            self.assertTrue(fields)
            for field_html in fields:
                self.assertIn('type="hidden"', field_html)

    def test_box_is_emptied_only_after_success_and_sending_is_locked_while_waiting(self) -> None:
        self.login()
        page = self.client.get("/chat").text
        self.assertIn('/static/chat.js', page)
        self.assertIn('id="working" class="working" role="status" hidden', page)
        script = (_UI / "static" / "chat.js").read_text(encoding="utf-8")
        self.assertIn('if (typed && xhr.status === 200) byId("question").value = "";', script)
        self.assertEqual(script.count('.value = ""'), 1)  # the text stays after an error
        self.assertIn("stopImmediatePropagation", script)  # a second send is stopped
        self.assertIn("button.disabled = on", script)
        self.assertIn('event.key !== "Enter" || event.shiftKey', script)

    def test_errors_and_failures_have_a_visible_place(self) -> None:
        self.login()
        page = self.client.get("/chat").text
        self.assertIn('<div id="notice"></div>', page)
        self.assertIn('id="send-failed" class="send-failed" role="alert" hidden', page)
        self.assertIn(_STRINGS["UI-SEND-FAILED"], page)
        script = (_UI / "static" / "htmx-errors.js").read_text(encoding="utf-8")
        self.assertIn("event.detail.target = notice", script)
        self.assertIn('xhr.status === 0) byId("send-failed").hidden = false',
                      (_UI / "static" / "chat.js").read_text(encoding="utf-8"))

    def test_htmx_is_told_not_to_copy_style_attributes(self) -> None:
        # The content security policy blocks a style attribute set from script.
        self.login()
        page = self.client.get("/chat").text
        self.assertIn('"attributesToSettle":["class","width","height"]', page)

    def test_the_current_page_is_marked(self) -> None:
        self.login()
        self.assertRegex(self.client.get("/chat").text, r'<a href="/chat"[^>]*aria-current="page"')
        self.assertEqual(self.client.get("/status").status_code, 403)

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
