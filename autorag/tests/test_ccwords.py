"""ccwords: a state said as what happened in a period, on a table with two dates, is never read on one of them silently."""
import json
import types
import unittest

from autorag.engine import generated_measures as gm
from autorag.engine import layer_learn as ll
from autorag.engine import plan_rules
from autorag.tests import test_app3_rights as tr
from autorag.ui import understood_pages as up
from autorag.tests import test_run_measures as trm
from autorag.tests import test_run_rates as rr

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816

SAID = ["goods sent back", "goods sent back share", "share sent back in March", "7 day send back share"]


class _Model:
    def ready_adapter(self):
        return self

    def idle(self):
        return True

    def learn_form(self, text, *, schema, **_):
        properties = schema["properties"]
        if "asked_as" in properties:
            return {"asked_as": SAID}
        if "numbers" in properties:
            return {"numbers": []}
        sent = json.loads(text)
        if "phrases" in properties:
            self.sent = sent
            return {"phrases": [
                {"column": "returned", "value": "yes", "asked_as": ["came back"]},
                {"column": "returned", "value": "no", "asked_as": ["never came back", "kept by buyer in March"]},
                {"column": "shop", "value": "North", "asked_as": ["polar outlet"]},
                {"column": "days_to_return", "value": "", "asked_as": ["lingered for"]}]}
        if "one" in properties:
            return {"one": [], "many": [], "figures": [], "events": []}
        return {"table_is": "What is kept here.", "one_row_is": "one row", "table_names": [],
                "columns": [{"column": c["name"], "meaning": "A value.", "everyday_names": [], "asked_as": []}
                            for c in sent["columns"]]}


class TypedRate(rr._Base):  # noqa: SLF001
    """A rate asked in the words the model suggested: "Do you mean ...?", never a number at once."""

    make = staticmethod(rr._returns)  # noqa: SLF001

    def test_the_suggested_words_give_a_card_and_the_card_the_number(self):
        self._world((rr.rates.Definition("Return share", "", (rr._part("", ("returned", "=", "yes")),), (rr._part(),)),))  # noqa: SLF001
        plain = self.world.svc.engine_setting
        self.world.svc.engine_setting = lambda section, key: True if key == "asking_words" else plain(section, key)
        knowledge = types.SimpleNamespace(store=self.world.store, source_id=trm.SRC, _pack={})
        ll.Learner(lambda: knowledge, _Model(), self.world.svc).step()
        engine = self.world.engine(self.auth)
        asked = engine.answer("goods sent back share", "ann", conversation_id="c")
        self.assertTrue(asked.choices, asked.message or asked.text)
        out = engine.answer(asked.choices[0].value, "ann", conversation_id="c")
        self.assertIsNone(out.message_id, out.message)
        want = self._sql("SELECT 100.0*SUM(returned)/COUNT(*) FROM sales")[0][0]
        self.assertAlmostEqual(float(trm._number(self, out)), want, places=2)  # noqa: SLF001
        entry = next(e for e in engine._catalogue_for(self.world.store.active_generation()).entries  # noqa: SLF001
                     if e.kind == gm.RATE)
        words = {w for w, origin, _ in entry.names if origin == "ai"}
        self.assertEqual(words, {"goods sent back", "goods sent back share"})  # no month, no number it does not have

    def test_one_yes_for_the_ticked_words_and_a_no_stays(self):
        self.test_the_suggested_words_give_a_card_and_the_card_the_number()
        admin = types.SimpleNamespace(store=self.world.store)
        data = {"suggested": []}
        entry = next(e for e in self.world.engine(self.auth)._catalogue_for(  # noqa: SLF001
            self.world.store.active_generation()).entries if e.kind == gm.RATE)
        data["entries"], data["protected"] = {entry.id: entry}, {}
        data["suggested"] = up._suggested(data)  # noqa: SLF001
        self.assertEqual([row["word"] for row in data["suggested"]], ["goods sent back", "goods sent back share"])
        fields = {"s_0": entry.id, "w_0": "goods sent back", "s_1": entry.id, "w_1": "goods sent back share", "t_1": "1"}
        real, up.collect = up.collect, lambda *_: data
        try:
            self.assertEqual(up.answer_words(admin, "admin", fields), "saved")
        finally:
            up.collect = real
        entry = next(e for e in self.world.engine(self.auth)._catalogue_for(  # noqa: SLF001
            self.world.store.active_generation()).entries if e.kind == gm.RATE)
        states = {w: state for w, _, state in entry.names}
        self.assertEqual(states["goods sent back share"], "confirmed")
        self.assertNotEqual(states.get("goods sent back", "rejected"), "doubtful")


