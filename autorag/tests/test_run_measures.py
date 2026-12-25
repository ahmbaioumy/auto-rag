"""run-measures: THE BUILD MAKES THE MEASURES ITSELF. Written without running (worker runs no tests); RUN REQUEST in the report.

RED FIRST (what fails on ae11382): without a pack the answer model has no measure (answer_model._bindings reads only
pack["standard_fields"]), so "What is the number of orders?" on a freshly built database is refused (MSG_UNKNOWN_WORD) and
`generated_measures` does not exist (ImportError for every test here).

Real SQLite file, real build (scan -> joins -> import -> publish), real rights, real G5 orchestrator, real engine, NO PACK. Every
expected number comes from handwritten SQL on the same file.
"""

from __future__ import annotations

import dataclasses
import re
import sqlite3
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any

from autorag.engine import answer_engine as ae
from autorag.engine import answer_factory as af
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_refresh as kref
from autorag.engine import metric_builder as mb
from autorag.engine import metric_guards as mg
from autorag.engine.audit import AuditStore
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.engine.rights import AuthAcl, AuthPolicySource
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_app5_review as t5

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = tr.tearDownModule  # noqa: N816

SRC = "measures_src"
_NO_PACK: dict[str, Any] = {}
_HIDDEN = "secret_cost"
_REGIONS = ("West", "East", "North", "South")
_STATUSES = ("open", "paid", "cancelled")


def _db(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE customers (id INTEGER PRIMARY KEY, region TEXT NOT NULL)")
        conn.executemany("INSERT INTO customers VALUES (?, ?)", [(i, _REGIONS[i % 4]) for i in range(1, 41)])
        conn.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id), "
                     "status TEXT NOT NULL, amount INTEGER NOT NULL, discount_rate REAL NOT NULL, order_date DATE NOT NULL, "
                     "ship_date DATE NOT NULL, secret_cost INTEGER NOT NULL)")
        conn.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         [(i, (i * 7) % 40 + 1, _STATUSES[i % 3], (i * 13) % 97 + 1, ((i * 3) % 20) / 100.0,
                           f"2026-{(i % 3) + 1:02d}-{(i % 27) + 1:02d}", f"2026-{(i % 3) + 2:02d}-{(i % 25) + 1:02d}", (i * 5) % 31 + 2)
                          for i in range(1, 201)])
        conn.execute("CREATE TABLE payments (id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id), "
                     "amount INTEGER NOT NULL)")
        conn.executemany("INSERT INTO payments VALUES (?, ?, ?)", [(i, (i * 3) % 40 + 1, (i * 11) % 53 + 1) for i in range(1, 121)])
        conn.execute("CREATE TABLE stock (day DATE NOT NULL, item TEXT NOT NULL, stock_level INTEGER NOT NULL, PRIMARY KEY (day, item))")
        conn.executemany("INSERT INTO stock VALUES (?, ?, ?)",
                         [(day, f"item{n:02d}", (n * 17 + k * 5) % 60 + 1) for k, day in enumerate(("2026-03-01", "2026-03-02"))
                          for n in range(1, 21)])
    return path


class _World(t5._World):  # noqa: SLF001 - the same real parts as the review end-to-end test, another database, no pack
    def __init__(self, case: unittest.TestCase) -> None:  # pylint: disable=super-init-not-called
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        case.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = _db(self.root / "shop.sqlite")
        self.svc = _service(self.db)
        self.cfg = self.svc.load()
        settings = dataclasses.replace(StoreSettings.from_config(self.svc), store_folder=str(self.root / "store"))
        self.store = KnowledgeStore(settings)
        self.audit = AuditStore(self.root / "audit.sqlite")
        self.source = kb.KnowledgeSource(SRC, self.connect)
        self.case = case
        self.hidden: tuple[str, ...] = (_HIDDEN,)

    def build(self) -> kb.BuildResult:
        return kb.build_knowledge(self.source, store=self.store, config_service=self.svc, config=self.cfg, audit_store=self.audit,
                                  pack=_NO_PACK)

    def model(self) -> Any:
        return gm.current_build(self.store, SRC, config_service=self.svc, pack=_NO_PACK, hidden_names=self.hidden)

    def engine(self, auth: Any) -> ae.AnswerEngine:
        generation = self.store.active_generation()
        hidden = (*kb.read_hidden_names(self.store, generation), *self.hidden)
        snapshot = kb.read_structure(self.store, generation, SRC)
        egress = EgressGuard.from_config(self.cfg, config_service=self.svc, audit_db_path=self.root / "egress.sqlite",
                                         last_block_path=self.root / "block.json")
        connector = ReadOnlySqlConnector.for_sqlite(self.db, allowed_tables=list(kb.allowed_tables(snapshot, hidden)),
                                                    config_service=self.svc, audit_store=self.audit, egress_guard=egress)
        self.case.addCleanup(connector.close)
        gate = af.make_gate(self.svc, AuthPolicySource(auth))
        entrypoint = kref.AnswerOrchestrator(self.store, AuthAcl(auth, gate), config_service=self.svc)
        return af.build_engine(config_service=self.svc, pack=_NO_PACK, source_id=SRC, store=self.store, connector=connector,
                               egress=egress, audit=self.audit, gate=gate, entrypoint=entrypoint, hidden_names=hidden)  # type: ignore[arg-type]

    def sql(self, query: str) -> Decimal:
        with sqlite3.connect(self.db) as conn:
            return Decimal(str(conn.execute(query).fetchone()[0]))


