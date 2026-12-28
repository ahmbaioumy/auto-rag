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
from autorag.engine.config import get_message
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm
from autorag.tests import test_run_personal as trp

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
                  "score INTEGER NOT NULL, visit_date DATE NOT NULL, note TEXT, follow_up_days INTEGER)")
        c.executemany("INSERT INTO visits VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                      [(i, ("Eye", "Ear")[i % 2], ("seen", "seen", "seen", "missed", "cancelled")[i % 5], i % 31, i % 19 + 5,
                        i % 7 + 1, i % 11, f"2025-{(i % 4) + 1:02d}-{(i % 26) + 1:02d}", (None, "", "late", "ok")[i % 4],
                        None if i % 6 == 0 else i % 9) for i in range(1, 241)])


def _delivery(path: Path) -> None:
    with sqlite3.connect(path) as c:
        c.execute("CREATE TABLE parcels (id INTEGER PRIMARY KEY, depot TEXT NOT NULL, late_minutes INTEGER NOT NULL, "
                  "volume INTEGER NOT NULL, stops INTEGER NOT NULL, shipped_date DATE NOT NULL)")
        c.executemany("INSERT INTO parcels VALUES (?, ?, ?, ?, ?, ?)",
                      [(i, ("Alpha", "Beta", "Gamma")[i % 3], (i * 17) % 90 - 20, i % 29 + 1, i % 6 + 1,
                        f"2025-{(i % 3) + 1:02d}-{(i % 25) + 1:02d}") for i in range(1, 271)])


