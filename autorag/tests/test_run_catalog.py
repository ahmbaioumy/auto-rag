"""run-catalog: one catalogue per database, a plan calculated on the guarded path, personal columns recognised.

RED FIRST (what fails on 84cb8c7): names, addresses and postal codes are offered as groups (`is_personal` knows no name part and
takes no table), there is no catalogue and no `engine.calculate`, and a right number is refused when its label holds ". " or
when it has eight digits before the point that read as a calendar day.

Real SQLite file, real build, real rights, real engine, no pack. Every expected number comes from handwritten SQL on the file.
"""

from __future__ import annotations

import re
import dataclasses
import sqlite3
import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import patch

from autorag.engine import answer_model as am
from autorag.engine import answer_verifier as av
from autorag.engine import catalogue as cg
from autorag.engine import discovery
from autorag.engine import generated_measures as gm
from autorag.engine import table_judgment as tj
from autorag.engine.config import ConfigService, get_message
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = tr.tearDownModule  # noqa: N816

# (table, column) as the four public practice databases name them
_MUST_WAIT = {
    "chinook": (("Customer", "FirstName"), ("Customer", "LastName"), ("Customer", "Address"), ("Customer", "PostalCode"),
                ("Employee", "BirthDate"), ("Invoice", "BillingAddress"), ("Invoice", "BillingPostalCode")),
    "northwind": (("Customers", "ContactName"), ("Customers", "Address"), ("Employees", "Notes"), ("Employees", "PhotoPath"),
                  ("Orders", "ShipName"), ("Orders", "ShipAddress"), ("Orders", "ShipPostalCode")),
    "sakila": (("actor", "first_name"), ("customer", "last_name"), ("customer", "email"), ("address", "address"),
               ("address", "address2"), ("address", "postal_code"), ("staff", "first_name")),
    "california_schools": (("schools", "Street"), ("schools", "StreetAbr"), ("schools", "Zip"), ("schools", "MailStreet"),
                           ("schools", "MailStrAbr"), ("schools", "AdmFName1"), ("schools", "AdmLName1"),
                           ("schools", "AdmEmail1")),
}
_MUST_STAY = {
    "chinook": (("Customer", "Company"), ("Customer", "City"), ("Customer", "Country"), ("Album", "Title"), ("Artist", "Name"),
                ("Genre", "Name"), ("Invoice", "BillingCity")),
    "northwind": (("Customers", "CompanyName"), ("Suppliers", "CompanyName"), ("Shippers", "CompanyName"),
                  ("Products", "ProductName"), ("Categories", "CategoryName"), ("Customers", "City"), ("Orders", "ShipCountry")),
    "sakila": (("country", "country"), ("city", "city"), ("category", "name"), ("film", "title"), ("film", "rating"),
               ("customer", "address_id"), ("address", "address_id")),
    "california_schools": (("schools", "County"), ("schools", "District"), ("schools", "School"), ("schools", "City"),
                           ("frpm", "School Name"), ("frpm", "District Name"), ("satscores", "cname")),
}


class PersonalColumnsTest(unittest.TestCase):
    def test_names_addresses_and_mail_wait_and_things_stay(self) -> None:
        settings = gm.Settings.read(ConfigService())
        for database, columns in _MUST_WAIT.items():
            for table, column in columns:
                with self.subTest(database=database, column=f"{table}.{column}"):
                    self.assertTrue(gm.is_personal(column, settings, table))
        for database, columns in _MUST_STAY.items():
            for table, column in columns:
                with self.subTest(database=database, column=f"{table}.{column}"):
                    self.assertFalse(gm.is_personal(column, settings, table))


class CompanyNameTest(unittest.TestCase):
    def test_every_word_list_is_read_into_its_own_setting(self) -> None:
        service = ConfigService()
        settings = gm.Settings.read(service)
        for key in ("unit_words", "name_words", "person_name_words", "lookup_words"):
            want = {str(w).casefold() for w in service.engine_setting("generated_measures", key)}
            self.assertEqual(set(getattr(settings, key)), want, key)

    def test_the_name_of_a_company_is_a_group_and_the_name_of_its_contact_is_not(self) -> None:
        settings = gm.Settings.read(ConfigService())
        self.assertFalse(gm.is_personal("name", settings, "suppliers"))
        self.assertTrue(gm.is_personal("contact_name", settings, "suppliers"))
        self.assertTrue(gm.is_personal("name", settings, "drivers"))


class ClearDateTest(unittest.TestCase):
    def test_a_date_column_is_chosen_only_when_it_is_clear(self) -> None:
        def chosen(table: str, *columns: str) -> str | None:
            info = discovery.TableInfo(schema_name="main", name=table, columns=[
                discovery.ColumnInfo(name=c, type_name="date", nullable=True, ordinal=i) for i, c in enumerate(columns)])
            judged = tj.judge(tj.collect_facts(info, []))
            return judged["usual_date"] or judged["named_date"]["column"]

        self.assertEqual(chosen("orders", "order_date"), "order_date")
        self.assertEqual(chosen("orders", "order_date", "ship_date"), "order_date")
        self.assertIsNone(chosen("shipments", "order_date", "due_date"))


class ReadableNamesTest(unittest.TestCase):
    def test_counts_of_link_columns_and_totals_are_named_by_rule(self) -> None:
        world = _Shop(self)
        world.build()
        gm.confirm_all_clear(world.store, world.model(), by="admin")
        names = {s.name: s.aliases for s in world.model().generated}
        self.assertIn("number of customers in order lines", names)
        self.assertIn("number of different customer id", " ".join(names["number of customers in order lines"]))
        self.assertIn("total amount of order lines", names)
        self.assertIn("total amount", names["total amount of order lines"])


