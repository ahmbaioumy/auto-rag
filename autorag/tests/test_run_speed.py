"""run-speed: the word-search values are prepared once per generation and searched at question time; no right gets weaker.

RED on 797dfc1: there is no `value_store` module (ImportError for every test here), every question reads every text column, and
"average amount per order" does not exist.

Real SQLite file, real build, real rights, real engine, no pack. Numbers come from handwritten SQL on the same file.
"""

from __future__ import annotations

import dataclasses
import sqlite3
import statistics
import threading
import time
import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import patch

from autorag import app_main
from autorag.engine import answer_factory as af
from autorag.engine import auth_store
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_refresh as kref
from autorag.engine import policy_gate as pg
from autorag.engine import value_store as vs
from autorag.engine.config import get_message
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.rights import AuthAcl, AuthPolicySource
from autorag.engine.sql_connector import ReadOnlySqlConnector
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as rm

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = tr.tearDownModule  # noqa: N816

SRC = rm.SRC
_REGIONS = ("West", "East", "North", "South")
_EMAIL = "pat.example@example.org"
_KEPT_OUT = "Zebraword"


def _db(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE customers (id INTEGER PRIMARY KEY, region TEXT NOT NULL, email TEXT NOT NULL, "
                     "secret_note TEXT NOT NULL, city TEXT NOT NULL)")
        conn.executemany("INSERT INTO customers VALUES (?, ?, ?, ?, ?)",
                         [(i, _REGIONS[i % 4], _EMAIL.replace("pat", f"pat{i}"), f"{_KEPT_OUT}{i % 3}", "Sacramento")
                          for i in range(1, 41)])
        conn.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id), "
                     "amount INTEGER NOT NULL, discount_rate REAL NOT NULL, avg_price REAL NOT NULL)")
        conn.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?)",
                         [(i, (i * 7) % 40 + 1, (i * 13) % 97 + 1, (i % 20) / 100.0, (i % 9) + 1.5) for i in range(1, 201)])
    return path


class _World(rm._World):  # noqa: SLF001 - the same real parts, another database
    def __init__(self, case: unittest.TestCase) -> None:
        with patch.object(rm, "_db", _db):
            super().__init__(case)
        self.hidden = ("secret_note",)
        self.row_rules: tuple[pg.RowRule, ...] = ()
        self.seen: list[str] = []

    def engine(self, auth: Any, extra_hidden: tuple[str, ...] = ()) -> Any:
        generation = self.store.active_generation()
        hidden = (*kb.read_hidden_names(self.store, generation), *self.hidden, *extra_hidden)
        snapshot = kb.read_structure(self.store, generation, SRC)
        egress = EgressGuard.from_config(self.cfg, config_service=self.svc, audit_db_path=self.root / "egress.sqlite",
                                         last_block_path=self.root / "block.json")
        connector = ReadOnlySqlConnector.for_sqlite(self.db, allowed_tables=list(kb.allowed_tables(snapshot, hidden)),
                                                    config_service=self.svc, audit_store=self.audit, egress_guard=egress)
        self.case.addCleanup(connector.close)
        real = connector.execute_query

        def seen(sql: str, *args: Any, **kwargs: Any) -> Any:
            self.seen.append(sql)
            return real(sql, *args, **kwargs)

        connector.execute_query = seen  # type: ignore[method-assign]
        gate = af.make_gate(self.svc, AuthPolicySource(auth, row_rules=self.row_rules))
        entrypoint = kref.AnswerOrchestrator(self.store, AuthAcl(auth, gate), config_service=self.svc)
        return af.build_engine(config_service=self.svc, pack={}, source_id=SRC, store=self.store, connector=connector,
                               egress=egress, audit=self.audit, gate=gate, entrypoint=entrypoint, hidden_names=hidden)

    def members(self, engine: Any, user: str) -> set[str]:
        catalogue = engine._catalogue_for(self.store.active_generation())  # noqa: SLF001
        self.seen.clear()
        return {value for _, value in catalogue.member_reader(user)}

    def full_reads(self) -> list[str]:
        """The queries that read a whole column (the read this repair removes)."""
        return [sql for sql in self.seen if "DISTINCT" in sql.upper() and "IN (:" not in sql.upper()]

    def stored(self) -> bytes:
        held = (self.store.gen_dir(self.store.active_generation()) / vs.VALUES_FILE).read_bytes()
        return (Path(self.store.root) / vs.FOLDER / f"{vs.decode(held)['ref']}.json").read_bytes()

    def every_value_file(self) -> bytes:
        """Every file that holds stored values, whatever generation it belongs to (nothing old may be left behind)."""
        return b"".join(path.read_bytes() for path in sorted((Path(self.store.root) / vs.FOLDER).iterdir()))


