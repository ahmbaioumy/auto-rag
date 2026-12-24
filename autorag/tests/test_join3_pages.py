"""WO-join3-c: the number repairs seen where the user sees them. The real engine answers (test world of test_g4_engine), the real
web routes render it (test sign-in of test_web_ui): the number or refusal, its notes under it, and the last counted day. One test
per finding and way of run-num-sol/final.txt; own sums from the rows of the test world (R1 12-02 Tier1: 10 answered, talk 900;
R2 12-03 Tier2: 5 answered, talk 330; today 2026-12-22)."""

from __future__ import annotations

import dataclasses
import datetime as dt
import html
import re
import unittest

from fastapi.testclient import TestClient

from autorag.engine import metric_builder as mb
from autorag.engine import metric_guards as mg
from autorag.engine import policy_gate as pg
from autorag.engine.config import get_message
from autorag.tests import test_g4_engine as te
from autorag.tests import test_web_ui as wt
from autorag.ui.server import create_app

# No socket guard of test_g4_engine here: the web test client needs the local socket pair of its event loop.


class _Answers(wt.Answers):
    def __init__(self, world: te.World) -> None:
        super().__init__()
        self.world = world
        self.out = None

    def ask(self, principal_id: str, conversation_id: str, question: str) -> object:
        self.out = self.world.engine.answer(question, "ann")
        return self.out


