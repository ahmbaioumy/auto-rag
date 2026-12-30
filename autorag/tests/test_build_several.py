"""An ordinary database of unlike tables (shipments, returns, staff cost, stock, two master lists): the app's own Build,
the admin's answers through the journal, Publish, one total per list through the engine of the chat. The model is scripted
and knows nothing but the column names it is shown."""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
import unittest
from contextlib import closing
from dataclasses import replace
from types import SimpleNamespace

import pytest

from autorag import app_main
from autorag.engine import answer_factory as af
from autorag.engine import build_layer, build_run, layer_publish
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_build as kb
from autorag.engine.audit import AuditStore
from autorag.engine.build_review_service import BuildReviewService
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.engine.model_adapter import CancelToken
from autorag.engine.rights import AuthPolicySource
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_build_publish as month
from autorag.tests import topic_world
from scripts.coredata.step2_scripted import assertion, lines_of
from scripts.web.real_start import make_database

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816

LISTS = ("shipment", "return_note", "staff_cost", "stock_level")


class Plain:
    """Says what a column name says: a meaning, a unit for an amount, a line is one entry."""

    def complete(self, schema, evidence):
        listing = schema["properties"]["items"]
        variants = ([v["anyOf"][0]["properties"] for v in listing["prefixItems"]] if schema["title"] == "ColumnReply"
                    else [v["properties"] for v in listing["items"]["anyOf"]])
        lines = lines_of(evidence)
        items = [self.column(p, lines) if schema["title"] == "ColumnReply" else self.table(p, lines) for p in variants]
        return {"version": "1.0", "slice": schema["properties"]["slice"]["enum"][0], "items": items, "remaining": []}

    def table(self, p, lines):
        item, subject, field = (p[k]["enum"][0] for k in ("item", "subject", "field"))
        if subject != "T1":
            ref, name = lines[subject]
            value = {"meaning": name.replace("_", " "), "unit": "count" if name.endswith(("units", "amount")) else "none"}
            return {"item": item, "subject": subject, "field": field,
                    "assertion": assertion(value.get(field, name.replace("_", " ")), ref)}
        handle, (ref, _name) = next(iter(lines.items()))
        value = {"grain": "one entry", "row_kind": "event", "identity": [handle], "period": None}[field]
        return {"item": item, "subject": subject, "field": field, "assertion": assertion(value, ref)}

    def column(self, p, lines):
        item, source = p["item"]["enum"][0], p["source"]["enum"][0]
        ref, name = lines[source]
        return {"item": item, "relation": "different", "source": source, "target": None,
                "meaning": assertion(name.replace("_", " "), ref), "transform": assertion(None, ref), "reason": "another thing"}


class Adapter:
    model = Plain()

    def answering_adapter(self):
        return self

    def count_tokens(self, text):
        return None

    def complete_json(self, user_prompt, required_keys, *, system_prompt, schema, cancel, **_rest):
        return {"parsed": self.model.complete(schema, user_prompt)}


def choose(question, names: set[str], tables: set[str]) -> str:
    """The truth about the invented data."""
    ids = [c.id for c in question.choices]
    if question.kind == "membership" and "out" in ids:
        return "out"
    if question.kind == "grain" and tables & {"stock_level", "tank_level"}:
        return "snapshot"  # one line per thing and day
    if question.kind == "grain":
        return "event" if "event" in ids else next(c.id for c in question.choices if c.label.endswith("_date"))
    if question.kind == "identity":
        return "yes" if names in ({"shipment_id"}, {"return_id"}, {"cost_id"}) else "no"
    for wanted in ("same", "both", "keep"):
        if wanted in ids:
            return wanted
    return ids[0]


def answer(service, made) -> list[str]:
    columns = {c.resource.id: c.resource.name for p in made.packages for c in p.payload.columns}
    held = {p.resource_id: p.payload.table.name for p in made.packages if p.payload_kind == "TABLE"}
    asked = []
    for question in made.outcome.questions:
        _journal, _questions, states, _answers = service._load()  # noqa: SLF001
        if states[question.id] in ("waiting", "not_needed"):
            continue
        names = {columns[i] for i in question.choices[0].effect.target_ids if i in columns}
        choice = choose(question, names, {held[i] for i in question.choices[0].effect.target_ids if i in held})
        entries = service._entries(question)  # noqa: SLF001
        if entries:
            result = service.confirm_list("admin", question.id, question.proposal_hash, [e["key"] for e in entries])
        else:
            result, _ = service.answer("admin", question.id, question.proposal_hash, choice, {}, False)
            if result == "confirm":
                result, _ = service.answer("admin", question.id, question.proposal_hash, choice, {}, True)
        asked.append(f"{question.kind} {choice}: {question.wording.splitlines()[0]}")
        assert result == "saved", (asked[-1], result)
    return asked


