"""meanings31 (WP4): what a person said Yes to is kept for that person; everyone gets it only after an admin published it.

RED FIRST (on bb4622fe): nothing is kept, there are no suggested questions, and no page to forget a word. A saved meaning
must never outlive the right to its column, never carry a number, and never stand against a new Build.
Five invented databases; two people with different rights."""

from __future__ import annotations

import functools
import html
import json
import re
import sqlite3
import unittest
from decimal import Decimal
from typing import Any
from unittest import mock

from autorag.engine import meanings
from autorag.engine import policy_gate as pg
from autorag.engine.rights import AuthPolicySource
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_catalog as trc
from autorag.tests import test_run_measures as trm
from autorag.ui import understood_pages as up
from autorag.ui import understood_view as uv
from autorag.ui.server import _text
from autorag import app_main

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = tr.tearDownModule  # noqa: N816

QUESTION = "How many invoices were billed in Canada?"
TAKINGS = "What are the total takings?"


def _billing(case: unittest.TestCase) -> Any:
    world = trm._World(case)  # noqa: SLF001
    world.db = trc._billing(world.root / "billing.sqlite", "")  # noqa: SLF001
    world.svc = trm._service(world.db)  # noqa: SLF001
    world.cfg, world.hidden = world.svc.load(), ()
    return world


class _Case(unittest.TestCase):
    def setUp(self) -> None:
        self.world = _billing(self)
        self.auth = tr._auth(self)  # noqa: SLF001
        self.auth.grant_resource("analyst", [trm.SRC])  # ann: everything
        self.auth.grant_resource("viewer", [trm.SRC])  # bob: everything, until a test takes a column away
        self.world.build()
        self.engine = self.world.engine(self.auth)
        self.way = self.engine._plan_way  # noqa: SLF001
        self.store = self.engine._meanings  # noqa: SLF001

    def ask(self, question: str, who: str = "ann") -> Any:
        return self.engine.answer(question, who, conversation_id=who)

    def close_total(self, role: str = "viewer") -> None:
        self.auth.grant_resource(role, [f"{trm.SRC}/invoices/total"], deny_rule=True)

    def publish(self, question: str = "", wording: str = "", choice: str = "yes") -> str:
        drafts = self.way.pairs("ann")["drafts"]
        draft = next(d for d in drafts if d["form"]["operation"] == "sum" and not d["form"]["split"])
        return self.way.decide_pair("ann", draft["key"], choice, wording or question)

    def number(self, out: Any) -> None:
        self.assertIsNone(out.message_id, out.message)
        self.assertFalse(out.choices, out.message)
        self.assertIn("2745", out.text)

    def no_number(self, out: Any) -> None:
        self.assertNotIn("2745", out.text + (out.message or "") + " ".join(out.note_texts))


class TheYes(_Case):
    def test_the_yes_is_kept_for_that_person_without_any_number(self) -> None:
        card = self.ask(QUESTION)
        self.assertTrue(card.choices, card.message)
        self.assertEqual(self.store.own("ann"), [])  # nothing before the Yes
        self.assertIn("20", self.ask(card.choices[0].value).text)
        rows = self.store.own("ann")
        self.assertEqual([(r["kind"], r["phrase"], r["status"]) for r in rows],
                         [("reading", meanings.normal(QUESTION), "personal")], rows)
        self.assertNotIn("20", json.dumps(rows[0]["target"]))
        self.assertEqual(self.store.own("bob"), [])
        again = self.ask(QUESTION)
        self.assertTrue(again.choices, again.text)  # the person's own reading always gives a card
        self.assertIn("20", self.ask(again.choices[0].value).text)

    def test_a_saved_word_leads_to_a_card_and_only_for_its_owner(self) -> None:
        self.assertFalse(self.ask(TAKINGS).choices)
        self.way._learn(TAKINGS, {"operation": "sum", "column": "invoices.total", "filters": [], "split": [], "year": 0,  # noqa: SLF001
                                  "month": 0, "top": 0}, {"takings": "invoices.total"}, "ann")
        other = "Show me the total takings for 2025"
        card = self.ask(other)
        self.assertTrue(card.choices, card.message)
        self.assertIn("takings", card.message)
        self.number(self.ask(card.choices[0].value))
        self.assertFalse(self.ask(other, "bob").choices)

    def test_a_condition_or_a_number_is_never_saved_as_a_word(self) -> None:
        for word in ("not", "cancelled", "top 5", "2025"):
            self.way._learn(TAKINGS, {"operation": "sum", "column": "invoices.total", "filters": [], "split": [],  # noqa: SLF001
                                      "year": 0, "month": 0, "top": 0}, {word: "invoices.total"}, "ann")
        self.assertEqual([r["kind"] for r in self.store.own("ann")], ["reading"])

    def test_forget_is_only_for_the_persons_own_word(self) -> None:
        self.ask(self.ask(QUESTION).choices[0].value)
        ident = self.store.own("ann")[0]["id"]
        self.assertFalse(self.way.forget("bob", ident))
        self.assertEqual([r["state"] for r in self.way.saved("ann")], ["in_use"])
        self.assertTrue(self.way.forget("ann", ident))
        self.assertEqual(self.way.saved("ann"), [])


