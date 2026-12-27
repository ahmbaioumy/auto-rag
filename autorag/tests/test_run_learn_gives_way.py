"""PM order pcquiet A: the background learning gives way to the person at the app.

RED FIRST: on a slow PC the learning ran beside every question (answers on or off), a question took minutes; a call stopped
half way through a table was asked again from its first prompt, and every start asked the failed tables again.
"""

from __future__ import annotations

import threading
import types
import unittest
from typing import Any
from unittest import mock

from autorag.engine import ai_path
from autorag.engine import layer_learn as ll
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_layer_words as words
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816


class _Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


class _Service:
    """The settings a runner reads; no file of the admin's choices."""

    def engine_setting(self, section: str, key: str) -> Any:
        raise KeyError(key)

    def settings_file(self) -> None:
        return None


class RunnerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = _Clock()
        self.runner = ai_path.AiRunner(None, _Service(), clock=self.clock)

    def test_use_stops_the_running_call_and_the_learning_waits_ten_quiet_minutes(self) -> None:
        self.assertEqual(self.runner.learn_wait(), 0)  # nobody has used the app yet
        token = ai_path.CancelToken()
        self.runner._learning = token  # noqa: SLF001
        self.runner.used()
        self.assertTrue(token.is_cancelled())
        self.assertEqual(self.runner.gave_way, 1)
        self.assertEqual(self.runner.learn_wait(), 600)
        self.clock.now += 599
        self.assertEqual(self.runner.learn_wait(), 1)
        self.clock.now += 1
        self.assertEqual(self.runner.learn_wait(), 0)

    def test_learn_now_goes_on_while_pages_are_looked_at_and_ends_with_the_next_action(self) -> None:
        self.runner.used()
        self.runner.learn_at_once()
        self.runner.used(view=True)
        self.assertEqual(self.runner.learn_wait(), 0)
        self.runner.used()  # a question, a Yes
        self.assertEqual(self.runner.learn_wait(), 600)


    def test_the_settings_of_the_ai_are_parsed_once_not_at_every_page(self) -> None:
        ai_path.admin_choice(_Service(), "learn_quiet_minutes")
        with mock.patch.object(ai_path.yaml, "safe_load", wraps=ai_path.yaml.safe_load) as parsed:
            for _ in range(20):
                ai_path.admin_choice(_Service(), "learn_quiet_minutes")
        self.assertEqual(parsed.call_count, 0)


class LearnerTest(words._Case):  # noqa: SLF001
    def test_nothing_is_asked_while_the_app_is_in_use(self) -> None:
        wait = [60.0]
        self.model.learn_wait = lambda: wait[0]
        self.assertEqual(self.learner().step(), 0)
        self.assertEqual(self.model.calls, [])
        self.assertEqual(self.learner().status()["state"], "waiting")
        wait[0] = 0.0
        self.learner().step()
        self.assertEqual(self.learner().status()["state"], "done")

    def test_a_stopped_table_goes_on_where_it_stopped_also_after_a_restart(self) -> None:
        answer, stop = self.model.learn_form, [1]

        def stopped(text: str, **more: Any) -> Any:
            if stop and len(self.model.calls) == stop[0]:  # the second prompt of the first table: somebody comes
                stop.clear()
                self.model.gave_way = 1
                return None
            return answer(text, **more)

        self.model.learn_form = stopped
        self.learner().step()
        first = self.model.asked[0]["table"]
        self.learner().step()  # a new learner: the app was closed in between
        self.assertEqual([a["table"] for a in self.model.asked].count(first), 1)
        self.assertEqual(self.learner().status()["state"], "done")

    def test_a_failed_table_is_not_asked_again_at_the_next_start_but_by_learn_now(self) -> None:
        self.model.bad = {"tolls"}
        self.learner().step()
        asked = len(self.model.asked)
        learner = self.learner()
        learner.step()
        self.assertEqual(len(self.model.asked), asked)
        self.assertEqual(learner.status()["state"], "done")
        self.model.bad = set()
        learner.learn_now()
        learner.step()
        self.assertEqual(len(self.model.asked), asked + 1)

    def test_pause_holds_over_a_restart_until_learn_now_and_the_page_says_how_far(self) -> None:
        self.model.stop_after = 3
        self.learner().step()
        self.model.ready, self.model.stop_after = object(), None
        learner = self.learner()
        self.assertIn("about", learner.status()["text"])  # minutes left, from the replies so far
        learner.pause()
        calls = len(self.model.calls)
        self.learner().step()
        self.assertEqual(len(self.model.calls), calls)
        self.assertEqual(self.learner().status()["state"], "paused")
        again = self.learner()
        again.learn_now()
        again.step()
        self.assertEqual(again.status()["state"], "done")


if __name__ == "__main__":
    unittest.main()
