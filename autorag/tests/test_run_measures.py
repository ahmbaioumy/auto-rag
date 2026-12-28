"""run-measures: THE BUILD MAKES THE MEASURES ITSELF. Written without running (worker runs no tests); RUN REQUEST in the report.

RED FIRST (what fails on ae11382): without a pack the answer model has no measure (answer_model._bindings reads only
pack["standard_fields"]), so "What is the number of orders?" on a freshly built database is refused (MSG_UNKNOWN_WORD) and
`generated_measures` does not exist (ImportError for every test here).

Real SQLite file, real build (scan -> joins -> import -> publish), real rights, real G5 orchestrator, real engine, NO PACK. Every
expected number comes from handwritten SQL on the same file.
"""

from __future__ import annotations

import contextlib
import dataclasses
import datetime as _dt
import re
import sqlite3
import tempfile
import unittest
from unittest import mock
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import patch

from autorag.engine import plan_way
from autorag.engine import answer_engine as ae
from autorag.engine import answer_factory as af
from autorag.engine import answer_model as am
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
    """G1/G2: counts on a database without a pack, through the production path, with the definition in words."""

    def test_number_of_rows_with_definition_naming_the_status_column(self) -> None:
        world, auth = _ready(self)
        out = world.engine(auth).answer("What is the number of orders?", "ann")
        self.assertEqual(_number(self, out), world.sql("SELECT COUNT(*) FROM orders"))
        notes = " ".join(out.note_texts)
        self.assertIn("Number of rows in orders. All rows count, whatever their status.", notes)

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
    """G5 as ruled for run-catalog ("the only one, or the clear one, else a question to the admin"): of order_date and ship_date
    the table orders is dated by order_date, and the answer says so; the admin still chooses on the page."""

    def test_two_date_columns(self) -> None:
        world, auth = _ready(self)
        engine = world.engine(auth)
        plain = engine.answer("What is the number of orders?", "ann")
        self.assertEqual(_number(self, plain), world.sql("SELECT COUNT(*) FROM orders"))
        dated = engine.answer("What is the number of orders in February 2026?", "ann")
        february = "SELECT COUNT(*) FROM orders WHERE order_date >= '2026-02-01' AND order_date < '2026-03-01'"
        self.assertEqual(_number(self, dated), world.sql(february))
        self.assertIn("Dates from order_date.", " ".join(dated.note_texts))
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


    def test_total_for_a_member_over_a_link(self) -> None:
        world, auth = _ready(self)
        gm.confirm_one(world.store, world.model(), "orders.amount", gm.SUM, by="admin")
        out = world.engine(auth).answer("What is the total amount in orders for West?", "ann")
        self.assertEqual(_number(self, out), world.sql(
            "SELECT SUM(o.amount) FROM orders o JOIN customers c ON c.id = o.customer_id WHERE c.region = 'West'"))


class TotalOverAFoundLink(unittest.TestCase):
    """core1 point 2 and count31: a figure the Build made goes over a link the database does not declare only when the data
    proves the link, or after the admin's Yes."""

    def test_a_link_the_data_proves_is_used_at_once_and_right(self) -> None:
        world = _World(self)
        with contextlib.closing(sqlite3.connect(world.db)) as conn:
            conn.executescript("ALTER TABLE orders RENAME TO declared; CREATE TABLE orders AS SELECT * FROM declared; "
                               "DROP TABLE declared; CREATE UNIQUE INDEX orders_key ON orders (id);"
                               # key numbers no other column holds: the only case still used without a Yes (links38)
                               "UPDATE customers SET id = id * 997; UPDATE orders SET customer_id = customer_id * 997;")
        auth = tr._auth(self)  # noqa: SLF001
        auth.grant_resource("analyst", [SRC])
        world.build()
        gm.confirm_one(world.store, world.model(), "orders.amount", gm.SUM, by="admin")
        question = "What is the total amount in orders for West?"
        out = world.engine(auth).answer(question, "ann")
        self.assertEqual([s.proven for s in world.model().link_states if (s.child, s.child_column) == ("orders", "customer_id")], [True])
        self.assertEqual(_number(self, out), world.sql(
            "SELECT SUM(o.amount) FROM orders o JOIN customers c ON c.id = o.customer_id WHERE c.region = 'West'"))


