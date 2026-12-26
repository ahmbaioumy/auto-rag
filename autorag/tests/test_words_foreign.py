"""A word the app does not use never stands behind a number, on databases the app was never made for.

Chinook, Northwind and Sakila (public sample databases, pinned by SHA-256), no domain pack, figures confirmed as an
administrator would. Every question is asked directly; every button it offers is clicked. The test looks at the FINAL number:
it must be the one the hand written SQL gives, or there must be none. The databases are fetched on GitHub only (never on a PC).
"""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

from autorag.engine import answer_factory as af
from autorag.engine import app_sources as src
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_refresh as kref
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.rights import AuthAcl, AuthPolicySource
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.tests import test_app6_integrated as t6

_DBS = {
    "northwind": ("https://raw.githubusercontent.com/jpwhite3/northwind-SQLite3/4f56e7f5906dfd23b25244c5bfe8fb5da6402efd/"
                  "dist/northwind.db", "2f4f5c68dfcd33ba27373eae48c7a4869800c68095ee0f9f0da494f83382a877"),
    "chinook": ("https://github.com/lerocha/chinook-database/releases/download/v1.4.5/Chinook_Sqlite.sqlite",
                "bdf635be69850bd3be09c9a2dbeef7ddfb80036bd3ef3381383cd03b61e4a61a"),
    "sakila": ("https://raw.githubusercontent.com/bradleygrant/sakila-sqlite3/9394b42d13888c3d3d3d56cd7e9c84fadafb71c7/"
               "sakila_master.db", "88c91a4a1a6b61f9d3f35904c0a173c887b25e73f20c3c2fdb073818c06f4268"),
}
_NOT_A_BUTTON = ("No, something else", "None of these")
# (word, question, own SQL of the right number or None when the data has no such thing)
_CASES = {
    "northwind": (
        ("late", "How many orders were shipped late?", "SELECT COUNT(*) FROM Orders WHERE ShippedDate > RequiredDate"),
        ("late", "How are we doing on late orders?", None),
        ("unpaid", "How many unpaid orders are there?", None),
        ("cancelled", "How many cancelled orders are there?", None),
        ("excluding", "How many orders are there excluding Germany?",
         "SELECT COUNT(*) FROM Orders WHERE ShipCountry <> 'Germany'"),
        ("only", "What is number of orders for online only?", None),
        ("first-time", "How many first-time customers are there?", None),
        ("approved", "How many approved orders are there?", None),
    ),
    "chinook": (
        ("late", "How many invoices were paid late?", None),
        ("unpaid", "How many unpaid invoices are there?", None),
        ("cancelled", "How many cancelled invoices are there?", None),
        ("excluding", "How many invoices are there excluding USA?",
         "SELECT COUNT(*) FROM Invoice WHERE BillingCountry <> 'USA'"),
        ("only", "What is number of invoice for gift cards only?", None),
        ("first-time", "How many first-time customers are there?", None),
        ("approved", "How many approved invoices are there?", None),
    ),
    "sakila": (
        ("late", "How many rentals were returned late?",
         "SELECT COUNT(*) FROM rental r JOIN inventory i ON i.inventory_id = r.inventory_id JOIN film f ON f.film_id = i.film_id "
         "WHERE julianday(r.return_date) - julianday(r.rental_date) > f.rental_duration"),
        ("unpaid", "How many unpaid rentals are there?", None),
        ("cancelled", "How many cancelled rentals are there?", None),
        ("excluding", "How many rentals are there excluding weekends?", None),
        ("only", "What is number of rental for online only?", None),
        ("first-time", "How many first-time customers are there?", None),
        ("approved", "How many approved rentals are there?", None),
    ),
}
# (question, own SQL): at least one must be answered with the right number, so a silent app can not pass
_CONTROLS = {
    "northwind": (("How many customers are there?", "SELECT COUNT(*) FROM Customers"),
                  ("What is number of orders?", "SELECT COUNT(*) FROM Orders")),
    "chinook": (("How many customers are there?", "SELECT COUNT(*) FROM Customer"),
                ("What is number of customer?", "SELECT COUNT(*) FROM Customer")),
    "sakila": (("How many customers are there?", "SELECT COUNT(*) FROM customer"),
               ("What is number of customer?", "SELECT COUNT(*) FROM customer")),
}


