"""read9: where the word way does not understand, the model picks offered parts; the result is a card, checked again at
the click. Shipped settings with the switch on; only the AI is a stand-in."""

from __future__ import annotations

import re
import unittest
from types import SimpleNamespace
from typing import Any

from autorag.engine import generated_measures as gm
from autorag.engine import read_candidates
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the engine tests
tearDownModule = tr.tearDownModule  # noqa: N816


def _ai(asked: list[str], wanted: str) -> SimpleNamespace:
    def plan_form(question: str, principal_id: str, **more: Any) -> dict[str, Any] | None:
        if "measure" not in more["schema"].get("properties", {}):
            return None  # the word way reads nothing
        asked.append(question)
        measure = re.search(rf"^ (m\d+): {re.escape(wanted)}", question, re.M)
        return {"filters": [], "time": "none", "measure": measure.group(1), "groups": [], "order": "none", "unresolved": []}

    return SimpleNamespace(plan_form=plan_form, count_tokens=lambda text: len(text) // 4, enabled=lambda: True,
                           ready_adapter=lambda: object())


class ChooseAmongOfferedParts(unittest.TestCase):
    def _world(self, switch: str) -> tuple[Any, Any]:
        world, auth = trm._ready(self)  # noqa: SLF001
        gm.confirm_one(world.store, world.model(), "orders.amount", gm.SUM, by="admin", audit=world.audit,
                       config_service=world.svc)
        shipped = world.svc.engine_setting
        world.svc.engine_setting = lambda section, key: (switch if (section, key) == ("answer", "read_choose")
                                                         else shipped(section, key))
        return world, world.engine(auth)

    def test_card_then_number(self) -> None:
        world, engine = self._world("on")
        asked: list[str] = []
        ai = _ai(asked, "total of orders.amount")
        card = engine.answer("How much dough did orders bring?", "ann", conversation_id="c", ai=ai)
        self.assertTrue(asked, f"{card.message_id} {card.message}")
        self.assertTrue(card.choices, f"{card.message_id} {card.message} {card.text}")
        self.assertIn("dough", card.message)
        out = engine.answer(card.choices[0].value, "ann", conversation_id="c", ai=ai)
        self.assertIsNone(out.message_id, f"{out.message_id} {out.message}")
        self.assertEqual(trm._number(self, out), world.sql("SELECT SUM(amount) FROM orders"))  # noqa: SLF001

    def test_switch_off_never_asks_and_a_comparison_says_why(self) -> None:
        _, engine = self._world("off")
        asked: list[str] = []
        engine.answer("How much dough did orders bring?", "ann", conversation_id="c", ai=_ai(asked, "total"))
        self.assertEqual(asked, [])
        self.assertEqual(read_candidates.cannot("How many orders over 500 were there?"), "PLAN-SAY-NO-COMPARE")
        self.assertEqual(read_candidates.cannot("How many customers never paid?"), "PLAN-SAY-READER-UNCLEAR")
        self.assertFalse(read_candidates.has_content("And in 2004?", {"operations": {}}))


if __name__ == "__main__":
    unittest.main()
