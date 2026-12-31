"""The settings pages of the new core: what an administrator sees, changes, exports and imports."""
from __future__ import annotations

import ast
import html
import json
import re
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import yaml

from autorag.engine import core_options
from autorag.engine.build_prompts import Instructions, settings
from autorag.engine.config import ConfigService
from autorag.tests.test_app6_integrated import _PACK
from autorag.tests.test_app8_admin_users import _HOST, AdminWorld
from autorag.ui import build_settings_pages as pages

ROOT = Path(__file__).resolve().parents[2]
G1 = yaml.safe_load((ROOT / "autorag" / "config" / "g1_config.yaml").read_text(encoding="utf-8"))
BASE = "/admin/core-settings"


def visible(page: str) -> str:
    """The words a person reads inside the page's main part."""
    body = page[page.index("<main"):page.index("</main>")]
    return html.unescape(re.sub(r"<[^>]*>", " ", body))


def red_buttons(page: str) -> list[str]:
    body = page[page.index("<main"):page.index("</main>")]
    return [tag for tag in re.findall(r"<(?:button|a)\b[^>]*>", body)
            if ("<button" in tag and "class=" not in tag) or ('class="button-link"' in tag)]


class OneList(unittest.TestCase):
    def test_every_setting_of_the_new_core_is_listed_exactly_once(self):
        shown, hidden = set(core_options.rules()), core_options.left_out()
        everything = {f"{section}.{key}" for section in core_options.SECTIONS for key in G1[section]}
        self.assertFalse(shown & set(hidden))
        self.assertEqual(shown | set(hidden), everything)
        self.assertTrue(all(reason.strip() for reason in hidden.values()))

    def test_every_start_value_is_allowed_and_has_plain_words(self):
        for rule in core_options.rules().values():
            self.assertTrue(core_options.value_allowed(rule.section, rule.key, rule.default), rule.dotted)
            words = pages.texts()["settings"][rule.dotted]
            self.assertEqual(len(words), 4, rule.dotted)
            name, help_ = words[0], words[1]
            self.assertNotEqual(name.casefold(), help_.casefold(), rule.dotted)
            self.assertNotIn(name.casefold(), (rule.key, rule.key.replace("_", " ")), rule.dotted)
            for text in words:
                self.assertTrue(text.strip(), rule.dotted)
                self.assertNotRegex(text, r"[a-z]_[a-z]", rule.dotted)
            for choice in rule.choices:
                self.assertIn(choice, pages.texts()["choices"], rule.dotted)
        self.assertEqual(set(pages.texts()["settings"]), set(core_options.rules()))

    def test_every_share_is_shown_as_percent(self):
        for rule in core_options.rules().values():
            if rule.unit == "share":
                self.assertEqual(rule.scale, 0.01, rule.dotted)

    def test_which_sections_can_be_changed_stands_in_one_place(self):
        self.assertEqual(sorted(s for _title, sections in pages.GROUPS.values() for s in sections),
                         sorted(core_options.SECTIONS))
        for name in ("engine/config.py", "ui/build_settings_pages.py"):
            self.assertNotIn('"copy_writer", "generated_measures"', (ROOT / "autorag" / name).read_text(encoding="utf-8"))

    def test_the_engine_does_not_depend_on_the_pages(self):
        for name in ("config.py", "core_options.py"):
            tree = ast.parse((ROOT / "autorag" / "engine" / name).read_text(encoding="utf-8"))
            used = [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
            used += [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
            self.assertFalse([module for module in used if module.startswith("autorag.ui")], name)

    def test_values_outside_the_rules_are_refused(self):
        for section, key, value in (("build", "read_columns", 99), ("build", "read_columns", 4.5),
                                    ("build", "read_columns", True), ("build", "read_fields", []),
                                    ("answer", "one_reader", "both"), ("topic_table", "unit_jump_factors", ["x"]),
                                    ("topic_table", "conversion_far_ratio", float("nan")),
                                    ("build_route", "journal_file", "../x.sqlite"), ("build", "unknown", 1)):
            self.assertFalse(core_options.value_allowed(section, key, value), (section, key, value))

    def test_per_table_missing_row_rules_are_checked_before_they_are_saved(self):
        self.assertTrue(core_options.value_allowed("update", "missing_rows_by_table",
                                                   {"main.orders": {"mode": "retain_history", "keeps_days": 45}}))
        self.assertFalse(core_options.value_allowed("update", "missing_rows_by_table",
                                                    {"main.orders": {"mode": "discard_everything"}}))

    def test_the_build_reads_the_saved_instruction(self):
        instructions = Instructions(prompt_loader=lambda key: "saved: " + key)
        self.assertEqual(instructions.get("read_table"), "saved: build_read_table_prompt")
        self.assertEqual(settings({"read_columns": 5})["read_columns"], 5)

    def test_no_address_or_password_leaves_inside_a_value(self):
        clean, left = pages.safe_export({
            "prompts": {"build_read_table_prompt": "Ask http://intranet.example.local/x first.",
                        "build_read_text_prompt": "Sign in with password: Planted123",
                        "build_connect_text_prompt": "Compare the columns."},
            "topic_table": {"index_columns": ["region", "10.20.30.40"]},
            "build": {"read_columns": 4, "api_key": "PLANTED"}})
        self.assertEqual(clean, {"prompts": {"build_connect_text_prompt": "Compare the columns."},
                                 "build": {"read_columns": 4}})
        self.assertEqual(sorted(left), ["build.api_key", "prompts.build_read_table_prompt",
                                        "prompts.build_read_text_prompt", "topic_table.index_columns"])
        self.assertFalse(pages.safe_export({"prompts": {k: core_options.default_prompt(k)
                                                        for k in core_options.PROMPTS}})[1])


class Pages(unittest.TestCase):
    def setUp(self):
        self.world = AdminWorld(self, pack=_PACK)
        self.svc = self.world.app.svc
        self.admin = self.world.signed_in("ada")
        self.file = core_options.options_file(self.svc.settings_file())

    def get(self, path):
        response = self.admin.get(BASE + path, headers=_HOST)
        self.assertEqual(response.status_code, 200, path + response.text[:300])
        return response.text

    def send(self, path, data):
        return self.world.post(self.admin, BASE + path, data)

    def marker(self, response):
        self.assertEqual(response.status_code, 200, response.text[:300])
        return re.search(r'name="marker" value="([^"]+)"', response.text).group(1)

    def test_every_page_is_plain_and_has_one_red_button(self):
        keys = {rule.key for rule in core_options.rules().values() if "_" in rule.key}
        for path in ["", *("/group/" + group for group in pages.GROUPS), "/file", "/instructions"]:
            page = self.get(path)
            self.assertEqual(len(red_buttons(page)), 1, (path, red_buttons(page)))
            if path == "/instructions":
                continue  # the instruction texts for the AI are shown as they are
            words = visible(page)
            self.assertFalse([key for key in keys if re.search(rf"\b{key}\b", words)], path)
            self.assertNotRegex(words, r"\b(?:CORE|BUILD|UI|MSG)-[A-Z-]{3,}", path)
        reading = self.get("/group/reading")
        self.assertIn('class="switch"', reading)
        self.assertIn('type="number"', reading)
        self.assertIn("Recommended:", visible(reading))
        lists = [r for r in pages.rules_of("reading") if r.kind == "lines"]
        self.assertEqual(reading.count("<textarea"), len(lists))  # one box for each list of words, no other
        self.assertEqual(reading.count("/group/reading\""), 1)  # one form, one save button

    def test_search_finds_by_the_words_on_the_page(self):
        found = self.get("?q=smallest+group+of+people")
        self.assertIn("Smallest group of people shown", found)
        self.assertNotIn("Columns read in one go", found)
        self.assertIn("Settings found: 0", self.get("?q=min_persons_in_group"))

    def test_share_settings_are_percent_and_round_trip_without_rounding(self):
        page = self.get("/group/checks")
        self.assertIn('name="v:generated_measures.person_value_share" type="number"', page)
        self.assertIn("%", page)
        self.assertIn("From 0 to 100 %", page)
        field = "v:generated_measures.person_value_share"
        response = self.send("/group/checks", {field: "5"})
        self.assertAlmostEqual(self.svc.engine_setting("generated_measures", "person_value_share"), 0.8)
        self.assertEqual(self.send("/confirm", {"marker": self.marker(response)}).status_code, 303)
        self.assertEqual(self.svc.engine_setting("generated_measures", "person_value_share"), 0.05)
        self.assertIn('value="5"', self.get("/group/checks"))
        response = self.send("/group/checks", {field: "5.1234567"})
        self.assertAlmostEqual(self.svc.engine_setting("generated_measures", "person_value_share"), 0.05)
        self.assertEqual(self.send("/confirm", {"marker": self.marker(response)}).status_code, 303)
        self.assertAlmostEqual(self.svc.engine_setting("generated_measures", "person_value_share"), 0.051234567)
        self.assertIn('value="5.1234567"', self.get("/group/checks"))
        for bad in ("abc", "101"):
            response = self.send("/group/checks", {field: bad})
            self.assertEqual(response.status_code, 400)
            self.assertAlmostEqual(self.svc.engine_setting("generated_measures", "person_value_share"), 0.051234567)

    def test_protection_warning_is_once_and_confirmation_is_still_required(self):
        page = self.get("/group/checks")
        self.assertEqual(page.count("CORE-PROTECTED-WARNING"), 0)
        self.assertEqual(page.count("privacy of people"), 1)
        self.assertIn("protects people's privacy", html.unescape(page))
        first = self.send("/group/checks", {"v:generated_measures.min_persons_in_group": "3"})
        marker = self.marker(first)
        self.assertEqual(self.svc.engine_setting("generated_measures", "min_persons_in_group"), 5)
        self.assertEqual(self.send("/confirm", {"marker": marker}).status_code, 303)
        self.assertEqual(self.svc.engine_setting("generated_measures", "min_persons_in_group"), 3)

    def test_chat_settings_are_grouped_and_search_link_opens_the_closed_group(self):
        page = self.get("/group/chat")
        top = page.split('<details class="more', 1)[0]
        self.assertEqual(top.count('<article class="opt"'), len(pages._layout("chat")[0]))
        self.assertLessEqual(top.count('<article class="opt"'), 8)
        self.assertIn('id="o-s-answer-live_source"', top)
        self.assertEqual(page.count('<details class="more advanced"'), 1)
        self.assertIn('class="opt-search"', page)
        every = [rule.dotted for rule in pages.rules_of("chat")]  # nothing is removed, nothing shown twice
        self.assertEqual(sorted(re.findall(r'id="o-s-([^"]+)"', page)), sorted(n.replace(".", "-") for n in every))
        found = self.get("?q=whole question")
        match = re.search(r'href="(/admin/core-settings/group/chat\?at=answer\.read_whole_sentence#[^"]+)"', found)
        self.assertIsNotNone(match)
        opened = self.get(match.group(1).split("#")[0].removeprefix(BASE))
        self.assertTrue(self.is_open(opened, "answer.read_whole_sentence"))
        self.assertFalse(self.is_open(page, "answer.read_whole_sentence"))

    def is_open(self, page, dotted):
        """Whether the setting is visible at the start: outside every list, or in one that stays open with the script."""
        before = page[:page.index('id="o-s-{}"'.format(dotted.replace(".", "-")))]
        start = before.rfind("<details")
        if start < before.rfind("</details>") or start < 0:
            return True
        tag = before[start:before.index(">", start) + 1]
        return " open" in tag and "data-close" not in tag

    def test_every_percent_comes_back_as_typed(self):
        ctx = SimpleNamespace(config=self.svc)
        dotted = "generated_measures.person_value_share"
        rule = core_options.rules()[dotted]
        for tenth in range(1, 1001):
            text = format((Decimal(tenth) / 10).normalize(), "f")
            changes, errors = pages.read_form(ctx, "checks", {"v:" + dotted: text})
            self.assertEqual(errors, {}, text)
            stored = changes.get(dotted, self.svc.engine_setting("generated_measures", "person_value_share"))
            self.assertEqual(stored, float(Decimal(text) / 100), text)
            self.assertEqual(pages.shown(ctx, rule, stored), text)

    def test_a_size_is_stored_whole_and_a_fraction_that_does_not_fit_is_said(self):
        ctx = SimpleNamespace(config=self.svc)
        for dotted, text, stored in (("build_route.file_max_bytes", "1.5", 1_500_000),
                                     ("topic_table.build_cache_kib", "2.5", 2560),
                                     ("copy_writer.largest_copy_bytes", "1.5", 1_572_864)):
            group = pages.group_of(core_options.rules()[dotted])
            changes, errors = pages.read_form(ctx, group, {"v:" + dotted: text})
            self.assertEqual((changes, errors), ({dotted: stored}, {}))
            self.assertIs(type(changes[dotted]), int)
        for dotted, text in (("build_route.file_max_bytes", "1.0000001"), ("topic_table.build_cache_kib", "2.0001"),
                             ("copy_writer.largest_copy_bytes", "1.1")):
            group = pages.group_of(core_options.rules()[dotted])
            changes, errors = pages.read_form(ctx, group, {"v:" + dotted: text})
            self.assertEqual(changes, {})
            self.assertIn("cannot be stored exactly", errors[dotted])

    def test_an_error_in_a_closed_list_opens_it_and_takes_the_focus(self):
        page = self.get("/group/chat")
        for start in ('<details class="more chat-more"', '<details class="more"'):
            inside = page[page.index(start):]
            dotted = re.search(r'name="v:([^"]+)" type="number"', inside).group(1)
            self.assertFalse(self.is_open(page, dotted), dotted)
            response = self.send("/group/chat", {"v:" + dotted: "abc"})
            self.assertEqual(response.status_code, 400)
            self.assertTrue(self.is_open(response.text, dotted), dotted)
            self.assertIn('autofocus name="v:{}"'.format(dotted), response.text)
            self.assertEqual(response.text.count(" autofocus "), 1)

    def test_a_second_yes_leads_back_to_the_setting_in_its_list(self):
        dotted = "generated_measures.person_distinct_share"
        where = "at={0}#o-s-{1}".format(dotted, dotted.replace(".", "-"))
        first = self.send("/group/checks", {"v:" + dotted: "33"})
        self.assertIn("/group/checks?" + where, first.text)  # cancel
        done = self.send("/confirm", {"marker": self.marker(first)})
        self.assertEqual(done.headers["location"], BASE + "/group/checks?saved=1&" + where)
        page = self.get("/group/checks?saved=1&at=" + dotted)
        self.assertTrue(self.is_open(page, dotted))
        self.assertFalse(self.is_open(self.get("/group/checks"), dotted))

    def test_a_refused_form_keeps_switches_as_they_were_set(self):
        response = self.send("/group/reading", {"v:build.read_columns": "99", "h:build_route.new_build": "1",
                                                "v:build_route.new_build": "on"})
        self.assertEqual(response.status_code, 400)
        self.assertRegex(response.text, r'name="v:build_route\.new_build" value="on" checked')

    def test_the_lists_are_open_without_the_script_and_the_script_is_there(self):
        page = self.get("/group/chat")
        lists = re.findall(r"<details class=\"more[^>]*>", page)
        self.assertGreater(len(lists), 1)
        self.assertTrue(all(tag.endswith(" open data-close>") for tag in lists), lists)
        self.assertIn('<script src="/static/lists.js" defer></script>', page)
        self.assertEqual(self.admin.get("/static/lists.js", headers=_HOST).status_code, 200)

    def test_only_an_administrator_with_the_form_token_changes_something(self):
        user = self.world.signed_in("ann")
        self.assertEqual(user.get(BASE, headers=_HOST).status_code, 403)
        forged = self.admin.post(BASE + "/group/reading", data={"v:build.read_columns": "5"}, headers=_HOST)
        self.assertEqual(forged.status_code, 403)
        self.assertEqual(self.svc.engine_setting("build", "read_columns"), 4)

    def test_one_save_takes_several_values_and_a_new_start_keeps_them(self):
        response = self.send("/group/reading", {"v:build.read_columns": "5", "v:build.max_codes": "20",
                                                "h:build_route.new_build": "1", "v:build_route.new_build": "on",
                                                "v:build_route.file_max_bytes": "50"})
        self.assertEqual(response.status_code, 303, response.text[:600])
        again = ConfigService(user_config_path=self.svc.settings_file())
        self.assertEqual([again.engine_setting("build", "read_columns"), again.engine_setting("build", "max_codes"),
                          again.engine_setting("build_route", "new_build"),
                          again.engine_setting("build_route", "file_max_bytes")], [5, 20, True, 50_000_000])
        page = self.get("/group/reading")
        self.assertIn("changed", page)
        self.assertEqual(self.send("/reset", {"name": "build.read_columns"}).status_code, 303)
        self.assertEqual(self.svc.engine_setting("build", "read_columns"), 4)

    def test_a_wrong_value_saves_nothing_and_says_why(self):
        response = self.send("/group/reading", {"v:build.read_columns": "99", "v:build.max_codes": "20"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("Columns read in one go: enter a number. From 1 to 16 columns.", html.unescape(response.text))
        self.assertIn('value="99"', response.text)
        self.assertEqual(self.svc.engine_setting("build", "max_codes"), 12)

    def test_a_protecting_setting_needs_a_second_yes(self):
        first = self.send("/group/checks", {"v:generated_measures.min_persons_in_group": "3"})
        marker = self.marker(first)
        self.assertIn("privacy of people", first.text)
        self.assertEqual(self.svc.engine_setting("generated_measures", "min_persons_in_group"), 5)
        self.assertEqual(self.send("/confirm", {"marker": marker}).status_code, 303)
        self.assertEqual(self.svc.engine_setting("generated_measures", "min_persons_in_group"), 3)
        self.assertEqual(self.send("/confirm", {"marker": marker}).status_code, 409)

    def test_instructions_are_checked_confirmed_and_used(self):
        key = "build_question_wording_prompt"
        self.assertEqual(self.send("/instructions", {"v:" + key: "  "}).status_code, 400)
        marker = self.marker(self.send("/instructions", {"v:" + key: "Ask short questions. PLANTED-MARK"}))
        self.assertNotIn("PLANTED-MARK", self.svc.load_prompt(key))
        self.assertEqual(self.send("/confirm", {"marker": marker}).status_code, 303)
        self.assertEqual(Instructions(prompt_loader=self.svc.load_prompt).get("question_wording"),
                         "Ask short questions. PLANTED-MARK")

    def test_import_never_changes_a_protected_setting_silently(self):
        payload = json.dumps({"build": {"read_columns": 6},
                              "generated_measures": {"min_persons_in_group": 2}})
        preview = self.send("/import", {"payload": payload})
        words = visible(preview.text)
        self.assertIn("Columns read in one go", words)
        self.assertIn("Protected settings", words)
        self.assertEqual(self.send("/confirm", {"marker": self.marker(preview)}).status_code, 303)
        self.assertEqual(self.svc.engine_setting("build", "read_columns"), 6)
        self.assertEqual(self.svc.engine_setting("generated_measures", "min_persons_in_group"), 5)
        preview = self.send("/import", {"payload": payload})
        done = self.send("/confirm", {"marker": self.marker(preview), "protected_too": "on"})
        self.assertEqual(done.status_code, 303)
        self.assertEqual(self.svc.engine_setting("generated_measures", "min_persons_in_group"), 2)
        for bad in ("{", json.dumps({"build": {"unknown": 1}}), json.dumps({"build": {"read_columns": 99}})):
            self.assertEqual(self.send("/import", {"payload": bad}).status_code, 400, bad)

    def test_export_holds_the_values_and_says_what_it_left_out(self):
        core_options.write(self.file, {"prompts.build_read_text_prompt": "Look at http://10.1.2.3/ first."})
        exported = self.get("/export")
        self.assertNotIn("10.1.2.3", exported)
        self.assertEqual(json.loads(exported)["build"]["read_columns"], 4)
        self.assertIn("Understanding documents", visible(self.get("/file")))
        again = self.send("/import", {"payload": exported})
        self.assertIn("The file changes nothing", visible(again.text))

    def test_the_file_is_read_once_per_change(self):
        core_options.write(self.file, {"build.read_columns": 5})
        with mock.patch.object(core_options, "_read", wraps=core_options._read) as read:
            for _ in range(20):
                self.assertEqual(self.svc.engine_setting("build", "read_columns"), 5)
            self.assertEqual(read.call_count, 0)
            self.file.write_text("build:\n  read_columns: 7\n# changed by hand\n", encoding="utf-8")
            for _ in range(20):
                self.assertEqual(self.svc.engine_setting("build", "read_columns"), 7)
            self.assertLessEqual(read.call_count, 2)  # the file and its last good copy

    def test_a_damaged_file_is_said_and_the_last_good_version_stays(self):
        core_options.write(self.file, {"build.read_columns": 5})
        self.file.write_text("build: [unclosed", encoding="utf-8")
        self.assertEqual(self.svc.engine_setting("build", "read_columns"), 5)
        for page in (self.get(""), self.get("/group/reading"), self.admin.get("/admin", headers=_HOST).text):
            self.assertIn("uses the last good version", page)
        self.assertEqual(self.send("/group/reading", {"v:build.max_codes": "20"}).status_code, 303)
        self.assertIn("unclosed", self.file.with_name(self.file.name + ".damaged").read_text(encoding="utf-8"))
        self.assertEqual(self.svc.engine_setting("build", "read_columns"), 5)
        self.file.write_text("build:\n  read_columns: 99\n  max_codes: 30\n", encoding="utf-8")
        self.assertEqual(self.svc.engine_setting("build", "max_codes"), 30)
        self.assertIn("Some saved values cannot be used: Columns read in one go", visible(self.get("")))


if __name__ == "__main__":
    unittest.main()
