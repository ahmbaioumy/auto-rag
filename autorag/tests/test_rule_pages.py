"""Acceptance checks for the admin pages that explain report rules."""
from __future__ import annotations

import unittest

from autorag.ui import rule_pages_view


def say(key: str, **values: object) -> str:
    strings = {
        "add": "Add a report", "choose": "Choose a report file or a folder on this PC", "file": "Choose one report file from this PC",
        "folder": "Or choose a report folder from this PC", "read": "What will be read",
        "read_detail": "The app reads formula text and report instructions to explain the report.",
        "never_run": "Nothing in this file is ever run", "add_button": "Read this report", "overview": "Report overview",
        "understood": "Rules understood", "answer": "Need your answer", "unreadable": "Could not be read",
        "show_original": "Show the original", "question": "Please check this rule", "yes": "Yes", "no": "No",
        "later": "Later", "comparison": "Report comparison", "saved": "Saved report number", "calculated": "App number",
        "difference": "Difference", "place": "Place", "possible": "Possible reasons", "same": "Same in these results",
        "same_note": "This is evidence from the supplied report, not approval of the rule.", "private": "Closed area",
        "private_detail": "Content is hidden because it may contain private information.", "empty": "No reports have been added yet.",
        "error": "This report could not be shown. The saved report remains available.", "page": "Page {current}",
        "previous": "Previous page", "next": "Next page", "steps": "What this report does",
        "report_a": "Report A", "report_b": "Report B",
        "rules_navigation": "Pages of report rules", "back": "Back to report overview",
    }
    return strings[key].format(**values)


class RulePages(unittest.TestCase):
    def test_add_page_explains_file_read_and_never_run(self):
        html = rule_pages_view.page({"screen": "add"}, say, "csrf", 0, 25, 8)
        self.assertIn("Nothing in this file is ever run", html)
        self.assertEqual(html.count('type="file"'), 2)
        self.assertEqual(rule_pages_view.red_button_count(html), 1)

    def test_two_invented_reports_show_plain_step_overviews(self):
        reports = [
            {"name": "Depot Charges", "steps": ["Read deliveries", "Remove cancelled items"],
             "understood": 2, "needs_answer": 1, "unreadable": 0, "reasons": []},
            {"name": "Call Service", "steps": ["Read calls", "Count answers", "Compare with all calls"],
             "understood": 3, "needs_answer": 0, "unreadable": 1, "reasons": ["A helper file is missing"]},
        ]
        html = rule_pages_view.page({"screen": "overview", "reports": reports}, say, "csrf", 0, 25, 8)
        self.assertIn("Depot Charges", html)
        self.assertIn("Call Service", html)
        self.assertIn("A helper file is missing", html)
        self.assertNotIn("SELECT", html)
        self.assertEqual(rule_pages_view.red_button_count(html), 1)

    def test_question_compares_rules_and_offers_yes_no_later(self):
        html = rule_pages_view.page({"screen": "question", "title": "Calls answered on time",
                                     "today": "Today it says 18", "left": "Report A counts answered calls",
                                     "right": "Report B counts calls with a reply", "id": "q"}, say, "csrf", 0, 25, 8)
        for phrase in ("Today it says 18", "Report A counts answered calls", "Report B counts calls with a reply",
                       "Yes", "No", "Later"):
            self.assertIn(phrase, html)
        self.assertEqual(rule_pages_view.red_button_count(html), 1)

    def test_hostile_source_is_escaped_and_private_text_is_never_rendered(self):
        hostile = '<img src=x onerror="alert(1)">'
        html = rule_pages_view.page({"screen": "overview", "reports": [{
            "name": hostile, "steps": [hostile], "understood": 1, "needs_answer": 0,
            "unreadable": 0, "reasons": [], "private": True,
            "private_text": "DO_NOT_RENDER_SECRET_8351",
        }]}, say, "csrf", 0, 25, 8)
        self.assertNotIn("<img src=x", html)
        self.assertNotIn("DO_NOT_RENDER_SECRET_8351", html)
        self.assertIn("Closed area", html)

    def test_two_hundred_rules_are_grouped_and_paged(self):
        rules = [{"name": f"Measure {index}", "state": "understood"} for index in range(200)]
        html = rule_pages_view.page({"screen": "overview", "reports": [{
            "name": "Depot Charges", "steps": [], "understood": 200, "needs_answer": 0,
            "unreadable": 0, "reasons": [], "rules": rules,
        }]}, say, "csrf", 0, 25, 8)
        self.assertIn("Measure 0", html)
        self.assertNotIn("Measure 199", html)
        self.assertIn("Page 1", html)
        self.assertIn("Next page", html)
        later = rule_pages_view.page({"screen": "overview", "reports": [{
            "name": "Depot Charges", "steps": [], "understood": 200, "needs_answer": 0,
            "unreadable": 0, "reasons": [], "rules": rules,
        }]}, say, "csrf", page_number=7, page_size=25, step_limit=8)
        self.assertIn("Measure 199", later)

    def test_each_screen_has_one_red_action_and_plain_page_labels(self):
        screens = [
            {"screen": "empty"}, {"screen": "error"}, {"screen": "private"},
            {"screen": "comparison", "saved": "2", "calculated": "2", "difference": "0", "place": "Summary B2",
             "same": True, "possible_reasons": []},
        ]
        for item in screens:
            html = rule_pages_view.page(item, say, "csrf", 0, 25, 8)
            self.assertEqual(rule_pages_view.red_button_count(html), 1, item["screen"])
        labels = rule_pages_view.page({"screen": "add"}, say, "csrf", 0, 25, 8)
        for jargon in ("SELECT", "JOIN", "CASE", "CTE", "binding", "aggregate"):
            self.assertNotIn(jargon.casefold(), labels.casefold())


if __name__ == "__main__":
    unittest.main()
