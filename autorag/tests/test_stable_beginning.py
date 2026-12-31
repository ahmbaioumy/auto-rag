"""The model reads a list once: the beginning of a question does not depend on the question, it can be read in advance, and it
never holds an entry of another person. Real Build and engine; only the model is a stand-in."""

from __future__ import annotations

import sqlite3
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

import httpx

from autorag import app_main
from autorag.engine import generated_measures as gm
from autorag.engine import metric_builder as mb
from autorag.engine import plan_way
from autorag.engine.ai_path import AiRunner
from autorag.engine.app_model import AppModelService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.model_adapter import LocalModelAdapter, ModelSlotConfig
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_g9_auth_store as ta
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the engine tests
tearDownModule = tr.tearDownModule  # noqa: N816

# a question the code alone can not read, without an unknown word: only such a one reaches the model (stop11)
_QUESTION = "How much is in orders?"


class _Ai:
    """Records what would be sent; answers no question."""

    def __init__(self) -> None:
        self.systems: list[tuple[str, str]] = []  # (which reading, system text)
        self.warmed: list[str] = []

    def plan_form(self, question: str, principal_id: str, **more: Any) -> dict[str, Any]:
        if "question" in more["schema"].get("properties", {}):
            self.systems.append(("rewrite", more["system_prompt"]))
            return {"question": "What is the total amount in orders?"}
        self.systems.append(("direct", more["system_prompt"]))
        return {"operation": "sum", "column": "orders.amount", "filters": [], "split": [], "year": 0, "month": 0, "top": 0,
                "bindings": [{"words": "takings", "entry": "orders.amount"}], "words_not_understood": []}

    def warm(self, system_prompt: str, seconds: float) -> bool:
        self.warmed.append(system_prompt)
        return True

    def count_tokens(self, text: str) -> int:
        return len(text) // 4

    def enabled(self) -> bool:
        return True

    def has_read(self, system_prompt: str) -> bool:
        return system_prompt in self.warmed

    def ready_adapter(self) -> Any:
        return self


