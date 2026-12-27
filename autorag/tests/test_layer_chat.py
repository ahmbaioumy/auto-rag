"""Layer L5: the model gets the layer (per person), a form that can not take a wrong column, and its words are checked. Invented
names; the AI's names come with L3."""

from __future__ import annotations

import datetime as _dt
import unittest
from types import SimpleNamespace
from unittest import mock

from autorag.engine import app_model
from autorag.engine import plan_list
from autorag.engine import plan_way
from autorag.engine import question_plan as qp

WORDS = qp.words_of_the_app()
LIMITS = {"year_first": 1995, "year_last": 2040, "most_filters": 3, "most_splits": 2, "most_unknown": 6, "value_length": 60,
          "top_most": 100, "most_bindings": 6}
_SUM = ["sum", "average", "smallest", "largest"]


def _entry(identifier, role, ops=(), *, kind="column", group=False, names=(), date="", parents=(), name=""):
    table = identifier.split(".")[0]
    return {"id": identifier, "kind": kind, "table": table, "name": name or identifier.split(".")[-1], "role": role,
            "group": group, "operations": list(ops), "waiting": [], "meaning": "", "date": date, "parents": parents,
            "names": [list(n) for n in names], "ready": list(ops), "click": [], "needs_yes": [], "row": "", "usual_date": ""}


def _shop(*sales_names, freight_names=()):
    return [
        _entry("orders", "table", ["rows"], kind="table"),
        _entry("orders.Freight", "amount", _SUM, names=freight_names),
        _entry("orders.Sales", "amount", _SUM, names=sales_names),
        _entry("orders.Rate", "rate", ["average"]),
        _entry("orders.Country", "group", ["different"], group=True),
        _entry("orders.Status", "state", ["different"], group=True),
    ]


def _form(column, operation="sum", **more):
    return {"operation": operation, "column": column, "filters": [], "split": [], "year": 0, "month": 0, "top": 0,
            "bindings": [], "words_not_understood": [], "sure": "yes", **more}


def _accepted(question, form, entries):
    return plan_way.accepted(question, form, entries, WORDS, plan_list.bound(question, form, entries).words)


class TheWordsLeftOut(unittest.TestCase):
    """Each plan here is what a model writes when it drops one word; the number would be that of a larger set."""

    def test_a_condition_place_time_negation_or_number_can_not_be_bound_away(self) -> None:
        entries = _shop(("turnover", "ai", "doubtful"))
        for question in ("What is the total turnover of cancelled orders?", "What is the total turnover in Norway?",
                         "What is the total turnover last March?", "What is the total turnover not shipped?",
                         "What is the total turnover of the 5 orders?"):
            word = question.split("turnover")[1].strip(" ?")
            form = _form("orders.Sales", bindings=[{"words": "turnover", "entry": "orders.Sales"},
                                                   {"words": word, "entry": "orders"}])
            self.assertIsNone(_accepted(question, form, entries), question)

    def test_the_same_question_without_the_word_is_read(self) -> None:
        entries = _shop(("turnover", "ai", "doubtful"))
        form = _form("orders.Sales", bindings=[{"words": "turnover", "entry": "orders.Sales"}])
        self.assertIsNotNone(_accepted("What is the total turnover?", form, entries))


class WordsBoundToEntries(unittest.TestCase):
    def test_a_name_only_the_model_ties_is_said(self) -> None:
        entries = _shop()
        form = _form("orders.Sales", bindings=[{"words": "takings", "entry": "orders.Sales"}])
        found = plan_list.bound("What are the total takings?", form, entries)
        self.assertEqual(found.ask, (("takings", "orders.Sales"),))

    def test_a_sure_name_needs_no_word_about_it(self) -> None:
        entries = _shop(("takings", "admin", "confirmed"))
        form = _form("orders.Sales", bindings=[{"words": "takings", "entry": "orders.Sales"}])
        self.assertEqual(plan_list.bound("What are the total takings?", form, entries).ask, ())

    def test_two_figures_under_one_word_are_both_offered(self) -> None:
        entries = _shop(("revenue", "ai", "doubtful"), freight_names=(("revenue", "ai", "doubtful"),))
        form = _form("orders.Freight", bindings=[{"words": "revenue", "entry": "orders.Freight"}])
        found = plan_list.bound("What is the total revenue?", form, entries)
        self.assertEqual(found.also, (("revenue", "orders.Sales"),))
        self.assertEqual([f["column"] for f, _ in plan_way._as_well(form, found.also, entries)], ["orders.Sales"])

    def test_two_figures_under_one_name_are_both_read_without_a_model(self) -> None:
        entries = _shop(("revenue", "admin", "confirmed"), freight_names=(("revenue", "admin", "confirmed"),))
        read = {f["column"] for f, _ in plan_way.candidates("What is the total revenue?", entries, [], WORDS)}
        self.assertEqual(read, {"orders.Sales", "orders.Freight"})


class TheNamesWithoutAModel(unittest.TestCase):
    def test_a_taught_name_reads_the_question_and_without_it_nothing_is_read(self) -> None:
        question = "What are the total takings?"
        self.assertEqual(plan_way.candidates(question, _shop(), [], WORDS), [])
        read = plan_way.candidates(question, _shop(("takings", "ai", "doubtful")), [], WORDS)
        self.assertEqual([(f["column"], "takings" in e) for f, e in read], [("orders.Sales", True)])

    def test_each_employee_is_never_each_city_of_employees(self) -> None:
        entries = [*_shop(), _entry("employees", "table", kind="table", name="Employees"),
                   _entry("employees.City", "label", group=True)]
        entries[0]["parents"] = ["employees"]
        form = _form("orders.Sales", split=["employees.City"])
        self.assertIsNone(plan_way.accepted("What is the total sales by employee?", form, entries, WORDS))
        self.assertIsNotNone(plan_way.accepted("What is the total sales by city?", form, entries, WORDS))

    def test_names_made_from_the_columns_change_nothing(self) -> None:
        question = "What is the total sales?"
        with_own = _shop(("sales", "database", "sure"))
        self.assertEqual(plan_way.candidates(question, _shop(), [], WORDS),
                         plan_way.candidates(question, with_own, [], WORDS))


