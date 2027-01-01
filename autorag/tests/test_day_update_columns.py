"""A changed column list is not a deletion (order line3-update).

1. The real way: connect, Build, publish, change the source, update; on a database file, or on SQL Server when
   CORE_REFRESH_SQLSERVER is set. The list "queues" (4 lines) is private until a column names a place ("site_name"), so
   its values are one-way codes in one copy and clear in the next.
2. Each kept behaviour on small made copies.
3. A question about something new does not hold the publish; one that touches a confirmed thing does (line3-update2)."""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from autorag import app_main
from autorag.engine import answer_factory as af
from autorag.engine import build_layer, build_run
from autorag.engine import generated_measures as gm
from autorag.engine import private_codes
from autorag.engine.audit import AuditStore
from autorag.engine.build_review_service import BuildReviewService
from autorag.engine.canonical_copy import CopyTable, Counts
from autorag.engine.copy_writer import CopyBuilder, CopyColumn
from autorag.engine.refresh_wire import UpdateStopped, compare_copies
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_build import KnowledgeSource
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.engine import layer_publish
from autorag.engine import refresh_wire as rw
from autorag.engine.knowledge_model import sha256_hex
from autorag.engine.rights import AuthPolicySource
from autorag.ui import build_review_view, update_pages
from autorag.engine.source_package import Coverage, Rights
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_build_publish as bp
from autorag.tests import test_topic_publish as published
from autorag.tests import topic_world as tw
from autorag.tests.test_build_layer import Scripted
from autorag.tests.test_refresh_wire import SQL_SERVER, Chain

if not SQL_SERVER:  # the SQL Server proof needs the real socket; the app's own egress guard still stands
    setUpModule = tr.setUpModule  # noqa: N816
    tearDownModule = tr.tearDownModule  # noqa: N816

QUEUES = [(1, "Billing", 20), (2, "Tech Support", 30), (3, "Sales", 20), (4, "Retention", 60)]
CALLS = [(i, (dt.date(2025, 1, 1) + dt.timedelta(days=i % 420)).isoformat(), i % 4 + 1, 90 + i % 300) for i in range(840)]


# ---- 1. the real way --------------------------------------------------------------------------------------------------------

class FileSource:
    def __init__(self, folder: Path, svc: ConfigService, egress) -> None:
        self.path, self.svc, self.egress = folder / "shop.sqlite", svc, egress
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE queues (queue_id INTEGER, queue_name TEXT, sl_seconds INTEGER)")
            db.executemany("INSERT INTO queues VALUES (?,?,?)", QUEUES)
            db.execute("CREATE TABLE calls (call_id INTEGER PRIMARY KEY, call_date DATE, queue_id INTEGER, talk_sec INTEGER)")
            db.executemany("INSERT INTO calls VALUES (?,?,?,?)", CALLS)

    def sources(self):
        return [layer_publish.reading("shop", lambda: self.path, self.svc, None, self.egress)]

    def run(self, *statements: str) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            for statement in statements:
                db.execute(statement)

    def add_site(self) -> None:
        self.run("ALTER TABLE queues ADD COLUMN site_name TEXT", "UPDATE queues SET site_name='Harbour'")

    def drop_site(self) -> None:
        self.run("ALTER TABLE queues DROP COLUMN site_name")

    def talk_as_text(self) -> None:
        self.run("CREATE TABLE other (call_id INTEGER PRIMARY KEY, call_date DATE, queue_id INTEGER, talk_sec TEXT)",
                 "INSERT INTO other SELECT * FROM calls", "DROP TABLE calls", "ALTER TABLE other RENAME TO calls")