class StableBeginning(unittest.TestCase):
    def setUp(self) -> None:
        self.world, self.auth = trm._ready(self)  # noqa: SLF001
        gm.confirm_one(self.world.store, self.world.model(), "orders.amount", gm.SUM, by="admin", audit=self.world.audit,
                       config_service=self.world.svc)
        self.settings: dict[str, Any] = {"read_whole_sentence": "on"}
        shipped = self.world.svc.engine_setting
        self.world.svc.engine_setting = lambda section, key: (self.settings[key] if section == "answer" and key in self.settings
                                                              else shipped(section, key))
        self.auth.ensure_role("limited")
        self.auth.create_user("carl", ta._PW, roles=("limited",), must_change=False)  # noqa: SLF001
        self.auth.grant_resource("limited", [trm.SRC])
        self.auth.grant_resource("limited", list(mb.table_paths(("payments",), trm.SRC)), deny_rule=True)
        self.ai = _Ai()

    def beginnings(self, user: str = "ann") -> list[str]:
        return self.world.engine(self.auth)._plan_way.beginnings(user, self.ai)  # noqa: SLF001

    def test_every_question_and_both_readings_start_with_what_was_read_ahead(self) -> None:
        engine = self.world.engine(self.auth)
        ahead = engine._plan_way.beginnings("ann", self.ai)  # noqa: SLF001
        self.assertEqual(len(ahead), 3)  # direct, rewrite, and the way-1 plan
        engine.answer(_QUESTION, "ann", conversation_id="a", ai=self.ai)
        engine.answer("What is the total amount in orders with customers?", "ann", conversation_id="b", ai=self.ai)
        direct = [text for which, text in self.ai.systems if which == "direct"]
        rewrite = [text for which, text in self.ai.systems if which == "rewrite"]
        self.assertEqual(direct, ahead[:1] * 2)
        self.assertEqual(rewrite, ahead[1:2] * len(rewrite))
        prompt = engine._plan_way._direct_prompt()  # noqa: SLF001
        common = ahead[0].removesuffix(prompt)
        self.assertNotEqual(common, ahead[0])
        self.assertTrue(rewrite and all(text.startswith(common) for text in rewrite))

    def test_no_entry_of_another_person_stands_in_the_beginning(self) -> None:
        self.assertIn("payments", self.beginnings("ann")[0])
        self.assertNotIn("payments", self.beginnings("carl")[0])
        self.assertNotIn("secret_cost", self.beginnings("ann")[0])
        self.assertEqual(self.beginnings("bob"), [])
        self.assertEqual(sorted(self.auth.one_user_per_role_set()), ["ann", "bob", "carl"])
        self.auth.create_user("dora", ta._PW, roles=("analyst",), must_change=False)  # noqa: SLF001
        self.assertNotIn("dora", self.auth.one_user_per_role_set())

    def test_a_new_build_is_read_again(self) -> None:
        engine = self.world.engine(self.auth)
        answers = app_main.Answers(engine, None, None, max_records=10)
        answers.attach_ai(self.ai)
        done: set[str] = set()
        self.assertTrue(answers.warm_readings(["ann", "carl"], done))
        self.assertEqual(len(self.ai.warmed), 3)
        self.assertTrue(answers.warm_readings(["ann", "carl"], done))
        self.assertEqual(len(self.ai.warmed), 3, "an unchanged list is not read twice")
        old = self.beginnings()[0]
        self.assertIn("orders.ship_date", old)
        with sqlite3.connect(self.world.db) as conn:
            conn.execute("ALTER TABLE orders DROP COLUMN ship_date")
        self.world.build()
        new = self.beginnings()[0]
        self.assertNotEqual(old, new)
        self.assertNotIn("orders.ship_date", new)
        later = app_main.Answers(self.world.engine(self.auth), None, None, max_records=10)
        later.attach_ai(self.ai)
        self.assertTrue(later.warm_readings(["ann"], done))
        self.assertEqual(self.ai.warmed[-3], new)

    def test_switch_off_keeps_the_old_text_and_reads_nothing_ahead(self) -> None:
        self.settings["read_stable_beginning"] = "off"
        engine = self.world.engine(self.auth)
        self.assertEqual(engine._plan_way.beginnings("ann", self.ai), [])  # noqa: SLF001
        engine.answer(_QUESTION, "ann", conversation_id="a", ai=self.ai)
        self.assertTrue(self.ai.systems)
        for which, text in self.ai.systems:
            key = "read_whole_prompt" if which == "direct" else "read_rewrite_prompt"
            self.assertTrue(text.startswith(engine._service.load_prompt(key) + "\n"), which)  # noqa: SLF001

    def test_way_1_reads_ahead_the_same_text_it_asks_with(self) -> None:
        self.settings["read_whole_sentence"] = "off"
        self.settings["read_words"] = "off"
        engine = self.world.engine(self.auth)
        ahead = engine._plan_way.beginnings("ann", self.ai)  # noqa: SLF001
        engine.answer(_QUESTION, "ann", conversation_id="a", ai=self.ai)
        self.assertEqual([text for _, text in self.ai.systems][:1], ahead)


class TheCodeWayComesFirst(unittest.TestCase):
    """With the AI on, a question gets what it gets with the AI off, or more."""

    def setUp(self) -> None:
        StableBeginning.setUp(self)  # type: ignore[arg-type]
        self.settings.update(read_whole_sentence="off", read_words="on")
        self.asked: list[str] = []

    def answer(self, question: str, ai: Any) -> Any:
        engine = self.world.engine(self.auth)
        return engine.answer(question, "ann", conversation_id="c", ai=ai)

    def test_the_ai_neither_replaces_a_card_nor_is_asked_for_it(self) -> None:
        question = "How much takings came from payments?"
        calls = []

        def condition(*a: Any, **more: Any) -> Any:  # the word step: every unknown word is a condition of its own
            calls.append(a)
            return [], ["takings"], []

        engine = self.world.engine(self.auth)
        question = "How many orders are stored?"
        without = engine.answer(question, "ann", conversation_id="a")
        self.assertTrue(without.choices, without.message)
        engine._plan_way._read_words = condition  # type: ignore[method-assign]  # noqa: SLF001
        with_ai = engine.answer(question, "ann", conversation_id="b", ai=self.ai)
        self.assertEqual((with_ai.message_id, [c.value for c in with_ai.choices]),
                         (without.message_id, [c.value for c in without.choices]))
        self.assertEqual(calls, [])


