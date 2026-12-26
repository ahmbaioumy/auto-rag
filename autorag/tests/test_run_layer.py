"""run-layer L1: the knowledge layer is written once into the generation and only read.

RED FIRST (what fails on the merge of app-ask-plan and app-catalog): there is no `knowledge_layer`, a generation holds no
finished list (the first question puts it together), an entry has no names, origin, state, evidence or basis, there are no link
or figure entries, and a learned name has no place.

Real SQLite file, real build, real rights, real engine, no pack.
"""

from __future__ import annotations

import json
import unittest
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


if __name__ == "__main__":
    unittest.main()
