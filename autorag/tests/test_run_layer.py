"""run-layer L1: the knowledge layer is written once into the generation and only read.

RED FIRST (what fails on the merge of app-ask-plan and app-catalog): there is no `knowledge_layer`, a generation holds no
finished list (the first question puts it together), an entry has no names, origin, state, evidence or basis, there are no link
or figure entries, and a learned name has no place.

Real SQLite file, real build, real rights, real engine, no pack.
"""

from __future__ import annotations

import json
import sqlite3
import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest import mock

from autorag.engine import answer_model as am
from autorag.engine import catalogue as cg
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_layer as kl
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_catalog as trc
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = tr.tearDownModule  # noqa: N816

_ALL = lambda table, column: True  # noqa: E731


class _Case(unittest.TestCase):
    def setUp(self) -> None:
        self.world = trc._Haulage(self)  # noqa: SLF001 - trips, legs (a declared link), tolls (two currencies)
        self.auth = tr._auth(self)  # noqa: SLF001
        self.auth.grant_resource("analyst", [trm.SRC])
        self.world.build()

    def stored(self) -> Path:
        return self.world.store.gen_dir(self.world.store.active_generation()) / kl.FILE

    def catalogue(self) -> Any:
        return self.world.engine(self.auth)._catalogue_for(self.world.store.active_generation())  # noqa: SLF001

    def entries(self) -> dict[str, Any]:
        found = self.catalogue()
        return {e.id: e for e in (*found.entries, *found.layer)}

    def add(self, *items: Any) -> None:
        kb.republish(self.world.store, self.world.store.active_generation(), add_items=list(items))


class WrittenOnceTest(_Case):
    def test_the_answers_only_read_what_the_build_wrote(self) -> None:
        fresh = self.world.model()
        self.assertTrue(self.stored().is_file())
        with mock.patch.object(am, "build_answer_model", side_effect=AssertionError("derived a second time")):
            found = self.catalogue()
            page = self.world.model()
        self.assertEqual(found.entries, fresh.entries)
        self.assertEqual(found.layer, fresh.layer)
        self.assertEqual(page, fresh)

    def test_an_admin_decision_writes_the_new_list(self) -> None:
        product = next(e for e in self.catalogue().entries if e.kind == gm.PRODUCT)
        self.assertEqual((product.state, product.origin), (kl.DOUBTFUL, kl.CODE))
        gm.confirm_one(self.world.store, self.world.model(), product.id, gm.SUM, by="admin")
        with mock.patch.object(am, "build_answer_model", side_effect=AssertionError("derived a second time")):
            after = self.entries()[product.id]
        self.assertEqual((after.state, after.origin), (kl.CONFIRMED, kl.ADMIN))

    def test_another_program_makes_it_again_before_the_first_question(self) -> None:
        with mock.patch.object(kl, "program_version", return_value="another"):
            before = self.world.store.active_generation()
            self.assertTrue(kl.refresh(self.world.store))
            self.assertGreater(self.world.store.active_generation(), before)
            self.assertEqual(json.loads(self.stored().read_text(encoding="utf-8"))["version"], "another")
            self.assertFalse(kl.refresh(self.world.store))

    def test_a_generation_without_a_list_still_works(self) -> None:
        self.world.store.derive = None
        gm.confirm_all_clear(self.world.store, self.world.model(), by="admin")
        self.assertFalse(self.stored().exists())
        self.assertTrue(self.catalogue().entries)
        result = self.world.engine(self.auth).calculate(trc._plan("rows", "trips"), "ann")  # noqa: SLF001
        self.assertIsNone(result.answer.message_id, result.answer.message)


