"""run-layer L4: the page "This is what I understood" reads the stored layer and saves the admin's words.

RED FIRST (on app-layer 5dc6720): there is no page and no `understood_pages`; an admin cannot say what a table or a column means,
what one row is, or which date is usual, and nothing shows which parts of the layer are unsure.
"""

from __future__ import annotations

import contextlib
import html
import json
import sqlite3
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
from autorag.tests import test_run_speed as rs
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

    def yes(self, doubt: dict[str, Any]) -> str:
        """Yes on one card: a single question, or one table's proposal with every item ticked."""
        if "items" not in doubt:
            return self.answer(doubt["key"], "yes")
        fields = {"key": doubt["key"], "choice": "yes"}
        for n, item in enumerate(doubt["items"]):
            fields.update({f"s_{n}": item["subject"], f"m_{n}": item["mark"], f"t_{n}": "1"})
        return up.answer_sums(self.admin, "admin", fields)


class ReadOnlyTest(_Case):
    def test_the_page_only_reads_the_stored_list(self) -> None:
        with mock.patch.object(am, "build_answer_model", side_effect=AssertionError("derived a second time")):
            self.assertIn("trips", self.page())

    def test_the_top_says_what_was_found_and_no_doubt_is_hidden(self) -> None:
        data = self.data()
        text = html.unescape(self.page())
        self.assertIn(f"I found 3 tables, {data['links']} link", text)
        self.assertIn(f"{data['figures']} figures", text)
        self.assertIn(f"Please look at: {len(data['doubts'])}", text)
        self.assertTrue(data["doubts"])
        for doubt in data["doubts"]:
            self.assertIn(f'data-doubt="{html.escape(doubt["key"])}"', self.page())
        self.assertNotIn(" more</summary>", text)

    def test_more_doubts_than_the_limit_are_folded_with_their_number(self) -> None:
        total = len(self.data()["doubts"])
        with mock.patch.object(up, "_limit", return_value=1):
            page = self.page()
        self.assertIn(f"{total - 1} more", page)
        self.assertEqual(page.count("data-doubt="), total)