def _service(db: Path) -> Any:
    base = t5._service(db)  # noqa: SLF001
    data = base.load().to_dict()
    data["sources"]["sql_connections"] = [{"id": SRC, "dialect": "sqlite", "server": "local", "database": str(db)}]
    built = base._validate_and_build(data)  # noqa: SLF001 - the settings an admin would save

    class _Svc(type(base)):  # type: ignore[misc]
        def load(self, overrides: Any = None):  # type: ignore[override]
            return built

    return _Svc()


def _number(case: unittest.TestCase, answer: ae.Answer) -> Decimal:
    return t5._number(case, answer)  # noqa: SLF001


def _ready(case: unittest.TestCase) -> tuple[_World, Any]:
    world = _World(case)
    auth = tr._auth(case)  # noqa: SLF001 - ann (analyst, rights), bob (viewer, no rights)
    auth.grant_resource("analyst", [SRC])
    world.build()
    return world, auth


def _proposal(world: _World, subject: str) -> gm.Proposal:
    return next(p for p in gm.list_proposals(world.model()) if p.subject == subject)


class AnswersAtOnceWithoutAPack(unittest.TestCase):
    """G1/G2: count and min/max on a database without a pack, through the production path, with the definition in words."""

    def test_number_of_rows_with_definition_naming_the_status_column(self) -> None:
        world, auth = _ready(self)
        out = world.engine(auth).answer("What is the number of orders?", "ann")
        self.assertEqual(_number(self, out), world.sql("SELECT COUNT(*) FROM orders"))
        notes = " ".join(out.note_texts)
        self.assertIn("Number of rows in orders. All rows count, whatever their status.", notes)

    def test_smallest_and_largest_amount_answer_at_once(self) -> None:
        world, auth = _ready(self)
        engine = world.engine(auth)
        low = engine.answer("What is the smallest amount in orders?", "ann")
        high = engine.answer("What is the largest amount in orders?", "ann")
        self.assertEqual(_number(self, low), world.sql("SELECT MIN(amount) FROM orders"))
        self.assertEqual(_number(self, high), world.sql("SELECT MAX(amount) FROM orders"))

    def test_different_values_of_a_proven_key(self) -> None:
        world, auth = _ready(self)
        out = world.engine(auth).answer("What is the number of different customer_id in orders?", "ann")
        self.assertEqual(_number(self, out), world.sql("SELECT COUNT(DISTINCT customer_id) FROM orders"))