class AnotherTargetOfADecidedColumn(unittest.TestCase):
    def test_a_confirmed_column_is_no_longer_a_question_for_the_same_table(self) -> None:
        def link(column: str, parent_column: str, accepted: bool, found: bool = False) -> mg.Link:
            return mg.Link("lines", column, "tracks", parent_column, accepted=accepted, found=found)

        sibling, other = link("track_id", "album_id", False), link("other_id", "album_id", False)
        for found, expected in ((False, [other]), (True, [sibling, other])):
            live = [link("track_id", "track_id", True, found)]
            self.assertEqual(am._still_open([sibling, other, link("track_id", "track_id", False)], live), expected)  # noqa: SLF001


class AKeyDeclaredTwice(unittest.TestCase):
    def test_primary_key_and_unique_on_the_same_column_do_not_stop_the_build(self) -> None:
        world = _World(self)
        with contextlib.closing(sqlite3.connect(world.db)) as conn:
            conn.executescript("CREATE TABLE halls (hall_id INTEGER NOT NULL PRIMARY KEY, seats INTEGER, UNIQUE (hall_id));"
                               "INSERT INTO halls VALUES (1, 10), (2, 20);")
        world.build()
        self.assertIsNotNone(world.model())


class Types(unittest.TestCase):
    """G8: timestamp, datetimeoffset and SQLite's usual date names are dates (answer_model.time_types)."""

    def test_date_type_names(self) -> None:
        from autorag.engine.config import ConfigService

        settings = gm.Settings.read(ConfigService())
        for declared in ("DATE", "DATETIME", "TIMESTAMP", "datetimeoffset(7)", "datetime2(3)"):
            self.assertIn(gm.base_type(declared), settings.time_types, declared)
            self.assertIn(gm.base_type(declared), mg._OTHER_TYPES, declared)  # noqa: SLF001 - MIN/MAX type check accepts it



# ---------------------------------------------------------------- PM ruling and audit 95 (red first)

_STYLES = {
    "camel": ("CREATE TABLE OrderItem (OrderItemID INTEGER PRIMARY KEY, SalesAmount INTEGER NOT NULL, OrderStatus TEXT NOT NULL)",
              "OrderItem"),
    "snake": ("CREATE TABLE order_items (order_item_id INTEGER PRIMARY KEY, sales_amount INTEGER NOT NULL, order_status TEXT NOT NULL)",
              "order_items"),
    "prefixed": ("CREATE TABLE dim_order_item (order_item_id INTEGER PRIMARY KEY, sales_amount INTEGER NOT NULL, order_status TEXT NOT NULL)",
                 "dim_order_item"),
}
_COST_COLUMNS = ("unit_cost", "standard_cost", "cost_per_unit", "max_value", "credit_limit_amount", "target_hours", "cumulative_total",
                 "sales_ytd", "SalesYTD", "salary_amount")


class _Shaped(_World):
    """Another database, same parts: `script` = list of (create statement, table name, rows)."""

    def __init__(self, case: unittest.TestCase, tables: list[tuple[str, str, list[tuple[Any, ...]]]]) -> None:
        def make(path: Path) -> Path:
            with sqlite3.connect(path) as conn:
                for create, name, rows in tables:
                    conn.execute(create)
                    conn.executemany(f"INSERT INTO {name} VALUES ({','.join('?' * len(rows[0]))})", rows)
            return path

        real, globals()["_db"] = _db, make
        try:
            super().__init__(case)
        finally:
            globals()["_db"] = real
        self.hidden = ()


def _shaped(case: unittest.TestCase, tables: list[tuple[str, str, list[tuple[Any, ...]]]]) -> tuple[_World, Any]:
    world = _Shaped(case, tables)
    auth = tr._auth(case)  # noqa: SLF001
    auth.grant_resource("analyst", [SRC])
    world.build()
    return world, auth