class ServerSource(FileSource):
    """The same two tables on the runner's SQL Server, read by the app's own connector."""

    database = "line3_update"

    def __init__(self, folder: Path, svc: ConfigService, egress) -> None:
        from scripts.coredata import sqlserver_check as server

        self.server, self.svc, self.egress = server, svc, egress
        egress.allow_loopback_port(server.sqlsrv.PORT)
        self.audit = AuditStore(folder / "server_audit.sqlite")
        server.drop(self.database)
        server.sqlsrv._admin(f"CREATE DATABASE [{self.database}];")  # noqa: SLF001
        server.sqlsrv._admin(f"ALTER DATABASE [{self.database}] SET ALLOW_SNAPSHOT_ISOLATION ON;")  # noqa: SLF001
        self.run("CREATE TABLE dbo.queues (queue_id INT, queue_name NVARCHAR(40), sl_seconds INT)",
                 "INSERT INTO dbo.queues VALUES " + ",".join(f"({a},N'{b}',{c})" for a, b, c in QUEUES),
                 "CREATE TABLE dbo.calls (call_id INT NOT NULL PRIMARY KEY, call_date DATE, queue_id INT, talk_sec INT)",
                 "INSERT INTO dbo.calls VALUES " + ",".join(f"({a},'{b}',{c},{d})" for a, b, c, d in CALLS))
        server.give_read(self.database)

    def sources(self):
        from autorag.engine.sql_connector import ReadOnlySqlConnector

        sqlsrv = self.server.sqlsrv
        catalog = tuple(str(t) for t in self.svc.engine_setting("discovery_catalog", "sqlserver_tables"))

        def connect(allowed):
            return ReadOnlySqlConnector.for_sql_server(
                host=sqlsrv.HOST, database=self.database, username=sqlsrv.READER,
                password=sqlsrv.PASSWORDS[sqlsrv.READER], allowed_tables=list(allowed), port=sqlsrv.PORT,
                tls_cafile=sqlsrv.CA, expected_hostname="localhost", config_service=self.svc,
                audit_store=self.audit, egress_guard=self.egress)

        return [KnowledgeSource("shop", connect, catalog_tables=catalog,
                                network=self.egress.socket_guard.intercept_sockets)]

    def run(self, *statements: str) -> None:
        for statement in statements:
            self.server.sqlsrv._admin(statement, self.database)  # noqa: SLF001

    def add_site(self) -> None:
        self.run("ALTER TABLE dbo.queues ADD site_name NVARCHAR(100)", "UPDATE dbo.queues SET site_name=N'Harbour'")

    def drop_site(self) -> None:
        self.run("ALTER TABLE dbo.queues DROP COLUMN site_name")

    def talk_as_text(self) -> None:
        self.run("ALTER TABLE dbo.calls ALTER COLUMN talk_sec NVARCHAR(12)")


