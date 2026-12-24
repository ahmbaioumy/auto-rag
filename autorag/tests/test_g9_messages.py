"""Round 3 G9 user-facing security messages."""

from __future__ import annotations

import unittest

from autorag.engine.auth_session import refuse
from autorag.engine.config import ConfigError, ConfigService


class TestG9MessageCatalogue(unittest.TestCase):
    def setUp(self) -> None:
        self.svc = ConfigService()

    def test_msg_sec_11_resolves_to_its_own_text(self) -> None:
        self.assertEqual(
            self.svc.get_message("MSG-SEC-11"),
            "The sign-in data was made by a different version of this app, so it was not opened. Update the app, or restore a backup made with this version.",
        )

    def test_msg_sec_12_resolves_to_its_own_text(self) -> None:
        self.assertEqual(
            self.svc.get_message("MSG-SEC-12"),
            "The sign-in data does not match its safety record, so sign-in is blocked. An admin can repair this with the recovery code.",
        )

    def test_msg_sec_13_resolves_to_its_own_text(self) -> None:
        self.assertEqual(
            self.svc.get_message("MSG-SEC-13"),
            "The app could not confirm that your change was saved. Check it, and try again if needed.",
        )

    def test_unknown_msg_id_does_not_fall_back_to_acc_01(self) -> None:
        with self.assertRaises(ConfigError):
            refuse(self.svc, "MSG-SEC-99")
