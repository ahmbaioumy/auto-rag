from __future__ import annotations

import sqlite3
import unittest
from pathlib import Path
from typing import Any

from autorag.engine import catalogue as cg
from autorag.engine import generated_measures as gm
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816


def _shop(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE product_kinds (product_line TEXT PRIMARY KEY)")
        conn.executemany("INSERT INTO product_kinds VALUES (?)", [(n,) for n in ("Motorcycles", "Planes", "Trains", "Ships", "Trucks", "Coaches")])
        conn.execute("CREATE TABLE products (product_id INTEGER PRIMARY KEY, product_line TEXT NOT NULL REFERENCES product_kinds(product_line), "
                     "rating INTEGER NOT NULL, code TEXT NOT NULL)")
        conn.executemany("INSERT INTO products VALUES (?, ?, ?, ?)",
                         [(row, ("Motorcycles", "Planes", "Trains")[row % 3], row % 5 + 1,
                           f"AB-{row:04d}") for row in range(1, 121)])
        conn.execute("CREATE TABLE persons (full_name TEXT PRIMARY KEY, department TEXT NOT NULL)")
        conn.executemany("INSERT INTO persons VALUES (?, ?)", [(n, "Sales") for n in ("Amina Nasser", "Jonas Reed", "Mona Haddad", "Omar Saleh", "Lina Brandt",
                                                                              "Peter Novak", "Sara Lind", "Karim Aziz", "Nora Falk")])
    return path


class _Shop(trm._World):  # noqa: SLF001
    def __init__(self, case: unittest.TestCase) -> None:
        super().__init__(case)
        self.db = _shop(self.root / "groupkeys.sqlite")
        self.svc = trm._service(self.db)  # noqa: SLF001
        self.cfg = self.svc.load()
        self.hidden = ()


class GroupKeysTest(unittest.TestCase):
    def setUp(self) -> None:
        self.world = _Shop(self)
        self.auth = tr._auth(self)  # noqa: SLF001
        self.auth.grant_resource("analyst", [trm.SRC])
        self.world.build()

    def _engine(self) -> Any:
        return self.world.engine(self.auth)

    def test_readable_key_stays_an_id_and_works_as_group_and_filter(self) -> None:
        model = self.world.model()
        entry = next(e for e in model.entries if e.table == "products" and e.column == "product_line")
        dimension = next(d for d in model.model.dimensions if d.table == "products" and d.column == "product_line")
        self.assertEqual(entry.role, gm.R_ID)
        self.assertIn(("products", "product_line"), {(d.table, d.column) for d in model.model.dimensions})
        catalogue = self._engine().catalogue_now()
        shown = {item["id"]: item for item in cg.listing(catalogue, lambda _table, _column: True)}
        self.assertTrue(shown["products.product_line"]["group"])
        raw = {"operation": "rows", "column": "products", "filters": [{"column": "products.product_line", "value": "Motorcycles"}],
               "split": ["products.product_line"]}
        prepared = cg.prepare(catalogue, cg.read_plan(raw))
        self.assertEqual(prepared.filters, ((dimension.id, "Motorcycles"),))
        self.assertEqual(prepared.groups, (dimension.id,))
        result = self._engine().calculate(raw, "ann")
        self.assertIsNone(result.answer.message_id, result.answer.message)
        self.assertEqual(result.rows, ((("Motorcycles",), 40),))
        self.assertIn("Motorcycles", result.answer.text)
        self.assertNotIn(("product_kinds", "product_line"), {(d.table, d.column) for d in model.model.dimensions})
        for sentence in ("how many products are Motorcycles", "how many products per product line"):
            answer = self._engine().answer(sentence, "ann", without_ai=True)
            print("SAID", sentence, "|", answer.message_id, "|", answer.text, "|", answer.message, "|", answer)

    def test_rating_has_average_extremes_and_grouping_but_no_sum(self) -> None:
        model = self.world.model()
        rating = next(e for e in model.entries if e.table == "products" and e.column == "rating")
        self.assertIn(gm.OP_AVG, dict(rating.operations))
        self.assertIn(gm.OP_MIN, dict(rating.operations))
        self.assertIn(gm.OP_MAX, dict(rating.operations))
        self.assertNotIn(gm.OP_SUM, dict(rating.operations))
        self.assertIn(("products", "rating"), {(d.table, d.column) for d in model.model.dimensions})
        result = self._engine().calculate({"operation": "rows", "column": "products", "filters": [], "split": ["products.rating"]}, "ann")
        self.assertIsNone(result.answer.message_id, result.answer.message)
        self.assertEqual(len(result.rows), 5)
        refused = self._engine().calculate({"operation": "sum", "column": "products.rating", "filters": [], "split": []}, "ann")
        self.assertIn(refused.answer.message_id, (cg.NEVER_SUM, "CAT-REFUSE-OPERATION"))
        self.assertFalse(refused.rows)

    def test_codes_and_person_names_do_not_become_groups(self) -> None:
        model = self.world.model()
        dimensions = {(d.table, d.column) for d in model.model.dimensions}
        self.assertNotIn(("products", "code"), dimensions)
        self.assertNotIn(("persons", "full_name"), dimensions)

