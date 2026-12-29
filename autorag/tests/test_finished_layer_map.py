"""Core finished-layer map rendering: invented records, never telephone-call examples."""
from __future__ import annotations

import unittest

from autorag.ui import links_view


_TEXT = {"BUILD-M-NO-COLUMNS": "No columns are ready to show.",
         "BUILD-M-PRIVATE": "Private column; its values are hidden.",
         "BUILD-M-NOT-CONFIRMED": "Not confirmed.",
         "BUILD-M-CONFIRMED": "Confirmed by {by} on {at}."}


class FinishedLayerMap(unittest.TestCase):
    def render(self, columns):
        periods = [
            {"name": "Orders 2025-01", "period": "2025-01", "state": "approved",
             "unit": "minutes", "factor": "60", "confirmed_by": "Mina", "confirmed_at": "2026-12-01", "codes": ("A", "B")},
            {"name": "Orders 2025-02", "period": "2025-02", "state": "open",
             "unit": "seconds", "factor": "1", "confirmed_by": "", "confirmed_at": ""},
        ]
        facts = {"title": "Orders", "period": "2025-01 to 2025-10",
                 "columns": [{**column, "periods": [dict(periods[0], codes=(column.get("codes", "A"),)), periods[1]]}
                             for column in columns],
                 "blocks": [{"column": "Amount", "period": "2025-02", "reason": "Unit needs confirmation"}]}
        return links_view.finished_layer_section(facts, lambda key, **values: _TEXT[key].format(**values))

    def test_large_and_empty_maps_keep_all_rows_and_never_claim_unconfirmed(self):
        columns = [{"name": f"Column {index}", "unit": "USD", "codes": "A, B"} for index in range(120)]
        html = self.render(columns)
        self.assertEqual(html.count('data-column='), 120)
        self.assertIn("Orders 2025-01", html)
        self.assertIn("Mina", html)
        self.assertIn("minutes", html)
        self.assertIn("60", html)
        self.assertIn("<li>A, B</li>", html)
        self.assertIn("2026-12-01", html)
        self.assertIn("Unit needs confirmation", html)
        self.assertIn("Not confirmed", html)
        self.assertNotIn("Orders 2025-02</strong>: confirmed", html)
        empty = self.render([])
        self.assertIn("2025-01 to 2025-10", empty)
        self.assertIn('data-column-count="0"', empty)

    def test_arabic_and_hostile_source_names_are_safe_text(self):
        html = self.render([{"name": "إجمالي المبيعات", "unit": "د.إ", "codes": "<script>alert(1)</script>"}])
        self.assertIn("إجمالي المبيعات", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertNotIn("<script>alert(1)</script>", html)
        private = self.render([{"name": "Private phone", "private": True, "codes": "PLANTED-PRIVATE-VALUE"}])
        self.assertIn("Private column; its values are hidden.", private)
        self.assertNotIn("PLANTED-PRIVATE-VALUE", private)


if __name__ == "__main__":
    unittest.main()
