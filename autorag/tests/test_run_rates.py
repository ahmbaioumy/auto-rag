"""run-rates36: a rate the administrator defines (numerator, denominator, conditions, name, everyday names), on three
unrelated invented databases. Every expected number comes from handwritten SQL on the file.

RED FIRST (app-join10): no rate can be defined; `rates` does not exist; "on time share" is a plain filtered share at most.
"""

from __future__ import annotations

import sqlite3
import unittest
from pathlib import Path
from typing import Any

from autorag.engine import answer_model as am
from autorag.engine import knowledge_build as kb
from autorag.engine import rates
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = tr.tearDownModule  # noqa: N816


def _returns(path: Path) -> None:
    with sqlite3.connect(path) as c:
        c.execute("CREATE TABLE sales (id INTEGER PRIMARY KEY, shop TEXT NOT NULL, returned BOOLEAN NOT NULL, "
                  "value INTEGER NOT NULL, refund INTEGER NOT NULL, days_to_return INTEGER, sale_date DATE NOT NULL)")
        rows = [(i, ("North", "South", "West")[i % 3], int(i % 7 in (0, 1)), 10 + i % 23, (5 + i % 11) if i % 7 in (0, 1) else 0,
                 (i % 40) if i % 7 in (0, 1) else None, f"2025-{(i % 3) + 1:02d}-{(i % 27) + 1:02d}") for i in range(1, 301)]
        c.executemany("INSERT INTO sales VALUES (?, ?, ?, ?, ?, ?, ?)", rows)


def _clinic(path: Path) -> None:
    with sqlite3.connect(path) as c:
        c.execute("CREATE TABLE visits (id INTEGER PRIMARY KEY, unit TEXT NOT NULL, outcome TEXT NOT NULL, "
                  "minutes_waiting INTEGER NOT NULL, minutes_exam INTEGER NOT NULL, minutes_admin INTEGER NOT NULL, "
                  "score INTEGER NOT NULL, visit_date DATE NOT NULL)")
        c.executemany("INSERT INTO visits VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                      [(i, ("Eye", "Ear")[i % 2], ("seen", "seen", "seen", "missed", "cancelled")[i % 5], i % 31, i % 19 + 5,
                        i % 7 + 1, i % 11, f"2025-{(i % 4) + 1:02d}-{(i % 26) + 1:02d}") for i in range(1, 241)])


def _delivery(path: Path) -> None:
    with sqlite3.connect(path) as c:
        c.execute("CREATE TABLE parcels (id INTEGER PRIMARY KEY, depot TEXT NOT NULL, late_minutes INTEGER NOT NULL, "
                  "volume INTEGER NOT NULL, stops INTEGER NOT NULL, shipped_date DATE NOT NULL)")
        c.executemany("INSERT INTO parcels VALUES (?, ?, ?, ?, ?, ?)",
                      [(i, ("Alpha", "Beta", "Gamma")[i % 3], (i * 17) % 90 - 20, i % 29 + 1, i % 6 + 1,
                        f"2025-{(i % 3) + 1:02d}-{(i % 25) + 1:02d}") for i in range(1, 271)])


def _part(column: str = "", *where: tuple[str, str, str], sign: int = 1) -> rates.Part:
    return rates.Part(sign, column, tuple(where))


class _Base(unittest.TestCase):
    make: Any = None

    def _world(self, definitions: tuple[rates.Definition, ...]) -> None:
        self.world = _make_world(self, type(self).make)
        self.auth = tr._auth(self)  # noqa: SLF001
        self.world.build()
        self.table = next(e.table for e in self.world.model().entries if e.kind == "table")
        self.definitions = {}
        records = []
        for d in definitions:
            d = rates.Definition(d.name, self.table, d.top, d.bottom, d.words, d.percent)
            self.definitions[d.name] = d
            records.append(am.Confirmation(rates.Q_RATE, d.subject, rates.SET, table=self.table, name=d.name,
                                           rule=rates.dumps(d), by="admin"))
        kb.save_confirmations(self.world.store, records)
        self.auth.grant_resource("analyst", [trm.SRC])

    def _calculate(self, name: str, *, filters: list | None = None, split: list | None = None, year: int = 0, month: int = 0,
                   top: int = 0) -> Any:
        return self.world.engine(self.auth).calculate(
            {"operation": "rate", "column": self.definitions[name].subject, "filters": filters or [], "split": split or [],
             "year": year, "month": month, "top": top}, "ann")

    def _sql(self, query: str) -> list[tuple]:
        with sqlite3.connect(self.world.db) as c:
            return c.execute(query).fetchall()

    def _is(self, result: Any, want: list[tuple]) -> None:
        self.assertIsNone(result.answer.message_id, result.answer.message)
        got = {tuple(labels): float(value) for labels, value in result.rows}
        expected = {tuple(str(x) for x in row[:-1]): float(row[-1]) for row in want}
        self.assertEqual(set(got), set(expected), got)
        for key, value in expected.items():
            self.assertAlmostEqual(got[key], value, places=6, msg=key)


