from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "bench"))

import runner  # noqa: E402
from autorag.engine.config import get_message  # noqa: E402


class BenchTraceTests(unittest.TestCase):
    def test_confirmed_bench_accepts_one_product_page_pair_per_table(self) -> None:
        class ConfirmPage:
            def __init__(self):
                self.drafts = [{"key": "first", "form": {"column": "a.x"}, "question": "items"},
                               {"key": "again", "form": {"column": "a.y"}, "question": "things"},
                               {"key": "second", "form": {"column": "b.z"}, "question": "events"}]
                self.decisions = []

            def pairs(self, _admin):
                return {"drafts": [d for d in self.drafts if d["key"] not in
                                   {item[1] for item in self.decisions}]}

            def decide_pair(self, admin, key, choice, wording):
                self.decisions.append((admin, key, choice, wording))
                return "saved"

        page = ConfirmPage()
        count = runner._confirm_layer(page, "admin", [{"id": "a.x", "table": "a"},
                                                       {"id": "a.y", "table": "a"},
                                                       {"id": "b.z", "table": "b"}])
        self.assertEqual(2, count)
        self.assertEqual([("admin", "first", "yes", "items"), ("admin", "second", "yes", "events")],
                         page.decisions)

    def test_learnt_words_of_the_first_run_are_removed_before_the_second(self) -> None:
        rows = {"asker": [{"id": 1}, {"id": 2}], "other": [{"id": 3}]}

        def forget(user, ident):
            rows[user] = [row for row in rows[user] if row["id"] != ident]
            return True

        way = SimpleNamespace(_meaning_store=lambda: SimpleNamespace(own=lambda user: list(rows[user])),
                              forget=forget)
        self.assertEqual(2, runner._forget_learnt(way, "asker"))
        self.assertEqual(([], [{"id": 3}]), (rows["asker"], rows["other"]))

    def test_schema_trace_keeps_only_layer_ids_and_redacts_closed_names(self) -> None:
        schema = {"properties": {"column": {"enum": ["main.calls.wait_seconds", "main.calls.customer_email"]},
                                 "action": {"enum": ["plan"]}, "words": {"type": "string"}}}
        self.assertEqual(["main.calls.customer_email", "main.calls.wait_seconds"],
                         runner._trace_schema_ids(schema))
        safe = runner._trace_safe({"words": "filter by PrivateCustomer"}, ("PrivateCustomer",), schema)
        self.assertNotIn("PrivateCustomer", safe["words"])
        self.assertEqual({"column": "main.calls.wait_seconds", "words": get_message("MSG-KRP-HIDDEN-FIELD")},
                         runner._trace_safe({"column": "main.calls.wait_seconds", "words": "hidden@invalid.test"},
                                            (), schema))

    def test_each_question_record_has_call_raw_reply_and_terminal_check(self) -> None:
        class StubRunner:
            _last_model_metrics = {"prompt_tokens": 100, "prompt_tokens_before": 120,
                                   "prompt_tokens_after": 100, "id_tokens_saved": 20,
                                   "cache_tokens": 80, "prompt_ms": 20,
                                   "output_tokens": 8, "output_ms": 14}

            def plan_form(self, _question, _principal, **_kwargs):
                return {"action": "plan", "column": "main.calls.wait_seconds"}

        class StubEngine:
            _plan_way = SimpleNamespace()

            @staticmethod
            def _hidden():
                return ["PrivateCustomer"]

            def answer(self, _question, _user, *, conversation_id, ai):
                reply = ai.plan_form("question", "user", schema={"properties": {
                    "action": {"enum": ["plan"]},
                    "column": {"enum": ["main.calls.wait_seconds"]}}})
                return SimpleNamespace(text="", message="No card", message_id="DIALOG-SAY-UNCLEAR", choices=())

        got = runner.ask_one(StubEngine(), StubRunner(), "user", "conversation", "Count calls")
        self.assertTrue(got["trace"]["ai_called"])
        self.assertEqual(["main.calls.wait_seconds"], got["trace"]["shortlist_ids"])
        self.assertEqual("DIALOG-SAY-UNCLEAR", got["trace"]["rejected_checks"][0]["message_id"])
        self.assertEqual({"action": "plan", "column": "main.calls.wait_seconds"},
                         got["trace"]["model_calls"][0]["raw"])
        self.assertEqual(100, got["trace"]["model_calls"][0]["metrics"]["prompt_tokens"])
        self.assertIn("MODEL MEDIANS", runner._model_timing_line([got]))
        self.assertIn("before=120 after=100", runner._model_example_line([got]))

    def test_product_crash_is_a_fault_marker_not_a_refusal(self) -> None:
        class StubRunner:
            def plan_form(self, _question, _principal, **_kwargs):
                return {"action": "plan"}

        class StubEngine:
            _plan_way = SimpleNamespace()

            def __init__(self):
                self._tls = SimpleNamespace()

            @staticmethod
            def _hidden():
                return []

            def answer(self, _question, _user, *, conversation_id, ai):
                self._tls.bench_trace.append({"stage": "crash", "error": "RuntimeError"})
                return SimpleNamespace(text="", message="unclear", message_id="DIALOG-SAY-UNCLEAR", choices=())

        got = runner.ask_one(StubEngine(), StubRunner(), "user", "conversation", "Count calls")
        self.assertTrue(got["fault"])
        self.assertTrue(got["replies"][0]["error"])
        self.assertFalse(got["replies"][0]["refused"])
        self.assertEqual("RuntimeError", got["trace"]["product_checks"][0]["error"])


if __name__ == "__main__":
    unittest.main()
