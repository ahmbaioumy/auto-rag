"""run-ask-plan: the plans code writes for a question. A condition nothing expresses gives no reading; a column the person may
not see is not in the list and so can never be offered."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

from autorag.engine import answer_router as ar
from autorag.engine import plan_way
from autorag.engine import question_plan as qp
from autorag.engine.answer_engine import Answer, AnswerEngine, Calculation
from autorag.tests.test_question_plan import ENTRIES

WORDS = qp.words_of_the_app()


def _plans(question: str, entries=ENTRIES, values=()):
    return [form for form, _ in plan_way.candidates(question, entries, list(values), WORDS)]


class PlansByWords(unittest.TestCase):
    def test_a_question_said_another_way_is_read(self) -> None:
        first = _plans("What is the total invoice sales amount?")[0]
        self.assertEqual((first["operation"], first["column"]), ("sum", "Invoice.Total"))

    def test_a_condition_the_plan_cannot_express_gives_no_reading(self) -> None:
        for question in ("What is the total of unpaid invoices?", "How many invoices are late?",
                         "What is the total of invoices not in Canada?"):
            self.assertEqual(_plans(question, values=[("Invoice.Country", "Canada")]), [], question)

    def test_a_said_value_is_a_filter_and_a_split_without_a_column_gives_nothing(self) -> None:
        first = _plans("What is the total of invoices in Canada?", values=[("Invoice.Country", "Canada")])[0]
        self.assertEqual(first["filters"], [{"column": "Invoice.Country", "value": "Canada"}])
        self.assertEqual(_plans("What is the total of invoices for each planet?"), [])

    def test_a_column_cut_by_rights_is_never_offered(self) -> None:
        seen = [e for e in ENTRIES if e["id"] != "Invoice.Total"]
        self.assertNotIn("Invoice.Total", [f["column"] for f in _plans("What is the total invoice sales amount?", seen)])


def _entry(i, role, ops=(), group=False, kind="column", date="OrderDate"):
    table = i.split(".")[0]
    return {"id": i, "kind": kind, "table": table, "name": i.split(".")[-1], "role": role, "group": group,
            "operations": list(ops), "waiting": [], "meaning": "", "date": date}


SHOP = [
    _entry("orders", "unknown", ["rows"], kind="table"),
    _entry("orders.OrderDate", "date", ["last"]),
    _entry("orders.ShippedDate", "date", ["last"]),
    _entry("orders.ShipCountry", "group", ["different"], group=True),
    _entry("lines", "unknown", ["rows"], kind="table", date=""),
    _entry("lines.Price", "amount", ["sum", "average", "largest"], date=""),
]


class TheReviewRulings(unittest.TestCase):
    """PM ruling on review r8s, a to f."""

    def test_a_the_sentence_names_the_date_and_today(self) -> None:
        form = {"operation": "rows", "column": "orders", "filters": [], "split": [], "year": 2017, "month": 0, "top": 0}
        self.assertIn("OrderDate", qp.sentence(form, SHOP))
        self.assertIn("up to today", qp.sentence({**form, "year": 0}, SHOP))

    def test_a_a_verb_of_another_date_gives_no_reading_and_says_why(self) -> None:
        why: list = []
        found = plan_way.candidates("How many orders were shipped in 2017?", SHOP, [], WORDS, why)
        self.assertEqual(found, [])
        self.assertEqual(why[0][0], "PLAN-SAY-OTHER-DATE")

    def test_b_a_line_amount_says_so_and_is_never_offered_as_the_order(self) -> None:
        form = {"operation": "average", "column": "lines.Price", "filters": [], "split": [], "year": 0, "month": 0,
                "top": 0}
        self.assertIn("single", qp.sentence(form, SHOP))
        why: list = []
        self.assertEqual(plan_way.candidates("What is the average order value?", SHOP, [], WORDS, why), [])
        self.assertEqual(why[0][0], "PLAN-SAY-PER-WHOLE")


class WordsAlone(unittest.TestCase):
    def test_units_on_order_are_not_units_sold(self) -> None:
        entries = [_entry("products", "unknown", ["rows"], kind="table", date=""),
                   dict(_entry("products.UnitsOnOrder", "quantity", ["sum"], date=""), name="units on order")]
        self.assertEqual(plan_way.candidates("How many units were sold?", entries, [], WORDS), [])


class _Offer(unittest.TestCase):
    def setUp(self) -> None:
        self.entries = [dict(e) for e in ENTRIES]
        self.catalogue = SimpleNamespace(entries=("v1",), source_id="s", model_fingerprint="m1",
                                         model=SimpleNamespace(tables=(), measures=(), dimensions=()))
        self.access = ("role", 1)
        self.hidden: tuple = ()
        engine = SimpleNamespace(
            _tls=SimpleNamespace(), catalogue_now=lambda: self.catalogue,
            _service=SimpleNamespace(engine_setting=lambda section, key: {
                "question_plan_choices": 3, "release_records_max": 10}.get(key, WORDS)),
            _ask_back=SimpleNamespace(_access=lambda pid: self.access, _members=lambda pid: ()),
            _gate=SimpleNamespace(check=lambda pid, paths: SimpleNamespace(allowed=True)),
            _hidden=lambda: self.hidden, _hidden_now_pass=lambda out: out, _worded=lambda out: out,
            _record=lambda *a, **k: None, _clean=lambda w: w,
            calculate=lambda form, pid: self.fail("a number was asked for"))
        self.way = plan_way.PlanWay(engine)
        for target, name, value in ((self.way, "_listing", lambda c, p: self.entries),
                                    (self.way, "_computes", lambda f, p: None),
                                    (self.way, "_everything", lambda c: self.entries),
                                    (plan_way.cg, "prepare", lambda *a, **k: SimpleNamespace(columns=()))):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def offer(self):
        return self.way.offer("What is the total invoice sales amount?", "ann", "c")


class TheOfferStaysTrue(_Offer):
    def test_c_a_changed_catalogue_offers_again_and_gives_no_number(self) -> None:
        button = self.offer().choices[0].value
        self.catalogue.entries = ("v2",)
        again = self.way.clicked(button, "ann", "c")
        self.assertEqual(again.message_id, plan_way.ASK)

    def test_a_figure_without_the_right_is_not_replaced_by_another(self) -> None:
        everything = list(self.entries)
        self.way._everything = lambda catalogue: everything
        self.entries = [e for e in everything if e["id"] != "Invoice.Total"]
        out = self.offer()
        self.assertFalse(out.choices if out else ())

    def test_d_a_hidden_name_is_on_no_button(self) -> None:
        self.hidden = ("Total",)
        out = self.offer()
        self.assertNotIn("Total", " ".join(c.value for c in (out.choices if out else ())))


class TheModelReads(_Offer):
    def setUp(self) -> None:
        super().setUp()
        settings = {"question_plan_choices": 3, "release_records_max": 10, "question_plan_thinking": "automatic",
                    "question_plan_ai_seconds": 1, "question_plan_think_seconds": 1, "question_plan_ai_tokens": 1, "question_plan_think_tokens": 1,
                    "question_plan_limits": {"year_first": 2000, "year_last": 2030, "most_filters": 1, "most_splits": 1,
                                             "most_unknown": 1, "value_length": 9, "top_most": 9}}
        self.way.engine._service = SimpleNamespace(engine_setting=lambda s, k: settings.get(k, WORDS),
                                                   load_prompt=lambda key: "read")
        self.thought: list = []
        good = {"operation": "sum", "column": "Invoice.Freight", "filters": [], "split": [], "year": 0, "month": 0, "top": 0}
        forms = {False: {**good, "year": 1999}, True: good}  # the first plan invents a year: the checks reject it

        def plan_form(question, principal_id, **more):
            self.thought.append(more["think"])
            return forms[more["think"]]

        self.way.engine._tls.planner = SimpleNamespace(plan_form=plan_form)

    def test_a_rejected_plan_is_thought_about_and_the_model_stands_first(self) -> None:
        out = self.way.offer("What is the total freight?", "ann", "c")
        self.assertEqual(self.thought, [False, True])
        self.assertIn("Freight", out.choices[0].value)

    def test_a_late_model_leaves_the_readings_written_by_code(self) -> None:
        self.way.engine._tls.planner = SimpleNamespace(plan_form=lambda *a, **k: None)
        self.assertIn("Total", self.offer().choices[0].value)


class OneReleaseForAllParts(unittest.TestCase):
    def test_f_rights_that_changed_between_the_parts_give_no_number(self) -> None:
        answer = Answer(ar.METRIC, text="1")
        engine = SimpleNamespace(_ask_back=SimpleNamespace(_access=lambda pid: 2), _record=lambda *a, **k: None,
                                 _gate=SimpleNamespace(check=lambda p, r: SimpleNamespace(allowed=True)))
        out = AnswerEngine._one_release(engine, Calculation(answer, ((("a",), 1),), ""), 1, "ann", ())
        self.assertEqual(out.answer.message_id, "PLAN-SAY-CHANGED")
        self.assertEqual(out.rows, ())


if __name__ == "__main__":
    unittest.main()