def _ready(case: unittest.TestCase) -> tuple[_World, Any]:
    world = _World(case)
    auth = tr._auth(case)  # noqa: SLF001 - ann (analyst), bob (viewer)
    auth.grant_resource("analyst", [SRC])
    world.build()
    return world, auth


class PreparedStore(unittest.TestCase):
    def test_reader_over_limit_looks_up_the_exact_typed_value(self) -> None:
        world, auth = _ready(self)
        engine = world.engine(auth)
        catalogue = engine._catalogue_for(world.store.active_generation())  # noqa: SLF001
        found = af.list_members(engine._connector, catalogue.model, gate=engine._gate, principal_id="ann", source_id=SRC,
                                max_members=1, question="Sacramento", service=world.svc)  # noqa: SLF001
        self.assertIn(("city", "Sacramento"), found)

    def test_values_are_prepared_and_no_column_is_read_at_a_question(self) -> None:
        world, auth = _ready(self)
        engine = world.engine(auth)
        self.assertLessEqual(set(_REGIONS), world.members(engine, "ann"))
        self.assertEqual(world.full_reads(), [])

    def test_value_lookup_includes_stored_columns_outside_the_answer_layer(self) -> None:
        world, auth = _ready(self)
        engine = world.engine(auth)
        catalogue = engine._catalogue_for(world.store.active_generation())  # noqa: SLF001
        stored = {vs.column_key("customers", "city"): {"values": ["Sacramento"]}}
        model = dataclasses.replace(catalogue.model, dimensions=tuple(d for d in catalogue.model.dimensions if d.column != "city"))
        found = af.list_members(engine._connector, model, gate=engine._gate, principal_id="ann", source_id=SRC,
                                stored=stored, value_columns=(("customers", "city"),), question="Sacramento",
                                service=world.svc)  # noqa: SLF001
        self.assertIn(("customers.city", "Sacramento"), found)

    def test_value_lookup_checks_unlisted_columns_live_when_the_store_is_unavailable(self) -> None:
        world, auth = _ready(self)
        engine = world.engine(auth)
        catalogue = engine._catalogue_for(world.store.active_generation())  # noqa: SLF001
        model = dataclasses.replace(catalogue.model, dimensions=tuple(d for d in catalogue.model.dimensions if d.column != "city"))
        found = af.list_members(engine._connector, model, gate=engine._gate, principal_id="ann", source_id=SRC,
                                stored=None, value_columns=(("customers", "city"),), question="Sacramento",
                                service=world.svc)  # noqa: SLF001
        self.assertIn(("customers.city", "Sacramento"), found)

    def test_value_lookup_outside_the_layer_still_checks_column_rights(self) -> None:
        world, auth = _ready(self)
        auth.grant_resource("analyst", [f"{SRC}/customers/city"], deny_rule=True)
        engine = world.engine(auth)
        catalogue = engine._catalogue_for(world.store.active_generation())  # noqa: SLF001
        stored = {vs.column_key("customers", "city"): {"values": ["Sacramento"]}}
        model = dataclasses.replace(catalogue.model, dimensions=tuple(d for d in catalogue.model.dimensions if d.column != "city"))
        found = af.list_members(engine._connector, model, gate=engine._gate, principal_id="ann", source_id=SRC,
                                stored=stored, value_columns=(("customers", "city"),), question="Sacramento",
                                service=world.svc)  # noqa: SLF001
        self.assertNotIn(("customers.city", "Sacramento"), found)

    def test_hidden_and_personal_columns_are_never_stored(self) -> None:
        world, _auth = _ready(self)
        raw = world.stored()
        self.assertIn(b"West", raw)
        self.assertNotIn(_KEPT_OUT.encode(), raw)
        self.assertNotIn(b"example.org", raw)

    def test_two_users_with_different_rights(self) -> None:
        world, auth = _ready(self)
        auth.grant_resource("viewer", [SRC])
        auth.grant_resource("viewer", [f"{SRC}/customers/region"], deny_rule=True)
        engine = world.engine(auth)
        self.assertIn("West", world.members(engine, "ann"))
        self.assertNotIn("West", world.members(engine, "bob"))
        self.assertIn("West", world.members(engine, "ann"))

    def test_a_right_taken_away_after_the_build(self) -> None:
        world, auth = _ready(self)
        engine = world.engine(auth)
        self.assertIn("West", world.members(engine, "ann"))
        auth.grant_resource("analyst", [f"{SRC}/customers"], deny_rule=True)
        self.assertNotIn("West", world.members(engine, "ann"))

    def test_a_table_with_a_row_rule_is_read_live_with_the_rule(self) -> None:
        world, auth = _ready(self)
        world.row_rules = (pg.RowRule("analyst", f"{SRC}/customers", pg.Effect.ALLOW,
                                      (pg.Condition("region", ("West",)),)),)
        found = world.members(world.engine(auth), "ann")
        self.assertIn("West", found)
        self.assertFalse(found & {"East", "North", "South"}, found)
        self.assertTrue(any("customers" in sql for sql in world.full_reads()), world.seen)

    def test_a_name_hidden_after_the_build(self) -> None:
        world, auth = _ready(self)
        found = world.members(world.engine(auth, extra_hidden=("North",)), "ann")
        self.assertIn("West", found)
        self.assertNotIn("North", found)

    def test_a_changed_privacy_policy_makes_the_store_unusable(self) -> None:
        world, _auth = _ready(self)
        stored = vs.decode(world.stored())[SRC]
        self.assertIsNotNone(vs.usable_columns(stored, service=world.svc, hidden_names=world.hidden))
        self.assertIsNone(vs.usable_columns(stored, service=world.svc, hidden_names=(*world.hidden, "another_name")))
        self.assertIsNone(vs.usable_columns({**stored, "policy": "older"}, service=world.svc, hidden_names=world.hidden))

    def test_a_failed_preparation_leaves_the_old_generation_active(self) -> None:
        world, _auth = _ready(self)
        before = world.store.active_generation()
        with patch.object(af, "prepare_values", side_effect=RuntimeError("no")), self.assertRaises(kb.BuildFailed):
            world.build()
        self.assertEqual(world.store.active_generation(), before)


