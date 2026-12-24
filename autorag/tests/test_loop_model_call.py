"""The product's call to the model for the loop (order loopci3, A1-A6). The server is a PREPARED transport (no model): these tests
prove what the app sends and how it treats replies, nothing about a model."""

from __future__ import annotations

import json
import time
import unittest
from typing import Any

import httpx

from autorag.engine import answer_loop as al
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


if __name__ == "__main__":
    unittest.main()


def sent_schema(server: Server) -> dict[str, Any]:
    return server.payloads[0]["response_format"]["json_schema"]["schema"]


def run_loop(case: unittest.TestCase, server: Server, world: tuple[World, LocalModelAdapter] | None = None, **more: Any) -> al.LoopResult:
    w, adapter = world or adapter_for(case, server)
    return al.AnswerLoop(w.engine, al.AdapterLoopModel(adapter, **more)).answer("How many answered contacts?", "ann")


class OrderTests(unittest.TestCase):
    """A2: the model is asked for thought, then tool, then args (the order of the grammar)."""

    def test_properties_and_required_in_loop_order(self) -> None:
        server = Server()
        run_loop(self, server)
        schema = sent_schema(server)
        for branch in schema.get("anyOf", [schema]):
            self.assertEqual(list(branch["properties"]), ["thought", "tool", "args"])
            self.assertEqual(branch["required"], ["thought", "tool", "args"])
