"""read8: the four switches of the whole-sentence reading. Pure parts first, then the shipped walk with all switches on."""

from __future__ import annotations

import json
import unittest
from types import SimpleNamespace
from typing import Any

from autorag.engine import config as engine_config
from autorag.engine import generated_measures as gm
from autorag.engine import plan_list
from autorag.engine import read_form
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the engine tests
tearDownModule = tr.tearDownModule  # noqa: N816

_LIMITS = {"value_length": 40, "most_filters": 3, "most_splits": 2, "most_bindings": 4, "most_unknown": 4,
           "year_first": 2000, "year_last": 2030, "top_most": 100}


def _entry(identifier: str, kind: str, role: str, group: bool = False) -> dict[str, Any]:
    return {"id": identifier, "kind": kind, "role": role, "group": group, "table": identifier.split(".")[0],
            "name": identifier.split(".")[-1].lower(), "meaning": "", "names": [], "operations": [], "waiting": []}


def _words() -> dict[str, Any]:
    return engine_config.ConfigService().engine_setting("answer", "question_plan_words")


class PureParts(unittest.TestCase):
    def test_personal_and_hidden_values_never_enter_the_hints(self) -> None:
        seen = [_entry("Parcel.City", gm.COLUMN, "text", True), _entry("Parcel.Sender", gm.COLUMN, gm.R_PERSONAL, True),
                _entry("Parcel.Secret", gm.COLUMN, "text", True)]
        values = [("Parcel.City", "Port Vale"), ("Parcel.Sender", "Port Vale"), ("Parcel.Secret", "Port Vale"),
                  ("Other.City", "Port Vale")]
        known = read_form.hints("How many parcels go to Port Vale in 2019?", seen, values, _words(),
                                lambda text: "Secret" in text)
        self.assertEqual(known["values"], {"Port Vale": ["Parcel.City"]})
        self.assertEqual((known["years"], known["how_many"], known["top"]), ([2019], True, None))
        block = read_form.said(known)
        self.assertNotIn("Sender", block)
        self.assertNotIn("Secret", block)

    def test_value_lists_and_soft_words(self) -> None:
        seen = [_entry("Parcel.State", gm.COLUMN, "group", True), _entry("Parcel.Sender", gm.COLUMN, gm.R_PERSONAL, True),
                _entry("Parcel.PostedOn", gm.COLUMN, gm.R_DATE)]
        lists = read_form.value_lists(seen, [("Parcel.State", "Posted"), ("Parcel.State", "Lost"),
                                             ("Parcel.Sender", "Ann")], 12, lambda text: False)
        self.assertEqual(lists, {"Parcel.State": ["Posted", "Lost"]})
        schema = {"anyOf": [{"properties": {"filters": {"maxItems": 2, "items": {"type": "object", "properties": {
            "column": {"type": "string", "enum": ["Parcel.State", "Parcel.City"]}, "value": {"type": "string"}}}}}}]}
        items = read_form.only_listed(schema, lists)["anyOf"][0]["properties"]["filters"]["items"]["anyOf"]
        self.assertEqual(items[0]["properties"]["value"]["enum"], ["Posted", "Lost"])
        self.assertEqual(items[1]["properties"]["column"]["enum"], ["Parcel.City"])
        known = read_form.hints("How many parcels were posted in 2019?", seen, [("Parcel.State", "Posted")], _words(),
                                lambda text: False)
        self.assertEqual((known["values"], known["soft"]), ({}, {"Posted": ["Parcel.State"]}))

    def test_narrowed_and_in_parts(self) -> None:
        schema = {"anyOf": [
            {"type": "object", "properties": {
                "operation": {"type": "string", "enum": [gm.ROWS, gm.SUM]}, "column": {"type": "string", "enum": ["Parcel"]},
                "filters": {"type": "array", "maxItems": 3, "items": {"type": "object", "properties": {
                    "column": {"type": "string", "enum": ["Parcel.City"]}, "value": {"type": "string"}}}},
                "year": {"type": "integer"}, "month": {"type": "integer"}}, "required": ["operation", "column"]},
            {"type": "object", "properties": {
                "operation": {"type": "string", "enum": list(gm.OPERATIONS)}, "column": {"type": "string", "enum": ["none"]},
                "filters": {"type": "array", "maxItems": 0}, "year": {"type": "integer"}, "month": {"type": "integer"}},
             "required": ["operation", "column"]}], "required": ["operation", "column"]}
        known = {"how_many": True, "values": {"Port Vale": ["Parcel.City"]}, "years": [2019], "months": []}
        out = read_form.narrowed(schema, known, 3)
        first = out["anyOf"][0]["properties"]
        self.assertEqual(first["operation"]["enum"], [gm.ROWS])
        self.assertEqual(first["filters"], {"enum": [[{"column": "Parcel.City", "value": "Port Vale"}]]})
        self.assertEqual((first["year"]["enum"], first["month"]["enum"]), ([2019], [0]))
        self.assertEqual(out["anyOf"][-1]["properties"]["column"]["enum"], ["none"])
        self.assertEqual(schema["anyOf"][0]["properties"]["operation"]["enum"], [gm.ROWS, gm.SUM])  # not changed
        ordered = read_form.in_parts(out, 40)
        self.assertEqual(list(ordered["anyOf"][0]["properties"])[:5], ["parts", "operation", "column", "filters", "year"])
        self.assertEqual(ordered["anyOf"][0]["required"], list(ordered["anyOf"][0]["properties"]))

    def test_parts_must_be_kept(self) -> None:
        form = {"parts": [{"phrase": "Port Vale", "job": "value"}, {"phrase": "2019", "job": "time"},
                          {"phrase": "odd", "job": "not understood"}], "filters": [], "year": 0, "month": 0}
        self.assertEqual(read_form.parts_against(form), ["value not filtered", "time not set"])
        self.assertEqual(read_form.merged(form)["words_not_understood"], ["odd"])

    def test_examples_follow_the_form(self) -> None:
        text = engine_config.ConfigService().load_prompt("read_fixed_examples")
        for parts in (True, False):
            lines = read_form.fixed_examples(text, parts).splitlines()
            plans = [json.loads(line[len("PLAN: "):]) for line in lines if line.startswith("PLAN: ")]
            self.assertEqual(len(plans), 7)
            for plan in plans:
                self.assertEqual(next(iter(plan)), "parts" if parts else "operation")


