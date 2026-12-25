"""G4 message ids and the three router settings exist in the kit, in contract wording (owner-approved kit step)."""

from __future__ import annotations

import unittest

from autorag.engine.config import ConfigService

_FIELDS = {
    "MSG-SEM-03": ("metric_a", "metric_b", "table_a", "table_b"),
    "MSG-SEM-07-ADMIN": ("parameter_name", "pack_id", "pack_version"),
    "MSG-SEM-08-ADMIN": ("table", "column", "column_type"),
    "MSG-SEM-09": ("words",),
    "MSG-SEM-11": ("filters", "period"),
    "MSG-SEM-14": ("period",),
}


class G4MessageTests(unittest.TestCase):
    def test_every_new_id_has_a_text_with_its_fields(self) -> None:
        service = ConfigService()
        for message_id in ("MSG-ACC-02", "MSG-SEM-01", "MSG-SEM-02", "MSG-SEM-05", "MSG-SEM-07", "MSG-SEM-08", "MSG-SEM-10", "MSG-SEM-12", "MSG-SEM-13", "MSG-SEM-15", "MSG-SEM-16", *_FIELDS):
            values = {name: f"<{name}>" for name in _FIELDS.get(message_id, ())}
            text = service.get_message(message_id, **values)
            self.assertNotEqual(text, message_id)
            for shown in values.values():
                self.assertIn(shown, text, message_id)

    def test_user_texts_name_nothing_technical(self) -> None:
        service = ConfigService()
        for message_id in ("MSG-SEM-07", "MSG-SEM-08"):
            text = service.get_message(message_id)
            self.assertNotIn("{", text)
            self.assertNotIn("column", text.casefold())

    def test_the_router_settings_have_defaults(self) -> None:
        config = ConfigService().load()
        for key in ("answer.text_cue_words", "answer.exclusion_words", "answer.search_ignore_words",
                    "retrieval.text_match_share", "verifier.display_decimals", "verifier.display_percent_decimals"):
            self.assertTrue(config.get(key), key)
        # the core default is an EMPTY list: "use the list of the active pack" (the admin may fill it to override)
        self.assertEqual(config.get("answer.metric_ids"), [])


if __name__ == "__main__":
    unittest.main()
