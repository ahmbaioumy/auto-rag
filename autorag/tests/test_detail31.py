"""Buttons that mislead (DETAIL31): detail rows beside the thing itself, another money column in the place of the figure
asked, a list where one average is asked. Four invented databases; every released number is checked against SQL written here."""
from __future__ import annotations

import random
import re
import sqlite3
import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest import mock

from autorag import app_main
from autorag.engine import generated_measures as gm
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm
from autorag.tests import test_stop11 as s11
from autorag.ui import understood_pages as up

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = tr.tearDownModule  # noqa: N816

# header table, detail table, item table, group table, the header's other money column
_WORLDS = {
    "shop": ("orders", "order_details", "products", "categories", "freight"),
    "garage": ("jobs", "job_lines", "parts", "families", "disposal_fee"),
    "cafe": ("bills", "bill_items", "dishes", "menus", "tip"),
    "wholesale": ("invoices", "invoice_lines", "goods", "ranges", "postage"),
}
_GROUPS = ("Alpha", "Beta", "Gamma")
_NEAR = ("AlpA", "AlpH")  # the item names one slip from the group name "Alpha"


def _one(table: str) -> str:
    return {"categories": "category", "families": "family", "dishes": "dish", "goods": "good"}.get(table, table[:-1])


def _make(path: Path, spec: tuple[str, ...], seed: int) -> Path:
    head, lines, item, group, fee = spec
    rnd = random.Random(seed)
    with sqlite3.connect(path) as db:
        db.executescript(f"""
            CREATE TABLE {group} ({_one(group)}_id INTEGER PRIMARY KEY, {_one(group)}_name TEXT);
            CREATE TABLE {item} ({_one(item)}_id INTEGER PRIMARY KEY, {_one(item)}_name TEXT,
                {_one(group)}_id INTEGER REFERENCES {group}, unit_price DECIMAL(10,2), units_in_stock INTEGER);
            CREATE TABLE {head} ({_one(head)}_id INTEGER PRIMARY KEY, {_one(head)}_date DATE, {fee} DECIMAL(10,2));
            CREATE TABLE {lines} (line_id INTEGER PRIMARY KEY, {_one(head)}_id INTEGER REFERENCES {head},
                {_one(item)}_id INTEGER REFERENCES {item}, unit_price DECIMAL(10,2), quantity INTEGER,
                sales_amount DECIMAL(10,2));
        """)
        db.executemany(f"INSERT INTO {group} VALUES (?,?)", list(enumerate(_GROUPS, 1)))
        db.executemany(f"INSERT INTO {item} VALUES (?,?,?,?,?)",
                       [(i, f"Alp{chr(64 + i)}", 1 + i % 3, round(rnd.uniform(5, 90), 2), rnd.randrange(3, 80))
                        for i in range(1, 25)])
        db.executemany(f"INSERT INTO {head} VALUES (?,?,?)",
                       [(i, f"202{4 + i % 2}-{1 + i % 12:02d}-{1 + i % 27:02d}", round(rnd.uniform(1, 30), 2))
                        for i in range(1, 121)])
        rows = []
        for n in range(1, 361):
            price, quantity = round(rnd.uniform(5, 90), 2), rnd.randrange(1, 9)
            rows.append((n, 1 + n % 120, 1 + rnd.randrange(24), price, quantity, round(price * quantity, 2)))
        db.executemany(f"INSERT INTO {lines} VALUES (?,?,?,?,?,?)", rows)
    return path


def _sql(spec: tuple[str, ...]) -> list[tuple[str, str, bool]]:
    """question, the only right figure, and whether a button for it must be there."""
    head, lines, item, group, fee = spec
    said = fee.replace("_", " ")
    in_2025 = f"(SELECT {_one(head)}_id FROM {head} WHERE {_one(head)}_date LIKE '2025%')"
    out = [
        (f"How many {head} are there?", f"SELECT COUNT(*) FROM {head}", True),
        (f"How many {head} were placed in 2025?", f"SELECT COUNT(*) FROM {head} WHERE {_one(head)}_date LIKE '2025%'", True),
        (f"Number of {head} in 2024", f"SELECT COUNT(*) FROM {head} WHERE {_one(head)}_date LIKE '2024%'", True),
        (f"How many {lines.replace('_', ' ')} are there?", f"SELECT COUNT(*) FROM {lines}", True),
        (f"What are our total sales in 2025?",
         f"SELECT SUM(sales_amount) FROM {lines} WHERE {_one(head)}_id IN {in_2025}", True),
        (f"What is the total {said} in 2025?", f"SELECT SUM({fee}) FROM {head} WHERE {_one(head)}_date LIKE '2025%'", fee == "freight"),  # other fee names meet an unconfirmed draft meaning
        (f"On average, how many units do we have in stock per {_one(item)}?", f"SELECT AVG(units_in_stock) FROM {item}", True),
        (f"What is the average units in stock per {_one(item)}?", f"SELECT AVG(units_in_stock) FROM {item}", True),
        (f"What is the average unit price of our {item}?", f"SELECT AVG(unit_price) FROM {item}", True),
    ]
    out.append((f"What is the total quantity of our {head}?", f"SELECT SUM(quantity) FROM {lines}", False))
    for number, name in enumerate(_GROUPS, 1):
        out.append((f"What is the average unit price of our {name}?",
                    f"SELECT AVG(unit_price) FROM {item} WHERE {_one(group)}_id = {number}", False))
    return out


