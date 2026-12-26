"""L5b: general rules on invented tables (a lending library): thing or pieces, the first one, two steps, the month is never
lost, a condition without definition, a table where a column is needed, the order of the choices, the list counted once."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from autorag.engine.config import get_message
from autorag.engine import plan_list
from autorag.engine import plan_rules
from autorag.engine import plan_way
from autorag.engine import question_plan as qp

WORDS = qp.words_of_the_app()
LIMITS = {"year_first": 1995, "year_last": 2040, "most_filters": 3, "most_splits": 2, "most_unknown": 6, "value_length": 60,
          "top_most": 100, "most_bindings": 6}
_SUM = ["sum", "average", "smallest", "largest"]


def _entry(identifier, role, ops=(), *, kind="column", group=False, names=(), parents=(), many=None, name=""):
    table = identifier.split(".")[0]
    return {"id": identifier, "kind": kind, "table": table, "name": name or identifier.split(".")[-1], "role": role,
            "group": group, "operations": list(ops), "waiting": [], "meaning": "", "date": "", "parents": parents,
            "names": [list(n) for n in names], "ready": list(ops), "click": [], "needs_yes": [], "row": "", "usual_date": "",
            "many": many or {}}


def _library():
    return [
        _entry("book", "table", ["rows"], kind="table"),
        _entry("book.title", "group", ["different"], group=True),
        _entry("branch", "table", ["rows"], kind="table"),
        _entry("branch.name", "group", ["different"], group=True),
        _entry("copy", "table", ["rows"], kind="table", parents=("book", "branch"),
               many={"book": "copy.book_id", "branch": "copy.branch_id"}),
        _entry("copy.book_id", "id", ["different"]),
        _entry("copy.price", "amount", _SUM, parents=("book", "branch")),
        _entry("tag", "table", ["rows"], kind="table", parents=("book",)),  # a pure connection: one row per book and word
    ]


def _form(column, operation="rows", **more):
    return {"operation": operation, "column": column, "filters": [], "split": [], "year": 0, "month": 0, "top": 0,
            "bindings": [], **more}


def _said(question, form):
    return [(f["column"], f.get("counts", "")) for f in plan_rules.pieces(question, form, _library(), WORDS)]


class ThingOrPieces(unittest.TestCase):
    def test_a_count_over_a_table_with_several_rows_per_thing_offers_both(self) -> None:
        both = [("book", "things"), ("copy", "pieces")]
        self.assertEqual(_said("How many books are at each branch?", _form("book", split=["branch.name"])), both)
        self.assertEqual(_said("How many books are there to borrow?", _form("copy.book_id", "different")),
                         [("copy.book_id", "things"), ("copy", "pieces")])

    def test_the_word_different_or_the_piece_word_settles_it(self) -> None:
        self.assertEqual(_said("How many different books are at each branch?", _form("book", split=["branch.name"])),
                         [("book", "things")])
        self.assertEqual(_said("How many copy of books are at each branch?", _form("book", split=["branch.name"])),
                         [("copy", "pieces")])

    def test_a_plain_count_of_the_thing_stays_one(self) -> None:
        self.assertEqual(_said("How many books are there?", _form("book")), [("book", "")])

    def test_a_split_by_the_pieces_own_column_makes_no_new_reading(self) -> None:
        # "books per branch": the branch stands above the copy. A split by the copy's own column is not such a way:
        # the plan stays as it is (refused by the calculation), never turned into another one.
        self.assertEqual(_said("How many books are in each copy state?", _form("book", split=["copy.state"])), [("book", "")])

    def test_the_two_sentences_differ(self) -> None:
        said = [qp.plan_words(f, _library()) for f in
                plan_rules.pieces("How many books are at each branch?", _form("book", split=["branch.name"]), _library(), WORDS)]
        self.assertNotEqual(said[0], said[1])
        self.assertIn("different", said[0])
        self.assertIn("copy", said[1])


class WhatCodeFillsIn(unittest.TestCase):
    def test_most_without_a_number_is_the_first_one(self) -> None:
        form = plan_rules.completed("Which branch has the most books?", _form("book", split=["branch.name"], top=5),
                                  _library(), WORDS)
        self.assertEqual(form["top"], 1)
        form = plan_rules.completed("Which 3 branches have the most books?", _form("book", split=["branch.name"], top=3),
                                  _library(), WORDS)
        self.assertEqual(form["top"], 3)

    def test_the_month_and_year_of_the_question_are_never_lost(self) -> None:
        form = plan_rules.completed("What is the total price in March 2018?", _form("copy.price", "sum"), _library(), WORDS)
        self.assertEqual((form["year"], form["month"]), (2018, 3))

    def test_a_table_where_a_column_is_needed_is_its_one_name_column(self) -> None:
        form = plan_rules.completed("How many copies per branch?", _form("copy", split=["branch"]), _library(), WORDS)
        self.assertEqual(form["split"], ["branch.name"])


class TwoSteps(unittest.TestCase):
    def test_the_models_two_steps_are_taken_when_the_question_names_the_thing(self) -> None:
        entries = _library()
        form = _form("copy.price", "average", per="book")
        self.assertIsNotNone(plan_way.accepted("What is the average price of the copies per book?", form, entries, WORDS,
                                               ("copies",)))
        self.assertEqual(form["per"], "book")

    def test_the_form_lets_the_model_write_two_steps(self) -> None:
        branches = plan_list.schema(_library(), _library(), LIMITS)["anyOf"]
        of_copy = next(b for b in branches if "copy.price" in b["properties"]["column"]["enum"])
        self.assertIn("book", of_copy["properties"]["per"]["enum"])


class AConditionWithoutDefinition(unittest.TestCase):
    def test_the_word_is_named_and_a_word_the_layer_has_is_not(self) -> None:
        self.assertEqual(plan_rules.undefined("How many copies are late?", _library(), []), ["late"])
        entries = _library() + [_entry("copy.late", "yes_no", ["different"], group=True)]
        self.assertEqual(plan_rules.undefined("How many copies are late?", entries, []), [])


def _all(*more):
    """The whole catalogue as the engine holds it, whatever a person may see."""
    return [SimpleNamespace(id=e["id"], name=e["name"], role=e["role"], names=()) for e in _library()] + [
        SimpleNamespace(id=i, name=i.split(".")[-1], role=role, names=()) for i, role in more]


class TheTrueReason(unittest.TestCase):
    def _why(self, question, *more, tell=False, values=()):
        return plan_way.word_reason(question, _library(), _all(*more), values, WORDS, tell)

    def test_a_word_the_data_does_not_have_is_named(self) -> None:
        self.assertEqual(self._why("What is the humidity of each branch?"), ("unknown", ["humidity"]))

    def test_a_personal_column_is_protected_and_never_named(self) -> None:
        self.assertEqual(self._why("Give me the passport of each branch", ("book.passport", "personal")), ("protected", []))

    def test_a_personal_column_of_a_table_without_the_right_reads_like_an_invented_word(self) -> None:
        question = "Give me the passport of each branch"
        self.assertEqual(self._why(question, ("member.passport", "personal")), self._why(question))

    def test_the_refusal_says_no_word_back(self) -> None:
        self.assertNotIn("{", get_message("PLAN-SAY-NOT-FOUND"))

    def test_without_a_right_the_setting_decides_and_nothing_leaks(self) -> None:
        unseen = ("supplier.margin", "amount")
        question = "What is the margin of each book?"
        self.assertEqual(self._why(question, unseen), self._why(question))  # like an invented word
        self.assertEqual(self._why(question, unseen, tell=True), ("protected", []))

    def test_a_word_the_app_or_the_data_understands_is_no_reason(self) -> None:
        self.assertEqual(self._why("What is the price of each copy?"), ("", []))
        self.assertEqual(self._why("How many books are at Harbour?", values=("Harbour",)), ("", []))


class EmptyFieldsAreLeftOut(unittest.TestCase):
    def test_only_the_operation_and_the_column_must_be_written(self) -> None:
        schema = plan_list.schema(_library(), _library(), LIMITS)
        self.assertEqual(schema["required"], ["operation", "column"])
        for branch in schema["anyOf"]:
            self.assertEqual(branch["required"], ["operation", "column"])
            self.assertFalse(branch["additionalProperties"])

    def test_what_is_left_out_is_filled_and_checked_as_before(self) -> None:
        form = plan_list.filled({"operation": "rows", "column": "book"})
        self.assertIsNone(plan_way.accepted("How many books per branch?", form, _library(), WORDS))  # "per" needs a split


class TheOrderOfTheChoices(unittest.TestCase):
    def test_the_model_does_not_choose_which_fitting_figure_stands_first(self) -> None:
        code = [({"column": "a"}, ()), ({"column": "b"}, ())]
        read = [({"column": "b"}, ("sales",))]
        self.assertEqual([f["column"] for f, _ in plan_rules.ordered(code, read)], ["a", "b", "b"])
        self.assertEqual([f["column"] for f, _ in plan_rules.ordered(code[:1], read)], ["b", "a"])


class TheListIsCountedOnce(unittest.TestCase):
    def test_a_list_that_fits_is_one_call_to_the_tokenizer(self) -> None:
        calls = []
        plan_list.fit("How many books?", _library(), lambda text: calls.append(text) or len(text), 100000)
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
