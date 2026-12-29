"""run-layer L3: meanings and everyday names learned after a Build, and the code checks on them.

RED FIRST (what fails on L1): there is no `layer_learn`, so a built layer never gets a meaning or an everyday name.
names6: two prompts per table, then the model's choice per entry; a name of another kind of money or of two entries is dropped.

Real SQLite file, real build and publish; the model is a stand-in that writes what each case needs.
"""

from __future__ import annotations

import json
import types
import unittest
from typing import Any
from unittest.mock import patch

from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_layer as kl
from autorag.engine import layer_learn as ll
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_catalog as trc
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816


class _Model:
    """Stands in for AiRunner: the two prompts per table and the choice, each in the asked form."""

    def __init__(self) -> None:
        self.ready: Any = object()
        self.asked: list[dict[str, Any]] = []  # the tables of the first prompt
        self.calls: list[tuple[str, str]] = []  # (kind, table or entry)
        self.stop_after: int | None = None
        self.bad: set[str] = set()

    def ready_adapter(self) -> Any:
        return self.ready

    def idle(self) -> bool:
        return True

    def learn_form(self, text: str, *, schema: Any, **_: Any) -> Any:
        if self.stop_after is not None and len(self.calls) >= self.stop_after:
            self.ready = None
            return None
        properties = schema["properties"]
        if "numbers" in properties:  # the choice: every word but the "silly" one
            lines = text.splitlines()
            self.calls.append(("choose", lines[0]))
            found = [line.split(". ", 1) for line in lines if line.split(". ", 1)[0].isdigit()]
            return {"numbers": [int(n) for n, word in found if "silly" not in word]}
        sent = json.loads(text)
        if "one" in properties:  # the second prompt
            table = sent["thing"]
            self.calls.append(("thing", table))
            figures = [f["name"] for f in sent["fields"] if f.get("kind") == "figure"]
            return {"one": [f"{table} journey", "silly goose"], "many": [f"{table} journeys"],
                    "figures": [{"column": c, "questions": [], "words": [f"{table} {c.replace('_', ' ')} takings"[:40]]}
                                for c in figures]}
        table = sent["table"]
        self.asked.append(sent)
        self.calls.append(("table", table))
        if table in self.bad:
            return {"table_is": "x", "columns": []}
        extra = ["carriage", "[waybill']"] if table == "trips" else []  # brackets and quotes a reply may leave
        return {"table_is": f"Journeys kept in {table}.", "one_row_is": "one journey",
                "table_names": [f"haulage {table} run", *(["consignment"] if table in ("trips", "legs") else []), "run records", f"{table} table", "late run", "12 runs"],
                "columns": [{"column": c["name"], "meaning": f"What {c['name']} holds.",
                             "everyday_names": [f"{table} {c['name'].replace('_', ' ')}"[:40], "shared word",
                                                f"{table} {c['name'].replace('_', ' ')} fee"[:40],
                                                *(extra if c["name"] == "freight" else [])],
                             "asked_as": []} for c in sent["columns"]]}


class _Case(unittest.TestCase):
    def setUp(self) -> None:
        self.world = trc._Haulage(self)  # noqa: SLF001
        self.auth = tr._auth(self)  # noqa: SLF001
        self.auth.grant_resource("analyst", [trm.SRC])
        self.world.build()
        self.model = _Model()

    def learner(self) -> ll.Learner:
        knowledge = types.SimpleNamespace(store=self.world.store, source_id=trm.SRC, _pack={})
        return ll.Learner(lambda: knowledge, self.model, self.world.svc)

    def entries(self) -> dict[str, Any]:
        found = self.world.engine(self.auth)._catalogue_for(self.world.store.active_generation())  # noqa: SLF001
        return {e.id: e for e in (*found.entries, *found.layer)}

    def words(self, subject: str) -> dict[str, tuple[str, str]]:
        return {w: (origin, state) for w, origin, state in self.entries()[subject].names}


