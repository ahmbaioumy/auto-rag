"""person7: a model that is ready after the first Build judges the columns once, giving way to people; the admin's answer for a
table the model could not tell opens or closes its columns and holds through the next Build. Invented data."""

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
            for i in range(300):  # several rows a driver, a few words each many times: no rule of this tree closes them
                conn.execute("INSERT INTO driver_marks VALUES (?,?,?)", (100 + i % 60, f"tw{i % 45}", f"cw{i % 50}"))
        self.addCleanup(cm.set_provider, None)
        self.ready: list[Any] = []
        cm.set_provider(lambda: self.ready[0] if self.ready else None, Path(tempfile.mkdtemp()) / "closed.json")
        self.world.build()
        self.admin = app_main.AdminKnowledge(self.world.store, trm.SRC, self.world.svc)
        self.service = app_update.create_update_service(store=self.world.store, source=self.world.source, pack=None,
                                                        config_service=self.world.svc, audit=self.world.audit)
        self.service.request_update = lambda: bool(self.service._run("by_hand", lambda: False))  # noqa: SLF001 - no thread

    def marks(self) -> dict[str, str]:
        snapshot = kb.read_structure(self.world.store, self.world.store.active_generation(), trm.SRC)
        return {c.name: c.person for t in snapshot.tables if t.name == "driver_marks" for c in t.columns}

    def card(self) -> dict[str, Any] | None:
        return next((d for d in up.collect(self.admin, "admin")["doubts"] if d["cause"] == "persons"), None)

    def page(self) -> str:
        from autorag.ui.server import _text

        return uv.page(up.collect(self.admin, "admin"), lambda key, **values: _text(self.world.svc, key, **values), "")

    def judge(self, ai: _Ai) -> None:
        learner = layer_learn.Learner(lambda: self.admin, ai, self.world.svc)
        learner.judge = lambda: app_update.judge_columns(self.service, self.world.svc, learner.ask_columns)
        learner.judge_columns()
        learner.judge_columns()  # once

    def test_judged_later_then_the_admin_opens_or_closes_and_it_holds(self) -> None:
        self.assertEqual("", self.marks()["trail_word"])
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
        self.assertEqual(cm.DOUBTED, self.marks()["trail_word"])
        self.assertNotIn("fixed rules only", self.page())
        self.judge(ai)
        self.assertEqual(asked, ai.calls)  # judged: nothing is asked again
        card = self.card()
        self.assertIsNotNone(card)
        self.assertIn("trail_word", self.page())
        with mock.patch.object(app_main.AdminKnowledge, "_may_see", return_value=True):
            self.assertEqual("saved", up.answer(self.admin, "admin", card["key"], "no",
                                                str(self.world.store.active_generation()), self.service))
        self.assertEqual(("", ""), (self.marks()["trail_word"], self.marks()["cab_word"]))
        self.world.build()
        self.assertEqual("", self.marks()["trail_word"])
        self.assertIsNone(self.card())
        cm.decide(card["keys"], True)
        self.world.build()
        self.assertEqual(cm.CLOSED, self.marks()["trail_word"])


if __name__ == "__main__":
    unittest.main()