def _cost_tables() -> list[tuple[str, str, list[tuple[Any, ...]]]]:
    names = ", ".join(f"{c} INTEGER NOT NULL" for c in _COST_COLUMNS)
    rows = [(i, *[(i * (n + 3)) % 89 + 1 for n in range(len(_COST_COLUMNS))], (i * 7) % 61 + 1) for i in range(1, 101)]
    fx = [(i, ("EUR", "USD", "GBP")[i % 3], (i * 13) % 97 + 1) for i in range(1, 101)]
    return [(f"CREATE TABLE items (id INTEGER PRIMARY KEY, {names}, amount INTEGER NOT NULL)", "items", rows),
            ("CREATE TABLE invoices (id INTEGER PRIMARY KEY, currency TEXT NOT NULL, amount INTEGER NOT NULL)", "invoices", fx)]


class OneClickNeverSumsUnitCosts(unittest.TestCase):
    """A1."""

    def test_unit_limit_target_and_running_words_are_doubtful(self) -> None:
        world, _auth = _shaped(self, _cost_tables())
        proposals = {p.column: p for p in gm.list_proposals(world.model()) if p.table == "items"}
        for column in _COST_COLUMNS:
            with self.subTest(column=column):
                want = (gm.CLEAR, gm.HIDDEN) if column == "salary_amount" else (gm.DOUBTFUL, "")  # pay is protected, not asked
                self.assertEqual((proposals[column].certainty, proposals[column].proposal), want)
        self.assertEqual(proposals["amount"].certainty, gm.CLEAR)
        self.assertEqual({s for s in gm.confirm_all_clear(world.store, world.model(), by="admin") if s.startswith("items.")},
                         {"items.amount", "items.id"})  # the key too: "use" as a group or filter, never summed

    def test_money_next_to_a_currency_column_is_doubtful_and_says_why(self) -> None:
        world, _auth = _shaped(self, _cost_tables())
        found = _proposal(world, "invoices.amount")
        self.assertEqual((found.certainty, found.proposal), (gm.DOUBTFUL, ""))
        self.assertIn("currency", found.reason)


class RowVersionIsNoDate(unittest.TestCase):
    """A2: "timestamp" is a row version on SQL Server, a date only for SQLite."""

    def _model(self, dialect: str) -> Any:
        from autorag.engine import answer_model as am
        from autorag.engine import discovery
        from autorag.engine.config import ConfigService

        def column(name: str, kind: str, ordinal: int) -> discovery.ColumnInfo:
            return discovery.ColumnInfo(name=name, type_name=kind, nullable=False, ordinal=ordinal, checked=True, distinct_count=50)

        schema = "dbo" if dialect == "tsql" else "main"
        table = discovery.TableInfo(schema_name=schema, name="t", primary_key=("id",),
                                    columns=[column("id", "int", 1), column("row_stamp", "timestamp", 2)])
        snapshot = discovery.Snapshot(dialect=dialect, tables=[table])
        return am.build_answer_model([], snapshot, am.classes_from_column_info(snapshot), {}, config_service=ConfigService())

    def test_sql_server_timestamp_is_no_date_and_no_measure(self) -> None:
        build = self._model("tsql")
        self.assertIsNone(build.model.tables[0].time_column)
        self.assertEqual([p.column for p in build.proposals if p.column == "row_stamp"], [])
        self.assertEqual([s.column for s in build.generated if s.column == "row_stamp"], [])

    def test_sqlite_timestamp_stays_a_date(self) -> None:
        self.assertEqual(self._model("sqlite").model.tables[0].time_column, "row_stamp")


class OpenLinkProvesNothing(unittest.TestCase):
    """A3."""

    def test_an_open_link_takes_no_sum_away(self) -> None:
        from autorag.engine import discovery
        from autorag.engine.config import ConfigService

        def column(name: str, ordinal: int) -> discovery.ColumnInfo:
            return discovery.ColumnInfo(name=name, type_name="int", nullable=False, ordinal=ordinal, checked=True, distinct_count=50)

        info = discovery.TableInfo(schema_name="main", name="t", columns=[column("amount", 1)])
        parent = discovery.TableInfo(schema_name="main", name="p", columns=[column("amount", 1)])
        names = {"main.t": ("t", info), "main.p": ("p", parent)}
        usable = {("t", "amount"): info.columns[0], ("p", "amount"): parent.columns[0]}
        made = gm.generate(names, usable, {}, [mg.Link("t", "amount", "p", "amount", accepted=False)], [], set(), {},
                           config_service=ConfigService())
        self.assertIn("t.amount", [p.subject for p in made.proposals])
        self.assertEqual([s for s in made.specs if "different" in s.name], [])