class SumWaitsForTheAdmin(unittest.TestCase):
    """G3/G7: a sum is refused with the true reason before the confirmation (only for a user who may see the column), right after."""

    def test_sum_refused_before_and_right_after_confirmation(self) -> None:
        world, auth = _ready(self)
        question = "What is the total amount in orders?"
        expected = world.sql("SELECT SUM(amount) FROM orders")
        before = world.engine(auth).answer(question, "ann")
        self.assertEqual(before.message_id, ae.MSG_UNCONFIRMED, before)  # waits for the administrator
        self.assertNotIn(str(expected), f"{before.text} {before.message}")
        stranger = world.engine(auth).answer(question, "bob")
        self.assertNotEqual(stranger.message_id, ae.MSG_UNCONFIRMED, stranger)  # no hint for a user without rights
        proposal = _proposal(world, "orders.amount")
        self.assertEqual((proposal.proposal, proposal.certainty), (gm.SUM, gm.CLEAR))
        gm.confirm_one(world.store, world.model(), "orders.amount", gm.SUM, by="admin", audit=world.audit, config_service=world.svc)
        self.assertEqual(_number(self, world.engine(auth).answer(question, "ann")), expected)

    def test_rate_is_never_summed(self) -> None:
        world, _auth = _ready(self)
        proposal = _proposal(world, "orders.discount_rate")
        self.assertNotIn(gm.SUM, proposal.allowed)
        self.assertEqual(proposal.certainty, gm.DOUBTFUL)
        with self.assertRaises(ValueError):
            gm.confirm_one(world.store, world.model(), "orders.discount_rate", gm.SUM, by="admin")
        self.assertFalse(any(s.formula.startswith("SUM(") and s.column == "discount_rate" for s in world.model().generated))

    def test_stock_over_two_days_is_not_summed(self) -> None:
        world, auth = _ready(self)
        proposal = _proposal(world, "stock.stock_level")
        self.assertEqual(proposal.proposal, gm.LAST)
        self.assertNotIn(gm.SUM, proposal.allowed)
        gm.confirm_one(world.store, world.model(), "stock.stock_level", gm.LAST, by="admin")
        out = world.engine(auth).answer("What is the last stock_level?", "ann")
        last_day = world.sql("SELECT SUM(stock_level) FROM stock WHERE day = (SELECT MAX(day) FROM stock)")
        both_days = world.sql("SELECT SUM(stock_level) FROM stock")
        if out.message_id is None:
            self.assertEqual(_number(self, out), last_day)
        self.assertNotIn(str(both_days), f"{out.text} {out.message}")

    def test_confirm_all_clear_leaves_doubtful_ones(self) -> None:
        world, _auth = _ready(self)
        done = gm.confirm_all_clear(world.store, world.model(), by="admin")
        self.assertIn("orders.amount", done)
        self.assertNotIn("orders.discount_rate", done)
        self.assertEqual(_proposal(world, "orders.discount_rate").decision, "")


class TimeColumn(unittest.TestCase):
    """G5: two date columns: a question WITH a period is refused until the admin chooses; without a period it says "all dates"."""

    def test_two_date_columns(self) -> None:
        world, auth = _ready(self)
        engine = world.engine(auth)
        plain = engine.answer("What is the number of orders?", "ann")
        self.assertEqual(_number(self, plain), world.sql("SELECT COUNT(*) FROM orders"))
        self.assertIn("All dates", " ".join(plain.note_texts))
        dated = engine.answer("What is the number of orders in February 2026?", "ann")
        self.assertIsNotNone(dated.message_id, dated)
        self.assertEqual(_proposal(world, "orders.amount").date_columns, ("order_date", "ship_date"))
        gm.confirm_one(world.store, world.model(), "orders.amount", gm.SUM, by="admin", time_column="order_date")
        after = world.engine(auth).answer("What is the number of orders in February 2026?", "ann")
        self.assertEqual(_number(self, after),
                         world.sql("SELECT COUNT(*) FROM orders WHERE order_date >= '2026-02-01' AND order_date < '2026-03-01'"))
        self.assertIn("Dates from order_date.", " ".join(after.note_texts))


class Names(unittest.TestCase):
    """G4: the same column name in two tables: names carry the table; the short name is never silently one figure."""

    def test_same_column_name_in_two_tables(self) -> None:
        world, auth = _ready(self)
        names = {s.name for s in world.model().generated}
        self.assertIn("smallest amount in orders", names)
        self.assertIn("smallest amount in payments", names)
        out = world.engine(auth).answer("What is the smallest amount?", "ann")
        self.assertIsNotNone(out.message_id, out)  # ask back or refusal, never one of the two numbers silently
        for table in ("orders", "payments"):
            self.assertNotIn(str(world.sql(f"SELECT MIN(amount) FROM {table}")), out.text)

    def test_pack_term_wins(self) -> None:
        pack_spec = mb.MetricSpec("ORDERS", "", "COUNT(x)", None, ("number of orders",), name="number of orders")
        made = gm.GeneratedSpec("gf_orders_rows", "number of orders", "COUNT(gm_orders_rows)", ("how many orders",), "d", gm.READY,
                                "orders", "id")
        specs, _waiting = af.generated_metrics([made], [pack_spec], SRC)
        self.assertEqual(specs, ())


