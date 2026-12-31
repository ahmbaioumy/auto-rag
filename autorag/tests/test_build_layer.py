"""The new Build from the sources page: real settings, store, source and runner; the model is scripted."""
from __future__ import annotations

import contextlib
import json
import sqlite3
import threading
import time
import unittest

import httpx

from autorag.engine.ai_path import AiRunner
from autorag.engine.ai_reasons import WHY_BUILD
from autorag.engine.build_journal import BuildJournal
from autorag.engine.build_layer import AppBuildModel
from autorag.engine.build_model_lease import LEASE
from autorag.engine.build_review_service import BuildReviewService
from autorag.engine.model_adapter import CancelToken
from autorag.tests import test_loop_model_call as calls
from autorag.tests.test_w2flow_first_build import FirstBuild
from autorag.ui import sources_view
from scripts.coredata.step2_scripted import GoodModel


class Scripted:
    """The app's adapter as far as the Build uses it; the replies come from the scripted good model."""

    def __init__(self, hold_at: int = 0) -> None:
        self.model, self.seen, self.hold_at = GoodModel(), 0, hold_at
        self.holding, self.go_on = threading.Event(), threading.Event()
        self.during: list = []

    def answering_adapter(self):
        return self

    def count_tokens(self, text):
        return None

    def complete_json(self, user_prompt, required_keys, *, system_prompt, schema, cancel, **_rest):
        self.seen += 1
        self.during.append(LEASE.held_by_build)
        if self.seen == self.hold_at:
            self.holding.set()
            self.go_on.wait(60)
        if cancel.is_cancelled():
            raise RuntimeError("stopped")
        return {"parsed": json.loads(self.model.complete(system_prompt, user_prompt, schema, {}))}