class LearnTest(_Case):
    def test_two_prompts_and_a_choice_one_publish_and_only_what_passes_the_checks(self) -> None:
        before = self.world.store.active_generation()
        learner = self.learner()
        self.assertEqual(learner.status()["done"], 0)
        tables = learner.step()
        total = learner.status()["total"]
        self.assertEqual((tables, len(self.model.asked), learner.status()["done"]), (total,) * 3)
        self.assertEqual(self.world.store.active_generation(), before + 1)
        trips = self.words("trips")
        self.assertEqual(trips["haulage trips run"], (kl.AI, kl.DOUBTFUL))  # first prompt
        self.assertIn("trips journey", trips)  # second prompt
        self.assertNotIn("consignment", trips)  # two tables got it and nothing says whose it is: neither keeps it
        self.assertNotIn("consignment", self.words("legs"))
        for refused in ("trips table", "late run", "12 runs", "run", "silly goose"):  # "run": three tables got it
            self.assertNotIn(refused, trips)
        freight, price = self.words("trips.freight"), self.words("trips.unit_price")
        self.assertEqual(freight["carriage"], (kl.AI, kl.DOUBTFUL))
        self.assertIn("waybill", freight)
        self.assertIn("trips freight takings", freight)  # the second prompt's words of a figure
        self.assertNotIn("shared word", freight)  # one name, two entries: neither keeps it
        self.assertNotIn("shared word", price)
        self.assertNotIn("trips freight fee", freight)  # another kind of money
        self.assertIn("trips unit price", price)
        self.assertEqual(self.entries()["trips"].row, "journey")  # L4e (4672000a): a learned row name loses its article
        self.assertEqual(self.entries()["trips.freight"].meaning, "What freight holds.")
        # tables first; then the figures, those of the most linked tables first
        kinds = [kind for kind, _ in self.model.calls]
        last_table = max(n for n, kind in enumerate(kinds) if kind == "thing")
        figures = [n for n, (kind, about) in enumerate(self.model.calls) if kind == "choose" and "(a figure)" in about]
        self.assertGreater(min(figures), last_table)
        self.assertNotEqual(self.model.asked[0]["table"], "tolls")  # tolls has no link
        calls = len(self.model.calls)
        self.assertEqual(learner.step(), 0)  # nothing changed: nothing asked again
        self.world.build()
        self.assertEqual(self.learner().step(), 0)  # a second Build without changes asks nothing
        self.assertEqual(len(self.model.calls), calls)

    def test_a_broken_off_run_goes_on_and_a_bad_reply_stays_not_learned(self) -> None:
        total = self.learner().status()["total"]
        self.model.stop_after = 3  # one table: both prompts and its choice
        self.assertEqual(self.learner().step(), 1)
        first = self.model.asked[0]["table"]
        self.assertLessEqual(self.learner().status()["done"], 1)  # not done while its figures wait
        self.model.ready, self.model.stop_after = object(), None
        self.model.bad = {"tolls"}
        self.learner().step()  # a new learner: the app was closed in between
        self.assertEqual(self.learner().status()["done"], total - 1)
        self.assertEqual([a["table"] for a in self.model.asked].count(first), 1)
        self.assertEqual(len({a["table"] for a in self.model.asked}), total)

    def test_questions_during_the_learning_do_not_change_the_list_every_time(self) -> None:
        busy = [True]
        self.model.idle = lambda: not (busy[0] and len(self.model.calls) >= 3)  # type: ignore[method-assign]
        before = self.world.store.active_generation()
        self.assertEqual(self.learner().step(), 0)  # one table learned, a question comes: kept, the list stays
        self.assertEqual(self.world.store.active_generation(), before)
        busy[0] = False
        learner = self.learner()
        self.assertEqual(learner.step(), learner.status()["total"])
        self.assertEqual(self.world.store.active_generation(), before + 1)
        self.assertEqual(len({a["table"] for a in self.model.asked}), len(self.model.asked))  # nothing asked twice

    def test_a_call_stopped_by_a_question_is_not_a_bad_reply(self) -> None:
        answer = self.model.learn_form

        def stopped(text: str, **more: Any) -> Any:
            if len(self.model.calls) == 3:  # the second table's first call: a question comes in
                self.model.learn_form, self.model.gave_way = answer, 1
                return None
            return answer(text, **more)

        self.model.learn_form = stopped  # type: ignore[method-assign]
        learner = self.learner()
        learner.step()
        learner.step()
        self.assertEqual(learner.status()["done"], learner.status()["total"])  # asked again, none given up

    def test_the_admin_adds_and_deletes_and_learn_again_keeps_it_deleted(self) -> None:
        learner = self.learner()
        learner.step()
        self.assertTrue(learner.add_name("trips.freight", "carriage fee", by="admin"))  # the admin's word: any money kind
        for refused in ("unpaid freight", "freight in March", "tolls", "EUR"):
            self.assertFalse(learner.add_name("trips.freight", refused, by="admin"), refused)
        self.assertTrue(learner.reject_name("trips.freight", "carriage", by="admin"))
        learner.learn_now(again=True)
        self.assertTrue(learner.step())
        words = self.words("trips.freight")
        self.assertEqual(words["carriage fee"], (kl.ADMIN, kl.CONFIRMED))
        self.assertEqual(words["carriage"], (kl.ADMIN, kl.REJECTED))


class ClickTest(_Case):
    """A name only the AI learned never answers without the click."""

    def test_the_question_and_a_follow_up_only_offer_a_reading(self) -> None:
        self.learner().step()
        engine = self.world.engine(self.auth)
        # wrong04 rule (ef296cca): "total" with a learnt word means price times quantity, so the column is asked as a "sum"
        asked = engine.answer("What is the sum of carriage?", "ann", conversation_id="c")
        self.assertIsNotNone(asked.message_id, asked.text)
        self.assertTrue(asked.choices, asked.message)
        confirmed = engine.answer(asked.choices[0].value, "ann", conversation_id="c")
        self.assertIsNone(confirmed.message_id, confirmed.message)
        again = engine.answer("and the largest carriage?", "ann", conversation_id="c")
        self.assertIsNotNone(again.message_id, again.text)


