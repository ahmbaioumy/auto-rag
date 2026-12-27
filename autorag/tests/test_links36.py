"""links36: links that exist in the data must be usable; wrong ones stay out."""

from __future__ import annotations

import sqlite3
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

from autorag import app_main
from autorag.engine import answer_model as am
from autorag.engine import join_evidence as je
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816

_WORDS = "Alder Birch Cedar Damson Elder Fir Gorse Hazel Ivy Juniper Larch Maple".split()


def _plural(path: Path, stray: bool = False) -> Path:
    """Nothing declared but the keys: jobs.machine_id names the table machines."""
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE machines (machine_id INTEGER PRIMARY KEY, machine_kind TEXT NOT NULL)")
        conn.execute("CREATE TABLE jobs (job_id INTEGER PRIMARY KEY, machine_id INTEGER NOT NULL, minutes INTEGER)")
        conn.executemany("INSERT INTO machines VALUES (?,?)", [(i, _WORDS[i % 12]) for i in range(1, 41)])
        conn.executemany("INSERT INTO jobs VALUES (?,?,?)", [(i, 1 + (i * i + 3 * i) % 40, i % 90) for i in range(1, 301)])
        if stray:
            conn.execute("INSERT INTO jobs VALUES (900, 4000, 5)")
    return path


def _stray(path: Path) -> Path:
    return _plural(path, stray=True)


def _short_name(path: Path) -> Path:
    """work.tech_id is the key of technicians; other running numbers happen to cover the same values."""
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE technicians (tech_id INTEGER PRIMARY KEY, grade TEXT NOT NULL)")
        conn.execute("CREATE TABLE shelves (shelf_id INTEGER PRIMARY KEY, aisle TEXT NOT NULL)")
        conn.execute("CREATE TABLE crates (crate_id INTEGER PRIMARY KEY, colour TEXT NOT NULL)")
        conn.execute("CREATE TABLE work (work_id INTEGER PRIMARY KEY, tech_id INTEGER NOT NULL)")
        for table in ("technicians", "shelves", "crates"):
            conn.executemany(f"INSERT INTO {table} VALUES (?,?)", [(i, _WORDS[i % 4]) for i in range(1, 41)])
        conn.executemany("INSERT INTO work VALUES (?,?)", [(i, 1 + (i * i + 3 * i) % 40) for i in range(1, 301)])
    return path


def _lookup(path: Path) -> Path:
    """A declared key to a code table of three rows: its values are too few to be shown."""
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE shifts (shift_cd TEXT PRIMARY KEY, start_hr INTEGER NOT NULL)")
        conn.execute("CREATE TABLE work (work_id INTEGER PRIMARY KEY, shift_cd TEXT NOT NULL REFERENCES shifts(shift_cd))")
        conn.executemany("INSERT INTO shifts VALUES (?,?)", [("A", 6), ("B", 14), ("C", 22)])
        conn.executemany("INSERT INTO work VALUES (?,?)", [(i, "ABC"[i % 3]) for i in range(1, 121)])
    return path


class _Base(unittest.TestCase):
    database = staticmethod(_plural)

    def setUp(self) -> None:
        with mock.patch.object(trm, "_db", self.database):
            self.world = trm._World(self)  # noqa: SLF001
        self.world.hidden = ()
        self.auth = tr._auth(self)  # noqa: SLF001
        self.auth.grant_resource("analyst", [trm.SRC])
        self.world.build()
        self.admin = app_main.AdminKnowledge(self.world.store, trm.SRC, self.world.svc)

    def states(self) -> dict[tuple[str, str, str], am.LinkState]:
        return {(s.child.split(".")[-1], s.child_column, s.parent.split(".")[-1]): s for s in self.world.model().link_states}

    def links(self) -> dict[tuple[str, str], object]:
        return {(k.child_table.split(".")[-1], k.parent_table.split(".")[-1]): k for k in self.world.model().model.links}


class PluralTableNames(_Base):
    def test_the_singular_of_the_table_name_is_recognised(self) -> None:
        self.assertIn(je.table_name_score("machine_id", "machines"), je._TABLE_NAMED)  # noqa: SLF001
        self.assertIsNone(je.table_name_score("machin_tool", "machines"))
        link = self.links()[("jobs", "machines")]
        self.assertTrue(link.accepted and (not link.found or link.proven), link)


class StrayValueStaysOut(_Base):
    database = staticmethod(_stray)

    def test_one_value_without_partner_needs_a_yes(self) -> None:
        link = self.links().get(("jobs", "machines"))
        self.assertFalse(link is not None and link.accepted and (not link.found or link.proven), link)


class NumberCoincidenceIsNoRival(_Base):
    database = staticmethod(_short_name)

    def test_the_named_link_is_in_the_one_common_yes_and_no_other(self) -> None:
        states = self.states()
        self.assertTrue(states[("work", "tech_id", "technicians")].clear, states)
        for other in ("shelves", "crates"):
            state = states.get(("work", "tech_id", other))
            self.assertFalse(state is not None and (state.clear or state.proven), state)
            self.assertFalse(("work", other) in self.links() and self.links()[("work", other)].accepted)
        self.assertFalse(self.links()[("work", "technicians")].accepted)  # not before the Yes


class DeclaredKeyOfASmallCodeTable(_Base):
    database = staticmethod(_lookup)

    def test_one_common_yes_confirms_it_and_the_codes_stay_hidden(self) -> None:
        self.assertFalse(self.links()[("work", "shifts")].accepted)
        chosen = am.recommended_links(self.world.model().link_states)
        self.assertEqual(len(chosen), 1, self.world.model().link_states)
        am.accept_recommended(self.world.store, self.world.model, by="ada")
        link = self.links()[("work", "shifts")]
        self.assertTrue(link.accepted and link.private, link)  # joins only: never listed, asked or shown
        answer = self.world.engine(self.auth).answer("What is the number of works per shift cd of shifts?", "ann")
        if answer.message_id is None:  # whatever is answered counts no row twice
            with sqlite3.connect(self.world.db) as conn:
                own = [Decimal(n) for (n,) in conn.execute("SELECT COUNT(*) FROM work GROUP BY shift_cd")]
            got = [Decimal(line.split()[-1].replace(",", "")) for line in answer.text.splitlines()
                   if line.split() and line.split()[-1].replace(",", "").isdigit()]
            self.assertEqual(sorted(got), sorted(own), answer.text)


if __name__ == "__main__":
    unittest.main()
