"""Tests of scripts/web/base_walk.py without a browser: what the walk records for the acceptance judge, and the repair
business as the walk's second company. Fake pages only; the walk itself runs on GitHub."""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE)]

import acceptance as ac  # noqa: E402
import base_walk as bw  # noqa: E402

MANIFEST = json.loads((HERE / "acceptance_manifest.json").read_text(encoding="utf-8"))


def card(figure="Number of jobs", filters="none", period="1 Jan 2019 - 31 Dec 2019"):
    return {"Figure": figure, "Sources": "repairs, table jobs", "Filters": filters, "Period": period, "Rows used": "300"}


class Scope(unittest.TestCase):
    def test_the_parts_the_app_names_and_no_split(self):
        got = bw.scope_of({"cards": [{"Period": "1 Jan 2019 - 31 Dec 2019"}, card()], "values": ["300 jobs"]})
        self.assertEqual(got, [{"figure": "Number of jobs", "period": ["2019-01-01", "2020-01-01"], "filters": {},
                                "unit": "jobs"}])

    def test_all_dates_filters_and_comparisons(self):
        got = bw.scope_of({"cards": [card(filters="town is Alderby, state is Waiting, hours > 5", period="all dates")],
                           "values": ["1,234"]})
        self.assertEqual(got, [{"figure": "Number of jobs", "period": None,
                                "filters": {"town": ["Alderby"], "state": ["Waiting"], "hours": [[">", 5]]}}])

    def test_what_cannot_be_read_stays_out(self):
        got = bw.scope_of({"cards": [card(filters="something else", period="last month")],
                           "values": ["3 jobs", "4 hours"]})
        self.assertEqual(got, [{"figure": "Number of jobs"}])

    def test_unit_of_seconds_and_percent(self):
        for value, unit in (("367 seconds (0:06:07)", "seconds"), ("81.4%", "percent")):
            self.assertEqual(bw.scope_of({"cards": [card()], "values": [value]})[0]["unit"], unit)

    def test_one_leg_for_each_source_card_and_none_without_one(self):
        two = {"cards": [card(), card(period="1 Jan 2018 - 31 Dec 2018")], "values": ["300", "300"]}
        self.assertEqual(len(bw.scope_of(two)), 2)
        self.assertEqual(bw.scope_of({"cards": [{"Period": "all dates"}], "values": []}), [])

    def test_the_judge_says_split_is_not_proven(self):
        business = MANIFEST["businesses"]["repairs"]
        entry = {"id": "r01", "at_once": "right", "after": "",
                 "scope": bw.scope_of({"cards": [card()], "values": ["300 jobs"]})}
        self.assertEqual(ac.outcome(entry, business["expected"]["r01"], business["figures"], business["tables"]),
                         ("unproven", "split"))

    def test_layer_version_is_the_time_the_app_shows(self):
        self.assertEqual(bw.layer_of("x From the knowledge layer of 31 Dec 23:09. y"), "31 Dec 23:09")
        self.assertEqual(bw.layer_of("Read live from the source at 23:44."), "")


class Article:
    def __init__(self, shown):
        self.shown, self.last = shown, self

    def evaluate(self, _script):
        return self.shown

    def locator(self, _selector):
        return self

    def filter(self, **_more):
        return self

    @property
    def first(self):
        return self

    def click(self):
        pass

    def count(self):
        return 0

    def all_inner_texts(self):
        return ["Number of jobs : 300"]

    def inner_text(self):
        return "Number of jobs : 300 From the knowledge layer of 31 Dec 23:09."

    def screenshot(self, **_more):
        pass


class Asked(unittest.TestCase):
    def ask(self, buttons):
        walk = bw.Base.__new__(bw.Base)
        walk.results, walk.pictures = {}, Path(".")
        walk.business = bw.business("contact")
        walk.user = Article({"cards": [card()], "values": ["300 jobs"]})
        walk.truth_rows = lambda _sql: [(300,)]
        walk.put = lambda *_a: {"said": "Number of jobs : 300 From the knowledge layer of 31 Dec 23:09.", "seconds": 2.0,
                                "choices": buttons, "figure": "300", "refused": False}
        walk.send = lambda click: click()
        return walk, walk.ask_one({"id": "x", "kind": "value", "question": "q", "sql": ["s"]}, "off")

    def test_answer_at_once(self):
        walk, entry = self.ask([])
        self.assertEqual((entry["at_once"], entry["seconds"]), ("right", 2.0))
        self.assertNotIn("seconds_after", entry)
        self.assertEqual(entry["scope"][0]["unit"], "jobs")
        self.assertEqual(walk.results["layer_version"], "31 Dec 23:09")

    def test_answer_after_the_button(self):
        _walk, entry = self.ask(["Yes"])
        self.assertEqual((entry["at_once"], entry["after"]), ("asked", "right"))
        self.assertGreaterEqual(entry["seconds_after"], 0)
        self.assertEqual(entry["scope"][0]["figure"], "Number of jobs")


class Page:
    def __init__(self, closed):
        self.closed, self.ran = closed, []

    def eval_on_selector_all(self, selector, expression):
        self.ran.append(selector)
        if selector in ("details", "details:not([open])"):
            self.marked = "walkOpened" in expression or getattr(self, "marked", False)
            self.closed = 0

    def locator(self, _selector):
        return SimpleNamespace(count=lambda: self.closed)


