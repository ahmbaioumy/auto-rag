"""ci7: message ids and texts (T1, T2), note sentences (T3), unchecked checks (T4, T5), forbidden = not existing (T7),
and the PM's reading notes on periods and measure names."""

from __future__ import annotations

import dataclasses
import datetime as dt
import re
import sqlite3
import unittest
from pathlib import Path
from string import Formatter
from unittest import mock

import yaml

from autorag.engine import answer_engine as ae
from autorag.engine import metric_builder as mb
from autorag.engine import metric_guards as mg
from autorag.engine import policy_gate as pg
from autorag.engine.config import ConfigError, ConfigService, get_message
from autorag.tests import test_g4_engine as te

_ENGINE = Path(ae.__file__).parent
_PROPOSAL = _ENGINE.parent / "ui" / "strings.proposal.yaml"
# proposed ids that have no text on purpose: the engine then gives structured fields or the id (G4, older than this order)
_NO_TEXT = frozenset({"MSG-SEM-17", "MSG-SEM-18", "MSG-GRD-10", "MSG-GRD-10-ADMIN"})
# note id -> the values the engine hands over (the text may use only these)
_NOTE_VALUES = {
    "MSG-SEM-19": {"start", "end"}, "MSG-SEM-20": {"numerator", "denominator"}, "MSG-SEM-21": set(), "MSG-SEM-22": set(),
    "MSG-SEM-23": set(), "MSG-SEM-24": set(), "MSG-SEM-25": {"limit", "group_count"}, "MSG-SEM-26": {"requested_day", "latest_day"},
    "MSG-SEM-32": {"today"}, "MSG-SEM-33": set(), "MSG-SEM-34": set(), "MSG-SEM-35": {"missing", "entities", "day"},
    "MSG-SEM-36": {"day"}, "MSG-SEM-37": set(), "MSG-SEM-38": set(),
}


def setUpModule() -> None:
    te.setUpModule()


def tearDownModule() -> None:
    te.tearDownModule()


def _kit() -> dict:
    return yaml.safe_load(ConfigService().strings_path.read_text(encoding="utf-8"))["messages"]


def _app() -> dict:
    return yaml.safe_load(_PROPOSAL.read_text(encoding="utf-8"))


class MessageTextTests(unittest.TestCase):
    def test_every_message_id_of_the_engine_has_exactly_one_text(self) -> None:
        ids: set[str] = set()
        for name in ("answer_engine.py", "metric_guards.py"):
            ids |= set(re.findall(r"MSG-[A-Z]+-\d+(?:-[A-Z]+)*", (_ENGINE / name).read_text(encoding="utf-8")))
        kit, app = _kit(), _app()
        wrong = {i: (i in kit) + (i in app) for i in sorted(ids - _NO_TEXT) if (i in kit) + (i in app) != 1}
        self.assertEqual(wrong, {})

    def test_note_texts_use_only_the_values_handed_over(self) -> None:
        for message_id, values in _NOTE_VALUES.items():
            template = _app()[message_id]
            used = {field for _, field, _, _ in Formatter().parse(template) if field}
            self.assertEqual(used, values, message_id)

    def test_message_constants_do_not_share_an_id(self) -> None:
        constants = {name: value for name, value in vars(ae).items() if name.startswith("MSG_") and isinstance(value, str)}
        self.assertEqual(len(set(constants.values())), len(constants), constants)

    def test_the_kit_wins_and_a_missing_id_is_still_an_error(self) -> None:
        self.assertEqual(get_message("MSG-SEM-15"), _kit()["MSG-SEM-15"])
        self.assertEqual(get_message("MSG-SEM-27"), _app()["MSG-SEM-27"])
        with self.assertRaises(ConfigError):
            get_message("MSG-SEM-99")


