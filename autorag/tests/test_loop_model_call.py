"""The product's call to the model for the loop (order loopci3, A1-A6). The server is a PREPARED transport (no model): these tests
prove what the app sends and how it treats replies, nothing about a model."""

from __future__ import annotations

import json
import time
import unittest
from dataclasses import replace
from typing import Any
from unittest import mock

import httpx

from autorag.engine import answer_loop as al
from autorag.engine import loop_setting_values
from autorag.engine import loop_tools as lt
from autorag.engine.config import ConfigService, get_message
from autorag.engine.model_adapter import LocalModelAdapter, ModelSlotConfig
from autorag.engine.stop_errors import ModelAdapterError, ModelStoppedError
from autorag.tests.test_loop_control import World, step
from autorag.tests.test_loop_control import setUpModule, tearDownModule  # noqa: F401 - no sockets

_GOOD = json.dumps({"thought": "t", "tool": "find", "args": {"text": "x"}})


class Server:
    def __init__(self, *replies: Any) -> None:
        self.replies, self.payloads, self.timeouts = list(replies), [], []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.payloads.append(json.loads(request.content))
        self.timeouts.append(request.extensions["timeout"]["read"])
        reply = self.replies.pop(0) if self.replies else _GOOD
        if reply is httpx.ReadTimeout:
            raise httpx.ReadTimeout("slow", request=request)
        if isinstance(reply, int):
            return httpx.Response(reply, json={"error": {"message": "failed to parse tool call"}})
        content, finish = reply if isinstance(reply, tuple) else (reply, "stop")
        return httpx.Response(200, json={"choices": [{"message": {"content": content}, "finish_reason": finish}],
                                         "timings": {"cache_n": 1, "prompt_n": 2, "prompt_ms": 3.0, "predicted_n": 4, "predicted_ms": 5.0}})


def adapter_for(case: unittest.TestCase, server: Server) -> tuple[World, LocalModelAdapter]:
    w = World(case)
    service = ConfigService()
    slot = ModelSlotConfig.from_engine_config(service.load(), slot_name="loop", endpoint_url="http://127.0.0.1:8099", model_id="m")
    return w, LocalModelAdapter(slot, w.egress, audit_store=w.audit, config_service=service, transport=httpx.MockTransport(server))


def ask(model: al.AdapterLoopModel, seconds: float = 500.0, **more: Any) -> Any:
    return model.next_step("s", "[]", deadline=time.monotonic() + seconds, **more)


class TimeTests(unittest.TestCase):
    """A1: a loop call may use the time left for the question; a timeout is never repeated."""

    def test_the_limit_of_a_call_is_the_time_left(self) -> None:
        server = Server()
        _, adapter = adapter_for(self, server)
        ask(al.AdapterLoopModel(adapter))
        self.assertGreater(server.timeouts[0], adapter.slot.request_timeout_sec)
        self.assertLessEqual(server.timeouts[0], 500.0)

    def test_a_timeout_is_not_repeated(self) -> None:
        server = Server(httpx.ReadTimeout)
        _, adapter = adapter_for(self, server)
        with self.assertRaises(ModelStoppedError):
            ask(al.AdapterLoopModel(adapter))
        self.assertEqual(len(server.payloads), 1)

    def test_other_callers_keep_their_limit_and_retry(self) -> None:
        server = Server(httpx.ReadTimeout)
        _, adapter = adapter_for(self, server)
        adapter.complete_json("q", {"tool"}, deadline=time.monotonic() + 500)
        self.assertEqual(server.timeouts, [adapter.slot.request_timeout_sec] * 2)

    def test_a_malformed_reply_is_repeated_once_and_says_why(self) -> None:
        server = Server("not json", "still not json")
        _, adapter = adapter_for(self, server)
        with self.assertRaises(ModelAdapterError):
            ask(al.AdapterLoopModel(adapter))
        self.assertEqual(len(server.payloads), 2)
        self.assertEqual(len(server.payloads[0]["messages"]), 2)
        self.assertIn(get_message("MSG-LOOP-07", why="x").split("x")[0], server.payloads[1]["messages"][-1]["content"])
        self.assertEqual(server.payloads[1]["messages"][-2], {"role": "assistant", "content": "not json"})

    def test_loop_repeats_once_for_each_configured_retry_value(self) -> None:
        for configured in (0, 1, 3):
            with self.subTest(configured=configured):
                server = Server("bad one", "bad two", "bad three", "bad four")
                _, adapter = adapter_for(self, server)
                adapter.swap_slot(replace(adapter.slot, malformed_output_retries=configured))
                with self.assertRaises(ModelAdapterError):
                    ask(al.AdapterLoopModel(adapter, retry_limit=loop_setting_values.get(_loaded_service(),
                                                                                        "malformed_output_retries")))
                self.assertEqual(len(server.payloads), 2)

    def test_answer_loop_always_sets_one_malformed_reply_repeat(self) -> None:
        for configured in (0, 1, 3):
            with self.subTest(configured=configured):
                server = Server("bad one", _GOOD)
                world, adapter = adapter_for(self, server)
                adapter.swap_slot(replace(adapter.slot, malformed_output_retries=configured))
                model = al.AdapterLoopModel(adapter)
                al.AnswerLoop(world.engine, model)
                self.assertEqual(model.retry_limit, 1)
                ask(model)
                self.assertEqual(len(server.payloads), 2)

    def test_non_loop_callers_keep_configured_retry_value(self) -> None:
        for configured in (0, 1, 3):
            with self.subTest(configured=configured):
                server = Server("bad one", "bad two", "bad three", "bad four")
                _, adapter = adapter_for(self, server)
                adapter.swap_slot(replace(adapter.slot, malformed_output_retries=configured))
                with self.assertRaises(ModelAdapterError):
                    adapter.complete_json("ordinary caller", {"tool"})
                self.assertEqual(len(server.payloads), 1 + configured)


