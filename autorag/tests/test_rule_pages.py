"""The admin pages of the report rules: plain words, escaped, one red button, long lists in pages."""
from __future__ import annotations

import re
import unittest

from autorag.ui import rule_pages_view


def say(key: str, **values: object) -> str:
    return (key.replace("_", " ") + " " + " ".join(str(v) for v in values.values())).strip()


def red(html: str) -> int:
    return len(re.findall(r'<a class="button-link"', html)) \
        + sum('secondary' not in found for found in re.findall(r"<button([^>]*)>", html))


def overview(items: list) -> dict:
    return {"screen": "overview", "waiting": 1, "changed": True, "reports": [{"name": "calls.xlsm", "items": items}]}


def item(name: str, state: str = "question", link: str = "1", why: str = "") -> dict:
    return {"name": name, "macro": "Daily", "state": state, "link": link, "why": why}


class RulePages(unittest.TestCase):
    def test_every_screen_has_one_red_action(self):
        question = {"screen": "question", "id": "q", "title": "t", "text": "x",
                    "sides": [{"head": "h", "number": "1", "label": "", "text": "y", "choice": ""}],
                    "choices": [("yes", "Yes"), ("no", "No"), ("later", "Later")]}
        for data in ({"screen": "empty"}, {"screen": "add"}, {"screen": "no_build"}, {"screen": "error"}, question,
                     overview([item("one"), item("two")])):
            self.assertEqual(red(rule_pages_view.page(data, say, "c")), 1, data["screen"])

    def test_where_numbers_differ_later_is_the_red_button_and_buttons_stand_in_rows(self):
        question = {"screen": "question", "id": "q", "title": "t", "text": "x", "warn": "differs", "no_default": True,
                    "sides": [], "choices": [("yes", "Yes"), ("no", "No"), ("later", "Later")]}
        html = rule_pages_view.page(question, say, "c")
        self.assertEqual(red(html), 1)
        self.assertIn('<button type="submit" name="choice" value="later">', html)
        self.assertIn('<div class="button-row"><button', html)

    def test_the_lines_of_a_not_understood_calculation_are_shown_escaped(self):
        html = rule_pages_view.page(overview([{**item("one", "unread", ""), "lines": "x = '<b>'"}]), say, "c")
        self.assertIn("show lines", html)
        self.assertIn("&lt;b&gt;", html)
        self.assertNotIn("<b>", html)

    def test_text_from_a_file_is_escaped(self):
        hostile = '<img src=x onerror="alert(1)">'
        html = rule_pages_view.page(overview([item(hostile, "unread", "", hostile)]), say, "c")
        self.assertNotIn("<img", html)

    def test_two_hundred_calculations_are_paged(self):
        data = overview([item(f"figure {n}") for n in range(200)])
        first = rule_pages_view.page(data, say, "c", 0, 25)
        self.assertIn("figure 0<", first)
        self.assertNotIn("figure 199<", first)
        self.assertIn("figure 199<", rule_pages_view.page(data, say, "c", 7, 25))


if __name__ == "__main__":
    unittest.main()
