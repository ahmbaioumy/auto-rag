"""The admin pages of the Build questions over the real service: access, forms, one red button, plain words."""
from __future__ import annotations

import re
import tempfile
import unittest
from html import unescape
from pathlib import Path

from fastapi.testclient import TestClient

from autorag.engine.build_review_service import BuildReviewService
from autorag.tests.test_app8_admin_users import AdminWorld, _HOST, _PASSWORD, _POST
from autorag.tests.test_build_review_service import run_dir
from autorag.ui.server import create_app
from scripts.coredata import step2_scripted as scripted

PATH = "/admin/build-review"


def red_buttons(html: str) -> int:
    main = html[html.index("<main"):html.index("</main>")] if "<main" in html else html
    main = re.sub(r"<details>.*?</details>", "", main, flags=re.S)  # folded away until opened
    return (sum('secondary' not in found for found in re.findall(r"<button([^>]*)>", main))
            + sum('secondary' not in found for found in re.findall(r'class="(button-link[^"]*)"', main)))


class BuildReviewRoutes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(folder.cleanup)
        cls.world = scripted.truth.World(Path(folder.name) / "world", 100, months=("2024-12", "2025-01", "2025-02"))
        _report, cls.outcome = scripted.run(cls.world, Path(folder.name), "good", scripted.GoodModel())

    def setUp(self):
        self.admin = AdminWorld(self)
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.journal, self.service = run_dir(self.root, self.world, self.outcome.questions)
        self.client = self.app_with(self.service)

    def app_with(self, service):
        _gate, _entry, answers = self.admin.app.parts()
        app = create_app(self.admin.app.svc, self.admin.app.auth, self.admin.app.auth.codec, answers,
                         admin=self.admin.knowledge, build_review=service)
        app.state.bound_port = 8000
        return TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False, client=("127.0.0.1", 50361))

    def sign_in(self, username: str):
        self.client.get("/login", headers=_HOST)
        self.client.post("/login", data={"username": username, "password": _PASSWORD,
                                         "csrf_token": self.client.cookies["csrf"]}, headers=_POST)

    def post(self, route: str, form: dict):
        return self.client.post(PATH + route, data={**form, "csrf_token": self.client.cookies["csrf"]}, headers=_POST)

    def test_only_the_admin_reads_and_answers_and_a_wrong_token_is_refused(self):
        self.assertEqual(self.client.get(PATH, headers=_HOST).headers.get("location"), "/login")
        self.sign_in("ann")
        self.assertEqual(self.client.get(PATH, headers=_HOST).status_code, 403)
        self.assertEqual(self.post("/answer", {"question_id": "q", "choice": "yes", "proposal_hash": "h"}).status_code, 403)
        self.client.cookies.clear()
        self.sign_in("ada")
        denied = self.client.post(PATH + "/retry", data={"csrf_token": "wrong"}, headers=_POST)
        self.assertEqual(denied.status_code, 403)

    def test_without_a_build_the_page_says_so(self):
        self.client = self.app_with(BuildReviewService(self.root / "nothing", svc=self.service.svc))
        self.sign_in("ada")
        page = self.client.get(PATH, headers=_HOST)
        self.assertEqual(page.status_code, 200)
        self.assertIn("There are no questions yet.", page.text)
        self.assertEqual(red_buttons(page.text), 1)

    def test_every_page_up_to_the_last_answer_by_its_own_forms(self):
        self.sign_in("ada")
        admin, by_id = scripted.ScriptedAdmin(self.world), {q.id: q for q in self.outcome.questions}
        seen = []
        for _turn in range(len(by_id) + 1):
            page = self.client.get(PATH, headers=_HOST)
            self.assertEqual(page.status_code, 200)
            self.assertEqual(red_buttons(page.text), 1, page.text)
            self.assertNotIn("invented-line", page.text)
            found = re.search(r'name="question_id" value="([^"]+)"', page.text)
            if found is None:
                break
            question = by_id[unescape(found[1])]
            self.assertNotIn(question.id, seen)
            seen.append(question.id)
            identity = {"question_id": question.id, "proposal_hash": question.proposal_hash}
            kept = re.findall(r'name="include:([^"]+)"', page.text)
            if kept:
                sent = self.post("/batch", {**identity, **{"include:" + unescape(k): "yes" for k in kept}})
            else:
                choice = admin.answer(question)
                fields = {}
                if choice == "other":
                    fields = {name: value or ("60" if name == "factor" else "as written")
                              for name, value in re.findall(
                                  r'<input id="f-[^"]*" name="([^"]+)" type="[^"]+" value="([^"]*)"', page.text)}
                sent = self.post("/answer", {**identity, "choice": choice, **fields})
                if sent.status_code == 200:  # the second choice
                    self.assertEqual(red_buttons(sent.text), 1, sent.text)
                    sent = self.post("/answer", {**identity, "choice": choice, "confirmed": "yes", **fields})
            self.assertEqual(sent.status_code, 303, sent.text)
        self.assertIn('action="%s/finish"' % PATH, page.text)
        for q in self.outcome.questions:
            self.assertNotIn(q.id, unescape(re.sub(r"<[^>]+>", " ", page.text)))

    def test_the_same_answer_is_stored_once_and_an_unknown_question_is_stale(self):
        self.sign_in("ada")
        question = next(q for q in self.outcome.questions if q.kind == "membership")
        form = {"question_id": question.id, "proposal_hash": question.proposal_hash, "choice": "yes"}
        self.assertEqual((self.post("/answer", form).status_code, self.post("/answer", form).status_code), (303, 303))
        self.assertEqual(self.journal.answer_count(question.id), 1)
        self.assertEqual(self.post("/answer", {**form, "question_id": "changed"}).status_code, 409)

    def test_hostile_and_long_names_are_escaped(self):
        hostile = '<script>alert("bad")</script> ' + "اسم" * 60
        question = next(q for q in self.outcome.questions if q.kind == "membership")
        self.journal.replace_questions([(question.id, question.proposal_hash,
                                         question.model_copy(update={"wording": hostile}).model_dump_json())])
        self.sign_in("ada")
        page = self.client.get(PATH, headers=_HOST)
        self.assertNotIn("<script>alert", page.text)
        self.assertIn("&lt;script&gt;", page.text)

    def test_a_copy_that_kept_changing_asks_what_to_do(self):
        started: list = []
        self.service.copy_again = started.append
        self.journal.note_copy("changed", "build")
        self.sign_in("ada")
        page = self.client.get(PATH, headers=_HOST)
        self.assertIn('action="%s/retry"' % PATH, page.text)
        self.assertEqual(red_buttons(page.text), 1)
        self.assertEqual(self.post("/use-anyway", {}).status_code, 303)
        self.assertEqual(started, [True])


if __name__ == "__main__":
    unittest.main()
