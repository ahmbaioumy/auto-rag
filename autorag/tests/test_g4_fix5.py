"""Fix 5 audit cases and predeclared ordinary-question expectations."""

from __future__ import annotations

import sqlite3
import unittest

from autorag.engine import answer_engine as ae
from autorag.engine import metric_builder as mb
from autorag.tests.test_g4_engine import World


class Fix5AuditTests(unittest.TestCase):
    def test_period_and_effect_audit_examples_refuse_before_sql_or_cache(self) -> None:
        cases = (
            "What was AHT on 2026-12-01 and 2026-12-31?",
            "AHT from 2026-12-10",
            "AHT from December",
            "AHT to 2026-12-10",
            "Which team had AHT in December?",
        )
        for question in cases:
            world = World(self)
            answer = world.ask(question)
            self.assertEqual((answer.text, answer.message_id, world.sql, world.cache_calls),
                             ("", ae.MSG_BREAKDOWN if question.startswith("Which team")
                              else ae.MSG_COMPARE_PERIODS if " and " in question else "MSG-SEM-01", [], []), question)

        second_measure = World(self, extra_metrics=(mb.MetricSpec("OTHER", "v", "SUM(answered)", None, ("other measure",), "count", "Other"),))
        answer = second_measure.ask("AHT for other measure")
        self.assertEqual((answer.text, answer.message_id, answer.refused_words, second_measure.sql, second_measure.cache_calls),
                         ("", ae.MSG_UNKNOWN_WORD, ("other measure",), [], []))
        glossary = World(self, glossary=("adherence",))
        answer = glossary.ask("AHT for adherence")
        self.assertEqual((answer.text, answer.message_id, answer.refused_words, glossary.sql, glossary.cache_calls),
                         ("", ae.MSG_UNKNOWN_WORD, ("adherence",), [], []))

    def test_a_second_measure_joined_by_and_keeps_the_pre_fix5_behavior(self) -> None:
        world = World(self)
        answer = world.ask("AHT and QA score in December")
        self.assertIsNone(answer.message_id)
        # Seven reads: the visible date range, numerator and denominator empty-row probes for each ratio, then two metric queries.
        self.assertEqual(len(world.sql), 7)
        range_reads = [query for query in world.sql if "first_day" in query]
        empty_row_reads = [query for query in world.sql if "empty_rows" in query]
        self.assertEqual(len(range_reads), 1)
        self.assertEqual(len(empty_row_reads), 4)
        self.assertEqual(len(world.sql) - len(range_reads) - len(empty_row_reads), 2)
        for column in ("talk", "answered", "points", "possible"):
            self.assertTrue(any(column in query for query in empty_row_reads), column)
        self.assertIn("Average handle time", answer.text)
        self.assertIn("QA score", answer.text)

    def test_definition_questions_use_text_or_no_information_without_sql(self) -> None:
        for question in ("What is the definition of AHT?", "Quote the definition of AHT", "What does AHT mean?"):
            world = World(self)
            answer = world.ask(question)
            self.assertEqual(world.sql, [], question)
            if answer.message_id is None:
                self.assertIn("AHT is talk time per answered contact", answer.text, question)
            else:
                self.assertEqual(answer.message_id, ae.MSG_NOTHING_FOUND, question)

    def test_supported_grouping_returns_independent_values_and_ambiguous_grouping_refuses(self) -> None:
        world = World(self)
        answer = world.ask("AHT by team")
        self.assertIsNone(answer.message_id)
        with sqlite3.connect(world.db) as connection:
            independently_calculated = connection.execute(
                "SELECT team, SUM(talk)*1.0/SUM(answered) FROM obs GROUP BY team ORDER BY team"
            ).fetchall()
        self.assertEqual(independently_calculated, [("Tier1", 90.0), ("Tier2", 66.0)])
        self.assertIn("Tier1: 90.00 seconds", answer.text)
        self.assertIn("Tier2: 66.00 seconds", answer.text)
        self.assertTrue(world.sql)
        for question in ("Which team had AHT in December?", "QA score for Tier1 and Tier2"):
            world = World(self)
            answer = world.ask(question)
            self.assertEqual((answer.message_id, world.sql, world.cache_calls), (ae.MSG_BREAKDOWN, [], []), question)

    def test_valid_ranges_members_quotes_brackets_and_apostrophe(self) -> None:
        for question in (
            "AHT between 2026-12-01 and 2026-12-31",
            "AHT from 2026-12-01 to 2026-12-31",
            "AHT for team Tier1 in December",
            "AHT for 'Tier1' in December",
            "AHT for (Tier1) in December",
        ):
            world = World(self)
            self.assertIsNone(world.ask(question).message_id, question)
        world = World(self, values=("Tier1", "O'Riley"), rows=(("R3", "2026-12-04", "O'Riley", 2, 200, 0, 0),))
        self.assertIsNone(world.ask("AHT for O'Riley in December").message_id)

    def test_only_the_member_own_dimension_word_is_consumed(self) -> None:
        for question, term in (("AHT for Tier1 abandoned", "abandoned"),
                               ("AHT for abandoned Tier1", "abandoned"),
                               ("AHT for queue Tier1", "queue")):
            world = World(self, glossary=(term,))
            answer = world.ask(question)
            self.assertEqual((answer.message_id, answer.refused_words, world.sql, world.cache_calls),
                             (ae.MSG_UNKNOWN_WORD, (term,), [], []), question)

        for question in ("AHT for team Tier1", "AHT for the Tier1 team"):
            world = World(self, glossary=("team",), dimension_aliases={"team": ("team",)})
            answer = world.ask(question)
            self.assertIsNone(answer.message_id, question)
            self.assertTrue(world.sql, question)


