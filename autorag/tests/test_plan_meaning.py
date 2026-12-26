"""The meaning model helps to find the column, group or table for the person's own word: always offered and named, never
silent. Made-up scores; the real model is tested in test_meaning_ranker.py."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from autorag.engine import meaning_ranker
from autorag.engine import plan_way
from autorag.engine import question_plan

WORDS = question_plan.words_of_the_app()


def _entry(identifier, role="unknown", operations=(), group=False, name="", meaning="", kind="column"):
    table = identifier.split(".")[0]
    return {"id": identifier, "kind": kind, "table": table, "name": name or identifier.split(".")[-1], "role": role,
            "operations": list(operations), "waiting": [], "meaning": meaning, "group": group, "date": ""}


ORDERS = [
    _entry("Orders", operations=["rows"], kind="table"),
    _entry("Orders.LineAmount", "amount", ["sum"], name="Line amount", meaning="Amount billed on each order line"),
    _entry("Staff", operations=["rows"], kind="table"),
    _entry("Staff.Name", "group", ["different"], group=True),
    _entry("Customers", operations=["rows"], kind="table"),
]


class _Ranker:
    def __init__(self, known: dict[tuple[str, str], float] | None = None) -> None:
        self.known = known or {}
        self.calls: list[tuple[list[str], list[str]]] = []
        self.prepared: list[list[str]] = []

    def rank_many(self, terms: list[str], texts: list[str]) -> list[list[float]]:
        self.calls.append((terms, texts))
        return [[self.known.get((term, text.split(" of ")[0]), 0.0) for text in texts] for term in terms]

    def prepare(self, texts: list[str]) -> None:
        self.prepared.append(list(texts))


def _read(question, scores, values=(), protected=()):
    return plan_way._readings(question, ORDERS, list(values), WORDS, None, scores, 0.4)


class OwnWords(unittest.TestCase):
    def test_a_word_of_the_meaning_text_is_named_never_silent(self) -> None:
        plans = plan_way.candidates("line amount billed", ORDERS, [], WORDS)
        self.assertIn(("Orders.LineAmount", ("billed",)), [(form["column"], explained) for form, explained in plans])

    def test_a_word_no_name_holds_is_read_by_meaning_and_named(self) -> None:
        self.assertEqual(plan_way.candidates("takings", ORDERS, [], WORDS), [])
        form, explained, read = _read("takings", {"takings": {"Orders.LineAmount": 0.8}})[0]
        self.assertEqual((form["column"], explained, read),
                         ("Orders.LineAmount", ("takings",), (("takings", "Orders.LineAmount"),)))

    def test_the_group_is_read_by_meaning(self) -> None:
        scores = {"employee": {"Staff.Name": 0.7}}
        form, _explained, read = _read("total line amount per employee", scores)[0]
        self.assertEqual((form["column"], form["split"]), ("Orders.LineAmount", ["Staff.Name"]))
        self.assertIn(("employee", "Staff.Name"), read)

    def test_the_counted_table_is_read_by_meaning(self) -> None:
        form, _explained, read = _read("how many clients", {"clients": {"Customers": 0.7}})[0]
        self.assertEqual((form["operation"], form["column"]), ("rows", "Customers"))
        self.assertEqual(read, (("clients", "Customers"),))

    def test_a_word_that_names_another_table_is_never_read_as_this_one(self) -> None:
        entries = [*ORDERS, _entry("Artist", operations=["rows"], kind="table"),
                   _entry("Artist.Name", "group", ["different"], group=True),
                   _entry("Genre", operations=["rows"], kind="table")]
        found = plan_way._readings("total line amount per genre", entries, [], WORDS, None,
                                   {"genre": {"Artist.Name": 0.9}}, 0.4)
        self.assertEqual([form for form, _, _ in found if form["split"] == ["Artist.Name"]], [])

    def test_two_words_are_one_term(self) -> None:
        self.assertIn("sales person", plan_way.terms_of("total per sales person", WORDS))
        scores = {"sales person": {"Staff.Name": 0.8}, "person": {"Staff.Name": 0.2}}
        _form, _explained, read = _read("total line amount per sales person", scores)[0]
        self.assertIn(("sales person", "Staff.Name"), read)

    def test_two_words_that_fit_worse_together_explain_nothing(self) -> None:
        scores = {"takings": {"Orders.LineAmount": 0.9}, "takings nonsense": {"Orders.LineAmount": 0.6}}
        self.assertEqual(_read("takings nonsense", scores), [])

    def test_conditions_numbers_values_and_unmatched_words_are_never_explained(self) -> None:
        all_fit = {term: {"Orders.LineAmount": 0.9} for term in ("takings", "not", "not takings", "late")}
        for question in ("not takings", "late takings", "takings nonsense"):
            with self.subTest(question=question):
                self.assertEqual(_read(question, all_fit), [])
        self.assertNotIn("dubai", " ".join(plan_way.terms_of("takings Dubai", WORDS, ["Dubai"])))

    def test_two_questions_get_the_reason_and_no_reading(self) -> None:
        why: list = []
        found = plan_way.candidates("what is the line amount and how many orders", ORDERS, [], WORDS, why)
        self.assertEqual((found, why[0][0]), ([], "MSG-SEM-115"))

    def test_a_word_that_is_a_name_keeps_its_name(self) -> None:
        entries = [*ORDERS, _entry("Orders.Takings", "amount", ["sum"], meaning="Money collected")]
        found = plan_way._readings("takings", entries, [], WORDS, None, {"takings": {"Orders.LineAmount": 0.95}}, 0.4)
        self.assertEqual([form["column"] for form, _, _ in found][:2], ["Orders.Takings"])


class TheCallToTheModel(unittest.TestCase):
    def test_all_words_in_one_call_and_only_visible_texts(self) -> None:
        ranker = _Ranker()
        engine = SimpleNamespace(_store=None, catalogue_now=lambda: catalogue,
                                 _service=SimpleNamespace(engine_setting=lambda *_: {"default": 0.4}))
        catalogue = SimpleNamespace(model_fingerprint="m", entries=(), meaning_texts={
            "Orders.LineAmount": "Line amount of Orders.", "Orders.Secret": "Secret salary of Orders."})
        planner = plan_way.PlanWay(engine, ranker=ranker)

        planner._term_scores(catalogue, [ORDERS[1]], "takings of the sales person", WORDS, [])

        self.assertEqual(len(ranker.calls), 1)
        self.assertIn("sales person", ranker.calls[0][0])
        self.assertEqual(ranker.calls[0][1], ["Line amount of Orders."])

    def test_changed_build_prepares_its_new_catalogue_texts(self) -> None:
        first = SimpleNamespace(model_fingerprint="first", meaning_texts={"a": "First text"}, entries=())
        second = SimpleNamespace(model_fingerprint="second", meaning_texts={"b": "Second text"}, entries=())
        ranker = _Ranker()
        planner = plan_way.PlanWay(SimpleNamespace(_store=None, catalogue_now=lambda: first), ranker=ranker)

        planner._build_texts(second)
        planner._preparing.join(5)

        self.assertEqual(ranker.prepared, [["First text"], ["Second text"]])

    def test_incomplete_or_non_finite_scores_are_rejected(self) -> None:
        for rows in ([], [[]], [[float("nan")]], [[float("inf")]]):
            with self.subTest(rows=rows):
                with self.assertRaises(ValueError):
                    meaning_ranker.rank_visible_terms(["spent"], [ORDERS[1]],
                                                      SimpleNamespace(rank_many=lambda *_: rows))


if __name__ == "__main__":
    unittest.main()
