"""run-layer L3: meanings and everyday names learned after a Build, and the code checks on them.

RED FIRST (what fails on L1): there is no `layer_learn`, so a built layer never gets a meaning or an everyday name.

Real SQLite file, real build and publish; the model is a stand-in that writes what each case needs.
"""

from __future__ import annotations

import json
import types
import unittest
from typing import Any

from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_layer as kl
from autorag.engine import layer_learn as ll
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_catalog as trc
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816


class _Model:
    """Stands in for AiRunner: one reply per table, in the asked form."""

    def __init__(self) -> None:
        self.ready: Any = object()
        self.asked: list[dict[str, Any]] = []
        self.stop_after: int | None = None
        self.bad: set[str] = set()
        self.extra: dict[str, list[str]] = {}

    def ready_adapter(self) -> Any:
        return self.ready

    def idle(self) -> bool:
        return True

    def learn_form(self, text: str, *, schema: Any, **_: Any) -> Any:
        sent = json.loads(text)
        if self.stop_after is not None and len(self.asked) >= self.stop_after:
            self.ready = None
            return None
        self.asked.append(sent)
        table = sent["table"]
        if table in self.bad:
            return {"table_is": "x", "columns": []}
        return {"table_is": f"Journeys kept in {table}.", "one_row_is": "one journey",
                "table_names": ["haulage run", "run records", f"{table} table", "late run", "12 runs", *self.extra.get(table, [])],
                "columns": [{"column": c["name"], "meaning": f"What {c['name']} holds.",
                             "everyday_names": [f"spoken {c['name'].replace('_', ' ')}"[:40], "shared word"],
                             "asked_as": ["haul money"]} for c in sent["columns"]]}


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
    def test_one_call_per_table_one_publish_and_only_what_passes_the_checks(self) -> None:
        before = self.world.store.active_generation()
        learner = self.learner()
        self.assertEqual(learner.status()["done"], 0)
        tables = learner.step()
        self.assertEqual((tables, len(self.model.asked)), (learner.status()["total"],) * 2)
        self.assertEqual(self.world.store.active_generation(), before + 1)
        self.assertEqual(learner.status()["done"], tables)
        trips = self.words("trips")
        self.assertEqual(trips["haulage run"], (kl.AI, kl.DOUBTFUL))
        self.assertIn("run", trips)  # "run records": the filler word is gone
        for refused in ("trips table", "late run", "12 runs"):
            self.assertNotIn(refused, trips)
        freight, price = self.words("trips.freight"), self.words("trips.unit_price")
        self.assertEqual(freight["haul money"], (kl.AI, kl.DOUBTFUL))
        self.assertIn("shared word", freight)  # the same name on two entries: both keep it
        self.assertIn("shared word", price)
        self.assertEqual(self.entries()["trips"].row, "one journey")
        self.assertEqual(self.entries()["trips.freight"].meaning, "What freight holds.")
        self.assertEqual(learner.step(), 0)  # nothing changed: nothing asked again
        self.assertEqual(len(self.model.asked), tables)

    def test_a_broken_off_run_goes_on_and_a_bad_reply_stays_not_learned(self) -> None:
        total = self.learner().status()["total"]
        self.model.stop_after = 1
        self.assertEqual(self.learner().step(), 1)
        self.assertEqual(self.learner().status()["done"], 1)
        self.model.ready, self.model.stop_after = object(), None
        self.model.bad = {"tolls" if self.model.asked[0]["table"] != "tolls" else "legs"}
        self.assertEqual(self.learner().step(), total - 2)  # a new learner: the app was closed in between
        self.assertEqual(self.learner().status()["done"], total - 1)
        self.assertEqual(len({a["table"] for a in self.model.asked}), total)

    def test_the_admin_adds_and_deletes_and_learn_again_keeps_it_deleted(self) -> None:
        learner = self.learner()
        learner.step()
        self.assertTrue(learner.add_name("trips.freight", "carriage fee", by="admin"))
        for refused in ("unpaid freight", "freight in March", "tolls", "EUR"):
            self.assertFalse(learner.add_name("trips.freight", refused, by="admin"), refused)
        self.assertTrue(learner.reject_name("trips.freight", "haul money", by="admin"))
        learner.learn_now(again=True)
        self.assertTrue(learner.step())
        words = self.words("trips.freight")
        self.assertEqual(words["carriage fee"], (kl.ADMIN, kl.CONFIRMED))
        self.assertEqual(words["haul money"], (kl.ADMIN, kl.REJECTED))


class SentTest(_Case):
    def test_nothing_personal_hidden_or_from_a_row_is_sent_and_an_unknown_role_is_left_out(self) -> None:
        learner = self.learner()
        _knowledge, _generation, snapshot, build, hidden = learner._source()  # noqa: SLF001
        personal = {e.column for e in build.entries if e.role == gm.R_PERSONAL}
        items = ll.table_inputs(build, snapshot, hidden)
        said = json.dumps([i["sent"] for i in items])
        self.assertNotIn('"unknown"', said)
        self.assertNotIn("EUR", said)
        self.assertFalse(personal & {c for i in items for c in i["columns"]})


if __name__ == "__main__":
    unittest.main()