class NewBuild(FirstBuild):
    def setUp(self) -> None:
        super().setUp()
        read = self.svc.engine_setting
        self.svc.engine_setting = lambda section, key: (True if (section, key) == ("build_route", "new_build")
                                                        else read(section, key))
        path = self.root / "shop.sqlite"
        with contextlib.closing(sqlite3.connect(path)) as db:
            for month in ("01", "02"):  # two month tables: something the admin has to be asked
                db.execute(f"CREATE TABLE sale_2024_{month} (sale_id INTEGER PRIMARY KEY, sale_date TEXT, amount INTEGER)")
                db.executemany(f"INSERT INTO sale_2024_{month} VALUES (?,?,?)",
                               ((int(month) * 1000 + i, f"2024-{month}-{i % 27 + 1:02d}", i % 90) for i in range(60)))
            db.commit()
        self.controller.test_and_save({"id": "shop", "name": "shop", "dialect": "sqlite", "database": str(path)})
        self.controller.save_tables(["sale_2024_01", "sale_2024_02"], "shop")
        self.controller.confirm_local_storage("admin")

    def finish(self) -> dict:
        until = time.monotonic() + 90
        while self.controller.state().get("state") == "running" and time.monotonic() < until:
            time.sleep(0.1)
        self.assertTrue(self.controller.stop_and_wait(60))
        return self.controller.state()

    def test_first_source_is_written_to_the_settings_and_built_and_a_replacement_waits(self) -> None:
        self.skipTest("the Build in use is proven in test_w2flow_first_build")

    def test_the_new_build_asks_publishes_nothing_and_holds_the_model(self) -> None:
        model = self.controller.model_service = Scripted()
        before = self.store.active_generation()
        self.controller.start_build("admin")
        state = self.finish()
        self.assertEqual(state["state"], "ready", state)
        self.assertEqual(state["failed_units"], 0, state)
        self.assertGreater(state["calls"], 0)
        self.assertGreater(state["questions"], 0)
        self.assertEqual(self.store.active_generation(), before)
        self.assertEqual(self.published, [])
        self.assertTrue(all(model.during))
        self.assertFalse(LEASE.held_by_build)
        shown = sources_view.progress_html(state, lambda key, **values: f"{key} {values}")
        self.assertIn("UI-SOURCE-BUILD-QUESTIONS-COUNT", shown)

    def test_stop_and_build_again_goes_on_and_chat_says_why_no_ai_meanwhile(self) -> None:
        model = self.controller.model_service = Scripted(hold_at=2)
        self.controller.start_build("admin")
        self.assertTrue(model.holding.wait(60))
        chat = AiRunner(model, self.svc)
        chat.enabled = lambda: True
        self.assertIsNone(chat.ready_adapter())
        self.assertEqual(chat.status(), WHY_BUILD)
        self.controller.request_stop()
        model.go_on.set()
        state = self.finish()
        self.assertEqual((state["state"], state.get("resumable")), ("stopped", True), state)
        self.assertIs(chat.ready_adapter(), model)

        again = self.controller.model_service = Scripted()
        self.controller.start_build("admin")
        state = self.finish()
        self.assertEqual(state["state"], "ready", state)
        whole = state["calls"] + 1  # one unit was finished before Stop and is not asked again
        with contextlib.closing(sqlite3.connect(self.controller.data_root / "build_journal.sqlite")) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM units WHERE state!='succeeded'").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM units").fetchone()[0], whole)
        self.assertEqual(again.seen, state["calls"])

    def test_the_answers_to_the_built_questions_give_the_ready_figures(self) -> None:
        """The wiring of the running app: copy, packages, journal, then the clicks and DECIDE over the run directory."""
        self.controller.model_service = Scripted()
        self.controller.start_build("admin")
        self.assertEqual(self.finish()["state"], "ready")
        service = BuildReviewService(self.controller.data_root, svc=self.svc)
        clicks = 0
        while (data := service.page())["screen"] == "question":
            item = data["question"]
            self.assertFalse(item["stale"], item["title"])
            clicks += 1
            self.assertLess(clicks, 26)
            if item.get("entries"):
                result = service.confirm_list("admin", item["id"], item["proposal_hash"],
                                              [e["key"] for e in item["entries"]])
            else:
                # the scripted model proposes "amount" as what names an event: the admin says no
                choice = "no" if item["kind"] == "identity" else item["choices"][0]["id"]
                result, _found = service.answer("admin", item["id"], item["proposal_hash"], choice, {}, False)
                if result == "confirm":
                    result, _found = service.answer("admin", item["id"], item["proposal_hash"], choice, {}, True)
            self.assertEqual(result, "saved", item["title"])
        self.assertEqual(data["screen"], "finish", data)
        self.assertEqual(service.finish("admin"), "saved")
        self.assertEqual(service.page()["screen"], "ready")
        with contextlib.closing(sqlite3.connect(self.controller.data_root / "build_ready.sqlite")) as db:
            tables = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        self.assertTrue(tables)

    def test_without_a_tested_model_it_says_so(self) -> None:
        self.controller.start_build("admin")
        state = self.finish()
        self.assertEqual((state["state"], state["reason"]), ("failed", "UI-SOURCE-BUILD-NO-MODEL"), state)


class TheRealAdapter(unittest.TestCase):
    def test_the_build_call_goes_through_the_app_adapter_with_its_schema(self) -> None:
        server = calls.Server('{"slice": "S1"}')
        _world, adapter = calls.adapter_for(self, server)
        schema = {"type": "object", "properties": {"slice": {"type": "string"}}, "required": ["slice"]}
        got = AppBuildModel(adapter, CancelToken()).complete("read", "the lines", schema, {"max_tokens": 50, "timeout": 30})
        self.assertEqual(json.loads(got.text), {"slice": "S1"})
        sent = server.payloads[0]
        self.assertEqual(sent["response_format"]["json_schema"]["schema"], schema)
        self.assertEqual((sent["max_tokens"], sent["messages"][0]["content"]), (50, "read"))


del FirstBuild

if __name__ == "__main__":
    unittest.main()
