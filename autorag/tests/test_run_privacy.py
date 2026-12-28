"""privacy36: the rule that protects people leaves harmless columns open, and only those.

A short list of things (statuses, shifts, plans) that other rows point at is read although it has fewer rows than the value
check asks for; a table whose name only CONTAINS a word for persons ("contact_reasons") is judged by what it holds. Names,
mail, pay, staff lists and everything beside a person stay closed. Real scans of invented databases."""

from __future__ import annotations

import contextlib
import sqlite3
import tempfile
import unittest
from pathlib import Path
from typing import Any

from autorag.engine import answer_model as am
from autorag.engine import discovery
from autorag.engine import generated_measures as gm
from autorag.engine.config import ConfigService
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816

_PEOPLE = ["Amina Haddad", "Omar Nasser", "Lina Karim", "Yusuf Saleh", "Maya Mansour", "Rami Farah", "Noura Khalil"]


def _open(test: unittest.TestCase, sql: str, rows: dict[str, list[tuple[Any, ...]]]) -> set[str]:
    """The "table.column" a question may use after a real scan."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "privacy.sqlite"
        with contextlib.closing(sqlite3.connect(path)) as conn, conn:
            conn.executescript(sql)
            for table, held in rows.items():
                conn.executemany(f"INSERT INTO {table} VALUES ({', '.join('?' * len(held[0]))})", held)
        svc = ConfigService()

        def connect(allowed: Any) -> ReadOnlySqlConnector:
            found = ReadOnlySqlConnector.for_sqlite(path, allowed_tables=list(allowed), config_service=svc)
            test.assertTrue(found.test_connection().ok)
            return found

        snap = discovery.scan(connect([]), data_connector_factory=connect, config_service=svc, config=svc.load(),
                              write_output=False)
        settings = gm.Settings.read(svc)
        return {f"{t.name}.{c.name}" for t in snap.tables for c in t.columns if not c.sensitive
                and not gm.is_personal(c.name, settings, t.name, c.about_a_person, c.cleared)}


def _events(column: str, target: str, values: list[Any]) -> tuple[str, dict[str, list[tuple[Any, ...]]]]:
    """200 rows that point at the list."""
    kind = "TEXT" if isinstance(values[0], str) else "INTEGER"
    return (f"CREATE TABLE event (id INTEGER PRIMARY KEY, {column} {kind} REFERENCES {target}, minutes INTEGER);",
            {"event": [(i, values[i % len(values)], i % 90) for i in range(200)]})


class ShortListTest(unittest.TestCase):
    def _list(self, table: str, columns: str, held: list[tuple[Any, ...]], *, pointed: bool = True) -> set[str]:
        key = columns.split()[0]
        extra, rows = _events(f"{table}_key", table, [r[0] for r in held]) if pointed else ("", {})
        return _open(self, f"CREATE TABLE {table} ({columns});" + extra, {table: held, **rows})

    def test_a_short_list_of_things_is_read(self) -> None:
        found = self._list("status_codes", "code TEXT PRIMARY KEY, meaning TEXT",
                           [("C", "Closed"), ("O", "Open"), ("P", "In progress")])
        self.assertIn("status_codes.code", found)
        found = self._list("packages", "package_id INTEGER PRIMARY KEY, name TEXT, monthly_price REAL",
                           [(1, "Starter", 45.0), (2, "Everyday", 79.0), (3, "Traveller", 129.0), (4, "Legacy Mini", 29.0)])
        self.assertIn("packages.monthly_price", found)

    def test_single_words_that_could_be_first_names_wait_for_the_yes(self) -> None:
        found = self._list("crew", "id INTEGER PRIMARY KEY, name TEXT, desk INTEGER",
                           [(1, "Omar", 4), (2, "Lina", 5), (3, "Yusuf", 6)])
        self.assertNotIn("crew.name", found)
        self.assertIn("crew.desk", found)

    def test_a_short_list_that_says_something_of_persons_stays_closed(self) -> None:
        three = [(1, "Amina Haddad"), (2, "Omar Nasser"), (3, "Lina Karim")]
        self.assertNotIn("agents.name", self._list("agents", "id INTEGER PRIMARY KEY, name TEXT", three))
        self.assertNotIn("crew.name", self._list("crew", "id INTEGER PRIMARY KEY, name TEXT", three))  # full names
        self.assertNotIn("desk.holder", self._list("desk", "id INTEGER PRIMARY KEY, holder TEXT", three))
        mails = [(1, "a@x.invalid"), (2, "b@x.invalid"), (3, "c@x.invalid")]
        self.assertNotIn("inbox.label", self._list("inbox", "id INTEGER PRIMARY KEY, label TEXT", mails))
        pay = self._list("grades", "id INTEGER PRIMARY KEY, salary INTEGER", [(1, 10), (2, 20), (3, 30)])
        self.assertNotIn("grades.salary", pay)

    def test_a_short_table_nothing_points_at_stays_closed(self) -> None:
        found = self._list("scratch", "id INTEGER PRIMARY KEY, text_value TEXT", [(1, "one"), (2, "two")], pointed=False)
        self.assertNotIn("scratch.text_value", found)

    def test_a_row_of_one_person_each_stays_closed(self) -> None:
        sql = ("CREATE TABLE person (id INTEGER PRIMARY KEY, first_name TEXT, last_name TEXT);"
               "CREATE TABLE badge (id INTEGER PRIMARY KEY, person_id INTEGER UNIQUE REFERENCES person, colour TEXT);")
        people = [(i, *_PEOPLE[i % 7].split()) for i in range(3)]
        found = _open(self, sql, {"person": people, "badge": [(i, i, ("red", "blue")[i % 2]) for i in range(3)]})
        self.assertNotIn("badge.colour", found)


class NamedAfterPersonsTest(unittest.TestCase):
    """The table's name holds "contact" or "staff": what it holds decides."""

    def test_a_list_of_reasons_is_no_list_of_persons(self) -> None:
        reasons = [(1, "Invoice question", "Billing"), (2, "Payment issue", "Billing"), (3, "Service outage", "Technical"),
                   (4, "Device setup", "Technical"), (5, "New plan", "Sales"), (6, "Add-on request", "Sales"),
                   (7, "Cancellation", "Retention"), (8, "Account update", "General")]
        extra, rows = _events("reason_id", "contact_reasons", list(range(1, 9)))
        found = _open(self, "CREATE TABLE contact_reasons (reason_id INTEGER PRIMARY KEY, name TEXT, category TEXT);" + extra,
                      {"contact_reasons": reasons, **rows})
        self.assertLessEqual({"contact_reasons.name", "contact_reasons.category"}, found)

    def test_a_table_that_holds_persons_stays_one(self) -> None:
        names = [f"{a.split()[0]} {b.split()[1]}" for a in _PEOPLE for b in _PEOPLE]
        for table, columns, row in (
                ("staff_data", "id INTEGER PRIMARY KEY, name TEXT", lambda i: (i, names[i])),
                ("contact_master", "id INTEGER PRIMARY KEY, label TEXT, born DATE",
                 lambda i: (i, f"row {i}", f"19{50 + i % 40}-01-02")),
                ("sales_staff", "id INTEGER PRIMARY KEY, name TEXT", lambda i: (i, f"entry {i}"))):
            with self.subTest(table=table):
                found = _open(self, f"CREATE TABLE {table} ({columns});", {table: [row(i) for i in range(40)]})
                self.assertNotIn(f"{table}.{columns.split(', ')[1].split()[0]}", found)


