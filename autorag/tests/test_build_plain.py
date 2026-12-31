"""Every table the admin did not leave out is in the published layer, with or without a date of its own (core-nodate):
the app's Build, Publish and the engine the chat uses; the model is scripted."""
from __future__ import annotations

import sqlite3
import unittest
from contextlib import closing
from dataclasses import replace as dataclasses_replace

import pytest

from autorag import app_main
from autorag.engine import answer_factory as af
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_build as kb
from autorag.engine import layer_publish
from autorag.engine.audit import AuditStore
from autorag.engine.build_review_service import BuildReviewService
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.engine.rights import AuthPolicySource
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_build_publish as published

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816

PRODUCTS = [(f"P{i:02d}", f"item {i}", ("red", "blue", "green")[i % 3], 10 + i) for i in range(30)]


def shop(path, *, orders: bool) -> None:
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE products (product_code TEXT PRIMARY KEY, product_title TEXT, colour TEXT, price INTEGER)")
        db.executemany("INSERT INTO products VALUES (?,?,?,?)", PRODUCTS)
        if not orders:
            return
        db.execute("CREATE TABLE orders (order_id INTEGER PRIMARY KEY, order_date DATE, freight INTEGER)")
        db.executemany("INSERT INTO orders VALUES (?,?,?)",
                       [(i, f"2025-{1 + i % 3:02d}-{1 + i % 27:02d}", 5 + i % 4) for i in range(60)])
        db.execute("CREATE TABLE order_lines (line_id INTEGER PRIMARY KEY, order_id INTEGER REFERENCES orders(order_id), "
                   "product_code TEXT REFERENCES products(product_code), pieces INTEGER)")
        db.executemany("INSERT INTO order_lines VALUES (?,?,?,?)",
                       [(i, i % 60, f"P{i % 30:02d}", 1 + i % 5) for i in range(180)])


def publish(folder, *, orders: bool, case):
    data = folder / "data"
    path = folder / "shop.sqlite"
    shop(path, orders=orders)
    svc = ConfigService.for_settings_file(folder / "settings.yaml")
    config = svc.load()
    egress = EgressGuard.from_config(config, config_service=svc, audit_db_path=folder / "egress.sqlite",
                                     last_block_path=folder / "block.json")
    made = published.build([layer_publish.reading("shop", lambda: path, svc, None, egress)], svc=svc, data=data)
    store = KnowledgeStore(dataclasses_replace(StoreSettings.from_config(svc), store_folder=str(folder / "store")))
    service = BuildReviewService(data, svc=svc)
    served = {}
    service.publisher = lambda actor: served.update(
        layer=layer_publish.publish_run(data, svc=svc, store=store, egress=egress, actor=actor))
    service.served = lambda: str((layer_publish.served_record(store) or {}).get("map", ""))
    published.answer_on_the_pages(service, made)
    assert service.finish("admin") == "saved", service.overview()
    assert service.publish("admin") == "saved", service.overview()
    source, shown = served["layer"]
    published.confirm_figures(store, source.source_id, shown)
    auth = tr._auth(case)  # noqa: SLF001
    auth.grant_resource("analyst", [source.source_id])
    engine, _entry, _admin = app_main.build_source_components(
        source, store=store, config=shown.load(), config_service=shown, pack={}, egress=egress,
        audit=AuditStore(folder / "audit.sqlite"), gate=af.make_gate(shown, AuthPolicySource(auth)), auth=auth)
    return engine, service, store, source, shown


def tables(store, source, shown) -> set[str]:
    hidden = kb.read_hidden_names(store, store.active_generation())
    model = gm.current_build(store, source.source_id, config_service=shown, pack={}, hidden_names=hidden)
    return {e.table for e in model.entries}


def numbers(engine, operation: str, column: str, **more):
    plan = {"operation": operation, "column": column, "filters": [], "split": [], "year": 0, "month": 0,
            "top": 0, **more}
    found = engine.calculate(plan, "ann")
    return found


@pytest.mark.parametrize("orders", [False, True])
def test_a_table_without_a_date_is_published_and_answers(tmp_path_factory, orders):
    case = unittest.TestCase()
    engine, service, store, source, shown = publish(tmp_path_factory.mktemp("plain"), orders=orders, case=case)
    wanted = {"products", "orders", "order_lines"} if orders else {"products"}
    found = tables(store, source, shown)
    assert wanted <= {t.casefold() for t in found}, found
    listed = service.overview().get("tables") or {}
    assert not listed.get("left"), listed
    counted = numbers(engine, gm.ROWS, "products")
    assert "30" in str(counted), counted
    case.doCleanups()


def test_sums_of_joined_tables_are_the_sums_of_the_source(tmp_path_factory):
    """A second way: the source's own SUM. A child row never multiplies a parent's figure."""
    case = unittest.TestCase()
    folder = tmp_path_factory.mktemp("sums")
    engine, *_ = publish(folder, orders=True, case=case)
    with closing(sqlite3.connect(folder / "shop.sqlite")) as db:
        for column in ("orders.freight", "order_lines.pieces"):
            table, name = column.split(".")
            expected = db.execute(f"SELECT SUM({name}) FROM {table}").fetchone()[0]
            found = numbers(engine, gm.OP_SUM, column)
            print(column, expected, found)
            assert str(expected) in str(found).replace(",", ""), (column, expected, found)
    case.doCleanups()


def test_the_other_tables_are_published_when_no_topic_table_stands(tmp_path_factory, monkeypatch):
    """A dated list whose figures fail the check must not take every other table with it."""
    from types import SimpleNamespace

    from autorag.engine import build_run

    monkeypatch.setattr(build_run, "reconcile",
                        lambda *a, **k: SimpleNamespace(ok=False, failures=("made to fail",)))
    case = unittest.TestCase()
    engine, *_ = publish(tmp_path_factory.mktemp("failed"), orders=True, case=case)
    assert "30" in str(numbers(engine, gm.ROWS, "products"))
    case.doCleanups()