class Shop(Chain):
    """Connect, Build, answer, publish; `update`, `publish` and the answers are the daily update's own proof's."""

    def __init__(self, folder: Path, *before: str) -> None:
        """`before`: statements run on the source before the first Build; {t} is the schema."""
        self.case = unittest.TestCase()
        self.data = folder / "data"
        extra = {}
        if SQL_SERVER:
            extra["proof_override_path"] = Path(__file__).resolve().parents[1] / "proofs" / "live_sql_proof_overrides.yaml"
        self.svc = ConfigService(user_config_path=folder / "settings.yaml", **extra)
        self.egress = EgressGuard.from_config(self.svc.load(), config_service=self.svc,
                                              audit_db_path=folder / "egress.sqlite",
                                              last_block_path=folder / "block.json")
        self.world = (ServerSource if SQL_SERVER else FileSource)(folder, self.svc, self.egress)
        self.store = KnowledgeStore(replace(StoreSettings.from_config(self.svc), store_folder=str(folder / "store")))
        self.audit = AuditStore(folder / "audit.sqlite")
        self.served = None
        self.run(*before)
        made = bp.build(self.world.sources(), svc=self.svc, data=self.data)
        self.service = BuildReviewService(self.data, svc=self.svc)
        self.service.publisher = self.publish
        bp.answer_on_the_pages(self.service, made)
        assert self.service.finish("admin") == "saved"
        assert self.service.publish("admin") == "saved"
        self.service.served = lambda: str((layer_publish.served_record(self.store) or {}).get("map", ""))

    def run(self, *statements: str) -> None:
        for statement in statements:
            self.world.run(statement.format(t="dbo." if SQL_SERVER else ""))

    def confirm_the_figures(self) -> None:
        source, shown = self.served
        self.auth = tr._auth(self.case)  # noqa: SLF001
        self.auth.grant_resource("analyst", [source.source_id])
        bp.confirm_figures(self.store, source.source_id, shown)

    def totals(self) -> tuple[int, int]:
        """(calls, talk seconds) of 2025 as the chat's engine answers them from the published layer."""
        source, shown = self.served
        engine = app_main.build_source_components(
            source, store=self.store, config=shown.load(), config_service=shown, pack={}, egress=self.egress,
            audit=self.audit, gate=af.make_gate(shown, AuthPolicySource(self.auth)), auth=self.auth)[0]
        renamed = bp.Renamed(engine, build_run.approve(self.data, self.svc)[2].table_name, {})
        year = (dt.date(2025, 1, 1), dt.date(2026, 1, 1))
        return tuple(int(tw.ask(renamed, published._plan(operation, column, year))[0][1])  # noqa: SLF001
                     for operation, column in ((gm.ROWS, "calls"), (gm.OP_SUM, "talk_sec")))

    def daily_run(self) -> rw.Update:
        """As the update service runs it for every trigger: by hand, daily and weekly."""
        updates = rw.LayerUpdates(self.data, svc=self.svc, store=self.store, sources=self.world.sources,
                                  adapter=Scripted, publish=self.publish, audit=self.audit)
        with pytest.MonkeyPatch.context() as patched:
            patched.setattr(build_layer, "package_snapshot", bp.opening)
            made = updates.run(lambda: False)
        print(f"run: {made.result} {made.key} {dict(made.values)}", flush=True)
        return made

    def review(self) -> BuildReviewService:
        """The pages as after a restart of the app."""
        service = BuildReviewService(self.data, svc=self.svc)
        service.publisher, service.served = self.publish, self.service.served
        return service

    def open_questions(self) -> list:
        service = self.review()
        _journal, questions, states, _answers = service._load()  # noqa: SLF001
        found = [q for q in questions if states[q.id] == "open"]
        if found:  # the admin is shown them, with their count, although the data is published
            shown = service.overview()
            assert (shown["screen"], shown["left"]) == ("question", len(found)), shown
        return found

    def answer_and_publish(self) -> None:
        """The admin comes later: answers, finishes, publishes. Nothing is read from the source."""
        copy = build_run.file_of(self.data, self.svc, "copy_file").stat().st_mtime_ns
        self.answer_the_questions()
        assert self.service.finish("admin") == "saved"
        assert self.service.publish("admin") == "saved"
        assert build_run.file_of(self.data, self.svc, "copy_file").stat().st_mtime_ns == copy

    def links(self) -> dict[str, list[str]]:
        maps = build_run.approve_all(self.data, self.svc)[2]
        return {rule.target: [c.name for c in rule.columns] for one in maps for rule in one.lookups}

    def offered(self) -> set[str]:
        """The columns of the prepared file: what the Publish writes its tables from."""
        with closing(sqlite3.connect(build_run.file_of(self.data, self.svc, "ready_file"))) as db:
            return {r[0] for r in db.execute("SELECT column_name FROM copy_layout")}

    def confirmed(self) -> set[str]:
        return set(json.loads((self.data / rw.BASE_INFO).read_text(encoding="utf-8")).get("confirmed", ()))

    def settle(self) -> rw.Update:
        """One update; what the Build asks about the new layout is answered. Never a question about deleted rows."""
        made = self.update()
        if made.result == "waiting":
            self.answer_the_questions()
            made = self.update()
        assert made.result == "published", made
        return made

    def queues(self) -> tuple[dict[str, str], list[tuple], int]:
        """({column: how it is stored}, the rows of the published copy by column name, rows kept)."""
        with closing(sqlite3.connect(self.data / rw.BASE)) as db:
            table = next(t for t, n in db.execute("SELECT table_id,source_name FROM copy_tables") if n.endswith("queues"))
            held = db.execute("SELECT column_name,storage_kind,physical_table,physical_column FROM copy_layout "
                              "WHERE table_id=? ORDER BY column_name", (table,)).fetchall()
            rows = db.execute(f"SELECT {','.join(h[3] for h in held)} FROM {held[0][2]}").fetchall()
            kept = db.execute("SELECT COUNT(*) FROM copy_retained WHERE table_id=?", (table,)).fetchone()[0] if \
                db.execute("SELECT 1 FROM sqlite_master WHERE name='copy_retained'").fetchone() else 0
        return {h[0]: h[1] for h in held}, sorted(rows, key=str), kept


