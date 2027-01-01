"""The admin pages of the Build questions over the real service: access, forms, one red button, plain words."""
from __future__ import annotations

import re
import sqlite3
import tempfile
import unittest
from contextlib import closing
from html import unescape
from pathlib import Path

from fastapi.testclient import TestClient

from autorag.engine.build_facts import SqlFacts
from autorag.engine.build_review_service import BuildReviewService
from autorag.tests.test_app8_admin_users import AdminWorld, _HOST, _PASSWORD, _POST
from autorag.tests.test_build_review_service import run_dir
from autorag.ui import build_review_view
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

    def test_every_suggestion_is_marked_and_nothing_is_kept_before_the_press(self):
        self.sign_in("ada")
        page = self.client.get(PATH, headers=_HOST).text
        proposed = re.findall(r'<tr data-row="([^"]+)"[^>]* data-proposed="([^"]+)"', page)
        self.assertGreaterEqual(len(proposed), 2)
        for ident, _choice in proposed:
            self.assertRegex(page, r'name="d:%s" value="accept"[^>]* checked' % re.escape(ident))
        self.assertEqual(red_buttons(page), 1, page)
        self.assertEqual(self.journal.answers(), {})
        marks = {unescape(k): unescape(v) for k, v in
                 re.findall(r'<input type="hidden" name="([rwh]:[^"]+)" value="([^"]*)">', page)}
        marks.update({"d:" + ident: "accept" for ident, _choice in proposed})
        sent = self.post("/rows", {**marks, "page": "1", "staged": "", "save": "yes"})
        self.assertEqual(sent.status_code, 303, sent.text)
        kept = self.journal.answers()
        self.assertTrue(kept)
        for ident, choice in proposed:  # what waited for an answer it did not get stays unasked
            self.assertIn(kept.get(unescape(ident)), (None, unescape(choice)))

    def test_every_page_up_to_the_last_answer_by_its_own_forms(self):
        self.sign_in("ada")
        admin, by_id = scripted.ScriptedAdmin(self.world), {q.id: q for q in self.outcome.questions}
        seen = []
        for _turn in range(len(by_id) + 1):
            page = self.client.get(PATH, headers=_HOST)
            self.assertEqual(page.status_code, 200)
            self.assertEqual(red_buttons(page.text), 1, page.text)
            self.assertNotIn("invented-line", page.text)
            if 'action="%s/rows"' % PATH in page.text:
                marks = {unescape(k): unescape(v) for k, v in
                         re.findall(r'<input type="hidden" name="([rwh]:[^"]+)" value="([^"]*)">', page.text)}
                for ident in [k[2:] for k in marks if k.startswith("r:")]:
                    self.assertNotIn(ident, seen)
                    seen.append(ident)
                    choice = admin.answer(by_id[ident])
                    proposed = re.search(r'<tr data-row="%s"[^>]* data-proposed="([^"]+)"' % re.escape(ident), page.text)
                    if proposed and choice == unescape(proposed[1]):
                        marks["d:" + ident] = "accept"
                    else:
                        marks["d:" + ident] = "cross" if 'name="d:%s"' % ident in page.text else ""
                        marks["v:" + ident] = "__later" if choice == "dont_know" else choice
                sent = self.post("/rows", {**marks, "page": "1", "staged": "", "save": "yes"})
                self.assertEqual(sent.status_code, 303, sent.text)
                continue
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
        # nothing left to ask prepares the figures by itself: the page then offers Publish, or still Finish
        self.assertRegex(page.text, 'action="%s/(finish|publish)"' % PATH)
        for q in self.outcome.questions:
            self.assertNotIn(q.id, unescape(re.sub(r"<[^>]+>", " ", page.text)))

    def test_rows_of_one_kind_are_saved_together_or_not_at_all(self):
        self.sign_in("ada")
        one = next(q for q in self.outcome.questions if q.kind == "membership")
        two = one.model_copy(update={"id": one.id + "-b", "wording": "A second group\nits lists"})
        self.journal.replace_questions([(q.id, q.proposal_hash, q.model_dump_json()) for q in (one, two)])
        by_id = {q.id: q for q in (one, two)}
        page = self.client.get(PATH, headers=_HOST)
        self.assertIn('action="%s/rows"' % PATH, page.text)
        self.assertEqual(red_buttons(page.text), 1, page.text)
        found = self.service.rows(lambda key, **_values: key)
        self.assertEqual([row.proposal for row in found["rows"]], ["yes", "yes"])
        first, second = found["rows"][:2]
        marks = {"page": "1", "save": "yes"}
        for row in (first, second):
            marks.update({"r:" + row.item_id: row.revision, "w:" + row.item_id: row.value, "v:" + row.item_id: "__later"})
        question = by_id[first.item_id]  # another admin answers one of them after the page was shown
        self.assertEqual(self.service.answer("other", question.id, question.proposal_hash, "dont_know", {}, True)[0],
                         "saved")
        sent = self.post("/rows", marks)
        self.assertEqual(sent.status_code, 409, sent.text)
        self.assertEqual(self.journal.answer_count(second.item_id), 0)
        with self.assertRaises(ValueError):  # and inside the save itself
            self.journal.submit_answers([(second.item_id, question.proposal_hash, "", "x", "yes"),
                                         (first.item_id, question.proposal_hash, "", "x", "yes")], "ada")
        self.assertEqual(self.journal.answer_count(second.item_id), 0)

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


