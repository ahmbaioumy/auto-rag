import unittest
from types import SimpleNamespace

from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm
from autorag.tests import test_stable_beginning as sb
from autorag.engine import generated_measures as gm

setUpModule = tr.setUpModule
tearDownModule = tr.tearDownModule

QUESTIONS = """What is the total amount in orders?
What is the amount in orders?
Total amount of orders
What is the total money in orders?
How much is in orders?
How much did orders come to?
What is the total amount of our orders, please?
What do all orders add up to?
What is the total of orders?
What is the total in orders?
What is the total discount rate in orders?
What is the total amount in orders by status and region?
What is the total amount in orders by region?
What is the total amount in orders for each customer region?
What is the total amount in payments and orders?
What is the total amount in orders with customers?
What is the total amount in orders per status?
How much amount is there per order date?
What is the total orders amount by ship date?
What is the total amount in orders that were shipped?
What is the total order date amount?
What is the total status amount in orders?
What is the total customer amount in orders?
What is the total amount of stock in orders?
What is the total amount of items in orders?
How much was the amount in orders in total?
What amount did customers have in orders?
What is the total amount in orders of customers in a region?
How much amount came from payments?
What amount came from orders?
How much came from payments?
How many orders are stored?""".splitlines()


class Probe(unittest.TestCase):
    def test_walk(self):
        world, auth = trm._ready(self)
        gm.confirm_one(world.store, world.model(), "orders.amount", gm.SUM, by="admin", audit=world.audit, config_service=world.svc)
        shipped = world.svc.engine_setting
        world.svc.engine_setting = lambda s, k: ("on" if (s, k) == ("answer", "read_whole_sentence") else shipped(s, k))
        for n, q in enumerate(QUESTIONS):
            calls = []
            def plan_form(question, principal_id, **more):
                if "question" in more["schema"].get("properties", {}):
                    calls.append("rewrite")
                    return {"question": "What is the total amount in orders?"}
                calls.append("direct")
                return {"operation": "sum", "column": "orders.amount", "filters": [], "split": [], "year": 0, "month": 0,
                        "top": 0, "bindings": [{"words": "amount", "entry": "orders.amount"}], "words_not_understood": []}
            ai = SimpleNamespace(plan_form=plan_form, count_tokens=lambda t: len(t) // 4, enabled=lambda: True,
                                 ready_adapter=lambda: object())
            engine = world.engine(auth)
            card = engine.answer(q, "ann", conversation_id=f"c{n}", ai=ai)
            out = ""
            if card.choices:
                picked = engine.answer(card.choices[0].value, "ann", conversation_id=f"c{n}", ai=ai)
                out = f"{picked.message_id} {picked.text!r}"
            print("WALK", repr(q), calls, card.message_id, [c.label for c in card.choices], out)

    def test_stable(self):
        for user in ("ann", "eve"):
            sb.StableBeginning.setUp(self)
            self.auth.ensure_role("closed")
            self.auth.grant_resource("closed", list(sb.mb.table_paths(("payments",), trm.SRC)), deny_rule=True)
            self.auth.create_user("eve", sb.ta._PW, roles=("analyst", "closed"), must_change=False)
            engine = self.world.engine(self.auth)
            ahead = engine._plan_way.beginnings(user, self.ai)
            self.ai.warmed += ahead
            for n, q in enumerate(QUESTIONS):
                self.ai.systems.clear()
                out = engine.answer(q, user, conversation_id=f"s{n}", ai=self.ai)
                print("STABLE", user, repr(q), [w for w, _ in self.ai.systems], out.message_id, len(out.choices))

    def test_stable_off_and_way1(self):
        for name, settings in (("off", {"read_stable_beginning": "off"}), ("way1", {"read_whole_sentence": "off", "read_words": "off"}),
                               ("first", {})):
            sb.StableBeginning.setUp(self)
            self.settings.update(settings)
            if name == "first":
                self.ai.reads_ahead = lambda: True
            engine = self.world.engine(self.auth)
            for n, q in enumerate(QUESTIONS):
                self.ai.systems.clear()
                out = engine.answer(q, "ann", conversation_id=f"w{n}", ai=self.ai)
                print("MODE", name, repr(q), [w for w, _ in self.ai.systems], out.message_id,
                      [m.message_id for m in out.answer_notes], len(out.choices))