class SetupChecksDoNotLearn(_Case):
    def test_setup_connection_and_chosen_reading_leave_real_meanings_pending_and_server_history_unchanged(self) -> None:
        from decimal import Decimal
        import html
        import re
        from types import SimpleNamespace
        import asyncio
        import httpx
        from autorag.engine.flow_checks import FlowChecks
        from autorag.engine.publish_state import PublishState
        from autorag.tests.test_web_ui import Auth, Config, Sessions
        from autorag.ui.server import create_app

        class LiveAnswers:
            def ask(_self, principal_id: str, conversation_id: str, question: str, *, learn: bool = True) -> Any:
                return self.engine.answer(question, "ann", conversation_id=conversation_id, learn=learn)

        class Readiness:
            def engine_setting(_self, _section: str, key: str) -> int:
                return {"benchmark_question_count": 3}[key]

            @staticmethod
            def get_message(key: str, **values: Any) -> str:
                text = {"UI-FLOW-TABLE-QUESTION": "How many rows are in {table}?",
                        "UI-FLOW-READER-AI": "AI read", "UI-FLOW-READER-APP": "App read"}.get(key, key)
                return text.format(**values)

        knowledge = SimpleNamespace(columns=lambda _principal: {
            "tables": [("invoices", [])], "table_sizes": [("invoices", 20)]})
        model = SimpleNamespace(snapshot=lambda: {"selected": {"source": "local", "model_file": "ready.gguf"}},
                                test_choice=lambda **_values: True)
        before = self.store.own("ann")
        state = PublishState(self.world.root / "setup-publish.json")
        api = LiveAnswers()
        checks = FlowChecks(Readiness(), api, lambda: knowledge, state, model)
        auth, sessions = Auth(), Sessions()
        auth.admin = True
        app = create_app(Config(), auth, sessions, api, publish_state=state)
        app.state.bound_port = 8000
        app.state.flow_checks = checks
        headers = {"Host": "127.0.0.1:8000", "Origin": "http://127.0.0.1:8000"}
        async def exercise_routes() -> tuple[str, str]:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000",
                                         follow_redirects=False) as client:
                await client.get("/login", headers=headers)
                await client.post("/login", data={"username": "alice", "password": "correct password",
                                                  "csrf_token": client.cookies["csrf"]}, headers=headers)
                connection = await client.post("/admin/setup/check",
                                                data={"csrf_token": client.cookies["csrf"]}, headers=headers)
                self.assertEqual(connection.status_code, 200, connection.text)
                offered = await client.post("/admin/setup/own-number", data={"csrf_token": client.cookies["csrf"],
                    "question": QUESTION, "known_number": "20", "unit": "invoices"}, headers=headers)
                self.assertIn("Which one do you mean?", offered.text)
                selected = html.unescape(re.search(r'name="reading_question" value="([^"]+)"', offered.text).group(1))
                result = await client.post("/admin/setup/own-number", data={"csrf_token": client.cookies["csrf"],
                    "question": QUESTION, "known_number": "20", "unit": "invoices", "reading_question": selected},
                    headers=headers)
                return result.text, result.status_code

        result_text, result_status = asyncio.run(exercise_routes())
        self.assertEqual(result_status, 200, result_text)
        self.assertEqual(self.store.own("ann"), before)
        self.assertNotIn(("ann", ""), self.way._pending)  # noqa: SLF001
        self.assertFalse(any(not conversation for _principal, conversation in self.way._pending))  # noqa: SLF001
        self.assertEqual(app.state.history.for_principal("alice"), [])