class AnswerTest(_Case):
    def test_the_one_yes_of_a_table_covers_price_times_quantity_and_names_it(self) -> None:
        group = next(d for d in self.data()["doubts"] if any("*" in i["subject"] for i in d.get("items", ())))
        product = next(i["subject"] for i in group["items"] if "*" in i["subject"])
        sentence = self.page().split('data-doubt="{}"'.format(group["key"]))[1].split("<form")[0]
        self.assertIn(self.entry(product).name, sentence)
        self.assertEqual("discount taken off" in sentence, len(self.entry(product).parts) > 2)
        fields = {**self.form_of(group, tick=""), **{f"t_{p}": "1" for p in range(len(group["items"]))}}
        self.assertEqual(up.answer_sums(self.admin, "admin", fields), "saved")
        found = self.entry(product)
        self.assertEqual((found.state, found.origin), (kl.CONFIRMED, kl.ADMIN))
        self.assertNotIn(product, self.asked())

    def test_price_times_quantity_is_its_own_question_when_its_columns_have_one(self) -> None:
        data = self.data()
        group = next(d for d in data["doubts"] if any("*" in i["subject"] for i in d.get("items", ())))
        product = next(i["subject"] for i in group["items"] if "*" in i["subject"])
        entry = data["entries"][product]
        first = f"{entry.table}.{entry.parts[0][0]}"
        single = [{**i, "key": "sums|" + i["subject"], "cause": "sums"} for i in group["items"]]
        for changed in ({**data, "growing": {first}}, {**data, "mixed": {entry.table}}):
            found = up._per_table(changed, single)  # noqa: SLF001
            self.assertIn(product, [d["subject"] for d in found if "items" not in d])

    def group(self) -> dict[str, Any]:
        return next(d for d in self.data()["doubts"] if "items" in d)

    def asked(self) -> set[str]:
        return {i["subject"] for d in self.data()["doubts"] for i in d.get("items", (d,))}

    def form_of(self, group: dict[str, Any], tick: str, choice: str = "yes") -> dict[str, str]:
        fields = {"key": group["key"], "choice": choice}
        for place, item in enumerate(group["items"]):
            fields.update({f"s_{place}": item["subject"], f"m_{place}": item["mark"]})
            if item["subject"] == tick:
                fields[f"t_{place}"] = "1"
        return fields

    def test_one_proposal_per_table_and_a_yes_counts_only_for_what_was_shown(self) -> None:
        groups = [d for d in self.data()["doubts"] if "items" in d]
        self.assertEqual(len(groups), len({d["key"] for d in groups}))
        group = self.group()
        item = group["items"][0]
        page = self.page()
        self.assertIn('action="/admin/understood/sums"', page)
        stale = {k: ("x" if k.startswith("m_") else v) for k, v in self.form_of(group, item["subject"]).items()}
        self.assertEqual(up.answer_sums(self.admin, "admin", stale), "UI-LINKS-CHANGED")
        self.assertEqual(up.answer_sums(self.admin, "admin", self.form_of(group, tick="")), "UI-UNDERSTOOD-NONE-TICKED")
        short = self.form_of(group, item["subject"])
        for key in [k for k in short if k[:2] in ("s_", "m_", "t_") and short[f"s_{k[2:]}"] != item["subject"]]:
            del short[key]  # as if the other columns were new since the page was opened
        want = "saved+new" if len(group["items"]) > 1 else "saved"
        self.assertEqual(up.answer_sums(self.admin, "admin", short), want)
        self.assertNotIn(item["subject"], self.asked())
        self.assertTrue({i["subject"] for i in group["items"]} - {item["subject"]} <= self.asked())

    def test_none_answers_no_to_all_that_was_shown(self) -> None:
        group = self.group()
        self.assertEqual(up.answer_sums(self.admin, "admin", self.form_of(group, tick="", choice="none")), "saved")
        self.assertNotIn(group["key"], [d["key"] for d in self.data()["doubts"]])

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
        self.assertEqual(self.change("trips", meaning="Every run of a truck.", row="run", names="runs"), "saved")
        table = self.entry("trips")
        self.assertEqual((table.meaning, table.meaning_from, table.row, table.row_from, table.state),
                         ("Every run of a truck.", kl.ADMIN, "run", kl.ADMIN, kl.CONFIRMED))
        words = {w: s for w, _, s in table.names}
        self.assertEqual(words["runs"], kl.CONFIRMED)
        self.assertEqual(words["trips"], kl.REJECTED)
        self.world.build()
        self.assertEqual({w: s for w, _, s in self.entry("trips").names}["trips"], kl.REJECTED)
        self.assertIn("One row is one run", self.page())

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


