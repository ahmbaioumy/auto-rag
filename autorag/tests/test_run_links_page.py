"""core2: "How your tables belong together". Each link has one state, the one the answers really use, and an answer uses or
refuses accordingly; two certain ways are asked once and never chosen silently. Through the app's own build and engine."""

from __future__ import annotations

import sqlite3
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from autorag import app_main
from autorag.engine import answer_engine as ae
from autorag.engine import answer_model as am
from autorag.engine import generated_measures as gm
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm
from autorag.ui import links_view

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = tr.tearDownModule  # noqa: N816

_LANDS = ("Norway", "Chile", "Kenya", "Japan")


def _shop(path: Path) -> Path:
    """Orders reach lands two declared ways: through the customer and through the delivery address."""
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE lands (land_id INTEGER PRIMARY KEY, land_title TEXT NOT NULL)")
        conn.executemany("INSERT INTO lands VALUES (?, ?)", [(i, _LANDS[i % 4] + " " + "abcdefghij"[i % 10] + "abcde"[i % 5] + "abcdefgh"[i % 8]) for i in range(1, 41)])
        conn.execute("CREATE TABLE places (place_id INTEGER PRIMARY KEY, land_id INTEGER NOT NULL REFERENCES lands(land_id))")
        conn.executemany("INSERT INTO places VALUES (?, ?)", [(i, (i * 3) % 40 + 1) for i in range(1, 121)])
        conn.execute("CREATE TABLE buyers (buyer_id INTEGER PRIMARY KEY, place_id INTEGER NOT NULL REFERENCES places(place_id))")
        conn.executemany("INSERT INTO buyers VALUES (?, ?)", [(i, (i * 7) % 120 + 1) for i in range(1, 91)])
        conn.execute("CREATE TABLE orders (order_id INTEGER PRIMARY KEY, buyer_id INTEGER NOT NULL REFERENCES buyers(buyer_id), "
                     "delivery_id INTEGER NOT NULL REFERENCES places(place_id), amount INTEGER NOT NULL)")
        conn.executemany("INSERT INTO orders VALUES (?, ?, ?, ?)",
                         [(i, (i * 11) % 90 + 1, (i * 13) % 120 + 1, (i * 17) % 89 + 1) for i in range(1, 301)])
    return path


class _Ready:
    def __init__(self, case: unittest.TestCase) -> None:
        with mock.patch.object(trm, "_db", _shop):
            self.world = trm._World(case)  # noqa: SLF001
        self.world.hidden = ()
        self.auth = tr._auth(case)  # noqa: SLF001
        self.auth.grant_resource("analyst", [trm.SRC])
        self.world.build()
        self.admin = app_main.AdminKnowledge(self.world.store, trm.SRC, self.world.svc)

    def data(self) -> dict[str, Any]:
        return self.admin.links()

    def row(self, child: str, parent: str) -> dict[str, Any]:
        return next(r for r in self.data()["links"] if (r["child"], r["parent"]) == (child, parent))

    def choose(self, row: dict[str, Any], choice: str) -> str:
        return self.admin.choose_link(row["reference"], choice, str(self.data()["generation"]))

    def ask(self, question: str) -> ae.Answer:
        return self.world.engine(self.auth).answer(question, "ann")


class OneStatePerLink(unittest.TestCase):
    def test_a_rejected_link_is_shown_refused_over_and_can_be_taken_back(self) -> None:
        ready = _Ready(self)
        question = "What is the number of orders per land_title?"
        row = ready.row("places", "lands")
        self.assertEqual((row["state"], row["why"], row["percent"]), ("unconfirmed", "declared", 100), row)
        self.assertEqual(ready.choose(row, am.REJECT), "saved")
        row = ready.row("places", "lands")
        self.assertEqual((row["state"], row["can_accept"]), ("rejected", True), row)
        refused = ready.ask(question)
        self.assertIsNotNone(refused.message_id, refused)
        self.assertEqual(ready.choose(row, am.ACCEPT), "saved")
        self.assertEqual(ready.row("places", "lands")["state"], "confirmed")

    def test_a_page_read_before_a_change_stores_nothing(self) -> None:
        ready = _Ready(self)
        row, generation = ready.row("places", "lands"), str(ready.data()["generation"])
        self.assertEqual(ready.choose(row, am.REJECT), "saved")
        self.assertEqual(ready.admin.choose_link(row["reference"], am.ACCEPT, generation), "UI-LINKS-CHANGED")
        self.assertEqual(ready.row("places", "lands")["state"], "rejected")

    def test_probably_right_is_first_and_bulk_accept_names_the_visible_links(self) -> None:
        ready = _Ready(self)
        data = ready.data()
        svc = ready.world.svc
        from autorag.ui.server import _text

        html = links_view.links_section(data, lambda key, **values: _text(svc, key, **values), "")
        self.assertLess(html.index("Probably right"), html.index("Please decide"))
        self.assertIn("Accept all of these", html)
        self.assertIn(str(sum(1 for row in data["links"] if row["clear"])), html)
        self.assertIn("<ul>", html.split("Accept all of these", 1)[0])
    def test_the_page_says_every_state_in_words(self) -> None:
        ready = _Ready(self)
        svc = ready.world.svc
        from autorag.ui.server import _text

        ready.choose(ready.row("places", "lands"), am.REJECT)
        html = links_view.links_section(ready.data(), lambda key, **values: _text(svc, key, **values), "")
        self.assertIn('data-state="rejected"', html)
        self.assertIn('data-state="unconfirmed"', html)
        self.assertIn("Orders belong to buyers", html)
        self.assertIn("declared in the database", html)


class TwoCertainWays(unittest.TestCase):
    QUESTION = "What is the number of orders per land_title?"

    def test_asked_until_the_admin_chooses_then_answered_that_way(self) -> None:
        ready = _Ready(self)
        before = ready.ask(self.QUESTION)
        self.assertFalse(before.message_id is None and before.text, before)  # never chosen silently
        way = next(w for w in ready.data()["ways"] if w["subject"] == "orders>places")
        self.assertEqual([len(o["path"]) for o in way["options"]], [1, 2])
        direct = way["options"][0]
        self.assertEqual(direct["path"][0]["child_column"], "delivery_id")
        self.assertEqual(ready.admin.choose_way("orders>places", direct["key"], str(ready.data()["generation"])), "saved")
        out = ready.ask(self.QUESTION)
        self.assertIsNone(out.message_id, out)
        with sqlite3.connect(ready.world.db) as conn:
            expected = conn.execute("SELECT l.land_title, COUNT(*) FROM orders o JOIN places p ON p.place_id = o.delivery_id "
                                    "JOIN lands l ON l.land_id = p.land_id GROUP BY l.land_title").fetchall()
        for title, number in expected:
            self.assertIn(f"{title}: {number}", out.text)
        self.assertTrue(any("by way of places, lands" in note for note in out.note_texts), out.note_texts)


class OneClick(unittest.TestCase):
    def test_recommended_confirms_the_clear_links_too(self) -> None:
        ready = _Ready(self)
        with mock.patch.object(am, "found_needs_confirmation", lambda _service: True):
            count = ready.admin.recommended(by="ada")
        self.assertIsInstance(count, int)
        self.assertGreater(count, 0)
        self.assertFalse([r for r in ready.data()["links"] if r["clear"]])


if __name__ == "__main__":
    unittest.main()
