"""titles31: after a name column is closed (both ways), a conversation that used it shows no question in its title or above the
answers (a name typed, or put there by a button), and a follow-up from it is refused with the true reason. Another
conversation, which used no such column, keeps its question."""

from __future__ import annotations

import unittest
from typing import Any

from autorag.engine.config import get_message
from autorag.tests import test_stop07 as t7
from autorag.tests import test_app3_rights as tr

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816


class ClosedNamesHideTheQuestion(t7._Opened):  # noqa: SLF001
    answers = t7.ClosedNamesLeaveOldAnswers.answers
    take_back = t7.ClosedNamesLeaveOldAnswers.take_back
    keep_hidden = t7.ClosedNamesLeaveOldAnswers.keep_hidden

    def check(self, close: Any) -> None:
        answers = self.answers()
        card = answers.ask("ann", "c", "Who are our 5 best customers by total amount?")
        self.assertTrue(card.choices, f"{card.message_id} {card.text}")
        self.assertIn("Lopez", answers.ask("ann", "c", card.choices[0].value).text)
        typed = answers.ask("ann", "typed", "What is the total for Maria Lopez?")
        answers.ask("ann", "other", "What is the total amount?")
        refused = answers.ask("ann", "refused", "What is the gizmo of Maria Lopez?")  # reads nothing
        self.assertFalse(refused.resources, f"{refused.message_id} {refused.text}")
        refused = answers.ask("ann", "refused", "What is the gizmo of Maria Lopez?")  # reads nothing
        self.assertFalse(refused.resources, f"{refused.message_id} {refused.text}")
        self.assertEqual(answers.closed_conversations("ann"), frozenset())
        close()
        self.assertEqual(answers.closed_conversations("ann"), frozenset({"c", "typed", "refused"}), f"{typed.message_id} {typed.choices}")
        again = answers.ask("ann", "c", "And the 3 best?")
        self.assertEqual(again.message, get_message("FOLLOW-SAY-CLOSED"), f"{again.message_id} {again.text}")
        self.assertNotIn("Lopez", f"{again.text} {again.message}")

    def test_approval_taken_back(self) -> None:
        self.check(self.take_back)

    def test_hidden_again(self) -> None:
        self.check(self.keep_hidden)


if __name__ == "__main__":
    unittest.main()