class TheFormOfTheReply(unittest.TestCase):
    def test_a_sum_takes_only_what_may_be_summed_and_groups_only_what_is_linked(self) -> None:
        entries = [*_shop(), _entry("staff", "table", ["rows"], kind="table"),
                   _entry("staff.Team", "group", ["different"], group=True)]
        for branch in plan_list.schema(entries, entries, LIMITS)["anyOf"][:-1]:
            fields = branch["properties"]
            columns, operations = set(fields["column"]["enum"]), set(fields["operation"]["enum"])
            if "sum" in operations:
                self.assertEqual(columns, {"orders.Freight", "orders.Sales"})
            if columns & {"orders.Sales", "orders"}:
                self.assertNotIn("staff.Team", fields["split"]["items"]["enum"])  # no link to staff

    def test_a_person_gets_only_their_own_part(self) -> None:
        all_of_it = _shop()
        less = [e for e in all_of_it if e["id"] != "orders.Sales"]  # listing cut by rights
        text, shown = plan_list.fit("total sales", less, len, 10_000)
        self.assertNotIn("orders.Sales", text + str(plan_list.schema(less, shown, LIMITS)))

    def test_what_the_question_names_is_never_cut_silently(self) -> None:
        self.assertIsNone(plan_list.fit("total freight", _shop(), len, 80))
        text, _ = plan_list.fit("total freight", _shop(), len, 300)
        self.assertIn("orders.Freight", text)


class _Way(unittest.TestCase):
    def setUp(self) -> None:
        self.entries = _shop()
        catalogue = SimpleNamespace(entries=(SimpleNamespace(id="v1", name="v1", role="amount", names=()),), source_id="s", model_fingerprint="m1",
                                    model=SimpleNamespace(tables=(), measures=(), dimensions=()))
        settings = {"question_plan_choices": 3, "release_records_max": 10, "question_plan_limits": LIMITS,
                    "missing_right_reason": False,
                    "question_plan_thinking": "off", "question_plan_list_tokens": 5000, "question_plan_ai_tokens": 400,
                    "question_plan_think_tokens": 1, "question_plan_ai_seconds": 1, "question_plan_think_seconds": 1,
                    "question_plan_reason_after": [], "question_plan_no_split_after": [], "question_plan_nothing_after": []}
        self.reply: dict | None = None
        self.asked = 0

        def plan_form(*_args, **_more):
            self.asked += 1
            return self.reply

        planner = SimpleNamespace(count_tokens=len, plan_form=plan_form)
        engine = SimpleNamespace(
            _tls=SimpleNamespace(planner=planner), catalogue_now=lambda: catalogue, _wall=lambda: _dt.datetime(2026, 1, 15),
            _service=SimpleNamespace(engine_setting=lambda section, key: settings.get(key, WORDS),
                                     load_prompt=lambda key: "prompt"),
            _click_refuses=lambda button, pid: False, _ask_back=SimpleNamespace(_access=lambda pid: 1, _members=lambda pid: ()),
            _gate=SimpleNamespace(check=lambda pid, paths: SimpleNamespace(allowed=True)),
            _hidden=lambda: (), _hidden_now_pass=lambda out: out, _worded=lambda out: out,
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


class TheReply(_Way):
    def test_the_models_own_word_for_a_figure_is_said_in_the_sentence(self) -> None:
        self.reply = _form("orders.Sales", bindings=[{"words": "takings", "entry": "orders.Sales"}])
        out = self.way.offer("What are the total takings?", "ann", "c")
        self.assertEqual(len(out.choices), 2, out.message)  # the reading and "None of these"
        self.assertIn("takings", out.message)

    def test_a_word_nothing_stands_for_is_named_and_no_number_offered(self) -> None:
        self.reply = _form("orders.Sales")
        out = self.way.offer("What is the total gizmo sales?", "ann", "c")
        self.assertEqual((out.message_id, out.choices), ("PLAN-SAY-WORD-LEFT", ()), out.message)
        self.assertIn("gizmo", out.message)

    def test_a_personal_question_is_not_even_read(self) -> None:
        self.reply = _form("orders", "rows")
        out = self.way.offer("List the email addresses of the orders", "ann", "c")
        self.assertEqual((out.message_id, out.choices, self.asked), ("PLAN-SAY-PERSONAL", (), 0), out.message)


class ABusyModelIsNotADeadOne(unittest.TestCase):
    def test_no_check_while_a_request_runs(self) -> None:
        service = app_model.AppModelService.__new__(app_model.AppModelService)
        service._lock = __import__("threading").RLock()
        service._state, service._healthy_at, service._active_process = "ready", 0.0, None
        service._active_adapter = SimpleNamespace(busy=True)
        service._setting = lambda key: 1
        service._test_adapter = lambda *a: self.fail("a working model was tested and would be called dead")
        self.assertIs(service.answering_adapter(), service._active_adapter)


if __name__ == "__main__":
    unittest.main()