class Freshness(unittest.TestCase):
    def _total(self, world: _World, auth: Any, region: str) -> None:
        out = world.engine(auth).answer(f"What is the total amount in orders for {region}?", "ann")
        expected = world.sql("SELECT SUM(o.amount) FROM orders o JOIN customers c ON c.id = o.customer_id "
                             f"WHERE c.region = '{region}'")
        self.assertEqual(rm._number(self, out), expected)  # noqa: SLF001

    def _confirmed(self) -> tuple[_World, Any]:
        world, auth = _ready(self)
        gm.confirm_one(world.store, world.model(), "orders.amount", gm.SUM, by="admin", audit=world.audit, config_service=world.svc)
        return world, auth

    def test_a_member_added_after_the_build_is_found(self) -> None:
        world, auth = self._confirmed()
        with sqlite3.connect(world.db) as conn:
            conn.execute("UPDATE customers SET region = 'Midwest' WHERE id <= 5")
        self.assertNotIn(b"Midwest", world.stored())
        self._total(world, auth, "Midwest")

    def test_a_column_over_the_limit_is_looked_up_live(self) -> None:
        real = vs.setting
        with patch.object(vs, "setting", lambda service, key: 1 if key == "max_values_per_column" else real(service, key)):
            world, auth = self._confirmed()
        self.assertNotIn(b"West", world.stored())
        self._total(world, auth, "West")


