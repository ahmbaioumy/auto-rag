from __future__ import annotations

import unittest

from autorag.engine import read_binding


def span(identifier: str, text: str, start: int, role: str = "meaning") -> dict:
    return {"id": identifier, "start": start, "end": start + len(text), "text": text, "role": role}


def candidate(identifier: str, slot: str, spans: list[str], payload: dict, evidence: dict | None = None,
              needs: list[str] | None = None, sure: bool = True, text: str = "") -> dict:
    return {"id": identifier, "slot": slot, "spans": spans, "payload": payload,
            "evidence": evidence or {"kind": "column_name", "column": "ledger.amount", "said": "amount"},
            "needs": needs or [], "sure": sure, "text": text or identifier}


def valid_inputs(question: str = "total amount") -> tuple:
    spans = [span("m0", "total", 0), span("m1", "amount", 6)]
    measure = candidate("m1c", "measure", ["m0", "m1"],
                        {"operation": "sum", "column": "ledger.amount", "counts": "", "per": "", "first": None})
    choice = {"filters": [], "time": "none", "measure": "m1c", "groups": [], "order": "none", "unresolved": []}
    plan = {"measure": measure["payload"], "filters": [], "time": None, "groups": [], "order": None,
            "sentence": "sum of amount"}
    return question, spans, [measure], choice, plan, "SELECT SUM(amount) FROM ledger", {"sentence": "sum of amount"}, None