class TheLeadingAi(_Case):
    """join11: a meaning confirmed in the AI-led chat is saved and used the next time (the model here never answers)."""

    def test_the_yes_in_the_ai_led_chat_is_saved_and_used(self) -> None:
        original = self.world.svc.engine_setting
        self.world.svc.engine_setting = lambda section, key: ("on" if (section, key) == ("answer", "dialog_way")
                                                             else original(section, key))

        class Silent:
            def enabled(self) -> bool:
                return True

            def ready_adapter(self) -> object:
                return object()

            def count_tokens(self, text: str) -> int:
                return len(text) // 4

            def has_read(self, text: str) -> bool:
                return True

            def plan_form(self, *args: Any, **kwargs: Any) -> None:
                return None

        def say(text: str) -> Any:
            return self.engine.answer(text, "ann", conversation_id="ann", ai=Silent())

        self.assertTrue(self.engine._dialog_way.on())  # noqa: SLF001
        card = say(QUESTION)
        self.assertTrue(card.choices, card.message)
        self.assertIn("20", say(card.choices[0].value).text)
        self.assertEqual([(r["kind"], r["phrase"]) for r in self.store.own("ann")],
                         [("reading", meanings.normal(QUESTION))])
        again = say(QUESTION)
        self.assertTrue(again.choices, again.text)
        self.assertIn("20", say(again.choices[0].value).text)


class Rights(_Case):
    def word(self, who: str = "bob") -> None:
        self.way._learn(TAKINGS, {"operation": "sum", "column": "invoices.total", "filters": [], "split": [], "year": 0,  # noqa: SLF001
                                  "month": 0, "top": 0}, {"takings": "invoices.total"}, who)

    def test_a_right_taken_away_after_saving_ends_the_meaning(self) -> None:
        self.word()
        self.close_total()
        for question in (TAKINGS, "Show me the total takings"):
            out = self.ask(question, "bob")
            self.assertFalse(out.choices, out.message)
            self.no_number(out)
            self.assertNotIn("invoices.total", out.message or "")
        self.assertEqual((self.way.saved("bob"), self.way.unseen("bob")), ([], 2))

    def test_a_published_pair_answers_who_may_see_it_and_nobody_else(self) -> None:
        self.assertEqual(self.publish("What is the total of all invoices?"), "saved")
        self.close_total()
        self.number(self.ask("what is  the total of all invoices"))
        out = self.ask("What is the total of all invoices?", "bob")
        self.assertFalse(out.choices, out.message)
        self.no_number(out)

    def test_another_question_is_no_exact_match(self) -> None:
        self.assertEqual(self.publish("What is the total of all invoices?"), "saved")
        out = self.ask("What is the total of all invoices in Peru?")
        self.assertNotIn("2745", out.text)

    def test_a_phrase_that_names_a_closed_column_reads_like_an_invented_one(self) -> None:
        self.word("ann")
        self.assertEqual(self.way.share("ann", next(r["id"] for r in self.store.own("ann") if r["kind"] == "word")), "saved")
        self.close_total()
        said = []
        for name in ("takings", "zorbles"):
            out = self.ask(f"What are the total {name}?", "bob")
            said.append((out.message_id, (out.message or out.text).replace(name, "<name>"), len(out.choices)))
        self.assertEqual(said[0], said[1])

    def test_nobody_publishes_what_they_may_not_see(self) -> None:
        self.word("ann")
        drafts = [d for d in self.way.pairs("ann")["drafts"] if d["form"]["column"] == "invoices.total"]
        self.close_total()
        self.assertEqual(self.way.decide_pair("bob", drafts[0]["key"], "yes", ""), "MEAN-GONE")
        ident = next(r["id"] for r in self.store.own("ann") if r["kind"] == "word")
        self.assertEqual(self.way.share("bob", ident), "MEAN-GONE")
        self.assertNotIn("invoices.total", str(self.way.pairs("bob")))