@pytest.fixture(scope="module")
def shop(tmp_path_factory):
    made = Shop(tmp_path_factory.mktemp("line3"))
    yield made
    made.case.doCleanups()


def test_1_an_added_column_is_named_and_deletes_nothing(shop):
    # a small list is no reason to close a column (layerfull ruling): it is stored as what it is
    assert shop.queues()[0] == {"queue_id": "int", "queue_name": "text", "sl_seconds": "int"}
    shop.world.add_site()
    made = shop.update()
    assert made.result in ("waiting", "published"), made
    assert any(name.endswith("queues.site_name") for name in shop.state()["held_columns"])
    if made.result == "waiting":
        shop.answer_the_questions()
        shop.settle()
    stored, rows, kept = shop.queues()
    assert "code" not in stored.values() and len(rows) == 4 and kept == 0


def test_2_changed_values_of_the_same_key_are_taken_over(shop):
    shop.world.run("UPDATE calls SET talk_sec=5000 WHERE call_id=5")
    shop.settle()
    with closing(sqlite3.connect(shop.data / rw.BASE)) as db:
        table, column = db.execute("SELECT physical_table,physical_column FROM copy_layout WHERE column_name='talk_sec'").fetchone()
        assert db.execute(f"SELECT COUNT(*),SUM({column}=5000) FROM {table}").fetchone() == (len(CALLS), 1)


def test_3_a_removed_column_deletes_nothing(shop):
    shop.world.drop_site()
    shop.settle()
    stored, rows, kept = shop.queues()
    assert set(stored) == {"queue_id", "queue_name", "sl_seconds"} and len(rows) == 4 and kept == 0


def test_4_a_changed_type_of_a_keyed_table_deletes_nothing(shop):
    shop.world.talk_as_text()
    shop.settle()


def test_5_a_deleted_row_is_still_asked_about_beside_an_added_column(shop):
    shop.world.add_site()
    shop.world.run("DELETE FROM queues WHERE queue_id=4")
    made = shop.update()
    assert (made.result, made.key, made.values["rows"]) == ("question", "UI-UPDATE-QUESTION-ROWS", 1), made


# ---- 3. what waits and what does not (line3-update2) -------------------------------------------------------------------------

NEW_ROWS = ("INSERT INTO {t}calls VALUES (9001,'2025-06-15',1,1000)", "INSERT INTO {t}calls VALUES (9002,'2025-06-16',2,1000)",
            "UPDATE {t}calls SET talk_sec=talk_sec+500 WHERE call_id=7")


@pytest.fixture
def make_shop(tmp_path):
    made: list[Shop] = []

    def make(*before: str) -> Shop:
        made.append(Shop(tmp_path, *before))
        return made[-1]

    yield make
    for one in made:
        one.case.doCleanups()