class AtOnceOnlyCounts(unittest.TestCase):
    """PM ruling: smallest and largest wait for the confirmation of the column, like sum and average."""

    def test_smallest_and_largest_wait_then_answer(self) -> None:
        world, auth = _ready(self)
        question = "What is the largest amount in orders?"
        before = world.engine(auth).answer(question, "ann")
        self.assertEqual(before.message_id, ae.MSG_UNCONFIRMED, before)
        gm.confirm_one(world.store, world.model(), "orders.amount", gm.SUM, by="admin")
        self.assertEqual(_number(self, world.engine(auth).answer(question, "ann")), world.sql("SELECT MAX(amount) FROM orders"))
        low = world.engine(auth).answer("What is the smallest amount in orders?", "ann")
        self.assertEqual(_number(self, low), world.sql("SELECT MIN(amount) FROM orders"))
        self.assertIn("whatever their status", " ".join(low.note_texts))  # A4

    def test_a_date_column_is_clear_and_waits_for_the_click(self) -> None:
        world, auth = _ready(self)
        question = "What is the latest order_date in orders?"
        found = _proposal(world, "orders.order_date")
        self.assertEqual((found.proposal, found.certainty), (gm.USE, gm.CLEAR))
        self.assertNotEqual(world.engine(auth).answer("What is the maximum order_date in orders?", "ann").message_id, None, question)
        gm.confirm_all_clear(world.store, world.model(), by="admin")
        out = world.engine(auth).answer("What is the maximum order_date in orders?", "ann")
        self.assertIsNone(out.message_id, out)
        with sqlite3.connect(world.db) as conn:
            self.assertIn(conn.execute("SELECT MAX(order_date) FROM orders").fetchone()[0][:4], out.text)

    def test_confirmed_average_answers_with_the_status_sentence(self) -> None:
        world, auth = _ready(self)
        gm.confirm_one(world.store, world.model(), "orders.amount", gm.AVG, by="admin")
        out = world.engine(auth).answer("What is the average amount in orders?", "ann")
        self.assertIsNone(out.message_id, out)
        self.assertAlmostEqual(float(_number(self, out)), float(world.sql("SELECT AVG(amount) FROM orders")), places=1)
        self.assertIn("whatever their status", " ".join(out.note_texts))  # A4


class SpokenNames(unittest.TestCase):
    """A5, A6, A7."""

    def _db(self, style: str) -> tuple[_World, Any, str]:
        create, name = _STYLES[style]
        world, auth = _shaped(self, [(create, name, [(i, (i * 7) % 61 + 1, _STATUSES[i % 3]) for i in range(1, 61)])])
        gm.confirm_all_clear(world.store, world.model(), by="admin")
        return world, auth, name

    def _ask(self, style: str) -> None:
        world, auth, table = self._db(style)
        engine = world.engine(auth)
        column = "SalesAmount" if style == "camel" else "sales_amount"
        total = world.sql(f"SELECT SUM({column}) FROM {table}")
        for question in ("What is the total sales amount?", f"What is the total {column}?"):
            self.assertEqual(_number(self, engine.answer(question, "ann")), total, question)
        for question in ("How many order items?", "How many order item?", f"How many {table}?"):
            self.assertEqual(_number(self, engine.answer(question, "ann")), Decimal(60), question)

    def test_a_capital_in_the_table_name_shares_no_word(self) -> None:
        world, auth = _shaped(self, [("CREATE TABLE Invoice (InvoiceId INTEGER PRIMARY KEY, Total INTEGER NOT NULL)", "Invoice",
                                      [(i, (i * 7) % 61 + 1) for i in range(1, 61)])])
        gm.confirm_one(world.store, world.model(), "Invoice.Total", gm.SUM, by="admin")
        engine = world.engine(auth)
        for question, sql in (("What is the largest total in invoice?", "SELECT MAX(Total) FROM Invoice"),
                              ("What is the total in Invoice?", "SELECT SUM(Total) FROM Invoice")):
            self.assertEqual(_number(self, engine.answer(question, "ann")), world.sql(sql), question)

    def test_camel_case_singular_table(self) -> None:
        self._ask("camel")

    def test_snake_case_plural_table(self) -> None:
        self._ask("snake")

    def test_table_prefix(self) -> None:
        self._ask("prefixed")

    def test_two_tables_with_the_same_spoken_name_are_asked(self) -> None:
        rows = [(i, (i * 7) % 61 + 1) for i in range(1, 61)]
        world, auth = _shaped(self, [("CREATE TABLE ticket (id INTEGER PRIMARY KEY, amount INTEGER NOT NULL)", "ticket", rows[:40]),
                                     ("CREATE TABLE tickets (id INTEGER PRIMARY KEY, amount INTEGER NOT NULL)", "tickets", rows)])
        out = world.engine(auth).answer("How many tickets?", "ann")
        if out.message_id is None:  # the exact table name may answer; then it is that table
            self.assertEqual(_number(self, out), Decimal(60))
        out = world.engine(auth).answer("What is the total amount?", "ann")
        self.assertIsNotNone(out.message_id, out)


