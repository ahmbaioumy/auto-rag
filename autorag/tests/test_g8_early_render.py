"""Tests for the slice-one G8 shell and settings renderer."""

from __future__ import annotations

import unittest
from pathlib import Path

from autorag.ui.render import render_app_shell, render_settings_page


ROOT = Path(__file__).resolve().parents[1]


def fake_metadata() -> dict[str, object]:
    return {
        "app_title": "Example Assistant",
        "settings_title": "Settings",
        "navigation": [{"label": "Settings", "href": "/settings"}],
        "groups": [
            {
                "label": "Basic",
                "action": "/settings/basic",
                "csrf_token": "token",
                "present_fields_name": "present_fields",
                "null_fields_name": "null_fields",
                "enum_choice_suffix": "__choice",
                "settings": [
                    {
                        "key": "privacy.mask_customer_data",
                        "admin_label": "Hide customer details",
                        "description": "Hide customer details in answers.",
                        "help": "Keep this on for normal use.",
                        "value": True,
                        "default": True,
                        "recommended": True,
                        "allowed": [True, False],
                        "type": "bool",
                        "tier": "basic",
                        "locked": False,
                        "locked_reason": "",
                        "secret": False,
                    }
                ],
            }
        ],
    }


class EarlyRenderTests(unittest.TestCase):
    def test_shell_uses_plain_metadata_and_escapes_values(self) -> None:
        metadata = fake_metadata()
        metadata["app_title"] = "A & <B>"
        html = render_app_shell(metadata, "<main>safe</main>")
        self.assertIn("A &amp; &lt;B&gt;", html)
        self.assertIn("<main>safe</main>", html)
        self.assertIn('href="/settings"', html)

    def test_settings_page_renders_value_and_all_metadata(self) -> None:
        html = render_settings_page(fake_metadata(), {"UI-DEFAULT": "Default", "UI-RECOMMENDED": "Recommended", "UI-ALLOWED": "Allowed values", "UI-LEVEL": "Level", "UI-LOCKED": "Locked", "UI-HIDDEN": "Hidden", "UI-ON": "On", "UI-OFF": "Off", "UI-EMPTY": "Empty", "UI-NONE": "None", "UI-NONE-SELECTED": "None selected", "UI-CHANGED-ON-PAGE": "Changed on its own page", "UI-NOT-DECIDED": "Not decided yet", "UI-SAVE": "Save", "UI-SETTINGS-INDEX": "Settings index", "UI-BASIC": "Basic", "UI-ADVANCED": "Advanced"})
        for expected in (
            "privacy.mask_customer_data",
            "Hide customer details",
            "Hide customer details in answers.",
            "Keep this on for normal use.",
            "On",
            "Basic",
            "basic",
        ):
            self.assertIn(expected, html)
        self.assertIn('name="privacy.mask_customer_data"', html)

    def test_settings_values_are_escaped(self) -> None:
        metadata = fake_metadata()
        group = metadata["groups"][0]
        setting = group["settings"][0]
        setting["admin_label"] = "<script>unsafe</script>"
        html = render_settings_page(metadata, {"UI-DEFAULT": "Default", "UI-RECOMMENDED": "Recommended", "UI-ALLOWED": "Allowed values", "UI-LEVEL": "Level", "UI-LOCKED": "Locked", "UI-HIDDEN": "Hidden", "UI-ON": "On", "UI-OFF": "Off", "UI-EMPTY": "Empty", "UI-NONE": "None", "UI-NONE-SELECTED": "None selected", "UI-CHANGED-ON-PAGE": "Changed on its own page", "UI-NOT-DECIDED": "Not decided yet", "UI-SAVE": "Save", "UI-SETTINGS-INDEX": "Settings index", "UI-BASIC": "Basic", "UI-ADVANCED": "Advanced"})
        self.assertIn("&lt;script&gt;unsafe&lt;/script&gt;", html)
        self.assertNotIn("<script>unsafe</script>", html)

    def test_templates_and_assets_have_no_remote_references(self) -> None:
        ui_root = ROOT / "ui"
        for path in (*ui_root.rglob("*.html"), *ui_root.rglob("*.css"), *ui_root.rglob("*.js")):
            content = path.read_text(encoding="utf-8").lower()
            self.assertNotRegex(content, r"https?://|wss?://|(^|\s)//")
            self.assertNotRegex(content, r"@font-face|@import|cdn")


if __name__ == "__main__":
    unittest.main()
