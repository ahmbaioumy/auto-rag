from __future__ import annotations

import unittest

from autorag.engine.build_runner import BuildRunner, UnitPlan, ModelReply, ModelFailure, HandlerRegistry, progress, plan_units
from autorag.tests.test_source_package_contract import _package

class ScriptedModel:
    def __init__(self, replies): self.replies = iter(replies); self.calls = 0
    def complete(self, instruction, evidence, schema, limits):
        self.calls += 1
        reply = next(self.replies)
        if isinstance(reply, Exception): raise reply
        return reply

class BuildRunnerTests(unittest.TestCase):
    def test_repairs_once_then_validates_and_runs_one_unit_at_a_time(self):
        model = ScriptedModel(["malformed", '{"ok":true}'])
        runner = BuildRunner(model, parse=lambda text: {"ok": True} if text.startswith("{") else (_ for _ in ()).throw(ValueError("bad")), validator=lambda value: value, max_no_progress=2)
        result = runner.run(UnitPlan(id="u", kind="READ_TABLE", instruction="read", evidence="e", schema={}, limits={}))
        self.assertTrue(result.value["ok"])
        self.assertEqual(model.calls, 2)

    def test_cancel_discards_partial_and_failure_retries_only_when_scheduled(self):
        model = ScriptedModel([ModelFailure("timeout"), '{"ok":true}'])
        runner = BuildRunner(model, parse=lambda text: {"ok": True}, validator=lambda value: value, max_no_progress=2)
        result = runner.run(UnitPlan(id="u", kind="READ_TEXT", instruction="read", evidence="e", schema={}, limits={}), retry_scheduled=True)
        self.assertTrue(result.value["ok"])
        cancelled = BuildRunner(ScriptedModel([]), parse=lambda text: text, validator=lambda value: value, max_no_progress=2)
        cancelled.cancel()
        with self.assertRaises(ModelFailure):
            cancelled.run(UnitPlan(id="v", kind="READ_TEXT", instruction="read", evidence="e", schema={}, limits={}))

    def test_remaining_issues_new_slice_and_repeat_no_progress_refuses(self):
        class Value:
            remaining = ("b",)
        runner = BuildRunner(ScriptedModel(["ok", "ok", "ok"]), parse=lambda text: Value(), validator=lambda value: value, max_no_progress=2)
        result = runner.run(UnitPlan(id="u", kind="READ_TABLE", instruction="read", evidence="e", schema={}, limits={}))
        self.assertEqual(result.continuation, ("b",))
        runner.run(UnitPlan(id="u", kind="READ_TABLE", instruction="read", evidence="e", schema={}, limits={}), remaining=("b",))
        with self.assertRaises(ModelFailure):
            runner.run(UnitPlan(id="u", kind="READ_TABLE", instruction="read", evidence="e", schema={}, limits={}), remaining=("b",))

    def test_registered_later_unit_handlers_and_progress_counts(self):
        registry = HandlerRegistry()
        registry.register("CONNECT", lambda: "handled")
        self.assertEqual(registry.handler("CONNECT")(), "handled")
        self.assertEqual(progress((type("U", (), {"state": "pending"})(), type("U", (), {"state": "succeeded"})())).total, 2)

    def test_plans_one_read_unit_per_scoped_package_slice(self):
        package = _package(count=1)
        units = plan_units((package,), (package.resource_id,), "run")
        self.assertEqual(len(units), 1)
        self.assertEqual(units[0].kind, "READ_TABLE")