class GeneratedFiguresComeAfterTheCompanysOwn(unittest.TestCase):
    """B2 and B3."""

    def test_rank(self) -> None:
        made = [gm.GeneratedSpec("gf_a_rows", "number of a", "COUNT(gm_a_rows)", (), "d", gm.READY, "a", "id", gm.RANK_COUNT),
                gm.GeneratedSpec("gf_a_x_max", "largest x", "MAX(gm_a_x)", (), "d", gm.READY, "a", "x", gm.RANK_EXTREME),
                gm.GeneratedSpec("gf_a_x_sum", "total x", "SUM(gm_a_x)", (), "d", gm.READY, "a", "x", gm.RANK_OWN)]
        specs, _waiting = af.generated_metrics(made, [], SRC)
        self.assertEqual({s.metric_id: s.rank for s in specs}, {"gf_a_rows": 1, "gf_a_x_max": 2, "gf_a_x_sum": 0})

    def test_the_list_offers_the_confirmed_figure_first(self) -> None:
        world, auth = _ready(self)
        gm.confirm_one(world.store, world.model(), "payments.amount", gm.SUM, by="admin")
        with mock.patch.object(plan_way.PlanWay, "applies", return_value=False):  # the list of figures itself is tested
            out = world.engine(auth).answer("What is the zorbe?", "ann")
        listed = out.message.split("questions about:", 1)[1]
        self.assertTrue(listed.strip().startswith("total amount"), out.message)
        self.assertNotIn("largest", listed.split(",")[0])


class PlainNames(unittest.TestCase):
    """Found by the first proof on a public database: "total total", and a region column called State read as a status."""

    def test_a_column_called_total_and_an_address_state(self) -> None:
        rows = [(i, ("A", "B")[i % 2], f"city{i % 7}", (i * 7) % 61 + 1, (i * 5) % 31 + 1) for i in range(1, 61)]
        world, auth = _shaped(self, [("CREATE TABLE invoice (id INTEGER PRIMARY KEY, state TEXT NOT NULL, city TEXT NOT NULL, "
                                      "total INTEGER NOT NULL, box_weight INTEGER NOT NULL)", "invoice", rows)])
        gm.confirm_one(world.store, world.model(), "invoice.total", gm.SUM, by="admin")
        engine = world.engine(auth)
        expected = world.sql("SELECT SUM(total) FROM invoice")
        for question in ("What is the total in invoice?", "What is the total total in invoice?"):
            out = engine.answer(question, "ann")
            self.assertEqual(_number(self, out), expected, question)
            self.assertNotIn("whatever their", " ".join(out.note_texts))
        names = {s.name for s in world.model().generated}
        self.assertNotIn("total total", names)
        self.assertNotIn("total", names)  # the bare word would swallow "total <another column>"
        waiting = engine.answer("What is the total box weight in invoice?", "ann")
        self.assertEqual(waiting.message_id, "CAT-REFUSE-PROTECTED", waiting)  # "weight" may be a person's: hidden, not asked