class JoinedWordsTest(_Case):
    def test_a_table_is_called_by_its_learned_name_and_a_self_link_is_not_belonging_to_itself(self) -> None:
        import dataclasses

        data = self.data()
        table = dataclasses.replace(data["entries"]["trips"], table="sales_order_header",
                                    names=(("order", kl.AI, kl.DOUBTFUL), ("sales order", kl.AI, kl.DOUBTFUL)))
        data["tables"] = [table]
        view = uv._View(data, lambda key, **values: "manager" if key.endswith("MANAGER-WORD") else key, "", "")  # noqa: SLF001
        self.assertEqual(view.shown_table("sales_order_header"), "sales order")
        link = dataclasses.replace(data["entries"]["link:legs.trip_id>trips.id"], table="employees", to="employees.id",
                                   column="ReportsTo")
        self.assertEqual(view.sentence(link, [link]), "UI-UNDERSTOOD-LINK-SELF")
        self.assertEqual(view.sentence(dataclasses.replace(link, column="manager_id"), [link]),
                         "UI-UNDERSTOOD-LINK-SELF-MANAGER")

    def test_a_long_learned_sentence_is_no_name_of_a_row(self) -> None:
        from autorag.engine import knowledge_build as kb

        long = "Information about a specific trip of a truck."
        kb.republish(self.admin.store, self.admin.store.active_generation(),
                     add_items=[kl.suggestion_item("trips", one=long)])
        self.assertNotIn("One row is one Information", self.page())
        self.assertNotEqual(self.entry("trips").row, long)

    def test_a_short_form_takes_the_learned_name_and_a_learned_row_loses_its_article(self) -> None:
        from autorag.engine import knowledge_build as kb

        kb.republish(self.admin.store, self.admin.store.active_generation(),
                     add_items=[kl.suggestion_item("trips", one="a trip")])
        self.assertEqual(self.entry("trips").row, "trip")
        view = uv._View(self.data(), str, "", "")  # noqa: SLF001
        short = gm.Entry("t.tax_amt", gm.COLUMN, "t", "tax_amt", "tax amt", "", gm.R_AMOUNT, ())
        self.assertEqual(view.plain(short), "tax amount")
        import dataclasses

        learned = dataclasses.replace(short, names=(("tax charged", kl.AI, kl.DOUBTFUL),))
        self.assertEqual(view.plain(learned), "tax charged")

    def test_one_link_is_said_in_the_singular(self) -> None:
        data = self.data()
        data["links"] = 1
        from autorag.ui.server import _text

        page = uv.page(data, lambda key, **values: _text(self.world.svc, key, **values), "")
        self.assertIn("1 link,", page)

    def test_short_forms_are_written_out(self) -> None:
        readable = up._readable(self.world.svc)  # noqa: SLF001
        self.assertEqual([readable(n) for n in ("order qty", "tax amt", "sub total", "amtrak")],
                         ["order quantity", "tax amount", "subtotal", "amtrak"])

    def test_table_names_follow_the_sentence_rule(self) -> None:
        settings = gm.Settings.read(self.world.svc)
        self.assertNotIn("categorieses", gm.table_forms("categories", settings))
        self.assertNotIn("countrys", gm.table_forms("country", settings))
        self.assertIn("countries", gm.table_forms("country", settings))
        self.assertIn("category", gm.table_forms("categories", settings))

    def test_a_status_or_a_flag_is_never_added_up(self) -> None:
        settings = gm.Settings.read(self.world.svc)
        for column in ("Status", "OnlineOrderFlag"):
            self.assertNotIn(gm.SUM, gm._allowed(column, settings), column)  # noqa: SLF001

    def test_a_typed_name_goes_through_the_learning_checks(self) -> None:
        learner = mock.Mock()
        learner.add_name.return_value = False
        data = self.data()
        words = ", ".join([*uv.words(data["entries"]["trips.freight"]), "haul fee"])
        outcome = up.change(self.admin, "admin", "trips.freight",
                            {"generation": str(data["generation"]), "names": words}, learner)
        self.assertEqual(outcome, "UI-UNDERSTOOD-NAME-REFUSED")
        learner.add_name.assert_called_once_with("trips.freight", "haul fee", by="admin")


class HonestTest(_Case):
    def test_no_meanings_learned_is_said_and_a_suggestion_is_marked(self) -> None:
        self.assertIn("Everyday words are not learned yet", self.page())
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
        self.assertIn("1 personal column, protected", page)

    def admin_add(self, *items: Any) -> None:
        from autorag.engine import knowledge_build as kb

        kb.republish(self.world.store, self.world.store.active_generation(), add_items=list(items))


if __name__ == "__main__":
    unittest.main()


