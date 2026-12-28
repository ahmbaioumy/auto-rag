"""ccwords: a state said as what happened in a period, on a table with two dates, is never read on one of them silently."""
import unittest

from autorag.engine import generated_measures as gm
from autorag.engine import plan_rules


def date(name):
    return {"id": f"membership.{name.replace(' ', '_')}", "name": name, "table": "membership", "role": gm.R_DATE}


class UndatedState(unittest.TestCase):
    DATES = [date("start date"), date("end date")]

    def ask(self, question, value="lapsed", dates=None):
        return plan_rules.undated_state(question, value, "membership", self.DATES if dates is None else dates)

    def test_which_date_is_not_known(self):
        self.assertEqual(self.ask("How many memberships lapsed in March 2025?"), ["start date", "end date"])
        self.assertEqual(self.ask("How many memberships lapsed in 2025-03?"), ["start date", "end date"])

    def test_nothing_to_ask(self):
        self.assertEqual(self.ask("How many memberships lapsed?"), [])  # no period
        self.assertEqual(self.ask("How many memberships lapsed in 2025?", dates=self.DATES[:1]), [])  # one date only
        self.assertEqual(self.ask("memberships started in 2025", "started"), [])  # a date is called so
        self.assertEqual(self.ask("gold memberships in 2025", "gold"), [])  # no state said as an event


if __name__ == "__main__":
    unittest.main()
