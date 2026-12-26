"""run-layer L4: the page "This is what I understood" reads the stored layer and saves the admin's words.

RED FIRST (on app-layer 5dc6720): there is no page and no `understood_pages`; an admin cannot say what a table or a column means,
what one row is, or which date is usual, and nothing shows which parts of the layer are unsure.
"""

from __future__ import annotations

import html
import unittest
from typing import Any
from unittest import mock

from autorag import app_main
from autorag.engine import answer_model as am
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_layer as kl
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_catalog as trc
from autorag.tests import test_run_measures as trm
from autorag.ui import understood_pages as up
from autorag.ui import understood_view as uv

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = tr.tearDownModule  # noqa: N816


class _Case(unittest.TestCase):
    def setUp(self) -> None:
        self.world = trc._Haulage(self)  # noqa: SLF001 - trips, legs (a declared link), tolls (two currencies)
        self.world.build()
        self.admin = app_main.AdminKnowledge(self.world.store, trm.SRC, self.world.svc)

    def data(self) -> dict[str, Any]:
        return up.collect(self.admin, "admin")

    def entry(self, ident: str) -> Any:
        return self.data()["entries"][ident]

    def page(self, **options: Any) -> str:
        from autorag.ui.server import _text

        return uv.page(self.data(), lambda key, **values: _text(self.world.svc, key, **values), "", **options)

    def change(self, subject: str, **fields: str) -> str:
        return up.change(self.admin, "admin", subject, {"generation": str(self.data()["generation"]), **fields})

    def answer(self, key: str, choice: str) -> str:
        return up.answer(self.admin, "admin", key, choice, str(self.data()["generation"]))


class ReadOnlyTest(_Case):
    def test_the_page_only_reads_the_stored_list(self) -> None:
        with mock.patch.object(am, "build_answer_model", side_effect=AssertionError("derived a second time")):
            self.assertIn("trips", self.page())

    def test_the_top_says_what_was_found_and_no_doubt_is_hidden(self) -> None:
        data = self.data()
        text = html.unescape(self.page())
        self.assertIn(f"I found 3 tables, {data['links']} links, {data['figures']} figures", text)
        self.assertIn(f"Please look at: {len(data['doubts'])}", text)
        self.assertTrue(data["doubts"])
        for doubt in data["doubts"]:
            self.assertIn(f'data-doubt="{html.escape(doubt["key"])}"', self.page())
        self.assertNotIn("not used yet", text)

    def test_more_doubts_than_the_limit_are_folded_with_their_number(self) -> None:
        total = len(self.data()["doubts"])
        with mock.patch.object(up, "_limit", return_value=1):
            page = self.page()
        self.assertIn(f"Not used yet ({total - 1})", page)
        self.assertEqual(page.count("data-doubt="), total)


class AnswerTest(_Case):
    def test_yes_to_a_product_confirms_it_as_yours(self) -> None:
        doubt = next(d for d in self.data()["doubts"] if d["cause"] == "sums" and "*" in d["subject"])
        self.assertEqual(self.answer(doubt["key"], "yes"), "saved")
        found = self.entry(doubt["subject"])
        self.assertEqual((found.state, found.origin), (kl.CONFIRMED, kl.ADMIN))
        self.assertNotIn(doubt["key"], [d["key"] for d in self.data()["doubts"]])

    def test_a_page_read_before_a_change_stores_nothing(self) -> None:
        doubt = self.data()["doubts"][0]
        self.assertEqual(up.answer(self.admin, "admin", doubt["key"], "yes", "0"), "UI-LINKS-CHANGED")
        self.assertIn(doubt["key"], [d["key"] for d in self.data()["doubts"]])

    def test_no_to_a_link_rejects_it(self) -> None:
        link = "link:legs.trip_id>trips.id"
        self.assertEqual(self.change(link, choice="reject"), "saved")
        self.assertEqual(self.entry(link).state, kl.REJECTED)

    def test_a_yes_the_rules_forbid_stores_nothing(self) -> None:
        self.assertEqual(self.change("tolls.currency", choice=gm.SUM), "UI-COLUMNS-REFUSED")


class ChangeTest(_Case):
    def test_meaning_row_and_names_are_yours_and_a_removed_name_stays_away(self) -> None:
        self.assertEqual(self.change("trips", meaning="Every run of a truck.", row="one run", names="trips, runs"), "saved")
        table = self.entry("trips")
        self.assertEqual((table.meaning, table.meaning_from, table.row, table.row_from, table.state),
                         ("Every run of a truck.", kl.ADMIN, "one run", kl.ADMIN, kl.CONFIRMED))
        words = {w: s for w, _, s in table.names}
        self.assertEqual(words["runs"], kl.CONFIRMED)
        self.assertEqual(words["trip"], kl.REJECTED)
        self.world.build()
        self.assertEqual({w: s for w, _, s in self.entry("trips").names}["trip"], kl.REJECTED)
        self.assertIn("one run", self.page())

    def test_saving_a_form_unchanged_stores_nothing(self) -> None:
        before = self.data()["generation"]
        entry = self.entry("trips.freight")
        self.assertEqual(self.change("trips.freight", names=", ".join(uv.words(entry)), meaning=uv.said(entry.meaning_from,
                         entry.meaning), choice="", date=""), "saved")
        self.assertEqual(self.data()["generation"], before)

    def test_the_usual_date(self) -> None:
        self.assertEqual(self.change("trips", date="trip_date"), "saved")
        self.assertEqual(self.entry("trips").date, "trips.trip_date")


class NamesTest(_Case):
    def test_a_declared_link_with_every_partner_is_sure_and_spelling_forms_are_not_shown(self) -> None:
        self.assertEqual(self.entry("link:legs.trip_id>trips.id").state, kl.SURE)
        page = self.page()
        self.assertNotIn("tripss", page)
        self.assertNotIn("UI-UNDERSTOOD", page)


class HonestTest(_Case):
    def test_no_meanings_learned_is_said_and_a_suggestion_is_marked(self) -> None:
        self.assertIn("Meanings and everyday words: not learned yet", self.page())
        self.admin_add(kl.suggestion_item("trips.freight", names=["haul fee"], meaning="What the carrying costs."))
        page = self.page()
        self.assertNotIn("not learned yet", page)
        self.assertIn("What the carrying costs.", page)
        self.assertIn('data-origin="ai" data-state="doubtful"', page)

    def test_a_personal_column_is_marked_and_shows_no_value(self) -> None:
        data = self.data()
        entry = data["entries"]["trips.rating"]
        import dataclasses

        data["entries"]["trips.rating"] = dataclasses.replace(entry, role=gm.R_PERSONAL, operations=(), automatic=())
        from autorag.ui.server import _text

        page = uv.page(data, lambda key, **values: _text(self.world.svc, key, **values), "")
        self.assertIn("personal, not used in answers", page)

    def admin_add(self, *items: Any) -> None:
        from autorag.engine import knowledge_build as kb

        kb.republish(self.world.store, self.world.store.active_generation(), add_items=list(items))


if __name__ == "__main__":
    unittest.main()