class Sections(unittest.TestCase):
    def test_each_closed_section_the_walk_opens_is_counted_once(self):
        walk = bw.Base.__new__(bw.Base)
        walk.counts = {"click": 0, "typed": 0, "sections": 0, "opened": 0}
        page = Page(3)
        walk.count_sections(page)
        page.eval_on_selector_all("details", "open")
        page.eval_on_selector_all("details", "open")
        page.eval_on_selector_all("li", "other")
        self.assertEqual((walk.counts["opened"], walk.counts["sections"], page.marked), (3, 0, True))

    def test_a_section_counts_only_when_something_inside_it_is_used(self):
        from playwright.sync_api import sync_playwright

        walk = bw.Base.__new__(bw.Base)
        walk.counts = {"click": 0, "typed": 0, "sections": 0, "opened": 0}
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page()
            page.expose_binding("walkDid", lambda _s, kind: walk.counts.__setitem__(kind, walk.counts[kind] + 1))
            page.add_init_script(bw.CLICKS)
            page.route("**/*", lambda route: route.fulfill(content_type="text/html", body=(
                "<details><summary>a</summary><input type=checkbox id=a1><input type=checkbox id=a2></details>"
                "<details><summary>b</summary><details><summary>c</summary><input id=c></details></details>"
                "<details><summary>d</summary><p>read only</p></details>"
                "<details open><summary>e</summary><button id=e>e</button></details>")))
            walk.count_sections(page)
            for _visit in range(2):
                page.goto("http://127.0.0.1/walk")
                page.eval_on_selector_all("details", "els => els.forEach(e => e.open = true)")
                page.check("#a1")
                page.check("#a2")
                page.fill("#c", "x")
                page.click("#e")
                page.inner_text("main, body")
            page.wait_for_timeout(500)
            browser.close()
        self.assertEqual((walk.counts["sections"], walk.counts["opened"]), (6, 8))

    def test_the_step_and_the_result_carry_the_new_fields(self):
        with tempfile.TemporaryDirectory() as folder:
            walk = bw.Base(Path(folder), "8b", "sqlite")
            with walk.step("1", "connect"):
                walk.counts["opened"] += 5
                walk.counts["sections"] += 2
            body = json.loads((Path(folder) / "base.json").read_text(encoding="utf-8"))
        self.assertEqual((body["steps"][0]["sections_opened"], body["steps"][0]["sections_opened_unused"]), (2, 3))
        self.assertEqual(body["company"], "contact")
        self.assertRegex(body["commit"], r"^[0-9a-f]{40}$")


class Repairs(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.business = bw.business("repairs")
        self.database = Path(self.folder.name) / "repairs.sqlite"
        self.business["fill"](self.database)

    def sql(self, statement):
        with closing(sqlite3.connect(self.database)) as db, db:
            return db.execute(statement).fetchall()

    def test_the_forty_questions_with_their_keys(self):
        questions = self.business["questions"]
        self.assertEqual([q["id"] for q in questions], MANIFEST["businesses"]["repairs"]["questions"])
        kinds = {q["id"]: q["kind"] for q in questions}
        self.assertEqual((kinds["r01"], kinds["r35"], kinds["r39"], kinds["r15"]), ("value", "cannot", "vague", "groups"))
        for spec in questions:
            truth = [self.sql(s) for s in spec["sql"]]
            if spec["kind"] not in ("cannot", "vague"):
                self.assertTrue(truth and all(rows and rows[0][0] is not None for rows in truth), spec["id"])

    def truth(self, ident):
        spec = next(q for q in self.business["questions"] if q["id"] == ident)
        return spec["kind"], [self.sql(s) for s in spec["sql"]]

    def test_percent_ties_and_months(self):
        kind, truth = self.truth("r19")
        self.assertEqual(bw.verdict(kind, {"refused": False, "figure": "33.3%"}, truth), "right")
        names = self.business["names"](self.sql)
        kind, truth = self.truth("r14")  # two workshops have the same hours: either of them is right, another is not
        self.assertEqual(len(truth[0]), 2)
        for name, want in (("Yard Fernley 05", "right"), ("Yard Fernley 23", "right"), ("Yard Fernley 05: 123", "right"),
                           ("Yard Fernley 17", "wrong"), ("Yard Fernley 05: 99", "wrong")):
            self.assertEqual(bw.verdict(kind, {"refused": False, "figure": name}, truth, names), want, name)
        kind, truth = self.truth("r33")
        self.assertEqual(bw.verdict(kind, {"refused": False, "figure": "June 2019: 303"}, truth, names), "right")
        self.assertEqual(bw.verdict(kind, {"refused": False, "figure": "2019-12: 297"}, truth, names), "wrong")

    def test_the_update_adds_jobs(self):
        before = self.sql("SELECT COUNT(*) FROM jobs WHERE strftime('%Y', opened) = '2019'")[0][0]
        self.sql(self.business["more"](700))
        self.assertEqual(self.sql("SELECT COUNT(*) FROM jobs WHERE strftime('%Y', opened) = '2019'")[0][0], before + 700)

    def test_the_admin_answers_by_the_repair_list(self):
        self.assertEqual(self.business["keys"]["jobs"], "job_id")
        self.assertEqual(self.business["date"], "opened")
        self.assertIn("pieces", self.business["added"])


if __name__ == "__main__":
    unittest.main()