class EverySwitchOnOneWalk(unittest.TestCase):
    """Real Build, real engine, shipped settings with the whole sentence and all four switches on; the AI is a stand-in."""

    def test_the_form_is_asked_with_hints_and_still_checked(self) -> None:
        world, auth = trm._ready(self)  # noqa: SLF001
        gm.confirm_one(world.store, world.model(), "orders.amount", gm.SUM, by="admin", audit=world.audit,
                       config_service=world.svc)
        shipped = world.svc.engine_setting
        on = {"read_whole_sentence": "on", "read_order": "parts", "read_hints": "on", "read_instructions": "fixed",
              "read_think": "on", "read_value_lists": 12}
        world.svc.engine_setting = lambda section, key: (on[key] if section == "answer" and key in on
                                                         else shipped(section, key))
        asked: list[tuple[str, str]] = []
        direct = {"parts": [{"phrase": "takings", "job": "figure"}], "operation": "sum", "column": "orders.amount",
                  "filters": [], "split": [], "year": 0, "month": 0, "top": 0,
                  "bindings": [{"words": "takings", "entry": "orders.amount"}], "words_not_understood": []}

        def plan_form(question: str, principal_id: str, **more: Any) -> dict[str, Any]:
            properties = more["schema"].get("properties", {})
            if "thought" in properties:
                return {"thought": "the amounts are added up"}
            if "question" in properties:
                return {"question": "What is the total amount in orders?"}
            asked.append((question, more["system_prompt"]))
            self.assertEqual(next(iter(more["schema"]["anyOf"][0]["properties"])), "parts")
            return dict(direct)

        ai = SimpleNamespace(plan_form=plan_form, count_tokens=lambda text: len(text) // 4, enabled=lambda: True,
                             ready_adapter=lambda: object())
        engine = world.engine(auth)
        card = engine.answer("What is the total takings in orders?", "ann", conversation_id="c", ai=ai)
        self.assertEqual(len(asked), 1)
        question, system = asked[0]
        self.assertIn("QUESTION: What is the total takings in orders?", question)
        self.assertIn("THOUGHT: the amounts are added up", question)
        self.assertIn("another firm", system)
        self.assertTrue(card.choices, f"{card.message_id} {card.message} {card.text}")


if __name__ == "__main__":
    unittest.main()