def _make_world(case: unittest.TestCase, make: Any) -> Any:
    class World(trm._World):  # noqa: SLF001
        def __init__(self, c: unittest.TestCase) -> None:
            super().__init__(c)
            self.db = self.root / "rates.sqlite"
            make(self.db)
            self.svc = trm._service(self.db)  # noqa: SLF001
            self.cfg = self.svc.load()
            self.hidden = ()

    return World(case)


class Returns(_Base):
    make = staticmethod(_returns)

    def setUp(self) -> None:
        self._world((
            rates.Definition("Return share", "", (_part("", ("returned", "=", "yes")),), (_part(),), ("give back share",)),
            rates.Definition("Refund per returned sale", "", (_part("refund", ("returned", "=", "yes")),),
                             (_part("", ("returned", "=", "yes")),), percent=False),
            rates.Definition("Quick returns", "", (_part("", ("returned", "=", "yes"), ("days_to_return", "<=", "14")),),
                             (_part(),)),
            rates.Definition("Refund rate of money", "", (_part("refund"),), (_part("value"),)),
        ))

    def test_every_shape_group_month_top_and_no_data(self) -> None:
        self._is(self._calculate("Return share"), self._sql("SELECT 1.0*SUM(returned)/COUNT(*) FROM sales"))
        self._is(self._calculate("Return share", split=[f"{self.table}.shop"]),
                 self._sql("SELECT shop, 1.0*SUM(returned)/COUNT(*) FROM sales GROUP BY shop"))
        self._is(self._calculate("Refund per returned sale", year=2025, month=2), self._sql(
            "SELECT 1.0*SUM(refund)/COUNT(*) FROM sales WHERE returned=1 AND sale_date LIKE '2025-02%'"))
        self._is(self._calculate("Quick returns", split=["month"]), self._sql(
            "SELECT substr(sale_date,1,7), 1.0*SUM(returned=1 AND days_to_return<=14)/COUNT(*) FROM sales GROUP BY 1"))
        self._is(self._calculate("Refund rate of money", split=[f"{self.table}.shop"], top=1), self._sql(
            "SELECT shop, 1.0*SUM(refund)/SUM(value) FROM sales GROUP BY shop ORDER BY 2 DESC LIMIT 1"))
        nothing = self._calculate("Return share", year=2019)
        self.assertEqual(nothing.answer.message_id, "MSG-SEM-15", nothing.answer)
        self.assertNotIn("divided by 0", "".join(nothing.answer.note_texts))

    def test_the_answer_says_both_numbers_and_the_definition(self) -> None:
        said = self._calculate("Return share").answer
        returned, every = self._sql("SELECT SUM(returned), COUNT(*) FROM sales")[0]
        notes = "\n".join(said.note_texts)
        self.assertIn(f"{returned} divided by {every}", notes)
        self.assertIn("divided by the number of sales rows", notes)
        self.assertIn("%", said.text)

    def test_asked_by_name_in_words_and_by_an_everyday_name(self) -> None:
        engine = self.world.engine(self.auth)
        for question in ("What is the return share?", "give back share in February 2025"):
            out = engine.answer(question, "ann")
            self.assertIsNone(out.message_id, (question, out.message_id, out.message))
            where = " WHERE sale_date LIKE '2025-02%'" if "February" in question else ""
            want = self._sql("SELECT 100.0*SUM(returned)/COUNT(*) FROM sales" + where)[0][0]
            self.assertIn(f"{want:.2f}%", out.text, question)

    def test_a_rate_over_a_closed_column_is_closed(self) -> None:
        closed = tr._auth(self)  # noqa: SLF001
        closed.grant_resource("analyst", [f"{trm.SRC}/{self.table.replace('.', '/')}/{c}" for c in ("id", "shop", "value")])
        out = self.world.engine(closed).calculate({"operation": "rate", "column": self.definitions["Return share"].subject,
                                                   "filters": [], "split": [], "year": 0, "month": 0, "top": 0}, "ann")
        self.assertIsNotNone(out.answer.message_id)
        self.assertNotIn("Return share", out.answer.message)
        asked = self.world.engine(closed).answer("What is the return share?", "ann")
        self.assertIsNotNone(asked.message_id)
        self.assertNotIn("%", asked.text or "")