if __name__ == "__main__":
    unittest.main()


def sent_schema(server: Server) -> dict[str, Any]:
    return server.payloads[0]["response_format"]["json_schema"]["schema"]


def run_loop(case: unittest.TestCase, server: Server, world: tuple[World, LocalModelAdapter] | None = None, **more: Any) -> al.LoopResult:
    w, adapter = world or adapter_for(case, server)
    return al.AnswerLoop(w.engine, al.AdapterLoopModel(adapter, **more)).answer("How many answered contacts?", "ann", "test-conversation")


def _loaded_service() -> ConfigService:
    service = ConfigService()
    service.load()
    return service


class OrderTests(unittest.TestCase):
    """A2: the model is asked for thought, then tool, then args (the order of the grammar)."""

    def test_properties_and_required_in_loop_order(self) -> None:
        server = Server()
        run_loop(self, server)
        schema = sent_schema(server)
        for branch in schema.get("anyOf", [schema]):
            self.assertEqual(list(branch["properties"]), ["thought", "tool", "args"])
            self.assertEqual(branch["required"], ["thought", "tool", "args"])


class TypeTests(unittest.TestCase):
    """A3: only the offered tools, a short thought, a real object of each tool's own arguments."""

    def test_one_branch_per_offered_tool(self) -> None:
        server = Server()
        run_loop(self, server)
        branches = sent_schema(server)["anyOf"]
        tools = [b["properties"]["tool"]["const"] for b in branches]
        self.assertEqual(sorted(tools), sorted(al.TOOL_ARGS))
        query = branches[tools.index("query")]["properties"]
        self.assertGreater(query["thought"]["maxLength"], 0)
        self.assertEqual(query["args"]["type"], "object")
        self.assertEqual(query["args"]["required"], ["measure", "period"])
        self.assertEqual(sorted(query["args"]["properties"]), ["filters", "measure", "period"])
        self.assertFalse(query["args"]["additionalProperties"])

    def test_document_search_is_offered_only_with_documents(self) -> None:
        server = Server()
        with mock.patch.object(lt.Toolbox, "has_documents", return_value=False):
            run_loop(self, server)
        offered = [b["properties"]["tool"]["const"] for b in sent_schema(server)["anyOf"]]
        self.assertIn("query", offered)
        self.assertNotIn("search_documents", offered)

    def test_an_object_reply_is_read_and_the_code_checks_stay(self) -> None:
        self.assertEqual(al.parse_step({"thought": "", "tool": "explain", "args": {"measure": "QA"}}), ("explain", {"measure": "QA"}))
        with self.assertRaises(al.StepError):
            al.parse_step({"thought": "", "tool": "query", "args": {"sql": "SELECT 1"}})


