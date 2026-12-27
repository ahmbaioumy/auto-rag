"""The manual names only what the app has: every quoted name is an app text in use, every "?" leads to a real section."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

import yaml

from autorag.ui.manual_page import HELP_SECTIONS, help_section, render_manual

ROOT = Path(__file__).parents[1]
UI = ROOT / "ui"
MANUAL = (UI / "manual.en.md").read_text(encoding="utf-8")
KIT = ROOT.parent / "AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/config/strings.en.yaml"
COMING = re.compile(r"<!-- JOINER: ([\w-]+):start -->(.*?)<!-- JOINER: \1:end -->", re.S)
# the start of a longer app text, quoted without the part that changes each time
STARTS = {"Status: Ready": ("UI-ADMIN-MODEL-STATUS", "UI-ADMIN-MODEL-STATE-READY"), "Do you mean": ("MSG-SEM-70",),
          "I read your question as": ("PLAN-SAY-READ",)}


def _texts(node: object, out: dict[str, str]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if isinstance(value, str):
                out[str(key)] = value
            else:
                _texts(value, out)


class ManualContentTests(unittest.TestCase):
    def test_every_quoted_name_is_a_text_of_the_app(self) -> None:
        texts: dict[str, str] = {}
        for path in (UI / "strings.proposal.yaml", KIT):
            _texts(yaml.safe_load(path.read_text(encoding="utf-8")), texts)
        code = "".join(p.read_text(encoding="utf-8") for p in list(UI.glob("*.py")) + list((ROOT / "engine").glob("*.py")) + list(ROOT.glob("*.py"))
                       + list((UI / "templates").glob("*")))
        now = COMING.sub("", MANUAL)
        built = tuple(re.findall(r'["\']((?:UI|MSG)-[A-Za-z-]+-)["\'] *\+', code))  # keys the code builds from a beginning
        wrong = []
        for name in sorted(set(re.findall("“([^”]+)”", now))):
            if name in STARTS:
                self.assertTrue(all(key in texts for key in STARTS[name]), name)
                continue
            keys = [key for key, value in texts.items() if value == name]
            if not any(key in code or key.startswith(built) for key in keys):
                wrong.append(name)
        self.assertEqual(wrong, [])

    def test_every_link_and_every_admin_page_has_its_section(self) -> None:
        page = render_manual()
        sections = set(re.findall(r'<section id="([a-z0-9-]+)"', page))
        self.assertTrue(set(re.findall(r'href="#([a-z0-9-]+)"', page)) <= sections)
        self.assertTrue(set(HELP_SECTIONS.values()) <= sections)
        for path, section in (("/admin", "administration"), ("/admin/sources", "connect-data"),
                              ("/admin/data", "confirm-data"), ("/admin/users", "users-and-rights"),
                              ("/admin/update", "daily-update"), ("/admin/model/test", "choose-the-ai-model")):
            self.assertEqual(help_section(path), section, path)
        self.assertNotIn("JOINER", page)

    def test_what_is_not_there_yet_is_marked_as_coming(self) -> None:
        blocks = COMING.findall(MANUAL)
        self.assertEqual({name for name, _text in blocks}, {"sql-server"})
        self.assertTrue(all(text.strip().startswith("Coming later:") for _name, text in blocks))


if __name__ == "__main__":
    unittest.main()