class YesNoAndStatus(rr._Base):  # noqa: SLF001
    """A yes/no side, a status value and a duration asked in the words the model suggested: a card that says the condition."""

    make = staticmethod(rr._returns)  # noqa: SLF001

    def learn(self):
        self._world(())
        plain = self.world.svc.engine_setting
        self.world.svc.engine_setting = lambda section, key: True if key == "asking_words" else plain(section, key)
        knowledge = types.SimpleNamespace(store=self.world.store, source_id=trm.SRC, _pack={})
        model = _Model()
        learner = ll.Learner(lambda: knowledge, model, self.world.svc)
        learner.states = lambda: self.world.engine(self.auth).states_for_model("ann")
        learner.step()
        return self.world.engine(self.auth), model

    def card(self, engine, question, sql, shown):
        asked = engine.answer(question, "ann", conversation_id=question)
        self.assertIsNone(asked.message_id if not asked.choices else None, asked.message or asked.text)
        print(question, "->", [c.value for c in asked.choices], asked.text)
        self.assertLessEqual(len(asked.choices), 2, asked.message or asked.text)
        self.assertIn(shown, asked.choices[0].value)
        out = engine.answer(asked.choices[0].value, "ann", conversation_id=question)
        self.assertIsNone(out.message_id, out.message)
        self.assertAlmostEqual(float(trm._number(self, out)), self._sql(sql)[0][0], places=2)  # noqa: SLF001

    def test_each_side_and_a_status_value(self):
        engine, model = self.learn()
        print(model.sent)
        self.card(engine, "how many sales never came back", "SELECT COUNT(*) FROM sales WHERE returned = 0", "returned")
        self.card(engine, "how many sales came back", "SELECT COUNT(*) FROM sales WHERE returned = 1", "returned")
        self.card(engine, "how many sales polar outlet", "SELECT COUNT(*) FROM sales WHERE shop = 'North'", "North")
        out = engine.answer("how many sales not came back", "ann", conversation_id="n")
        print("NOT:", out.message or out.text, [c.value for c in out.choices or ()])


def date(name):
    return {"id": f"membership.{name.replace(' ', '_')}", "name": name, "table": "membership", "role": gm.R_DATE}


class UndatedState(unittest.TestCase):
    DATES = [date("start date"), date("end date")]

    def ask(self, question, value="lapsed", dates=None):
        return plan_rules.undated_state(question, value, "membership", self.DATES if dates is None else dates)

    def test_which_date_is_not_known(self):
        self.assertEqual(self.ask("How many memberships lapsed in March 2025?"), ["start date", "end date"])
        self.assertEqual(self.ask("How many memberships lapsed in 2025-03?"), ["start date", "end date"])

    def test_nothing_to_ask(self):
        self.assertEqual(self.ask("How many memberships lapsed?"), [])  # no period
        self.assertEqual(self.ask("How many memberships lapsed in 2025?", dates=self.DATES[:1]), [])  # one date only
        self.assertEqual(self.ask("memberships started in 2025", "started"), [])  # a date is called so
        self.assertEqual(self.ask("gold memberships in 2025", "gold"), [])  # no state said as an event


if __name__ == "__main__":
    unittest.main()
