"""GitHub contract tests for confirmed-layer example generation, persistence, and retrieval."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from autorag.engine import build_examples as examples
from autorag.engine import build_examples_store as store
from autorag.engine import sql_notation


FORMS = {
    "sum": ("total {measure} for {table}", "sum of {measure}"),
    "average": ("average {measure} in {table}",),
    "smallest": ("smallest {measure} in {table}",),
    "largest": ("largest {measure} in {table}",),
    "different": ("different {measure} in {table}",),
    "rows": ("count of {table}",),
}


def layer(name: str, amount: str, category: str) -> sql_notation.Relation:
    return sql_notation.Relation(name, (
        sql_notation.Column(f"{name}.{amount}", amount, "decimal", False,
                            frozenset({"sum", "average", "smallest", "largest"})),
        sql_notation.Column(f"{name}.{category}", category, "nvarchar", False,
                            frozenset({"different"}), group=True, identity=True,
                            collation="approved"),
    ), row_grain=f"one {name}", table_id=name)


def build(relation: sql_notation.Relation, version: str = "layer-a", *, maximum: int = 80):
    return examples.build_examples(relation, layer_version=version,
                                   meanings={column.id: column.name for column in relation.columns},
                                   units={relation.columns[0].id: "units"}, sentence_forms=FORMS,
                                   settings=examples.ExampleSettings(maximum, 10, 1200, 3, 4),
                                   grain=relation.row_grain, needed_rights={})


class BuildExamplesTests(unittest.TestCase):
    def test_three_unlike_layers_produce_checker_accepted_examples(self):
        for relation in (layer("Orders", "Gross", "Market"), layer("Claims", "Cost", "Status"),
                         layer("Visits", "Minutes", "Clinic")):
            with self.subTest(table=relation.name):
                result = build(relation)
                self.assertTrue(result.examples)
                self.assertTrue(all(sql_notation.translate(item.notation, relation, max_chars=1200).accepted
                                    for item in result.examples))

    def test_checked_sum_runs_in_sqlite_and_matches_independent_sum(self):
        relation = layer("Ledger", "Value", "Kind")
        result = build(relation)
        example = next(item for item in result.examples if item.pattern == "sum")
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE Ledger (Value REAL NOT NULL, Kind TEXT NOT NULL)")
        values = (4.5, 2.0, 8.25)
        connection.executemany("INSERT INTO Ledger VALUES (?, 'x')", ((value,) for value in values))
        self.assertEqual(connection.execute(example.notation).fetchone()[0], sum(values))
        self.assertEqual(sum(values), 14.75)

    def test_retrieval_rechecks_every_dependency_and_denies_closed_column(self):
        relation = layer("Payroll", "Salary", "Team")
        found = build(relation).examples
        closed = f"{relation.name}.{relation.columns[0].name}"

        class Rights:
            def check(self, _principal, resources):
                return type("Snapshot", (), {"allowed": closed not in resources})()

        permitted = tuple(item for item in found if examples.can_read_example(Rights(), "reader", item))
        self.assertTrue(all(closed not in item.columns for item in permitted))
        self.assertFalse(examples.can_read_example(Rights(), "reader", next(item for item in found if closed in item.columns)))

    def test_retrieval_is_stable_and_returns_empty_when_no_word_match(self):
        found = build(layer("Shipments", "Weight", "Port")).examples
        allow = lambda _principal, _resources: True
        first = examples.retrieve_examples("total weight", found, layer_version="layer-a", principal_id="p",
                                           can_access_all=allow, minimum=3, limit=4)
        second = examples.retrieve_examples("total weight", found, layer_version="layer-a", principal_id="p",
                                            can_access_all=allow, minimum=3, limit=4)
        self.assertEqual(first, second)
        self.assertTrue(3 <= len(first) <= 4)
        self.assertEqual(examples.retrieve_examples("unrelated vocabulary", found, layer_version="layer-a",
                                                    principal_id="p", can_access_all=allow, minimum=3, limit=4), ())

    def test_empty_and_tiny_layers_are_safe(self):
        empty = sql_notation.Relation("Nothing", (), row_grain="row", table_id="Nothing")
        self.assertEqual(build(empty).examples, ())
        tiny = sql_notation.Relation("Tiny", (sql_notation.Column("Tiny.Label", "Label", "nvarchar", False,
                                                                    frozenset({"different"}), collation="approved"),),
                                     row_grain="label", table_id="Tiny")
        self.assertIsInstance(build(tiny).examples, tuple)

    def test_two_hundred_table_layer_obeys_build_limit(self):
        root = layer("Root", "Amount", "Group")
        relation = sql_notation.Relation(root.name, root.columns, root.row_grain, table_id=root.table_id,
                                         tables=tuple((f"Other{index}", f"id-{index}", "row") for index in range(200)))
        result = build(relation, maximum=12)
        self.assertLessEqual(len(result.examples), 12)

    def test_changed_meaning_removes_only_dependent_examples_and_bad_store_is_empty(self):
        found = build(layer("Inventory", "Quantity", "Zone")).examples
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "examples.json"
            store.write_examples(path, "layer-a", found)
            self.assertEqual(store.read_examples(path, "layer-a"), found)
            changed = found[0].columns[0]
            store.drop_examples_for(path, "layer-a", (changed,))
            self.assertTrue(all(changed not in dict(item.meanings) for item in store.read_examples(path, "layer-a")))
            path.write_text("{damaged", encoding="utf-8")
            self.assertEqual(store.read_examples(path, "layer-a"), ())


if __name__ == "__main__":
    unittest.main()