def test_new_column_rows_and_values_are_published_and_only_the_new_waits(make_shop):
    shop = make_shop()
    shop.confirm_the_figures()
    calls, talk = shop.totals()
    before = shop.confirmed()
    shop.world.add_site()
    shop.run(*NEW_ROWS)
    made = shop.update()  # "Update now"
    assert shop.totals() == (calls + 2, talk + 2500), made  # the published figure is the new one
    assert made.result == "published", made
    assert before <= shop.confirmed(), before - shop.confirmed()  # same ids, same definitions
    assert [q.kind for q in shop.open_questions()] == ["relationship"]
    # what was linked stays linked; only the new column waits
    assert shop.links() == {"queues": ["queue_name", "sl_seconds"]} and shop.state()["open_questions"] == 1
    said = update_pages._layer_part(SimpleNamespace(config=shop.svc), None, shop.state(), "t")  # noqa: SLF001
    assert f'href="{build_review_view.PATH}"' in said  # published, and the page still leads to the question
    assert "site_name" not in shop.offered()  # never offered to the chat while its question is open
    assert any(name.endswith("queues.site_name") for name in shop.state()["held_columns"])
    for number, ident in enumerate((9003, 9004), 1):  # the daily and the weekly run
        shop.run(f"INSERT INTO {{t}}calls VALUES ({ident},'2025-07-0{number}',1,100)")  # two equal lines would be asked about
        made = shop.daily_run()
        assert made.result == "published", made
        assert shop.totals() == (calls + 2 + number, talk + 2500 + 100 * number)
        assert len(shop.open_questions()) == 1
    assert shop.update().result == "unchanged" and len(shop.open_questions()) == 1
    shop.answer_and_publish()
    assert shop.links() == {"queues": ["queue_name", "sl_seconds", "site_name"]} and "site_name" in shop.offered()
    assert not shop.open_questions() and shop.state()["open_questions"] == 0
    assert not any(name.endswith("site_name") for name in build_run.held_columns(shop.data).values())
    assert before <= shop.confirmed() and shop.totals() == (calls + 4, talk + 2700)


@pytest.mark.skipif(bool(SQL_SERVER), reason="a new table of a SQL Server is read only after the admin chose it")
def test_a_new_table_that_is_asked_about_waits_and_the_rest_is_published(make_shop):
    shop = make_shop()
    shop.confirm_the_figures()
    calls, talk = shop.totals()
    before = shop.confirmed()

    def offered_tables() -> set[str]:
        return {name for _id, name, role, _why in build_run.used_tables(shop.data, shop.svc) if role != "left"}

    shop.run("CREATE TABLE surveys (survey_id INTEGER PRIMARY KEY, survey_date DATE, queue_id INTEGER, score INTEGER)",
             "INSERT INTO surveys VALUES " + ",".join(f"({n},'2025-0{1 + n % 9}-1{n % 9}',{1 + n % 4},{n % 5})"
                                                     for n in range(1, 60)), *NEW_ROWS)
    made = shop.daily_run()
    assert made.result == "published", made
    assert shop.totals() == (calls + 2, talk + 2500) and before <= shop.confirmed()
    assert offered_tables() == {"calls", "queues"}
    assert shop.state()["open_questions"] > 0
    shop.run("INSERT INTO calls VALUES (9003,'2025-07-01',1,100)")
    assert shop.daily_run().result == "published" and offered_tables() == {"calls", "queues"}  # still, the next time
    shop.answer_and_publish()
    assert "surveys" in offered_tables() and shop.state()["open_questions"] == 0


def test_a_confirmed_link_stays_when_its_list_gets_a_column_and_holds_when_it_loses_one(make_shop):
    shop = make_shop("ALTER TABLE {t}queues ADD site_name NVARCHAR(100)", "UPDATE {t}queues SET site_name='Harbour'")
    assert shop.links() == {"queues": ["queue_name", "sl_seconds", "site_name"]}
    shop.confirm_the_figures()
    calls, talk = shop.totals()
    before = shop.confirmed()
    shop.run("ALTER TABLE {t}queues ADD floor_name NVARCHAR(100)", "UPDATE {t}queues SET floor_name='North'", *NEW_ROWS)
    made = shop.daily_run()
    assert made.result == "published", made
    assert shop.totals() == (calls + 2, talk + 2500)
    assert shop.links() == {"queues": ["queue_name", "sl_seconds", "site_name"]}
    assert before <= shop.confirmed(), before - shop.confirmed()
    assert [q.kind for q in shop.open_questions()] == ["relationship"]
    assert any(name.endswith("floor_name") for name in build_run.held_columns(shop.data).values())
    shop.answer_and_publish()
    assert shop.links() == {"queues": ["queue_name", "sl_seconds", "site_name", "floor_name"]}
    shop.run("ALTER TABLE {t}queues DROP COLUMN site_name")  # a confirmed link loses a column
    shown = shop.totals()
    shop.run("INSERT INTO {t}calls VALUES (9009,'2025-08-01',1,100)")
    made = shop.daily_run()
    assert made.result == "waiting" and shop.totals() == shown, made
    assert shop.daily_run().result == "waiting" and shop.totals() == shown  # and stays held


