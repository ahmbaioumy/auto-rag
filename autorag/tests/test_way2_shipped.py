"""Way 2 against the settings file that ships. The other way-2 tests carry their own settings, so a setting that is asked for
but missing from config/g1_config.yaml never showed there."""

from __future__ import annotations

import ast
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from autorag.engine import config as engine_config
from autorag.engine import generated_measures as gm
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the engine tests
tearDownModule = tr.tearDownModule  # noqa: N816

_ENGINE = Path(__file__).resolve().parents[1] / "engine"


def _texts(node: ast.AST) -> list[str]:
    """The setting names an argument can stand for: a text, or either side of `a if x else b`."""
    if isinstance(node, ast.IfExp):
        return _texts(node.body) + _texts(node.orelse)
    return [node.value] if isinstance(node, ast.Constant) and isinstance(node.value, str) else []


class EverySettingAskedForShips(unittest.TestCase):
    def test_every_name_asked_with_set_stands_in_the_shipped_config(self) -> None:
        asked: set[str] = set()
        for name in ("plan_way.py", "ask_back.py"):
            for node in ast.walk(ast.parse((_ENGINE / name).read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "_set" and node.args:
                    asked.update(_texts(node.args[0]))
        self.assertIn("whole_sentence_direct_tokens", asked)
        service = engine_config.ConfigService()
        missing = []
        for key in sorted(asked):
            try:
                service.engine_setting("answer", key)
            except engine_config.ConfigError:
                missing.append(key)
        self.assertEqual(missing, [])


class OneWholeSentenceWalk(unittest.TestCase):
    """Real Build, real engine, the shipped settings with the switch on; only the AI call is a stand-in."""

    def test_direct_reading_rewrite_card_and_click(self) -> None:
        world, auth = trm._ready(self)  # noqa: SLF001
        gm.confirm_one(world.store, world.model(), "orders.amount", gm.SUM, by="admin", audit=world.audit,
                       config_service=world.svc)
        shipped = world.svc.engine_setting
        world.svc.engine_setting = lambda section, key: ("on" if (section, key) == ("answer", "read_whole_sentence")
                                                         else shipped(section, key))
        calls: list[str] = []
        direct = {"operation": "sum", "column": "orders.amount", "filters": [], "split": [], "year": 0, "month": 0, "top": 0,
                  "bindings": [{"words": "amount", "entry": "orders.amount"}], "words_not_understood": []}

        def plan_form(question: str, principal_id: str, **more: Any) -> dict[str, Any]:
            if "question" in more["schema"].get("properties", {}):
                calls.append("rewrite")
                return {"question": "What is the total amount in orders?"}
            calls.append("direct")
            return dict(direct)

        ai = SimpleNamespace(plan_form=plan_form, count_tokens=lambda text: len(text) // 4, enabled=lambda: True,
                             ready_adapter=lambda: object())
        engine = world.engine(auth)
        # no unknown word: such a question is never read by the model (stop11)
        card = engine.answer("How much is in orders?", "ann", conversation_id="c", ai=ai)
        self.assertEqual(calls, ["direct", "rewrite"], f"{card.message_id} {card.message}")
        self.assertTrue(card.choices, f"{card.message_id} {card.message} {card.text}")
        out = engine.answer(card.choices[0].value, "ann", conversation_id="c", ai=ai)
        self.assertIsNone(out.message_id, f"{out.message_id} {out.message}")
        self.assertEqual(trm._number(self, out), world.sql("SELECT SUM(amount) FROM orders"))  # noqa: SLF001


if __name__ == "__main__":
    unittest.main()
