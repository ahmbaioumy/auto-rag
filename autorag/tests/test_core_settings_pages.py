"""Admin settings coverage uses the same configuration catalogue that supplies runtime defaults."""
from __future__ import annotations

import json
import re
import unittest

from autorag.tests.test_app6_integrated import _PACK
from autorag.tests.test_app8_admin_users import _HOST, AdminWorld

from autorag.ui import build_settings_pages
from autorag.engine.build_prompts import Instructions, settings


class SettingsCatalogue(unittest.TestCase):
    def test_instruction_loader_supplies_the_saved_build_prompt(self):
        instructions = Instructions(prompt_loader=lambda key: "saved: " + key)
        self.assertEqual(instructions.get("read_table"), "saved: build_read_table_prompt")

    def test_build_settings_accept_the_values_loaded_by_the_service(self):
        self.assertEqual(settings({"read_columns": 5})["read_columns"], 5)

    def test_every_configured_core_setting_is_present_once(self):
        catalog = build_settings_pages.catalogue()
        for section in build_settings_pages.CORE_SECTIONS:
            config = build_settings_pages.read_config_section(section)
            shown = [row["key"] for row in catalog if row["section"] == section]
            self.assertEqual(sorted(shown), sorted(config), section)
            self.assertEqual(len(shown), len(set(shown)), section)
            for row in (row for row in catalog if row["section"] == section):
                for key in ("name", "help", "default", "range", "recommended", "when"):
                    self.assertIn(key, row, (section, row["key"], key))

    def test_block_messages_keep_their_required_placeholders(self):
        row = next(row for row in build_settings_pages.catalogue() if row["section"] == "topic_table" and row["key"] == "texts")
        changed = dict(row["default"])
        changed["group_open"] = "The group is not approved yet."
        self.assertFalse(build_settings_pages.value_allowed(row, changed))

    def test_document_limits_and_file_names_obey_their_product_ranges(self):
        rows = {(row["section"], row["key"]): row for row in build_settings_pages.catalogue()}
        self.assertFalse(build_settings_pages.value_allowed(rows[("build_route", "file_max_rows")], 0))
        self.assertTrue(build_settings_pages.value_allowed(rows[("build_route", "file_max_rows")], 300000))
        self.assertFalse(build_settings_pages.value_allowed(rows[("build_route", "journal_file")], "../outside.sqlite"))
        self.assertTrue(build_settings_pages.value_allowed(rows[("build_route", "journal_file")], "new-journal.sqlite"))

    def test_export_removes_secret_and_company_address_fields(self):
        safe = build_settings_pages.safe_export({"build": {"read_columns": 4, "api_key": "PLANTED-SECRET",
                                                               "company_address": "PLANTED-ADDRESS", "server": "PLANTED-HOST",
                                                               "service_key": "PLANTED-KEY", "access_token": "PLANTED-TOKEN",
                                                               "address_value_share": 0.5}})
        self.assertEqual(safe, {"build": {"read_columns": 4, "address_value_share": 0.5}})
        self.assertNotIn("PLANTED-SECRET", str(safe))
        self.assertNotIn("PLANTED-ADDRESS", str(safe))
        self.assertNotIn("PLANTED-HOST", str(safe))
        self.assertNotIn("PLANTED-KEY", str(safe))
        self.assertNotIn("PLANTED-TOKEN", str(safe))

    def test_import_rejects_unknown_or_out_of_range_entries(self):
        self.assertIsNone(build_settings_pages.validate_import({"build": {"unknown_setting": 1}}))
        self.assertIsNone(build_settings_pages.validate_import({"build": {"read_columns": 99}}))
        self.assertIsNotNone(build_settings_pages.validate_import({"build": {"read_columns": 5}}))

    def test_values_outside_the_declared_range_are_refused(self):
        row = next(row for row in build_settings_pages.catalogue() if row["section"] == "build" and row["key"] == "read_columns")
        upper = build_settings_pages._range(row)[1]
        self.assertFalse(build_settings_pages.value_allowed(row, int(upper + 1)))
        self.assertTrue(build_settings_pages.value_allowed(row, row["default"]))


    def test_instruction_editor_keeps_every_placeholder_from_the_product_prompt(self):
        for key in build_settings_pages.BUILD_PROMPTS:
            current = build_settings_pages.default_prompt(key)
            placeholders = build_settings_pages.prompt_placeholders(current)
            self.assertTrue(build_settings_pages.prompt_is_valid(current, placeholders))
            if placeholders:
                missing = current.replace("{" + placeholders[0] + "}", "")
                self.assertFalse(build_settings_pages.prompt_is_valid(missing, placeholders), key)


class SettingsRoutes(unittest.TestCase):
    def test_normal_user_is_refused_and_admin_change_requires_csrf(self):
        world = AdminWorld(self, pack=_PACK)
        admin = world.signed_in("ada")
        user = world.signed_in("ann")
        self.assertEqual(user.get("/admin/core-settings", headers=_HOST).status_code, 403)
        page = admin.get("/admin/core-settings", headers=_HOST)
        self.assertEqual(page.status_code, 200)
        search = admin.get("/admin/core-settings?q=columns", headers=_HOST)
        self.assertIn("Columns of one table", search.text)
        self.assertNotIn("Room for instructions", search.text)
        self.assertEqual(admin.post("/admin/core-settings/save", data={"section": "build", "key": "read_columns",
                         "value": "5"}, headers=_HOST).status_code, 403)
        response = world.post(admin, "/admin/core-settings/save", {"section": "build", "key": "read_columns", "value": "5"})
        self.assertEqual(response.status_code, 303)
        self.assertEqual(world.app.svc.engine_setting("build", "read_columns"), 5)
        key = "build_question_wording_prompt"
        original = world.app.svc.load_prompt(key)
        bad = world.post(admin, "/admin/core-settings/instruction", {"key": key, "value": "Return {question} only."})
        self.assertEqual(bad.status_code, 400)
        good = world.post(admin, "/admin/core-settings/instruction", {"key": key, "value": original + " Keep {measure}."})
        self.assertEqual(good.status_code, 303)
        self.assertIn("{measure}", world.app.svc.load_prompt(key))
        exported = admin.get("/admin/core-settings/export", headers=_HOST)
        self.assertEqual(exported.status_code, 200)
        self.assertNotIn("PLANTED-SECRET", exported.text)
        preview = world.post(admin, "/admin/core-settings/import", {"payload": json.dumps({"build": {"read_columns": 6}})})
        self.assertEqual(preview.status_code, 200)
        self.assertIn("build.read_columns", preview.text)
        self.assertIn("6", preview.text)
        marker = re.search(r'name="preview" value="([^"]+)"', preview.text).group(1)
        confirmed = world.post(admin, "/admin/core-settings/import-confirm", {"preview": marker})
        self.assertEqual(confirmed.status_code, 303)
        self.assertEqual(world.app.svc.engine_setting("build", "read_columns"), 6)


if __name__ == "__main__":
    unittest.main()
