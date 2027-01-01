"""What the completeness check found missing in the knowledge layer stays repaired (order layerfull): the real Build and the
real Publish on invented data."""
from __future__ import annotations

import json
import sqlite3
import sys
from contextlib import closing
from decimal import Decimal
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "layer"))

import completeness as checker  # noqa: E402


def small_database(path: Path, statements: list[str]) -> Path:
    with closing(sqlite3.connect(path)) as db:
        for statement in statements:
            db.execute(statement)
        db.commit()
    return path


def built(work: Path, path: Path) -> checker.App:
    app = checker.App(work)
    app.build([checker.database_source(app, checker.sqlite_entry(path))])
    return app


PEOPLE = [
    "CREATE TABLE visit (visit_id INTEGER PRIMARY KEY, visit_date DATE NOT NULL, client_email TEXT NOT NULL, minutes INTEGER NOT NULL)",
    *(f"INSERT INTO visit VALUES ({n}, '2025-{n % 6 + 1:02d}-10', 'person{n}@example.org', {n % 50})" for n in range(1, 121)),
]


def test_the_report_rules_page_opens_when_a_column_is_closed(tmp_path):
    from autorag.engine import report_rules
    from autorag.ui.rule_pages_pages import Words

    app = built(tmp_path / "app", small_database(tmp_path / "visits.sqlite", PEOPLE))
    engine = app.chat_engine()
    rules = report_rules.ReportRules(app.svc, app.data, engine=lambda: engine, say=Words(app.svc), private=app.service)
    rules.store = app.store
    assert rules.add({"totals.sql": b"SELECT SUM(minutes) AS TotalMinutes FROM visit"}) == 1
    names = [item["name"] for report in rules.overview("ann")["reports"] for item in report["items"]]
    assert names


# ---- 2: an amount of a column without declared decimal places keeps the stored value ------------------------------------

def published_folder(app: checker.App, work: Path) -> Path:
    return app.export(work / "layer")[0]


def column_values(folder: Path, column: str) -> list[Decimal]:
    """Every value of one column of the published topic file, as the exact decimal it stands for."""
    with closing(sqlite3.connect(folder / "topic.sqlite")) as db:
        for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            for _at, held, declared, *_rest in db.execute(f'PRAGMA table_info("{name}")').fetchall():
                if held != column:
                    continue
                scale = int(declared.split(",")[1].rstrip(")")) if declared.startswith("DECIMAL_SCALED") else None
                found = [v for v, in db.execute(f'SELECT "{held}" FROM "{name}"')]
                return [Decimal(v).scaleb(-scale) if scale is not None else Decimal(repr(v) if isinstance(v, float) else v)
                        for v in found if v is not None]
    raise AssertionError(f"{column} is not in the layer")


def amounts(count: int) -> list[Decimal]:
    return [Decimal(n % 37) / 4 + Decimal("0.5") for n in range(1, count + 1)]


def test_amounts_without_declared_places_keep_every_value(tmp_path):
    path = small_database(tmp_path / "sales.sqlite", [
        "CREATE TABLE sale (sale_id INTEGER PRIMARY KEY, sale_date DATE NOT NULL, amount DECIMAL NOT NULL, ratio NUMERIC)",
        "CREATE TABLE price (price_id INTEGER PRIMARY KEY, list_price DECIMAL NOT NULL)",
        *(f"INSERT INTO sale VALUES ({n}, '2025-{n % 6 + 1:02d}-10', {value}, {n} * 0.1 + 0.2)"
          for n, value in enumerate(amounts(600), 1)),
        *(f"INSERT INTO price VALUES ({n}, {n}.125)" for n in range(1, 41)),
    ])
    folder = published_folder(built(tmp_path / "app", path), tmp_path)
    assert len(column_values(folder, "amount")) == 600
    assert sum(column_values(folder, "amount")) == sum(amounts(600))
    assert sum(column_values(folder, "list_price")) == sum(Decimal(n) + Decimal("0.125") for n in range(1, 41))
    with closing(sqlite3.connect(path)) as db:
        stored = sorted(v for v, in db.execute("SELECT ratio FROM sale"))
    assert sorted(float(v) for v in column_values(folder, "ratio")) == stored  # to the last stored digit