class PageTests(unittest.TestCase):
    def _page(self, world: te.World, question: str) -> tuple[str, object]:
        """(the turn card of the real chat page, the engine's answer); every note of the answer stands on the card."""
        answers = _Answers(world)
        app = create_app(wt.Config(), wt.Auth(), wt.Sessions(), answers)
        app.state.bound_port = 8000
        client = TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False)
        origin = {"Host": "127.0.0.1:8000", "Origin": "http://127.0.0.1:8000"}
        signed_in = wt.WebUiTests()  # the sign-in of the web tests, with their test user
        signed_in.client = client
        signed_in.login()
        page = client.post("/ask", data={"question": question, "csrf_token": client.cookies["csrf"]},
                           headers={**origin, "Content-Type": "application/x-www-form-urlencoded", "HX-Request": "true"}).text
        card = html.unescape(page.split("<article>", 1)[1].split("</article>", 1)[0].split("turn-answer", 1)[1])
        for note in answers.out.note_texts:
            self.assertIn(note, card)
            self.assertNotIn("<details", card[:card.index(note)])  # under the number, never only inside a folded block
        return card, answers.out

    def _refused(self, world: te.World, question: str, message_id: str) -> str:
        card, out = self._page(world, question)
        self.assertEqual((out.text, out.message_id), ("", message_id), card)
        self.assertNotIn("number-value", card)
        return card

    def _noted(self, out: object, *kinds: str) -> None:
        found = {note.kind for note in out.answer_notes}
        self.assertTrue(set(kinds) <= found, (kinds, found))
        self.assertTrue(out.note_texts)

    # ---- latest day, latest, breakdown, stock (PM 16:05) ---------------------------------------------------------------------

    def test_latest_day_and_latest_alone_show_that_days_value_with_the_day_named(self) -> None:
        for question in ("What is answered contacts on the latest day?", "What is the latest answered contacts?"):
            card, out = self._page(te.World(self), question)
            self.assertEqual((out.message_id, out.text), (None, "Answered contacts: 5 contacts"), question)
            self.assertIn("3 Dec 2026", card, question)
            self.assertNotRegex(card, r"(?<!\d)4 Dec 2026", question)  # the end of the period is not counted and not shown

    def test_a_breakdown_shows_each_groups_own_sum(self) -> None:
        card, out = self._page(te.World(self), "answered contacts by team")
        self.assertIsNone(out.message_id, card)
        for group, value in (("Tier1", "10"), ("Tier2", "5")):
            self.assertRegex(card, rf"{group}\D{{0,200}}(?<!\d){value}(?!\d)")

    def test_groups_without_a_name_and_new_groups_are_named_in_words(self) -> None:
        rows = (("R3", "2026-12-04", "NewSinceBuild", 7, 700, 1, 1), ("R4", "2026-12-04", "", 9, 900, 1, 1))
        card, out = self._page(te.World(self, rows=rows), "answered contacts by team")
        self.assertIsNone(out.message_id, card)
        for label, value in (("(no group name)", "9"), ("(group not known yet)", "7")):
            self.assertRegex(card, rf"{re.escape(label)}\D{{0,200}}(?<!\d){value}(?!\d)")
        self.assertNotIn("MSG-SEM-2", out.text + card)

    def test_today_without_data_names_the_latest_day_once_in_the_shown_date_form(self) -> None:
        card, out = self._page(te.World(self), "What is answered contacts today?")
        self.assertEqual(out.message_id, "MSG-SEM-15", card)
        self.assertEqual(card.count("3 December 2026"), 1, card)
        self.assertNotIn("2026-12-03", card)

    def test_two_measures_in_a_breakdown_name_measure_and_group(self) -> None:
        card, out = self._page(te.World(self), "answered contacts and QA score by team")
        self.assertIsNone(out.message_id, card)
        for label in ("Answered contacts - Tier1", "QA score - Tier2"):
            self.assertIn(label, card)

    def _balances(self, rows: str) -> te.World:
        world = te.World(self, extra_sql=(*te._BAL_SQL, "INSERT INTO bal VALUES " + rows), extra_tables=("bal",))  # noqa: SLF001
        te._with_balances(world)  # noqa: SLF001
        return world

    def test_a_stock_shows_the_newest_day_only(self) -> None:
        world = self._balances("('A', '2026-12-20', 100), ('B', '2026-12-20', 50), ('A', '2026-12-21', 120), "
                               "('B', '2026-12-21', 60)")
        card, out = self._page(world, "What is the latest balance?")
        self.assertIsNone(out.message_id, card)
        self.assertRegex(out.text, r"^Balance: 180(\.00)?$")
        self.assertIn("21 Dec 2026", card)

    def test_a_stock_with_accounts_missing_on_the_newest_day_is_refused_with_the_reason(self) -> None:
        # n12 F4 (changed expectation): a refusal above answer.stock_missing_refuse_share (0.2): 1 of 2 is refused, and the
        # reason names how many entries are missing (before n12 it gave 55 with the note)
        card = self._refused(self._balances("('A', '2026-12-20', 100), ('B', '2026-12-21', 50), ('B', '2026-12-22', 55)"),
                             "What is the latest balance?", "MSG-SEM-01")
        self.assertIn("1 of 2 items have no entry", card)
        world = self._balances("('A', '2026-12-20', 100), ('C', '2026-12-20', 10), ('B', '2026-12-21', 50), "
                               "('B', '2026-12-22', 55)")
        for question in ("What is the latest balance?", "What is balance on 2026-12-22?"):
            self._refused(world, question, "MSG-SEM-01")

    def test_a_stock_over_several_days_is_never_answered_with_the_last_day_alone(self) -> None:
        rows = "('A', '2026-12-20', 100), ('B', '2026-12-20', 50), ('A', '2026-12-21', 120), ('B', '2026-12-21', 60)"
        for additivity, value in (("semi_additive:first", "150"), ("semi_additive:avg", "165")):  # J1: not 180, the last day
            world = self._balances(rows)
            catalogue = world.engine._catalogue  # noqa: SLF001
            measures = tuple(dataclasses.replace(m, additivity=additivity) if m.id == "balance" else m
                             for m in catalogue.model.measures)
            world.engine._catalogue = dataclasses.replace(catalogue, model=dataclasses.replace(catalogue.model, measures=measures))
            card, out = self._page(world, "What is balance in December 2026?")
            if out.message_id is None:  # right value or refused
                self.assertIn(value, out.text, (additivity, card))
                self.assertNotIn("180", out.text, additivity)
                self.assertNotIn("stock_day", {note.kind for note in out.answer_notes}, additivity)
        card, out = self._page(self._balances(rows), "What is balance by month in December 2026?")
        self.assertEqual(out.text, "", card)

    # ---- periods and empty rows ----------------------------------------------------------------------------------------------

    def test_a_period_that_is_not_over_carries_its_note_and_later_rows_are_not_counted(self) -> None:
        world = te.World(self, rows=(("R3", "2026-12-30", "Tier1", 7, 700, 1, 1),))
        card, out = self._page(world, "What is answered contacts in December 2026?")
        self.assertEqual((out.message_id, out.text), (None, "Answered contacts: 15 contacts"), card)
        self._noted(out, "period_not_over")
        self.assertIn("31 December 2026", card)  # the last day inside the period, never the exclusive end
        self.assertNotRegex(card, r"(?<!\d)1 Jan(uary)? 2027")

    def test_a_period_that_has_not_started_gives_no_number(self) -> None:
        world = te.World(self, rows=(("R3", "2027-01-05", "Tier1", 3, 300, 1, 1),))
        card, out = self._page(world, "What is answered contacts in January 2027?")
        self.assertEqual((out.text, out.message_id), ("", "MSG-SEM-01"), card)
        self._noted(out, "period_in_future")

    def test_empty_values_are_noted_beside_the_number(self) -> None:
        rows = (*((f"R{n}", "2026-12-04", "Tier1", 1, 100, 10, 20) for n in range(3, 33)), ("R99", "2026-12-04", "Tier1", None, 1, 1, 1))
        card, out = self._page(te.World(self, rows=rows), "Give answered contacts")
        self.assertEqual((out.message_id, out.text), (None, "Answered contacts: 45 contacts"), card)
        self._noted(out, "input_empty_rows")

    def test_a_sum_with_many_empty_values_keeps_the_count_beside_it_and_all_empty_is_no_data(self) -> None:
        world = te.World(self, rows=(("R3", "2026-12-04", "Tier1", None, 100, 10, 20),))  # n11 K5: 1 of 3, not a division
        card, out = self._page(world, "Give answered contacts")
        self.assertEqual((out.message_id, out.text), (None, "Answered contacts: 15 contacts"), card)
        self._noted(out, "input_empty_rows")
        world = te.World(self, rows=(("R3", "2026-12-04", "Tier1", None, 100, 10, 20),))
        card, out = self._page(world, "What is answered contacts on 2026-12-04?")
        self.assertEqual((out.text, out.message_id), ("", "MSG-SEM-15"), card)
        self.assertNotIn("number-value", card)

    def test_each_part_of_a_ratio_names_its_own_range(self) -> None:
        world = te.World(self, extra_sql=(*te._GOALS_SQL, "INSERT INTO goals VALUES ('G1', '2026-12-20', 40)"),  # noqa: SLF001
                         extra_tables=("goals",))
        te._with_goals(world)  # noqa: SLF001
        card, out = self._page(world, "What is attainment in December 2026?")
        self._noted(out, "partial_data_range_part")

    # ---- questions that are refused ------------------------------------------------------------------------------------------

    def test_or_is_never_read_as_and(self) -> None:
        self._refused(te.World(self), "What is answered contacts for Tier1 or Tier2?", "MSG-SEM-10")  # two groups of one column: one at a time

    def test_a_filter_that_belongs_to_one_of_two_measures_is_refused(self) -> None:
        self._refused(te.World(self), "What is answered contacts for Tier1 and QA score for Tier2?", "MSG-SEM-10")  # two groups of one column: one at a time

    def _two_columns(self) -> te.World:
        """n12 F5: a second dimension (channel) on the same rows, so two filters stand on two DIFFERENT columns."""
        world = te.World(self, extra_sql=("ALTER TABLE obs ADD COLUMN channel TEXT", "UPDATE obs SET channel = 'Web'"))
        catalogue = world.engine._catalogue  # noqa: SLF001
        model = dataclasses.replace(catalogue.model, dimensions=(
            *catalogue.model.dimensions, mg.Dimension("channel", "obs", "channel", column_type="nvarchar")))
        world.engine._catalogue = dataclasses.replace(  # noqa: SLF001
            catalogue, model=model, members=(*catalogue.members, ("channel", "Web"), ("channel", "Phone")),
            dimension_values=(*catalogue.dimension_values, "Web", "Phone"))
        return world

    def test_n12_f5_or_between_two_columns_is_never_read_as_and(self) -> None:
        # MSG-SEM-41 is raised at one place only (_refuse_unclear_combination, the "or" guard): without that guard "or" between
        # a team and a channel would be read as both filters together (an intersection), or give another id; either turns red
        card = self._refused(self._two_columns(), "What is answered contacts for Tier1 or Web?", "MSG-SEM-41")
        self.assertIn(get_message("MSG-SEM-41"), card)

    def test_n12_f5_a_filter_before_the_second_measure_is_refused(self) -> None:
        # MSG-SEM-42 is raised at one place only (the whose-filter guard): without it Tier1 and Web would both be applied to both
        # measures, or another id would come; either turns red
        card = self._refused(self._two_columns(), "What is answered contacts for Tier1 and QA score for Web?", "MSG-SEM-42")
        self.assertIn(get_message("MSG-SEM-42"), card)

    def test_an_average_of_stored_averages_is_refused(self) -> None:
        world = te.World(self, extra_metrics=(mb.MetricSpec("MEAN", "v", "AVG(talk)", None, ("mean talk",), "seconds", "Mean talk"),))
        catalogue = world.engine._catalogue  # noqa: SLF001
        measures = tuple(dataclasses.replace(m, additivity="non_additive") if m.id == "talk" else m for m in catalogue.model.measures)
        world.engine._catalogue = dataclasses.replace(catalogue, model=dataclasses.replace(catalogue.model, measures=measures))
        self._refused(world, "What is mean talk?", "MSG-SEM-43")

    def test_a_filled_in_total_is_refused(self) -> None:
        filled = mb.MetricSpec("FILLED", "v", "COALESCE(SUM(answered), 0)", None, ("filled contacts",), "contacts", "Filled")
        self._refused(te.World(self, extra_metrics=(filled,)), "What is filled contacts?", "MSG-SEM-44")

    def test_a_why_question_gets_its_own_reason_wherever_why_stands(self) -> None:
        card = self._refused(te.World(self), "Please tell me why answered contacts?", "MSG-SEM-28")
        self.assertIn(get_message("MSG-SEM-28"), card)

    def test_a_forbidden_measure_looks_like_an_unknown_one_on_the_page(self) -> None:
        def world(exists: bool) -> te.World:  # the same question, where the measure is forbidden and where there is none
            # where there is no AHT there is no definition document for it either
            items = None if exists else [te._doc("D-18", "quality", "Quality score is points divided by possible points.",
                                                 "docs/quality/D-18")]
            built = te.World(self, kind="int", items=items)
            built.policy.change(rules=(*built.policy.state.rules, pg.Rule("analyst", "src/obs/talk", pg.Effect.DENY)))
            if not exists:
                catalogue = built.engine._catalogue  # noqa: SLF001
                built.engine._catalogue = dataclasses.replace(  # noqa: SLF001
                    catalogue, metrics=tuple(m for m in catalogue.metrics if m.metric_id != "AHT"))
            return built

        forbidden, _ = self._page(world(True), "What is AHT?")
        missing, _ = self._page(world(False), "What is AHT?")
        self.assertEqual(forbidden, missing)

    def test_n12_f6_a_list_refusal_shown_again_reads_its_fixed_text(self) -> None:
        # demo finding: the "I don't know a figure" refusal with its list of measures (no dependencies, shown once) read "This
        # answer is no longer available under your current access." on the next question and after a reload. Now its fixed
        # catalogue text, never the list, the same before and after a right was taken away; answers with dependencies as before
        from autorag import app_main

        world = te.World(self, rows=(("R3", "2026-12-04", "Tier1", 5, None, 1, 1),))  # talk empty once: AHT refused with notes

        class Real(app_main.Answers):  # the app's real release records, for the world's test user
            def ask(self, principal_id: str, conversation_id: str, question: str) -> object:
                return super().ask("ann", conversation_id, question)

            def can_release(self, principal_id: str, answer: object) -> bool:
                return super().can_release("ann", answer)

            def fixed_text(self, principal_id: str, answer: object) -> object:
                return super().fixed_text("ann", answer)

        answers = Real(world.engine, None, world.gate)
        app = create_app(wt.Config(), wt.Auth(), wt.Sessions(), answers)
        app.state.bound_port = 8000
        client = TestClient(app, base_url="http://127.0.0.1:8000", follow_redirects=False)
        origin = {"Host": "127.0.0.1:8000", "Origin": "http://127.0.0.1:8000"}
        signed_in = wt.WebUiTests()
        signed_in.client = client
        signed_in.login()
        conversation = ""

        def ask(question: str) -> str:
            nonlocal conversation
            page = client.post("/ask", data={"question": question, "csrf_token": client.cookies["csrf"], "conversation_id": conversation},
                               headers={**origin, "Content-Type": "application/x-www-form-urlencoded", "HX-Request": "true"}).text
            conversation = re.search(r'id="conversation-id"[^>]*value="([^"]*)"', page).group(1)
            return page

        def cards(page: str) -> list[str]:
            return [html.unescape(part.split("</article>", 1)[0].split("turn-answer", 1)[1]) for part in page.split("<article>")[1:]]

        first = cards(ask("What is zorble?"))[0]
        self.assertIn("QA score", first)  # the list, shown this once
        ask("What is answered contacts?")
        ask("What is AHT?")
        fixed = get_message("MSG-SEM-31", suggestions="")
        for page in (ask("What is QA score?"), client.get(f"/chat?conversation_id={conversation}").text):
            shown = cards(page)
            self.assertIn(fixed, shown[0])
            self.assertNotIn("QA score", shown[0])
            self.assertNotIn("no longer available", shown[0])
            self.assertIn("20", shown[1])  # the number, as before
            self.assertNotIn("no longer available", shown[2])  # the refusal with notes, as before
        before = cards(client.get(f"/chat?conversation_id={conversation}").text)
        world.policy.change(rules=(*world.policy.state.rules, pg.Rule("analyst", "src/obs/answered", pg.Effect.DENY)))
        after = cards(client.get(f"/chat?conversation_id={conversation}").text)
        self.assertEqual(after[0], before[0])  # the same fixed text: nothing tells that a right changed
        self.assertIn("no longer available", after[1])  # an answer with a number: as today
        self.assertIn("no longer available", after[2])  # a refusal with notes: as F1

    def test_a_waiting_measure_is_not_named_to_a_user_without_rights(self) -> None:
        def world(waiting: bool) -> te.World:
            built = te.World(self)
            if waiting:
                built.engine._catalogue = dataclasses.replace(built.engine._catalogue,  # noqa: SLF001
                                                              pending_terms=(("payroll", "Payroll", ("src/secret",)),))
            return built

        hidden, _ = self._page(world(True), "What is payroll?")
        unknown, _ = self._page(world(False), "What is payroll?")
        self.assertEqual(hidden, unknown)


if __name__ == "__main__":
    unittest.main()
