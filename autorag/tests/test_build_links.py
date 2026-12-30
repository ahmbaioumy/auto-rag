"""Links over two columns and the amount of a sale, proven on made-up data with the app's own Build (no model answers).

Colliding keys, a list with the same key twice, lines without a partner, several pieces per line, returns, empty prices:
every number is compared with what plain Python counts, and a wrong link is never offered."""
from __future__ import annotations

import contextlib
import json
import random
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

from autorag.engine import build_layer, build_links, build_run, layer_publish
from autorag.engine.build_contract import Answer
from autorag.engine.build_decide import decide
from autorag.engine.build_facts import CopyFacts
from autorag.engine.build_questions import count_clicks
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_model import sha256_hex
from autorag.engine.mapped_reconcile import reconcile
from autorag.engine.mapped_relation import materialize
from autorag.engine.model_adapter import CancelToken
from autorag.tests.test_build_decide import WHEN


class NoModel:
    def answering_adapter(self):
        return self

    def count_tokens(self, text):
        return None

    def complete_json(self, *args, **kwargs):
        raise RuntimeError("no model in this proof")


@dataclass(frozen=True)
class Shape:
    """What the made-up shop holds."""

    declared: bool = True  # the two-column link is declared by the database
    double_parent: bool = False  # one key stands twice in the list
    missing: bool = False  # some lines point to no entry
    empty_price: bool = False
    returns: bool = True


def make(path: Path, shape: Shape, seed: int) -> dict:
    """The database and what is true in it: (month, line) -> (title or None, price, pieces)."""
    pick = random.Random(seed)
    brands, codes = ["north", "south", "east"], ["1", "2", "3", "4"]
    products = {(b, c): f"{b} thing {c}" for b in brands for c in codes if (b, c) != ("east", "4")}
    truth: dict = {}
    with contextlib.closing(sqlite3.connect(path)) as db:
        key = "" if shape.double_parent or not shape.declared else ", PRIMARY KEY (brand, code)"
        db.execute(f"CREATE TABLE products (brand TEXT NOT NULL, code TEXT NOT NULL, title TEXT{key})")
        db.executemany("INSERT INTO products VALUES (?,?,?)", [(b, c, t) for (b, c), t in products.items()])
        if shape.double_parent:
            db.execute("INSERT INTO products VALUES ('north','1','a second north thing 1')")
        link = ", FOREIGN KEY (brand, product_code) REFERENCES products (brand, code)" \
            if shape.declared and not shape.double_parent else ""
        for month in ("01", "02", "03"):
            db.execute(f"CREATE TABLE sale_2024_{month} (line_id INTEGER PRIMARY KEY, sale_date TEXT, brand TEXT, "
                       f"product_code TEXT, price INTEGER, quantity INTEGER{link})")
            for n in range(90):
                line = int(month) * 1000 + n
                brand, code = pick.choice(list(products))
                if shape.missing and n % 30 == 7:
                    brand, code = "east", "4"  # both parts exist, the pair does not
                price, pieces = pick.randrange(2, 90), pick.choice([1, 1, 2, 3, 7])
                if shape.returns and n % 17 == 3:
                    pieces = -pieces
                if shape.empty_price and month == "02" and n == 5:
                    price = None
                day = f"2024-{month}-{n % 28 + 1:02d}"
                db.execute(f"INSERT INTO sale_2024_{month} VALUES (?,?,?,?,?,?)", (line, day, brand, code, price, pieces))
                truth[(month, line)] = (products.get((brand, code)), price, pieces)
        db.commit()
    return truth


def run(folder: Path, shape: Shape, seed: int = 1):
    database = folder / "shop.sqlite"
    truth = make(database, shape, seed)
    data = folder / "data"
    data.mkdir()
    svc = ConfigService.for_settings_file(folder / "settings.yaml")
    config = svc.load()
    egress = EgressGuard.from_config(config, config_service=svc, audit_db_path=folder / "egress.sqlite",
                                     last_block_path=folder / "block.json")
    source = layer_publish.reading("shop", lambda: database, svc, None, egress)  # noqa: SLF001 - a file as a source
    began = time.monotonic()
    made = build_layer.build_layer([source], svc=svc, config=config, data_root=data, adapter=NoModel(), token=CancelToken())
    seconds = time.monotonic() - began
    packages = build_run.load_packages(data, svc)
    facts = CopyFacts(build_run.file_of(data, svc, "copy_file"), build_run.private_columns(packages))
    return made.outcome, packages, facts, data, svc, truth, seconds