class VerifierReadsRightNumbersTest(unittest.TestCase):
    def _ok(self, rows: list[dict[str, Any]], text: str | None = None) -> bool:
        settings = av.VerifierSettings.from_config(ConfigService().load())
        claims = av.bind(rows, metric_id="m", unit="", label_column="g", label="x", certificate_id="c")
        return av._assertions_ok(text or av.render(claims, settings), claims, settings, (), True, "2026-12-26")  # noqa: SLF001

    def test_a_full_stop_inside_a_label_does_not_split_the_sentence(self) -> None:
        rows = [{"g": "St. Martin", "value": 0.99}, {"g": "Queen", "value": 1.5}]
        self.assertTrue(self._ok(rows))
        self.assertFalse(self._ok(rows, "St. Martin: 1.50; Queen: 0.99"))

    def test_a_line_the_code_writes_is_right_although_its_digits_look_like_a_day_or_a_data_value(self) -> None:
        for label, value in (("Brazil", 46250121.5465), ("enrollment k 12", 6199569.0), ("Alpine", 17)):
            settings = av.VerifierSettings.from_config(ConfigService().load())
            claims = av.bind([{"g": label, "value": value}], metric_id="m", unit="", label_column="g", label="x", certificate_id="c")
            line = av.render(claims, settings)
            self.assertTrue(av._assertions_ok(line, claims, settings, ("12", "K", "17"), True, "2026-12-26"), line)  # noqa: SLF001
            self.assertFalse(av._assertions_ok(line + " for K", claims, settings, ("K",), True, "2026-12-26"), line)  # noqa: SLF001