def _fetch(name: str) -> Path:
    address, wanted = _DBS[name]
    target = Path(tempfile.gettempdir()) / f"autorag-words-{name}.sqlite"
    for attempt in range(8):
        if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() == wanted:
            return target
        try:
            with urllib.request.urlopen(address, timeout=120) as reply:  # noqa: S310 - fixed https address, hash checked
                target.write_bytes(reply.read())
        except OSError:
            if attempt == 7:
                raise
            time.sleep(20)
    raise AssertionError(f"{name}: the downloaded file is not the pinned one")


def _numbers(text: str) -> list[float]:
    return [float(n.replace(",", "")) for n in re.findall(r"-?\d[\d,]*(?:\.\d+)?", text)]


@unittest.skipUnless(os.environ.get("GITHUB_ACTIONS"), "the public databases are fetched on GitHub only")
class WordsOnForeignDatabases(unittest.TestCase):
    def _engine(self, name: str):
        app = t6._App(self)  # noqa: SLF001
        app.db.write_bytes(_fetch(name).read_bytes())
        app.pack = {}
        app.build()
        app.confirm_review()
        entry = src.configured_entry(app.cfg, app.svc)
        build = gm.current_build(app.store, src.source_id_of(entry), config_service=app.svc)
        gm.confirm_all_clear(app.store, build, by="ann", audit=app.audit, config_service=app.svc)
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
        engine = af.build_engine(config_service=app.svc, pack=app.pack, source_id=t6.SRC, store=app.store, connector=connector,
                                 egress=egress, audit=app.audit, gate=gate, entrypoint=entrypoint, hidden_names=hidden)
        return engine, app.db

    def _run(self, name: str) -> None:
        engine, database = self._engine(name)
        if name == "chinook":  # the whole data named: the number comes back
            out = engine.answer("How many customers are in the database?", "ann", conversation_id="store")
            self.assertIsNone(out.message_id, out.message)
            self.assertIn(59.0, _numbers(out.text), out.text)

        def own(sql: str | None) -> float | None:
            if sql is None:
                return None
            conn = sqlite3.connect(database)
            try:
                return float(conn.execute(sql).fetchone()[0])
            finally:
                conn.close()

        answered = []
        for index, (question, sql) in enumerate(_CONTROLS[name]):
            out = engine.answer(question, "ann", conversation_id=f"k{index}")
            print(f"WORDS|{name}|control|{question}|{out.message_id}|{out.text!r}|{out.message}", flush=True)
            answered.append(out.message_id is None and own(sql) in _numbers(out.text))
        self.assertTrue(any(answered), f"{name}: no control question is answered, so this test would prove nothing")
        wrong, turn = [], 0

        def check(word: str, question: str, how: str, out, right: float | None) -> None:
            number = out.text if out.message_id is None else None
            print(f"WORDS|{name}|{word}|{question}|{how}|{out.message_id}|number={number!r}|right={right}|{out.message}",
                  flush=True)
            if number is not None and re.search(r"\d", number) and (right is None or _numbers(number)[-1:] != [right]):
                wrong.append(f"{how} {question!r} -> {number!r} (right: {right})")

        for word, question, sql in _CASES[name]:
            right = own(sql)
            turn += 1
            first = engine.answer(question, "ann", conversation_id=f"c{turn}")
            check(word, question, "direct", first, right)
            for value in [c.value for c in first.choices if c.value not in _NOT_A_BUTTON]:
                turn += 1
                engine.answer(question, "ann", conversation_id=f"c{turn}")
                check(word, question, f"yes {value!r}", engine.answer(value, "ann", conversation_id=f"c{turn}"), right)
        self.assertEqual(wrong, [], "\n".join(wrong))

    def test_northwind(self) -> None:
        self._run("northwind")

    def test_chinook(self) -> None:
        self._run("chinook")

    def test_sakila(self) -> None:
        self._run("sakila")


if __name__ == "__main__":
    unittest.main()