def admin(outcome, amount: str = "product") -> dict[str, Answer]:
    """Says yes to what is shown; on a price, the given answer; an event record number is not confirmed."""
    answers = {}
    for question in outcome.questions:
        offered = [c.id for c in question.choices]
        choice = amount if question.kind == "amount" else "no" if question.kind == "identity" else offered[0]
        if choice not in offered:
            choice = "dont_know"
        answers[question.id] = Answer(id=f"a:{question.id}", question_id=question.id, proposal_hash=question.proposal_hash,
                                      actor_id="admin", time=WHEN, choice_id=choice, verbatim=choice,
                                      confirmed_patch_hash=sha256_hex(choice), decision_ids=())
    return answers


def table(folder: Path, data: Path, svc, outcome, packages, facts, answers):
    approved = decide(outcome, answers, packages, facts, actor="admin", at=WHEN)
    ready = folder / "ready.sqlite"
    ready.write_bytes(build_run.file_of(data, svc, "copy_file").read_bytes())
    result = materialize(ready, approved, service=svc)
    assert reconcile(ready, approved, service=svc).ok
    with contextlib.closing(sqlite3.connect(ready)) as db:
        cursor = db.execute(f'SELECT * FROM "{result.table}"')
        names = [d[0] for d in cursor.description]
        rows = [dict(zip(names, row)) for row in cursor]
    return approved, result.readiness, rows


def asked(outcome, kind):
    return [q for q in outcome.questions if q.kind == kind]


@pytest.mark.parametrize("declared", [True, False])
def test_the_whole_key_brings_in_the_right_entry_and_the_amount_is_right(tmp_path, declared):
    outcome, packages, facts, data, svc, truth, seconds = run(tmp_path, Shape(declared=declared), seed=2)
    (link,) = asked(outcome, "relationship")
    assert "brand" in link.wording and "product_code" in link.wording and "270 lines find their entry" in link.wording
    (price,) = asked(outcome, "amount")
    assert price.choices[0].id == "product" and price.wording.count("\n") >= 3
    answers = admin(outcome)
    clicks = count_clicks(outcome.questions, {k: a.choice_id for k, a in answers.items()})
    print(json.dumps({"questions": len(outcome.questions), "clicks": clicks, "seconds": round(seconds, 1)}))
    assert clicks <= 25
    approved, ready, rows = table(tmp_path, data, svc, outcome, packages, facts, answers)
    (rule,) = approved.lookups
    assert len(rule.vias) == 2
    assert len(rows) == len(truth)
    assert all(r["title"] for r in rows)
    wanted = sorted((t, p, q, p * q) for t, p, q in truth.values())
    assert sorted((r["title"], r["price"], r["quantity"], r["sales amount"]) for r in rows) == wanted
    assert ready.usable(approved.amounts[0].id)


def test_a_key_that_stands_twice_is_never_joined(tmp_path):
    outcome, packages, facts, data, svc, truth, _seconds = run(tmp_path, Shape(declared=False, double_parent=True), seed=3)
    assert not asked(outcome, "relationship")
    approved, _ready, rows = table(tmp_path, data, svc, outcome, packages, facts, admin(outcome))
    assert not approved.lookups and len(rows) == len(truth)
    assert sum(r["sales amount"] for r in rows) == sum(p * q for _t, p, q in truth.values())  # nothing counted twice


def test_lines_without_a_partner_are_named_and_block_what_comes_over_the_link(tmp_path):
    outcome, packages, facts, data, svc, truth, _seconds = run(tmp_path, Shape(declared=False, missing=True), seed=4)
    (link,) = asked(outcome, "relationship")
    assert "261 of 270" in link.wording and "9 lines have none" in link.wording
    approved, ready, rows = table(tmp_path, data, svc, outcome, packages, facts, admin(outcome))
    assert sum(r["title"] is None for r in rows) == 9 and len(rows) == len(truth)
    (rule,) = approved.lookups
    assert not ready.usable(rule.columns[0].id)  # every month has such lines: no figure by title
    assert ready.usable(approved.amounts[0].id)


@pytest.mark.parametrize("choice", ["piece", "line"])
def test_an_amount_is_never_multiplied_by_the_pieces_again(tmp_path, choice):
    outcome, packages, facts, data, svc, truth, _seconds = run(tmp_path, Shape(), seed=5)
    approved, _ready, rows = table(tmp_path, data, svc, outcome, packages, facts, admin(outcome, choice))
    assert sum(r["sales amount"] for r in rows) == sum(p for _t, p, _q in truth.values())