class LengthTests(unittest.TestCase):
    """A4: a small max_tokens per step (settings), more for a thinking step and for a step that can write the answer."""

    def setUp(self) -> None:
        self.limits = al.StepLimits.from_config(ConfigService().load())

    def test_first_step_is_small_and_later_steps_leave_room_for_the_answer(self) -> None:
        query = json.dumps({"thought": "t", "tool": "query", "args": {"measure": "ANSWERED", "period": "2026-12-01"}})
        finish = json.dumps({"thought": "t", "tool": "finish", "args": {"blocks": [{"type": "figure", "ref": "r1.1"}]}})
        server = Server(query, finish)
        result = run_loop(self, server, reasoning="off")
        self.assertIsNone(result.answer.message_id)
        self.assertEqual([p["max_tokens"] for p in server.payloads], [self.limits.tokens_step, self.limits.tokens_final])
        self.assertEqual(server.payloads[0]["chat_template_kwargs"], {"enable_thinking": False})

    def test_a_thinking_model_gets_the_thinking_limit(self) -> None:
        server = Server()
        run_loop(self, server)
        self.assertEqual(server.payloads[0]["max_tokens"], self.limits.tokens_thinking)
        self.assertNotIn("chat_template_kwargs", server.payloads[0])

    def test_a_reply_cut_by_the_limit_is_malformed_and_repeated_once(self) -> None:
        server = Server((_GOOD, "length"), (_GOOD, "length"))
        _, adapter = adapter_for(self, server)
        with self.assertRaises(ModelAdapterError):
            ask(al.AdapterLoopModel(adapter))
        self.assertEqual(len(server.payloads), 2)

    def test_the_repeat_of_a_cut_reply_thinks_less_but_still_thinks(self) -> None:
        server = Server((_GOOD, "length"))
        _, adapter = adapter_for(self, server)
        ask(al.AdapterLoopModel(adapter))
        self.assertNotIn("chat_template_kwargs", server.payloads[0])
        self.assertEqual(server.payloads[1]["chat_template_kwargs"], {"reasoning_effort": al.REASONING_LOW})
        # run of 25 Dec: told that its "step" was wrong, the model asked the user which measure was meant
        self.assertEqual(server.payloads[1]["messages"], server.payloads[0]["messages"])

    def test_a_repeat_after_a_bad_but_complete_reply_keeps_the_admins_level(self) -> None:
        server = Server("not json")
        _, adapter = adapter_for(self, server)
        ask(al.AdapterLoopModel(adapter))
        self.assertNotIn("chat_template_kwargs", server.payloads[1])

    def test_after_two_bad_replies_a_refusal_and_no_further_call(self) -> None:
        server = Server(500, 500)
        result = run_loop(self, server)
        self.assertEqual((result.answer.message_id, len(server.payloads), result.cells), ("MSG-LOOP-03", 2, ()))

    def test_one_server_error_is_repeated_and_the_answer_goes_on(self) -> None:
        server = Server(500, json.dumps({"thought": "t", "tool": "query", "args": {"measure": "ANSWERED", "period": "2026-12-01"}}),
                        json.dumps({"thought": "t", "tool": "finish", "args": {"blocks": [{"type": "figure", "ref": "r1.1"}]}}))
        self.assertIsNone(run_loop(self, server).answer.message_id)


class EmptyTextTests(unittest.TestCase):
    """A5: "here are the figures" never stands without a figure."""

    def test_no_heading_without_figures(self) -> None:
        for server, message_id in ((Server(500, 500), "MSG-LOOP-03"), (Server(_GOOD, _GOOD), "MSG-LOOP-03")):
            answer = run_loop(self, server).answer
            self.assertEqual((answer.message_id, answer.text), (message_id, ""))
            self.assertEqual(answer.message, get_message("MSG-LOOP-21"))

    def test_limit_and_table_without_figures(self) -> None:
        with mock.patch.object(al.LoopSettings, "from_config", return_value=al.LoopSettings(1, 500.0, 5)):
            answer = run_loop(self, Server()).answer
        self.assertNotIn(":", answer.message[-1:])
        self.assertIn("No figure was found", answer.message)
        bad = json.dumps({"thought": "t", "tool": "finish", "args": {"blocks": [{"type": "figure", "ref": "r9.9"}]}})
        answer = run_loop(self, Server(bad, bad)).answer
        self.assertEqual(answer.text, get_message("MSG-LOOP-22"))

    def test_figures_keep_their_heading(self) -> None:
        query = json.dumps({"thought": "t", "tool": "query", "args": {"measure": "ANSWERED", "period": "2026-12-01"}})
        answer = run_loop(self, Server(query, query)).answer
        self.assertEqual(answer.message, get_message("MSG-LOOP-03"))
        self.assertIn("14", answer.text)


class MeasureTests(unittest.TestCase):
    """A6: one record per call of the server (tokens, seconds, finish reason, raw reply), only when the caller asks for it."""

    def test_a_record_per_attempt(self) -> None:
        trace: list[dict[str, Any]] = []
        server = Server(("not json", "length"), 500)
        _, adapter = adapter_for(self, server)
        with self.assertRaises(ModelAdapterError):
            ask(al.AdapterLoopModel(adapter, trace=trace))
        first, second = trace
        self.assertEqual((first["raw"], first["finish_reason"], first["timings"]["predicted_n"]), ("not json", "length", 4))
        self.assertIn("failed to parse tool call", second["error_body"])
        self.assertIn("seconds", second)
