"""A database that declares NO keys, with keys named differently on both sides: the links must be OFFERED to the admin,
never used before a yes, never taken by the one-click choice, and answer right after the yes."""

from __future__ import annotations

import contextlib
import sqlite3
import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest import mock

from autorag import app_main
from autorag.engine import answer_model as am
from autorag.engine import join_evidence as je
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm
from autorag.ui import links_view

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816

_NAMES = "Alder Birch Cedar Damson Elder Fir Gorse Hazel Ivy Juniper Larch Maple".split()
_THINGS = "anvil bucket chisel drill easel funnel grater hammer inkpad jigsaw".split()


def _database(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE clients (client_no SMALLINT NOT NULL, client_label TEXT NOT NULL)")
        conn.execute("CREATE TABLE goods (goods_code TINYINT NOT NULL, goods_title TEXT NOT NULL)")
        conn.execute("CREATE TABLE orders (order_no INT NOT NULL, cust_ref INTEGER NOT NULL, amount DECIMAL(10,2))")
        conn.execute("CREATE TABLE order_lines (line_id BIGINT NOT NULL, ord_ref BIGINT NOT NULL, "
                     "article_ref MEDIUMINT NOT NULL, pieces INTEGER)")
        conn.executemany("INSERT INTO clients VALUES (?,?)",
                         [(101 + i, f"{_NAMES[i % 12]} {('works', 'store')[i // 12]}") for i in range(20)])
        conn.executemany("INSERT INTO goods VALUES (?,?)", [(11 + i, _THINGS[i]) for i in range(10)])
        conn.executemany("INSERT INTO orders VALUES (?,?,?)",
                         [(5001 + i, 101 + (i * i + 3 * i) % 20, 20 + (i * 37) % 400 + 0.5) for i in range(60)])
        conn.executemany("INSERT INTO order_lines VALUES (?,?,?,?)",
                         [(90001 + i, 5001 + (i * 7) % 60, 11 + (i * i) % 10, 1 + i % 9) for i in range(110)])
    return path


class NoDeclaredKeys(unittest.TestCase):
    def setUp(self) -> None:
        with mock.patch.object(trm, "_db", _database):
            self.world = trm._World(self)  # noqa: SLF001
        self.world.hidden = ()
        self.auth = tr._auth(self)  # noqa: SLF001
        self.auth.grant_resource("analyst", [trm.SRC])
        self.world.build()
        self.admin = app_main.AdminKnowledge(self.world.store, trm.SRC, self.world.svc)

    def _row(self, child: str, column: str, parent: str) -> dict[str, Any]:
        rows = self.admin.links()["links"]
        found = [r for r in rows if r["child"].split(".")[-1] == child and r["child_column"] == column
                 and r["parent"].split(".")[-1] == parent]
        self.assertEqual(len(found), 1, f"{child}.{column} -> {parent} is not offered: {rows}")
        return found[0]

    def test_links_are_offered_wait_and_answer_right_after_yes(self) -> None:
        question = "What is the number of orders per client label?"
        for child, column, parent in (("orders", "cust_ref", "clients"), ("order_lines", "article_ref", "goods"),
                                      ("order_lines", "ord_ref", "orders")):
            row = self._row(child, column, parent)
            self.assertEqual(row["state"], "waiting")
            self.assertTrue(row["can_accept"])
            self.assertFalse(row["clear"])
        self.assertNotEqual(self.world.engine(self.auth).answer(question, "ann").kind, "result")
        app_main.confirm_source_review(self.world.svc, store=self.world.store, source_id=trm.SRC)  # the page's Confirm button
        self.admin.recommended(by="ada")  # the one click never takes a link that only the values show
        row = self._row("orders", "cust_ref", "clients")
        self.assertEqual(row["state"], "waiting")
        # the name in a table of persons waits for its own Yes (run-catalog personal rule), as on the Confirm data page.
        # TABLE7 / table judgement rule: a label column of such a table is personal ITSELF (its card), no "*names" card for it.
        self.assertEqual(self.world.engine(self.auth).answer(question, "ann").kind, "refusal")  # no name before that Yes
        name = next(e["proposal"] for _, entries in self.admin.columns("ada")["tables"] for e in entries
                    if e["proposal"].column == "client_label")
        self.assertEqual(self.admin.choose(name.subject, "use", by="ada", name=name.name, words=(), time_column=""), "saved")
        row = self._row("orders", "cust_ref", "clients")
        self.assertEqual(self.admin.choose_link(row["reference"], am.ACCEPT, str(self.admin.links()["generation"])), "saved")
        answer = self.world.engine(self.auth).answer(question, "ann")
        self.assertNotEqual(answer.kind, "refusal", f"{answer.message_id} {answer.message} {answer.text}")
        with sqlite3.connect(self.world.db) as conn:
            own = conn.execute("SELECT c.client_label, COUNT(*) FROM orders o JOIN clients c ON c.client_no = o.cust_ref "
                               "GROUP BY 1").fetchall()
        lines = answer.text.splitlines()
        for name, value in own:
            line = [line for line in lines if name in line]
            self.assertTrue(line, f"{name} is missing: {answer.text}")
            self.assertEqual(Decimal(line[0].split()[-1].replace(",", "")), Decimal(value), f"{name}: {answer.text}")


def _same_names(path: Path) -> Path:
    """No declared keys, the same key name on both sides: the search takes such a link by itself."""
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE Genre (GenreId INTEGER NOT NULL, Name TEXT NOT NULL)")
        conn.execute("CREATE TABLE Track (TrackId INTEGER NOT NULL, Name TEXT NOT NULL, GenreId INTEGER NOT NULL)")
        conn.executemany("INSERT INTO Genre VALUES (?,?)", [(1 + i, f"{_NAMES[i % 12]} {_THINGS[i // 12]}") for i in range(24)])
        conn.executemany("INSERT INTO Track VALUES (?,?,?)", [(1 + i, f"song {i}", 1 + (i * i + i) % 24) for i in range(300)])
    return path


def _sparse_names(path: Path) -> Path:
    """The same, with key numbers no other column holds: the only case the search still uses by itself (links38)."""
    _same_names(path)
    with contextlib.closing(sqlite3.connect(path)) as conn:
        conn.executescript("UPDATE Genre SET GenreId = GenreId * 997; UPDATE Track SET GenreId = GenreId * 997;")
    return path


def _repeated_parent(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE Genre (GenreId INTEGER NOT NULL, Name TEXT NOT NULL)")
        conn.execute("CREATE TABLE Track (TrackId INTEGER NOT NULL, GenreId INTEGER NOT NULL)")
        conn.executemany("INSERT INTO Genre VALUES (?,?)", [(i % 4, _NAMES[i % 12]) for i in range(24)])
        conn.executemany("INSERT INTO Track VALUES (?,?)", [(i, i % 4) for i in range(120)])
    return path


class FoundLinkGetsItsYes(unittest.TestCase):
    """A link the search found by itself: one the data proves (every row has its partner, a key that never repeats, the same
    names, one target) needs no Yes (count31); the admin can still say No, and then no figure goes over it."""

    def test_a_proven_link_answers_at_once_and_a_no_takes_it_back(self) -> None:
        with mock.patch.object(trm, "_db", _sparse_names):
            world = trm._World(self)  # noqa: SLF001
        world.hidden = ()
        auth = tr._auth(self)  # noqa: SLF001
        auth.grant_resource("analyst", [trm.SRC])
        world.build()
        admin = app_main.AdminKnowledge(world.store, trm.SRC, world.svc)
        question = "What is the number of tracks per genre name?"
        data = admin.links()
        row = next(r for r in data["links"] if r["child_column"] == "GenreId" and r["parent_column"] == "GenreId")
        self.assertEqual((row["state"], row["why"]), ("unconfirmed", "found"), row)
        answer = world.engine(auth).answer(question, "ann")
        self.assertNotEqual(answer.kind, "refusal", f"{answer.message_id} {answer.message}")
        with sqlite3.connect(world.db) as conn:
            own = conn.execute("SELECT g.Name, COUNT(*) FROM Track t JOIN Genre g ON g.GenreId = t.GenreId GROUP BY 1").fetchall()
        lines = answer.text.splitlines()
        for name, value in own:
            line = next(line for line in lines if name in line)
            self.assertEqual(Decimal(line.split()[-1].replace(",", "")), Decimal(value), f"{name}: {answer.text}")
        html = links_view.links_section(data, lambda key, **values: key, "", 9)
        item = html.split(f'data-reference="{row["reference"]}"', 1)[1].split("</li>", 1)[0]
        self.assertIn('value="reject"', item)
        self.assertEqual(admin.choose_link(row["reference"], am.REJECT, str(data["generation"])), "saved")
        after = world.engine(auth).answer(question, "ann")
        self.assertIsNotNone(after.message_id, after.text)

    def test_repeated_parent_link_never_appears_in_probably_right(self) -> None:
        with mock.patch.object(trm, "_db", _repeated_parent):
            world = trm._World(self)  # noqa: SLF001
        world.hidden = ()
        world.build()
        admin = app_main.AdminKnowledge(world.store, trm.SRC, world.svc)
        data = admin.links()
        repeated = next(row for row in data["links"] if row["child_column"] == "GenreId"
                        and row["parent_column"] == "GenreId")
        self.assertFalse(repeated["clear"])
        from autorag.ui.server import _text

        html = links_view.links_section(data, lambda key, **values: _text(world.svc, key, **values), "", 9)
        probable = html.split("Probably right", 1)[1].split("Please decide", 1)[0] if "Probably right" in html else ""
        self.assertNotIn(repeated["reference"], probable)


_KINDS = ("plain loaf", "rye loaf", "seed loaf", "sour loaf", "milk loaf")


def _bakery(path: Path) -> Path:
    """Invented, nothing declared: 2000 sales and a parent of only 5 rows."""
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE loaf_kind (loaf_kind_id INTEGER, kind_label TEXT)")
        conn.execute("CREATE TABLE crumb_sale (crumb_sale_id INTEGER, crumb_sale_date DATE, loaf_kind_id INTEGER, "
                     "oven_branch_id INTEGER, loaves INTEGER, sale_amount DECIMAL(10,2), paid_date DATE, rating INTEGER, "
                     "batch_code TEXT, served_by TEXT)")
        conn.executemany("INSERT INTO loaf_kind VALUES (?,?)", list(enumerate(_KINDS, 1)))
        conn.executemany("INSERT INTO crumb_sale VALUES (?,?,?,?,?,?,?,?,?,?)", [
            (i, f"{2024 + i % 2}-{1 + i % 12:02d}-{1 + i % 27:02d}", 1 + (i * i + i // 3) % 5, 1 + i % 7, 1 + i % 9,
             5 + (i * 37) % 90 + 0.25, f"{2024 + i % 2}-{1 + i % 12:02d}-28", 1 + i % 5, f"B{i % 40}", _NAMES[i % 12])
            for i in range(1, 2001)])
    return path


class SmallParentNothingDeclared(unittest.TestCase):
    QUESTION = "What is total sale amount by kind label in 2025?"
    OWN = ("SELECT k.kind_label, SUM(s.sale_amount) FROM crumb_sale s JOIN loaf_kind k ON k.loaf_kind_id = s.loaf_kind_id "
           "WHERE s.crumb_sale_date LIKE '2025%' GROUP BY 1")

    def _ready(self, doubled_first: bool = False) -> None:
        def database(path: Path) -> Path:
            _bakery(path)
            if doubled_first:
                _double(path)
            return path

        with mock.patch.object(trm, "_db", database):
            self.world = trm._World(self)  # noqa: SLF001
        self.world.hidden = ()
        self.auth = tr._auth(self)  # noqa: SLF001
        self.auth.grant_resource("analyst", [trm.SRC])
        self.world.build()
        self.admin = app_main.AdminKnowledge(self.world.store, trm.SRC, self.world.svc)
        self.admin.recommended(by="ada")  # the admin's order: figures first, then the links

    def _link(self) -> dict[str, Any]:
        return next(r for r in self.admin.links()["links"]
                    if r["child_column"] == "loaf_kind_id" and r["parent_column"] == "loaf_kind_id")

    def _ask(self) -> Any:
        return self.world.engine(self.auth).answer(self.QUESTION, "ann")

    def _yes(self) -> None:
        row = self._link()
        self.assertTrue(row["can_accept"], row)
        self.assertEqual(self.admin.choose_link(row["reference"], am.ACCEPT, str(self.admin.links()["generation"])), "saved")

    def _assert_own_numbers(self, answer: Any) -> None:
        with sqlite3.connect(self.world.db) as conn:
            own = conn.execute(self.OWN).fetchall()
        lines = answer.text.splitlines()
        for name, value in own:
            at = next((i for i, line in enumerate(lines) if name in line), None)
            self.assertIsNotNone(at, f"{name} is missing: {answer.message_id} {answer.text}")
            shown = lines[at].split()[-1].replace(",", "")
            self.assertEqual(Decimal(shown), Decimal(str(value)).quantize(Decimal("0.01")), f"{name}: {answer.text}")

    def test_offered_with_yes_refused_before_right_after(self) -> None:
        self._ready()
        row = self._link()
        self.assertNotEqual(row["why"], "parent_not_unique", row)
        self.assertEqual(row["state"], "waiting", row)
        self.assertIsNotNone(self._ask().message_id)
        self._yes()
        self._assert_own_numbers(self._ask())

    def test_a_doubled_parent_row_gets_no_yes(self) -> None:
        self._ready(doubled_first=True)
        row = self._link()
        self.assertEqual((row["why"], row["can_accept"]), ("parent_not_unique", False), row)
        self.assertIsNotNone(self._ask().message_id)

    def test_parent_doubled_later_stops_the_link_with_the_true_reason(self) -> None:
        self._ready()
        self._yes()
        _double(Path(self.world.db))
        answer = self._ask()
        self.assertIsNotNone(answer.message_id, answer.text)
        self.assertIn("repeat", f"{answer.message} {answer.text}".lower(), answer.message_id)
        self.world.build()  # the update
        row = self._link()
        self.assertEqual((row["why"], row["can_accept"]), ("parent_not_unique", False), row)
        self.assertIsNotNone(self._ask().message_id)

    def test_not_measured_in_time_says_so_and_is_not_called_repeating(self) -> None:
        with mock.patch.object(je._Joiner, "measure", side_effect=je._PairOverTime):  # noqa: SLF001
            self._ready()
        row = self._link()
        self.assertEqual((row["why"], row["can_accept"]), ("not_checked", True), row)


def _double(path: Path) -> None:
    with sqlite3.connect(path) as conn:
        conn.execute("INSERT INTO loaf_kind VALUES (3, 'seed loaf again')")


if __name__ == "__main__":
    unittest.main()
