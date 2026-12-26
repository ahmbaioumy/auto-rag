"""Which figure contains which, seen from the numbers. Invented tables, invented names (also not English).

RED FIRST (app-layer 9ad5bfd): there is no `amount_evidence`, no entry says "part of", no proposal asks about the total.
"""

from __future__ import annotations

import random
import sqlite3
import unittest
from typing import Any

from autorag.engine import amount_evidence as ae
from autorag.engine import generated_measures as gm
from autorag.tests import test_run_measures as trm

setUpModule = trm.setUpModule  # noqa: N816
tearDownModule = trm.tearDownModule  # noqa: N816

S = ae.Settings(deduction_words=frozenset({"rabatt", "discount"}), whole_words=frozenset({"amount", "total"}))
N = 120


def money(seed: int, low: int = 1, high: int = 90000) -> list[float]:
    r = random.Random(seed)
    return [r.randint(low, high) / 100 for _ in range(N)]


def add(*columns: list[float]) -> list[float]:
    return [round(sum(v), 2) for v in zip(*columns)]


def neg(column: list[float]) -> list[float]:
    return [-v for v in column]


def rows(columns: dict[str, list[float]]) -> list[tuple[str, tuple[str, ...], tuple[str, ...]]]:
    return [(i.whole, i.plus, i.minus) for i in ae.row_identities("t", columns, S)]


class RowSumTest(unittest.TestCase):
    def setUp(self) -> None:
        self.netto, self.steuer, self.fracht = money(1), money(2, 1, 9000), money(3, 1, 4000)

    def test_the_total_of_subtotal_tax_and_freight(self) -> None:
        cols = {"gesamt": add(self.netto, self.steuer, self.fracht), "netto": self.netto, "steuer": self.steuer, "fracht": self.fracht}
        self.assertEqual(rows(cols), [("gesamt", ("fracht", "netto", "steuer"), ())])

    def test_a_discount_is_taken_off_and_never_the_whole(self) -> None:
        rabatt = money(4, 0, 900)
        cols = {"gesamt": add(self.netto, self.steuer, neg(rabatt)), "netto": self.netto, "steuer": self.steuer, "rabatt": rabatt}
        self.assertEqual(rows(cols), [("gesamt", ("netto", "steuer"), ("rabatt",))])

    def test_two_steps_are_two_findings_not_three(self) -> None:
        zwischen = add(self.netto, self.steuer)
        cols = {"netto": self.netto, "steuer": self.steuer, "zwischen": zwischen, "fracht": self.fracht,
                "endsumme": add(zwischen, self.fracht)}
        self.assertEqual(rows(cols), [("endsumme", ("fracht", "zwischen"), ()), ("zwischen", ("netto", "steuer"), ())])

    def test_returns_with_negative_rows(self) -> None:
        turn = lambda c: [-v if i % 7 == 0 else v for i, v in enumerate(c)]  # noqa: E731
        cols = {"gesamt": turn(add(self.netto, self.steuer)), "netto": turn(self.netto), "steuer": turn(self.steuer)}
        self.assertEqual(rows(cols), [("gesamt", ("netto", "steuer"), ())])

    def test_counter_chance_on_few_rows_zero_constant_and_copies(self) -> None:
        cols = {"gesamt": add(self.netto, self.steuer), "netto": self.netto, "steuer": self.steuer}
        self.assertEqual(rows({k: v[:12] for k, v in cols.items()}), [])
        zero = [0.0] * N
        self.assertEqual(rows({"a": self.netto, "b": self.netto, "null": zero}), [])
        self.assertEqual(rows({"a": add(self.netto, [5.0] * N), "b": self.netto, "fest": [5.0] * N}), [])
        self.assertEqual(rows({**cols, "kopie": list(self.steuer)}), [])

    def test_counter_two_currencies_mixed_in_one_column(self) -> None:
        total = add(self.netto, self.steuer)
        cols = {"gesamt_eur": [round(v * 1.1, 2) if i % 2 else v for i, v in enumerate(total)], "netto": self.netto,
                "steuer": self.steuer}
        self.assertEqual(rows(cols), [])

    def test_counter_a_total_that_does_not_hold_on_nearly_all_rows(self) -> None:
        total = add(self.netto, self.steuer)
        total[:10] = money(9)[:10]
        self.assertEqual(rows({"gesamt": total, "netto": self.netto, "steuer": self.steuer}), [])

    def test_counter_small_numbers(self) -> None:
        r = random.Random(7)
        cols = {name: [float(r.randint(0, 3)) for _ in range(N)] for name in "abcdefgh"}
        self.assertEqual(rows(cols), [])


