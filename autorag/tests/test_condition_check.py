"""The written values of a question that a reading leaves out."""
from __future__ import annotations

import unittest

from autorag.engine.condition_check import unused


class Unused(unittest.TestCase):
    def test_a_number_a_date_a_quoted_text_and_a_stored_value_left_out_are_found(self):
        self.assertEqual(unused("How many parcels over 25 kg went to Lima in 2019?", {"filters": [], "year": 2019},
                                "number of parcels in 2019", ("Lima",)), ("Lima", "25"))
        self.assertEqual(unused("Parcels marked 'fragile' since 2019-03-07", {"year": 2019, "filters": []},
                                "number of parcels in 2019"), ("fragile", "3", "7"))

    def test_what_the_plan_or_the_sentence_says_is_used(self):
        form = {"filters": [{"column": "p.city", "value": "Lima"}, {"column": "p.kg", "value": "1000"}],
                "year": 2019, "month": 3, "top": 0}
        self.assertEqual(unused("Parcels over 1,000 kg to Lima, 03/2019, customer's own", form, "number of parcels", ("Lima",)), ())
        self.assertEqual(unused("Weight over 2.50", {"filters": [{"value": "2.5"}]}, ""), ())
        self.assertEqual(unused("per depot in May", {"filters": [], "month": 5}, "per depot, May"), ())


if __name__ == "__main__":
    unittest.main()
