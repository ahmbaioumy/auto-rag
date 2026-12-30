"""Unit coverage for the reply scorer used by the stored SQL notation comparison."""
from __future__ import annotations

import unittest

from scripts.bench import notation_check


class StoredReplyScoring(unittest.TestCase):
    def test_answerable_record_scoring(self):
        self.assertEqual(notation_check.outcome(must_refuse=False, refusal="", matches=True), "right")
        self.assertEqual(notation_check.outcome(must_refuse=False, refusal="", matches=False), "wrong")
        self.assertEqual(notation_check.outcome(must_refuse=False, refusal="unknown_name", matches=False), "refused")

    def test_must_refuse_record_never_accepts_a_calculated_value(self):
        self.assertEqual(notation_check.outcome(must_refuse=True, refusal="unsupported_node", matches=False), "refused")
        self.assertEqual(notation_check.outcome(must_refuse=True, refusal="", matches=True), "wrong")

    def test_calculation_rows_match_aiprobe_key_rules(self):
        key = [("North", 12.0), ("South", 18.0)]
        rows = [("South", 18.0), ("North", 12.0)]
        self.assertTrue(notation_check.rows_match(["label", "total"], rows, key))
        self.assertFalse(notation_check.rows_match(["label", "total"], rows[:1], key))


if __name__ == "__main__":
    unittest.main()
