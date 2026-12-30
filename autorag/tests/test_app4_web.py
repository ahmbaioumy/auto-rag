"""WO-APP4 point 3: web wiring. Session tokens carry a random id; the server refuses tokens issued before its start (logout is only
remembered in memory); stored answers are shown again only while their rights still hold. Untested when written."""

from __future__ import annotations

import time
import unittest
from types import SimpleNamespace

from fastapi.testclient import TestClient

from autorag import app_main
from autorag.engine import answer_engine as ae
from autorag.engine.auth_session import SessionTokenCodec
from autorag.engine.config import ConfigService, SETTINGS_LOCK
from autorag.tests import test_web_ui as wt
from autorag.ui.server import create_app


class _Clock:
    def __init__(self) -> None:
        self.now = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now


class TokenIdTests(unittest.TestCase):
    def test_two_tokens_in_the_same_second_differ_and_touch_keeps_the_id(self) -> None:
        svc = ConfigService()
        clock = _Clock()
        codec = SessionTokenCodec(b"k" * 32, svc.load(), config_service=svc, clock=clock)
        first, second = codec.issue("alice", 1), codec.issue("alice", 1)
        self.assertNotEqual(first, second)
        a, b = codec.verify(first, current_generation=1), codec.verify(second, current_generation=1)
        self.assertEqual((a.issued_at, a.principal_id), (b.issued_at, b.principal_id))
        self.assertNotEqual(a.token_id, b.token_id)
        clock.now += 5
        self.assertEqual(codec.peek(codec.touch(first, current_generation=1)).token_id, a.token_id)


class RestartTests(unittest.TestCase):
    def _client(self, not_before: int | None) -> tuple[TestClient, wt.WebUiTests]:
        helper = wt.WebUiTests()
        helper.auth, helper.sessions, helper.answers = wt.Auth(), wt.Sessions(), wt.Answers()
        app = create_app(wt.Config(), helper.auth, helper.sessions, helper.answers, not_before=not_before)
        app.state.bound_port = 8000
        helper.client = TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False)
        return helper.client, helper

    def test_a_token_from_before_the_restart_is_refused(self) -> None:
        client, helper = self._client(not_before=int(time.time()) + 3600)  # the process "started" after the token was issued
        helper.login()
        self.assertEqual(client.get("/chat").headers["location"], "/login")

    def test_a_token_issued_after_the_start_works(self) -> None:
        client, helper = self._client(not_before=None)
        helper.login()
        self.assertEqual(client.get("/chat").status_code, 200)


class _Gate:
    def __init__(self) -> None:
        self.allowed = True
        self.version = 1

    def epoch(self) -> str:
        return str(self.version)

    def check(self, principal_id: str, resources: tuple[str, ...]) -> SimpleNamespace:
        return SimpleNamespace(allowed=self.allowed and principal_id == "ann", effective_role_scope=(), acl_version="1")


class _Engine:
    def answer(self, question: str, principal_id: str) -> ae.Answer:
        return ae.Answer("data", text="Total: 5", resources=("src/t/c",))


class CanReleaseTests(unittest.TestCase):
    def test_answers_exposes_the_live_rights_epoch_and_shared_coordination_lock(self) -> None:
        gate = _Gate()
        answers = app_main.Answers(_Engine(), None, gate)  # type: ignore[arg-type]
        self.assertEqual(answers.rights_epoch(), "1")
        self.assertIs(answers.coordination_lock(), SETTINGS_LOCK)
        gate.version = 2
        self.assertEqual(answers.rights_epoch(), "2")

    def test_stored_answer_needs_its_rights_now(self) -> None:
        gate = _Gate()
        answers = app_main.Answers(_Engine(), None, gate)  # type: ignore[arg-type]
        out = answers.ask("ann", "c1", "total?")
        shown = {"text": "Total: 5", "release_id": out.release_id}
        self.assertTrue(answers.can_release("ann", shown))
        gate.allowed = False  # rights revoked after the answer
        self.assertFalse(answers.can_release("ann", shown))
        self.assertFalse(answers.can_release("bob", shown))  # never released to this user
        self.assertFalse(answers.can_release("ann", {"text": "unknown", "release_id": out.release_id}))
        self.assertFalse(answers.can_release("ann", {"text": "Total: 5"}))  # no release id: unknown

    def test_notes_are_part_of_the_released_answer(self) -> None:
        class Noted:
            def answer(self, question: str, principal_id: str) -> ae.Answer:
                return ae.Answer("data", message_id="MSG-SEM-15", resources=("src/t/c",), note_texts=("No rows for Site B.",))

        gate = _Gate()
        answers = app_main.Answers(Noted(), None, gate)  # type: ignore[arg-type]
        out = answers.ask("ann", "c1", "total?")
        shown = {"text": "MSG-SEM-15", "release_id": out.release_id, "note_texts": ["No rows for Site B."]}
        self.assertTrue(answers.can_release("ann", shown))
        self.assertFalse(answers.can_release("ann", {**shown, "note_texts": ["another note"]}))  # not this answer's note
        gate.allowed = False  # a refusal whose fixed text needs no right still names things in its notes
        self.assertFalse(answers.can_release("ann", shown))

    def test_a_refusal_without_data_can_be_shown_again(self) -> None:
        answers = app_main.Answers(None, "MSG-REP-CLI-need-source", _Gate())
        out = answers.ask("ann", "c1", "total?")
        self.assertEqual(out.message_id, "MSG-REP-CLI-need-source")
        self.assertTrue(answers.can_release("ann", {"text": "MSG-REP-CLI-need-source", "release_id": out.release_id}))


if __name__ == "__main__":
    unittest.main()
