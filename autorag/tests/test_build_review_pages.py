"""Build review page rendering and admin access checks."""
from __future__ import annotations

import unittest
import json
import re
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from autorag.tests.test_app8_admin_users import AdminWorld, _HOST, _PASSWORD, _POST
from autorag.engine.build_review_service import BuildReviewService
from autorag.ui.build_review_view import page
from autorag.ui.server import create_app
from autorag.tests.test_build_chain import work
from autorag.engine.build_runner import build_chain
from scripts.coredata import step2_scripted as scripted
from scripts.coredata import step2_world


def _text(key: str, **values: object) -> str:
    words = {
        "BUILD-REVIEW-HEADING": "Review questions",
        "BUILD-REVIEW-WORDING-FALLBACK": "Please check what these columns mean and choose the answer that fits.",
        "BUILD-REVIEW-WHY-FALLBACK": "The suggested answer is based on the examples shown here.",
        "BUILD-REVIEW-COUNT": "{count} questions remain.",
        "BUILD-REVIEW-CLICKS": "Your current answers take {count} clicks to confirm.",
        "BUILD-REVIEW-COUNTER": "{left} of {total} remain.",
        "BUILD-REVIEW-TYPICAL": "Check converted figures",
        "BUILD-REVIEW-TYPICAL-VALUES": "Other months: {other}; converted: {converted}.",
        "BUILD-REVIEW-FAR": "Far from the other months.",
        "BUILD-REVIEW-FIGURE-CLOSE": "Close to the other months.",
        "BUILD-REVIEW-SECOND-CHOICE": "Confirm separately.",
        "BUILD-REVIEW-SECOND-CHOICE-ACK": "I checked it.",
        "BUILD-REVIEW-EXAMPLE": "{before} {before_unit} become {after} {after_unit}.",
        "BUILD-REVIEW-STALE": "The data changed. Answer again.",
        "BUILD-REVIEW-OTHER-LABEL": "Something else:",
        "BUILD-REVIEW-SAVE": "Save answer",
        "BUILD-REVIEW-PRIVATE-HEADING": "Private columns",
        "BUILD-REVIEW-PRIVATE-VALUE": "hidden, private",
        "BUILD-REVIEW-PRIVATE-AUDIT": "Last opened by {who} at {when}.",
        "BUILD-REVIEW-PRIVATE-STRONG": "Personal details warning.",
        "BUILD-REVIEW-PRIVATE-WARNING": "Private warning.",
        "BUILD-REVIEW-CLOSE": "Close column",
        "BUILD-REVIEW-OPEN": "Open column",
        "BUILD-REVIEW-ACKNOWLEDGE": "I understand.",
        "BUILD-REVIEW-COPY-UNSTABLE": "Rows changed during copy.",
        "BUILD-REVIEW-COPY-NOTE": "Try again or use anyway.",
        "BUILD-REVIEW-COPY-KEPT-NOTE": "Copy note: {note}",
        "BUILD-REVIEW-COPY-USE": "Use anyway",
        "BUILD-REVIEW-COPY-RETRY": "Try again",
        "BUILD-REVIEW-BATCH": "Clear matches",
        "BUILD-REVIEW-BATCH-CONFIRM": "Confirm selected",
        "BUILD-REVIEW-BACK": "Back",
        "BUILD-REVIEW-NO-EXAMPLES": "No example values are available.",
    }
    return words[key].format(**values)


def _question(ident: str, wording: str = "Is this the same meaning?") -> dict:
    return {"id": ident, "proposal_hash": "proposal-" + ident, "state": "open", "wording": wording,
            "choices": ({"id": "yes", "label": "Yes", "consequence": "Use these months together."},
                        {"id": "dont_know", "label": "I don't know", "consequence": "This stays blocked."})}