class NameOfAThingTest(unittest.TestCase):
    """A name the database declares UNIQUE ("queues.name") is a group and a filter, not only a key."""

    def test_calls_are_split_and_filtered_by_queue(self) -> None:
        world = trm._World(self)  # noqa: SLF001
        world.db = world.root / "centre.sqlite"
        with contextlib.closing(sqlite3.connect(world.db)) as conn, conn:
            conn.executescript("""
            CREATE TABLE queues (queue_id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
            CREATE TABLE agents (agent_id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
            CREATE TABLE customers (customer_id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL);
            CREATE TABLE calls (call_id INTEGER PRIMARY KEY, queue_id INTEGER NOT NULL REFERENCES queues,
                agent_id INTEGER NOT NULL REFERENCES agents, occurred_on DATE NOT NULL);
            """)
            conn.executemany("INSERT INTO queues VALUES (?, ?)", list(enumerate(("Billing", "Sales", "Retention", "Technical", "Chat"), 1)))
            conn.executemany("INSERT INTO agents VALUES (?, ?)", list(enumerate(_PEOPLE, 1)))
            conn.executemany("INSERT INTO customers VALUES (?, ?, ?)",
                             [(i, f"{_PEOPLE[i % 7].split()[0]} {_PEOPLE[i // 7 % 7].split()[1]}", f"p{i}@x.invalid")
                              for i in range(1, 49)])
            conn.executemany("INSERT INTO calls VALUES (?, ?, ?, ?)",
                             [(i, i % 5 + 1, i % 7 + 1, f"2026-01-{i % 28 + 1:02d}") for i in range(1, 301)])
        world.svc = trm._service(world.db)  # noqa: SLF001
        world.cfg, world.hidden = world.svc.load(), ()
        auth = tr._auth(self)  # noqa: SLF001
        auth.grant_resource("analyst", [trm.SRC])
        world.build()
        am.accept_recommended(world.store, world.model, by="admin")
        engine = world.engine(auth)
        split = engine.answer("how many calls per queue", "ann")
        if split.choices:  # the card "Do you mean ...": one click
            split = engine.answer(split.choices[0].value, "ann")
        self.assertIsNone(split.message_id, split.message)
        for queue in ("Billing", "Sales", "Retention"):
            self.assertIn(f"{queue}: 60", split.text)
        self.assertIn(("customers", "name"), world.model().waiting_groups)
        columns = {(d.table, d.column) for d in world.model().model.dimensions}
        self.assertNotIn(("agents", "name"), columns)
        said = engine.answer("How many calls are there per queue name?", "ann")  # the wording of the app's own card
        if said.choices:
            said = engine.answer(said.choices[0].value, "ann")
        self.assertIsNone(said.message_id, said.message)
        self.assertIn("Billing: 60", said.text)
        held = engine.answer("how many calls per agent name", "ann")
        self.assertTrue(held.message_id, held.text)
        for name in _PEOPLE:
            self.assertNotIn(name, held.text + " ".join(c.label for c in held.choices or ()))


