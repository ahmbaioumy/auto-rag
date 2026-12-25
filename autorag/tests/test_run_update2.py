"""run-update2: schedule, what survives an update, structure changes, time of reading, and the two real-start faults (U7)."""

from __future__ import annotations

import sqlite3
import unittest
from contextlib import closing
from unittest import mock

from autorag import app_main
from autorag.engine import knowledge_build as kb
from autorag.engine.app_update import create_update_service
from autorag.tests.test_app6_integrated import _AMOUNT_Q, _App, _ask, _last_answer, _numbers, _sign_in


def _service(case: unittest.TestCase, app: _App):
    service = create_update_service(store=app.store, source=app.source, pack=app.pack, config_service=app.svc, audit=app.audit)
    case.addCleanup(service.stop)
    return service


def _change(app: _App, *statements: str) -> None:
    with closing(sqlite3.connect(app.db)) as conn, conn:
        for statement in statements:
            conn.execute(statement)


_NEW_COLUMN = ("ALTER TABLE sale ADD COLUMN pallets INTEGER", "UPDATE sale SET pallets = id % 5 + 1", "UPDATE sale SET amount = amount + 5")


class FinishedMeansFinished(unittest.TestCase):
    """U7: the real start saw "Completed", asked and got MSG-ACC-02, and pressed "Update now" and got HTTP 409: the run was
    listed as done while the update was still publishing (the new columns were offered after the run was recorded)."""

    def test_the_run_is_not_listed_before_everything_of_it_is_published(self) -> None:
        app = _App(self)
        app.build()
        app.confirm_review()
        service = _service(self, app)
        _change(app, *_NEW_COLUMN)
        seen: list[tuple[int, int]] = []  # (listed finished runs, active generation) while the update still works
        real = service._offer_new_columns

        def offering(source_id: str) -> None:
            seen.append((len(service.snapshot()["runs"]), app.store.active_generation()))
            real(source_id)

        with mock.patch.object(service, "_offer_new_columns", offering):
            self.assertTrue(service.supervisor.run_now("by_hand"))
        self.assertEqual(len(service.snapshot()["runs"]), 1)
        for listed, generation in seen:
            self.assertTrue(listed == 0 or generation == app.store.active_generation(),
                            "listed as done at generation {} and published again afterwards".format(generation))

    def test_a_question_whose_update_is_switched_on_between_answer_and_page_is_shown(self) -> None:
        app = _App(self)
        app.build()
        app.confirm_review()
        service = _service(self, app)
        _gate, _entry, answers = app.parts()
        client = app.web(answers)
        _sign_in(self, client, "ann")
        _change(app, *_NEW_COLUMN)
        expected = app.total("sale", "amount")
        real = answers.can_release
        published: list[bool] = []

        def publish_then_check(principal_id, answer):
            if not published:
                published.append(True)
                self.assertTrue(service.supervisor.run_now("by_hand"))
            return real(principal_id, answer)

        _ask(self, client, _AMOUNT_Q)
        published.clear()
        _change(app, "UPDATE sale SET amount = amount + 1")
        expected = app.total("sale", "amount")
        with mock.patch.object(answers, "can_release", publish_then_check):
            shown = _last_answer(_ask(self, client, _AMOUNT_Q))
        self.assertNotIn("MSG-ACC-02", shown)
        self.assertNotIn("no longer available", shown)
        self.assertIn(expected, _numbers(shown), shown)

    def test_a_question_overlapping_both_publications_of_one_update_is_answered(self) -> None:
        """An update publishes at most twice (the data, then the new columns); both may fall into one question."""
        app = _App(self)
        app.build()
        app.confirm_review()
        _gate, _entry, answers = app.parts()
        engine = answers._engine
        real = engine._catalogue_for
        published: list[int] = []

        def publish_while_answering(generation):
            catalogue = real(generation)
            if len(published) < 2:
                published.append(generation)
                kb.republish(app.store, app.store.active_generation(),
                             add_files={"seen.json": str(len(published)).encode()})
            return catalogue

        expected = app.total("sale", "amount")
        with mock.patch.object(engine, "_catalogue_for", publish_while_answering):
            out = answers.ask("ann", "twice", _AMOUNT_Q)
        self.assertEqual(len(published), 2)
        self.assertIsNone(out.message_id, out.message)
        self.assertIn(expected, _numbers(out.text))


if __name__ == "__main__":
    unittest.main()
