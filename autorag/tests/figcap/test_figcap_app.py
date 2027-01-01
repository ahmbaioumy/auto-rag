"""All cases of the second author through the app's two interfaces (the adapters of test_figcap.py). A case that differs is
printed with what the app said beside what the case expects; the expected values are the PM's and are never changed."""

from __future__ import annotations

import math
import unittest

from autorag.engine import answer_engine as ae
from autorag.engine import figure_choice as fc
from autorag.tests import test_app3_rights as tr
from autorag.tests.figcap.bind import App
from autorag.tests.figcap.test_figcap import _cases, _compile_choice, _execute_figure_plan

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816

REASONS = {"zero_base": fc.ZERO, "unmatched_scope": fc.SCOPE, "unknown_id": fc.NOT_APPROVED,
           "split_not_allowed": fc.BAD_SPLIT, "period_outside_data": ae.MSG_NO_DATA,
           "unsupported_grain": fc.TIME_UNSUPPORTED, "contradictory_conditions": fc.EMPTY,
           "incomplete_measure": "FIG-INCOMPLETE"}


class CasesThroughTheApp(unittest.TestCase):
    def test_every_case(self) -> None:
        app = App(self)
        different = []
        for case in _cases():
            expected = REASONS[case["reason_kind"]] if case["kind"] == "refusal" else case["expected"]["value"]
            plan = _compile_choice(case["choice"], app.figures, app.binding(case.get("today", "2024-04-15")))
            if isinstance(plan, fc.Refusal):
                said, reason = None, (plan.message_id, plan.message)
            else:
                result = _execute_figure_plan(plan, "ann", app.engine)
                if result.answer.message_id:
                    said, reason = None, (result.answer.message_id, result.answer.message)
                else:
                    rows = {"|".join(labels): float(value) for labels, value in result.rows}
                    said, reason = rows if isinstance(expected, dict) or len(rows) != 1 else next(iter(rows.values())), None
            if case["kind"] == "refusal":
                same = said is None and reason[0] == expected
            elif isinstance(expected, dict):
                same = said is not None and said.keys() == expected.keys() and all(
                    math.isclose(said[k], v, rel_tol=1e-9, abs_tol=1e-9) for k, v in expected.items())
            else:
                same = isinstance(said, float) and math.isclose(said, expected, rel_tol=1e-9, abs_tol=1e-9)
            if not same:
                different.append(f"{case['id']} {case['kind']}: expected {expected}; app {said if reason is None else reason}")
        for line in different:
            print("DIFFERS", line, flush=True)
        print("CASES", len(_cases()), "DIFFER", len(different), flush=True)
        self.assertEqual(different, [])


if __name__ == "__main__":
    unittest.main()