class JoinedTest(_Case):
    """After the join with L2: what the owner saw as silly or wrong on the pictures of the first candidate."""

    def test_only_a_link_with_nearly_all_rows_and_a_name_or_key_is_a_question(self) -> None:
        self.assertTrue(kl.askable(0.99, evidenced=True, keyed=False, chance=False, enough=0.95))
        self.assertTrue(kl.askable(1.0, evidenced=False, keyed=True, chance=False, enough=0.95))
        for share, evidenced, keyed, chance in ((0.44, True, True, False), (None, True, False, False),
                                                (1.0, False, False, False), (1.0, True, True, True)):
            self.assertFalse(kl.askable(share, evidenced=evidenced, keyed=keyed, chance=chance, enough=0.95),
                             (share, evidenced, keyed, chance))

    def _with_link(self, **fields: Any) -> str:
        import dataclasses

        from autorag.ui.server import _text

        data = self.data()
        link = "link:legs.trip_id>trips.id"
        data["entries"][link] = dataclasses.replace(data["entries"][link], **fields)
        return html.unescape(uv.page(data, lambda key, **values: _text(self.world.svc, key, **values), ""))

    def test_a_doubtful_link_is_a_perhaps_and_an_unlikely_one_is_only_folded(self) -> None:
        page = self._with_link(state=kl.DOUBTFUL)
        self.assertIn("Perhaps: Each leg belongs to one trip.", page)
        page = self._with_link(state=kl.DOUBTFUL, unlikely=True)
        self.assertNotIn("Perhaps:", page)
        self.assertIn("Unlikely links (1)", page)
        self.assertEqual(page.count("Each leg belongs to one trip."), 1)

    def test_no_total_is_shown_on_a_name_alone_and_a_product_needs_the_yes(self) -> None:
        data = self.data()
        for item in (i for d in data["doubts"] for i in d.get("items", ())):
            entry = data["entries"][item["subject"]]
            if entry.kind == gm.PRODUCT:
                self.assertFalse(item["click"], entry.id)  # price times quantity is never used before the Yes
            if item["click"]:
                self.assertIn(entry.basis, ("both", "declared"), entry.id)

    def test_a_share_of_one_is_a_rate_and_not_an_amount(self) -> None:
        from autorag.engine import discovery

        settings = gm.Settings.read(self.world.svc)
        info = discovery.ColumnInfo(name="discount", type_name="REAL", nullable=False, ordinal=1, share_of_one=True,
                                    distinct_count=5)
        self.assertEqual(gm._role("discount", info, settings, False, False), gm.R_PRICE)  # noqa: SLF001
        money = info.model_copy(update={"share_of_one": False})
        self.assertEqual(gm._role("discount", money, settings, False, False), gm.R_AMOUNT)  # noqa: SLF001

    def test_a_rate_is_known_from_a_real_build_and_latest_value_is_only_said_of_a_stock(self) -> None:
        import sqlite3

        with sqlite3.connect(self.world.db) as conn:
            conn.execute("ALTER TABLE trips ADD COLUMN discount REAL")
            conn.execute("UPDATE trips SET discount = (id % 5) * 0.05")
        self.world.build()
        self.assertEqual(self.entry("trips.discount").role, gm.R_PRICE)
        self.assertNotIn(gm.OP_SUM, dict(self.entry("trips.discount").operations))
        self.assertNotIn("Latest value:", self.page())

    def test_the_card_says_one_row_is_one_and_counts_personal_columns_in_one_line(self) -> None:
        import dataclasses

        from autorag.ui.server import _text

        data = self.data()
        for ident in ("trips.rating", "trips.freight"):
            data["entries"][ident] = dataclasses.replace(data["entries"][ident], role=gm.R_PERSONAL, operations=(),
                                                         automatic=())
        page = uv.page(data, lambda key, **values: _text(self.world.svc, key, **values), "")
        self.assertIn("2 personal columns, protected", page)
        self.assertIn("One row is one trip", page)


