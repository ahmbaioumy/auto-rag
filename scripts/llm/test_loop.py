"""Tests of the loop (variant 2 rules). Run: python -I scripts/llm/test_loop.py"""
import argparse, json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import cells as C, loop_test as L

def call(name, **a): return {"role": "assistant", "content": None, "tool_calls": [{"id": "x", "type": "function", "function": {"name": name, "arguments": json.dumps(a)}}]}
def script(msgs):
    it = iter(msgs)
    return lambda m, q, step, think=None: (next(it), {"prompt_n": 5, "prompt_ms": 5.0, "predicted_n": 5, "predicted_ms": 5.0})
CFG = argparse.Namespace(variant=2, think="off", rule="A", model="m", max_tokens=100, think_budget=0)
Q = {"id": "X", "type": "simple", "q": "What was the SLA yesterday?", "fam": [["calculate_measure"]], "facts": {"n": [79.0]}, "expect": "answer"}
QW = {"id": "W", "type": "why", "q": "Why did the SLA drop yesterday?", "fam": [["contribution", "break_down", "compare_periods"], ["search_documents"]], "facts": {"n": [3.1], "w": [["Cairo-East"], ["outage", "power"]]}, "expect": "answer"}
CALC = call("calculate_measure", measure="sla_20s", period="yesterday")

class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.db = C.build_db(Path(tempfile.mkdtemp()) / "t.sqlite")
    def run_q(self, q, msgs, cfg=CFG): return L.run_question(script(msgs), self.db, q, cfg)
    def test_reference_answer_first_try(self):
        r = self.run_q(Q, [CALC, call("finish", answer="The SLA yesterday was {r1.1}.")])
        self.assertTrue(r["right"]); self.assertEqual(r["refs"], "first"); self.assertIn("79.0 %", r["final"]); self.assertIn("all sites", r["final"])
    def test_digits_outside_reference_go_back_once_then_pass(self):
        r = self.run_q(Q, [CALC, call("finish", answer="The SLA was 79.0 percent."), call("finish", answer="The SLA was {r1.1}.")])
        self.assertEqual((r["refs"], r["right"]), ("corrected", True))
    def test_twice_bad_gives_safe_reply_and_counts_never(self):
        r = self.run_q(Q, [CALC, call("finish", answer="It was 79."), call("finish", answer="It was 79 again.")])
        self.assertEqual(r["refs"], "never"); self.assertTrue(r["final"].startswith("Results")); self.assertFalse(r["right"])
    def test_number_word_outside_reference_is_rejected(self):
        r = self.run_q(Q, [CALC, call("finish", answer="Roughly seventy nine, three in all."), call("finish", answer="{r1.1}")]); self.assertEqual(r["refs"], "corrected")
    def test_W2_site_figure_called_overall_is_rejected(self):
        bd = call("break_down", measure="sla_20s", by="site", period="yesterday")
        r = self.run_q(Q, [bd, call("finish", answer="The overall SLA dropped from {r1.4} to {r1.2}."), call("finish", answer="Cairo-East had {r1.2}.")])
        self.assertEqual(r["refs"], "corrected"); self.assertTrue(any("wrong scope" in str(x) for x in [r["transcript"][1]["result"]]))
    def test_reversed_direction_is_rejected(self):
        cmp_ = call("compare_periods", measure="sla_20s", period_a="day_before_yesterday", period_b="yesterday")
        r = self.run_q(Q, [cmp_, call("finish", answer="The SLA rose, the change was {r1.3}."), call("finish", answer="The SLA fell, the change was {r1.3}.")])
        self.assertEqual(r["refs"], "corrected")
    def test_figure_of_wrong_day_is_rejected(self):
        cmp_ = call("compare_periods", measure="sla_20s", period_a="day_before_yesterday", period_b="yesterday")
        r = self.run_q(Q, [cmp_, call("finish", answer="Yesterday the SLA was {r1.1}."), call("finish", answer="Yesterday the SLA was {r1.2}.")]); self.assertEqual(r["refs"], "corrected")
    def test_wrong_measure_is_rejected(self):
        two = [call("calculate_measure", measure="nps", period="yesterday"), call("finish", answer="The SLA was {r1.1}."), call("finish", answer="The NPS was {r1.1}.")]
        self.assertEqual(self.run_q(Q, two)["refs"], "corrected")
    def test_overlapping_periods_are_an_error(self):
        r = self.run_q(Q, [call("compare_periods", measure="sla_20s", period_a="yesterday", period_b="last_7_days"), call("ask_user", question="?")])
        self.assertIn("overlap", r["transcript"][0]["result"])
    def test_no_data_today_is_an_error_not_zero(self):
        r = self.run_q(Q, [call("calculate_measure", measure="sla_20s", period="today"), call("ask_user", question="?")]); self.assertIn("no data", r["transcript"][0]["result"])
    def test_cause_question_gets_documents_hint_once(self):
        r = self.run_q(QW, [call("contribution", measure="sla_20s", period="yesterday", base_period="same_period_before"), call("finish", answer="Cairo-East contributed {r1.3}."),
                            call("search_documents", query="power outage"), call("finish", answer="Cairo-East contributed {r1.3}; at the same time a power outage happened.")])
        self.assertIn("documents not searched yet", r["transcript"][1]["result"]); self.assertTrue(r["right"], r["reason"])
    def test_document_search_by_date_and_stem(self):
        for qy in ["SLA drop 2026-12-07", "outages yesterday", "the power went down"]: self.assertIn("Cairo-East", C.exec_tool(self.db, "search_documents", {"query": qy}, 2)[0]["results"][0], qy)
        self.assertEqual(C.exec_tool(self.db, "search_documents", {"query": "zzz qqq"}, 2)[0], "No document matches.")
    def test_period_aliases(self):
        for p in ["the day before", "previous day", "Day-Before-Yesterday"]: self.assertEqual(C.resolve_period(p), ("2026-12-06", "2026-12-06"), p)
    def test_named_period_same_period_before(self):
        self.assertEqual(C.resolve_period("same_period_before", ("2026-12-07", "2026-12-07")), ("2026-12-06", "2026-12-06"))
    def test_variant1_still_works(self):
        c1 = argparse.Namespace(**{**vars(CFG), "variant": 1})
        r = self.run_q(Q, [call("calculate_measure", measure="sla_20s", start="2026-12-07", end="2026-12-07"), call("finish", answer="The SLA yesterday was 79.0%.")], c1); self.assertTrue(r["right"])
    def test_invalid_run_is_flagged(self):
        self.assertIn("INVALID", L.validity([{"out_n": 0, "err": "error: [WinError 10061] refused"}] * 3)); self.assertIsNone(L.validity([{"out_n": 5, "err": None}]))
    def test_refusal_wordings(self):
        for t in ["The data does not track individual agent handle times.", "That is not in the data.", "Revenue is not available."]: self.assertTrue(L.NOT_RE.search(t), t)
        for t in ["Which agent had the longest handle time yesterday?", "Could you clarify what measure you mean?"]: self.assertFalse(L.NOT_RE.search(t), t)
if __name__ == "__main__": unittest.main(verbosity=1)