class AverageOfAConfirmedAmount(unittest.TestCase):
    def test_a_confirmed_amount_answers_its_average_per_row(self) -> None:
        world, auth = _ready(self)
        gm.confirm_one(world.store, world.model(), "orders.amount", gm.SUM, by="admin", audit=world.audit, config_service=world.svc)
        out = world.engine(auth).answer("What is the average amount?", "ann")
        self.assertIsNone(out.message_id, out)
        self.assertIn("average amount per order", out.text)
        self.assertAlmostEqual(rm._number(self, out), Decimal(str(world.sql("SELECT AVG(amount) FROM orders"))),  # noqa: SLF001
                               delta=Decimal("0.01"))

    def test_no_average_for_rates_or_stored_averages(self) -> None:
        world, _auth = _ready(self)
        for subject in ("orders.discount_rate", "orders.avg_price"):
            self.assertFalse(any(" per " in s.name for s in world.model().generated if s.column == subject.split(".")[1]))
        with self.assertRaises(ValueError):
            gm.confirm_one(world.store, world.model(), "orders.avg_price", gm.SUM, by="admin")



# ---- audit 102 -----------------------------------------------------------------------------------------------------------------

_INVENTED = "Qvortal"
_REPEATS = 20


class NoHintFromANameTheUserMayNotKnow(unittest.TestCase):
    """A name the user may not know is answered exactly as an invented one: same words, same queries, same time."""

    def _ask(self, world: _World, engine: Any, user: str, name: str) -> tuple[Any, str, tuple[str, ...], float]:
        world.seen.clear()
        began = time.perf_counter()
        out = engine.answer(f"What is the total amount in orders for {name}?", user)
        took = time.perf_counter() - began
        said = " ".join(str(x) for x in (out.message_id, out.message, out.text, out.suggestions if hasattr(out, "suggestions") else ""))
        return out, said.replace(name, "<name>"), tuple(world.seen), took

    def _same(self, world: _World, engine: Any, user: str, secret: str) -> None:
        self._ask(world, engine, user, _INVENTED)  # the first question builds the catalogue
        times: dict[str, list[float]] = {secret: [], _INVENTED: []}
        seen: dict[str, tuple[str, int]] = {}
        for _ in range(_REPEATS):
            for name in (secret, _INVENTED):
                out, said, queries, took = self._ask(world, engine, user, name)
                self.assertFalse(out.text and out.message_id is None, f"{name} got a number: {out.text}")
                times[name].append(took)
                seen[name] = (said, len(queries))
        self.assertEqual(seen[secret], seen[_INVENTED])
        hidden, invented = statistics.median(times[secret]), statistics.median(times[_INVENTED])
        print(f"medians {user} {secret!r}: {hidden:.3f} s, invented: {invented:.3f} s")
        self.assertLess(abs(hidden - invented), 0.25 * max(hidden, invented) + 0.05)

    def _world(self) -> tuple[_World, Any]:
        world, auth = _ready(self)
        gm.confirm_one(world.store, world.model(), "orders.amount", gm.SUM, by="admin", audit=world.audit, config_service=world.svc)
        return world, auth

    def test_a_value_of_a_denied_column(self) -> None:
        world, auth = self._world()
        auth.grant_resource("viewer", [SRC])
        auth.grant_resource("viewer", [f"{SRC}/customers/region"], deny_rule=True)
        self._same(world, world.engine(auth), "bob", "West")

    def test_a_value_outside_the_row_rule(self) -> None:
        world, auth = self._world()
        world.row_rules = (pg.RowRule("analyst", f"{SRC}/customers", pg.Effect.ALLOW,
                                      (pg.Condition("region", ("West",)),)),)
        self._same(world, world.engine(auth), "ann", "South")

    def test_a_hidden_name_that_is_also_a_value(self) -> None:
        world, auth = self._world()
        with sqlite3.connect(world.db) as conn:  # added after the Build, so only the live look-up can meet it
            conn.execute("UPDATE customers SET region = 'Quillfeather' WHERE id <= 3")
        self._same(world, world.engine(auth, extra_hidden=("Quillfeather",)), "ann", "Quillfeather")