class Clinic(_Base):
    make = staticmethod(_clinic)

    def setUp(self) -> None:
        missed = ("outcome", "=", "missed")
        seen = ("outcome", "=", "seen")
        self._world((
            rates.Definition("No show share", "", (_part("", missed),), (_part(),)),
            rates.Definition("Handling minutes", "", (_part("minutes_waiting", seen), _part("minutes_exam", seen),
                                                      _part("minutes_admin", seen)), (_part("", seen),), percent=False),
            rates.Definition("Net score", "", (_part("", ("score", ">=", "9")), _part("", ("score", "<=", "6"), sign=-1)),
                             (_part(),)),
        ))

    def test_every_shape(self) -> None:
        self._is(self._calculate("No show share", split=[f"{self.table}.unit"]), self._sql(
            "SELECT unit, 1.0*SUM(outcome='missed')/COUNT(*) FROM visits GROUP BY unit"))
        self._is(self._calculate("Handling minutes"), self._sql(
            "SELECT 1.0*SUM(minutes_waiting+minutes_exam+minutes_admin)/COUNT(*) FROM visits WHERE outcome='seen'"))
        self._is(self._calculate("Net score", split=["month"]), self._sql(
            "SELECT substr(visit_date,1,7), 1.0*(SUM(score>=9)-SUM(score<=6))/COUNT(*) FROM visits GROUP BY 1"))
        out = self.world.engine(self.auth).answer("no show share by unit", "ann")
        self.assertIsNone(out.message_id, out.message)
        for unit, share in self._sql("SELECT unit, 100.0*SUM(outcome='missed')/COUNT(*) FROM visits GROUP BY unit"):
            self.assertIn(f"{unit}: {share:.2f}%", out.text)


class Delivery(_Base):
    make = staticmethod(_delivery)

    def setUp(self) -> None:
        self._world((
            rates.Definition("On time rate", "", (_part("", ("late_minutes", "<=", "0")),), (_part(),), ("punctuality",)),
            rates.Definition("Volume per stop", "", (_part("volume"),), (_part("stops"),), percent=False),
        ))

    def test_every_shape(self) -> None:
        self._is(self._calculate("On time rate", split=[f"{self.table}.depot"], year=2025, month=3), self._sql(
            "SELECT depot, 1.0*SUM(late_minutes<=0)/COUNT(*) FROM parcels WHERE shipped_date LIKE '2025-03%' GROUP BY depot"))
        self._is(self._calculate("Volume per stop", split=[f"{self.table}.depot"]), self._sql(
            "SELECT depot, 1.0*SUM(volume)/SUM(stops) FROM parcels GROUP BY depot"))
        out = self.world.engine(self.auth).answer("punctuality in January 2025", "ann")
        self.assertIsNone(out.message_id, out.message)
        want = self._sql("SELECT 100.0*SUM(late_minutes<=0)/COUNT(*) FROM parcels WHERE shipped_date LIKE '2025-01%'")[0][0]
        self.assertIn(f"{want:.2f}%", out.text)


if __name__ == "__main__":
    unittest.main()


class WithoutADefinition(_Base):  # noqa
    make = staticmethod(_delivery)

    def setUp(self) -> None:
        self._world(())

    def test_a_rate_nobody_defined_is_never_guessed(self) -> None:
        engine = self.world.engine(self.auth)
        for question in ("What is the on time rate?", "punctuality in January 2025", "What is the late parcel rate by depot?"):
            out = engine.answer(question, "ann")
            self.assertNotIn("%", out.text or "", question)
            if "rate" in question and "late" not in question:
                self.assertEqual(out.message_id, "RATE-NOT-DEFINED", out.message)
