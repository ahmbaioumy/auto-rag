"""The value or amount of a whole row or order is price times quantity: a price column (learnt words or not) never stands for it.
Two invented databases; the question goes through the offer, with and without a model's plan."""
from __future__ import annotations

import unittest
from unittest import mock

from autorag.engine import plan_way
from autorag.tests.test_plan_way import _entry, _Offer


def _shop(parent: str, child: str, price: str, count: str, learnt: str, ready: bool):
    ops = ["sum", "average", "smallest", "largest"]
    lines = dict(_entry(child, "unknown", ["rows"], kind="table", date=""), name=child, parents=(parent,),
                 names=[[learnt, "ai", "doubtful"]])
    column = dict(_entry(f"{child}.{price}", "price_or_rate", ["average", "smallest", "largest"], date=""),
                  parents=(parent,), names=[["price", "ai", "doubtful"], ["unit price", "ai", "doubtful"], [f"{learnt} worth", "ai", "doubtful"]])
    quantity = dict(_entry(f"{child}.{count}", "quantity", ops, date=""), parents=(parent,))
    product = dict(_entry(f"{child}.{price}*{count}", "amount", ops if ready else [], kind="product", date=""),
                   id=f"{child}.{price}*{count}", table=child, name=f"{price} times {count}", parents=(parent,),
                   waiting=[] if ready else ops)
    return [_entry(parent, "unknown", ["rows"], kind="table", date=""), lines, column, quantity, product]


SHOPS = (("repairs", "fittings", "unit_rate", "pieces", "work item"),
         ("bookings", "seats", "fare_each", "heads", "ticket row"))


class TheValueOfARow(_Offer):
    def read(self, shop, ready: bool, question: str, model: bool):
        parent, child, price, count, learnt = shop
        self.entries = _shop(parent, child, price, count, learnt, ready)
        if model:  # the model picks the price column
            form = {"operation": "average", "column": f"{child}.{price}", "filters": [], "split": [], "year": 0,
                    "month": 0, "top": 0, "words_not_understood": [], "sure": "yes"}
            self.way.engine._tls.planner = object()
            patcher = mock.patch.object(self.way, "_model_plan", lambda *a, **k: plan_way.ModelRead(
                form=dict(form), explained=(learnt,)))
            patcher.start()
            self.addCleanup(patcher.stop)
        out = self.way.offer(question, "ann", "c")
        return out, [c.value for c in (out.choices if out else ())]

    def check(self, model: bool) -> None:
        for shop in SHOPS:
            price, count, learnt = shop[2], shop[3], shop[4]
            for question in (f"What is the average value of a {learnt}?", f"What is the average amount of a {learnt}?",
                             f"What is the average {learnt} worth value?"):
                for ready in (True, False):
                    with self.subTest(shop=shop[0], question=question, ready=ready, model=model):
                        out, buttons = self.read(shop, ready, question, model)
                        alone = [b for b in buttons[:-1] if f"{price} times {count}" not in b]
                        self.assertEqual(alone, [])
                        if not ready:
                            self.assertEqual(buttons, [])

    def test_code_way(self) -> None:
        self.check(False)

    def test_model_way(self) -> None:
        self.check(True)

    def test_the_confirmed_calculation_is_on_a_card(self) -> None:
        for shop in SHOPS:
            out, buttons = self.read(shop, True, f"What is the average value of a {shop[4]}?", True)
            self.assertTrue(buttons and f"{shop[2]} times {shop[3]}" in buttons[0], out)

    def test_the_price_itself_may_be_asked(self) -> None:
        for shop in SHOPS:
            out, buttons = self.read(shop, True, f"What is the average unit price of {shop[1]}?", False)
            self.assertTrue(buttons and shop[2] in buttons[0] and "times" not in buttons[0], out)


class ALearntWordOfAPrice(_Offer):
    """Never a number at once, always a card; "cost", "price", "worth" and "total" of a row go the same way; a price
    column is called the price of one piece."""

    def read(self, shop, question: str):
        self.entries = _shop(*shop, ready=True)
        out = self.way.offer(question, "ann", "c")
        return out, [c.value for c in (out.choices if out else ())]

    def test_the_price_is_never_offered_for_the_row(self) -> None:
        for shop in SHOPS:
            parent, child, price, count, learnt = shop
            for word in ("cost", "price", "worth", "total"):
                for thing in (learnt, child):
                    question = f"What is the average {word} of {thing}?"
                    with self.subTest(question=question):
                        _, buttons = self.read(shop, question)
                        self.assertEqual([b for b in buttons[:-1] if f"{price} times {count}" not in b], [])

    def test_one_piece_is_said_so_on_a_card(self) -> None:
        for shop in SHOPS:
            for question in (f"What is the average unit price of {shop[1]}?", f"What is the average price?"):
                with self.subTest(question=question):
                    out, buttons = self.read(shop, question)
                    self.assertTrue(buttons, out)  # a card: the harness fails if a number is asked for
                    self.assertIn("price of one piece", buttons[0])
                    self.assertNotIn(f"average of {shop[2]}", out.message)

    def test_a_follow_up_with_a_learnt_word_is_not_answered_at_once(self) -> None:
        for parent, child, price, count, learnt in SHOPS:
            entries = _shop(parent, child, price, count, learnt, True)
            last = {"column": f"{child}.{count}", "operation": "average", "filters": [], "split": []}
            form = {**last, "column": f"{child}.{price}"}
            self.assertFalse(plan_way._letter_for_letter(f"and the {learnt} worth?", last, form, entries))  # noqa: SLF001


del _Offer
if __name__ == "__main__":
    unittest.main()