# ---- 3: a small list comes in; a column with a real sign of persons stays closed; a link not kept is listed ------------

SHOP = [
    "CREATE TABLE queue (queue_id INTEGER PRIMARY KEY, queue_name TEXT NOT NULL)",
    "INSERT INTO queue VALUES (1,'Billing'),(2,'Delivery'),(3,'Returns'),(4,'Claims')",
    "CREATE TABLE staff (staff_id INTEGER PRIMARY KEY, full_name TEXT, contact TEXT, phone TEXT, street TEXT, salary INTEGER, "
    "reach TEXT, grade TEXT)",
    "INSERT INTO staff VALUES (1,'Amal Haddad','amal@example.org','+44 20 7946 0958','12 King Street',3100,"
    "'amal.h@example.org','B'),(2,'Ben Carter','ben@example.org','+44 20 7946 0959','7 Queen Road',2900,"
    "'ben.c@example.org','A'),(3,'Chen Wei','chen@example.org','+44 20 7946 0960','3 Mill Lane',3300,"
    "'chen.w@example.org','A')",
    "CREATE TABLE call (call_id INTEGER PRIMARY KEY, call_date DATE NOT NULL, queue_id INTEGER NOT NULL REFERENCES "
    "queue(queue_id), handled_by INTEGER REFERENCES staff(staff_id), seconds INTEGER NOT NULL)",
    *(f"INSERT INTO call VALUES ({n}, '2025-{n % 6 + 1:02d}-10', {n % 4 + 1}, {n % 3 + 1}, {n % 300})"
      for n in range(1, 301)),
]


def layer_columns(folder: Path) -> set[str]:
    with closing(sqlite3.connect(folder / "topic.sqlite")) as db:
        return {f"{name}.{column[1]}" for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
                for column in db.execute(f'PRAGMA table_info("{name}")').fetchall()}


@pytest.fixture(scope="module")
def shop(tmp_path_factory):
    work = tmp_path_factory.mktemp("shop")
    app = built(work / "app", small_database(work / "shop.sqlite", SHOP))
    return app, published_folder(app, work)


def test_the_names_of_a_small_list_are_in_the_layer_with_their_link(shop):
    app, folder = shop
    assert "queue.queue_name" in layer_columns(folder)
    with closing(sqlite3.connect(folder / "topic.sqlite")) as db:
        assert {row[0] for row in db.execute("SELECT queue_name FROM queue")} == {"Billing", "Delivery", "Returns", "Claims"}
        assert any(row[2] == "queue" for row in db.execute("PRAGMA foreign_key_list(call)"))


def test_a_column_with_a_sign_of_persons_stays_closed_in_a_small_list(shop):
    app, folder = shop
    held = layer_columns(folder)
    for column in ("full_name", "contact", "phone", "street", "salary", "reach"):
        assert f"staff.{column}" not in held, column
    assert "staff.grade" in held


def test_a_link_that_cannot_be_kept_is_listed_with_its_reason(tmp_path):
    path = small_database(tmp_path / "tree.sqlite", [
        "CREATE TABLE unit (unit_id INTEGER PRIMARY KEY, above_unit_id INTEGER REFERENCES unit(unit_id), opened DATE)",
        *(f"INSERT INTO unit VALUES ({n}, {max(n // 2, 1)}, '2025-{n % 6 + 1:02d}-10')" for n in range(1, 61)),
    ])
    folder = published_folder(built(tmp_path / "app", path), tmp_path)
    listed = checker.left_out(folder)
    assert any(kind == "link" and "above_unit_id" in name and reason for kind, name, reason in listed), listed


def test_the_ai_is_handed_the_names_of_a_small_list(shop):
    app, folder = shop
    assert '"queue_name"' in (folder / "cards.txt").read_text(encoding="utf-8")