def test_long_month_lists_are_cut_short_and_can_be_shown_whole():
    say = lambda key, **values: f"{key} {values}" if values else key  # noqa: E731
    months = "April 2025, May 2025, June 2025, July 2025, August 2025"
    short, fold = build_review_view._shorter(f"written differently in {months}. Read it?", say)  # noqa: SLF001
    assert "June 2025" not in short and "BUILD-REVIEW-MONTHS-SHORT" in short and "Read it?" in short
    assert months in fold and "BUILD-REVIEW-SHOW-ALL" in fold
    assert build_review_view._shorter("in May 2024, May 2025.", say) == ("in May 2024, May 2025.", "")  # noqa: SLF001


def test_a_question_says_how_far_it_is_what_something_else_does_and_counts_repeated_examples():
    say = lambda key, **values: f"{key} {values}" if values else key  # noqa: E731
    item = {"id": "q", "proposal_hash": "h", "kind": "conflict", "title": "Read it?", "lines": [], "stale": False,
            "answer": "", "choices": [], "unknown_consequence": "waits", "previous": None, "other": {"type": "words"},
            "columns": [{"month": "May 2025", "name": "wait", "private": False, "values": ["183", "183", "147"],
                         "counts": [("183", 12), ("147", 3)]}]}
    html = build_review_view.page({"screen": "question", "question": item, "left": 9, "of": 17}, say, "t")
    assert "BUILD-REVIEW-PROGRESS {&#x27;number&#x27;: 9, &#x27;total&#x27;: 17}" in html
    assert "BUILD-REVIEW-AFTER-WORDS" in html and "BUILD-REVIEW-EXAMPLE-TIMES" in html and "<li>147</li>" not in html


def test_common_values_are_counted_over_every_row_and_never_of_a_private_column(tmp_path):
    with closing(sqlite3.connect(tmp_path / "copy.sqlite")) as db:
        db.execute("CREATE TABLE t (a, b)")
        db.executemany("INSERT INTO t VALUES (?,?)", [(183.0, "x")] * 3 + [(147.0, "y")] * 2 + [(5.5, "z")])
        db.commit()

    class Held(SqlFacts):
        private = frozenset({"secret"})

        def locate(self, table_id):
            return tmp_path / "copy.sqlite", "t", {"n": "a", "secret": "b"}

    assert Held().common_values("t", "n", 2) == [("183", 3), ("147", 2)]
    assert Held().common_values("t", "secret", 2) == []


def test_scan_review_has_one_row_a_value_with_tick_and_x_and_an_empty_field_where_readings_differ():
    say = lambda key, **values: f"{key} {values}" if values else key  # noqa: E731
    same = {"key": "cell:0", "row": "7", "column": "Revenue", "read": "44", "readings": ["44"], "agree": True,
            "shown": "44", "value": "44", "look": False, "crops": []}
    differ = {"key": "cell:1", "row": "8", "column": "Revenue", "read": "18", "readings": ["18", "13"],
              "agree": False, "shown": "", "value": "", "look": True, "crops": []}
    item = {"other": {"cells": [same, differ]},
            "proofs": [{"column": "Revenue", "total": "12", "parts": ["5", "7"]}],
            "answer": "", "id": "q", "proposal_hash": "h"}
    html = build_review_view._scan(item, say, "", "")  # noqa: SLF001
    assert 'name="cell:0" type="text" value="44"' in html and 'name="cell:1" type="text" value=""' in html
    assert 'name="mark:cell:0" value="ok"' in html and 'name="mark:cell:0" value="no"' in html
    assert 'name="mark:cell:1"' not in html  # no proposal, no tick
    assert 'name="pick:cell:1" value="18"' in html and 'name="pick:cell:1" value="13"' in html
    assert 'data-all="ok"' in html and 'data-all="no"' in html and " checked" not in html
    assert '<strong data-count="open">2</strong>' in html and '<strong data-count="look">1</strong>' in html
    assert "BUILD-REVIEW-SCAN-PROOF" in html and "'total': '12'" in unescape(html) and "'parts': '5, 7'" in unescape(html)


def test_one_reading_is_said_as_one_and_one_value_in_the_singular():
    say = lambda key, **values: f"{key} {values}" if values else key  # noqa: E731
    one = {"key": "cell:0", "row": "7", "column": "Revenue", "read": "18", "readings": ["18"], "agree": False,
           "shown": "", "value": "", "look": True, "crops": []}
    html = build_review_view._scan(  # noqa: SLF001
        {"other": {"cells": [one]}, "answer": "", "id": "q", "proposal_hash": "h", "open": 1}, say, "", "")
    assert "BUILD-REVIEW-SCAN-ONE-READING" in html and "BUILD-REVIEW-SCAN-DIFFER" not in html
    assert "BUILD-REVIEW-SCAN-OPEN-ONE" in html


def test_the_confirmation_marks_each_changed_value_with_a_word():
    say = lambda key, **values: f"{key} {values}" if values else key  # noqa: E731
    html = build_review_view.confirm(
        {"question": "Read this page", "choice": "x", "typed": [], "confirmation_hash": "d",
         "changes": [{"place": "1, Calls 3", "read": "18", "value": "13"}]}, {}, say, "csrf")
    assert "BUILD-REVIEW-SCAN-CHANGED" in html and '<s dir="auto">18</s>' in html
    assert '<strong dir="auto">13</strong>' in html


def test_scan_confirmation_carries_the_hash_of_the_values_reviewed():
    say = lambda key, **values: f"{key} {values}" if values else key  # noqa: E731
    html = build_review_view.confirm({"question": "Read this page", "choice": "Correct values", "typed": [],
                                      "confirmation_hash": "review-digest"},
                                     {"question_id": "q", "proposal_hash": "proposal", "choice": "other",
                                      "cell:0": "18"}, say, "csrf")
    assert 'name="confirmation_hash" value="review-digest"' in html