class AdminQuestionExpectations(unittest.TestCase):
    # Expectations were fixed before running this file. Eight KPI families; None means an answer, an id means refusal.
    CASES = (
        ("What was AHT in December?", None),
        ("Could you show me AHT for Tier1 in December, please?", None),
        ("AHT between 2026-12-01 and 2026-12-31", None),
        ("AHT last month", "MSG-SEM-01"),
        ("Could you show AHT for Tier2, please?", None),
        ("What was QA score in December?", None),
        ("Please show me QA score for Tier2 in December.", None),
        ("Could you tell me QA score, please?", None),
        ("Show QA score for 2026-12", None),
        ("How many answered contacts in December?", None),
        ("Please show answered contacts for Tier1.", None),
        ("How many answered contacts were there in 2026?", None),
        ("How many answered contacts between 2026-12-01 and 2026-12-31?", None),
        ("What was occupancy in December?", None),
        ("Could you show occupancy for Tier1 in December, please?", None),
        ("Show occupancy for 2026-12", None),
        ("What was service level in December?", None),
        ("Please show service level for Tier2.", None),
        ("What was service level for Tier1 in December?", None),
        ("What was first contact resolution in December?", None),
        ("Could you show first contact resolution for Tier1?", None),
        ("What was CSAT in December?", None),
        ("Please show CSAT for Tier2 in December.", None),
        ("What was CSAT for 2026-12?", None),
        ("What were sales in December?", None),
        ("Could you show me sales for Tier1, please?", None),
        ("What were sales in 2026?", None),
        ("AHT by team", None),
        ("Which team had AHT in December?", ae.MSG_BREAKDOWN),
        ("QA score for Tier1 and Tier2", ae.MSG_BREAKDOWN),
    )

    def _check_predeclared_admin_questions(self, start: int, stop: int) -> None:
        refused: list[tuple[str, str]] = []
        cases = self.CASES[start:stop]
        for question, expected in cases:
            world = _ordinary_world(self)
            actual = world.ask(question).message_id
            self.assertEqual(actual, expected, question)
            if actual is not None:
                reason = "grouping comes later" if actual == ae.MSG_BREAKDOWN else actual
                refused.append((question, actual, reason))
        print(f"ADMIN ordinary_refused={len(refused)}/{len(cases)} {refused}")

    def test_predeclared_admin_questions_first_slice(self) -> None:
        self._check_predeclared_admin_questions(0, 10)

    def test_predeclared_admin_questions_second_slice(self) -> None:
        self._check_predeclared_admin_questions(10, 20)

    def test_predeclared_admin_questions_third_slice(self) -> None:
        self._check_predeclared_admin_questions(20, len(self.CASES))


def _ordinary_world(case: unittest.TestCase) -> World:
    extra = (
        mb.MetricSpec("OCCUPANCY", "v", "talk / answered", None, ("occupancy",), "percent", "Occupancy"),
        mb.MetricSpec("SERVICE", "v", "answered / answered", None, ("service level",), "percent", "Service level"),
        mb.MetricSpec("FCR", "v", "answered / answered", None, ("first contact resolution",), "percent", "First contact resolution"),
        mb.MetricSpec("CSAT", "v", "points / possible", None, ("CSAT",), "percent", "CSAT"),
        mb.MetricSpec("SALES", "v", "SUM(answered)", None, ("sales",), "count", "Sales"),
    )
    return World(case, extra_metrics=extra)


if __name__ == "__main__":
    unittest.main()