def test_a_removed_column_a_confirmed_figure_needs_holds(make_shop):
    shop = make_shop()
    shop.confirm_the_figures()
    shown = shop.totals()
    shop.run("ALTER TABLE {t}calls DROP COLUMN talk_sec")
    made = shop.update()
    assert made.result == "waiting" and shop.totals() == shown, made
    assert shop.review().overview()["screen"] != "ready"  # nothing of it was prepared for the Publish button


CODES = ("ALTER TABLE {t}calls ADD res NVARCHAR(4)",
         "UPDATE {t}calls SET res=CASE WHEN call_id%3=0 THEN 'N' ELSE 'Y' END")


def test_a_new_code_of_an_unnamed_column_does_not_hold(make_shop):
    shop = make_shop(*CODES)
    shop.confirm_the_figures()
    calls, talk = shop.totals()
    before = shop.confirmed()
    shop.run("INSERT INTO {t}calls VALUES (9001,'2025-06-15',1,1000,'X')")
    made = shop.update()
    assert made.result == "published", made
    assert shop.totals() == (calls + 1, talk + 1000) and before <= shop.confirmed()
    assert [q.kind for q in shop.open_questions()] == ["codes"]


def test_a_new_code_of_a_column_with_confirmed_meanings_holds(make_shop):
    shop = make_shop(*CODES)
    service = shop.service
    journal = service.journal()
    question = next(q for q in service._load()[1] if q.kind == "codes")  # noqa: SLF001
    said = json.dumps({"codes": {"N": "not solved", "Y": "solved"}})
    journal.submit_answer(question.id, question.proposal_hash, "admin", said, "other", confirmed_hash=sha256_hex(said),
                          replace=True)
    assert service.finish("admin") == "saved" and service.publish("admin") == "saved"
    shop.confirm_the_figures()
    shown = shop.totals()
    shop.run("INSERT INTO {t}calls VALUES (9001,'2025-06-15',1,1000,'X')")
    made = shop.update()
    assert made.result == "waiting" and shop.totals() == shown, made


@pytest.mark.parametrize("changed", ("unit", "meaning", "key", "link", "gone"))
def test_a_changed_confirmed_thing_is_told_by_its_id(shop_maps, changed):
    """What the publish waits for: any confirmed thing that is not there as it was."""
    maps = shop_maps
    before = rw.confirmed_things(maps)
    one = maps[0]
    group = one.map.group
    column = next(c for c in group.columns if c.decision.state == "approved")
    if changed in ("unit", "meaning", "gone"):
        columns = tuple(c for c in group.columns if c is not column) if changed == "gone" else tuple(
            c.model_copy(update={changed: "other"}) if c is column else c for c in group.columns)
        group = group.model_copy(update={"columns": columns})
    elif changed == "key":
        group = group.model_copy(update={"identity": group.identity.model_copy(
            update={"canonical_key_ids": ("another column",)})})
    new = replace(one, map=one.map.model_copy(update={"group": group}),
                  lookups=() if changed == "link" else one.lookups)
    assert not before <= rw.confirmed_things([new, *maps[1:]])
    assert before <= rw.confirmed_things(maps)


def test_the_update_pages_link_to_the_questions_is_a_page_the_app_has():
    """The second fault of walk 53050020110: "Answer the questions" led to /admin/build, which is no page."""
    assert update_pages._open_at({"status": "waiting"}) == build_review_view.PATH == "/admin/build-review"  # noqa: SLF001


@pytest.fixture(scope="module")
def shop_maps(tmp_path_factory):
    made = Shop(tmp_path_factory.mktemp("line3_maps"), "ALTER TABLE {t}queues ADD site_name NVARCHAR(100)",
                "UPDATE {t}queues SET site_name='Harbour'")
    yield build_run.approve_all(made.data, made.svc)[2]
    made.case.doCleanups()