def _number(value: Any) -> bool:
    try:
        float(value)
    except (TypeError, ValueError):
        return False
    return True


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
            rates.Definition("Big refunds per sale", "", (_part("refund", ("value", ">", "1000")),), (_part(),), percent=False),
            rates.Definition("Refund per big sale", "", (_part("refund"),), (_part("", ("value", ">", "1000")),), percent=False),
            rates.Definition("Refund per north sale", "", (_part("refund", ("shop", "=", "North")),),
                             (_part("", ("shop", "=", "North")),), percent=False),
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

    def test_no_matching_row_on_top_is_zero_and_nothing_below_is_refused_with_the_reason(self) -> None:
        self._is(self._calculate("Big refunds per sale"), self._sql(
            "SELECT 1.0*TOTAL(CASE WHEN value>1000 THEN refund END)/COUNT(*) FROM sales"))
        self._is(self._calculate("Big refunds per sale", split=[f"{self.table}.shop"]), self._sql(
            "SELECT shop, 1.0*TOTAL(CASE WHEN value>1000 THEN refund END)/COUNT(*) FROM sales GROUP BY shop"))
        out = self._calculate("Refund per big sale").answer
        self.assertEqual(out.message_id, "RATE-REFUSE-NOTHING", (out.message_id, out.message, out.text))
        self.assertIn("Refund per big sale", out.message)
        north = self._calculate("Refund per north sale", split=[f"{self.table}.shop"])
        self.assertIsNone(north.answer.message_id, north.answer.message)
        want = self._sql("SELECT 1.0*SUM(refund)/SUM(shop='North') FROM sales WHERE shop='North'")[0][0]
        self.assertEqual([float(v) for k, v in north.rows if _number(v)], [want], north.rows)
        self.assertNotIn("None", north.answer.text)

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

    def test_per_month_per_group_and_a_follow_up_are_said_never_a_crash(self) -> None:
        engine = self.world.engine(self.auth)

        def asked(question: str) -> Any:
            out = engine.answer(question, "ann", conversation_id="chat")
            if out.choices:  # "Do you mean ...?": the first reading is pressed
                out = engine.answer(out.choices[0].value, "ann", conversation_id="chat")
            self.assertIsNone(out.message_id, (question, out.message_id, out.message))
            return out

        for label, share in self._sql("SELECT substr(sale_date,1,7), 100.0*SUM(returned)/COUNT(*) FROM sales GROUP BY 1"):
            self.assertIn(f"{label}: {share:.2f}%", asked("Return share by month in 2025").text)
        for shop, share in self._sql("SELECT shop, 100.0*SUM(returned)/COUNT(*) FROM sales GROUP BY shop"):
            self.assertIn(f"{shop}: {share:.2f}%", asked("Return share by shop").text)
        one = "SELECT 100.0*SUM(returned)/COUNT(*) FROM sales WHERE {}"
        for question, where in (("What was the return share for North?", "shop='North'"), ("and for South?", "shop='South'"),
                                ("What was the return share in March 2025?", "sale_date LIKE '2025-03%'"),
                                ("and in February 2025?", "sale_date LIKE '2025-02%'")):
            self.assertIn(f"{self._sql(one.format(where))[0][0]:.2f}%", asked(question).text, question)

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
            rates.Definition("No show share", "", (_part("", missed),), (_part(),), ("missed share", "not showing up")),
            rates.Definition("Handling minutes", "", (_part("minutes_waiting", seen), _part("minutes_exam", seen),
                                                      _part("minutes_admin", seen)), (_part("", seen),), percent=False),
            rates.Definition("Net score", "", (_part("", ("score", ">=", "9")), _part("", ("score", "<=", "6"), sign=-1)),
                             (_part(),)),
            rates.Definition("Without note share", "", (_part("", ("note", "empty", "")),), (_part(),)),
            rates.Definition("Noted minutes", "", (_part("minutes_exam", ("note", "filled", "")),),
                             (_part("", ("note", "filled", "")),), percent=False),
            rates.Definition("Follow up missing share", "", (_part("", ("follow_up_days", "empty", "")),), (_part(),)),
        ))

    def test_a_value_inside_the_name_of_the_rate_is_no_left_out_filter(self) -> None:
        engine = self.world.engine(self.auth)
        out = engine.answer("What was the missed share in March 2025?", "ann")
        self.assertIsNone(out.message_id, (out.message_id, out.message))
        want = self._sql("SELECT 100.0*SUM(outcome='missed')/COUNT(*) FROM visits WHERE visit_date LIKE '2025-03%'")[0][0]
        self.assertIn(f"{want:.2f}%", out.text)
        other = engine.answer("What was the missed share of seen visits in March 2025?", "ann")
        self.assertNotIn(f"{want:.2f}%", other.text or "")  # a value outside the name is never dropped

    def test_a_follow_up_continues_a_rate_whose_name_holds_a_value(self) -> None:
        engine = self.world.engine(self.auth)
        one = "SELECT 100.0*SUM(outcome='missed')/COUNT(*) FROM visits WHERE visit_date LIKE '2025-{}%'"
        for question, month in (("What was the missed share in March 2025?", "03"), ("and in April 2025?", "04")):
            out = engine.answer(question, "ann", conversation_id="chat")
            self.assertIsNone(out.message_id, (question, out.message_id, out.message))
            self.assertIn(f"{self._sql(one.format(month))[0][0]:.2f}%", out.text, question)

    def test_two_periods_are_refused_with_that_reason(self) -> None:
        out = self.world.engine(self.auth).answer("What was the missed share this month and last month?", "ann")
        self.assertEqual(out.message_id, "MSG-SEM-27", (out.message_id, out.message, out.text))

    def test_the_words_share_and_the_rows_of_its_own_table_go_with_a_named_rate(self) -> None:
        engine = self.world.engine(self.auth)
        out = engine.answer("Share of visits not showing up in March 2025?", "ann")
        self.assertIsNone(out.message_id, (out.message_id, out.message))
        want = self._sql("SELECT 100.0*SUM(outcome='missed')/COUNT(*) FROM visits WHERE visit_date LIKE '2025-03%'")[0][0]
        self.assertIn(f"{want:.2f}%", out.text)
        for other in ("Share of patients not showing up in March 2025?", "Share of seen visits not showing up in March 2025?",
                      "Share of visits not showing up by doctor?", "Share of visits in March 2025?"):
            said = engine.answer(other, "ann")
            self.assertNotIn(f"{want:.2f}%", said.text or "", other)

    def test_is_empty_and_is_filled(self) -> None:
        self._is(self._calculate("Without note share"), self._sql(
            "SELECT 1.0*SUM(note IS NULL OR note='')/COUNT(*) FROM visits"))
        self._is(self._calculate("Noted minutes"), self._sql(
            "SELECT 1.0*SUM(CASE WHEN note<>'' THEN minutes_exam ELSE 0 END)/SUM(note IS NOT NULL AND note<>'') FROM visits"))
        self._is(self._calculate("Follow up missing share", split=[f"{self.table}.unit"]), self._sql(
            "SELECT unit, 1.0*SUM(follow_up_days IS NULL)/COUNT(*) FROM visits GROUP BY unit"))
        self.assertIn("note is empty", self._calculate("Without note share").answer.note_texts[-1])

    def test_every_shape(self) -> None:
        self._is(self._calculate("No show share", split=[f"{self.table}.unit"]), self._sql(
            "SELECT unit, 1.0*SUM(outcome='missed')/COUNT(*) FROM visits GROUP BY unit"))
        self._is(self._calculate("Handling minutes"), self._sql(
            "SELECT 1.0*SUM(minutes_waiting+minutes_exam+minutes_admin)/COUNT(*) FROM visits WHERE outcome='seen'"))
        out = self.world.engine(self.auth).answer("no show share by unit", "ann")
        self.assertIsNone(out.message_id, out.message)
        for unit, share in self._sql("SELECT unit, 100.0*SUM(outcome='missed')/COUNT(*) FROM visits GROUP BY unit"):
            self.assertIn(f"{unit}: {share:.2f}%", out.text)

    def test_a_difference_of_two_shares_is_said_in_points_never_in_percent(self) -> None:
        word = get_message("RATE-UNIT-POINTS")
        want = "SELECT {}100.0*(SUM(score>=9)-SUM(score<=6))/COUNT(*) FROM visits"
        months = self._calculate("Net score", split=["month"])
        self._is(months, self._sql(want.format("substr(visit_date,1,7), ") + " GROUP BY 1"))
        self._is(self._calculate("Net score"), self._sql(want.format("")))
        value = self._sql(want.format(""))[0][0]
        for said in (self._calculate("Net score").answer, months.answer,
                     self.world.engine(self.auth).answer("What is the net score?", "ann")):
            self.assertIsNone(said.message_id, said.message)
            self.assertIn(f" {word}", said.text)
            self.assertNotIn("%", said.text + " ".join(said.note_texts))
        self.assertIn(f"{value:.2f} {word}", self._calculate("Net score").answer.text)