class NoteSentenceTests(unittest.TestCase):
    def test_each_kind_of_note_gives_a_readable_sentence(self) -> None:
        cases = {
            "latest_available_day": ("MSG-SEM-26", (("requested_day", "2026-12-22"), ("latest_day", "2026-12-03")), "3 December 2026"),
            "ratio_empty_rows": ("MSG-SEM-20", (("numerator", 1), ("denominator", 0)), "1"),
            "ratio_empty_rows_not_measured": ("MSG-SEM-21", (("metric", "QA_ID"),), "empty"),
            "completeness_unconfirmed": ("MSG-SEM-22", (("source", "src_id"),), "complete"),
            "partial_data_range": ("MSG-SEM-19", (("start", "2026-12-02"), ("end", "2026-12-03")), "2 December 2026"),
            "group_member_unknown": ("MSG-SEM-24", (), "group"),
            "group_rows_limited": ("MSG-SEM-25", (("limit", 10), ("group_count", 11)), "11"),
            "rows_after_today": ("MSG-SEM-32", (("today", "2026-12-22"),), "22 December 2026"),
            "check_not_possible": ("MSG-SEM-33", (), "check"),
            "latest_day_unclear": ("MSG-SEM-34", (), "day"),
            "stock_entities_missing": ("MSG-SEM-35", (("missing", 1), ("entities", 21), ("day", "2026-12-22")), "1 of 21"),
            "ask_previous_day": ("MSG-SEM-36", (("day", "2026-12-21"),), "21 December 2026"),
            "partial_range_not_checked": ("MSG-SEM-37", (), "whole period"),
        }
        for kind, (message_id, values, expected) in cases.items():
            sentences = ae.note_sentences((ae.AnswerNote(kind, values, message_id),))
            self.assertEqual(len(sentences), 1, kind)
            self.assertIn(expected, sentences[0], kind)
            for technical in ("MSG-", "QA_ID", "src_id", "2026-12", "{"):
                self.assertNotIn(technical, sentences[0], kind)

    def test_an_unknown_kind_is_never_swallowed(self) -> None:
        sentences = ae.note_sentences((ae.AnswerNote("a_new_kind", (("secret_name", "x"),), "MSG-SEM-99"),))
        self.assertEqual(len(sentences), 1)
        self.assertTrue(sentences[0].startswith("Please check: "), sentences)
        self.assertNotIn("secret_name", sentences[0])

    def test_numbers_and_refusals_carry_the_sentences(self) -> None:
        world = te.World(self)
        number = world.ask("What is AHT in December 2026?")
        self.assertIsNone(number.message_id)
        self.assertEqual(number.note_texts, ae.note_sentences(number.answer_notes))
        self.assertTrue(number.note_texts)
        refusal = world.ask("What is AHT today?")
        self.assertEqual(refusal.message_id, ae.MSG_NO_DATA)
        self.assertEqual(refusal.note_texts, ae.note_sentences(refusal.answer_notes))
        self.assertTrue(refusal.note_texts)


class UncheckableTests(unittest.TestCase):
    def test_a_period_that_cannot_be_checked_keeps_the_number_and_says_so(self) -> None:
        world = te.World(self)
        with mock.patch.object(mb, "probes", return_value=None):
            out = world.ask("What is answered contacts in December 2026?")
        self.assertEqual((out.message_id, out.text), (None, "Answered contacts: 15 contacts"))
        self.assertIn("partial_range_not_checked", [note.kind for note in out.answer_notes])

    def test_today_that_cannot_be_checked_is_refused_with_its_own_reason(self) -> None:
        world = te.World(self)
        with mock.patch.object(mb, "probes", return_value=None):
            out = world.ask("What is answered contacts today?")
        self.assertEqual((out.text, out.message_id), ("", "MSG-SEM-01"))
        self.assertEqual([(n.kind, n.message_id) for n in out.answer_notes], [("check_not_possible", "MSG-SEM-33")])
        self.assertTrue(out.note_texts)