class AQuestionNeverWaitsForTheFirstReading(unittest.TestCase):
    def test_until_the_list_is_read_the_question_goes_the_way_without_ai_and_says_so(self) -> None:
        StableBeginning.setUp(self)  # type: ignore[arg-type]
        self.ai.reads_ahead = lambda: True  # type: ignore[attr-defined]
        engine = self.world.engine(self.auth)
        first = engine.answer(_QUESTION, "ann", conversation_id="a", ai=self.ai)
        self.assertEqual(self.ai.systems, [])  # the model is not asked, so the reading goes on
        self.assertIn("MSG-AI-09", [note.message_id for note in first.answer_notes])
        self.ai.warmed += engine._plan_way.beginnings("ann", self.ai)  # noqa: SLF001
        second = engine.answer(_QUESTION, "ann", conversation_id="b", ai=self.ai)
        self.assertTrue(self.ai.systems)
        self.assertNotIn("MSG-AI-09", [note.message_id for note in second.answer_notes])


class WhoAsksIsReadNext(unittest.TestCase):
    def test_a_person_with_other_rights_is_read_after_the_first_question(self) -> None:
        StableBeginning.setUp(self)  # type: ignore[arg-type]
        self.settings["stable_beginning_slots"] = 3  # one person's three texts fill the server
        self.ai.reads_ahead = lambda: True  # type: ignore[attr-defined]
        engine = self.world.engine(self.auth)
        answers = app_main.Answers(engine, None, None, max_records=10)
        answers.attach_ai(self.ai)
        self.assertTrue(answers.warm_readings(["ann", "carl"], set()))
        self.assertFalse(engine._plan_way.ready("carl", self.ai))  # noqa: SLF001
        self.assertEqual(answers.waiting(), (1, "carl"))
        self.assertTrue(answers.warm_readings(["ann", "carl"], set()))
        self.assertTrue(engine._plan_way.ready("carl", self.ai))  # noqa: SLF001


class ANewListIsUsedWhenItIsRead(unittest.TestCase):
    """New words: the list before is used until the new one is read. Something taken away: at once."""

    def setUp(self) -> None:
        StableBeginning.setUp(self)  # type: ignore[arg-type]
        self.engine = self.world.engine(self.auth)
        self.way = self.engine._plan_way  # noqa: SLF001
        self.old = self.way.beginnings("ann", self.ai)
        self.ai.warmed += self.old
        self.words: dict[str, list[Any]] = {}
        listing = self.way._listing  # noqa: SLF001

        def changed(catalogue: Any, principal: str) -> list[dict[str, Any]]:
            return [{**x, "names": [*x["names"], *self.words.get(x["id"], [])]} for x in listing(catalogue, principal)]

        self.way._listing = changed  # type: ignore[method-assign]  # what a learned word does to the list

    def asked(self, conversation: str) -> str:
        self.ai.systems.clear()
        self.engine.answer(_QUESTION, "ann", conversation_id=conversation, ai=self.ai)
        return next(text for which, text in self.ai.systems if which == "direct")

    def test_new_words_wait_until_the_new_list_is_read(self) -> None:
        self.words["orders.amount"] = [["haulage money", "ai", "doubtful"]]
        new = self.way.beginnings("ann", self.ai)
        self.assertNotEqual(new[0], self.old[0])
        self.assertEqual(self.asked("a"), self.old[0])
        self.ai.warmed += new
        self.assertEqual(self.asked("b"), new[0])

    def test_a_column_closed_a_moment_ago_is_gone_at_once(self) -> None:
        self.words["orders.amount"] = [["haulage money", "ai", "doubtful"]]
        self.auth.ensure_role("closed")
        self.auth.grant_resource("closed", list(mb.table_paths(("payments",), trm.SRC)), deny_rule=True)
        self.auth.create_user("eve", ta._PW, roles=("analyst", "closed"), must_change=False)  # noqa: SLF001
        self.assertIn("payments", self.old[0])
        self.ai.systems.clear()
        self.engine.answer(_QUESTION, "eve", conversation_id="c", ai=self.ai)
        self.assertNotIn("payments", next(text for which, text in self.ai.systems if which == "direct"))

    def test_only_more_words_wait(self) -> None:
        entry = {"id": "a", "role": "amount", "operations": ["sum"], "names": [["pay", "ai", "doubtful"]], "meaning": "x"}
        more = {**entry, "meaning": "y", "names": [*entry["names"], ["wage", "ai", "doubtful"]]}
        self.assertTrue(plan_way.only_adds([entry], [more]))
        for new in ([{**more, "names": []}], [{**more, "role": "personal"}], [{**more, "operations": []}], [],
                    [more, {**entry, "id": "b"}]):
            self.assertFalse(plan_way.only_adds([entry], new), new)