class FieldsTest(_Case):
    def test_every_entry_says_where_it_comes_from(self) -> None:
        found = self.entries()
        for entry in found.values():
            with self.subTest(entry=entry.id):
                self.assertIn(entry.origin, (kl.DATABASE, kl.CODE, kl.ADMIN))
                self.assertIn(entry.state, (kl.SURE, kl.DOUBTFUL, kl.CONFIRMED))
                self.assertTrue(entry.evidence and entry.fingerprint and entry.version)
                self.assertTrue(entry.names)
                self.assertEqual(sorted((*entry.ready, *entry.click, *entry.needs_yes)), sorted(o for o, _ in entry.operations))
        freight, date = found["trips.freight"], found["trips.trip_date"]
        self.assertEqual((freight.origin, freight.state, freight.depends_on), (kl.CODE, kl.DOUBTFUL, ("trips",)))
        self.assertEqual((date.origin, date.state), (kl.DATABASE, kl.SURE))
        self.assertEqual((found["trips"].row, found["trips"].state, found["trips"].date), ("trip", kl.SURE, "trips.trip_date"))
        self.assertIn("currency", found["tolls.amount"].unit)

    def test_links_and_figures_are_entries(self) -> None:
        found = self.entries()
        link = found["link:legs.trip_id>trips.id"]
        self.assertEqual((link.kind, link.count, link.origin, link.to), (gm.LINK, "many-to-one", kl.DATABASE, "trips.id"))
        figures = [e for e in found.values() if e.kind == gm.FIGURE and e.table == "trips"]
        self.assertTrue(figures)
        self.assertTrue(all(f.formula and f.date == "trips.trip_date" and f.depends_on for f in figures))


class SuggestionTest(_Case):
    """The places L3 fills, with invented content."""

    def names(self) -> dict[str, tuple[str, str]]:
        return {w: (origin, state) for w, origin, state in self.entries()["trips.freight"].names}

    def test_a_suggestion_is_doubtful_rejected_stays_rejected_and_the_admin_wins(self) -> None:
        suggestion = kl.suggestion_item("trips.freight", names=["haul fee", "carriage"], meaning="What the carrying costs.")
        self.add(suggestion)
        self.assertEqual(self.names()["haul fee"], (kl.AI, kl.DOUBTFUL))
        self.assertEqual(self.entries()["trips.freight"].meaning, "What the carrying costs.")
        kb.save_confirmations(self.world.store, [kl.name_decision("trips.freight", "haul fee", kl.NAME_REJECT),
                                                 kl.name_decision("trips.freight", "carriage", kl.NAME_USE)])
        self.add(suggestion)
        self.world.build()  # a rebuild keeps what was learned and what was decided
        self.assertEqual(self.names()["haul fee"], (kl.ADMIN, kl.REJECTED))
        self.assertEqual(self.names()["carriage"], (kl.ADMIN, kl.CONFIRMED))
        handed = next(e for e in cg.listing(self.catalogue(), _ALL) if e["id"] == "trips.freight")
        self.assertNotIn("haul fee", [n[0] for n in handed["names"]])

    def test_a_learned_name_and_the_name_of_a_value(self) -> None:
        self.add(kl.suggestion_item("tolls.currency=EUR", names=["euro"], origin=kl.LEARNED))
        value = self.entries()["tolls.currency=EUR"]
        self.assertEqual((value.kind, value.origin, value.state), (gm.VALUE, kl.LEARNED, kl.DOUBTFUL))


class RightsTest(_Case):
    def test_who_may_not_see_a_column_gets_neither_it_nor_what_hangs_on_it(self) -> None:
        self.add(kl.suggestion_item("trips.freight", names=["haul fee"]))
        catalogue = self.catalogue()
        given = cg.layer(catalogue, lambda table, column: (table, column) not in {("trips", "freight"), ("legs", "trip_id")})
        said = json.dumps([e for e in given if e["table"] != "legs"])
        self.assertNotIn("haul fee", json.dumps(given))
        self.assertNotIn('"trips.freight"', said)
        self.assertFalse([e for e in given if e["kind"] == gm.LINK])
        self.assertTrue([e for e in cg.layer(catalogue, _ALL) if e["kind"] == gm.LINK])