def _shop(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE customers (id INTEGER PRIMARY KEY, first_name TEXT NOT NULL, region TEXT NOT NULL)")
        conn.executemany("INSERT INTO customers VALUES (?, ?, ?)",
                         [(i, ("Ann", "Ben", "Cy")[i % 3], ("West", "East")[i % 2]) for i in range(1, 41)])
        conn.execute("CREATE TABLE order_lines (id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id), "
                     "status TEXT NOT NULL, unit_price REAL NOT NULL, quantity INTEGER NOT NULL, amount INTEGER NOT NULL, "
                     "order_date DATE NOT NULL)")
        conn.executemany("INSERT INTO order_lines VALUES (?, ?, ?, ?, ?, ?, ?)",
                         [(i, (i * 7) % 40 + 1, ("open", "paid")[i % 2], (i % 9) + 0.5, i % 4 + 1, (i * 13) % 97 + 1,
                           f"{2025 + i % 2}-{(i % 3) + 1:02d}-{(i % 27) + 1:02d}") for i in range(1, 201)])
    return path


class _Shop(trm._World):  # noqa: SLF001
    def __init__(self, case: unittest.TestCase) -> None:
        super().__init__(case)
        self.db = _shop(self.root / "lines.sqlite")
        self.svc = trm._service(self.db)  # noqa: SLF001
        self.cfg = self.svc.load()
        self.hidden = ()


def _plan(operation: str, column: str, **more: Any) -> dict[str, Any]:
    return {"operation": operation, "column": column, "filters": [], "split": [], "year": 0, "month": 0, "top": 0, **more}


def _haulage(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE trips (id INTEGER PRIMARY KEY, freight REAL NOT NULL, unit_price REAL NOT NULL, "
                     "quantity INTEGER NOT NULL, rating INTEGER NOT NULL, trip_date DATE NOT NULL)")
        conn.executemany("INSERT INTO trips VALUES (?, ?, ?, ?, ?, ?)",
                         [(i, (i * 11) % 53 + 0.25, (i % 7) + 1.5, i % 5 + 1, i % 4 + 1,
                           f"{2024 + i % 2}-{(i % 4) + 1:02d}-{(i % 20) + 1:02d}") for i in range(1, 121)])
        conn.execute("CREATE TABLE tolls (id INTEGER PRIMARY KEY, currency TEXT NOT NULL, amount REAL NOT NULL)")
        conn.executemany("INSERT INTO tolls VALUES (?, ?, ?)",
                         [(i, ("EUR", "USD")[i % 2], i % 13 + 1.0) for i in range(1, 61)])
        conn.execute("CREATE TABLE legs (id INTEGER PRIMARY KEY, trip_id INTEGER NOT NULL REFERENCES trips(id), "
                     "freight REAL NOT NULL)")
        conn.executemany("INSERT INTO legs VALUES (?, ?, ?)", [(i, (i * 7) % 90 + 1, (i % 17) + 0.5) for i in range(1, 401)])
    return path


class _Haulage(trm._World):  # noqa: SLF001
    def __init__(self, case: unittest.TestCase) -> None:
        super().__init__(case)
        self.db = _haulage(self.root / "haulage.sqlite")
        self.svc = trm._service(self.db)  # noqa: SLF001
        self.cfg = self.svc.load()
        self.hidden = ()


class PlainCalculationsTest(unittest.TestCase):
    """P1: average, smallest, largest and the sum of an amount or a quantity need no admin; the answer says so."""

    def setUp(self) -> None:
        self.world = _Haulage(self)
        self.auth = tr._auth(self)  # noqa: SLF001
        self.auth.grant_resource("analyst", [trm.SRC])
        self.world.build()

    def _calculate(self, plan: dict[str, Any]) -> Any:
        return self.world.engine(self.auth).calculate(plan, "ann")

    def _one(self, plan: dict[str, Any], query: str) -> Any:
        result = self._calculate(plan)
        self.assertIsNone(result.answer.message_id, result.answer.message)
        with sqlite3.connect(self.world.db) as conn:
            want = conn.execute(query).fetchone()[0]
        self.assertAlmostEqual(float(result.rows[0][1]), float(want), places=2)
        return result.answer

    def _save(self, subject: str, choice: str) -> None:
        gm._save(self.world.store, [gm.decision(subject, choice, by="admin")], None, self.world.svc,  # noqa: SLF001
                 "confirm_one", "admin")

    def test_usable_at_once_and_the_answer_says_that_nobody_confirmed_it(self) -> None:
        for operation, column, query in (
                ("average", "trips.unit_price", "SELECT AVG(unit_price) FROM trips"),
                ("largest", "trips.rating", "SELECT MAX(rating) FROM trips"),
                ("sum", "trips.freight", "SELECT SUM(freight) FROM trips")):
            with self.subTest(column=column, operation=operation):
                answer = self._one(_plan(operation, column), query)
                self.assertIn("CAT-NOTE-AUTO", [n.message_id for n in answer.answer_notes])
        # a price times a count is never added up without the admin's Yes (LAYER-FORM 0a)
        self.assertIsNotNone(self._calculate(_plan("sum", "trips.unit_price*quantity")).answer.message_id)
        self._save("trips.unit_price*quantity", gm.SUM)
        self._one(_plan("sum", "trips.unit_price*quantity"), "SELECT SUM(unit_price*quantity) FROM trips")
        self._save("trips.freight", gm.SUM)
        confirmed = self._one(_plan("sum", "trips.freight"), "SELECT SUM(freight) FROM trips")
        self.assertNotIn("CAT-NOTE-AUTO", [n.message_id for n in confirmed.answer_notes])

    def test_two_steps_first_the_sum_per_trip_then_the_second_step(self) -> None:
        for operation, function in (("average", "AVG"), ("largest", "MAX"), ("smallest", "MIN")):
            with self.subTest(operation=operation):
                answer = self._one(_plan(operation, "legs.freight", per="trips"),
                                   f"SELECT {function}(t) FROM (SELECT SUM(freight) t FROM legs GROUP BY trip_id)")
                self.assertIn("of the trip totals", answer.message or answer.text)
        self.assertEqual(self._calculate(_plan("sum", "legs.freight", per="trips")).rows, ())

    def test_a_row_without_a_date_takes_the_date_of_the_row_it_belongs_to(self) -> None:
        answer = self._one(_plan("sum", "legs.freight", year=2025, month=2),
                           "SELECT SUM(l.freight) FROM legs l JOIN trips t ON t.id=l.trip_id WHERE t.trip_date LIKE '2025-02%'")
        self.assertIn("by the trip's date", answer.message or answer.text)
        result = self._calculate(_plan("rows", "legs", split=["year"]))
        self.assertIsNone(result.answer.message_id, result.answer.message)
        with sqlite3.connect(self.world.db) as conn:
            want = dict(conn.execute("SELECT substr(t.trip_date,1,4), COUNT(*) FROM legs l JOIN trips t ON t.id=l.trip_id GROUP BY 1"))
        self.assertEqual({labels[0]: int(value) for labels, value in result.rows}, want)

    def test_never_a_price_a_rating_or_a_second_currency_and_the_admin_can_switch_off(self) -> None:
        for column in ("trips.unit_price", "trips.rating", "tolls.amount"):
            with self.subTest(column=column):
                self.assertEqual(self._calculate(_plan("sum", column)).rows, ())
        self._save("trips.unit_price*quantity", gm.HIDDEN)
        self.assertEqual(self._calculate(_plan("sum", "trips.unit_price*quantity")).rows, ())


def _billing(path: Path, extra: str) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute(f"CREATE TABLE invoices (id INTEGER PRIMARY KEY, billing_country TEXT, {extra}total REAL NOT NULL, "
                     "invoice_date DATE NOT NULL)")
        marks = ",".join("?" * (4 + extra.count(",")))
        conn.executemany(f"INSERT INTO invoices VALUES ({marks})",
                         [(i, ("Canada", "Norway", "Peru")[i % 3], *([f"p{i}@example.org"] * extra.count(",")), i * 1.5,
                           f"2025-0{i % 4 + 1}-1{i % 9}") for i in range(1, 61)])
    return path


class CardAndClickTest(unittest.TestCase):
    """A card offers only what its click can answer, and the click still asks the rules of that moment."""

    QUESTION = "How many invoices were billed in Canada?"

    def engine(self, extra: str) -> Any:
        world = trm._World(self)  # noqa: SLF001
        world.db = _billing(world.root / "billing.sqlite", extra)
        world.svc = trm._service(world.db)  # noqa: SLF001
        world.cfg, world.hidden = world.svc.load(), ()
        self.auth = tr._auth(self)  # noqa: SLF001
        self.auth.grant_resource("analyst", [trm.SRC])
        world.build()
        self.world = world
        return world.engine(self.auth)

    def test_the_card_is_offered_and_its_click_answers(self) -> None:
        engine = self.engine("")
        asked = engine.answer(self.QUESTION, "ann", conversation_id="c")
        self.assertTrue(asked.choices, asked.message)
        got = engine.answer(asked.choices[0].value, "ann", conversation_id="c")
        self.assertIsNone(got.message_id, got.message)
        self.assertIn("20", got.text)

    def test_a_column_that_only_shares_a_word_with_the_app_keeps_the_card(self) -> None:
        engine = self.engine("record_email TEXT, ")
        asked = engine.answer(self.QUESTION, "ann", conversation_id="c")
        self.assertTrue(asked.choices, asked.message)
        got = engine.answer(asked.choices[0].value, "ann", conversation_id="c")
        self.assertIsNone(got.message_id, got.message)
        self.assertIn("20", got.text)

    def test_a_column_without_the_right_reads_like_an_invented_word(self) -> None:
        engine = self.engine("billing_postal_code TEXT, ")
        admin = engine.answer("How many invoices by billing postal code?", "ann", conversation_id="a")
        self.assertIn(admin.message_id, ("CAT-REFUSE-PROTECTED", "PLAN-SAY-PROTECTED"), admin.message)
        self.auth.grant_resource("analyst", [f"{trm.SRC}/invoices/billing_postal_code"], deny_rule=True)
        said = []
        for name in ("billing postal code", "billing zorble mark"):
            out = engine.answer(f"How many invoices by {name}?", "ann", conversation_id=name)
            said.append((out.message_id, (out.message or out.text).replace(name, "<name>"),
                         tuple(c.label.replace(name, "<name>") for c in out.choices)))
        self.assertEqual(said[0], said[1])

    def test_no_card_whose_click_is_refused_as_protected(self) -> None:
        engine = self.engine("dates_email TEXT, ")  # the card says "all dates": the click reads it as this column
        asked = engine.answer(self.QUESTION, "ann", conversation_id="c")
        for choice in asked.choices[:-1]:
            got = engine.answer(choice.value, "ann", conversation_id="c")
            self.assertNotEqual(got.message_id, "CAT-REFUSE-PROTECTED", choice.value)
        self.assertFalse(asked.choices, [c.value for c in asked.choices])
        self.assertNotEqual(asked.message_id, "CAT-REFUSE-PROTECTED")
        self.assertNotIn("email", (asked.message or asked.text).casefold())

    def test_a_split_answered_from_two_states_is_calculated_again_or_not_at_all(self) -> None:
        engine = self.engine("")
        plan = {"operation": "rows", "column": "invoices", "filters": [], "split": ["year"], "year": 0, "month": 0,
                "top": 0}
        clean = engine.calculate(plan, "ann")
        self.assertIsNone(clean.answer.message_id, clean.answer.message)
        store, part = self.world.store, engine._calculate_one  # noqa: SLF001
        for moves, message_id in ((1, None), (99, "PLAN-SAY-DATA-UPDATED")):
            done: list[int] = []

            def hooked(*args: Any, **kwargs: Any) -> Any:
                done.append(1)
                if 1 < len(done) <= 1 + moves:  # an update arrives between two parts
                    store.publish_items(list(store._active_items()), watermarks={"update": str(len(done)) + str(moves)},  # noqa: SLF001
                                        expected_generation=store.active_generation(), keep_active_files=True)
                return part(*args, **kwargs)

            with patch.object(engine, "_calculate_one", hooked):
                got = engine.calculate(plan, "ann")
            self.assertEqual(got.answer.message_id, message_id, (moves, got.answer.message, len(done)))
            if message_id:
                self.assertEqual(got.rows, ())
            else:
                self.assertEqual(got.rows, clean.rows)
                self.assertGreater(len(done), 2)

    def test_a_column_closed_between_card_and_click_is_refused(self) -> None:
        engine = self.engine("")
        asked = engine.answer(self.QUESTION, "ann", conversation_id="c")
        self.assertTrue(asked.choices, asked.message)
        self.auth.grant_resource("analyst", [f"{trm.SRC}/invoices/billing_country"], deny_rule=True)
        got = engine.answer(asked.choices[0].value, "ann", conversation_id="c")
        self.assertIsNotNone(got.message_id, got.text)


def _people(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        for table, columns in (("invoices", ("billing_country", "billing_city")),
                               ("customers", ("engine", "engine_model", "country")), ("shops", ("city", "country"))):
            conn.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, " + " TEXT, ".join(columns) + " TEXT)")
            conn.executemany(f"INSERT INTO {table} VALUES (?{', ?' * len(columns)})",
                             [(i, *(f"{('red', 'blue', 'green')[(i + n) % 3]} {n}" for n in range(len(columns))))
                              for i in range(1, 31)])
    return path


class OpenNameIsNotASlipTest(unittest.TestCase):
    """The exact name of an open column the person may read is that column, not a slip of the pen for a protected one.
    Everything else is judged as before. Which columns are protected is set here; the rest is the real app."""

    def setUp(self) -> None:
        world = trm._World(self)  # noqa: SLF001
        world.db = _people(world.root / "people.sqlite")
        world.svc = trm._service(world.db)  # noqa: SLF001
        world.cfg, world.hidden = world.svc.load(), ()
        self.auth = tr._auth(self)  # noqa: SLF001
        self.auth.grant_resource("analyst", [trm.SRC])
        world.build()
        self.engine = world.engine(self.auth)

    def refused(self, table: str, column: str, question: str) -> bool:
        real = self.engine._catalogue_for  # noqa: SLF001
        protected = ((table, column, (column.replace("_", " "),)),)

        def catalogue(generation: int) -> Any:
            found = real(generation)
            return dataclasses.replace(found, protected=protected, entries=tuple(
                e for e in found.entries if (e.table, e.column) != (table, column)))

        with patch.object(self.engine, "_catalogue_for", catalogue):
            self.engine._tls.catalogue = None  # noqa: SLF001
            try:
                return self.engine._asks_protected(question, "ann")  # noqa: SLF001
            finally:
                self.engine._tls.catalogue = None  # noqa: SLF001

    def check(self, table: str, column: str, cases: dict[str, bool]) -> None:
        got = {question: self.refused(table, column, question) for question in cases}
        self.assertEqual(got, cases)

    def test_billing_country_is_not_billing_city(self) -> None:
        self.check("invoices", "billing_city", {
            "the number of invoices, only where billing country of invoices is Canada": False,
            "the number of invoices by billing city": True,
            "the number of invoices by billing citty": True,
            "invoices by billing country and billing city": True,
            "invoices by billing country and billing citty": True})

    def test_a_longer_open_name_is_not_the_shorter_protected_one_and_frees_no_word_beside_it(self) -> None:
        self.check("customers", "engine", {
            "the engine model of customers": False,
            "the engine of customers": True,
            "the enginne of customers": True,
            "customer engine country": True,
            "the engine model and engine of customers": True})

    def test_an_open_column_of_another_table_opens_nothing(self) -> None:
        self.check("customers", "country", {"the country of customers": True, "customers by country": True})
        self.check("invoices", "billing_city", {"invoices by billing country": False})

    def test_an_exact_protected_name_is_not_opened_by_the_same_name_elsewhere(self) -> None:
        self.check("customers", "country", {"how many by country": True})

    def test_without_the_right_to_the_open_column_it_is_refused_as_before(self) -> None:
        self.auth.grant_resource("analyst", [f"{trm.SRC}/invoices/billing_country"], deny_rule=True)
        self.check("invoices", "billing_city", {"invoices by billing country": True})


def _library(path: Path) -> Path:
    """Two ways from a loan to a town: the reader's own town, and the town of the reader's branch (a table of two rows)."""
    towns = [f"town {chr(65 + i)}" for i in range(12)]
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE towns (town_id INTEGER PRIMARY KEY, town TEXT NOT NULL)")
        conn.executemany("INSERT INTO towns VALUES (?, ?)", list(enumerate(towns, 1)))
        conn.execute("CREATE TABLE branches (branch_id INTEGER PRIMARY KEY, town_id INTEGER NOT NULL REFERENCES towns(town_id), "
                     "city TEXT NOT NULL)")
        conn.executemany("INSERT INTO branches VALUES (?, ?, ?)", [(1, 2, "Northgate"), (2, 5, "Southmill")])
        conn.execute("CREATE TABLE staff (staff_id INTEGER PRIMARY KEY, home_city TEXT NOT NULL)")
        conn.executemany("INSERT INTO staff VALUES (?, ?)", [(1, "Eastwold"), (2, "Westbury")])
        conn.execute("CREATE TABLE readers (reader_id INTEGER PRIMARY KEY, town_id INTEGER NOT NULL REFERENCES towns(town_id), "
                     "branch_id INTEGER NOT NULL REFERENCES branches(branch_id))")
        conn.executemany("INSERT INTO readers VALUES (?, ?, ?)", [(i, (i * 5) % 12 + 1, i % 2 + 1) for i in range(1, 61)])
        conn.execute("CREATE TABLE loans (loan_id INTEGER PRIMARY KEY, reader_id INTEGER NOT NULL REFERENCES readers(reader_id), "
                     "days INTEGER NOT NULL)")
        conn.executemany("INSERT INTO loans VALUES (?, ?, ?)", [(i, (i * 7) % 60 + 1, i % 21 + 1) for i in range(1, 301)])
    return path


class _Library(trm._World):  # noqa: SLF001
    def __init__(self, case: unittest.TestCase) -> None:
        super().__init__(case)
        self.db = _library(self.root / "library.sqlite")
        self.svc = trm._service(self.db)  # noqa: SLF001
        self.cfg = self.svc.load()
        self.hidden = ()


class DeclaredLinksTest(unittest.TestCase):
    """P2: a declared link that measured clean belongs to "Accept all recommended", also over a chain."""

    def test_a_chain_of_declared_links_is_confirmed_and_usable_after_accept_all(self) -> None:
        world = _Library(self)
        auth = tr._auth(self)  # noqa: SLF001
        auth.grant_resource("analyst", [trm.SRC])
        world.build()
        am.accept_recommended(world.store, world.model, by="admin")
        states = {(s.child, s.parent): s.state for s in world.model().link_states}
        for pair, state in states.items():
            self.assertNotEqual(state, am.L_UNCONFIRMED, pair)
        result = world.engine(auth).calculate(_plan("rows", "loans", split=["towns.town"]), "ann")
        self.assertIsNone(result.answer.message_id, result.answer.message)
        with sqlite3.connect(world.db) as conn:
            want = dict(conn.execute("SELECT t.town, COUNT(*) FROM loans l JOIN readers r ON r.reader_id=l.reader_id "
                                     "JOIN towns t ON t.town_id=r.town_id GROUP BY 1"))
        self.assertEqual({labels[0]: int(value) for labels, value in result.rows}, want)


class TwoWaysTest(unittest.TestCase):
    """F: two ways of the same length are a choice for the admin, never "confirm the link", and no internal name is shown."""

    def test_the_refusal_names_the_tables_and_asks_for_a_choice(self) -> None:
        world = _Depots(self)
        auth = tr._auth(self)  # noqa: SLF001
        auth.grant_resource("analyst", [trm.SRC])
        world.build()
        am.accept_recommended(world.store, world.model, by="admin")
        result = world.engine(auth).calculate(_plan("rows", "runs", split=["depots"]), "ann")
        self.assertEqual((result.answer.message_id, result.rows), ("CAT-REFUSE-TWO-WAYS", ()))
        self.assertNotIn("gm_", result.answer.message)


def _depots(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE depots (depot_id INTEGER PRIMARY KEY, city TEXT NOT NULL)")
        conn.executemany("INSERT INTO depots VALUES (?, ?)", [(i, f"city {chr(64 + i)}") for i in range(1, 31)])
        for name in ("vans", "drivers"):
            conn.execute(f"CREATE TABLE {name} ({name[:-1]}_id INTEGER PRIMARY KEY, "
                         "depot_id INTEGER NOT NULL REFERENCES depots(depot_id))")
            conn.executemany(f"INSERT INTO {name} VALUES (?, ?)", [(i, i % 30 + 1) for i in range(1, 61)])
        conn.execute("CREATE TABLE runs (run_id INTEGER PRIMARY KEY, van_id INTEGER NOT NULL REFERENCES vans(van_id), "
                     "driver_id INTEGER NOT NULL REFERENCES drivers(driver_id))")
        conn.executemany("INSERT INTO runs VALUES (?, ?, ?)", [(i, i % 60 + 1, (i * 7) % 60 + 1) for i in range(1, 201)])
    return path


class _Depots(trm._World):  # noqa: SLF001
    def __init__(self, case: unittest.TestCase) -> None:
        super().__init__(case)
        self.db = _depots(self.root / "depots.sqlite")
        self.svc = trm._service(self.db)  # noqa: SLF001
        self.cfg = self.svc.load()
        self.hidden = ()


class SmallLookupTest(unittest.TestCase):
    """Item 1 / P6: a place name in a lookup table of two rows is a group; the same in a table about persons stays hidden."""

    def test_a_place_in_a_tiny_lookup_table_is_a_group_and_one_about_persons_is_not(self) -> None:
        world = _Library(self)
        auth = tr._auth(self)  # noqa: SLF001
        auth.grant_resource("analyst", [trm.SRC])
        world.build()
        am.accept_recommended(world.store, world.model, by="admin")
        result = world.engine(auth).calculate(_plan("rows", "readers", split=["branches.city"]), "ann")
        self.assertIsNone(result.answer.message_id, result.answer.message)
        with sqlite3.connect(world.db) as conn:
            want = dict(conn.execute("SELECT b.city, COUNT(*) FROM readers r JOIN branches b ON b.branch_id=r.branch_id GROUP BY 1"))
        self.assertEqual({labels[0]: int(value) for labels, value in result.rows}, want)
        result = world.engine(auth).calculate(_plan("rows", "readers", split=["branches"]), "ann")
        self.assertIsNone(result.answer.message_id, result.answer.message)
        self.assertEqual({labels[0] for labels, _ in result.rows}, {"Branch 1", "Branch 2"})
        self.assertIn("Branch 1", result.answer.text)
        self.assertEqual(world.engine(auth).calculate(_plan("rows", "loans", split=["staff"]), "ann").rows, ())
        groups = {(d.table, d.column) for d in world.model().model.dimensions}
        self.assertNotIn(("staff", "home_city"), groups)
        stored = b"".join(p.read_bytes() for p in Path(world.store.root).rglob("*") if p.is_file())
        self.assertNotIn(b"Eastwold", stored)


class NameCardTest(unittest.TestCase):
    """P7: one card per table about persons; recommended choices keep the names hidden, Yes makes them groups."""

    def test_one_yes_for_the_names_of_a_table_and_only_then_they_are_a_group(self) -> None:
        world = _Shop(self)
        auth = tr._auth(self)  # noqa: SLF001
        auth.grant_resource("analyst", [trm.SRC])
        world.build()
        gm.confirm_all_clear(world.store, world.model(), by="admin")
        plan = _plan("sum", "order_lines.amount", split=["customers.first_name"])
        self.assertEqual(world.engine(auth).calculate(plan, "ann").rows, ())
        cards = [p for p in gm.list_proposals(world.model()) if p.kind == gm.P_NAMES]
        self.assertEqual([(c.subject, c.decision) for c in cards], [("customers.*names", "")])
        self.assertIn("customer names", cards[0].reason)
        gm.confirm_one(world.store, world.model(), "customers.*names", gm.USE, by="admin")
        result = world.engine(auth).calculate(plan, "ann")
        self.assertIsNone(result.answer.message_id, result.answer.message)
        with sqlite3.connect(world.db) as conn:
            want = dict(conn.execute("SELECT c.first_name, SUM(o.amount) FROM order_lines o JOIN customers c "
                                     "ON c.id=o.customer_id GROUP BY 1"))
        self.assertEqual({labels[0]: int(value) for labels, value in result.rows}, want)


def _school(path: Path) -> Path:
    """courses: each has one topic (through a link table) and several rooms (through another)."""
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE topics (topic_id INTEGER PRIMARY KEY, topic TEXT NOT NULL)")
        conn.executemany("INSERT INTO topics VALUES (?, ?)", [(i, f"topic {chr(64 + i)}") for i in range(1, 9)])
        conn.execute("CREATE TABLE rooms (room_id INTEGER PRIMARY KEY, room_name TEXT NOT NULL)")
        conn.executemany("INSERT INTO rooms VALUES (?, ?)", [(i, f"room {chr(64 + i)}") for i in range(1, 9)])
        conn.execute("CREATE TABLE courses (course_id INTEGER PRIMARY KEY, fee INTEGER NOT NULL)")
        conn.executemany("INSERT INTO courses VALUES (?, ?)", [(i, i % 30 + 10) for i in range(1, 101)])
        conn.execute("CREATE TABLE course_topic (course_id INTEGER NOT NULL REFERENCES courses(course_id), "
                     "topic_id INTEGER NOT NULL REFERENCES topics(topic_id), PRIMARY KEY (course_id, topic_id))")
        conn.executemany("INSERT INTO course_topic VALUES (?, ?)", [(i, (i * 3) % 8 + 1) for i in range(1, 101)])
        conn.execute("CREATE TABLE course_room (course_id INTEGER NOT NULL REFERENCES courses(course_id), "
                     "room_id INTEGER NOT NULL REFERENCES rooms(room_id), PRIMARY KEY (course_id, room_id))")
        conn.executemany("INSERT INTO course_room VALUES (?, ?)",
                         [(i, (i + k) % 8 + 1) for i in range(1, 101) for k in range(i % 3 + 1)])
    return path


class _School(trm._World):  # noqa: SLF001
    def __init__(self, case: unittest.TestCase) -> None:
        super().__init__(case)
        self.db = _school(self.root / "school.sqlite")
        self.svc = trm._service(self.db)  # noqa: SLF001
        self.cfg = self.svc.load()
        self.hidden = ()


class LinkTableTest(unittest.TestCase):
    """P4: through a pure link table; several parents count each thing once per group and say so."""

    def setUp(self) -> None:
        self.world = _School(self)
        self.auth = tr._auth(self)  # noqa: SLF001
        self.auth.grant_resource("analyst", [trm.SRC])
        self.world.build()
        am.accept_recommended(self.world.store, self.world.model, by="admin")

    def _got(self, plan: dict[str, Any], query: str) -> Any:
        result = self.world.engine(self.auth).calculate(plan, "ann")
        self.assertIsNone(result.answer.message_id, result.answer.message)
        with sqlite3.connect(self.world.db) as conn:
            want = {str(k): int(v) for k, v in conn.execute(query)}
        self.assertEqual({labels[0]: int(value) for labels, value in result.rows}, want)
        return result.answer

    def test_one_parent_counts_and_sums_and_several_parents_count_once_per_group(self) -> None:
        self._got(_plan("sum", "courses.fee", split=["topics.topic"]),
                  "SELECT t.topic, SUM(c.fee) FROM courses c JOIN course_topic l USING (course_id) JOIN topics t USING (topic_id) "
                  "GROUP BY 1")
        answer = self._got(_plan("rows", "courses", split=["rooms.room_name"]),
                           "SELECT r.room_name, COUNT(DISTINCT l.course_id) FROM course_room l JOIN rooms r USING (room_id) "
                           "GROUP BY 1")
        self.assertIn("CAT-NOTE-OVERLAP", [n.message_id for n in answer.answer_notes])
        self.assertEqual(self.world.engine(self.auth).calculate(_plan("sum", "courses.fee", split=["rooms.room_name"]),
                                                               "ann").rows, ())


def _clinic(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE visits (id INTEGER PRIMARY KEY, arrived TEXT NOT NULL)")
        conn.executemany("INSERT INTO visits VALUES (?, ?)",
                         [(i, f"{2023 + i % 2}-{(i % 6) + 1:02d}-{(i % 27) + 1:02d} 00:00:00") for i in range(1, 91)])
        conn.execute("CREATE TABLE calls (id INTEGER PRIMARY KEY, note_day TEXT NOT NULL)")
        conn.executemany("INSERT INTO calls VALUES (?, ?)",
                         [(i, "unknown" if i == 7 else f"2024-01-{(i % 27) + 1:02d}") for i in range(1, 61)])
    return path


class _Clinic(trm._World):  # noqa: SLF001
    def __init__(self, case: unittest.TestCase) -> None:
        super().__init__(case)
        self.db = _clinic(self.root / "clinic.sqlite")
        self.svc = trm._service(self.db)  # noqa: SLF001
        self.cfg = self.svc.load()
        self.hidden = ()


class TextDatesTest(unittest.TestCase):
    """A: dates held as text are dates when every value is one; one value that does not fit and the column is not used."""

    def test_text_dates_split_by_year_and_month_and_a_spoiled_column_is_not_a_date(self) -> None:
        world = _Clinic(self)
        auth = tr._auth(self)  # noqa: SLF001
        auth.grant_resource("analyst", [trm.SRC])
        world.build()
        roles = {e.id: e.role for e in world.model().entries}
        self.assertEqual(roles["visits.arrived"], gm.R_DATE)
        self.assertNotEqual(roles.get("calls.note_day"), gm.R_DATE)
        result = world.engine(auth).calculate(_plan("rows", "visits", split=["month"], year=2024), "ann")
        self.assertIsNone(result.answer.message_id, result.answer.message)
        with sqlite3.connect(world.db) as conn:
            want = dict(conn.execute("SELECT substr(arrived,1,7), COUNT(*) FROM visits WHERE arrived LIKE '2024%' GROUP BY 1"))
        self.assertEqual({labels[0]: int(value) for labels, value in result.rows}, want)
        for operation, function in (("smallest", "MIN"), ("largest", "MAX")):
            result = world.engine(auth).calculate(_plan(operation, "visits.arrived"), "ann")
            self.assertIsNone(result.answer.message_id, result.answer.message)
            with sqlite3.connect(world.db) as conn:
                day = conn.execute(f"SELECT substr({function}(arrived),1,10) FROM visits").fetchone()[0]
            self.assertIn(day, result.answer.text)


class CalculateTest(unittest.TestCase):
    def setUp(self) -> None:
        self.world = _Shop(self)
        self.auth = tr._auth(self)  # noqa: SLF001 - ann (analyst, rights), bob (viewer, no rights)
        self.auth.grant_resource("analyst", [trm.SRC])
        self.world.build()

    def _calculate(self, plan: dict[str, Any], user: str = "ann") -> Any:
        return self.world.engine(self.auth).calculate(plan, user)

    def _rows(self, plan: dict[str, Any]) -> dict[tuple[str, ...], Decimal]:
        result = self._calculate(plan)
        self.assertIsNone(result.answer.message_id, result.answer.message)
        self.assertTrue(result.read_at)
        return {labels: Decimal(str(value)) for labels, value in result.rows}

    def _sql(self, query: str) -> dict[tuple[str, ...], Decimal]:
        with sqlite3.connect(self.world.db) as conn:
            return {tuple(str(v) for v in r[:-1]): Decimal(str(r[-1])) for r in conn.execute(query)}

    def _close(self, got: dict, want: dict) -> None:
        self.assertEqual(set(got), set(want))
        for key, value in want.items():
            self.assertAlmostEqual(float(got[key]), float(value), places=2, msg=key)

    def test_counts_split_filter_period_top_and_share_against_sql(self) -> None:
        self._close(self._rows(_plan("rows", "order_lines")), self._sql("SELECT COUNT(*) FROM order_lines"))
        self._close(self._rows(_plan("rows", "order_lines", split=["customers.region"], year=2026, month=2)),
                    self._sql("SELECT c.region, COUNT(*) FROM order_lines o JOIN customers c ON c.id=o.customer_id "
                              "WHERE o.order_date LIKE '2026-02%' GROUP BY 1"))
        self._close(self._rows(_plan("rows", "order_lines", split=["year"])),
                    self._sql("SELECT substr(order_date,1,4), COUNT(*) FROM order_lines GROUP BY 1"))
        self._close(self._rows(_plan("share", "order_lines", filters=[{"column": "order_lines.status", "value": "paid"}])),
                    self._sql("SELECT 100.0*SUM(status='paid')/COUNT(*) FROM order_lines"))

    def _refused(self, plan: dict[str, Any], message: str, user: str = "ann") -> None:
        """An operation that is refused names its reason inside CAT-REFUSE-OPERATION."""
        result = self._calculate(plan, user)
        if result.answer.message_id == cg.OPERATION:
            self.assertIn(get_message(message), result.answer.message)
        else:
            self.assertEqual(result.answer.message_id, message, result.answer.message)
        self.assertEqual(result.rows, ())

    def test_a_second_spelling_is_counted_as_stored_and_both_numbers_are_named(self) -> None:
        with sqlite3.connect(self.world.db) as conn:
            conn.execute("UPDATE order_lines SET status='Paid ' WHERE id=1")
        self.world.build()
        result = self._calculate(_plan("different", "order_lines.status"))
        self.assertIsNone(result.answer.message_id, result.answer.message)
        self.assertEqual(int(result.rows[0][1]), 3)
        self.assertIn("3 different values (2 if differences in capitals and blanks are ignored)",
                      " ".join(result.answer.note_texts))

    def test_refusals_carry_the_true_reason(self) -> None:
        for plan, message in (
                (_plan("sum", "order_lines.unit_price"), "CAT-REFUSE-NEVER-SUM"),
                (_plan("rows", "order_lines", split=["customers.first_name"]), "CAT-REFUSE-PROTECTED"),
                (_plan("rows", "order_lines", filters=[{"column": "order_lines.status", "value": "lost"}]), "CAT-REFUSE-VALUE"),
                (_plan("rows", "nothing"), "CAT-REFUSE-UNKNOWN")):
            with self.subTest(message=message):
                self._refused(plan, message)

    def test_a_person_without_the_right_learns_nothing(self) -> None:
        for column in ("order_lines.unit_price", "nothing"):
            result = self._calculate(_plan("sum", column), "bob")
            self.assertEqual(result.answer.message_id, "CAT-REFUSE-UNKNOWN")
            self.assertEqual(result.rows, ())

    def test_the_listing_names_personal_columns_without_a_group(self) -> None:
        catalogue = self.world.engine(self.auth).catalogue_now()
        roles = {e.id: e.role for e in catalogue.entries}
        self.assertEqual(roles["customers.first_name"], gm.R_PERSONAL)
        self.assertNotIn(("customers", "first_name"), {(d.table, d.column) for d in catalogue.model.dimensions})
        listed = [e["id"] for e in cg.listing(catalogue, lambda table, column: True)]
        self.assertIn("customers.region", listed)
        self.assertNotIn("customers.first_name", listed)

    def test_no_value_of_a_personal_column_is_stored_anywhere_in_the_knowledge_folder(self) -> None:
        stored = b"".join(p.read_bytes() for p in Path(self.world.store.root).rglob("*") if p.is_file())
        self.assertIn(b"West", stored)  # a group's values are kept for the word search
        for name in (b"Ann", b"Ben"):
            self.assertIsNone(re.search(rb"\b" + name + rb"\b", stored), name)


if __name__ == "__main__":
    unittest.main()
