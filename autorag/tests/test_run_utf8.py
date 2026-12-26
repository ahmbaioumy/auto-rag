"""L2f item 0: one value that is no UTF-8 never stops a Build; it is counted, the column stays usable, the admin sees a line."""

from __future__ import annotations

import sqlite3
import unittest
from pathlib import Path

from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = tr.tearDownModule  # noqa: N816

_FIRST = ["Aylin", "Boris", "Cato", "Dunja", "Eren", "Frauke", "Goran", "Heike", "Ilja", "Jutta"]
_LAST = ["Abel", "Bohm", "Cordes", "Dreyer", "Ewald", "Falk", "Greif", "Hinz", "Ihle", "Jahn"]
_BAD = "CAST(X'416EE941' AS TEXT)"  # a Latin-1 letter in a column declared as text


def _db(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE customer (id INTEGER PRIMARY KEY, first_name TEXT NOT NULL, surname TEXT NOT NULL, visits INTEGER NOT NULL, "
                     "kind TEXT NOT NULL)")
        conn.executemany("INSERT INTO customer VALUES (?, ?, ?, ?, ?)",
                         [(i, _FIRST[i % 10], _LAST[(i // 10 + i) % 10], i % 7, ("shop", "home")[i % 2]) for i in range(1, 61)])
        conn.execute("CREATE TABLE ticket (id INTEGER PRIMARY KEY, raised_by TEXT NOT NULL, topic TEXT NOT NULL)")
        conn.executemany("INSERT INTO ticket VALUES (?, ?, ?)",
                         [(i, f"{_FIRST[i % 10]} {_LAST[(i // 10 + i) % 10]}", f"topic {'abc'[i % 3]}") for i in range(1, 61)])
        conn.execute(f"UPDATE customer SET surname = {_BAD} WHERE id = 3")
        conn.execute(f"UPDATE customer SET kind = {_BAD} WHERE id = 4")
        conn.execute(f"UPDATE ticket SET topic = {_BAD} WHERE id IN (5, 6)")
    return path


class UnreadableValuesTest(unittest.TestCase):
    def test_the_build_finishes_counts_them_and_keeps_the_columns(self) -> None:
        world = trm._World(self)  # noqa: SLF001
        world.db = _db(world.root / "utf.sqlite")
        world.svc = trm._service(world.db)  # noqa: SLF001
        world.cfg = world.svc.load()
        world.hidden = ()
        snapshot = world.build().snapshot
        columns = {f"{t.name}.{c.name}": c for t in snapshot.tables for c in t.columns}
        for name in ("ticket.topic", "customer.kind"):
            self.assertFalse(columns[name].sensitive or columns[name].unreadable, name)
            self.assertFalse(columns[name].person, name)
        self.assertTrue(columns["ticket.raised_by"].person)  # the copied name is still found
        lines = {(s.table, s.column): (s.count, s.message) for s in snapshot.blind_spots if s.reason_id == "values_unreadable"}
        self.assertEqual(lines[("ticket", "topic")][0], 2)
        self.assertIn("2", lines[("ticket", "topic")][1])
        self.assertIn(("customer", None), lines)  # of a protected column only the count


if __name__ == "__main__":
    unittest.main()