class ProductAndLinesTest(unittest.TestCase):
    def setUp(self) -> None:
        r = random.Random(5)
        self.preis, self.menge = money(6, 100, 5000), [float(r.randint(1, 9)) for _ in range(N)]
        self.satz = [r.choice([0.0, 0.05, 0.1, 0.2]) for _ in range(N)]

    def found(self, cols: dict[str, list[float]]) -> list[Any]:
        return [(i.whole, i.plus, i.minus, i.rate) for i in ae.product_identities("t", cols, S)]

    def test_price_times_quantity_also_less_a_rate_or_an_amount(self) -> None:
        plain = [round(p * q, 2) for p, q in zip(self.preis, self.menge)]
        self.assertEqual(self.found({"wert": plain, "preis": self.preis, "menge": self.menge}),
                         [("wert", ("menge", "preis"), (), 0)])
        less = [round(p * q * (1 - s), 2) for p, q, s in zip(self.preis, self.menge, self.satz)]
        self.assertEqual(self.found({"wert": less, "preis": self.preis, "menge": self.menge, "satz": self.satz}),
                         [("wert", ("menge", "preis"), ("satz",), 1)])
        off = money(8, 1, 90)
        self.assertEqual(self.found({"wert": add(plain, neg(off)), "preis": self.preis, "menge": self.menge, "abzug": off}),
                         [("wert", ("menge", "preis"), ("abzug",), 0)])

    def test_counter_quantity_always_one_is_a_copy(self) -> None:
        self.assertEqual(self.found({"wert": self.preis, "preis": self.preis, "menge": [1.0] * N}), [])

    def test_the_header_is_the_sum_of_its_lines_and_missing_lines_say_nothing(self) -> None:
        r = random.Random(11)
        lines = {k: [{"betrag": r.randint(1, 9999) / 100} for _ in range(r.randint(1, 4))] for k in range(N)}
        header = {k: {"summe": round(sum(x["betrag"] for x in v), 2), "nummer_frei": float(k % 13)} for k, v in lines.items()}
        self.assertEqual([(i.whole, i.plus) for i in ae.line_identities("kopf", header, "zeile", lines, S)],
                         [("summe", ("betrag",))])
        cut = {k: v[:1] for k, v in lines.items()}
        self.assertEqual(ae.line_identities("kopf", header, "zeile", cut, S), [])


class BuiltTest(unittest.TestCase):
    """Real Build on an invented database: evidence on the entries, one proposal line, a hidden column is never named."""

    def world(self, hidden: tuple[str, ...] = ()) -> Any:
        world = trm._World(self)  # noqa: SLF001
        with sqlite3.connect(world.db) as conn:
            conn.execute("CREATE TABLE belege (id INTEGER PRIMARY KEY, netto REAL NOT NULL, steuer REAL NOT NULL, "
                         "fracht REAL NOT NULL, gesamt REAL NOT NULL)")
            n, s, f = money(1), money(2, 1, 9000), money(3, 1, 4000)
            conn.executemany("INSERT INTO belege VALUES (?, ?, ?, ?, ?)",
                             [(i + 1, n[i], s[i], f[i], t) for i, t in enumerate(add(n, s, f))])
        world.hidden = (*world.hidden, *hidden)
        world.build()
        return world.model()

    def test_the_entries_and_one_proposal_say_it_and_nothing_is_decided(self) -> None:
        build = self.world()
        entry = {e.id: e for e in build.entries}
        self.assertIn("contains", entry["belege.gesamt"].evidence)
        for part in ("netto", "steuer", "fracht"):
            self.assertIn("part of gesamt", entry[f"belege.{part}"].evidence)
        asked = [p for p in gm.list_proposals(build) if "as the amount?" in p.reason]
        self.assertEqual([(p.subject, p.decision) for p in asked], [("belege.gesamt", "")])

    def test_a_hidden_column_is_never_named(self) -> None:
        build = self.world(("steuer",))
        self.assertNotIn("steuer", " ".join([*(e.evidence for e in build.entries), *(p.reason for p in build.proposals)]))


if __name__ == "__main__":
    unittest.main()