class TheLearningGivesWay(unittest.TestCase):
    """In the started app the background learning calls the model back to back; the lists are read all the same."""

    def test_the_lists_are_read_before_the_learning_goes_on(self) -> None:
        StableBeginning.setUp(self)  # type: ignore[arg-type]
        self.settings["stable_beginning_check_seconds"] = 60  # the loop never gets there
        self.ai.server_starts, self.ai.forget_read = lambda: 1, lambda: None  # type: ignore[attr-defined]
        self.ai.close_reading = lambda: None  # type: ignore[attr-defined]
        answers = app_main.Answers(self.world.engine(self.auth), None, None, max_records=10)
        answers.attach_ai(self.ai)
        answers.model_state = lambda: ("ready", "m", True)  # type: ignore[method-assign]
        stop = app_main.start_advance_reading(answers, self.auth, SimpleNamespace(active_generation=lambda: 1), self.world.svc)
        self.addCleanup(stop)
        self.ai.before_learning()  # type: ignore[attr-defined]
        self.assertEqual(len(self.ai.warmed), 3)
        self.ai.before_learning()  # type: ignore[attr-defined]
        self.assertEqual(len(self.ai.warmed), 3)

    def test_an_advance_reading_is_nobody_waiting_and_the_learning_keeps_out_of_its_slot(self) -> None:
        world, _auth = trm._ready(self)  # noqa: SLF001
        seen: list[tuple[str, Any]] = []
        idle: list[bool] = []

        class Model:
            def complete_json(self, question: str, keys: set[str], **more: Any) -> dict[str, Any]:
                if more["schema_name"] == "warm":
                    idle.append(runner.idle())
                seen.append((more["schema_name"], more.get("id_slot")))
                return {"parsed": {}}

        adapter = Model()
        runner = AiRunner(SimpleNamespace(get_adapter=lambda: adapter), world.svc)
        runner.enabled = lambda: True  # type: ignore[method-assign]
        order: list[int] = []
        runner.before_learning = lambda: order.append(len(seen))
        self.assertTrue(runner.warm("list", 30))
        runner.learn_form("table", system_prompt="learn", schema={"required": []}, think=False, seconds=5, max_tokens=8)
        self.assertEqual((idle, order, seen), ([True], [1], [("warm", 0), ("table_words", 3)]))


    def test_a_question_stops_a_running_learning_call(self) -> None:
        world, _auth = trm._ready(self)  # noqa: SLF001
        started = threading.Event()

        class Model:
            def complete_json(self, question: str, keys: set[str], **more: Any) -> dict[str, Any]:
                if more["schema_name"] != "table_words":
                    return {"parsed": {"operation": "sum"}}
                started.set()
                until = time.monotonic() + 10
                while not more["cancel"].is_cancelled() and time.monotonic() < until:
                    time.sleep(0.01)
                return {"parsed": {"late": True}}

        adapter = Model()
        runner = AiRunner(SimpleNamespace(get_adapter=lambda: adapter), world.svc)
        runner.enabled = lambda: True  # type: ignore[method-assign]
        learned: list[Any] = []
        learning = threading.Thread(target=lambda: learned.append(runner.learn_form(
            "table", system_prompt="learn", schema={"required": []}, think=False, seconds=20, max_tokens=8)))
        learning.start()
        self.assertTrue(started.wait(5))
        began = time.monotonic()
        form = runner.plan_form("q", "ann", system_prompt="list", schema={"required": ["operation"]}, think=False,
                                seconds=20, max_tokens=8)
        learning.join(5)
        self.assertLess(time.monotonic() - began, 6)
        self.assertEqual((form, learned, runner.gave_way, runner.idle()), ({"operation": "sum"}, [None], 1, True))


