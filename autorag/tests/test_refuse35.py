"""refuse35: a number bound to a rank word is read, and the app's own button is not judged "protected" for the exact name of
an open column or table. Invented data."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from autorag.engine import generated_measures as gm
from autorag.engine import loose_values
from autorag.engine import plan_rules
from autorag.engine import plan_way
from autorag.engine import question_plan as qp
from autorag.engine.answer_engine import AnswerEngine

WORDS = qp.words_of_the_app()


class RankedNumberTest(unittest.TestCase):
    def test_a_number_bound_to_a_rank_word(self) -> None:
        for question, top in (("top 4 genres by fee", 4), ("the 2 best genres by number of loans", 2),
                              ("top two countries by fee", 2), ("best 7 products by quantity", 7),
                              ("the 6 most ordered products", 6), ("top-3 carriers in 2024", 3),
                              ("Show 8 largest orders", 8), ("which are our 9 worst routes", 9)):
            with self.subTest(question=question):
                self.assertEqual(plan_rules.ranked_number(question, WORDS), top)

    def test_any_other_number_is_not_one(self) -> None:
        for question in ("loans in the last 30 days", "members with over 3 loans", "members with at least 3 loans",
                         "top 3 books in the last 30 days", "books rated 5 most often", "best of 2024",
                         "the 2024 top genres", "top 5% of members", "top 1.5 genres", "more than 4 most weeks"):
            with self.subTest(question=question):
                self.assertFalse(plan_rules.only_ranked_numbers(question, WORDS))


def _entry(table: str, column: str, kind: str = gm.COLUMN) -> SimpleNamespace:
    return SimpleNamespace(table=table, column=column, name=column.replace("_", " ") or table, kind=kind, role="group",
                           operations=())


class OwnButtonTest(unittest.TestCase):
    """A closed twin beside each open name: `billing_city` next to `billing_country`, `customer_id` next to the table."""

    def setUp(self) -> None:
        catalogue = SimpleNamespace(
            protected=(("customers", "customer_id", ()), ("customers", "billing_city", ()),
                       ("customers", "street_address", ()), ("customers", "email", ()),
                       ("customers", "phone", ()), ("customers", "address_state", ()),
                       ("customers", "address_country", ()), ("customers", "user_segment", ())), source_id="s",
            entries=[_entry("customers", "", gm.TABLE), *(_entry("customers", name)
                     for name in ("billing_country", "city", "state", "country", "region", "segment"))],
            model=SimpleNamespace(tables=()), metrics=(), dimension_values=(), member_reader=None)
        engine = SimpleNamespace(
            _catalogue_for=None, _catalogue=catalogue, _tls=SimpleNamespace(),
            _service=SimpleNamespace(engine_setting=lambda section, key: 0.8),
            _may_see_column=lambda *a: True, _gate=SimpleNamespace(check=lambda *a, **k: SimpleNamespace(allowed=True)))
        engine._open_name_places = AnswerEngine._open_name_places.__get__(engine)
        self.asks = lambda text, built: AnswerEngine._asks_protected(engine, text, "ann", built)

    def test_the_server_s_own_words_for_open_names_pass(self) -> None:
        for button in ("the number of customers, for each billing country of customers", "customers of customers",
                       "the number of customer, for each billing country"):
            with self.subTest(button=button):
                self.assertFalse(self.asks(button, True))

    def test_typed_or_changed_text_stays_refused(self) -> None:
        for allowed in ("the number of customers, for each billing country of customers",
                        "how many customers are in state", "count customers by region", "customers in city",
                        "how many customers by segment"):
            with self.subTest(open_text=allowed):
                self.assertFalse(self.asks(allowed, False))
        for changed in ("the number of customers, for each billing city of customers", "customer id of customers",
                        "the number of customerid", "for each billing citty of customers",
                        "show street address of customers", "group customers by email",
                        "filter customers with phone"):
            with self.subTest(text=changed):
                self.assertTrue(self.asks(changed, True))
                self.assertTrue(self.asks(changed, False))

    def test_only_a_held_button_of_this_conversation_is_one(self) -> None:
        way = SimpleNamespace(_pending={("ann", "c"): SimpleNamespace(shown={"the number of customers": None})})
        is_button = plan_way.PlanWay.is_button.__get__(way)
        self.assertTrue(is_button("the number of customers ", "ann", "c"))
        for text, who, chat in (("the number of customer", "ann", "c"), ("the number of customers", "bob", "c"),
                                ("the number of customers", "ann", "d")):
            self.assertFalse(is_button(text, who, chat))


class LooseValueTest(unittest.TestCase):
    VALUES = ("Zürich", "Gardeners", "Power Tools", "Hand Tools", "Lawn & Garden Care", "Australia", "Iraq", "Plumbing")

    def _find(self, question: str, *unknown: str):
        found = loose_values.find(question, unknown, self.VALUES, ("only", "new"), 5, 4)
        return found and (question[found[0]:found[1]], found[2])

    def test_a_value_said_the_way_people_say_it(self) -> None:
        for question, unknown, said, value in (
                ("orders from zurich", ("zurich",), "zurich", "Zürich"),
                ("how many gardener accounts", ("gardener",), "gardener", "Gardeners"),
                ("sales of plumbnig", ("plumbnig",), "plumbnig", "Plumbing"),
                ("sales of lawn garden", ("lawn", "garden"), "lawn garden", "Lawn & Garden Care"),
                ("stock of power tool", ("power", "tool"), "power tool", "Power Tools")):
            with self.subTest(question=question):
                self.assertEqual(self._find(question, *unknown), (said, [value]))

    def test_two_that_fit_are_both_given(self) -> None:
        self.assertEqual(self._find("stock of tools", "tools"), ("tools", ["Power Tools", "Hand Tools"]))

    def test_another_name_is_never_taken(self) -> None:
        for question, unknown in (("orders from Austria", "Austria"), ("orders from Iran", "Iran"),
                                  ("orders from Narnia", "Narnia"), ("only orders", "only"), ("orders of 2024", "2024")):
            with self.subTest(question=question):
                self.assertIsNone(self._find(question, unknown))

    def test_a_word_the_app_knows_is_left_alone(self) -> None:
        self.assertIsNone(self._find("orders from zurich"))


if __name__ == "__main__":
    unittest.main()
