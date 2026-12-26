"""run-update2: schedule, what survives an update, structure changes, time of reading, and the two real-start faults (U7)."""

from __future__ import annotations

import datetime as dt
import sqlite3
import time
import unittest
from contextlib import closing
from unittest import mock

from autorag import app_main
from autorag.engine import knowledge_build as kb
from autorag.engine.app_update import UpdateSupervisor, create_update_service
from autorag.engine.refresh_scheduler import WEEKDAYS, RefreshRun, Schedule, next_due, previous_due
from autorag.tests.test_app6_integrated import _AMOUNT_Q, _App, _ask, _last_answer, _numbers, _sign_in
from autorag.testsupport.clock_zones import BERLIN, DUBAI
from autorag.ui.update_pages import _schedule_values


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


class TimeOfReading(unittest.TestCase):
    """U4: a number is read from the database at the question (no number is stored by an update or cached); the reading time
    shown is that of this read, and an earlier answer keeps its own number and time."""

    def test_a_number_is_read_at_the_question_before_and_after_an_update(self) -> None:
        app = _App(self)
        app.build()
        app.confirm_review()
        _gate, _entry, answers = app.parts()
        service = _service(self, app)
        engine = answers._engine
        first_time = dt.datetime(2026, 6, 1, 10, 0).astimezone()
        later = first_time + dt.timedelta(hours=1)

        def ask_at(moment):
            with mock.patch.object(engine, "_wall", lambda: moment):
                out = answers.ask("ann", "u4", _AMOUNT_Q)
            return out, {line.read_at for line in out.source_lines}

        before = app.total("sale", "amount")
        first, first_read = ask_at(first_time)
        self.assertIn(before, _numbers(first.text))
        _change(app, "UPDATE sale SET amount = amount + 5")
        changed = app.total("sale", "amount")
        unrefreshed, read = ask_at(later)  # the same question, no update in between
        self.assertIn(changed, _numbers(unrefreshed.text))
        self.assertEqual(read, {later.replace(microsecond=0).isoformat()})
        self.assertEqual(first_read, {first_time.replace(microsecond=0).isoformat()})
        self.assertIn(before, _numbers(first.text))  # the stored answer is what was read then, with its own time
        self.assertTrue(service.supervisor.run_now("by_hand"))
        updated, _read = ask_at(later)
        self.assertIn(changed, _numbers(updated.text))


def _at(day: int, hour: int, minute: int = 0, zone=DUBAI) -> dt.datetime:
    return dt.datetime(2026, 6, day, hour, minute, tzinfo=zone)  # 1 June 2026 is a Monday


def _local(day: int, hour: int, minute: int = 0) -> dt.datetime:
    return dt.datetime(2026, 6, day, hour, minute).astimezone()  # the loop plans in this computer's own time (UTC on GitHub)


def _every(hours: int, start: str, end: str, weekdays=WEEKDAYS) -> Schedule:
    return Schedule("every_n_hours", "02:00", hours, start, end, weekdays)