class TwoMeanings(_Case):
    def test_a_phrase_that_means_two_things_offers_both(self) -> None:
        plain = {"filters": [], "split": [], "year": 0, "month": 0, "top": 0}
        self.way._learn("q one", {"operation": "sum", "column": "invoices.total", **plain},  # noqa: SLF001
                        {"takings": "invoices.total"}, "ann")
        self.assertEqual(self.way.share("ann", self.store.own("ann")[-1]["id"]), "saved")
        self.way._learn("q two", {"operation": "rows", "column": "invoices", **plain}, {"takings": "invoices"}, "ann")  # noqa: SLF001
        card = self.ask("What is the number of takings?")
        self.assertTrue(card.choices, card.message)
        rows = [r for r in self.store.for_person("ann") if r["phrase"] == "takings"]
        self.assertEqual(len(meanings.readings(rows, 3)), 2)


class ANewBuild(_Case):
    def test_an_unchanged_build_keeps_the_meaning_and_a_changed_one_says_so(self) -> None:
        self.assertEqual(self.publish("What is the total of all invoices?"), "saved")
        self.world.build()
        self.engine = self.world.engine(self.auth)
        self.number(self.ask("What is the total of all invoices?"))
        with sqlite3.connect(self.world.db) as conn:
            conn.execute("ALTER TABLE invoices RENAME COLUMN total TO gross")
        self.world.build()
        self.engine = self.world.engine(self.auth)
        out = self.ask("What is the total of all invoices?")
        self.assertNotIn("2745", out.text)
        # the column is gone: nobody "may see everything in it", so the entry is left out whole
        self.assertEqual(self.engine._plan_way.pairs("ann")["published"], [])  # noqa: SLF001


class Publishing(_Case):
    def test_the_wording_keeps_numbers_months_and_conditions(self) -> None:
        for wording in ("Total of all invoices in 2025", "Total of all invoices last year",
                        "Total of all invoices not in Peru"):
            self.assertEqual(self.publish(wording=wording), "MEAN-WORDING", wording)
        self.assertEqual(self.store.shared(), [])

    def test_no_is_kept_and_the_pair_does_not_come_back(self) -> None:
        before = [d["question"] for d in self.way.pairs("ann")["drafts"]]
        self.assertEqual(self.publish(choice="no"), "saved")
        after = [d["question"] for d in self.way.pairs("ann")["drafts"]]
        self.assertEqual(len(after), len(before) - 1, (before, after))


class Pages(_Case):
    """The suggested questions on the Confirm page ("Your saved words" is checked in test_web_ui)."""

    def test_the_confirm_page_shows_each_pair_with_its_answer(self) -> None:
        data = up.collect(app_main.AdminKnowledge(self.world.store, trm.SRC, self.world.svc), "ann")
        data["pairs"] = self.way.pairs("ann")
        page = uv.page(data, lambda key, **values: _text(self.world.svc, key, **values), "token")
        self.assertTrue(data["pairs"]["drafts"])
        for draft in data["pairs"]["drafts"]:
            self.assertIn(f'data-pair="{draft["key"]}"', page)
            self.assertIn(html.escape(draft["question"]), page)