# ---- 2. made copies ---------------------------------------------------------------------------------------------------------

def _copy(path: Path, columns: tuple[CopyColumn, ...], rows: list[dict[str, object]]) -> Path:
    table_id = "queue"
    template = CopyTable(
        table_id=table_id, schema_hash="a" * 64, source_column_ids=tuple(c.id for c in columns),
        canonical_column_ids=(), group_id=None, map_hash=None,
        counts=Counts(source=0, accepted=0, superseded=0, rejected=0, excluded=0), rows_hash="a" * 64,
        coverage=Coverage(inventory_complete=True, inventory_hash="a" * 64, units=(), copy_complete=False,
                          schema_complete=True, profiles_complete=False, reasons=()),
        rights=Rights(policy_id="policy", revision="a" * 64, resource_ids=(table_id,), row_scope_id="rows",
                      allowed_roles=("admin",), deny_roles=(), admin_only=False), data_time_id="time")
    with CopyBuilder(path, batch_size=10, largest_copy_bytes=100_000, max_sqlite_columns=20) as builder:
        writer = builder.table(table_id, columns=columns, copy_table_template=template)
        writer.add_mappings(rows)
        writer.close()
        builder.finish()
    return path


class _Settings:
    def engine_setting(self, section: str, key: str):
        return {"removed_percent_once": 5, "removed_percent_total": 10,
                "missing_rows": "mirror_source", "missing_rows_keeps_days": 0,
                "missing_rows_by_table": {}}[key]


def _compare(tmp_path, old_columns, old_rows, new_columns, new_rows, *, identity=("id",)):
    old = _copy(tmp_path / "old.sqlite", old_columns, old_rows)
    new = _copy(tmp_path / "new.sqlite", new_columns, new_rows)
    return compare_copies(old, new, {"identity": {"queue": list(identity)}, "date": {}}, _Settings(),
                          {"full": {"queue": len(old_rows)}, "removed": {}}, dt.date(2030, 1, 1), "read")


def test_added_source_column_is_layout_change_not_four_deleted_rows(tmp_path):
    old_columns = (CopyColumn("id", "id", "int"), CopyColumn("status", "status", "text"))
    new_columns = (*old_columns, CopyColumn("note", "note", "text"))
    old_rows = [{"id": i, "status": "open"} for i in range(4)]
    new_rows = [{**row, "note": "added"} for row in old_rows]
    changed, gone = _compare(tmp_path, old_columns, old_rows, new_columns, new_rows)
    assert changed == ["queue"]
    assert gone == {}


def test_same_key_with_changed_values_is_taken_over(tmp_path):
    columns = (CopyColumn("id", "id", "int"), CopyColumn("status", "status", "text"))
    old_rows = [{"id": i, "status": "old"} for i in range(4)]
    new_rows = [{"id": i, "status": "new"} for i in range(4)]
    changed, gone = _compare(tmp_path, columns, old_rows, columns, new_rows)
    assert changed == ["queue"]
    assert gone == {}
    with closing(sqlite3.connect(tmp_path / "new.sqlite")) as db:
        assert db.execute("SELECT c2 FROM t1 ORDER BY c1").fetchall() == [("new",)] * 4


def test_genuinely_deleted_key_still_asks(tmp_path):
    columns = (CopyColumn("id", "id", "int"), CopyColumn("status", "status", "text"))
    rows = [{"id": i, "status": "open"} for i in range(4)]
    old = _copy(tmp_path / "old.sqlite", columns, rows)
    new = _copy(tmp_path / "new.sqlite", columns, rows[1:])
    try:
        compare_copies(old, new, {"identity": {"queue": ["id"]}, "date": {}}, _Settings(),
                       {"full": {"queue": 4}, "removed": {}}, dt.date(2030, 1, 1), "read")
    except UpdateStopped as stopped:
        assert (stopped.result, stopped.key, stopped.values["rows"]) == (
            "question", "UI-UPDATE-QUESTION-ROWS", 1)
    else:
        raise AssertionError("a missing key must still be asked about")


