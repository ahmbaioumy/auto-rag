"""The plain first line of a reading: unlike readings never get the same one, and no condition, group, period or "only the
largest" is missing from it."""

from __future__ import annotations

import itertools
import unittest

from autorag.engine import generated_measures as gm
from autorag.engine import question_plan as qp
from autorag.engine.config import get_message


def _entry(table: str, column: str, name: str, role: str) -> dict:
    return {"id": f"{table}.{column}" if column else table, "kind": gm.COLUMN if column else gm.TABLE, "table": table,
            "name": name, "role": role, "group": role == "group", "date": "", "operations": [], "waiting": [], "parents": []}


ENTRIES = [_entry("shipment", "", "shipment", "unknown"), _entry("shipment", "units", "units", "amount"),
           _entry("shipment", "charge", "charge amount", "amount"), _entry("shipment", "ship_date", "ship date", gm.R_DATE),
           _entry("shipment", "zone", "zone", "group"), _entry("return_note", "", "return note", "unknown"),
           _entry("return_note", "units", "units", "amount"),
           _entry("return_note", "return_date", "return date", gm.R_DATE)]


def _forms() -> list[dict]:
    figures = [(gm.OP_SUM, "shipment.units"), (gm.OP_SUM, "shipment.charge"), (gm.OP_SUM, "return_note.units"),
               (gm.ROWS, "shipment"), (gm.OP_AVG, "shipment.units")]
    periods = [{"year": 0, "month": 0}, {"year": 2025, "month": 0}, {"year": 2025, "month": 3},
               {"year": 2025, "month": 4}, {"year": 0, "month": 0, "from": "2025-03-15", "to": "2025-03-15"}]
    filters = [[], [{"column": "shipment.zone", "value": "North", "op": "="}]]
    groups = [([], 0), (["shipment.zone"], 0), (["shipment.zone"], 1)]
    return [{"operation": op, "column": column, "filters": f, "split": split, "top": top, **period}
            for (op, column), period, f, (split, top) in itertools.product(figures, periods, filters, groups)]


class PlainLineTests(unittest.TestCase):
    def test_unlike_readings_never_get_the_same_line(self) -> None:
        forms = _forms()
        self.assertGreaterEqual(len(forms), 60)
        lines = [qp.plain_words(form, ENTRIES) for form in forms]
        self.assertNotIn("", lines)
        self.assertEqual(len(set(lines)), len(forms))

    def test_nothing_that_changes_the_number_is_left_out(self) -> None:
        for form in _forms():
            line = qp.plain_words(form, ENTRIES).lower()
            full = qp.plan_words(form, ENTRIES)
            for part in full.split(", ")[1:]:
                if not part.startswith(("dated by", get_message("PLAN-SAY-PER-LINE", table="shipment"))):
                    self.assertIn(part.lower(), line, full)

    def test_the_example_of_the_order(self) -> None:
        form = {"operation": gm.OP_SUM, "column": "shipment.units", "filters": [], "split": [], "top": 0,
                "year": 2025, "month": 3, "date": "shipment.ship_date"}
        self.assertEqual(qp.plain_words(form, ENTRIES), "Units of shipment in March 2025")

    def test_two_things_with_one_name_or_two_steps_are_said_in_full(self) -> None:
        twice = [*ENTRIES, _entry("shipment", "units2", "units", "amount")]
        form = {"operation": gm.OP_SUM, "column": "shipment.units", "filters": [], "split": [], "top": 0,
                "year": 2025, "month": 3}
        self.assertEqual(qp.plain_words(form, twice), "")
        self.assertEqual(qp.plain_words({**form, "per": "shipment.zone"}, ENTRIES), "")


if __name__ == "__main__":
    unittest.main()
