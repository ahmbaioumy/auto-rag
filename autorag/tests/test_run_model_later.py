"""person9: a model that is ready after the first Build looks once at the columns the rules left open, giving way to people.
Switch off: its finds are only listed. Switch on: closed at once, and one button opens them for good. Invented data."""

from __future__ import annotations

import datetime as dt
import sqlite3
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from autorag import app_main
from autorag.engine import app_update, column_model as cm, layer_learn
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_build as kb
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_catalog as trc
from autorag.tests import test_run_measures as trm
from autorag.ui import understood_pages as up
from autorag.ui import understood_view as uv

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = tr.tearDownModule  # noqa: N816


class _Ai:
    """What the learner asks: idle or not, and one call. Says "unsure" of every column: the worst model."""

    gave_way = 0

    def __init__(self) -> None:
        self.busy, self.calls = False, 0

    def idle(self) -> bool:
        return not self.busy

    def learn_form(self, prompt: str, *, schema: Any, **_more: Any) -> dict[str, Any]:
        self.calls += 1
        return {name: {"reason": "x", "answer": cm.UNSURE} for name in schema["required"]}


class LaterModelTest(unittest.TestCase):
    def setUp(self) -> None:
        self.world = trc._Haulage(self)  # noqa: SLF001
        with sqlite3.connect(self.world.db) as conn:
            conn.execute("CREATE TABLE drivers (driver_ref INTEGER PRIMARY KEY, contact_email TEXT, born_on DATE)")
            conn.execute("CREATE TABLE driver_marks (driver_ref INTEGER, trail_word TEXT, cab_word TEXT)")
            for i in range(60):
                born = (dt.date(1950, 1, 1) + dt.timedelta(days=200 * i)).isoformat()
                conn.execute("INSERT INTO drivers VALUES (?,?,?)", (100 + i, f"d{i}@haul.example", born))
            for i in range(300):  # several rows a driver, many words each a few times: no rule of this tree closes them
                conn.execute("INSERT INTO driver_marks VALUES (?,?,?)", (100 + i % 60, f"tw{i % 140}", f"cw{i % 130}"))
        self.addCleanup(cm.set_provider, None)
        self.ready: list[Any] = []
        cm.set_provider(lambda: self.ready[0] if self.ready else None, Path(tempfile.mkdtemp()) / "closed.json")
        self.world.build()
        self.admin = app_main.AdminKnowledge(self.world.store, trm.SRC, self.world.svc)
        self.service = app_update.create_update_service(store=self.world.store, source=self.world.source, pack=None,
                                                        config_service=self.world.svc, audit=self.world.audit)
        self.service.request_update = lambda: bool(self.service._run("by_hand", lambda: False))  # noqa: SLF001 - no thread

    def hidden(self) -> list[str]:
        return sorted(s for s, i in cm.found(trm.SRC).items() if i["state"] == cm.CLOSED)

    def rows(self) -> list[dict[str, Any]]:
        return up.collect(self.admin, "admin")["finds"]

    def page(self) -> str:
        from autorag.ui.server import _text

        return uv.page(up.collect(self.admin, "admin"), lambda key, **values: _text(self.world.svc, key, **values), "")

    def judge(self, ai: _Ai) -> None:
        learner = layer_learn.Learner(lambda: self.admin, ai, self.world.svc)
        learner.collect = lambda: app_update.collect_columns(self.service, self.world.svc)
        learner.judge_columns()
        learner.judge_columns()  # once

    def press(self, state: str, choice: str) -> None:
        for row in [r for r in self.rows() if r["state"] == state and r["table"].endswith("driver_marks")]:
            self.assertEqual("saved", up.look_at(self.admin, "admin", row["table"], state, choice))

    def looked(self) -> _Ai:
        self.assertIn("fixed rules only", self.page())
        ai = _Ai()
        self.ready.append(ai)
        ai.busy = True
        self.judge(ai)
        self.assertEqual(0, ai.calls)  # people first
        ai.busy = False
        self.judge(ai)
        asked = ai.calls
        self.assertGreater(asked, 0)
        self.judge(ai)
        self.assertEqual(asked, ai.calls)  # looked at: nothing is asked again
        self.assertNotIn("fixed rules only", self.page())
        return ai

    def test_switch_off_only_lists(self) -> None:
        self.looked()
        self.assertEqual([], self.hidden())
        self.assertIn("please look", self.page())
        self.assertEqual([], [a for a in self.page().split("<article ")[1:]
                              if "u-doubt" in a.split(">")[0] and "data-doubt" not in a.split(">")[0]])
        self.assertIn("trail_word", self.page())
        self.press(cm.SUGGESTED, "close")
        self.assertEqual([], [r for r in self.rows() if r["table"].endswith("driver_marks")])
        self.assertIn(gm.HIDDEN, [c.choice for c in self.decisions() if c.subject.endswith("trail_word")])

    def test_switch_on_closes_at_once_and_the_button_opens_for_good(self) -> None:
        real = layer_learn.admin_choice
        with mock.patch.object(layer_learn, "admin_choice", lambda svc, key: True if key == "closes_columns" else real(svc, key)):
            ai = self.looked()
            self.assertTrue([s for s in self.hidden() if s.endswith("trail_word")])
            self.assertIn("Closed by the AI", self.page())
            self.press(cm.CLOSED, "open")
            self.world.build()
            self.judge(ai)
            self.assertFalse([s for s in self.hidden() if "driver_marks" in s])
            self.assertFalse([c for c in self.decisions() if c.subject.endswith("trail_word") and c.choice == gm.HIDDEN])

    def decisions(self) -> list[Any]:
        with self.world.store.reader_for(self.world.store.active_generation()) as reader:
            return [c for c in kb.confirmations_from_items(reader.read_items()) if c.kind == gm.Q_MEASURE]


if __name__ == "__main__":
    unittest.main()