class WhileLearningTest(_Case):
    """Words learned while a question is under way change no right: it finishes with the list it began with."""

    def ask(self, *, early: Any = None, late: Any = None) -> Any:
        """One question; `early` happens between the catalogue read and the handoff, `late` right after the handoff."""
        engine = self.world.engine(self.auth)
        prepare, done = engine._entry.prepare, []  # noqa: SLF001

        def hooked(*args: Any, **kwargs: Any) -> Any:
            first = not done
            done.append(1)
            if first and early is not None:
                early()
            handoff = prepare(*args, **kwargs)
            if first and late is not None:
                late()
            return handoff

        with patch.object(engine._entry, "prepare", hooked):  # noqa: SLF001
            out = engine.answer("How many trips are there?", "ann", conversation_id="c")
        self.assertTrue(done)
        return out

    def learn(self) -> None:
        before = self.world.store.active_generation()
        self.assertTrue(self.learner().step())
        self.assertGreater(self.world.store.active_generation(), before)

    def test_learned_words_arriving_mid_question_end_no_question(self) -> None:
        out = self.ask(late=self.learn)
        self.assertIsNone(out.message_id, out.message)

    def test_learned_words_arriving_again_and_again_before_the_handoff_end_no_question(self) -> None:
        engine = self.world.engine(self.auth)
        prepare, learner = engine._entry.prepare, self.learner()  # noqa: SLF001
        learner.step()

        def hooked(*args: Any, **kwargs: Any) -> Any:
            learner.learn_now(again=True)
            learner.step()
            self.model.bad = self.model.bad ^ {"tolls"}  # the next round says something else
            return prepare(*args, **kwargs)

        with patch.object(engine._entry, "prepare", hooked):  # noqa: SLF001
            out = engine.answer("How many trips are there?", "ann", conversation_id="c")
        self.assertIsNone(out.message_id, out.message)

    def test_a_right_taken_away_while_words_are_learned_is_refused(self) -> None:
        def both() -> None:
            self.learn()
            self.auth.revoke_resource("analyst", [trm.SRC])

        self.assertIsNotNone(self.ask(late=both).message_id)

    def test_what_a_person_decides_about_a_word_still_counts_at_once(self) -> None:
        def decide() -> None:
            learner = self.learner()
            self.assertTrue(learner.step())
            self.assertTrue(learner.add_name("trips.freight", "carriage fee", by="admin"))

        self.assertEqual(self.ask(late=decide).message_id, "MSG-ACC-02")


class SharedNameTest(_Case):
    def test_the_entry_the_name_fits_best_keeps_it_and_only_a_tie_drops_both(self) -> None:
        def table(name: str) -> Any:
            return types.SimpleNamespace(id=name, kind=gm.TABLE, table=name, column="", name=name.replace("_", " "),
                                         role=gm.R_TABLE, state="")

        checks = ll.Checks(types.SimpleNamespace(entries=[table(n) for n in ("film", "film_text", "store", "shop", "staff")]),
                           config_service=self.world.svc)
        said = lambda names, one="", meaning="": {"names": names, "one": one, "meaning": meaning}  # noqa: E731
        owner = checks.shared({
            "film": said(["movie", "branch"], "a single movie"),
            "film_text": said(["Movies"], "the text of a movie"),  # film is the plain thing: it keeps the word
            "store": said(["outlet", "counter", "branch"], "one branch of the business"),  # its row sentence says "branch"
            "shop": said(["outlet"], "a place"),
            "staff": said(["counter"], "a person")})
        self.assertEqual(owner[checks.one("movie")], "film")
        self.assertEqual([checks.one(w) for w in ("movies", "cities", "taxes", "prices")],
                         [checks.one(w) for w in ("movie", "city", "tax", "price")])
        self.assertEqual(owner[checks.one("branch")], "store")
        self.assertEqual((owner[checks.one("outlet")], owner[checks.one("counter")]), ("", ""))  # a real tie


class SentTest(_Case):
    def test_nothing_personal_hidden_or_from_a_row_is_sent_and_an_unknown_role_is_left_out(self) -> None:
        learner = self.learner()
        _knowledge, _generation, snapshot, build, hidden = learner._source()  # noqa: SLF001
        personal = {e.column for e in build.entries if e.role == gm.R_PERSONAL}
        items = ll.table_inputs(build, snapshot, hidden)
        said = json.dumps([i["sent"] for i in items]) + "".join(ll.thing_input(i)[0] for i in items)
        self.assertNotIn('"unknown"', said)
        self.assertNotIn("EUR", said)
        self.assertFalse(personal & {c for i in items for c in i["columns"]})


if __name__ == "__main__":
    unittest.main()
