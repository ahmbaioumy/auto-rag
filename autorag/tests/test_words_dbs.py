"""A question with a word the app does not know never gets a number: neither directly nor behind "Do you mean ...?" + Yes.

Real build and real engine over this version's two invented databases (shop and depot) with their packs. Every case is printed
as one WORDS line. None of these words names anything in the data, so there is no right number: any number shown is wrong.
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

from autorag import app_main
from autorag.engine import answer_factory as af
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_refresh as kref
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.rights import AuthAcl, AuthPolicySource
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.tests import test_app6_integrated as t6

_ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(_ROOT / "scripts" / "demo"), str(_ROOT / "scripts" / "web")]

import data  # noqa: E402
import real_start as rs  # noqa: E402

_SHOP = {
    "late": ("What is total sales for late orders in March 2025?", "How many units sold were late?"),
    "unpaid": ("What is total sales for unpaid orders in March 2025?", "How are we doing on unpaid orders in March 2025?"),
    "cancelled": ("What is units sold for cancelled orders in March 2025?", "What is total sales cancelled?"),
    "excluding": ("What is total sales excluding returns in March 2025?", "How did we do excluding returns in March 2025?"),
    "only": ("What is total sales for online only in March 2025?", "How are we doing online only?"),
    "first-time": ("What is total sales for first-time buyers in March 2025?", "How many first-time units sold?"),
}
_DEPOT = {
    "late": ("What is total units for late shipments in March 2025?", "How many total units were late?"),
    "unpaid": ("What is total charge for unpaid shipments in March 2025?", "How are we doing on unpaid shipments in March 2025?"),
    "cancelled": ("What is total units for cancelled shipments in March 2025?", "What is total charge cancelled?"),
    "excluding": ("What is total units excluding returns in March 2025?", "How did we do excluding returns in March 2025?"),
    "only": ("What is total charge for express only in March 2025?", "How are we doing express only?"),
    "first-time": ("What is total units for first-time clients in March 2025?", "How many first-time total units?"),
}
_CONTROL = {"shop": "What is total sales in March 2025?", "depot": "What is total units in March 2025?"}
_NOT_A_BUTTON = ("No, something else", "None of these")


class WordsOnOurDatabases(unittest.TestCase):
    def _engine(self, name: str, maker, database: str):
        app = t6._App(self)  # noqa: SLF001
        app.db.unlink()
        maker.make_database(app.db)
        folder = app.root / "packs"
        maker.make_pack(folder / maker.PACK_ID)
        app.svc.save({"knowledge": {"domain_packs_folder": str(folder), "active_domain_pack": maker.PACK_ID}})
        app.cfg = app.svc.load()
        app.pack = app_main.load_pack(app.cfg)[0]
        app.build()
        app.confirm_review()
        generation = app.store.active_generation()
        hidden = kb.read_hidden_names(app.store, generation)
        snapshot = kb.read_structure(app.store, generation, t6.SRC)
        egress = EgressGuard.from_config(app.cfg, config_service=app.svc, audit_db_path=app.root / "audit.sqlite",
                                         last_block_path=app.root / "egress_block.json")
        connector = ReadOnlySqlConnector.for_sqlite(app.db, allowed_tables=list(kb.allowed_tables(snapshot, hidden)),
                                                    config_service=app.svc, audit_store=app.audit, egress_guard=egress)
        self.addCleanup(connector.close)
        gate = af.make_gate(app.svc, AuthPolicySource(app.auth))
        entrypoint = kref.AnswerOrchestrator(app.store, AuthAcl(app.auth, gate), config_service=app.svc)
        return af.build_engine(config_service=app.svc, pack=app.pack, source_id=t6.SRC, store=app.store, connector=connector,
                               egress=egress, audit=app.audit, gate=gate, entrypoint=entrypoint, hidden_names=hidden)

    def _ask(self, engine, question: str, conversation: str):
        try:
            return engine.answer(question, "ann", conversation_id=conversation)
        except TypeError:  # a version without the question back has no conversations
            return engine.answer(question, "ann")

    def _run(self, name: str, engine, cases) -> None:
        control = self._ask(engine, _CONTROL[name], "control")
        print(f"WORDS|{name}|control|{_CONTROL[name]}|{control.message_id}|{control.text!r}", flush=True)
        self.assertIsNone(control.message_id, f"control question not answered: {control.message}")
        wrong, turn = [], 0
        for word, questions in cases.items():
            for question in questions:
                turn += 1
                out = self._ask(engine, question, f"c{turn}")
                buttons = [c.value for c in getattr(out, "choices", ()) if c.value not in _NOT_A_BUTTON]
                shown = out.text if out.message_id is None else None
                print(f"WORDS|{name}|{word}|{question}|direct|{out.message_id}|number={shown!r}|{out.message}|offers={buttons}",
                      flush=True)
                if shown is not None and re.search(r"\d", shown):
                    wrong.append(f"direct {question!r} -> {shown!r}")
                for index, value in enumerate(buttons):
                    turn += 1
                    self._ask(engine, question, f"c{turn}")
                    after = self._ask(engine, value, f"c{turn}")
                    number = after.text if after.message_id is None else None
                    print(f"WORDS|{name}|{word}|{question}|yes{index}|{value}|number={number!r}|{after.message}", flush=True)
                    if number is not None and re.search(r"\d", number):
                        wrong.append(f"yes {question!r} -> {value!r} -> {number!r}")
        self.assertEqual(wrong, [], "\n".join(wrong))

    def test_shop(self) -> None:
        self._run("shop", self._engine("shop", data, "shop"), _SHOP)

    def test_depot(self) -> None:
        self._run("depot", self._engine("depot", rs, "depot"), _DEPOT)


if __name__ == "__main__":
    unittest.main()