class BuildReviewViewTests(unittest.TestCase):
    def test_scripted_journal_question_renders_from_saved_engine_payload(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            world = step2_world.World(root / "invented-source", 100, months=("2024-12", "2025-01", "2025-02"))
            run = work(root, scripted.GoodModel(), name="review")
            build_chain(run, world.packages, world)
            with run.journal._connect() as db:
                rows = db.execute("SELECT payload FROM questions ORDER BY question_id").fetchall()
            self.assertTrue(rows)
            questions = [json.loads(payload) for (payload,) in rows]
            rendered = page({"questions": questions}, _text, "csrf")
            self.assertIn(questions[0]["wording"], rendered)
            self.assertIn(questions[0]["choices"][0]["label"], rendered)

    def test_zero_one_and_many_questions_render(self):
        for amount in (0, 1, 25):
            with self.subTest(amount=amount):
                questions = [_question("question-{}".format(number)) for number in range(amount)]
                rendered = page({"questions": questions}, _text, "csrf")
                self.assertIn("{} questions remain.".format(amount), rendered)
                self.assertEqual(rendered.count('data-question='), min(amount, 1))

    def test_hostile_ai_text_long_and_arabic_names_are_escaped(self):
        hostile = '<script>alert("bad")</script>'
        long_arabic = "اسم" * 90
        question = _question("question-long", hostile)
        question["months"] = ["2025-01", "2025-02"]
        question["columns"] = [{"name": long_arabic, "values": ["first", "second"]},
                                {"name": "second month name", "values": ["third"]}]
        rendered = page({"questions": [question]}, _text, "csrf")
        self.assertNotIn(hostile, rendered)
        self.assertIn("&lt;script&gt;", rendered)
        self.assertIn(long_arabic, rendered)
        self.assertIn("2025-01", rendered)
        self.assertIn("2025-02", rendered)

    def test_private_values_never_appear_and_conversion_warning_has_second_choice(self):
        question = _question("question-conversion")
        question["months"] = ["January", "February"]
        question["columns"] = [{"name": "name", "private": True, "values": ["PRIVATE_SENTINEL", "PRIVATE_SENTINEL"]}]
        question["evidence"] = [{"private": True, "quote": "PRIVATE_SENTINEL"}]
        question["typical"] = {"other_months": "58", "converted": "100", "far": True}
        question["example_before"] = "712"
        question["example_before_unit"] = "seconds"
        question["example_after"] = "11.9"
        question["example_after_unit"] = "minutes"
        rendered = page({"questions": [question]}, _text, "csrf")
        self.assertNotIn("PRIVATE_SENTINEL", rendered)
        self.assertIn("hidden, private", rendered)
        self.assertIn("Far from the other months.", rendered)
        self.assertIn('name="plausibility_confirmed"', rendered)
        self.assertIn("712 seconds become 11.9 minutes.", rendered)

    def test_missing_wording_has_plain_fallback_and_stale_question_is_asked_again(self):
        question = _question("question-stale", "")
        question["stale"] = True
        rendered = page({"questions": [question]}, _text, "csrf")
        self.assertIn("The data changed. Answer again.", rendered)
        self.assertIn("Please check what these columns mean", rendered)
        self.assertIn('action="/admin/build-review/answer"', rendered)

    def test_inconsistent_copy_has_one_main_button_and_stable_copy_has_no_retry_choice(self):
        private = [{"id": "column", "name": "contact", "reason": "Restricted by the owner.", "open": False}]
        unstable = page({"questions": [_question("q")], "private_columns": private,
                         "copy_consistency": {"unstable": True, "note": "Rows came from separate reads."}}, _text, "csrf")
        buttons = re.findall(r"<button([^>]*)>", unstable)
        self.assertEqual(sum('secondary' not in attributes for attributes in buttons), 1)
        self.assertIn('action="/admin/build-review/retry"', unstable)
        stable = page({"questions": [_question("q")], "copy_consistency": {"unstable": False}}, _text, "csrf")
        self.assertNotIn('action="/admin/build-review/retry"', stable)

    def test_clear_matches_are_one_optional_list_and_private_columns_show_warning_and_audit(self):
        clear = [{"question_id": "clear-question", "target_id": "q-one", "label": "January: first match"},
                 {"question_id": "clear-question", "target_id": "q-two", "label": "February: second match"}]
        private = [{"id": "col-name", "name": "contact_name", "reason": "Personal information.",
                    "strong_warning": True, "open": False, "last_opened_by": "Ada", "last_opened_at": "today"},
                   {"id": "col-value", "name": "total", "reason": "Owner closed this column.", "open": True}]
        rendered = page({"questions": [_question("later")], "clear_matches": clear,
                         "private_columns": private}, _text, "csrf")
        self.assertEqual(rendered.count('action="/admin/build-review/batch"'), 1)
        self.assertIn('name="include:q-one"', rendered)
        self.assertIn('name="include:q-two"', rendered)
        self.assertIn('name="question_id" value="clear-question"', rendered)
        self.assertNotIn('data-question="later"', rendered)
        self.assertEqual(rendered.count('action="/admin/build-review/private"'), 2)
        self.assertIn("Personal details warning.", rendered)
        self.assertIn("Last opened by Ada at today.", rendered)
        self.assertIn('value="close"', rendered)


class BuildReviewRouteTests(unittest.TestCase):
    def setUp(self):
        self.world = AdminWorld(self)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        source = step2_world.World(Path(self.temp.name) / "invented-freight", 100,
                                   months=("2024-12", "2025-01", "2025-02"))
        run = work(Path(self.temp.name), scripted.GoodModel(), name="route-review")
        self.outcome = build_chain(run, source.packages, source)
        self.journal = run.journal
        _gate, _entry, answers = self.world.app.parts()
        self.service = BuildReviewService(self.journal, packages=source.packages,
            settings=lambda name: {"example_count": 3}[name])
        app = create_app(self.world.app.svc, self.world.app.auth, self.world.app.auth.codec, answers,
                         admin=self.world.knowledge, build_review_service=self.service)
        app.state.bound_port = 8000
        self.client = TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False,
                                 client=("127.0.0.1", 50361))

    def _sign_in(self, username: str):
        self.client.get("/login", headers=_HOST)
        return self.client.post("/login", data={"username": username, "password": _PASSWORD,
                                 "csrf_token": self.client.cookies["csrf"]}, headers=_POST)

    def test_non_admin_cannot_read_or_submit_review(self):
        self.assertEqual(self.client.get("/admin/build-review", headers=_HOST).headers.get("location"), "/login")
        self._sign_in("ann")
        self.assertEqual(self.client.get("/admin/build-review", headers=_HOST).status_code, 403)
        denied = self.client.post("/admin/build-review/answer", data={"question_id": "q", "choice": "yes",
                                  "proposal_hash": "hash", "csrf_token": self.client.cookies["csrf"]}, headers=_POST)
        self.assertEqual(denied.status_code, 403)

    def test_no_build_has_a_clear_admin_message(self):
        _gate, _entry, answers = self.world.app.parts()
        app = create_app(self.world.app.svc, self.world.app.auth, self.world.app.auth.codec, answers,
                         admin=self.world.knowledge)
        app.state.bound_port = 8000
        with TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False,
                        client=("127.0.0.1", 50362)) as client:
            client.get("/login", headers=_HOST)
            client.post("/login", data={"username": "ada", "password": _PASSWORD,
                                        "csrf_token": client.cookies["csrf"]}, headers=_POST)
            response = client.get("/admin/build-review", headers=_HOST)
        self.assertEqual(response.status_code, 503)
        self.assertIn("Build review is not ready yet.", response.text)

    def test_admin_review_route_uses_service_and_csrf_guard(self):
        self._sign_in("ada")
        self.assertEqual(self.client.get("/admin/build-review", headers=_HOST).status_code, 200)
        denied = self.client.post("/admin/build-review/retry", data={"csrf_token": "wrong"}, headers=_POST)
        self.assertEqual(denied.status_code, 403)

    def test_repeated_answer_is_stored_once_and_unknown_question_is_stale(self):
        self._sign_in("ada")
        question = self.outcome.questions[0]
        form = {"question_id": question.id, "proposal_hash": question.proposal_hash, "choice": question.choices[0].id,
                "csrf_token": self.client.cookies["csrf"]}
        first = self.client.post("/admin/build-review/answer", data=form, headers=_POST)
        repeated = self.client.post("/admin/build-review/answer", data=form, headers=_POST)
        self.assertEqual((first.status_code, repeated.status_code), (303, 303))
        self.assertEqual(self.journal.answer_count(question.id), 1)
        form["question_id"] = "changed-question"
        stale = self.client.post("/admin/build-review/answer", data=form, headers=_POST)
        self.assertEqual(stale.status_code, 409)

    def test_clear_match_batch_can_remove_one_match_and_save_the_rest(self):
        self._sign_in("ada")
        matches = self.service.review_page("ada")["clear_matches"]
        self.assertGreater(len(matches), 1)
        first = matches[0]
        selected = matches[1:]
        form = {"question_id": first["question_id"], "csrf_token": self.client.cookies["csrf"]}
        form.update({"include:" + match["target_id"]: "yes" for match in selected})
        saved = self.client.post("/admin/build-review/batch", data=form, headers=_POST)
        self.assertEqual(saved.status_code, 303)
        with self.journal._connect() as db:
            row = db.execute("SELECT choice_id,verbatim FROM answers WHERE question_id=? AND suspended=0",
                             (first["question_id"],)).fetchone()
        self.assertEqual(row[0], "yes")
        self.assertEqual(json.loads(row[1]), {"selected_subject_ids": [match["target_id"] for match in selected]})
