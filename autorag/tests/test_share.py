"""A share is written with a percent sign, is refused over negative parts or a total of zero or less (the plain figures
stand instead, with the reason), and says when rounding keeps its lines from adding up to 100%.

Real SQLite file, real build, real rights, real engine (the helpers of test_run_catalog)."""

from __future__ import annotations

import sqlite3
import unittest
from typing import Any

from autorag.engine import answer_verifier as av
from autorag.engine import generated_measures as gm
from autorag.engine.config import get_message
from autorag.engine.result_wording import ResultInput, facts_of
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_catalog as rc
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = tr.tearDownModule  # noqa: N816


class _Sales(trm._World):  # noqa: SLF001
    def __init__(self, case: unittest.TestCase, rows: list[tuple[str, str, Any]]) -> None:
        super().__init__(case)
        self.db = self.root / "sales.sqlite"
        with sqlite3.connect(self.db) as conn:
            conn.execute("CREATE TABLE sales (id INTEGER PRIMARY KEY, region TEXT NOT NULL, status TEXT NOT NULL, amount INTEGER)")
            conn.executemany("INSERT INTO sales (region, status, amount) VALUES (?, ?, ?)", rows * 10)
        self.svc = trm._service(self.db)  # noqa: SLF001
        self.cfg = self.svc.load()
        self.hidden = ()


class ShareTest(unittest.TestCase):
    def _share(self, rows: list[tuple[str, str, Any]], **plan: Any) -> Any:
        world = _Sales(self, rows)
        auth = tr._auth(self)  # noqa: SLF001
        auth.grant_resource("analyst", [trm.SRC])
        world.build()
        # L2c rule (508e10a7): a sum that only the column name supports (the same value in every row, negative values) waits
        # for the admin's Yes. These tests are about shares, so the admin has said yes.
        gm.confirm_one(world.store, world.model(), "sales.amount", "sum", by="ada", config_service=world.svc)
        plan.setdefault("split", [] if plan.get("filters") else ["sales.region"])
        return world.engine(auth).calculate(rc._plan("share", "sales.amount", **plan), "ann").answer  # noqa: SLF001

    def _plain(self, answer: Any, reason: str) -> str:
        self.assertIsNone(answer.message_id, answer.message)
        self.assertNotIn("%", answer.text)
        notes = " ".join(answer.note_texts)
        self.assertIn(get_message(reason), notes)
        return notes

    def test_every_line_and_the_details_carry_the_percent_sign(self) -> None:
        answer = self._share([("North", "paid", 2), ("South", "paid", 1)])
        self.assertEqual(answer.text, "North: 66.67%\nSouth: 33.33%")
        self.assertTrue(all(line.endswith("%") for line in answer.exact_values), answer.exact_values)
        self.assertTrue(answer.exact_values)
        self.assertNotIn(get_message("CAT-NOTE-SHARE-ROUNDED"), answer.note_texts)

    def test_rounding_is_said_only_when_the_lines_do_not_add_up(self) -> None:
        answer = self._share([("North", "paid", 1), ("South", "paid", 1), ("East", "paid", 1)])
        self.assertIn(get_message("CAT-NOTE-SHARE-ROUNDED"), answer.note_texts)
        halves = self._share([("North", "paid", 1), ("South", "paid", 1)])
        self.assertNotIn(get_message("CAT-NOTE-SHARE-ROUNDED"), halves.note_texts)
        top = self._share([("North", "paid", 3), ("South", "paid", 2), ("East", "paid", 1)], top=1)
        self.assertNotIn(get_message("CAT-NOTE-SHARE-ROUNDED"), top.note_texts)

    def test_a_negative_part_gives_the_plain_figures_the_reason_and_the_total(self) -> None:
        answer = self._share([("North", "paid", 100), ("South", "paid", -50)])
        notes = self._plain(answer, "CAT-NOTE-SHARE-NEGATIVE")
        self.assertEqual(answer.text, "North: 1000\nSouth: -500")
        self.assertIn(get_message("CAT-NOTE-SHARE-TOTAL", total="500"), notes)

    def test_a_negative_part_outside_the_filter_counts(self) -> None:
        answer = self._share([("North", "paid", 10), ("South", "paid", -5), ("East", "paid", 60)],
                             filters=[{"column": "sales.region", "value": "North"}])
        self._plain(answer, "CAT-NOTE-SHARE-NEGATIVE")
        self.assertEqual(answer.text, "100")

    def test_a_total_of_zero(self) -> None:
        self._plain(self._share([("North", "paid", 0), ("South", "paid", 0)]), "CAT-NOTE-SHARE-NO-TOTAL")
        self._plain(self._share([("North", "paid", 5), ("South", "paid", -5)]), "CAT-NOTE-SHARE-NEGATIVE")

    def test_one_part_only(self) -> None:
        self.assertEqual(self._share([("North", "paid", 4)]).text, "North: 100.00%")
        filtered = self._share([("North", "paid", 1), ("South", "paid", 3)],
                               filters=[{"column": "sales.region", "value": "North"}])
        self.assertEqual(filtered.text, "25.00%")

    def test_a_part_without_a_value_never_gives_a_share_of_it(self) -> None:
        answer = self._share([("North", "paid", 3), ("South", "paid", None)])
        self.assertNotIn("None", answer.text)
        self.assertNotIn("South: 0", answer.text)


class OneRuleTest(unittest.TestCase):
    def test_card_and_text_use_one_rule(self) -> None:
        self.assertEqual(av.share_block([100, -50], [50, 50]), "share_negative")
        self.assertEqual(av.share_block([0, 0], [0, 0]), "share_no_total")
        self.assertEqual(av.share_block([60], [50]), "share_negative")  # more than the whole: something else is below zero
        self.assertEqual(av.share_block([1, 2], [3, 3]), "")
        rows = tuple({"label": name, "value": str(value), "raw_value": value, "unit": "", "metric": "amount", "additive": True,
                      "summable": True} for name, value in (("North", 100), ("South", -50)))
        item = ResultInput(rows=rows, verifier_settings=av.VerifierSettings(1000, 0, 0, 2, 2), groups=("region",))
        self.assertNotIn("share", [fact.kind for fact in facts_of(item)])


if __name__ == "__main__":
    unittest.main()
