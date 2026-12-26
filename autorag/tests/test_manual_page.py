"""Help content stays linked to real app sections and visible button names."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

import yaml


UI = Path(__file__).parents[1] / "ui"
MANUAL = UI / "manual.en.md"


class ManualContentTests(unittest.TestCase):
    def test_every_help_fragment_link_has_a_section(self) -> None:
        content = MANUAL.read_text(encoding="utf-8")
        section_ids = {
            re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-")
            for title in re.findall(r"^## (.+)$", content, flags=re.MULTILINE)
        }
        targets = re.findall(r"\]\(#([a-z0-9-]+)\)", content)
        self.assertTrue(targets)
        self.assertTrue(set(targets) <= section_ids)

    def test_each_quoted_button_name_is_in_the_app_text_catalogue(self) -> None:
        content = MANUAL.read_text(encoding="utf-8")
        catalogue = yaml.safe_load((UI / "strings.proposal.yaml").read_text(encoding="utf-8"))
        app_texts = {str(value) for value in catalogue.values() if isinstance(value, str)}
        names = re.findall(r"^Button: “([^”]+)”$", content, flags=re.MULTILINE)
        self.assertTrue(names)
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(set(names) <= app_texts, sorted(set(names) - app_texts))

    def test_manual_covers_requested_sections_and_joiner_blocks(self) -> None:
        content = MANUAL.read_text(encoding="utf-8")
        for section in ("### First steps for the admin", "## Asking", "## Glossary",
                        "## When something does not work"):
            self.assertIn(section, content)
        self.assertIn("<!-- JOINER: askplan:start -->", content)
        self.assertIn("<!-- JOINER: askplan:end -->", content)
        self.assertIn("<!-- JOINER: app-update2:start -->", content)
        self.assertIn("<!-- JOINER: app-update2:end -->", content)

    def test_help_route_and_admin_question_link_are_wired(self) -> None:
        server = (UI / "server.py").read_text(encoding="utf-8")
        self.assertIn('@app.get("/help")', server)
        target = re.search(r'href="/help#([a-z0-9-]+)"', server)
        self.assertIsNotNone(target)
        sections = {
            re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-")
            for title in re.findall(r"^## (.+)$", MANUAL.read_text(encoding="utf-8"), flags=re.MULTILINE)
        }
        self.assertIn(target.group(1), sections)
        self.assertIn('"UI-HELP-QUESTION"', server)


if __name__ == "__main__":
    unittest.main()