class AHiddenNameIsAnsweredLikeAnInventedOne(unittest.TestCase):
    """The review's finding: the person's own word comes back as typed, hidden name or not. Nothing is normalised but the word."""

    def test_same_text_same_queries(self) -> None:
        world, auth = _ready(self)
        gm.confirm_one(world.store, world.model(), "orders.amount", gm.SUM, by="admin", audit=world.audit, config_service=world.svc)
        engine = world.engine(auth, extra_hidden=("Quillfeather",))
        for hidden, invented in (("secret_note", "public_memo"), ("Quillfeather", "Marblestone"), ("note", "memo")):
            seen = []
            for name in (hidden, invented):
                world.seen.clear()
                out = engine.answer(f"What is the total amount in orders for {name}?", "ann", conversation_id=name)
                seen.append((out.message_id, out.message.replace(name, "<name>"), out.text, len(world.seen),
                             tuple(c.label.replace(name, "<name>") for c in out.choices)))
                self.assertNotIn("(hidden field)", out.message)
            self.assertEqual(seen[0], seen[1], hidden)


class TheHistoryShowsWhatWasTyped(unittest.TestCase):
    def test_only_a_name_hidden_after_the_question_is_cleaned(self) -> None:
        names: list[str] = ["secret_note"]

        class Entry:
            def current_hidden_names(self) -> tuple[str, ...]:
                return tuple(names)

        answers = app_main.Answers(None, "UI-SOURCE-NOT-CONNECTED", entrypoint=Entry())
        answers.ask("ann", "c", "total for secret_note in West")
        self.assertEqual(answers.shown_question("ann", "total for secret_note in West"), "total for secret_note in West")
        names.append("West")  # hidden after it was asked
        self.assertEqual(answers.shown_question("ann", "total for secret_note in West"), get_message("MSG-KRP-HIDDEN-FIELD"))


class NewSpellingsAreCounted(unittest.TestCase):
    """The review's finding: a value the store knows is completed with every spelling the source holds now."""

    def _confirmed(self) -> tuple[_World, Any]:
        world, auth = _ready(self)
        gm.confirm_one(world.store, world.model(), "orders.amount", gm.SUM, by="admin", audit=world.audit, config_service=world.svc)
        return world, auth

    def _respell(self, world: _World) -> None:
        with sqlite3.connect(world.db) as conn:
            for ident, spelled in ((4, "WEST"), (8, "west "), (12, "West\t")):
                conn.execute("UPDATE customers SET region = ? WHERE id = ?", (spelled, ident))

    def _expected(self, world: _World) -> Decimal:
        with sqlite3.connect(world.db) as conn:
            rows = conn.execute("SELECT c.region, o.amount FROM orders o JOIN customers c ON c.id = o.customer_id").fetchall()
        return Decimal(sum(amount for region, amount in rows if region.strip().casefold() == "west"))

    def _west(self, world: _World, auth: Any) -> None:
        for typed in ("West", "west"):
            out = world.engine(auth).answer(f"What is the total amount in orders for region {typed}?", "ann")
            self.assertEqual(rm._number(self, out), self._expected(world), typed)  # noqa: SLF001

    def test_after_the_build(self) -> None:
        world, auth = self._confirmed()
        self._respell(world)
        self._west(world, auth)

    def test_after_an_update(self) -> None:
        world, auth = self._confirmed()
        self._respell(world)
        world.build()
        with sqlite3.connect(world.db) as conn:
            conn.execute("UPDATE customers SET region = 'wEST' WHERE id = 16")
        self._west(world, auth)

    def test_with_a_row_rule(self) -> None:
        # a rule on the orders: the region column is still served from the store (a rule on its own table is read live)
        world, auth = self._confirmed()
        self._respell(world)
        world.row_rules = (pg.RowRule("analyst", f"{SRC}/orders", pg.Effect.ALLOW,
                                      (pg.Condition("customer_id", tuple(range(1, 21))),)),)
        out = world.engine(auth).answer("What is the total amount in orders for region West?", "ann")
        with sqlite3.connect(world.db) as conn:
            rows = conn.execute("SELECT c.region, o.amount FROM orders o JOIN customers c ON c.id = o.customer_id "
                                "WHERE o.customer_id <= 20").fetchall()
        self.assertEqual(rm._number(self, out),  # noqa: SLF001
                         Decimal(sum(amount for region, amount in rows if region.strip().casefold() == "west")))

    def test_a_breakdown_has_one_group_for_all_spellings(self) -> None:
        world, auth = self._confirmed()
        self._respell(world)
        out = world.engine(auth).answer("What is the total amount in orders per region?", "ann")
        self.assertIsNone(out.message_id, out)
        self.assertIn(f"West: {int(self._expected(world))}", out.text)