def unique_keys(folder: Path) -> set[tuple[str, ...]]:
    with closing(sqlite3.connect(folder / "topic.sqlite")) as db:
        return {tuple(row[2] for row in db.execute(f'PRAGMA index_info("{index[1]}")'))
                for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                for index in db.execute(f'PRAGMA index_list("{name}")').fetchall() if index[2]}


def test_a_key_is_declared_only_where_every_published_line_proves_it():
    from autorag.engine import topic_answers

    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE job (own INTEGER, twice INTEGER, gap INTEGER, blank TEXT)")
        db.executemany("INSERT INTO job VALUES(?,?,?,?)", [(1, 1, 1, "a"), (2, 1, None, ""), (3, 2, 3, "c")])
        keys = [["own"], ["twice"], ["gap"], ["blank"], ["twice", "own"]]
        assert topic_answers.declare_keys(db, "job", keys) == [["own"], ["twice", "own"]]
        assert len(db.execute('PRAGMA index_list("job")').fetchall()) == 2


def test_a_topic_of_one_list_keeps_the_lists_own_key(tmp_path):
    """Without it the number of its lines can not be confirmed as a figure."""
    from autorag.tests.test_confirm_way import _make

    path = (tmp_path / "repairs.sqlite").resolve()
    _make(path)
    folder = published_folder(built(tmp_path / "app", path), tmp_path)
    keys = unique_keys(folder)
    assert ("job_id",) in keys, keys
    left = {name for kind, name, _reason in checker.left_out(folder) if kind == "key"}
    assert "jobs(job_id)" not in left, left


# ---- 4: computed columns ------------------------------------------------------------------------------------------------

GENERATED = [
    "CREATE TABLE job (job_id INTEGER PRIMARY KEY, job_date DATE NOT NULL, ring INTEGER NOT NULL, talk INTEGER NOT NULL, "
    "total_seconds INTEGER GENERATED ALWAYS AS (ring + talk) STORED, long_job INTEGER GENERATED ALWAYS AS (talk > 100) VIRTUAL)",
    *(f"INSERT INTO job (job_id, job_date, ring, talk) VALUES ({n}, '2025-{n % 6 + 1:02d}-10', {n % 9}, {n % 200})"
      for n in range(1, 301)),
    "CREATE VIEW v_ring AS SELECT SUM(ring) AS all_ring FROM job",
    "CREATE TRIGGER tr_job AFTER INSERT ON job WHEN NEW.talk < 0 BEGIN DELETE FROM job WHERE job_id = NEW.job_id; END",
]


@pytest.fixture(scope="module")
def generated(tmp_path_factory):
    work = tmp_path_factory.mktemp("generated")
    app = built(work / "app", small_database(work / "jobs.sqlite", GENERATED))
    return app, published_folder(app, work)


def test_computed_columns_of_a_database_file_come_in(generated):
    _app, folder = generated
    with closing(sqlite3.connect(folder / "topic.sqlite")) as db:
        assert db.execute("SELECT SUM(total_seconds), SUM(long_job) FROM job").fetchone() == (
            sum(n % 9 + n % 200 for n in range(1, 301)), sum(n % 200 > 100 for n in range(1, 301)))


# ---- 5 and 6: the source's descriptions and the SQL text of its rules --------------------------------------------------

def passages(folder: Path) -> list[tuple[str, str, str, str]]:
    with closing(sqlite3.connect(folder / "topic_facts.sqlite")) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='topic_passages'").fetchone():
            return []
        return db.execute("SELECT mark,kind,object,body FROM topic_passages").fetchall()


def test_view_trigger_and_computed_column_text_are_kept_as_rules_not_calculated(generated):
    _app, folder = generated
    held = {(kind, name): (mark, body) for mark, kind, name, body in passages(folder)}
    assert {mark for mark, _body in held.values()} == {"rule, not calculated"}
    assert "SUM(ring)" in held["view", "v_ring"][1]
    assert "DELETE FROM job" in held["trigger", "tr_job"][1]
    assert "ring + talk" in held["computed column", "job.total_seconds"][1]