class Detail31(unittest.TestCase):
    def test_shop(self) -> None:
        self._run("shop")

    def test_garage(self) -> None:
        self._run("garage")

    def test_cafe(self) -> None:
        self._run("cafe")

    def test_wholesale(self) -> None:
        self._run("wholesale")

    def _run(self, only: str) -> None:
        spec, seed = _WORLDS[only], list(_WORLDS).index(only)
        with mock.patch.object(trm, "_db", lambda path: _make(path, spec, seed)):
            world = trm._World(self)  # noqa: SLF001
        world.hidden = ()
        auth = tr._auth(self)  # noqa: SLF001
        auth.grant_resource("analyst", [trm.SRC])
        world.build()
        admin = app_main.AdminKnowledge(world.store, trm.SRC, world.svc)
        gm.confirm_all_clear(world.store, world.model(), by="admin")
        for p in gm.list_proposals(world.model()):  # the admin's Yes on the doubtful ones too
            wanted = "avg" if p.column in ("unit_price", "units_in_stock") else p.proposal
            if wanted not in ("", gm.HIDDEN):
                gm.confirm_one(world.store, world.model(), p.subject, wanted, by="admin")
        for p in gm.list_proposals(world.model()):
            print("PROPOSAL", p.subject, p.proposal, p.certainty, p.allowed, bool(p.decision))
        for table in (spec[2], spec[3]):
            up.open_names(admin, "admin", f"{table}.*names")
        engine = world.engine(auth)
        # PM ruling join11c: a name said exactly among the values this person may see wins alone. A group table whose names are
        # closed to him (no name card to open them) holds no such value: the nearest item name is then offered, shown in full
        unseen = f"{_one(spec[3])}_name" in engine.catalogue_now().hidden_names
        self.assertFalse(unseen and only == "shop")
        wrong, lost = [], []
        for place, (question, query, wanted) in enumerate(_sql(spec)):
            conversation = f"c{place}"
            first = engine.answer(question, "ann", conversation_id=conversation)
            released = [("at once", first)] if not first.choices and not first.message_id and first.text else []
            for button in range(len(first.choices) - 1 if first.choices else 0):
                card = engine.answer(question, "ann", conversation_id=conversation)
                out = engine.answer(card.choices[button].value, "ann", conversation_id=conversation)
                if not out.message_id and out.text:
                    released.append((card.choices[button].label, out))
            right = s11._expected(world.db, query)  # noqa: SLF001
            got = [(how, s11._shown(out.text)) for how, out in released]  # noqa: SLF001
            near = f"{_one(spec[2])} name Alp" if unseen and question.rstrip("?").endswith(_GROUPS) else None
            for (how, value), (_, out) in zip(got, released):
                if how.startswith("Lines of"):
                    continue
                if near and near in how:  # a near name: its figure is the database's for exactly the name on the button
                    name = re.search(rf"{near}\w*", how).group(0).rsplit(" ", 1)[1]
                    self.assertIn(name, _NEAR, how)
                    with sqlite3.connect(world.db) as db:
                        stored = db.execute(f"SELECT AVG(unit_price) FROM {spec[2]} WHERE {_one(spec[2])}_name = ?",
                                            (name,)).fetchone()[0]
                    figure = Decimal(out.text.splitlines()[0].rpartition(": ")[2].replace(",", ""))
                    print(only, "NEAR", how, figure, stored)
                    if figure != Decimal(str(stored)).quantize(Decimal("0.01")):
                        wrong.append(f"{question} | {how} | {figure} != {stored}")
                elif value != right:
                    wrong.append(f"{question} | {how} | {value[:4]} != {right}")
            if question.startswith("What is the total quantity"):  # only detail rows fit: the difference is said first
                self.assertTrue(got, f"{first.message_id} {first.message}")
                self.assertTrue(all(how.startswith("Lines of") for how, _ in got), got)
            if wanted and right not in [value for _, value in got]:
                lost.append(f"{question} | {first.message_id} {first.message[:100]} | {[g[0][:60] for g in got]}")
        print(only, "\nWRONG", *wrong, "\nLOST", *lost, sep="\n")
        self.assertEqual((wrong, lost), ([], []))


if __name__ == "__main__":
    unittest.main()