def test_keyless_table_only_proves_row_value_multiplicity(tmp_path):
    columns = (CopyColumn("status", "status", "text"),)
    rows = [{"status": "open"}, {"status": "open"}, {"status": "closed"}]
    changed, gone = _compare(tmp_path, columns, rows, columns, rows, identity=())
    assert changed == [] and gone == {}


def test_keyless_table_still_asks_when_a_prior_row_value_disappears(tmp_path):
    columns = (CopyColumn("status", "status", "text"),)
    rows = [{"status": "open"}, {"status": "open"}, {"status": "closed"}]
    old = _copy(tmp_path / "old.sqlite", columns, rows)
    new = _copy(tmp_path / "new.sqlite", columns, rows[1:])
    try:
        compare_copies(old, new, {"identity": {}, "date": {}}, _Settings(),
                       {"full": {"queue": 3}, "removed": {}}, dt.date(2030, 1, 1), "read")
    except UpdateStopped as stopped:
        assert (stopped.result, stopped.key, stopped.values["rows"]) == (
            "question", "UI-UPDATE-QUESTION-ROWS", 1)
    else:
        raise AssertionError("without a key, a missing row value still needs admin review")


def test_removed_column_and_changed_type_remain_layout_changes_without_false_deletion(tmp_path):
    old_columns = (CopyColumn("id", "id", "int"), CopyColumn("status", "status", "text"))
    old_rows = [{"id": i, "status": "open"} for i in range(4)]
    removed, removed_gone = _compare(tmp_path, old_columns, old_rows,
                                     (old_columns[0],), [{"id": i} for i in range(4)])
    assert removed == ["queue"] and removed_gone == {}

    typed_old = (CopyColumn("id", "id", "int"), CopyColumn("status", "status", "text"))
    typed_new = (CopyColumn("id", "id", "int"), CopyColumn("status", "status", "int"))
    typed_rows = [{"id": i, "status": "1"} for i in range(4)]
    typed_rows_new = [{"id": i, "status": 1} for i in range(4)]
    changed, changed_gone = _compare(tmp_path, typed_old, typed_rows, typed_new, typed_rows_new)
    assert changed == ["queue"] and changed_gone == {}


class _Vault(dict):
    set = dict.__setitem__


@pytest.fixture
def vault(monkeypatch):
    monkeypatch.setattr(private_codes, "_vault", _Vault())


@pytest.mark.parametrize("closing_it", (True, False))
def test_a_kept_row_never_puts_a_value_into_a_code_column(tmp_path, vault, closing_it):
    """The admin answers "only cleaned up" while a column turns private, or public: the kept row follows the new column."""
    clear = CopyColumn("name", "name", "text")
    coded = CopyColumn("name", "name", "text", private=True, coded=True)
    ident = CopyColumn("id", "id", "int")
    rows = [{"id": i, "name": f"Queue {i}"} for i in range(4)]
    old = _copy(tmp_path / "old.sqlite", (ident, clear if closing_it else coded), rows)
    new = _copy(tmp_path / "new.sqlite", (ident, coded if closing_it else clear), rows[1:])
    seen: dict[str, str] = {}
    shown = _copy(tmp_path / "shown.sqlite", (ident, coded if closing_it else clear), rows[1:])
    with pytest.raises(UpdateStopped):  # the question the admin answers
        compare_copies(old, shown, {"identity": {}, "date": {}}, _Settings(), {"full": {"queue": 4}},
                       dt.date(2030, 1, 1), "read", seen=seen)
    changed, gone = compare_copies(old, new, {"identity": {}, "date": {}}, _Settings(),
                                   {"answer": "kept", "consent": {t: [c, "kept"] for t, c in seen.items()},
                                    "full": {"queue": 4}}, dt.date(2030, 1, 1), "read")
    assert changed == ["queue"] and gone == {}
    with closing(sqlite3.connect(new)) as db:
        kept = db.execute("SELECT c2 FROM t1 WHERE row_ordinal IN (SELECT row_ordinal FROM copy_retained)").fetchall()
    assert kept == [(private_codes.code(private_codes.key(), "Queue 0") if closing_it else None,)]
