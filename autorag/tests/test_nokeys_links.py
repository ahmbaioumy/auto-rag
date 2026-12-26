"""A database that declares NO keys, with keys named differently on both sides: the links must be OFFERED to the admin,
never used before a yes, never taken by the one-click choice, and answer right after the yes."""

from __future__ import annotations

import sqlite3
import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest import mock

from autorag import app_main
from autorag.engine import answer_model as am
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816

_NAMES = "Alder Birch Cedar Damson Elder Fir Gorse Hazel Ivy Juniper Larch Maple".split()
_THINGS = "anvil bucket chisel drill easel funnel grater hammer inkpad jigsaw".split()


def _database(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE clients (client_no SMALLINT NOT NULL, client_name TEXT NOT NULL)")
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
        question = "What is the number of orders per client name?"
        for child, column, parent in (("orders", "cust_ref", "clients"), ("order_lines", "article_ref", "goods"),
                                      ("order_lines", "ord_ref", "orders")):
            row = self._row(child, column, parent)
            self.assertEqual(row["state"], "waiting")
            self.assertTrue(row["can_accept"])
            self.assertFalse(row["clear"])
        self.assertNotEqual(self.world.engine(self.auth).answer(question, "ann").kind, "result")
        self.admin.recommended(by="ada")  # the one click never takes a link that only the values show
        row = self._row("orders", "cust_ref", "clients")
        self.assertEqual(row["state"], "waiting")
        self.assertEqual(self.admin.choose_link(row["reference"], am.ACCEPT, str(self.admin.links()["generation"])), "saved")
        answer = self.world.engine(self.auth).answer(question, "ann")
        self.assertNotEqual(answer.kind, "refusal", f"{answer.message_id} {answer.message} {answer.text}")
        with sqlite3.connect(self.world.db) as conn:
            own = conn.execute("SELECT c.client_name, COUNT(*) FROM orders o JOIN clients c ON c.client_no = o.cust_ref "
                               "GROUP BY 1").fetchall()
        lines = answer.text.splitlines()
        for name, value in own:
            line = [line for line in lines if name in line]
            self.assertTrue(line, f"{name} is missing: {answer.text}")
            self.assertEqual(Decimal(line[0].split()[-1].replace(",", "")), Decimal(value), f"{name}: {answer.text}")


if __name__ == "__main__":
    unittest.main()