class TakeBackAndNewTest(_Case):
    """run-layer L6c: every decision can be taken back, and what an update brought is listed."""

    def take_back(self, kind: str, subject: str) -> str:
        return up.take_back(self.admin, "admin", kind, subject, str(self.data()["generation"]))

    def shape(self) -> dict[str, Any]:
        return {e.id: (e.state, tuple(e.ready), tuple(e.click), tuple(e.needs_yes), e.row, e.meaning, sorted(e.names), e.date)
                for e in self.data()["entries"].values()}

    def test_every_decision_of_the_page_returns_to_the_automatic_state(self) -> None:
        before, doubts = self.shape(), [d["key"] for d in self.data()["doubts"]]
        self.assertEqual(self.data()["taken"], [])
        product = next(d for d in self.data()["doubts"] if d["cause"] == "sums"
                       and any("*" in i["subject"] for i in d.get("items", (d,))))
        self.assertEqual(self.yes(product), "saved")
        self.assertEqual(self.change("link:legs.trip_id>trips.id", choice="reject"), "saved")
        self.assertEqual(self.change("trips", meaning="Every run.", row="run", names="runs", date="trip_date"), "saved")
        self.assertEqual(self.change("trips.freight", choice="hidden"), "saved")
        found = self.data()["taken"]
        self.assertEqual({d["kind"] for d in found},
                         {gm.Q_MEASURE, am.Q_LINK, kl.Q_ROW, kl.Q_MEANING, am.Q_NAME, am.Q_TIME})
        self.assertIn("Take back", self.page())
        self.assertNotIn("UI-UNDERSTOOD", self.page())
        for one in found:
            self.assertEqual(self.take_back(one["kind"], one["subject"]), "saved", one)
        self.assertEqual(self.data()["taken"], [])
        self.assertEqual(self.shape(), before)
        self.assertEqual([d["key"] for d in self.data()["doubts"]], doubts)
        self.assertEqual(self.take_back(am.Q_LINK, "nothing"), "UI-LINKS-CHANGED")

    def test_a_column_the_admin_had_opened_is_closed_again(self) -> None:
        from autorag.engine import source_review as sr

        def columns() -> dict[str, str]:
            with self.world.store.reader_for(self.world.store.active_generation()) as reader:
                return dict(sr.accepted(reader.read_items(), trm.SRC).get("columns") or {})

        before = columns()
        self.admin._accept_column("tolls.currency")  # noqa: SLF001 - what "use" does for a column hidden for few values
        self.assertNotEqual(columns(), before)
        self.assertEqual(self.change("tolls.currency", choice="hidden"), "saved")
        self.assertEqual(self.take_back(gm.Q_MEASURE, "tolls.currency"), "saved")
        self.assertEqual(columns(), before)

    def test_new_since_lists_what_an_update_brought_and_nothing_else(self) -> None:
        from autorag.engine import knowledge_build as kb
        from autorag.engine import layer_changes as lc

        self.assertNotIn("New since", self.page())
        kb.republish(self.world.store, self.world.store.active_generation(), add_items=[
            lc._item(place, {"on": on, "why": why, "stale": [["measure", place]], "open": False})  # noqa: SLF001
            for place, on, why in (("trips.freight", "2026-12-20", lc.TYPE), ("trips.old_one", "2026-12-21", lc.GONE),
                                   ("nowhere.x", "2026-12-21", lc.NEW))])
        self.assertEqual([(e["why"], e["column"]) for e in self.data()["new"]], [("gone", ""), ("type", "freight")])
        page = self.page()
        self.assertIn("New since 2026-12-20 (2)", page)
        self.assertIn('href="/admin/understood?open=trips.freight#e-trips-freight"', page)
        self.assertIn("a column of trips", page)
        self.assertNotIn("old_one", page)
        self.assertLess(page.index("New since"), page.index('data-doubt="'))

    def test_protected_changes_are_one_neutral_entry_per_table(self) -> None:
        from autorag.engine import knowledge_build as kb
        from autorag.engine import layer_changes as lc

        items = [lc._item(place, {"on": "2026-12-22", "why": why, "stale": [["measure", place]], "open": False})  # noqa: SLF001
                 for place, why in (("trips.secret_new", lc.NEW), ("trips.secret_changed", lc.TYPE),
                                    ("trips.secret_gone", lc.GONE), ("routes.secret_new", lc.NEW))]
        kb.republish(self.world.store, self.world.store.active_generation(), add_items=items,
                     add_files={kb.HIDDEN_NAMES_FILE: b'["secret_new", "secret_changed", "secret_gone"]'})
        found = lc.new_since(items, ("secret_new", "secret_changed", "secret_gone"))  # the page alone, on named entries
        self.assertEqual([(one["why"], one["table"], one["count"]) for one in found],
                         [("protected", "trips", 3), ("protected", "routes", 1)])
        self.assertNotIn("secret", repr(found))
        page = self.page()
        self.assertIn("3 protected columns changed in trips", page)
        self.assertNotIn("secret", page)

    def test_a_protected_column_is_never_stored_by_name(self) -> None:
        from autorag.engine import generated_measures as gm
        from autorag.engine import answer_model as am
        from autorag.engine import layer_changes as lc

        def entry(place: str, why: str, stale: list) -> Any:
            return lc._item(place, {"on": "2026-12-22", "why": why, "stale": stale, "open": False})  # noqa: SLF001

        decision = am.Confirmation(gm.Q_MEASURE, "trips.secret_changed", gm.WITHDRAWN + "-not")
        old = [entry("trips.secret_new", lc.NEW, []), entry("trips.freight", lc.NEW, []),
               entry("trips.secret_changed", lc.TYPE, [[decision.kind, decision.subject]]), entry("trips.secret_gone", lc.GONE, [])]
        stored = lc.neutral(old, [], {"secret_new", "secret_changed", "secret_gone"}, [])
        self.assertEqual(sorted(i.subject for i in stored), ["protected:trips", "trips.freight"])
        self.assertNotIn("secret", json.dumps([[i.subject, i.scope, i.content] for i in stored]))
        self.assertNotIn(decision.subject, [c.subject for c in lc.hold([decision], stored) if c.choice == decision.choice])
        later = lc.neutral(stored, [], {"freight"}, [])  # a column that BECOMES protected loses its named entry
        self.assertEqual([i.subject for i in later], ["protected:trips"])
        self.assertEqual([(one["why"], one["count"]) for one in lc.new_since(later)], [("protected", 4)])

    def test_new_column_status_is_rendered_from_active_generation(self) -> None:
        from autorag.engine import knowledge_build as kb
        from autorag.engine import layer_changes as lc

        kb.republish(self.world.store, self.world.store.active_generation(), add_items=[
            lc._item("trips.freight", {"on": "2026-12-22", "why": lc.NEW, "stale": [], "open": False})])  # noqa: SLF001
        found = self.data()["new"]
        self.assertIn(("new", "freight"), [(one["why"], one["column"]) for one in found])
        self.assertIn("freight", self.page())
        data = self.data()
        with mock.patch.object(app_main.AdminKnowledge, "_may_see", return_value=True):
            data = self.data()
        data["entries"].pop("trips.freight", None)
        with self.world.store.reader_for(self.world.store.active_generation()) as reader:
            stored = reader.read_items()
        found = lc.new_since(stored, kb.read_hidden_names(self.world.store, self.world.store.active_generation()))
        self.assertIn(("new", "freight"), [(one["why"], one["column"]) for one in up._new(data, found, {"trips"})])  # noqa: SLF001

    def test_a_column_an_update_added_is_listed_after_a_take_back(self) -> None:
        """The way of scripts/layer/page_proof.py without a browser: Yes, take back, new column, update, the page. The admin
        of this test has no right to any column, as in the started app."""
        from autorag.engine import layer_changes as lc
        from autorag.engine.app_update import create_update_service

        world = self.world
        doubt = self.data()["doubts"][0]
        self.assertEqual(self.yes(doubt), "saved")
        taken = self.data()["taken"][0]
        up.take_back(self.admin, "admin", taken["kind"], taken["subject"], str(self.data()["generation"]))
        with contextlib.closing(sqlite3.connect(world.db)) as conn, conn:
            conn.execute("ALTER TABLE trips ADD COLUMN tip_amount DECIMAL(8,2)")
            conn.execute("UPDATE trips SET tip_amount = 1.5")
        service = create_update_service(store=world.store, source=world.source, pack={}, config_service=world.svc,
                                        audit=world.audit)
        self.addCleanup(service.stop)
        self.assertTrue(service.supervisor.run_now("by_hand"), service.scheduler.list_runs()[:1])
        with world.store.reader_for(world.store.active_generation()) as reader:
            stored = lc.of(reader.read_items())
        self.assertEqual(stored["trips.tip_amount"]["why"], lc.NEW)  # 1: the stored status
        self.assertIn(("new", "tip_amount"), [(one["why"], one.get("column")) for one in self.data()["new"]])  # 2: the data
        found = self.page()  # 3: the page
        self.assertIn("tip amount", found[found.index('class="u-new'):])

    def test_protected_columns_are_hidden_and_not_waiting(self) -> None:
        import types

        from autorag.ui import columns_view as cv

        def entry(kind: str, certainty: str, proposal: str = "", choice: str = "") -> dict[str, Any]:
            return {"choice": choice, "proposal": types.SimpleNamespace(
                kind=kind, certainty=certainty, proposal=proposal, decision="")}

        entries = [entry(gm.P_PERSONAL, gm.CLEAR), entry(gm.P_GROUP, gm.CLEAR, gm.USE), entry(gm.P_PRODUCT, "doubtful"),
                   entry(gm.P_OTHER, "doubtful"),  # not asked: "not used" answers safely
                   entry(gm.P_GROUP, gm.CLEAR, gm.USE, choice=gm.USE)]
        self.assertEqual(cv.counts(entries), (1, 1, 2))