class AColumnThatMayNotBeStoredLeavesEveryFile(unittest.TestCase):
    def _world(self) -> tuple[_World, Any]:
        world, auth = _ready(self)
        auth.deny_listener = lambda resources: vs.purge_quietly(world.store, [vs.resource_path(r) for r in resources])
        world.build()  # two generations, each with its values
        self.assertIn(b"West", world.every_value_file())
        return world, auth

    def _gone(self, world: _World) -> None:
        self.assertNotIn(b"West", world.every_value_file())
        self.assertFalse(vs.waiting(world.store))

    def test_a_new_deny(self) -> None:
        world, auth = self._world()
        auth.grant_resource("viewer", [SRC])
        question = "What is the number of orders for region West?"
        self.assertIsNone(world.engine(auth).answer(question, "bob").message_id)  # before the denial: a number
        auth.grant_resource("viewer", [f"{SRC}/customers/region"], deny_rule=True)
        self._gone(world)
        # a purged list has no stored values (the files above); whoever is still allowed gets the value read at the question
        self.assertIsNone(world.engine(auth).answer(question, "ann").message_id)
        self.assertIsNotNone(world.engine(auth).answer(question, "bob").message_id)  # denied: no number at once, by question
        self.assertNotIn("West", world.members(world.engine(auth), "bob"))  # nor by list, though the question named it
        world.store.rollback()
        self._gone(world)

    def test_keep_hidden(self) -> None:
        world, _auth = self._world()
        record = gm.decision("customers.region", gm.HIDDEN, by="admin", table="customers", column="region", column_type="TEXT")
        kb.save_confirmations(world.store, [record])
        self._gone(world)
        world.build()
        self._gone(world)

    def test_recognised_as_personal_at_an_update(self) -> None:
        world, _auth = self._world()
        with sqlite3.connect(world.db) as conn:
            conn.execute("UPDATE customers SET region = 'p' || id || '@example.org'")
        world.build()
        self._gone(world)

    def test_a_removal_that_fails_stops_the_store_and_is_told(self) -> None:
        world, auth = self._world()
        with patch.object(vs, "encode", side_effect=OSError("disk")):
            auth.grant_resource("viewer", [f"{SRC}/customers/region"], deny_rule=True)
        self.assertTrue(vs.waiting(world.store))
        engine = world.engine(auth)
        self.assertIn("West", world.members(engine, "ann"))
        self.assertTrue(world.full_reads(), "the stored values were used while a removal waits")
        vs.purge(world.store)
        self._gone(world)

    def test_an_update_and_a_confirmation_at_the_same_time(self) -> None:
        world, _auth = self._world()
        record = gm.decision("customers.region", gm.HIDDEN, by="admin", table="customers", column="region", column_type="TEXT")
        preparing, go_on = threading.Event(), threading.Event()
        real = af.prepare_values

        def slow(*args: Any, **kwargs: Any) -> Any:
            preparing.set()
            go_on.wait(30)
            return real(*args, **kwargs)

        failed: list[BaseException] = []

        def confirm() -> None:
            try:
                kb.save_confirmations(world.store, [record])
            except Exception as exc:  # noqa: BLE001 - refused because the data changed meanwhile is a right answer
                failed.append(exc)

        with patch.object(af, "prepare_values", slow):
            update = threading.Thread(target=world.build)
            update.start()
            self.assertTrue(preparing.wait(60))
            confirmation = threading.Thread(target=confirm)
            confirmation.start()
            go_on.set()
            update.join(120)
            confirmation.join(120)
        self.assertFalse(update.is_alive() or confirmation.is_alive())
        if failed:  # said "read again and repeat": repeated
            kb.save_confirmations(world.store, [record])
        self._gone(world)
        self.assertTrue(vs.load(world.store, (world.store.gen_dir(world.store.active_generation()) / vs.VALUES_FILE).read_bytes()))