class OneYesTest(unittest.TestCase):
    """The waiting column of a short list has the admin's one Yes, which names it."""

    def test_the_yes_opens_the_words_of_a_short_list(self) -> None:
        world = trm._World(self)  # noqa: SLF001
        world.db = world.root / "plans.sqlite"
        with contextlib.closing(sqlite3.connect(world.db)) as conn, conn:
            conn.executescript("""
            CREATE TABLE plans (plan_id INTEGER PRIMARY KEY, name TEXT NOT NULL);
            CREATE TABLE sales (sale_id INTEGER PRIMARY KEY, plan_id INTEGER NOT NULL REFERENCES plans, sold_on DATE NOT NULL);
            """)
            conn.executemany("INSERT INTO plans VALUES (?, ?)", list(enumerate(("Starter", "Everyday", "Traveller"), 1)))
            conn.executemany("INSERT INTO sales VALUES (?, ?, ?)",
                             [(i, i % 3 + 1, f"2026-01-{i % 28 + 1:02d}") for i in range(1, 301)])
        world.svc = trm._service(world.db)  # noqa: SLF001
        world.cfg, world.hidden = world.svc.load(), ()
        world.build()
        waiting = [p for p in gm.list_proposals(world.model()) if (p.table.split(".")[-1], p.column) == ("plans", "name")]
        self.assertEqual([p.kind for p in waiting], [gm.P_PERSONAL])
        self.assertNotIn(("plans", "name"), {(d.table, d.column) for d in world.model().model.dimensions})
        gm.confirm_one(world.store, world.model(), waiting[0].subject, gm.USE, by="admin")
        self.assertIn(("plans", "name"), {(d.table, d.column) for d in world.model().model.dimensions})


if __name__ == "__main__":
    unittest.main()
