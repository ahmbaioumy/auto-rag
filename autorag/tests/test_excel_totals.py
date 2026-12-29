"""A total row in a sheet or CSV file is never counted as a record, and a record is never left out silently.

Made-up files. The choices are what the confirm page sends when the administrator changes nothing and answers what is asked.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import sqlite3
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook

from autorag.engine.app_sources import materialize_workbook, propose_workbook, publish_workbook, refresh_managed_workbook
from autorag.engine.config import ConfigService
from autorag.ui.sources_view import build_page

_HEAD = ("region", "sold_on", "amount")
_DAY = dt.date(2026, 3, 1)


def _xlsx(path: Path, sheets: dict[str, list]) -> Path:
    book = Workbook()
    book.remove(book.active)
    for title, rows in sheets.items():
        sheet = book.create_sheet(title)
        for row in rows:
            sheet.append(row)
    book.save(path)
    return path


def _choices(proposal, answer: str | None = None) -> dict:
    """answer: what the administrator says to every doubtful row ("total" / "record"), None = not answered."""
    choices = {}
    for table in proposal["tables"]:
        doubt = [item["row"] for item in table.get("total_doubt", ())]
        left = list(table["total_rows"]) + (doubt if answer == "total" else [])
        choices[table["name"]] = {"header_row": table["header_row"], "columns": table["columns"],
                                  "exclude_total": bool(left), "total_rows": left,
                                  "kept_rows": doubt if answer == "record" else []}
    return choices


class TotalRowTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def _figures(self, database: Path, table: str) -> tuple:
        with contextlib.closing(sqlite3.connect(database)) as db:
            return db.execute(f'SELECT COUNT(*), SUM("amount"), AVG("amount") FROM "{table}"').fetchone()

    def _import(self, source: Path, answer: str | None = None):
        proposal = propose_workbook(source)
        database = self.root / "managed.sqlite"
        materialize_workbook(source, database, proposal, _choices(proposal, answer))
        return proposal, database

    def _found(self, proposal, index: int = 0) -> tuple:
        table = proposal["tables"][index]
        return table["total_rows"], [item["row"] for item in table["total_doubt"]]

    def test_total_at_the_end(self) -> None:
        source = _xlsx(self.root / "a.xlsx", {"Sales": [_HEAD, ("North", _DAY, 10), ("South", _DAY, 20),
                                                         ("East", _DAY, 35), ("Total", None, 65)]})
        proposal, database = self._import(source)
        self.assertEqual(self._found(proposal), ([5], []))
        self.assertEqual(self._figures(database, "Sales")[:2], (3, 65))

    def test_subtotals_per_group_and_grand_total(self) -> None:
        source = _xlsx(self.root / "a.xlsx", {"Sales": [
            _HEAD, ("North", _DAY, 10), ("North", _DAY, 20), ("North total", None, 30),
            ("South", _DAY, 5), ("South", _DAY, 7), ("Subtotal", None, 12), ("Grand total", None, 42)]})
        proposal, database = self._import(source)
        self.assertEqual(self._found(proposal), ([4, 7, 8], []))
        self.assertEqual(self._figures(database, "Sales"), (4, 42, 10.5))

    def test_total_without_a_word(self) -> None:
        source = _xlsx(self.root / "a.xlsx", {"Sales": [
            _HEAD, ("North", _DAY, 10.25), ("South", _DAY, 20.5), (None, None, 30.75),
            ("East", _DAY, 5), ("West", _DAY, 6), (None, None, 11), (None, None, 41.75)]})
        proposal, database = self._import(source)
        self.assertEqual(self._found(proposal), ([4, 7, 8], []))
        self.assertEqual(self._figures(database, "Sales")[:2], (4, 41.75))

    def test_last_row_with_empty_keys_and_another_figure_is_asked(self) -> None:
        source = _xlsx(self.root / "a.xlsx", {"Sales": [
            _HEAD, ("North", _DAY, 10), ("South", _DAY, 20), (None, None, 99)]})
        proposal = propose_workbook(source)
        self.assertEqual(self._found(proposal), ([], [4]))
        with self.assertRaisesRegex(ValueError, "UI-SOURCE-EXCEL-TOTAL-ASK"):
            materialize_workbook(source, self.root / "x.sqlite", proposal, _choices(proposal))
        self.assertFalse((self.root / "x.sqlite").exists())

    def test_a_real_row_that_equals_the_sum_is_asked_and_never_left_out_silently(self) -> None:
        source = _xlsx(self.root / "a.xlsx", {"Sales": [
            _HEAD, ("North", _DAY, 10), ("South", _DAY, 20), ("East", _DAY, 30)]})
        proposal = propose_workbook(source)
        self.assertEqual(self._found(proposal), ([], [4]))
        with self.assertRaisesRegex(ValueError, "UI-SOURCE-EXCEL-TOTAL-ASK"):
            materialize_workbook(source, self.root / "x.sqlite", proposal, _choices(proposal))
        _proposal, database = self._import(source, "record")
        self.assertEqual(self._figures(database, "Sales")[:2], (3, 60))

    def test_a_sheet_with_two_rows(self) -> None:
        head = ("name", "amount")
        for rows, found in (([("A", 5), ("B", 5)], ([], [])), ([("A", 12), ("Total", 12)], ([3], [])),
                            ([("A", 12), (None, 12)], ([], [3])), ([("A", 12), ("Sum", 12)], ([3], []))):
            source = _xlsx(self.root / "two.xlsx", {"S": [head, *rows]})
            self.assertEqual(self._found(propose_workbook(source)), found, rows)

    def test_numbered_rows_are_not_taken_for_totals(self) -> None:
        rows = [(n, "item%d" % n, n % 3 + 1) for n in range(1, 30)]
        source = _xlsx(self.root / "n.xlsx", {"S": [("sale_no", "item", "amount"), *rows]})
        self.assertEqual(self._found(propose_workbook(source)), ([], []))

    def test_two_sheets(self) -> None:
        rows = [_HEAD, ("North", _DAY, 10), ("South", _DAY, 20)]
        source = _xlsx(self.root / "a.xlsx", {"Sales": [*rows, ("Total", None, 30)],
                                              "Returns": [*rows, ("South", _DAY, 2), (None, None, 32)]})
        proposal, database = self._import(source)
        self.assertEqual((self._found(proposal, 0), self._found(proposal, 1)), (([4], []), ([5], [])))
        self.assertEqual(self._figures(database, "Sales")[:2], (2, 30))
        self.assertEqual(self._figures(database, "Returns")[:2], (3, 32))

    def test_csv_with_comma_decimals(self) -> None:
        source = self.root / "s.csv"
        source.write_text("region;sold_on;amount\nNorth;2026-03-01;1.000,50\nSouth;2026-03-02;2,25\n;;1.002,75\n",
                          encoding="utf-8")
        proposal = propose_workbook(source)
        self.assertEqual(self._found(proposal), ([4], []))
        table = proposal["tables"][0]
        choices = _choices(proposal)
        choices[table["name"]]["columns"] = [{**c, "number_format": "comma_decimal", "type": "number"}
                                             if c["name"] == "amount" else c for c in table["columns"]]
        materialize_workbook(source, self.root / "c.sqlite", proposal, choices)
        self.assertEqual(self._figures(self.root / "c.sqlite", "s")[:2], (2, 1002.75))

    def _write(self, source: Path, amounts, total=True, tail=()) -> None:
        rows = [_HEAD, *[("North", _DAY, amount) for amount in amounts]]
        if total:
            rows.append(("Total", None, sum(amounts) if total is True else total))
        _xlsx(source, {"Sales": [*rows, *tail]})

    def _published(self, amounts=(1, 2), answer: str | None = None):
        source, database = self.root / "u.xlsx", self.root / "u.sqlite"
        self._write(source, list(amounts))
        proposal = propose_workbook(source)
        publish_workbook(source, database, proposal, _choices(proposal, answer), original_path=source)
        return source, database

    def test_update_after_new_rows_moves_the_total_row(self) -> None:
        source, database = self._published()
        self._write(source, [1, 2, 40, 50])
        state = refresh_managed_workbook(database, ConfigService())
        self.assertEqual(state["status"], "current")
        self.assertEqual(state["left_out"], {"Sales": [6]})
        self.assertEqual(self._figures(database, "Sales")[:2], (4, 93))

    def test_update_that_adds_a_first_total_row_leaves_it_out(self) -> None:
        source, database = self.root / "u.xlsx", self.root / "u.sqlite"
        self._write(source, [1, 2], total=False)
        proposal = propose_workbook(source)
        publish_workbook(source, database, proposal, _choices(proposal), original_path=source)
        self._write(source, [1, 2, 4])
        state = refresh_managed_workbook(database, ConfigService())
        self.assertEqual((state["status"], state["left_out"]), ("current", {"Sales": [5]}))
        self.assertEqual(self._figures(database, "Sales")[:2], (3, 7))

    def test_update_with_a_total_that_no_longer_fits_is_asked(self) -> None:
        source, database = self._published()
        self._write(source, [1, 2], total=False, tail=[("Total", None, 3), ("North", _DAY, 100)])
        state = refresh_managed_workbook(database, ConfigService())
        self.assertEqual(state["status"], "current")
        self.assertEqual(self._figures(database, "Sales")[:2], (3, 103))
        self._write(source, [1, 2, 8], total=3)
        state = refresh_managed_workbook(database, ConfigService())
        self.assertEqual(state["status"], "structure_changed")
        self.assertEqual(self._figures(database, "Sales")[:2], (3, 103))

    def test_update_keeps_the_answer_and_asks_about_a_new_doubtful_row(self) -> None:
        source, database = self.root / "u.xlsx", self.root / "u.sqlite"
        base = [_HEAD, ("North", _DAY, 10), ("South", _DAY, 20), ("East", _DAY, 30)]
        _xlsx(source, {"Sales": base})
        proposal = propose_workbook(source)
        publish_workbook(source, database, proposal, _choices(proposal, "record"), original_path=source)
        _xlsx(source, {"Sales": [*base, ("West", _DAY, 7)]})
        self.assertEqual(refresh_managed_workbook(database, ConfigService())["status"], "current")
        self.assertEqual(self._figures(database, "Sales")[:2], (4, 67))
        _xlsx(source, {"Sales": [*base, ("West", _DAY, 7), ("West", _DAY, 67)]})
        self.assertEqual(refresh_managed_workbook(database, ConfigService())["status"], "structure_changed")
        self.assertEqual(self._figures(database, "Sales")[:2], (4, 67))

    def test_the_page_says_what_is_left_out_and_asks_what_is_doubtful(self) -> None:
        source = _xlsx(self.root / "a.xlsx", {"Sales": [
            _HEAD, ("North", _DAY, 10), ("South", _DAY, 20), ("Total", None, 30), ("East", _DAY, 30)]})
        proposal = propose_workbook(source)
        service = ConfigService()
        html = build_page([], [], (), {"excel_preview": {**proposal, "pending_id": "p"}}, service.get_message)
        self.assertIn("1 total row left out: row 4", html)
        self.assertIn('name="doubt_0_5" value="total" required', html)
        self.assertIn('name="doubt_0_5" value="record" required', html)


if __name__ == "__main__":
    unittest.main()