def open_as_the_admin(store, ident, shown) -> None:
    """What only the admin can say, on the data page: a zone of a depot is nobody's own fact; a stock is read at its last day."""
    def model():
        hidden = kb.read_hidden_names(store, store.active_generation())
        return gm.current_build(store, ident, config_service=shown, pack={}, hidden_names=hidden)

    for wanted, choice in (("zone_label", gm.USE), ("stock_units", gm.LAST)):
        for proposal in [p for p in gm.list_proposals(model()) if p.column == wanted and p.decision != choice]:
            if choice in proposal.allowed:
                gm.confirm_one(store, model(), proposal.subject, choice, by="admin")


def build(folder, database, case) -> dict:
    """The app's own Build of `database`, the admin's answers, Publish and the engine of the chat."""
    data = folder / "data"
    data.mkdir()
    svc = ConfigService.for_settings_file(folder / "settings.yaml")
    config = svc.load()
    egress = EgressGuard.from_config(config, config_service=svc, audit_db_path=folder / "egress.sqlite",
                                     last_block_path=folder / "block.json")
    made = build_layer.build_layer([layer_publish.reading("depot", lambda: database, svc, None, egress)], svc=svc,
                                   config=config, data_root=data, adapter=Adapter(), token=CancelToken())
    made = SimpleNamespace(outcome=made.outcome, packages=build_run.load_packages(data, svc))
    store = KnowledgeStore(replace(StoreSettings.from_config(svc), store_folder=str(folder / "store")))
    service = BuildReviewService(data, svc=svc)
    served = {}
    service.publisher = lambda actor: served.update(
        layer=layer_publish.publish_run(data, svc=svc, store=store, egress=egress, actor=actor))
    service.served = lambda: str((layer_publish.served_record(store) or {}).get("map", ""))
    asked = answer(service, made)
    assert service.finish("admin") == "saved", service.overview()
    shown = service.overview()
    print(shown)
    assert service.publish("admin") == "saved"
    source, settings = served["layer"]
    month.confirm_figures(store, source.source_id, settings)
    open_as_the_admin(store, source.source_id, settings)
    auth = tr._auth(case)  # noqa: SLF001
    auth.grant_resource("analyst", [source.source_id])
    gate = af.make_gate(settings, AuthPolicySource(auth))
    engine, _entry, _admin = app_main.build_source_components(
        source, store=store, config=settings.load(), config_service=settings, pack={}, egress=egress,
        audit=AuditStore(folder / "audit.sqlite"), gate=gate, auth=auth)
    _outcome, _packages, maps = build_run.approve_all(data, svc)
    return {"engine": engine, "source": source.source_id, "asked": asked, "overview": shown, "database": database,
           "tables": [m.table_name or m.map.group.name for m in maps], "maps": maps}


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    case = unittest.TestCase()
    folder = tmp_path_factory.mktemp("several")
    database = folder / "depot.sqlite"
    make_database(database)
    with closing(sqlite3.connect(database)) as db, db:  # smaller: the same lists, a fraction of the lines
        db.execute("DELETE FROM shipment WHERE shipment_id % 8 != 0")
        db.execute("DELETE FROM stock_level WHERE item_id > 5")
        db.execute("DELETE FROM stock_level WHERE item_id = 5 AND level_date = (SELECT MAX(level_date) FROM stock_level)")
    yield build(folder, database, case)
    case.doCleanups()


def make_tanks(path, twice: bool) -> None:
    """Another topic: litres in tanks, one line per tank and day; tank T3 has none on the last day. `twice`: one line is there
    a second time with another amount."""
    days = [dt.date(2026, 1, 1) + dt.timedelta(n) for n in range(90)]
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE tank (tank_code TEXT PRIMARY KEY, site_label TEXT)")
        db.execute("CREATE TABLE tank_level (read_date DATE, tank_code TEXT, litres_stock INTEGER)")
        db.executemany("INSERT INTO tank VALUES (?,?)", [(f"T{i}", ("Hill", "Shore")[i % 2]) for i in range(1, 5)])
        db.executemany("INSERT INTO tank_level VALUES (?,?,?)",
                       [(d.isoformat(), f"T{i}", 100 * i + n) for n, d in enumerate(days) for i in range(1, 5)
                        if not (i == 3 and d == days[-1])])
        if twice:
            db.execute("INSERT INTO tank_level VALUES (?,?,?)", (days[10].isoformat(), "T2", 7))


@pytest.fixture(scope="module", params=[False, True], ids=["once", "twice"])
def tanks(tmp_path_factory, request):
    case = unittest.TestCase()
    folder = tmp_path_factory.mktemp("tanks")
    database = folder / "tanks.sqlite"
    make_tanks(database, request.param)
    yield {**build(folder, database, case), "twice": request.param}
    case.doCleanups()