class TheIndexFileItself(unittest.TestCase):
    def test_hidden_denied_and_personal_values_are_not_in_the_file(self) -> None:
        world = _World(self)
        auth = tr._auth(self)  # noqa: SLF001
        auth.grant_resource("analyst", [SRC])
        auth.grant_resource("viewer", [SRC])
        auth.grant_resource("viewer", [f"{SRC}/customers/region"], deny_rule=True)
        with sqlite3.connect(world.db) as conn:
            conn.execute("ALTER TABLE customers ADD COLUMN segment TEXT NOT NULL DEFAULT 'Retail'")
            conn.execute("UPDATE customers SET segment = 'secret_note' WHERE id = 1")  # a hidden name as a value
        world.source = dataclasses.replace(world.source, denied=lambda: auth_store.denied_resources(Path(auth.db_path)))
        world.build()
        raw = world.stored()
        self.assertIn(b"Retail", raw)
        for value in (_KEPT_OUT, "example.org", "West", "secret_note"):
            values = [v for doc in vs.decode(raw).values() for c in doc["columns"].values() for v in c.get("values", ())]
            self.assertFalse([v for v in values if value in v], value)
        self.assertNotIn(b"West", raw)
        found = world.members(world.engine(auth), "ann")  # a user who may read it still finds it, live
        self.assertIn("Retail", found)


class TheLastUpdateIsNamed(unittest.TestCase):
    def _world(self) -> tuple[_World, Any]:
        world, auth = _ready(self)
        gm.confirm_one(world.store, world.model(), "orders.amount", gm.SUM, by="admin", audit=world.audit, config_service=world.svc)
        return world, auth

    def _says_when(self, out: Any) -> None:
        self.assertEqual(out.message_id, "MSG-SEM-09", out)
        self.assertRegex(out.message, r"Last update: \d{1,2} [A-Z][a-z]{2} \d{4}, \d\d:\d\d")
        self.assertFalse(out.text and out.message_id is None)

    def test_an_unknown_name_gets_the_time_of_the_last_update_and_no_similar_match(self) -> None:
        world, auth = self._world()
        self._says_when(world.engine(auth).answer(f"What is the total amount in orders for {_INVENTED}?", "ann"))

    def test_a_name_one_slip_from_a_stored_one_is_offered_in_full_and_no_number(self) -> None:
        world, auth = self._world()  # PM ruling join11c: near spellings only when no exact value exists, always for a click
        out = world.engine(auth).answer("What is the total amount in orders for Wesst?", "ann")
        self.assertEqual(out.message_id, "PLAN-SAY-WHICH", out)
        self.assertFalse(out.text, out)
        self.assertIn("West?", out.choices[0].label)

    def test_past_the_look_up_limit_the_name_is_not_known(self) -> None:
        world, auth = self._world()
        with sqlite3.connect(world.db) as conn:
            conn.execute("UPDATE customers SET region = 'Midwest' WHERE id <= 5")
        real = vs.setting
        with patch.object(vs, "setting", lambda service, key: 0 if key == "lookup_max_phrases" else real(service, key)):
            self._says_when(world.engine(auth).answer("What is the total amount in orders for Midwest?", "ann"))


if __name__ == "__main__":
    unittest.main()
