"""Red first: recovery must be owner launched and isolated from the normal web app."""

from __future__ import annotations

import unittest

from autorag.app_main import start_options


class RecoveryEntryTests(unittest.TestCase):
    def test_recovery_option_is_available_without_a_secret_argument(self) -> None:
        options = start_options(["--administrator-lost-password"])
        self.assertTrue(options.administrator_lost_password)

    def test_normal_options_do_not_start_recovery(self) -> None:
        options = start_options([])
        self.assertFalse(options.administrator_lost_password)


if __name__ == "__main__":
    unittest.main()
