"""WO-APP8 A5: a name hidden later works in the answer engine at once, without a restart; the release records of the answer
service are limited (engine setting app_main.release_records_max). Untested when written (builder runs no tests).

RED FIRST: the engine took the hidden names once at start (build_engine(hidden_names=...)), so the answer model of every later
generation still bound a column hidden after the start; the release records grew without limit. Real parts: the integrated
test app (real build, store, AuthStore, gate, AnswerOrchestrator, factory, Answers)."""

from __future__ import annotations

import json
import unittest

from autorag import app_main
from autorag.engine import knowledge_build as kb
from autorag.engine.config import ConfigService
from autorag.tests.test_app6_integrated import _AMOUNT_Q, _App, _numbers


class HiddenNamesLive(unittest.TestCase):
    def setUp(self) -> None:
        self.app = _App(self)
        self.app.build()
        self.app.confirm_review()
        self.gate, self.entry, self.answers = self.app.parts()  # built ONCE, like the running app

    def _hide(self, name: str) -> None:
        generation = self.app.store.active_generation()
        names = sorted({*kb.read_hidden_names(self.app.store, generation), name})
        kb.republish(self.app.store, generation, add_files={kb.HIDDEN_NAMES_FILE: json.dumps(names).encode("utf-8")})

    def test_a_column_hidden_after_the_start_leaves_the_answer_model_at_once(self) -> None:
        total = self.app.total("sale", "amount")
        self.assertIn(total, _numbers(self.answers.ask("ann", "c", _AMOUNT_Q).text))
        self._hide("amount")
        engine = self.answers._engine  # noqa: SLF001 - the same engine object, no restart
        catalogue = engine._catalogue_for(self.app.store.active_generation())  # noqa: SLF001
        self.assertIn("amount", catalogue.hidden_names)
        self.assertNotIn("amount", {m.column for m in catalogue.model.measures})
        out = self.answers.ask("ann", "c", _AMOUNT_Q)
        self.assertNotIn(total, _numbers(out.text), out)
        self.assertIsNotNone(out.message_id)


class ReleaseRecordsLimited(unittest.TestCase):
    def test_the_limit_is_a_setting(self) -> None:
        self.assertGreater(int(ConfigService().engine_setting("app_main", "release_records_max")), 0)

    def test_the_oldest_record_is_dropped_and_then_never_shown(self) -> None:
        answers = app_main.Answers(None, "MSG-REP-CLI-need-source", None, max_records=2)
        shown = [answers.ask("ann", "c", "q") for _ in range(3)]
        self.assertFalse(answers.can_release("ann", {"text": "MSG-REP-CLI-need-source", "release_id": shown[0].release_id}))
        for out in shown[1:]:
            self.assertTrue(answers.can_release("ann", {"text": "MSG-REP-CLI-need-source", "release_id": out.release_id}))


if __name__ == "__main__":
    unittest.main()