def test_the_descriptions_a_source_gives_reach_the_text_handed_to_the_ai(tmp_path, monkeypatch):
    from autorag.engine.sql_connector import ReadOnlySqlConnector

    def read_about(self, *, schema, table):
        if table != "call":
            return {"table": None, "columns": {}, "left_out": []}
        return {"table": "One line for every call.", "columns": {"seconds": "Seconds spoken */ with the caller."},
                "left_out": []}

    monkeypatch.setattr(ReadOnlySqlConnector, "read_about", read_about)
    folder = published_folder(built(tmp_path / "app", small_database(tmp_path / "shop.sqlite", SHOP)), tmp_path)
    cards = (folder / "cards.txt").read_text(encoding="utf-8")
    assert "One line for every call." in cards and "Seconds spoken */ with the caller." in cards, cards


# ---- on a SQL Server (the GitHub runner's own) --------------------------------------------------------------------------

def server_measure(work: Path, monkeypatch, *, sees_definitions: bool):
    if not checker.os.environ.get("CORECHECK_SQL_PORT"):
        pytest.skip("needs the SQL Server of the GitHub runner")
    import sqlsrv

    loaded = sqlsrv.load

    def load(path, database):  # the checker's database has one name: the one of the test before goes first
        sqlsrv._admin(f"IF DB_ID(N'{database}') IS NOT NULL BEGIN ALTER DATABASE {sqlsrv.q(database)} "  # noqa: SLF001
                      f"SET SINGLE_USER WITH ROLLBACK IMMEDIATE; DROP DATABASE {sqlsrv.q(database)}; END")
        loaded(path, database)
        if sees_definitions:
            sqlsrv._admin(f"GRANT VIEW DEFINITION TO {sqlsrv.READER};", database)  # noqa: SLF001

    monkeypatch.setattr(sqlsrv, "load", load)
    return checker.measure("sql_server", work)


def found(result: dict, kind: str) -> dict[str, str]:
    return {r["name"]: r["status"] for r in result["results"] if r["kind"] == kind}


def test_sql_server_amounts_descriptions_and_rule_texts(tmp_path, monkeypatch):
    result = server_measure(tmp_path, monkeypatch, sees_definitions=True)
    columns = found(result, "column")
    assert columns["call.call_cost"] == columns["call.total_seconds"] == columns["queue.queue_name"] == "in"
    folder = result["folder"]
    assert sum(column_values(folder, "call_cost")) == sum(
        Decimal(str(round(0.5 + (n % 37) * 0.25, 2))) for n in range(1, 601))
    cards = (folder / "cards.txt").read_text(encoding="utf-8")
    assert "One line for every call that reached a queue." in cards
    assert "Seconds the caller waited before an answer." in cards
    names = {(kind, name) for _mark, kind, name, _body in passages(folder)}
    assert {("view", "dbo.v_answered_calls"), ("procedure", "dbo.p_calls_of_queue"), ("function", "dbo.f_minutes"),
            ("computed column", "dbo.call.total_seconds")} <= names


def test_sql_server_names_what_the_sign_in_cannot_read(tmp_path, monkeypatch):
    result = server_measure(tmp_path, monkeypatch, sees_definitions=False)
    listed = {(kind, name): reason for kind, name, reason in checker.left_out(result["folder"])}
    assert "cannot read" in listed["column", "dbo.call.total_seconds"]
    assert ("object", "view dbo.v_answered_calls") in listed
    assert ("object", "procedure, function, trigger (any not listed here)") in listed


# ---- 6 for report files: the text of every calculation and procedure is kept ---------------------------------------------

def test_the_procedures_of_a_report_file_are_kept_as_rules_not_calculated(tmp_path):
    result = checker.measure("sql_files", tmp_path)
    assert {r["status"] for r in result["results"] if r["kind"] == "procedure"} == {"in"}
    held = next(path for path in result["folder"].rglob("report_rule_texts.json"))
    assert {one["mark"] for one in json.loads(held.read_text(encoding="utf-8"))} == {"rule, not calculated"}
