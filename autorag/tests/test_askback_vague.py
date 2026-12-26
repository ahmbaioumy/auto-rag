"""OWN-28: a word of size or quality without a figure is asked back as readings the layer offers, on an invented database
built by the real Build. No limit is invented, no model is asked, a filter or year stays on every button."""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "catalog"))

import world as cat_world  # noqa: E402

from autorag import app_main  # noqa: E402
from autorag.engine import answer_factory as af  # noqa: E402
from autorag.engine import app_sources  # noqa: E402
from autorag.engine import knowledge_build as kb  # noqa: E402
from autorag.engine.egress_guard import EgressGuard  # noqa: E402
from autorag.engine.rights import AuthPolicySource  # noqa: E402
from autorag.tests import test_app3_rights as tr  # noqa: E402
from autorag.tests import test_run_measures as trm  # noqa: E402


def _database(path: Path) -> None:
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE depots (depot_id INTEGER PRIMARY KEY, depot_name TEXT);
        CREATE TABLE shipments (shipment_id INTEGER PRIMARY KEY, depot_id INTEGER REFERENCES depots(depot_id),
            required_date DATE, shipped_date DATE);
        CREATE TABLE shipment_lines (line_id INTEGER PRIMARY KEY, shipment_id INTEGER REFERENCES shipments(shipment_id),
            units INTEGER);
    """)
    db.executemany("INSERT INTO depots VALUES (?,?)", [(i, f"Depot {n}") for i, n in enumerate(("North", "South", "East"), 1)])
    db.executemany("INSERT INTO shipments VALUES (?,?,?,?)",
                   [(i, 1 + i % 3, f"2024-0{1 + i % 8}-10", f"2024-0{1 + i % 8}-12") for i in range(1, 41)])
    db.executemany("INSERT INTO shipment_lines VALUES (?,?,?)", [(i, 1 + i % 40, 1 + i % 17) for i in range(1, 121)])
    db.commit()
    db.close()


class VagueWords(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(tmp.cleanup)
        path = Path(tmp.name) / "invented.sqlite"
        _database(path)
        world = cat_world.World(path)
        cls.addClassCleanup(world.close)
        auth = tr._auth(world.case)  # noqa: SLF001
        auth.grant_resource("analyst", [trm.SRC])
        egress = EgressGuard.from_config(world.cfg, config_service=world.svc, audit_db_path=world.root / "egress.sqlite",
                                         last_block_path=world.root / "block.json")
        world.build()

        def components():
            return app_main.build_source_components(
                kb.KnowledgeSource(trm.SRC, world.connect), store=world.store, config=world.cfg, config_service=world.svc,
                pack=app_sources.assigned_pack(world.cfg, world.svc, None) or {}, egress=egress, audit=world.audit,
                gate=af.make_gate(world.svc, AuthPolicySource(auth)), auth=auth)

        components()[2].recommended(by="admin")
        cls.engine = components()[0]

    def ask(self, question: str, conversation: str):
        return self.engine.answer(question, cat_world.USER, conversation_id=conversation)

    def buttons(self, out) -> list[str]:
        return [c.value for c in out.choices][:-1]

    def test_a_size_word_offers_the_thing_ordered_and_says_no_limit_was_given(self) -> None:
        out = self.ask("Big shipments?", "a")
        buttons = self.buttons(out)
        self.assertTrue(1 <= len(buttons) <= 3, out.message)
        self.assertTrue(all("largest" in b and "shipments" in b for b in buttons), buttons)
        self.assertIn("no limit", out.message)
        self.assertIsNone(self.ask(buttons[0], "a").message_id)

    def test_a_named_value_stays_a_filter_on_every_button(self) -> None:
        out = self.ask("Big shipments for Depot North?", "b")
        buttons = self.buttons(out)
        self.assertTrue(buttons and all("Depot North" in x for x in buttons), (out.message, buttons))

    def test_a_year_is_never_dropped(self) -> None:
        """Two dates and none is the usual one: the year is on every button, or there is no button."""
        self.assertTrue(all("2024" in x for x in self.buttons(self.ask("Big shipments in 2024?", "g"))))

    def test_a_best_thing_is_ordered_by_the_records_that_belong_to_it(self) -> None:
        out = self.ask("Which is our best depot?", "c")
        buttons = self.buttons(out)
        self.assertTrue(buttons, out.message)
        self.assertTrue(all("depot" in b.casefold() and "only the 1 " in b for b in buttons), buttons)

    def test_an_unexplained_word_gives_no_card(self) -> None:
        self.assertFalse(self.ask("Which depot has the best satisfaction?", "d").choices)

    def test_a_question_with_a_clear_figure_is_not_asked_back_as_vague(self) -> None:
        self.assertNotIn("no limit", self.ask("What is the biggest units?", "e").message)

    def test_late_says_that_two_dates_cannot_be_compared(self) -> None:
        out = self.ask("Late shipments?", "f")
        self.assertEqual(out.message_id, "PLAN-SAY-NO-DATE-COMPARE", out.message)
        self.assertFalse(out.choices)


if __name__ == "__main__":
    unittest.main()
