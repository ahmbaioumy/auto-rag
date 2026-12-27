"""corefix: what the check of the whole app found (no rights, personal values in the preview, follow-up after a direct answer)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from autorag import app_main
from autorag.engine.app_sources import propose_workbook
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_catalog as trc
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816

NO_ACCESS = "You have no access to any data yet. Please ask your administrator."
NOTHING_BEFORE = "FOLLOW-SAY-NOTHING-BEFORE"


class _Case(unittest.TestCase):
    def setUp(self) -> None:
        self.world = trc._Haulage(self)  # noqa: SLF001
        self.auth = tr._auth(self)  # noqa: SLF001
        self.auth.grant_resource("analyst", [trm.SRC])
        self.world.build()
        self.engine = self.world.engine(self.auth)
        self.app = app_main.Answers(self.engine, None, self.engine._gate, config_service=self.world.svc)  # noqa: SLF001

    def ask(self, question: str, who: str = "ann", talk: str = "c"):
        return self.app.ask(who, talk, question)


class NoRightsTest(_Case):
    def test_no_right_at_all_gets_one_sentence_for_every_question_and_nothing_is_read(self) -> None:
        self.engine._connector.execute_query = lambda *a, **k: self.fail("data was read")  # noqa: SLF001
        for question in ("How many trips are there?", "What is zorble?", "and in 2004?"):
            out = self.ask(question, "bob")
            self.assertEqual((out.text, out.message, out.choices), ("", NO_ACCESS, ()), question)

    def test_some_rights_reads_like_an_unknown_word(self) -> None:
        self.auth.grant_resource("viewer", [f"{trm.SRC}/tolls"])
        outside, unknown = self.ask("What is the total freight?", "bob"), self.ask("What is the total zorble?", "bob")
        self.assertNotEqual(outside.message, NO_ACCESS)
        self.assertEqual((outside.text, outside.message_id), ("", unknown.message_id))


class FollowUpTest(_Case):
    def test_a_follow_up_continues_a_question_answered_at_once(self) -> None:
        first = self.ask("How many trips are there?")
        self.assertIsNone(first.message_id, first.message)
        self.assertFalse(first.choices)
        then = self.ask("and per month?")
        if then.choices:
            then = self.ask(then.choices[0].value)
        self.assertIsNone(then.message_id, then.message)
        self.assertTrue(then.text)

    def test_nothing_answered_before_is_said(self) -> None:
        self.assertEqual(self.ask("and in 2004?").message_id, NOTHING_BEFORE)


class PreviewTest(unittest.TestCase):
    def test_personal_values_are_not_shown_by_name_or_by_their_pattern(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "people.csv"
            source.write_text("item,Email,reach,amount\nApple,a@example.invalid,c@example.invalid,12\n"
                              "Pear,b@example.invalid,d@example.invalid,13\n", encoding="utf-8")
            table = propose_workbook(source)["tables"][0]
        hidden = "hidden, possibly personal"
        self.assertEqual(table["preview_first"], [["Apple", hidden, hidden, "12"], ["Pear", hidden, hidden, "13"]])
        self.assertNotIn("@", str(table["preview_last"]))


if __name__ == "__main__":
    unittest.main()
