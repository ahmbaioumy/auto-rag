"""N8 user-facing refusal reasons and permission-aware measure suggestions."""

from __future__ import annotations

import unittest

from autorag.engine import answer_engine as ae
from autorag.engine import metric_builder as mb
from autorag.engine import policy_gate as pg
from autorag.tests.test_g4_engine import World


class PlainRefusalTests(unittest.TestCase):
    def test_today_empty_uses_latest_visible_day_for_demo_question(self) -> None:
        sales = mb.MetricSpec("SALES", "v", "SUM(answered)", None, ("sales",), "count", "Total sales")
        world = World(self, extra_metrics=(sales,))
        answer = world.ask("What is total sales today?")
        self.assertEqual(answer.message_id, ae.MSG_NO_DATA)
        self.assertIn("today", answer.message.casefold())
        notes = " ".join(answer.note_texts)  # J7: the latest day once, in the shown date form, in the note
        self.assertEqual(f"{answer.message} {notes}".count("3 December 2026"), 1, (answer.message, notes))
        self.assertNotIn("2026-12-03", f"{answer.message} {notes}")
        denied = world.engine.answer("What is total sales today?", "eve")
        self.assertNotIn("2026-12-03", denied.message)
        self.assertNotIn("3 December 2026", f"{denied.message} {' '.join(denied.note_texts)}")

    def test_multiple_periods_have_a_specific_reason_before_query(self) -> None:
        world = World(self)
        answer = world.ask("What was AHT in November and December?")
        self.assertEqual(answer.message_id, "MSG-SEM-27")
        self.assertIn("one period at a time", answer.message)
        self.assertEqual((world.sql, world.cache_calls), ([], []))

    def test_why_question_has_a_specific_reason_but_unknown_question_does_not(self) -> None:
        world = World(self)
        answer = world.ask("Why was AHT lower in December?")
        self.assertEqual(answer.message_id, "MSG-SEM-28")
        self.assertIn("number for each period", answer.message)
        self.assertEqual((world.sql, world.cache_calls), ([], []))
        failed_number = world.ask("Why was AHT 20?")
        self.assertEqual(failed_number.message_id, "MSG-SEM-01")
        unclear = world.ask("Why was invisible sales lower?")
        self.assertEqual(unclear.message_id, ae.MSG_NOTHING_FOUND)
        self.assertNotEqual(unclear.message_id, "MSG-SEM-28")

    def test_n10_i_why_anywhere_as_a_question_word_is_a_why_question(self) -> None:
        # Sol: only a LEADING why was recognised; "Please tell me why ..." went on as a normal question (a number or a compare
        # refusal instead of the why reason)
        world = World(self)
        for question in ("Please tell me why AHT was lower in December?",
                         "Please tell me why AHT was lower in November and December?",
                         "Can you explain why AHT was lower in December?"):
            answer = world.ask(question)
            self.assertEqual(answer.message_id, "MSG-SEM-28", question)
        self.assertEqual((world.sql, world.cache_calls), ([], []))
        # not a question word: a measure whose name only contains the letters is not a why question
        self.assertNotEqual(world.ask("What is AHT in December?").message_id, "MSG-SEM-28")

    def test_unknown_and_forbidden_measure_share_generic_text_and_visible_only_list(self) -> None:
        world = World(self)
        forbidden = world.engine.answer("What is AHT?", "eve")
        unknown = world.engine.answer("What is a madeup measure?", "eve")
        self.assertEqual(forbidden.message_id, unknown.message_id)
        self.assertEqual(forbidden.message, unknown.message)
        self.assertIn("I don't know a figure for this.", forbidden.message)
        self.assertNotIn("AHT", forbidden.message)
        self.assertNotIn("AHT", str(world.events()[-1]))

    def test_unknown_measure_suggests_only_visible_catalogue_names(self) -> None:
        world = World(self)
        answer = world.ask("What is ahts?")
        self.assertEqual(answer.message_id, ae.MSG_NOTHING_FOUND)
        self.assertIn("Average handle time", answer.message)
        self.assertIn("QA score", answer.message)
        unknown = world.ask("What is sales?")
        self.assertEqual(unknown.message_id, ae.MSG_NOTHING_FOUND)
        self.assertIn("I don't know a figure for this.", unknown.message)

    def test_suggestion_count_uses_the_configured_setting(self) -> None:
        extras = tuple(mb.MetricSpec(f"EXTRA_{index}", "v", "SUM(answered)", None, (f"extra metric {index}",), "count",
                                     f"Extra metric {index}") for index in range(4))
        world = World(self, extra_metrics=extras)
        answer = world.ask("What is ahts?")
        suggestions = answer.message.split(": ", 1)[1].rstrip(".").split(", ")
        self.assertEqual(len(suggestions), world.engine._service.engine_setting("answer", "suggested_measure_limit"))

    def test_measure_with_zero_visible_rows_is_not_suggested(self) -> None:
        world = World(self)
        world.policy.change(row_rules=(pg.RowRule("analyst", "src/obs", pg.Effect.ALLOW,
                                                  (pg.Condition("team", ("Tier9",)),)),))
        answer = world.ask("What is an unknown measure?")
        self.assertEqual(answer.message_id, ae.MSG_NOTHING_FOUND)
        self.assertEqual(answer.message, "I don't know a figure for this.")


if __name__ == "__main__":
    unittest.main()