class PlannedRuns(unittest.TestCase):
    """U1: daily at a time, every N hours between two times, chosen weekdays."""

    def test_every_hours_between_two_times_on_chosen_weekdays(self) -> None:
        plan = _every(3, "08:00", "15:00", ("monday", "wednesday"))
        self.assertEqual(next_due(_at(1, 8), plan, DUBAI), _at(1, 11))
        self.assertEqual(next_due(_at(1, 14, 1), plan, DUBAI), _at(3, 8))  # 14:00 was the last; Tuesday is not chosen
        self.assertEqual(previous_due(_at(2, 23), plan, DUBAI), _at(1, 14))

    def test_an_end_before_the_start_reaches_into_the_next_morning(self) -> None:
        plan = _every(2, "22:00", "02:00", ("monday",))
        self.assertEqual(next_due(_at(1, 23), plan, DUBAI), _at(2, 0))
        self.assertEqual(next_due(_at(2, 0), plan, DUBAI), _at(2, 2))
        self.assertEqual(next_due(_at(2, 2), plan, DUBAI), _at(8, 22))

    def test_a_change_of_summer_time_gives_no_second_and_no_lost_run_of_the_day(self) -> None:
        for month, day in ((3, 29), (10, 25)):
            plan = Schedule("daily", "02:30")
            first = next_due(dt.datetime(2026, month, day - 1, 12, 0, tzinfo=BERLIN), plan, BERLIN)
            self.assertEqual(first.date(), dt.date(2026, month, day))
            self.assertEqual(next_due(first, plan, BERLIN).date(), dt.date(2026, month, day + 1))

    def _supervisor(self, clock, runs, plan, result=True) -> UpdateSupervisor:
        def run(trigger, _cancelled):
            runs.append(trigger)
            return result() if callable(result) else result

        supervisor = UpdateSupervisor(run, daily_time="02:00", schedule=plan, poll_seconds=0.02, stop_join_seconds=2,
                                      retry_base_seconds=60, max_attempts_per_day=2, clock=lambda: clock[0])
        self.addCleanup(supervisor.stop)
        return supervisor

    def test_runs_missed_during_sleep_are_made_up_once(self) -> None:
        clock, runs = [_local(1, 7)], []
        supervisor = self._supervisor(clock, runs, _every(1, "08:00", "18:00"))
        supervisor.start(startup_due=False)
        time.sleep(0.2)
        self.assertEqual(runs, [])
        clock[0] = _local(3, 12, 30)  # asleep over more than twenty planned times
        time.sleep(0.4)
        self.assertEqual(runs, ["daily"])
        clock[0] = _local(3, 13)
        time.sleep(0.4)
        self.assertEqual(runs, ["daily", "daily"])

    def test_the_tries_are_counted_for_each_planned_run(self) -> None:
        clock, runs = [_local(1, 8)], []
        failed = RefreshRun("", "", "daily", "s", "failed", None, (), (), "database_unreachable", True)
        supervisor = self._supervisor(clock, runs, _every(2, "08:00", "18:00"), result=lambda: failed)
        for trigger in ("daily", "retry", "retry"):
            supervisor.run_now(trigger)
        self.assertEqual(len(runs), 2)
        self.assertIsNone(supervisor._retry_due)
        clock[0] = _local(1, 10)
        supervisor.run_now("daily")
        self.assertEqual(len(runs), 3)
        self.assertIsNotNone(supervisor._retry_due)

    def test_a_planned_time_reached_while_a_run_is_busy_starts_nothing_and_stays_due(self) -> None:
        clock, runs = [_local(1, 8)], []
        supervisor = self._supervisor(clock, runs, _every(1, "08:00", "18:00"))
        supervisor._run_lock.acquire()
        self.assertFalse(supervisor.run_daily_if_due(_local(1, 9), _local(1, 9)))
        supervisor._run_lock.release()
        self.assertTrue(supervisor.run_daily_if_due(_local(1, 9, 1), _local(1, 9)))
        self.assertEqual(runs, ["daily"])

    def test_the_page_saves_the_choice_shows_the_next_run_and_refuses_no_day(self) -> None:
        app = _App(self)
        app.build()
        service = _service(self, app)
        self.assertTrue(service.set_schedule({"schedule_kind": "every_n_hours", "every_hours": 6, "window_from": "07:00",
                                              "window_to": "19:00", "weekdays": ["monday", "friday"]}))
        shown = service.snapshot()
        self.assertEqual(shown["schedule"].every_hours, 6)
        planned = dt.datetime.fromisoformat(shown["next_run"])
        self.assertIn((planned.weekday(), planned.hour), [(d, h) for d in (0, 4) for h in (7, 13, 19)])
        self.assertFalse(service.set_schedule({"every_hours": 25}))
        self.assertFalse(service.set_schedule({"weekdays": ["someday"]}))
        self.assertIsNone(_schedule_values({"days_listed": "1"}))
        self.assertIsNone(_schedule_values({"every_hours": "two"}))
        self.assertTrue(service.reset_schedule())
        self.assertEqual(service.snapshot()["schedule"].kind, "daily")


if __name__ == "__main__":
    unittest.main()