def test_an_empty_price_blocks_its_month_and_an_open_question_closes_the_price(tmp_path):
    outcome, packages, facts, data, svc, truth, _seconds = run(tmp_path, Shape(empty_price=True), seed=6)
    approved, ready, rows = table(tmp_path, data, svc, outcome, packages, facts, admin(outcome))
    spans = ready.usable(approved.amounts[0].id)
    assert [start.month for start, _end in spans] == [1, 3]
    approved, _ready, rows = table(tmp_path, data, svc, outcome, packages, facts, admin(outcome, "dont_know"))
    assert not approved.amounts and "sales amount" not in rows[0]


def test_a_two_part_key_is_counted_as_one_thing(tmp_path):
    outcome, packages, facts, data, svc, truth, _seconds = run(tmp_path, Shape(), seed=7)
    _approved, _ready, rows = table(tmp_path, data, svc, outcome, packages, facts, admin(outcome))
    assert len({r["products key"] for r in rows}) == len({t for t, _p, _q in truth.values()})
    assert len({r["product_code"] for r in rows}) < len({r["products key"] for r in rows})  # one part alone would be wrong


def test_a_many_to_many_table_is_recognised(tmp_path):
    database = tmp_path / "shop.sqlite"
    with contextlib.closing(sqlite3.connect(database)) as db:
        db.execute("CREATE TABLE writers (writer_id INTEGER PRIMARY KEY, name TEXT)")
        db.execute("CREATE TABLE books (book_id INTEGER PRIMARY KEY, title TEXT)")
        db.execute("CREATE TABLE written (writer_id INTEGER REFERENCES writers, book_id INTEGER REFERENCES books, "
                   "PRIMARY KEY (writer_id, book_id))")
        for n in range(1, 41):
            db.execute("INSERT INTO writers VALUES (?,?)", (n, f"w{n}"))
            db.execute("INSERT INTO books VALUES (?,?)", (n, f"b{n}"))
            db.execute("INSERT INTO written VALUES (?,?)", (n, n % 9 + 1))
        db.commit()
    data = tmp_path / "data"
    data.mkdir()
    svc = ConfigService.for_settings_file(tmp_path / "settings.yaml")
    egress = EgressGuard.from_config(svc.load(), config_service=svc, audit_db_path=tmp_path / "egress.sqlite",
                                     last_block_path=tmp_path / "block.json")
    source = layer_publish.reading("library", lambda: database, svc, None, egress)  # noqa: SLF001
    build_layer.build_layer([source], svc=svc, config=svc.load(), data_root=data, adapter=NoModel(), token=CancelToken())
    packages = build_run.load_packages(data, svc)
    assert build_links.bridges(packages) == (("written", ("books", "writers")),)


def test_the_same_line_under_a_second_record_number_is_asked_about(tmp_path, monkeypatch):
    plain = make

    def twice(path, shape, seed):
        truth = plain(path, shape, seed)
        with contextlib.closing(sqlite3.connect(path)) as db:
            db.execute("INSERT INTO sale_2024_02 SELECT line_id+5000,sale_date,brand,product_code,price,quantity "
                       "FROM sale_2024_02 LIMIT 12")
            db.commit()
        return truth

    monkeypatch.setitem(globals(), "make", twice)
    outcome, packages, facts, data, svc, truth, _seconds = run(tmp_path, Shape(), seed=8)
    (question,) = [q for q in asked(outcome, "correction") if "record number" in q.wording]
    assert question.wording.startswith("12 lines") and [c.id for c in question.choices][:2] == ["separate", "copies"]
    approved, ready, rows = table(tmp_path, data, svc, outcome, packages, facts, admin(outcome))
    assert len(rows) == len(truth) + 12 and ready.usable(approved.amounts[0].id)
    for choice in ("copies", "dont_know"):
        answers = admin(outcome)
        answers[question.id] = answers[question.id].model_copy(update={"choice_id": choice, "verbatim": choice})
        approved, ready, _rows = table(tmp_path, data, svc, outcome, packages, facts, answers)
        assert not ready.usable(approved.amounts[0].id)  # never counted twice


def test_without_double_lines_nothing_is_asked_about_them(tmp_path):
    outcome = run(tmp_path, Shape(), seed=9)[0]
    assert not [q for q in outcome.questions if "record number" in q.wording]


def test_a_step_that_takes_too_long_stops_the_build_and_is_named(tmp_path, monkeypatch):
    from autorag.engine import build_runner

    seconds = iter(range(0, 10**9, 4000))  # every look at the clock is an hour later
    monkeypatch.setattr(build_runner, "time", type("Clock", (), {"monotonic": staticmethod(lambda: next(seconds))}))
    with pytest.raises(build_runner.StepTooSlow) as stopped:
        run(tmp_path, Shape(), seed=10)
    assert stopped.value.step
