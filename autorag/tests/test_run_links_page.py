"""core2: "How your tables belong together". Each link has one state, the one the answers really use, and an answer uses or
refuses accordingly; two certain ways are asked once and never chosen silently. Through the app's own build and engine."""

from __future__ import annotations

import re
import sqlite3
import sys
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
from autorag.tests.test_nokeys_links import _same_names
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

    def test_the_page_says_every_state_in_words(self) -> None:
        ready = _Ready(self)
        svc = ready.world.svc
        from autorag.ui.server import _text

        ready.choose(ready.row("places", "lands"), am.REJECT)
        html = links_view.links_section(ready.data(), lambda key, **values: _text(svc, key, **values), "", 9)
        self.assertIn('data-state="rejected"', html)
        self.assertIn('data-state="unconfirmed"', html)
        self.assertIn("Each order belongs to one buyer", html)
        self.assertIn("declared in the database", html)


def _made(reference: str, state: str, *, clear: bool = False, can: bool = True, weak: bool = False, why: str = "found") -> dict[str, Any]:
    return {"reference": reference, "state": state, "why": why, "weak": weak, "child": "main.orders", "child_column": "a",
            "parent": "main.buyers", "parent_column": "b", "can_accept": can, "clear": clear, "percent": 100, "listed": clear}


class Groups(unittest.TestCase):
    """PM reading of pages2: one group per kind of link; "Please decide" holds only what really needs a person."""

    ROWS = [_made("clear", "waiting", clear=True), _made("doubt", "waiting"), _made("search", "unconfirmed"),
            _made("yes", "confirmed", why="confirmed"), _made("declared", "unconfirmed", can=False, why="declared"),
            _made("weak", "waiting", weak=True, why="chance"), _made("unusable", "waiting", can=False, why="parent_not_unique"),
            _made("no", "rejected", why="rejected")]

    def html(self) -> str:
        data = {"generation": 1, "links": self.ROWS, "ways": []}
        return links_view.links_section(data, lambda key, **values: key, "", 9)

    def group(self, title: str) -> str:
        """From the group's title to the next group."""
        rest = self.html().split(title, 1)[1]
        return re.split('<h3>|<details class="group">', rest, maxsplit=1)[0]

    def references(self, title: str) -> list[str]:
        return re.findall('data-reference="([^"]*)"', self.group(title))

    def buttons(self, reference: str) -> list[str]:
        item = self.html().split(f'data-reference="{reference}"', 1)[1].split("</li>", 1)[0]
        return re.findall('name="choice" value="([^"]*)"', item)

    def test_please_decide_holds_only_what_needs_a_person(self) -> None:
        self.assertEqual(self.references("UI-LINKS-DECIDE"), ["doubt", "search"])

    def test_the_listed_links_are_folded_and_have_no_button_of_their_own(self) -> None:
        self.assertEqual(self.references("UI-LINKS-PROBABLE"), ["clear"])
        self.assertIn('<details class="group"><summary>UI-LINKS-PROBABLE', self.html())
        self.assertNotIn("/links/recommended", self.html())

    def test_more_questions_than_the_page_shows_are_folded_not_lost(self) -> None:
        data = {"generation": 1, "links": self.ROWS, "ways": []}
        page = links_view.links_section(data, lambda key, **values: key, "", 1)
        self.assertLess(page.index('data-reference="doubt"'), page.index("UI-SHOW-MORE"))
        self.assertLess(page.index("UI-SHOW-MORE"), page.index('data-reference="search"'))

    def test_links_in_use_have_their_own_folded_group_and_can_be_switched_off(self) -> None:
        self.assertEqual(self.references("UI-LINKS-IN-USE"), ["yes", "declared"])
        self.assertIn('<details class="group"><summary>UI-LINKS-IN-USE', self.html())
        for reference in ("yes", "declared"):
            self.assertEqual(self.buttons(reference), ["reject"], reference)

    def test_noise_unusable_and_rejected_are_folded_under_unlikely(self) -> None:
        self.assertEqual(self.references("UI-LINKS-UNLIKELY"), ["weak", "unusable", "no"])
        self.assertIn('<details class="group"><summary>UI-LINKS-UNLIKELY', self.html())
        self.assertEqual(self.buttons("weak"), ["accept", "reject"])
        self.assertEqual(self.buttons("unusable"), ["reject"])
        self.assertEqual(self.buttons("no"), ["accept"])
        self.assertIn("UI-LINKS-WHY-parent_not_unique", self.group("UI-LINKS-UNLIKELY"))


def _state(child: str, parent: str, column: str, parent_column: str, share: float, state: str = "unconfirmed") -> am.LinkState:
    return am.LinkState(f"{child}.{column}>{parent}", child, column, parent, parent_column, state, "found", share, can_accept=True)


class WhatIsListed(unittest.TestCase):
    def test_a_found_link_is_listed_only_when_every_row_matches_and_the_name_names_the_parent(self) -> None:
        good = _state("main.track", "main.genres", "genre_id", "genre_id", 1.0)
        others = [_state("main.track", "main.genres", "genre_id", "genre_id", 0.99),
                  _state("main.track", "main.genre", "id", "id", 1.0),
                  _state("main.staff", "main.buyers", "last_name", "last_name", 1.0),
                  _state("main.orders", "main.clients", "cust_ref", "client_no", 1.0),
                  _state("main.track", "main.genres", "genre_id", "genre_id", 1.0, "confirmed")]
        self.assertEqual(am.listed_links([good, *others]), (good,))


class AcceptTheListed(unittest.TestCase):
    def test_the_one_button_confirms_what_the_page_named_and_an_old_page_stores_nothing(self) -> None:
        # count32: these links the data proves, so they wait for nothing; the button is tried on links that are not proven
        patcher = mock.patch.object(am, "_proven", lambda links, states, *_: (links, states))
        patcher.start()
        self.addCleanup(patcher.stop)
        with mock.patch.object(sys.modules[__name__], "_shop", _same_names):  # found links: these are listed
            ready = _Ready(self)
        named = ready.admin.recommendation()
        links = {row["reference"] for row in named["links"]}
        self.assertTrue(links)
        self.assertEqual(ready.admin.accept_all("0", named["shown"], by="ada"), "UI-LINKS-CHANGED")
        self.assertEqual({row["reference"] for row in ready.admin.recommendation()["links"]}, links)
        count = ready.admin.accept_all(str(ready.data()["generation"]), named["shown"], by="ada")
        self.assertEqual(count, len(named["links"]) + len(named["columns"]) + len(named["ways"]))
        self.assertEqual({r["state"] for r in ready.data()["links"] if r["reference"] in links}, {"confirmed"})
        self.assertFalse(ready.admin.recommendation()["columns"])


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