class AQuestionNeverWaits(unittest.TestCase):
    def test_a_question_stops_the_advance_reading(self) -> None:
        world, _auth = trm._ready(self)  # noqa: SLF001
        started, seen = threading.Event(), []

        class Slow:
            def complete_json(self, question: str, keys: set[str], **more: Any) -> dict[str, Any]:
                if more["schema_name"] != "warm":
                    return {"parsed": {"operation": "sum"}}
                started.set()
                until = time.monotonic() + 10
                while not more["cancel"].is_cancelled() and time.monotonic() < until:
                    time.sleep(0.01)
                seen.append(more["cancel"].is_cancelled())
                return {"parsed": {}}

        adapter = Slow()
        runner = AiRunner(type("Models", (), {"get_adapter": lambda self: adapter})(), world.svc)
        runner.enabled = lambda: True  # type: ignore[method-assign]
        done: list[bool] = []
        warming = threading.Thread(target=lambda: done.append(runner.warm("list", 30)))
        warming.start()
        self.assertTrue(started.wait(5))
        form = runner.plan_form("q", "ann", system_prompt="another list", schema={"required": ["operation"]}, think=False,
                                seconds=5, max_tokens=8)
        warming.join(5)
        self.assertEqual((form, seen, done), ({"operation": "sum"}, [True], [False]))
        self.assertEqual(runner._place("list"), {"id_slot": 0})  # noqa: SLF001 - its own slot from then on
        self.assertEqual(runner._place("another list"), {})  # noqa: SLF001 - never read ahead: the server chooses
        self.assertEqual([runner._place(str(n), take=True)["id_slot"] for n in range(4)], [1, 2, 3, 0])  # noqa: SLF001


_REPLY = {"choices": [{"message": {"content": '{"operation":"sum"}'}, "finish_reason": "stop"}]}


class ACancelNeverWaitsForTheServer(unittest.TestCase):
    """The real model client; the server holds back the headers of the advance reading, as a reply that is not finished does."""

    def setUp(self) -> None:
        self.world, _auth = trm._ready(self)  # noqa: SLF001

    def runner(self, endpoint: str, transport: Any = None) -> AiRunner:
        world = self.world
        guard = EgressGuard.from_config(world.cfg, config_service=world.svc, audit_db_path=world.root / "egress.sqlite",
                                        last_block_path=world.root / "block.json")
        slot = ModelSlotConfig.from_engine_config(world.cfg, slot_name="m", endpoint_url=endpoint, model_id="m", ctx_size=2048)
        adapter = LocalModelAdapter(slot, guard, audit_store=world.audit, config_service=world.svc, transport=transport)
        runner = AiRunner(SimpleNamespace(get_adapter=lambda: adapter), world.svc)
        runner.enabled = lambda: True  # type: ignore[method-assign]
        return runner

    def ask_during_warm(self, runner: AiRunner, started: threading.Event) -> tuple[Any, float]:
        warming = threading.Thread(target=runner.warm, args=("list", 30), daemon=True)
        warming.start()
        self.assertTrue(started.wait(10))
        began = time.monotonic()
        form = runner.plan_form("q", "ann", system_prompt="another list", schema={"required": ["operation"]}, think=False,
                                seconds=20, max_tokens=8)
        return form, time.monotonic() - began

    def test_the_question_goes_on_whatever_the_server_does(self) -> None:
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def serve(request: httpx.Request) -> httpx.Response:
            if b"query_form" not in request.content:
                started.set()
                release.wait(25)
            return httpx.Response(200, json=_REPLY)

        form, took = self.ask_during_warm(self.runner("http://127.0.0.1:9", httpx.MockTransport(serve)), started)
        self.assertEqual(form, {"operation": "sum"})
        self.assertLess(took, 6)


