"""w2flow7: the whole way of step 2 and step 3 with the real settings file, store and Build (no stand-ins)."""

from __future__ import annotations

import contextlib
import ctypes
import dataclasses
import logging
import os
import sqlite3
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path
from types import SimpleNamespace

from autorag.engine.config import ConfigService
from autorag.engine.flow_checks import FlowChecks
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.testsupport import g3_netguard
from autorag.ui.sources_pages import SourcesController, _windows_open_excel_file


class FirstBuild(unittest.TestCase):
    def setUp(self) -> None:
        net = g3_netguard.sockets_blocked()
        net.__enter__()
        self.addCleanup(net.__exit__, None, None, None)
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.svc = ConfigService.for_settings_file(self.root / "settings.yaml")
        self.svc.save({"auto_build": {"profile_sample_rows": 1000}})
        settings = dataclasses.replace(StoreSettings.from_config(self.svc), store_folder=str(self.root / "store"))
        self.store = KnowledgeStore(settings)
        self.published: list[int] = []
        self.controller = SourcesController(self.svc, store=self.store, data_root=self.root / "data",
                                            on_published=lambda _source, generation: self.published.append(generation))

    def database(self, name: str, sales: int) -> Path:
        path = self.root / name
        with contextlib.closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE zone (zone_id INTEGER PRIMARY KEY, zone_label TEXT)")
            db.execute("CREATE TABLE sale (sale_id INTEGER PRIMARY KEY, zone_id INTEGER, amount INTEGER)")
            db.executemany("INSERT INTO zone VALUES (?,?)", [(1, "West"), (2, "East")])
            db.executemany("INSERT INTO sale VALUES (?,?,?)", ((i, i % 2 + 1, i % 90) for i in range(sales)))
            db.commit()
        return path

    def connect(self, path: Path) -> None:
        self.controller.test_and_save({"id": "shop", "name": "shop", "dialect": "sqlite", "database": str(path)})
        self.controller.save_tables(["sale", "zone"], "shop")

    def build(self) -> dict:
        self.controller.confirm_local_storage("admin")
        self.controller.start_build("admin")
        until = time.monotonic() + 120
        while self.controller.state().get("state") == "running" and time.monotonic() < until:
            time.sleep(0.2)
        self.assertTrue(self.controller.stop_and_wait(60))
        return self.controller.state()

    def test_first_source_is_written_to_the_settings_and_built_and_a_replacement_waits(self) -> None:
        first = self.database("first.sqlite", 2500)
        self.connect(first)
        self.assertNotIn("pending_source", self.controller.state())
        self.assertEqual(self.svc.load().get("sources.sql_connections")[0]["database"], str(first.resolve()))
        with self.assertNoLogs("autorag.ui.sources", level=logging.ERROR):
            state = self.build()
        self.assertEqual(state["state"], "ready", state)
        self.assertEqual(state["rows"], 2502, "a table above the profiling sample is counted in full")
        old = self.store.active_generation()

        second = self.database("second.sqlite", 40)
        self.connect(second)
        self.assertEqual(self.svc.load().get("sources.sql_connections")[0]["database"], str(first.resolve()),
                         "the old source stays until a new Build succeeds")
        state = self.build()
        self.assertEqual(state["state"], "ready", state)
        self.assertNotIn("pending_source", state)
        self.assertEqual(self.svc.load().get("sources.sql_connections")[0]["database"], str(second.resolve()))
        self.assertEqual(state["rows"], 42)
        self.assertEqual(self.published[-1], self.store.active_generation())
        self.assertNotEqual(self.store.active_generation(), old)

    @unittest.skipUnless(os.name == "nt", "the Windows file window")
    def test_the_file_window_is_given_a_writable_buffer_without_opening(self) -> None:
        def answer(reference: object) -> int:
            options = reference._obj  # noqa: SLF001 - what Windows would be given
            chosen = ctypes.create_unicode_buffer("C:\\data\\book.xlsx")
            field = ctypes.addressof(options) + type(options).lpstrFile.offset  # reading the field would copy the text
            ctypes.memmove(ctypes.c_void_p.from_address(field).value, chosen, ctypes.sizeof(chosen))
            return 1

        library = mock.Mock()
        library.GetOpenFileNameW = mock.Mock(side_effect=answer)
        with mock.patch("ctypes.WinDLL", return_value=library):
            self.assertEqual(_windows_open_excel_file("Excel\0*.xlsx\0\0", 260), "C:\\data\\book.xlsx")


class OwnNumber(unittest.TestCase):
    def compare(self, unit: str, typed: str, known: str) -> str:
        line = SimpleNamespace(measure="units", filters="none", period="March", read_at="now")
        answer = SimpleNamespace(checked_figures=(SimpleNamespace(displayed="1,200", unit=unit),), source_lines=(line,))
        checks = FlowChecks(SimpleNamespace(get_message=lambda key, **_values: key), SimpleNamespace(ask=lambda *_a, **_k: answer), None, None, None)
        checks._data_version = lambda _answer: "4"  # noqa: SLF001
        return checks.own_number("admin", "total units?", known, typed)["status"]

    def test_a_figure_without_a_unit_is_compared_by_its_number(self) -> None:
        self.assertEqual(self.compare("", "count", "1200"), "same")
        self.assertEqual(self.compare("", "count", "1201"), "different")
        self.assertEqual(self.compare("EUR", "count", "1200"), "different")


class PublishedLayerStep(unittest.TestCase):
    def test_a_published_layer_marks_the_build_step_done_and_unlocks_the_next(self) -> None:
        from autorag.engine import finished_layer
        from autorag.ui import server

        config = SimpleNamespace(settings_file=lambda: Path("settings.yaml"), engine_setting=lambda *_a: True,
                                 get_message=lambda key, **_v: key)
        sources = SimpleNamespace(active_id=lambda: "s", selected_for=lambda _i: ["t"], state=lambda: {"state": "ready"})
        knowledge = SimpleNamespace(store=SimpleNamespace(active_generation=lambda: 2),
                                    review=lambda _p: {"open": True})  # the old source review has no page in the new way
        for published, expected in ((None, "open"), ({"columns": []}, "done")):
            with mock.patch.object(finished_layer, "load", return_value=published), \
                    mock.patch.object(server, "admin_choice", return_value=True):
                facts = server._step_facts(config, sources, knowledge, None, None, None, None, "admin")  # noqa: SLF001
            self.assertEqual(server.step_states(facts)[2]["step"], "build")
            self.assertEqual("done" if facts["build"]["done"] else "open", expected)


if __name__ == "__main__":
    unittest.main()
