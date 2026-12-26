from __future__ import annotations

import unittest

from autorag.engine import plan_way, question_plan, read_candidates
from autorag.tests import test_app3_rights as rights_test
from autorag.tests import test_run_measures as measures_test

setUpModule = measures_test.setUpModule
tearDownModule = measures_test.tearDownModule


def _view(case: unittest.TestCase, question: str):
    world = measures_test._World(case)
    auth = rights_test._auth(case)
    auth.grant_resource("analyst", [measures_test.SRC])
    world.build()
    engine = world.engine(auth)
    policy = plan_way.PlanWay(engine)
    catalogue = engine.catalogue_now()
    entries = policy._listing(catalogue, "ann")
    values = policy._values(catalogue, entries, question, "ann")
    return ({"entries": entries, "values": values, "words": question_plan.words_of_the_app(engine._service)}, world, engine, policy)


class CandidateTests(unittest.TestCase):
    def test_real_sqlite_build_offers_only_stored_values_in_visible_columns(self):
        question = "What is the number of orders for West?"
        view, _, engine, _ = _view(self, question)
        offered, cut = read_candidates.candidates(question, view, engine._wall().date())
        filters = [item for item in offered if item["slot"] == "filter"]
        self.assertTrue(filters)
        self.assertTrue(all(item["payload"]["value"] == "West" for item in filters))
        visible = {entry["id"] for entry in view["entries"]}
        self.assertTrue(all(item["payload"]["column"] in visible for item in filters))
        self.assertIn("West", {value for _, value in view["values"]})
        self.assertIsInstance(cut, dict)

    def test_date_event_choices_use_existing_date_reader_and_expansion_calculates(self):
        question = "How many orders shipped in 2026?"
        view, world, engine, policy = _view(self, question)
        offered, _ = read_candidates.candidates(question, view, engine._wall().date())
        times = [item for item in offered if item["slot"] == "time"]
        self.assertTrue(times)
        self.assertTrue(all(item["payload"]["date_column"].endswith("ship_date") for item in times))
        measure = next(item for item in offered if item["slot"] == "measure")
        time = times[0]
        choice = {"filters": [], "time": time["id"], "measure": measure["id"], "groups": [],
                  "order": "none", "unresolved": []}
        expanded = read_candidates.expand(choice, offered)
        inherited, _ = read_candidates.candidates(question, view, engine._wall().date(), expanded)
        self.assertTrue(any(item["evidence"]["kind"] == "inherited" for item in inherited))
        actual = engine.calculate(expanded, "ann")
        self.assertIsNone(actual.answer.message_id, actual.answer)
        self.assertEqual(measures_test._number(self, actual.answer),
                         world.sql("SELECT COUNT(*) FROM orders WHERE ship_date >= '2026-01-01' AND ship_date < '2027-01-01'"))
        with self.assertRaises(ValueError):
            read_candidates.expand({"filters": [], "time": time["id"], "measure": "none", "groups": [],
                                    "order": "none", "unresolved": []}, offered)

    def test_two_period_years_do_not_offer_a_guessed_date(self):
        question = "How many orders shipped in 2025 and 2026?"
        view, _, engine, _ = _view(self, question)
        offered, _ = read_candidates.candidates(question, view, engine._wall().date())
        self.assertFalse(any(item["slot"] == "time" for item in offered))

    def test_confirmed_followup_offers_inherited_and_changed_period(self):
        question = "How many orders shipped in 2026?"
        view, _, engine, policy = _view(self, question)
        offered, _ = read_candidates.candidates(question, view, engine._wall().date())
        time = next(item for item in offered if item["slot"] == "time")
        measure = next(item for item in offered if item["slot"] == "measure")
        form = read_candidates.expand({"filters": [], "time": time["id"], "measure": measure["id"],
                                       "groups": [], "order": "none", "unresolved": []}, offered)
        confirmed = policy._confirm(form, "ann", "conversation")
        self.assertIsNone(confirmed.message_id, confirmed)
        prior = policy._confirmed["ann", "conversation"]
        question = "in 2025"
        entries = policy._listing(engine.catalogue_now(), "ann")
        values = policy._values(engine.catalogue_now(), entries, question, "ann")
        follow_view = {"entries": entries, "values": values, "words": view["words"]}
        follow_candidates, _ = read_candidates.candidates(question, follow_view, engine._wall(), prior)
        inherited_times = [item for item in follow_candidates if item["slot"] == "time" and item["evidence"]["kind"] == "inherited"]
        changed_times = [item for item in follow_candidates if item["slot"] == "time" and item["evidence"]["kind"] == "date_word"]
        self.assertTrue(inherited_times)
        self.assertTrue(changed_times)
        inherited_measure = next(item for item in follow_candidates
                                 if item["slot"] == "measure" and item["evidence"]["kind"] == "inherited")
        changed = read_candidates.expand({"filters": [], "time": changed_times[0]["id"],
            "measure": inherited_measure["id"], "groups": [], "order": "none", "unresolved": []}, follow_candidates)
        self.assertEqual((changed["operation"], changed["column"], changed["year"]),
                         (form["operation"], form["column"], 2025))

    def test_schema_and_expand_reject_invalid_closed_choices(self):
        schema = read_candidates.response_schema([], [], ["m1"], [], [], ["w1"])
        self.assertEqual(schema["properties"]["measure"]["enum"], ["none", "m1"])
        with self.assertRaises(ValueError):
            read_candidates.expand({"filters": ["none"], "time": "none", "measure": "m1", "groups": [],
                                    "order": "none", "unresolved": []}, [])


if __name__ == "__main__":
    unittest.main()