class ARestartedServerHasReadNothing(unittest.TestCase):
    def setUp(self) -> None:
        StableBeginning.setUp(self)  # type: ignore[arg-type]

    def test_a_restart_between_two_checks_is_read_again(self) -> None:
        starts = [1]
        self.ai.server_starts = lambda: starts[0]  # type: ignore[attr-defined]
        forgot: list[int] = []
        self.ai.forget_read = lambda: forgot.append(starts[0])  # type: ignore[attr-defined]
        self.ai.close_reading = lambda: None  # type: ignore[attr-defined]
        self.settings["stable_beginning_check_seconds"] = 0.05
        answers = app_main.Answers(self.world.engine(self.auth), None, None, max_records=10)
        answers.attach_ai(self.ai)
        answers.model_state = lambda: ("ready", "m", True)  # type: ignore[method-assign]
        # the same generation and rights all along: only the server's start counter moves
        stop = app_main.start_advance_reading(answers, self.auth, SimpleNamespace(active_generation=lambda: 1), self.world.svc)
        self.addCleanup(stop)

        def wait_for(count: int) -> None:
            until = time.monotonic() + 30
            while len(self.ai.warmed) < count and time.monotonic() < until:
                time.sleep(0.05)
            self.assertEqual(len(self.ai.warmed), count)

        wait_for(3)
        time.sleep(0.5)
        self.assertEqual(len(self.ai.warmed), 3)
        starts[0] = 2
        wait_for(6)
        self.assertEqual(forgot, [1, 2])

    def test_every_model_put_in_use_counts_and_its_places_are_forgotten(self) -> None:
        adapter = SimpleNamespace()
        service = AppModelService(config_service=mock.Mock(), egress_guard=mock.Mock(), audit_store=None, vault=None,
                                  data_dir=Path(self.world.root), local_candidate_factory=lambda **_kw: (mock.Mock(), adapter))
        service._test_adapter = lambda *_a, **_k: (1, 1.0)  # type: ignore[method-assign]  # words, seconds
        service._start_monitor = lambda: None  # type: ignore[method-assign]
        service.config_service.load.return_value.get.return_value = 2048
        runner = AiRunner(service, self.world.svc)
        for expected in (1, 2):
            self.assertTrue(service.test_choice(source="local", model_file=Path("model.gguf")))
            self.assertEqual(runner.server_starts(), expected)
        runner._place("list", take=True)  # noqa: SLF001
        runner.forget_read()
        self.assertEqual(runner._place("list"), {})  # noqa: SLF001


class ClosingTheApp(unittest.TestCase):
    def test_a_running_advance_reading_is_stopped_and_no_other_starts(self) -> None:
        world, _auth = trm._ready(self)  # noqa: SLF001
        started, seen = threading.Event(), []

        class Slow:
            def complete_json(self, question: str, keys: set[str], **more: Any) -> dict[str, Any]:
                started.set()
                until = time.monotonic() + 10
                while not more["cancel"].is_cancelled() and time.monotonic() < until:
                    time.sleep(0.01)
                seen.append(more["cancel"].is_cancelled())
                return {"parsed": {}}

        adapter = Slow()
        runner = AiRunner(SimpleNamespace(get_adapter=lambda: adapter), world.svc)
        runner.enabled = lambda: True  # type: ignore[method-assign]
        warming = threading.Thread(target=runner.warm, args=("list", 30))
        warming.start()
        self.assertTrue(started.wait(5))
        answers = app_main.Answers(None, None, None, max_records=10)
        answers.attach_ai(runner)
        app_main.start_advance_reading(answers, None, None, world.svc)()
        warming.join(5)
        self.assertEqual(seen, [True])
        self.assertFalse(runner.warm("list", 30))


class AQuestionWaitsForTheReadingOfItsOwnBeginning(unittest.TestCase):
    def test_the_reading_is_not_stopped_and_the_question_keeps_its_full_time(self) -> None:
        world, _auth = trm._ready(self)  # noqa: SLF001
        started, cancelled, left = threading.Event(), [], []

        class Model:
            def complete_json(self, question: str, keys: set[str], **more: Any) -> dict[str, Any]:
                if more["schema_name"] != "warm":
                    left.append(more["deadline"] - time.monotonic())
                    return {"parsed": {"operation": "sum"}}
                started.set()
                time.sleep(2)
                cancelled.append(more["cancel"].is_cancelled())
                return {"parsed": {}}

        adapter = Model()
        runner = AiRunner(type("Models", (), {"get_adapter": lambda self: adapter})(), world.svc)
        runner.enabled = lambda: True  # type: ignore[method-assign]
        warming = threading.Thread(target=lambda: runner.warm("list", 30))
        warming.start()
        self.assertTrue(started.wait(5))
        form = runner.plan_form("q", "ann", system_prompt="list", schema={"required": ["operation"]}, think=False,
                                seconds=30, max_tokens=8, deadline=time.monotonic() + 3)
        warming.join(5)
        self.assertEqual((form, cancelled), ({"operation": "sum"}, [False]))
        self.assertGreater(left[0], 2)  # the two seconds behind the reading did not count against the question


if __name__ == "__main__":
    unittest.main()