class ForbiddenLikeNotExistingTests(unittest.TestCase):
    @staticmethod
    def _shape(out: ae.Answer) -> tuple:
        return (out.text, out.message_id, out.message, out.answer_notes, out.note_texts, out.scope, out.filters, out.period,
                out.source_lines, out.admin_message)

    def test_forbidden_invented_and_empty_forbidden_give_the_same_answer_to_two_users(self) -> None:
        # the same question, asked (1) by a user without the right, (2) the same with an empty table, (3) where no such measure
        # exists at all: nothing may differ
        for question in ("What is AHT?", "What is the latest AHT?", "What is AHT in December 2026?", "What is AHT today?"):
            forbidden = te.World(self)
            empty = te.World(self)
            conn = sqlite3.connect(empty.db)
            conn.execute("DELETE FROM obs")
            conn.commit()
            conn.close()
            missing = te.World(self)
            catalogue = missing.engine._catalogue
            missing.engine._catalogue = dataclasses.replace(catalogue, metrics=tuple(m for m in catalogue.metrics if m.metric_id != "AHT"))
            answers = [self._shape(w.engine.answer(question, "eve")) for w in (forbidden, empty, missing)]
            self.assertEqual(answers[0], answers[1], question)  # whether rows exist is never told
            self.assertEqual((answers[0][1], answers[2][1]), (ae._MSG_ACL_DENIED, ae.MSG_NOTHING_FOUND), question)
            self.assertNotIn("AHT", answers[0][2], question)  # the missing right is said, no name with it
            self.assertEqual((forbidden.sql, empty.sql), ([], []), question)
            # setting off: the earlier ruling T7, forbidden reads like a figure that does not exist
            real = forbidden.engine._service.engine_setting
            with mock.patch.object(forbidden.engine._service, "engine_setting",
                                   lambda section, key: False if key == "missing_right_reason" else real(section, key)):
                self.assertEqual(self._shape(forbidden.engine.answer(question, "eve")), answers[2], question)

    def test_a_row_rule_without_any_row_stays_the_access_refusal(self) -> None:
        world = te.World(self)
        world.policy.change(row_rules=(pg.RowRule("analyst", "src/obs", pg.Effect.ALLOW, (pg.Condition("team", ("Tier9",)),)),))
        out = world.ask("What is AHT in December 2026?")
        self.assertEqual((out.text, out.message_id), ("", "MSG-ACC-01"))


class ReadingNoteTests(unittest.TestCase):
    def test_a_year_before_the_quarter_is_never_read_as_this_years_quarter(self) -> None:
        world = te.World(self)
        with self.assertRaises(ae._Stop):
            world.engine._period_in("2025 Q2", "measure")

    def test_named_days_and_quarter_spellings_are_answered_for_exactly_their_dates(self) -> None:
        rows = (("R3", "2025-03-31", "Tier1", 2, 200, 0, 0), ("R4", "2025-04-02", "Tier1", 4, 100, 0, 0))
        world = te.World(self, rows=rows)
        for question, text, period in (
                ("What was AHT on 31 March 2025?", "100.00", ("2025-03-31", "2025-04-01")),
                ("What was AHT on March 31, 2025?", "100.00", ("2025-03-31", "2025-04-01")),
                ("What was AHT in Q2 2025?", "25.00", ("2025-04-01", "2025-07-01")),
                ("What was AHT in 2nd quarter 2025?", "25.00", ("2025-04-01", "2025-07-01"))):
            out = world.ask(question)
            self.assertEqual((out.message_id, out.period), (None, period), question)
            self.assertIn(text, out.text, question)

    def test_a_day_range_with_one_month_name_is_never_read_as_one_day(self) -> None:
        world = te.World(self)
        out = world.ask("What was AHT from 1 to 31 March 2025?")
        self.assertEqual(out.text, "")
        self.assertIsNotNone(out.message_id)
        self.assertEqual(world.sql, [])

    def test_names_beside_a_measure_name_with_per_are_still_seen(self) -> None:
        price = mb.MetricSpec("PRICE", "v", "talk / answered", None, ("average price per unit",), "count", "Average price per unit")
        world = te.World(self, extra_metrics=(price,))
        out = world.ask("What was average price per unit for Tier2 in December 2026?")
        self.assertIsNone(out.message_id)
        self.assertEqual(out.filters, (("team", "Tier2"),))
        self.assertIn("66.00", out.text)
        unknown = world.ask("What was average price per unit for Tier7 in December 2026?")
        self.assertEqual(unknown.text, "")


if __name__ == "__main__":
    unittest.main()