def _freight_office(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE billings (id INTEGER PRIMARY KEY, month TEXT NOT NULL, amount REAL NOT NULL, "
                     "wert2 REAL NOT NULL, units INTEGER NOT NULL)")
        conn.executemany("INSERT INTO billings VALUES (?, ?, ?, ?, ?)",
                         [(i, f"{2024 + i % 2}-{(i % 12) + 1:02d}", (i * 7) % 31 + 0.5, (i * 5) % 37 + 0.25, 1000 + i)
                          for i in range(1, 121)])
        conn.execute("CREATE TABLE visits (id INTEGER PRIMARY KEY, seen TEXT NOT NULL, amount REAL NOT NULL)")
        conn.executemany("INSERT INTO visits VALUES (?, ?, ?)",
                         [(i, f"{(i % 28) + 1:02d}/{(i % 11) + 1:02d}/2024", (i * 3) % 29 + 0.5) for i in range(1, 61)])
        conn.execute("CREATE TABLE bins (id INTEGER PRIMARY KEY, checked_on DATE NOT NULL, verified_on DATE NOT NULL, "
                     "stock_level INTEGER NOT NULL)")
        conn.executemany("INSERT INTO bins VALUES (?, ?, ?, ?)",
                         [(i, f"2024-{(i % 12) + 1:02d}-03", f"2025-{(i % 12) + 1:02d}-04", (i * 7) % 41) for i in range(1, 61)])
    return path


class _Office(trm._World):  # noqa: SLF001
    def __init__(self, case: unittest.TestCase) -> None:
        super().__init__(case)
        self.db = _freight_office(self.root / "office.sqlite")
        self.svc = trm._service(self.db)  # noqa: SLF001
        self.cfg = self.svc.load()
        self.hidden = ()


class EvidenceTest(unittest.TestCase):
    """L2: what a role rests on is measured, not only read from the name."""

    def setUp(self) -> None:
        self.world = _Office(self)
        self.auth = tr._auth(self)  # noqa: SLF001
        self.auth.grant_resource("analyst", [trm.SRC])
        self.world.build()

    def entries(self) -> dict[str, Any]:
        engine = self.world.engine(self.auth)
        return {e.id: e for e in engine._catalogue_for(self.world.store.active_generation()).entries}  # noqa: SLF001

    def test_an_unknown_name_with_decimals_is_a_doubtful_amount_and_a_running_number_is_never_added_by_itself(self) -> None:
        found = self.entries()
        odd, amount, units = found["billings.wert2"], found["billings.amount"], found["billings.units"]
        self.assertEqual((odd.role, odd.basis, odd.state), (gm.R_AMOUNT, "facts", kl.DOUBTFUL))
        # decimals up to 100 beside a count may be a share: a question, never added by itself
        self.assertEqual((odd.per_row, odd.needs_yes, odd.automatic.count(gm.OP_SUM)), ("values", (), 0))
        self.assertEqual((amount.basis, amount.state), ("both", kl.DOUBTFUL))
        self.assertIn(gm.OP_SUM, amount.click)
        self.assertIn(gm.OP_SUM, units.needs_yes)

    def test_months_written_as_text_date_the_rows_month_by_month(self) -> None:
        engine = self.world.engine(self.auth)
        result = engine.calculate(trc._plan("sum", "billings.amount", year=2025), "ann")  # noqa: SLF001
        self.assertIsNone(result.answer.message_id, result.answer.message)
        want = self.world.sql("SELECT SUM(amount) FROM billings WHERE month LIKE '2025-%'")
        self.assertEqual(Decimal(str(result.rows[0][1])), want)
        split = engine.calculate(trc._plan("sum", "billings.amount", split=["month"]), "ann")  # noqa: SLF001
        self.assertIsNone(split.answer.message_id, split.answer.message)
        self.assertEqual(len(split.rows), int(self.world.sql("SELECT COUNT(DISTINCT month) FROM billings")))

    def test_an_unclear_day_and_month_order_is_never_read_as_a_date(self) -> None:
        seen = self.entries()["visits.seen"]
        self.assertEqual((seen.role, seen.state), (gm.R_GROUP, kl.DOUBTFUL))
        self.assertIn("not clear", seen.evidence)
        result = self.world.engine(self.auth).calculate(trc._plan("sum", "visits.amount", year=2024), "ann")  # noqa: SLF001
        self.assertIsNotNone(result.answer.message_id, result.answer.message)  # no date: no number for a year

    def test_latest_with_two_dates_and_none_chosen_asks_which(self) -> None:
        gm.confirm_one(self.world.store, self.world.model(), "bins.stock_level", gm.LAST, by="admin")
        result = self.world.engine(self.auth).calculate(trc._plan("last", "bins.stock_level"), "ann")  # noqa: SLF001
        self.assertEqual(result.answer.message_id, cg.WHICH_DATE, result.answer.message)


if __name__ == "__main__":
    unittest.main()