class OnlyWhatMayBeSeenNow(_Case):
    """Review r31: a saved entry is shown, offered or used only when the person looking may now see everything in it."""

    def card_and_yes(self, who: str = "bob") -> None:
        card = self.ask(QUESTION, who)
        self.assertTrue(card.choices, card.message)
        self.assertIn("20", self.ask(card.choices[0].value, who).text)

    def limit_rows(self) -> None:
        """Bob now sees only the rows of Norway."""
        rule = pg.RowRule("viewer", f"{trm.SRC}/invoices", pg.Effect.ALLOW,
                          (pg.Condition("billing_country", ("Norway",)),))
        patcher = mock.patch.object(trm, "AuthPolicySource", functools.partial(AuthPolicySource, row_rules=(rule,)))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.engine = self.world.engine(self.auth)
        self.way = self.engine._plan_way  # noqa: SLF001

    def gone(self, entries: int) -> None:
        self.assertEqual(self.way.saved("bob"), [])
        self.assertEqual(self.way.unseen("bob"), entries)

    def test_an_admin_without_the_right_sees_nothing_of_a_published_question(self) -> None:
        self.assertEqual(self.publish("What is the payroll of everything?"), "saved")
        self.close_total()
        seen = self.way.pairs("bob")
        self.assertEqual(seen["published"], [])
        self.assertNotIn("payroll", str(seen))
        self.assertEqual(len(self.way.pairs("ann")["published"]), 1)

    def test_a_column_closed_after_the_yes_takes_the_whole_entry(self) -> None:
        self.card_and_yes()
        self.auth.grant_resource("viewer", [f"{trm.SRC}/invoices/billing_country"], deny_rule=True)
        self.gone(1)
        self.assertTrue(self.way.forget_unseen("bob"))
        self.assertEqual(self.store.own("bob"), [])

    def test_a_row_limit_after_the_yes_takes_the_whole_entry(self) -> None:
        self.card_and_yes()
        self.limit_rows()
        self.gone(1)
        self.assertIsNone(self.way.known(QUESTION, "bob", "bob"))

    def test_a_published_value_outside_the_persons_rows_is_left_out(self) -> None:
        self.card_and_yes("ann")
        row = self.store.own("ann")[0]
        self.store.save("", row["phrase"], row["kind"], row["target"], row["version"], status=meanings.PUBLISHED,
                        by="ann", rights=row.get("rights", ""))
        self.assertEqual(len(self.way.pairs("bob")["published"]), 1)
        self.limit_rows()
        self.assertEqual(self.way.pairs("bob")["published"], [])
        self.assertNotIn("canada", str(self.way.pairs("bob")).casefold())

    def test_any_change_of_the_persons_rights_needs_a_new_yes(self) -> None:
        self.card_and_yes()
        self.auth.grant_resource("viewer", [f"{trm.SRC}/something_else"])
        self.gone(1)
        self.card_and_yes()
        self.assertEqual([r["state"] for r in self.way.saved("bob")], ["in_use"])
        self.assertEqual(self.way.unseen("bob"), 0)

    def test_an_entry_saved_without_a_mark_is_not_seen(self) -> None:
        self.card_and_yes()
        with sqlite3.connect(self.store.path) as conn:
            conn.execute("UPDATE meanings SET rights = ''")
        self.gone(1)


class FiveDatabases(unittest.TestCase):
    """Every suggested question, published and asked again, gives the number the database itself gives."""

    def test_pairs_are_right_and_the_clicks_are_few(self) -> None:
        for make in (trc._Haulage, trc._Library, trc._Depots, trc._School, trc._Clinic):  # noqa: SLF001
            with self.subTest(database=make.__name__):
                world = make(self)
                auth = tr._auth(self)  # noqa: SLF001
                auth.grant_resource("analyst", [trm.SRC])
                world.build()
                engine = world.engine(auth)
                way = engine._plan_way  # noqa: SLF001
                data = up.collect(app_main.AdminKnowledge(world.store, trm.SRC, world.svc), "ann")
                self.assertLessEqual(len(data["doubts"]), 10)  # decisions for under 20 tables
                drafts = way.pairs("ann")["drafts"]
                self.assertTrue(drafts)
                for draft in drafts:
                    self.assertEqual(way.decide_pair("ann", draft["key"], "yes", ""), "saved", draft["question"])
                    out = engine.answer(draft["question"], "ann", conversation_id="p")
                    self.assertIsNone(out.message_id, (draft["question"], out.message))
                    self.assertFalse(out.choices, (draft["question"], out.message))
                    self.assertEqual(out.text, engine.calculate(draft["form"], "ann").answer.text, draft["question"])
                    form = draft["form"]
                    if not form["split"] and form["operation"] in ("rows", "sum"):
                        table, _, column = form["column"].partition(".")
                        with sqlite3.connect(world.db) as conn:
                            want = conn.execute(f"SELECT {'SUM(' + column + ')' if column else 'COUNT(*)'} "
                                                f"FROM {table}").fetchone()[0]
                        said = [Decimal(n.replace(",", "")) for n in re.findall(r"-?\d[\d,]*(?:\.\d+)?", out.text)]
                        self.assertIn(Decimal(str(want)), said, (draft["question"], out.text))


if __name__ == "__main__":
    unittest.main()