class ReadBindingTests(unittest.TestCase):
    def check(self, args):
        return read_binding.check(*args)

    def test_meaning_covered_pass(self):
        self.assertEqual(self.check(valid_inputs()), [])

    def test_meaning_unresolved_is_safe_but_candidate_not_executable(self):
        args = list(valid_inputs())
        args[3]["measure"] = "none"
        args[3]["unresolved"] = ["m1"]
        self.assertTrue(self.check(tuple(args)))

    def test_candidate_without_question_evidence_stops(self):
        args = list(valid_inputs())
        args[2][0]["spans"] = ["ghost"]
        self.assertTrue(self.check(tuple(args)))

    def test_supported_candidate_passes(self):
        self.assertEqual(self.check(valid_inputs()), [])

    def test_unsupported_candidate_stops(self):
        args = list(valid_inputs())
        args[2][0]["spans"] = ["m0"]
        self.assertTrue(self.check(tuple(args)))

    def test_ambiguous_role_requests_options(self):
        args = list(valid_inputs("total amount for north"))
        args[0] = "total amount for north"
        args[1].append(span("m2", "north", 17))
        args[2].append(candidate("f1", "filter", ["m2"],
                                {"column": "ledger.region", "operator": "=", "value": "north", "role": "region via ledger"},
                                {"kind": "exact_value", "column": "ledger.region", "said": "north"}))
        args[2].append(candidate("f2", "filter", ["m2"],
                                {"column": "ledger.destination", "operator": "=", "value": "north", "role": "destination via ledger"},
                                {"kind": "exact_value", "column": "ledger.destination", "said": "north"}))
        args[3]["unresolved"] = ["m2"]
        args[3]["filters"] = []
        self.assertTrue(any(x["effect"] == "ask" and x["options"] == ["f1", "f2"] for x in self.check(tuple(args))))

    def test_unambiguous_role_passes(self):
        self.assertEqual(self.check(valid_inputs()), [])

    def test_typo_with_explicit_both_words_and_card_passes(self):
        args = list(valid_inputs("total amuont"))
        args[1] = [span("m0", "total", 0), span("m1", "amuont", 6)]
        args[2][0]["spans"] = ["m0", "m1"]
        args[2][0]["evidence"] = {"kind": "typo", "column": "ledger.amount", "said": "amuont", "meant": "amount"}
        args[2][0]["sure"] = False
        args[3]["unresolved"] = ["m1"]
        self.assertTrue(self.check(tuple(args)))

    def test_typo_without_card_stops(self):
        args = list(valid_inputs("total amuont"))
        args[1] = [span("m0", "total", 0), span("m1", "amuont", 6)]
        args[2][0]["evidence"] = {"kind": "typo", "column": "ledger.amount", "said": "amuont", "meant": "amount"}
        args[7] = {}
        self.assertTrue(self.check(tuple(args)))

    def test_average_of_totals_two_step_passes(self):
        args = list(valid_inputs("average amount per voucher"))
        args[0] = "average amount per voucher"
        args[1] = [span("m0", "average amount per voucher", 0)]
        args[2][0] = candidate("m1c", "measure", ["m0"],
            {"operation": "avg", "column": "ledger.amount", "counts": "", "per": "voucher", "first": "sum"})
        args[3]["measure"] = "m1c"
        args[4]["measure"] = args[2][0]["payload"]
        args[5] = "SELECT AVG(total_amount) FROM (SELECT SUM(amount) AS total_amount FROM ledger GROUP BY voucher_id) q"
        args[6]["sentence"] = "average of voucher totals"
        args[7]["sentence"] = "average of voucher totals"
        return self.assertEqual(self.check(tuple(args)), [])

    def test_ambiguous_average_stops(self):
        args = list(valid_inputs("average amount"))
        args[0] = "average amount"
        args[2][0]["payload"] = {"operation": "avg", "column": "ledger.amount", "counts": "", "per": "", "first": None}
        args[4]["measure"] = args[2][0]["payload"]
        args[5] = "SELECT AVG(amount) FROM ledger"
        self.assertTrue(self.check(tuple(args)))

    def test_event_date_does_not_add_status_filter_passes(self):
        args = list(valid_inputs("amount shipped in 2025"))
        args[0] = "amount shipped in 2025"
        args[1] = [span("m0", "amount", 0), span("m1", "shipped in 2025", 7)]
        args[2][0]["spans"] = ["m0"]
        args[2].append(candidate("t1", "time", ["m1"],
            {"date_column": "ledger.ship_date", "event": "shipped", "from": "2025-01-01", "to": "2026-01-01"},
            {"kind": "date_word", "column": "ledger.ship_date", "said": "shipped"}))
        args[3]["time"] = "t1"
        args[4]["time"] = args[2][1]["payload"]
        args[5] = "SELECT SUM(amount) FROM ledger WHERE ship_date >= '2025-01-01' AND ship_date < '2026-01-01'"
        args[6]["sentence"] = "amount shipped in 2025"
        args[7]["sentence"] = "amount shipped in 2025"
        self.assertEqual(self.check(tuple(args)), [])

    def test_event_date_reused_as_status_filter_stops(self):
        args = list(valid_inputs("amount shipped in 2025"))
        args[0] = "amount shipped in 2025"
        args[1] = [span("m0", "amount", 0), span("m1", "shipped in 2025", 7)]
        args[2][0]["spans"] = ["m0"]
        args[2].append(candidate("t1", "time", ["m1"],
            {"date_column": "ledger.ship_date", "event": "shipped", "from": "2025-01-01", "to": "2026-01-01"},
            {"kind": "date_word", "column": "ledger.ship_date", "said": "shipped"}))
        args[2].append(candidate("f1", "filter", ["m1"],
            {"column": "ledger.status", "operator": "=", "value": "shipped", "role": "ledger status"},
            {"kind": "exact_value", "column": "ledger.status", "said": "shipped"}))
        args[3]["time"] = "t1"
        args[3]["filters"] = ["f1"]
        self.assertTrue(self.check(tuple(args)))

    def test_followup_preserves_prior_measure_passes(self):
        args = list(valid_inputs("by branch"))
        args[0] = "by branch"
        args[1] = [span("m0", "branch", 3)]
        args[2] = [candidate("g1", "group", ["m0"], {"column": "voucher.branch"})]
        args[3] = {"filters": [], "time": "none", "measure": "none", "groups": ["g1"], "order": "none", "unresolved": []}
        args[4] = {"measure": {"operation": "sum", "column": "ledger.amount", "counts": "", "per": "", "first": None},
                   "filters": [], "time": None, "groups": ["voucher.branch"], "order": None, "sentence": "sum by branch"}
        args[5] = "SELECT branch, SUM(amount) FROM ledger JOIN voucher ON ledger.voucher_id = voucher.id GROUP BY branch"
        args[6] = {"sentence": "sum by branch"}
        args[7] = {"follow": True, "plan": {"measure": args[4]["measure"], "filters": [], "time": None,
                                                 "groups": [], "order": None}}
        self.assertEqual(self.check(tuple(args)), [])

    def test_followup_changed_measure_stops(self):
        args = list(valid_inputs("by branch"))
        args[0] = "by branch"
        args[1] = [span("m0", "branch", 3)]
        args[2] = [candidate("g1", "group", ["m0"], {"column": "voucher.branch"})]
        args[3] = {"filters": [], "time": "none", "measure": "none", "groups": ["g1"], "order": "none", "unresolved": []}
        args[4]["measure"] = {"operation": "avg", "column": "ledger.amount", "counts": "", "per": "", "first": None}
        args[7] = {"follow": True, "plan": {"measure": {"operation": "sum", "column": "ledger.amount", "counts": "", "per": "", "first": None},
                                                 "filters": [], "time": None, "groups": [], "order": None}}
        self.assertTrue(self.check(tuple(args)))

    def test_plan_sql_card_agree_passes(self):
        self.assertEqual(self.check(valid_inputs()), [])

    def test_sql_plan_mismatch_stops(self):
        args = list(valid_inputs())
        args[5] = "SELECT COUNT(*) FROM ledger"
        self.assertTrue(self.check(tuple(args)))

    def test_card_plan_mismatch_stops(self):
        args = list(valid_inputs())
        args[6]["sentence"] = "count of entries"
        self.assertTrue(self.check(tuple(args)))


if __name__ == "__main__":
    unittest.main()