class ForbiddenTablesStayUnnamed(unittest.TestCase):
    """B1: a generated figure of a table the user may not see is in no text."""

    def _check(self, granted: tuple[str, ...], forbidden: tuple[str, ...], extra: str) -> None:
        world, auth = _ready(self)
        other = tr._auth(self)  # noqa: SLF001
        other.grant_resource("analyst", [f"{SRC}/{t}" for t in granted])
        gm.confirm_all_clear(world.store, world.model(), by="admin")
        gm.confirm_one(world.store, world.model(), "stock.stock_level", gm.LAST, by="admin")
        engine = world.engine(other)
        seen = []
        for question in ("What can you tell me?", "What is the zorbe?", "What is the number of rows in stock?", extra,
                         "What is the earliest day?", "What is the total?", "How many?", "How is business going?"):
            out = engine.answer(question, "ann", conversation_id="b1")
            shown = " ".join([out.message or "", out.text or "", *(c.label + " " + c.value for c in out.choices),
                              *out.note_texts])
            shown = shown.replace(question, "")
            seen.append(shown)
            for word in forbidden:
                if (question, word) != ("What is the number of rows in stock?", "stock"):  # the person's own word: compared below
                    self.assertNotIn(word.casefold(), shown.casefold(), (question, shown))
        self.assertTrue(any("orders" in s for s in seen), seen)  # the check saw real lists
        own = engine.answer("What is the number of rows in stock?", "ann", conversation_id="compare-stock")
        invented = engine.answer("What is the number of rows in zebrafish?", "ann", conversation_id="compare-zebrafish")
        own_text = " ".join([own.message or "", own.text or "", *own.note_texts])
        invented_text = " ".join([invented.message or "", invented.text or "", *invented.note_texts])
        self.assertEqual((own.kind, own.message_id, own_text.replace("stock", "zebrafish")),
                         (invented.kind, invented.message_id, invented_text))
        self.assertNotIn("stock_level", own_text.casefold())

    def test_no_name_of_a_forbidden_table(self) -> None:
        self._check(("customers", "orders", "payments"), ("stock", "stock_level"), "What is the last stock_level?")


class DemoUsersSeeOnlyTheirOwnNames(unittest.TestCase):
    """B1 on the demo database of the real start, without a pack: the user of the demo (everything but staff_pay), and a user
    who may see nothing of staff_hours either."""

    def _check(self, hidden_tables: tuple[str, ...], words: tuple[str, ...]) -> None:
        from scripts.demo import data

        def make(path: Path) -> Path:
            with patch.object(data, "LAST", data.FIRST + _dt.timedelta(days=75)):  # ten weeks are enough here
                data.make_database(path)
            return path

        real, globals()["_db"] = _db, make
        try:
            world = _World(self)
        finally:
            globals()["_db"] = real
        world.hidden = ()
        auth = tr._auth(self)  # noqa: SLF001
        auth.grant_resource("analyst", [f"{SRC}/{t}" for t in data.TABLES if t not in hidden_tables])
        world.build()
        gm.confirm_all_clear(world.store, world.model(), by="admin")
        engine = world.engine(auth)
        answered = 0
        for question in ("What is number of rows in staff_pay?", "What is earliest pay_date?", "What is total staff pay?",
                         "What can you tell me?", "What is the zorbe?", "How is business going?", "What is total hours worked?"):
            out = engine.answer(question, "ann", conversation_id="demo")
            shown = " ".join([out.message or "", out.text or "", *(f"{c.label} {c.value}" for c in out.choices), *out.note_texts])
            answered += out.message_id is None or bool(out.choices) or "questions about:" in shown
            for word in words:
                self.assertNotIn(word, shown.replace(question, "").casefold(), (question, shown))
        self.assertTrue(answered, "the check saw no list at all")

    def test_demo_user(self) -> None:
        self._check(("staff_pay",), ("staff_pay", "pay_id", "pay_date", "pay_amount", "pay amount", "pay date", "staff pay"))

    def test_user_without_staff_hours(self) -> None:
        self._check(("staff_pay", "staff_hours"), ("staff_pay", "pay_id", "pay_date", "pay_amount", "staff_hours", "staff hours",
                                                   "hours_worked", "hours worked", "work_date", "work date"))


if __name__ == "__main__":
    unittest.main()