def _club(path: Path) -> None:
    """Persons. Spain: 10 retail persons in January, 1 trade person in February. Norway: 2 persons."""
    lands = ("Germany", "France", "Austria", "Italy")
    with sqlite3.connect(path) as c:
        c.execute("CREATE TABLE person (id INTEGER PRIMARY KEY, first_name TEXT NOT NULL, last_name TEXT NOT NULL, "
                  "email_address TEXT NOT NULL, country TEXT NOT NULL, segment TEXT NOT NULL, tickets INTEGER, joined_date DATE NOT NULL)")
        for i in range(1, 301):
            first, last = trp._FIRST[i % 40], trp._LAST[(i // 40 + i) % 40]  # noqa: SLF001
            land = "Norway" if i in (7, 8) else "Spain" if (i <= 30 and i % 3 == 0) or i == 250 else lands[i % 4]
            c.execute("INSERT INTO person VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                      (i, first, last, f"{first}.{last}{i}@x.de".lower(), land, ("retail", "trade", "public")[i % 3],
                       None if i in (3, 4, 6) else 10 + i % 7, f"2025-{1 if i <= 200 else 2:02d}-{i % 27 + 1:02d}"))


class Persons(_Base):
    """A part of a rate passes the rule of small groups that the same count with the same filter, asked alone, passes."""
    make = staticmethod(_club)

    def setUp(self) -> None:
        land = lambda name: ("country", "=", name)  # noqa: E731
        every = _part()
        self._world((
            rates.Definition("Norway share", "", (_part("", land("Norway")),), (every,)),
            rates.Definition("All per Norwegian", "", (every,), (_part("", land("Norway")),), percent=False),
            rates.Definition("Norway against Italy", "", (_part("", land("Norway")), _part("", land("Italy"), sign=-1)), (every,)),
            rates.Definition("Spain share", "", (_part("", land("Spain")),), (every,)),
            rates.Definition("German share", "", (_part("", land("Germany")),), (every,)),
            rates.Definition("Tickets on retail tickets", "", (_part("tickets"),), (_part("tickets", ("segment", "=", "retail")),),
                             percent=False),
        ))

    def _single(self, land: str, **how: Any) -> Any:
        return self.world.engine(self.auth).calculate(
            {"operation": "rows", "column": self.table, "filters": [{"column": f"{self.table}.country", "value": land}],
             "split": how.get("split", []), "year": how.get("year", 0), "month": how.get("month", 0), "top": 0}, "ann")

    def _closed(self, result: Any) -> None:
        said = result.answer
        self.assertEqual(said.message_id, "CAT-REFUSE-TOO-FEW", (said.message_id, said.message, said.text, said.note_texts))
        self.assertNotIn("divided by", " ".join((said.message, said.text, *said.note_texts)))

    def test_a_part_of_too_few_persons_gives_no_rate_and_no_numbers(self) -> None:
        self.assertEqual(self._single("Norway").answer.message_id, "CAT-REFUSE-TOO-FEW")
        for name in ("Norway share", "All per Norwegian", "Norway against Italy"):
            with self.subTest(name=name):
                self._closed(self._calculate(name))
        engine = self.world.engine(self.auth)
        for question in ("What is the Norway share?", "Norway share by segment", "Norway share by month"):
            out = engine.answer(question, "ann", conversation_id=question)
            if out.choices:
                out = engine.answer(out.choices[0].value, "ann", conversation_id=question)
            self.assertNotIn("divided by", " ".join((out.message or "", out.text or "", *out.note_texts)), question)
            self.assertNotIn("%", out.text or "", question)
        self.assertIsNone(self._calculate("German share").answer.message_id)

    def test_per_group_and_per_month_as_the_single_count(self) -> None:
        segment = [f"{self.table}.segment"]
        shown = [k for k, _ in self._single("Spain", split=segment).rows]
        rate = self._calculate("Spain share", split=segment)
        self.assertEqual([k for k, _ in rate.rows], shown, (rate.answer.message_id, rate.answer.text))
        self.assertEqual(len(shown), 1)
        self.assertNotIn("trade", " ".join((rate.answer.text, *rate.answer.note_texts[:-1])))
        for how in ({"split": ["month"]}, {"year": 2025, "month": 2}, {"year": 2025, "month": 1}):
            with self.subTest(how=how):
                single, rate = self._single("Spain", **how), self._calculate("Spain share", **how)
                self.assertEqual(rate.answer.message_id, single.answer.message_id, (rate.answer.text, rate.answer.note_texts))
                if single.answer.message_id:
                    self._closed(rate)

    def test_a_follow_up_is_held_to_the_same_rule(self) -> None:
        engine = self.world.engine(self.auth)
        first = engine.answer("What was the Spain share in January 2025?", "ann", conversation_id="c")
        self.assertIsNone(first.message_id, first.message)
        then = engine.answer("and in February 2025?", "ann", conversation_id="c")
        self.assertNotIn("divided by", " ".join((then.message or "", then.text or "", *then.note_texts)))
        self.assertNotIn("%", then.text or "")

    def test_a_row_without_a_value_is_counted_once(self) -> None:
        said = self._calculate("Tickets on retail tickets").answer
        self.assertIsNone(said.message_id, said.message)
        notes = " ".join(said.note_texts)
        self.assertIn("3 rows in the calculation have no value in tickets", notes)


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
