"""count31: a question that wants only a number is no question for a personal detail.

A COUNT of rows may be asked of a table that is called by a word of a personal detail ("how many addresses are in ..."), and a
column that holds a GROUP of many persons (a country, a state, a segment, a status) groups and filters totals even when another
word of its name is a contact word. It never lists; a group of fewer persons than the setting stays hidden. Invented data."""

from __future__ import annotations

import sqlite3
import unittest
from pathlib import Path
from typing import Any

from autorag.engine import catalogue as cg
from autorag.engine import generated_measures as gm
from autorag.engine import person_evidence as pe
from autorag.engine.config import ConfigService
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_catalog as trc
from autorag.tests import test_run_measures as trm
from autorag.tests import test_run_personal as trp

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816

_STATES = ["Bavaria", "Hesse", "Saxony", "Bremen", "Berlin", "Hamburg"]
_LANDS = ["Germany", "France", "Austria", "Italy"]
_GROUPS = ("address_country", "address_state", "postal_state", "zip_country", "street_country", "account_status",
           "user_segment", "shipping_address_state", "address_status")
_CLOSED = ("birth_country", "home_address", "postal_code", "email_state_of_health", "salary_status", "health_status_of_address",
           "address_line", "gender")


def _cycle(values: list[str], count: int) -> list[str]:
    return [values[i % len(values)] for i in range(count)]


class JudgeTest(unittest.TestCase):
    def test_a_group_behind_a_contact_word_is_a_group_of_many_persons(self) -> None:
        count = 40
        columns: dict[str, tuple[str, list[Any]]] = {
            "id": ("INTEGER", list(range(count))), "first_name": ("TEXT", trp._FIRST[:count]),  # noqa: SLF001
            "last_name": ("TEXT", trp._LAST[:count]), "birth_date": ("DATE", trp._BIRTH[:count])}  # noqa: SLF001
        for name in _GROUPS + _CLOSED:
            columns[name] = ("TEXT", _cycle(_STATES, count))
        columns["home_state_address"] = ("TEXT", _cycle(_STATES, count))  # the last word says what the column is
        columns["lonely_address_state"] = ("TEXT", [f"Land{chr(65 + i // 26)}{chr(97 + i % 26)}" for i in range(count)])
        table, values = trp._table("customer", columns, "id")  # noqa: SLF001
        pe.judge([table], values, (), ConfigService())
        settings = gm.Settings.read(ConfigService())
        found = {c.name: (gm.is_personal(c.name, settings, "customer", c.about_a_person, c.cleared), c.crowd)
                 for c in table.columns}
        for name in _GROUPS:
            with self.subTest(column=name):
                self.assertEqual(found[name], (False, True))
        for name in (*_CLOSED, "home_state_address", "lonely_address_state", "first_name", "last_name"):
            with self.subTest(column=name):
                self.assertTrue(found[name][0])


def _db(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.executescript("""
        CREATE TABLE region (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE address (id INTEGER PRIMARY KEY, address_line TEXT NOT NULL, region_id INTEGER NOT NULL REFERENCES region(id),
            postal_code TEXT NOT NULL);
        CREATE TABLE person (id INTEGER PRIMARY KEY, first_name TEXT NOT NULL, last_name TEXT NOT NULL,
            email_address TEXT NOT NULL, address_country TEXT NOT NULL, segment TEXT NOT NULL);
        CREATE TABLE supplier (id INTEGER PRIMARY KEY, company_name TEXT NOT NULL, contact_name TEXT NOT NULL,
            country TEXT NOT NULL);
        """)
        conn.executemany("INSERT INTO region VALUES (?, ?)", list(enumerate(_STATES, 1)))
        for i in range(1, 301):
            first, last = trp._FIRST[i % 40], trp._LAST[(i // 40 + i) % 40]  # noqa: SLF001
            conn.execute("INSERT INTO address VALUES (?, ?, ?, ?)", (i, f"{i} Long Road", i % 6 + 1, f"8{i:04d}"))
            land = "Norway" if i in (7, 8) else _LANDS[i % 4]  # two persons only
            conn.execute("INSERT INTO person VALUES (?, ?, ?, ?, ?, ?)",
                         (i, first, last, f"{first}.{last}{i}@x.de".lower(), land, ("retail", "trade", "public")[i % 3]))
        conn.executemany("INSERT INTO supplier VALUES (?, ?, ?, ?)", [
            (i, f"Firm{i} Ltd", f"{trp._FIRST[i % 40]} {trp._LAST[(i * 3) % 40]}",  # noqa: SLF001
             "Norway" if i == 1 else _LANDS[i % 4]) for i in range(1, 61)])
    return path


class CountTest(unittest.TestCase):
    def setUp(self) -> None:
        self.world = trm._World(self)  # noqa: SLF001
        self.world.db = _db(self.world.root / "count.sqlite")
        self.world.svc = trm._service(self.world.db)  # noqa: SLF001
        self.world.cfg = self.world.svc.load()
        self.world.hidden = ()
        self.auth = tr._auth(self)  # noqa: SLF001
        self.auth.grant_resource("analyst", [trm.SRC])
        self.world.build()
        self.engine = self.world.engine(self.auth)

    def _truth(self, query: str) -> list[tuple[Any, ...]]:
        with sqlite3.connect(self.world.db) as conn:
            return conn.execute(query).fetchall()

    def test_how_many_of_a_table_called_by_a_personal_word(self) -> None:
        for question in ("how many addresses are in Bavaria", "number of addresses in Saxony", "count of addresses"):
            with self.subTest(question=question):
                answer = self.engine.answer(question, "ann")
                self.assertNotEqual(answer.message_id, "PLAN-SAY-PERSONAL", answer.message)
                self.assertNotEqual(answer.message_id, cg.PROTECTED)
        region = "Bavaria"
        result = self.engine.calculate(trc._plan("rows", "address",  # noqa: SLF001
                                                 filters=[{"column": "region.name", "value": region}]), "ann")
        self.assertEqual(int(result.rows[0][1]), self._truth(
            f"SELECT COUNT(*) FROM address a JOIN region r ON r.id = a.region_id WHERE r.name = '{region}'")[0][0])

    def test_a_personal_detail_stays_refused(self) -> None:
        for question in ("what is the address of Anna", "show the addresses in Bavaria", "list addresses",
                         "how many email addresses are there", "how many phone numbers are in Bavaria",
                         "how many people give their address in Bavaria", "how many addresses and phones are there"):
            with self.subTest(question=question):
                answer = self.engine.answer(question, "ann")
                self.assertTrue(answer.message_id, answer.text)

    def test_a_group_behind_a_contact_word_is_counted_and_small_groups_are_not_shown(self) -> None:
        answer = self.engine.answer("how many people per address country", "ann")
        self.assertIsNone(answer.message_id, answer.message)
        for land, count in self._truth("SELECT address_country, COUNT(*) FROM person GROUP BY 1 HAVING COUNT(*) >= 5"):
            self.assertIn(f"{land}: {count}", answer.text)
        self.assertNotIn("Norway", answer.text)
        few = self.engine.calculate(trc._plan("rows", "person",  # noqa: SLF001
                                              filters=[{"column": "person.address_country", "value": "Norway"}]), "ann")
        self.assertEqual(few.answer.message_id, "CAT-REFUSE-TOO-FEW")

    def test_suppliers_are_no_persons(self) -> None:
        answer = self.engine.answer("how many suppliers per country", "ann")
        self.assertIn("Norway: 1", answer.text)


if __name__ == "__main__":
    unittest.main()