class HiddenAndRights(unittest.TestCase):
    def test_hidden_column_gives_no_measure_and_no_hint(self) -> None:
        world, auth = _ready(self)
        model = world.model()
        self.assertFalse(any(_HIDDEN in m.column or _HIDDEN in m.id for m in model.model.measures))
        self.assertFalse(any(_HIDDEN in f"{s.name} {s.definition} {s.metric_id} {' '.join(s.aliases)}" for s in model.generated))
        self.assertFalse(any(p.column == _HIDDEN for p in model.proposals))
        out = world.engine(auth).answer(f"What is the total {_HIDDEN}?", "ann")
        self.assertNotEqual(out.message_id, ae.MSG_UNCONFIRMED, out)
        self.assertIsNotNone(out.message_id, out)


class Decisions(unittest.TestCase):
    """G7: one stored record per column, survives a rebuild; take back makes it wait again; a changed kind is asked again."""

    def test_rebuild_keeps_decisions(self) -> None:
        world, auth = _ready(self)
        gm.confirm_one(world.store, world.model(), "orders.amount", gm.SUM, by="admin", name="order amount", words=("sales",))
        world.build()
        proposal = _proposal(world, "orders.amount")
        self.assertEqual((proposal.decision, proposal.decided_by, proposal.name), (gm.SUM, "admin", "order amount"))
        out = world.engine(auth).answer("What is the total order amount?", "ann")
        self.assertEqual(_number(self, out), world.sql("SELECT SUM(amount) FROM orders"))

    def test_take_back_waits_again(self) -> None:
        world, auth = _ready(self)
        gm.confirm_one(world.store, world.model(), "orders.amount", gm.SUM, by="admin")
        gm.take_back(world.store, "orders.amount", by="admin")
        self.assertEqual(_proposal(world, "orders.amount").decision, "")
        out = world.engine(auth).answer("What is the total amount in orders?", "ann")
        self.assertEqual(out.message_id, ae.MSG_UNCONFIRMED, out)

    def test_changed_kind_is_asked_again(self) -> None:
        record = gm.decision("orders.amount", gm.SUM, by="admin", column_type="varchar")
        world, _auth = _ready(self)
        kb.save_confirmations(world.store, [dataclasses.replace(record, table="orders", column="amount")])
        proposal = _proposal(world, "orders.amount")
        self.assertEqual((proposal.kind, proposal.decision), (gm.P_KIND_CHANGED, ""))
        self.assertFalse(any(s.state == gm.READY and s.formula.startswith("SUM(") and s.column == "amount" and s.table == "orders"
                             for s in world.model().generated))


class TotalOverALink(unittest.TestCase):
    def test_total_per_parent_attribute_not_multiplied(self) -> None:
        world, auth = _ready(self)
        gm.confirm_one(world.store, world.model(), "orders.amount", gm.SUM, by="admin")
        out = world.engine(auth).answer("What is the total amount in orders per region?", "ann")
        self.assertIsNone(out.message_id, out)
        with sqlite3.connect(world.db) as conn:
            rows = dict(conn.execute("SELECT c.region, SUM(o.amount) FROM orders o JOIN customers c ON c.id = o.customer_id "
                                     "GROUP BY c.region").fetchall())
        for region, total in rows.items():
            found = re.search(rf"{region}\D*?(\d[\d,]*)", out.text)
            self.assertIsNotNone(found, out.text)
            self.assertEqual(Decimal(found.group(1).replace(",", "")), Decimal(total))


class Types(unittest.TestCase):
    """G8: timestamp, datetimeoffset and SQLite's usual date names are dates (answer_model.time_types)."""

    def test_date_type_names(self) -> None:
        from autorag.engine.config import ConfigService

        settings = gm.Settings.read(ConfigService())
        for declared in ("DATE", "DATETIME", "TIMESTAMP", "datetimeoffset(7)", "datetime2(3)"):
            self.assertIn(gm.base_type(declared), settings.time_types, declared)
            self.assertIn(gm.base_type(declared), mg._OTHER_TYPES, declared)  # noqa: SLF001 - MIN/MAX type check accepts it


if __name__ == "__main__":
    unittest.main()