class TakeBackAndStoredValuesTest(unittest.TestCase):
    """run-layer L6d: closing works at once; what comes back is read live until the next Build stores it again."""

    def setUp(self) -> None:
        self.world, self.auth = rs._ready(self)  # noqa: SLF001 - customers.region with stored values

    def admin(self) -> Any:
        return app_main.AdminKnowledge(self.world.store, rs.SRC, self.world.svc)

    def take_back(self, subject: str) -> None:
        generation = str(self.world.store.active_generation())
        with mock.patch.object(app_main.AdminKnowledge, "_may_see", return_value=True):
            self.assertEqual(up.take_back(self.admin(), "admin", gm.Q_MEASURE, subject, generation), "saved")

    def choose(self, subject: str, choice: str) -> None:
        self.assertEqual(self.admin().choose(subject, choice, by="admin", name="", words=(), time_column=""), "saved")

    def members(self) -> set[str]:
        return self.world.members(self.world.engine(self.auth), "ann")

    def answer(self, question: str) -> Any:
        return self.world.engine(self.auth).answer(question, "ann")

    def west(self) -> Any:
        return self.answer("What is the total amount in orders for region West?")

    def test_a_column_kept_hidden_and_taken_back(self) -> None:
        gm.confirm_one(self.world.store, self.world.model(), "orders.amount", gm.SUM, by="admin", audit=self.world.audit,
                       config_service=self.world.svc)
        expected = trm._number(self, self.west())  # noqa: SLF001
        self.choose("customers.region", gm.HIDDEN)
        self.assertNotIn(b"West", self.world.every_value_file())
        self.assertIsNotNone(self.west().message_id)
        self.take_back("customers.region")
        self.assertEqual(trm._number(self, self.west()), expected)  # noqa: SLF001 - at once, read from the source
        self.world.build()
        self.assertIn(b"West", self.world.every_value_file())  # and stored again
        self.assertEqual(trm._number(self, self.west()), expected)  # noqa: SLF001

    def test_an_opened_column_taken_back_is_closed_at_once(self) -> None:
        with sqlite3.connect(self.world.db) as conn:  # "weight" is a word for one person: protected until the admin opens it
            conn.execute("ALTER TABLE customers ADD COLUMN weight_class TEXT")
            conn.execute("UPDATE customers SET weight_class = CASE WHEN id % 2 = 0 THEN 'Zulufeather' ELSE 'Zuluheavy' END")
        self.world.build()
        self.assertNotIn(b"Zulufeather", self.world.every_value_file())
        question = "What is the total amount in orders for weight class Zulufeather?"
        gm.confirm_one(self.world.store, self.world.model(), "orders.amount", gm.SUM, by="admin", audit=self.world.audit,
                       config_service=self.world.svc)
        self.assertIsNotNone(self.answer(question).message_id)
        self.choose("customers.weight_class", gm.USE)
        self.world.build()
        expected = trm._number(self, self.answer(question))  # noqa: SLF001
        self.assertIn("weight", self.catalogue())
        answers = app_main.Answers(None, "UI-SOURCE-NOT-CONNECTED")
        entry = mock.Mock(store=self.world.store)
        shown = app_main._Release((), (f"{rs.SRC}/customers/weight_class",), None, (None, None), None,  # noqa: SLF001
                                  kept=answers._kept(entry))  # noqa: SLF001 - a reply of the history that read the column
        self.assertFalse(answers._uses_hidden(shown, entry))  # noqa: SLF001
        self.take_back("customers.weight_class")
        self.assertTrue(answers._uses_hidden(shown, entry))  # noqa: SLF001 - the stored history
        self.assertNotIn(b"Zulufeather", self.world.every_value_file())  # the stored values, at once
        out = self.answer(question)
        self.assertIsNotNone(out.message_id, out)  # answers
        self.assertNotIn(str(int(expected)), f"{out.text}{out.message}")
        self.assertNotIn("Zulufeather", self.members())  # choices
        self.assertNotIn("weight", self.catalogue())  # the list the AI gets
        self.world.build()
        self.assertNotIn(b"Zulufeather", self.world.every_value_file())

    def catalogue(self) -> str:
        found = self.world.engine(self.auth)._catalogue_for(self.world.store.active_generation())  # noqa: SLF001
        return repr((found.metrics, getattr(found, "model", None) and found.model.dimensions))
