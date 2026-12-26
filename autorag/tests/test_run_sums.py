"""L2f item 1: no ready sum without a Yes where one is doubtful; a total so far is never added up; a value of one thing that
other tables point to is averaged, not added. Invented databases of a tool hire shop."""

from __future__ import annotations

import dataclasses
import sqlite3
import unittest
from pathlib import Path
from unittest import mock

from autorag.engine import generated_measures as gm
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = tr.tearDownModule  # noqa: N816

_STATIONS = ["Nord", "Sud", "Ost", "West", "Mitte", "Hafen", "Berg", "Tal"]


def _day(i: int) -> str:
    return f"2025-{i // 28 + 1:02d}-{i % 28 + 1:02d}"


def _db(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE counter_log (id INTEGER PRIMARY KEY, station TEXT NOT NULL, day DATE NOT NULL, "
                     "trip_count INTEGER NOT NULL)")
        conn.executemany("INSERT INTO counter_log VALUES (?, ?, ?, ?)",
                         [(d * 8 + s + 1, _STATIONS[s], _day(d), (d + 1) * (s + 3) + d % 2) for d in range(20) for s in range(8)])
        conn.execute("CREATE TABLE branch_sales (id INTEGER PRIMARY KEY, branch TEXT NOT NULL, day DATE NOT NULL, "
                     "sales_amount REAL NOT NULL)")
        conn.executemany("INSERT INTO branch_sales VALUES (?, ?, ?, ?)",
                         [(d * 8 + s + 1, _STATIONS[s], _day(d), 100.5 + d * 3 if s < 2 else 100.5 + (d * 37 + s * 11) % 50)
                          for d in range(20) for s in range(8)])
        conn.execute("CREATE TABLE tool (id INTEGER PRIMARY KEY, tool_name TEXT NOT NULL, standard_cost REAL NOT NULL, "
                     "size_amount REAL NOT NULL)")
        conn.executemany("INSERT INTO tool VALUES (?, ?, ?, ?)",
                         [(i, f"Drill {i}", 10.5 + (i * 7) % 13, 1.5 + (i * 5) % 9) for i in range(1, 41)])
        conn.execute("CREATE TABLE hire (id INTEGER PRIMARY KEY, hired_on DATE NOT NULL, total_amount REAL NOT NULL)")
        conn.executemany("INSERT INTO hire VALUES (?, ?, ?)",
                         [(i, _day(i % 90), 20.5 + (i * 31) % 17) for i in range(1, 121)])
        conn.execute("CREATE TABLE hire_line (id INTEGER PRIMARY KEY, hire_id INTEGER NOT NULL REFERENCES hire(id), "
                     "tool_id INTEGER NOT NULL REFERENCES tool(id), quantity INTEGER NOT NULL)")
        conn.executemany("INSERT INTO hire_line VALUES (?, ?, ?, ?)",
                         [(i, i % 120 + 1, i % 40 + 1, 1 + (i * 7) % 5) for i in range(1, 241)])
    return path


class SumsTest(unittest.TestCase):
    def setUp(self) -> None:
        world = trm._World(self)  # noqa: SLF001
        world.db = _db(world.root / "hire.sqlite")
        world.svc = trm._service(world.db)  # noqa: SLF001
        world.cfg = world.svc.load()
        world.hidden = ()
        world.build()
        self.world = world

    def _ready(self, subject: str) -> set[str]:
        entry = next(e for e in self.world.model().entries if e.id.split(".", 1)[-1] == subject.split(".", 1)[-1]
                     and e.id.endswith(subject))
        return {op for op, ready in entry.operations if ready}

    def _proposal(self, subject: str) -> gm.Proposal:
        return next(p for p in gm.list_proposals(self.world.model()) if p.subject.endswith(subject))

    def _yes(self) -> None:
        gm.confirm_all_clear(self.world.store, self.world.model(), by="admin")

    def test_a_total_so_far_is_never_added_up(self) -> None:
        self.assertNotIn("sum", self._ready("counter_log.trip_count"))
        found = self._proposal("counter_log.trip_count")
        self.assertEqual(found.proposal, gm.LAST)
        self.assertNotIn(gm.SUM, found.allowed)
        self.assertIn("total so far", found.reason)
        self._yes()
        self.assertNotIn("sum", self._ready("counter_log.trip_count"))

    def test_sales_that_rise_for_a_few_branches_stay_an_amount(self) -> None:
        self.assertEqual(self._proposal("branch_sales.sales_amount").proposal, gm.SUM)
        self._yes()
        self.assertIn("sum", self._ready("branch_sales.sales_amount"))

    def test_a_value_of_one_thing_is_not_added_but_an_events_amount_is(self) -> None:
        self._yes()
        for subject in ("tool.standard_cost", "tool.size_amount"):
            self.assertNotIn("sum", self._ready(subject), subject)
            self.assertLessEqual({"average", "smallest", "largest"}, self._ready(subject), subject)
            self.assertEqual(self._proposal(subject).certainty, gm.CLEAR, subject)
            self.assertIn(gm.SUM, self._proposal(subject).allowed, subject)
        self.assertIn("sum", self._ready("hire.total_amount"))
        self.assertIn("sum", self._ready("hire_line.quantity"))

    def test_a_rule_added_later_cannot_give_a_doubtful_entry_a_ready_sum(self) -> None:
        real = gm._column_operations  # noqa: SLF001

        def eager(*args, **kwargs):
            operations, automatic = real(*args, **kwargs)
            return tuple((op, ready or op == "sum") for op, ready in operations), (*automatic, "sum")

        with mock.patch.object(gm, "_column_operations", eager):
            fresh = self.world.model()
        entry = next(e for e in fresh.entries if e.id.endswith("branch_sales.sales_amount"))
        self.assertEqual(entry.state, "doubtful")
        self.assertNotIn(("sum", True), entry.operations)
        self.assertNotIn("sum", entry.automatic)


if __name__ == "__main__":
    unittest.main()
