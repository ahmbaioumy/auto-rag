"""L5d: when the figure the words fit best waits, is hidden or can not be added up, no other figure takes its place. Invented
shop: price x quantity of a basket line, and the cost of shipping."""

from __future__ import annotations

import unittest

from autorag.engine import plan_rules
from autorag.engine import question_plan as qp

WORDS = qp.words_of_the_app()


def _entry(identifier, role, ready=(), *, waits=(), kind="column", name="", names=()):
    return {"id": identifier, "kind": kind, "table": identifier.split(".")[0], "name": name or identifier.split(".")[-1],
            "role": role, "group": False, "operations": list(ready), "waiting": list(waits), "meaning": "", "date": "",
            "parents": (), "names": [list(n) for n in names], "ready": list(ready), "click": [], "needs_yes": list(waits),
            "row": "", "usual_date": ""}


def _shop(product_ready=False, parcel_names=()):
    done, waits = (["sum"], []) if product_ready else ([], ["sum"])
    return [
        _entry("basket", "table", ["rows"], kind="table"),
        _entry("basket.price*qty", "amount", done, waits=waits, kind="product", name="price times qty"),
        _entry("basket.price", "price_or_rate", ["average"]),
        _entry("basket.qty", "quantity", ["sum"]),
        _entry("parcel", "table", ["rows"], kind="table"),
        _entry("parcel.shipping_cost", "amount", ["sum"], name="shipping cost", names=parcel_names),
    ]


def _rule(question, entries, everything=None):
    return plan_rules.no_substitute(question, everything or entries, entries, WORDS)


class NoOtherFigureTakesItsPlace(unittest.TestCase):
    def test_a_waiting_sales_figure_is_not_replaced_by_shipping_cost(self) -> None:
        for question in ("What are the total sales?", "What is our revenue?", "How much did we sell?"):
            rule = _rule(question, _shop())
            self.assertIsNotNone(rule, question)
            self.assertNotIn("parcel.shipping_cost", rule.allowed, question)
            self.assertEqual((rule.why, rule.target["id"]), ("waits", "basket.price*qty"), question)

    def test_a_figure_with_its_own_or_a_confirmed_name_may_still_be_offered(self) -> None:
        # the admin called the shipping cost "sales": it is then the figure that fits best, and it is ready
        self.assertIsNone(_rule("What are the total sales?", _shop(parcel_names=(("sales", "admin", "confirmed"),))))
        self.assertIsNone(_rule("What is the total shipping cost?", _shop()))

    def test_a_name_only_the_ai_drafted_is_not_enough(self) -> None:
        rule = _rule("What are the total sales?", _shop(parcel_names=(("sales", "ai", "doubtful"),)))
        self.assertNotIn("parcel.shipping_cost", rule.allowed)

    def test_nothing_changes_once_the_figure_is_confirmed_or_for_a_count(self) -> None:
        self.assertIsNone(_rule("What are the total sales?", _shop(product_ready=True)))
        self.assertIsNone(_rule("How many sales are there?", _shop()))

    def test_a_figure_without_the_right_or_that_can_not_be_added_up_blocks_too(self) -> None:
        seen = [e for e in _shop(product_ready=True) if e["kind"] != "product"]
        rule = _rule("What are the total sales?", seen, _shop(product_ready=True))
        self.assertEqual((rule.why, "parcel.shipping_cost" in rule.allowed), ("unseen", False))
        rule = _rule("What is the total price?", _shop())  # a price is not added up, and nothing stands in for it
        self.assertEqual((rule.why, rule.target["id"], rule.allowed), ("not_summable", "basket.price", frozenset()))


if __name__ == "__main__":
    unittest.main()
