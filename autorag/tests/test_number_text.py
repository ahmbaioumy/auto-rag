"""Number rendering cases and invariants for the verifier's single formatter."""

import unittest
from decimal import Decimal

from autorag.engine import answer_verifier as av


_SETTINGS = av.VerifierSettings(1000, Decimal(), Decimal(), 2, 2)


class NumberTextTests(unittest.TestCase):
    # value, column type, derived, expected output; the current API expresses the column scale via `places`.
    CASES = (
        (514.18, "REAL", False, "514.18"), (514.1800000000001, "REAL", False, "514.18"),
        (Decimal("514.1800000000001"), "REAL", False, "514.18"), (3, "INTEGER", False, "3"),
        (-3, "INTEGER", False, "-3"), (Decimal("0.125"), "DECIMAL(8,3)", False, "0.125"),
        (Decimal("1.235"), "DECIMAL(8,3)", False, "1.235"), (Decimal("-1.235"), "DECIMAL(8,3)", False, "-1.235"),
        (Decimal("0.0049"), "REAL", True, "0.0049"), (Decimal("-0.0049"), "REAL", True, "-0.0049"),
        (Decimal("0.00000034"), "REAL", True, "0.00000034"), (Decimal("-0.00000034"), "REAL", True, "-0.00000034"),
        (Decimal("123456789012345"), "REAL", True, "123456789012345"),
        (Decimal("-123456789012345"), "REAL", True, "-123456789012345"),
        (Decimal("999999999999999.5"), "REAL", True, "999999999999999.50"),
        (Decimal("-999999999999999.5"), "REAL", True, "-999999999999999.50"),
        (Decimal("0.005"), "REAL", False, "0.0050"), (Decimal("-0.005"), "REAL", False, "-0.0050"),
        (Decimal("2.5"), "REAL", True, "2.5"), (Decimal("-2.5"), "REAL", True, "-2.5"),
        (Decimal("12.345"), "DECIMAL(8,3)", False, "12.345"), (Decimal("-12.345"), "DECIMAL(8,3)", False, "-12.345"),
        (Decimal("0.0000000000000001"), "REAL", True, "0.0000000000000001"),
        (Decimal("-0.0000000000000001"), "REAL", True, "-0.0000000000000001"),
        (Decimal("1E+30"), "REAL", True, "1000000000000000000000000000000"),
        (Decimal("-1E+30"), "REAL", True, "-1000000000000000000000000000000"),
        (Decimal("0.999"), "REAL", True, "0.999"), (Decimal("-0.999"), "REAL", True, "-0.999"),
        (Decimal("1.001"), "REAL", True, "1.001"), (Decimal("-1.001"), "REAL", True, "-1.001"),
        (Decimal("51.418"), "DECIMAL(8,3)", False, "51.418"), (Decimal("-51.418"), "DECIMAL(8,3)", False, "-51.418"),
        (Decimal("0.00012"), "REAL", True, "0.00012"), (Decimal("-0.00012"), "REAL", True, "-0.00012"),
        (Decimal("4.0001"), "REAL", True, "4.0001"), (Decimal("-4.0001"), "REAL", True, "-4.0001"),
        (Decimal("100.01"), "DECIMAL(8,2)", False, "100.01"), (Decimal("-100.01"), "DECIMAL(8,2)", False, "-100.01"),
        (Decimal("0.01"), "DECIMAL(8,2)", False, "0.01"), (Decimal("-0.01"), "DECIMAL(8,2)", False, "-0.01"),
        (Decimal("0.0000000000000000004"), "REAL", True, "0.0000000000000000004"),
        (Decimal("-0.0000000000000000004"), "REAL", True, "-0.0000000000000000004"),
        (None, "NULL", False, "None"), ("2026", "YEAR", False, "2026"),
        (Decimal("0.125"), "RATIO", True, "0.125"), (Decimal("-0.125"), "RATIO", True, "-0.125"),
    )

    def test_table_of_column_and_derived_values(self):
        self.assertGreaterEqual(len(self.CASES), 40)
        for value, _column_type, derived, expected in self.CASES:
            with self.subTest(value=value, derived=derived):
                self.assertEqual(av.number_text(value, _SETTINGS, None if derived else 2), expected)

    def test_nonzero_values_keep_their_sign_and_do_not_become_zero(self):
        for value, _column_type, _derived, _expected in self.CASES:
            if isinstance(value, (int, float, Decimal)) and value:
                shown = Decimal(av.number_text(value, _SETTINGS))
                with self.subTest(value=value):
                    self.assertNotEqual(shown, 0)
                    self.assertEqual(shown.copy_sign(Decimal(1)), Decimal(1) if value > 0 else Decimal(-1))

    def test_float_tail_and_percent_rendering_share_formatter(self):
        self.assertEqual(av.number_text(514.1800000000001, _SETTINGS), "514.18")
        self.assertEqual(av._shown(av.ClaimRecord("x", "x", Decimal("0.000049"), "percent"), _SETTINGS), "0.0049%")


if __name__ == "__main__":
    unittest.main()