def asked_of(built, column: str, operation: str):
    table = next(t for t, one in zip(built["tables"], built["maps"]) if any(c.name == column for c in one.map.group.columns))
    plan = {"operation": operation, "column": f"{table}.{column}", "filters": [], "split": [], "top": 0, "year": 0, "month": 0}
    return built["engine"].calculate(plan, "ann")


def rows_of(database, statement: str):
    with closing(sqlite3.connect(database)) as db:
        return db.execute(statement).fetchall()


def own(database, statement: str):
    with closing(sqlite3.connect(database)) as db:
        return db.execute(statement).fetchone()[0]


def test_every_list_that_records_something_is_used_in_one_publication(built):
    assert len(built["maps"]) == len(LISTS), built["tables"]


def test_every_chosen_table_is_used_or_named(built):
    shown = built["overview"]["tables"]
    print(shown)
    assert shown["of"] == 6 and shown["used"] + len(shown["left"]) == 6 and all(x["reason"] for x in shown["left"])


def test_nothing_is_held_back_after_the_admins_answers(built):
    assert not built["overview"]["blocked"], built["overview"]["blocked"]


def test_one_total_and_one_count_per_list_are_right(built):
    wrong = []
    for table, one in zip(built["tables"], built["maps"]):
        column = next(c.name for c in one.map.group.columns if c.name.endswith(("units", "amount")))
        source = next(s for s in LISTS if column in {"units": "shipment", "charge_amount": "shipment",
                      "returned_units": "return_note", "cost_amount": "staff_cost", "stock_units": "stock_level"}
                      and s == {"units": "shipment", "charge_amount": "shipment", "returned_units": "return_note",
                                "cost_amount": "staff_cost", "stock_units": "stock_level"}[column])
        want = own(built["database"], f"SELECT SUM({column}) FROM {source}")  # noqa: S608 - fixed names
        try:
            rows = topic_world.ask(built["engine"], {"operation": "sum", "column": f"{table}.{column}"})
            got = rows[0][1]
        except LookupError as exc:
            got = str(exc)
        print(table, column, got, want)
        if source == "stock_level":  # a stock is never added over its days: see the newest-stock test
            continue
        if got != want:
            wrong.append((table, column, got, want))
    assert not wrong


def test_every_list_that_points_to_the_depots_can_be_split_by_zone(built):
    wrong = []
    for table, one in zip(built["tables"], built["maps"]):
        names = [c.name for rule in one.lookups for c in rule.columns]
        column = next((c.name for c in one.map.group.columns if c.name in ("units", "returned_units", "cost_amount")), None)
        if column is None:
            continue
        source = {"units": "shipment", "returned_units": "return_note", "cost_amount": "staff_cost"}[column]
        want = dict(rows_of(built["database"], f"SELECT d.zone_label, SUM(s.{column}) FROM {source} s "  # noqa: S608
                            "JOIN depot d ON d.depot_id = s.depot_id GROUP BY d.zone_label"))
        try:
            rows = topic_world.ask(built["engine"], {"operation": "sum", "column": f"{table}.{column}",
                                                     "split": [f"{table}.zone_label"]})
            got = {(r[0][0] if isinstance(r[0], (tuple, list)) else r[0]): r[1] for r in rows}
        except LookupError as exc:
            got = str(exc)
        if got != want:
            wrong.append((table, got, want))
    assert not wrong


@pytest.mark.parametrize("operation", ["sum", "last"])
def test_the_newest_stock_is_the_last_day_only_and_names_what_is_missing(built, operation):
    day = own(built["database"], "SELECT MAX(level_date) FROM stock_level")
    want = own(built["database"], "SELECT SUM(stock_units) FROM stock_level WHERE level_date = "
                                  "(SELECT MAX(level_date) FROM stock_level)")
    result = asked_of(built, "stock_units", operation)
    notes = {note.kind: dict(note.values) for note in result.answer.answer_notes}
    assert result.answer.message_id is None, result.answer.message
    assert result.rows[0][1] == want
    assert notes["state_day"] == {"day": day}
    assert "Please check" not in " ".join(result.answer.note_texts), result.answer.note_texts
    assert notes["stock_entities_missing"] == {"missing": 1, "entities": 5, "day": day}


def test_a_state_of_another_topic_is_read_on_its_last_day_or_not_at_all(tanks):
    result = asked_of(tanks, "litres_stock", "sum")
    if tanks["twice"]:
        assert result.answer.message_id is not None and "stands twice" in result.answer.message and not result.rows
        return
    want = own(tanks["database"], "SELECT SUM(litres_stock) FROM tank_level WHERE read_date = "
                                  "(SELECT MAX(read_date) FROM tank_level)")
    notes = {note.kind: dict(note.values) for note in result.answer.answer_notes}
    assert result.answer.message_id is None, result.answer.message
    assert result.rows[0][1] == want
    assert notes["stock_entities_missing"]["missing"] == 1 and notes["stock_entities_missing"]["entities"] == 4
