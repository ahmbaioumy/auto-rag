"""The daily update of the published layer (`refresh_wire.update_layer`).

1. The guard for rows that vanish at the source, on small made copies.
2. The proof: the app's Build and Publish, then one update after another on the invented call months (SQLite files, or SQL
   Server when CORE_REFRESH_SQLSERVER is set). After each one the published answers equal a calculation made here from the
   source itself, or the old layer answers as before and one question (or one sentence) stands there.
3. Time and memory for about CORE_REFRESH_ROWS rows with 1 % changed, on a second topic."""
from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import os
import shutil
import sqlite3
import sys
import time
import traceback
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from autorag import app_main
from autorag.engine import answer_factory as af
from autorag.engine import build_layer
from autorag.engine import build_run
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_layer as kl
from autorag.engine import topic_answers
from autorag.engine import layer_publish
from autorag.engine import refresh_wire as rw
from autorag.engine.build_contract import Choice, ChoiceEffect, DecimalValue, Question, QuestionScope
from autorag.engine.source_package import Evidence, Locator
from autorag.engine.audit import AuditStore
from autorag.engine.build_review_service import BuildReviewService
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_build import KnowledgeSource
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.engine.rights import AuthPolicySource
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_build_publish as bp
from autorag.tests import test_topic_publish as published
from autorag.tests import topic_calls as tc
from autorag.tests import topic_world as tw
from autorag.tests.test_build_layer import Scripted

SIZE = int(os.environ.get("CORE_MAP_SIZE", "100"))
SQL_SERVER = bool(os.environ.get("CORE_REFRESH_SQLSERVER"))
START = dt.date(2024, 1, 1)
if not SQL_SERVER:  # the SQL Server proof needs the real socket; the app's own egress guard still stands
    setUpModule = tr.setUpModule  # noqa: N816
    tearDownModule = tr.tearDownModule  # noqa: N816


# ---- 1. rows that vanish, on made copies -----------------------------------------------------------------------------------

def made_copy(path: Path, tables: dict[str, list[tuple]]) -> Path:
    """A copy as copy_writer lays it out: every table has the columns id, day, amount."""
    path.unlink(missing_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE copy_tables(table_id TEXT PRIMARY KEY,source_name TEXT,rows INTEGER,rows_hash TEXT,"
                   "consistency_basis TEXT,copy_complete INTEGER)")
        db.execute("CREATE TABLE copy_layout(table_id TEXT,part_index INTEGER,physical_table TEXT,column_id TEXT,"
                   "column_name TEXT,column_ordinal INTEGER,physical_column TEXT,storage_kind TEXT,scale INTEGER)")
        for number, (name, rows) in enumerate(tables.items(), 1):
            db.execute(f"CREATE TABLE t{number}(row_ordinal INTEGER PRIMARY KEY,c1 INTEGER,c2 TEXT,c3 INTEGER)")
            db.executemany(f"INSERT INTO t{number} VALUES(?,?,?,?)", ((i, *row) for i, row in enumerate(rows, 1)))
            db.execute("INSERT INTO copy_tables VALUES(?,?,?,'','',1)", (name, f"main.{name}", len(rows)))
            db.executemany("INSERT INTO copy_layout VALUES(?,1,?,?,?,?,?,'int',NULL)",
                           [(name, f"t{number}", f"{name}.{column}", column, place, f"c{place}")
                            for place, column in enumerate(("id", "day", "amount"), 1)])
    return path


def info_of(*tables: str, identity: bool = True) -> dict:
    return {"identity": {t: [f"{t}.id"] for t in tables} if identity else {},
            "date": {t: f"{t}.day" for t in tables}}


def rows_in(path: Path, number: int = 1) -> list[tuple]:
    with closing(sqlite3.connect(path)) as db:
        return db.execute(f"SELECT c1,c2,c3 FROM t{number} ORDER BY c1,c3").fetchall()


def row(ident: int, day: dt.date = START, amount: int = 1) -> tuple:
    return ident, day.isoformat(), amount


class Vanished:
    """Updates one after another over made copies, the state kept as remember_published keeps it."""

    def __init__(self, folder: Path, svc: ConfigService, first: dict, info: dict) -> None:
        self.folder, self.svc, self.info = folder, svc, info
        self.base, self.new = made_copy(folder / "base.sqlite", first), folder / "new.sqlite"
        self.state: dict = {"full": {name: len(rows) for name, rows in first.items()}, "removed": {}}

    def update(self, tables: dict, answer: str = "") -> list[str]:
        made_copy(self.new, tables)
        consent = {}
        if answer:  # as on the page: the question is shown first, and the answer is about that comparison
            seen: dict[str, str] = {}
            shown = made_copy(self.folder / "shown.sqlite", tables)
            with contextlib.suppress(rw.UpdateStopped):
                rw.compare_copies(self.base, shown, self.info, self.svc, self.state, dt.date(2030, 1, 1), "read",
                                  seen=seen)
            consent = {table: [check, answer] for table, check in seen.items()}
        changed, gone = rw.compare_copies(self.base, self.new, self.info, self.svc,
                                          {**self.state, "answer": answer, "consent": consent},
                                          dt.date(2030, 1, 1), "read")
        for name, count in gone.items():
            self.state["removed"][name] = self.state["removed"].get(name, 0) + count
        if answer:
            self.state = {"full": {}, "removed": {}}
        shutil.copyfile(self.new, self.base)
        return changed


def settings_with(folder: Path, **update) -> ConfigService:
    svc = ConfigService.for_settings_file(folder / "settings.yaml")
    read = svc.engine_setting
    svc.engine_setting = lambda section, key: (update[key] if section == "update" and key in update
                                               else read(section, key))
    return svc


def test_a_rolling_window_of_60_days_over_200_days_keeps_the_history(tmp_path):
    svc = settings_with(tmp_path, missing_rows="retain_history", missing_rows_keeps_days=60)
    held = lambda last: {"s": [row(n, START + dt.timedelta(n), n) for n in range(max(0, last - 59), last + 1)]}  # noqa: E731
    chain = Vanished(tmp_path, svc, held(0), info_of("s"))
    for day in range(1, 201):
        chain.update(held(day))
        assert rows_in(chain.base) == [row(n, START + dt.timedelta(n), n) for n in range(day + 1)], day
    assert len(rw_only(chain.base)) == 201 - 60
    assert chain.update(held(200)) == []  # nothing new at the source: nothing changed, though the layer holds more


def rw_only(copy: Path) -> list:
    with closing(sqlite3.connect(copy)) as db:
        return db.execute("SELECT * FROM copy_retained").fetchall()


def asked(call) -> dict:
    with pytest.raises(rw.UpdateStopped) as stopped:
        call()
    assert stopped.value.result == "question", stopped.value.key
    return stopped.value.values


@pytest.mark.parametrize("identity", [True, False])
def test_four_percent_again_and_again_stops_at_the_second(tmp_path, identity):
    rows = [row(n) for n in range(1000)]
    chain = Vanished(tmp_path, settings_with(tmp_path), {"s": rows}, info_of("s", identity=identity))
    assert chain.update({"s": rows[40:]}) == ["main.s"]
    assert asked(lambda: chain.update({"s": rows[80:]}))["rows"] == 40


@pytest.mark.parametrize("identity", [True, False])
def test_replaced_rows_with_an_equal_number_are_counted_as_gone(tmp_path, identity):
    rows = [row(n) for n in range(100)]
    chain = Vanished(tmp_path, settings_with(tmp_path), {"s": rows}, info_of("s", identity=identity))
    assert asked(lambda: chain.update({"s": rows[10:] + [row(n) for n in range(500, 510)]}))["rows"] == 10


def test_corrections_of_present_rows_count_and_a_small_whole_month_is_asked(tmp_path):
    rows = [row(n) for n in range(200)] + [row(900, dt.date(2024, 2, 1))]
    chain = Vanished(tmp_path, settings_with(tmp_path), {"s": rows}, info_of("s"))
    corrected = [row(n, amount=2) for n in range(100)] + rows[100:]
    assert chain.update({"s": corrected}) == ["main.s"] and rows_in(chain.base) == sorted(corrected)
    assert asked(lambda: chain.update({"s": corrected[:-1]}))["period"] == "2024-02"
    assert chain.update({"s": corrected[:-1]}, answer=rw.DELETED) == ["main.s"]
    assert rows_in(chain.base) == sorted(corrected[:-1])


def test_cleaned_up_at_the_source_is_kept_and_stays_kept(tmp_path):
    rows = [row(n) for n in range(100)]
    chain = Vanished(tmp_path, settings_with(tmp_path), {"s": rows}, info_of("s"))
    chain.update({"s": rows[20:]}, answer=rw.KEPT)
    assert rows_in(chain.base) == rows
    assert chain.update({"s": rows[20:] + [row(100)]}) == ["main.s"]
    assert rows_in(chain.base) == rows + [row(100)]
    assert chain.update({"s": rows[20:] + [row(100)]}) == []


def manual_build(chain, fresh: Path, **choice) -> int:
    """`keep_published_rows` over the copies of `chain`, laid out as a data folder."""
    root = chain.folder / "manual_root"
    root.mkdir(exist_ok=True)
    shutil.copyfile(chain.base, root / rw.BASE)
    rw._write_json(root / rw.BASE_INFO, chain.info)  # noqa: SLF001
    rw._write_json(root / rw.STATE, chain.state)  # noqa: SLF001
    return rw.keep_published_rows(root, fresh, (), chain.svc, **choice)


def test_a_table_left_out_of_a_manual_build_keeps_its_kept_rows_until_confirmed(tmp_path):
    rows = [row(n) for n in range(100)]
    chain = Vanished(tmp_path, settings_with(tmp_path), {"s": rows, "t": rows}, info_of("s", "t"))
    chain.update({"s": rows[20:], "t": rows}, answer=rw.KEPT)
    fresh = made_copy(tmp_path / "without-s.sqlite", {"t": rows})
    with pytest.raises(rw.UpdateStopped) as stopped:
        manual_build(chain, fresh)
    assert stopped.value.key == "UI-SOURCE-BUILD-KEPT-TABLE"


def test_manual_build_carries_rows_already_kept_by_the_update(tmp_path):
    rows = [row(n) for n in range(100)]
    chain = Vanished(tmp_path, settings_with(tmp_path), {"s": rows}, info_of("s"))
    chain.update({"s": rows[20:]}, answer=rw.KEPT)
    fresh = made_copy(tmp_path / "manual.sqlite", {"s": rows[20:] + [row(100)]})
    assert manual_build(chain, fresh) == 20
    assert rows_in(fresh) == rows + [row(100)]
    assert len(rw_only(fresh)) == 20


def test_manual_build_drops_kept_rows_only_when_drop_is_confirmed(tmp_path):
    rows = [row(n) for n in range(100)]
    chain = Vanished(tmp_path, settings_with(tmp_path), {"s": rows}, info_of("s"))
    chain.update({"s": rows[20:]}, answer=rw.KEPT)
    fresh = made_copy(tmp_path / "manual-drop.sqlite", {"s": rows[20:]})
    assert manual_build(chain, fresh, drop_kept=True) == 0
    assert rows_in(fresh) == rows[20:]
    assert rw_only(fresh) == []


def test_document_question_carries_across_a_new_month_only_when_document_and_values_match():
    def question(subjects, document_text="Same approved wording"):
        evidence = Evidence(content_id="document-passage", content_hash=hashlib.sha256(document_text.encode()).hexdigest(),
                            locator=Locator(uri="guide.pdf", page=1, sheet=None, region=None, row=None, column=None,
                                            start=None, end=None, selector=None), quote=document_text)
        return Question(id="q:unit:document", kind="unit", proposal_hash="a" * 64, subject_ids=tuple(subjects),
                        scope=QuestionScope(subject_ids=tuple(subjects), period_start=None, period_end=None),
                        choices=(Choice(id="same", label="Same", consequence="Same", effect=ChoiceEffect(
                            kind="set_unit", target_ids=tuple(subjects), values=(DecimalValue(kind="decimal", value="1"),))),),
                        evidence=(evidence,), dependencies=(), wording="What does the document mean?", state="open")

    old = question(("column-old",))
    new_month = question(("column-old", "column-new"))
    changed_document = question(("column-old", "column-new"), document_text="Changed approved wording")
    assert rw._meaning(old) == rw._meaning(new_month, {"column-new"})
    assert rw._meaning(old) != rw._meaning(changed_document, {"column-new"})


def test_a_delivery_that_vanished_and_a_table_that_is_missing(tmp_path):
    rows = [row(n) for n in range(100)] + [row(5, amount=9)]  # 5 was delivered twice
    chain = Vanished(tmp_path, settings_with(tmp_path), {"s": rows}, info_of("s"))
    assert asked(lambda: chain.update({"s": rows[:-1]}))["rows"] == 1
    with pytest.raises(rw.UpdateStopped) as stopped:
        chain.update({"other": rows}, answer=rw.DELETED)
    assert (stopped.value.result, stopped.value.key) == ("failed", "UI-UPDATE-TABLE-MISSING")


def test_a_short_window_at_the_first_look(tmp_path):
    today = dt.date(2030, 3, 1)
    recent = made_copy(tmp_path / "w.sqlite", {"s": [row(n, today - dt.timedelta(n % 60)) for n in range(300)]})
    old = made_copy(tmp_path / "o.sqlite", {"s": [row(n, today - dt.timedelta(n)) for n in range(300)]})
    assert rw.looks_like_window(recent, info_of("s"), 100, today) == 60
    assert rw.looks_like_window(old, info_of("s"), 100, today) == 0


# ---- 2. the proof on the call months ------------------------------------------------------------------------------------------

class Sources:
    """The two call databases as SQLite files; `run` changes one the way a source system would."""

    q = "{}"  # how a table is named in SQL
    cat = "||"

    def __init__(self, folder: Path, svc: ConfigService, egress) -> None:
        self.files, self.svc, self.egress = tc.sources(folder / "sources", SIZE), svc, egress
        self.names = sorted(self.files)

    def sources(self):
        return [layer_publish.reading(name, lambda path=path: path, self.svc, None, self.egress)
                for name, path in self.files.items()]

    def run(self, database: str, *statements: str) -> None:
        with closing(sqlite3.connect(self.files[database])) as db, db:
            for statement in statements:
                db.execute(statement)

    def ask(self, database: str, sql: str) -> list:
        with closing(sqlite3.connect(self.files[database])) as db:
            return [tuple(r) for r in db.execute(sql).fetchall()]

    def columns(self, database: str, table: str) -> list[str]:
        return [r[1] for r in self.ask(database, f"PRAGMA table_info({table})")]

    def month_tables(self, database: str) -> list[str]:
        return sorted(r[0] for r in self.ask(database, "SELECT name FROM sqlite_master WHERE type='table' "
                                                       "AND name LIKE 'calls\\_2%' ESCAPE '\\'"))

    def new_month(self, database: str, table: str, like: str) -> None:
        made = self.ask(database, f"SELECT sql FROM sqlite_master WHERE name='{like}'")[0][0]
        self.run(database, made.replace(like, table))

    def date_later(self, column: str) -> str:
        return f"date({column},'+2 months')"


class ServerSources(Sources):
    """The same databases on the runner's SQL Server, read by the app's own connector."""

    q = "calls.{}"
    cat = "+"

    def __init__(self, folder: Path, svc: ConfigService, egress) -> None:
        from scripts.coredata import make_data, sqlserver_check as server

        self.server, self.svc, self.egress = server, svc, egress
        egress.allow_loopback_port(server.sqlsrv.PORT)
        built = make_data.build(folder / "sources", calls_per_month=SIZE)
        self.names = sorted(o["database"] for o in built["outputs"])
        self.audit = AuditStore(folder / "server_audit.sqlite")
        self.tables = {o["database"]: [t["name"] for t in o["tables"]] for o in built["outputs"]}
        for output in built["outputs"]:
            server.drop(output["database"])
            server.sqlcmd(["-i", output["tsql"]])
            # the setting a company database needs so the tables are read as of one moment (off by default)
            server.sqlsrv._admin(f"ALTER DATABASE [{output['database']}] SET ALLOW_SNAPSHOT_ISOLATION ON;")  # noqa: SLF001
            server.give_read(output["database"])

    def sources(self):
        from autorag.engine.sql_connector import ReadOnlySqlConnector

        sqlsrv = self.server.sqlsrv
        catalog = tuple(str(t) for t in self.svc.engine_setting("discovery_catalog", "sqlserver_tables"))

        def source(database: str) -> KnowledgeSource:
            def connect(allowed):
                return ReadOnlySqlConnector.for_sql_server(
                    host=sqlsrv.HOST, database=database, username=sqlsrv.READER,
                    password=sqlsrv.PASSWORDS[sqlsrv.READER], allowed_tables=list(allowed), port=sqlsrv.PORT,
                    tls_cafile=sqlsrv.CA, expected_hostname="localhost", config_service=self.svc,
                    audit_store=self.audit, egress_guard=self.egress)

            return KnowledgeSource(database, connect, catalog_tables=catalog,
                                   network=self.egress.socket_guard.intercept_sockets)

        made = [source(name) for name in self.names]
        with made[0].network():
            status = made[0].connect(list(catalog)).test_connection()
        assert status.ok, (status.error_code, status.message, self.svc.load().get("sources.sql_server_enabled"))
        return made

    def run(self, database: str, *statements: str) -> None:
        for statement in statements:
            self.server.sqlsrv._admin(statement, database)  # noqa: SLF001

    def ask(self, database: str, sql: str) -> list:
        out = self.server.sqlcmd(["-d", database, "-h", "-1", "-W", "-s", "|", "-Q", "SET NOCOUNT ON; " + sql])
        return [tuple(None if v == "NULL" else v for v in line.split("|")) for line in out.splitlines() if line.strip()]

    def columns(self, database: str, table: str) -> list[str]:
        return [r[0] for r in self.ask(database, "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE "
                                                 f"TABLE_SCHEMA='calls' AND TABLE_NAME='{table}' ORDER BY ORDINAL_POSITION")]

    def month_tables(self, database: str) -> list[str]:
        return sorted(r[0] for r in self.ask(database, "SELECT name FROM sys.tables WHERE name LIKE 'calls[_]2%'"))

    def new_month(self, database: str, table: str, like: str) -> None:
        self.run(database, f"SELECT TOP 0 * INTO calls.{table} FROM calls.{like}",
                 f"ALTER TABLE calls.{table} ADD CONSTRAINT PK_{table} PRIMARY KEY (delivery_id)")

    def date_later(self, column: str) -> str:
        return f"DATEADD(month,2,{column})"


def independent(world, first: dt.date, after: dt.date) -> tuple[int, int]:
    """(calls, talk seconds) of the period from the source rows: one call counts once, however often it was delivered."""
    calls = talk = 0
    for database in world.names:
        parts = " UNION ALL ".join(
            f"SELECT call_id,CAST(talk_seconds AS BIGINT) AS t FROM {world.q.format(table)} "
            f"WHERE call_date>='{first.isoformat()}' AND call_date<'{after.isoformat()}'"
            for table in world.month_tables(database))
        count, total = world.ask(database, f"SELECT COUNT(*),SUM(t) FROM (SELECT call_id,MAX(t) AS t FROM ({parts}) u "
                                           "GROUP BY call_id) g")[0]
        calls, talk = calls + int(count), talk + int(total or 0)
    return calls, talk


class Chain:
    def __init__(self, folder: Path) -> None:
        self.case = unittest.TestCase()
        self.data = folder / "data"
        extra = {}
        if SQL_SERVER:
            extra["proof_override_path"] = Path(__file__).resolve().parents[1] / "proofs" / "live_sql_proof_overrides.yaml"
        self.svc = ConfigService(user_config_path=folder / "settings.yaml", **extra)
        self.egress = EgressGuard.from_config(self.svc.load(), config_service=self.svc,
                                              audit_db_path=folder / "egress.sqlite",
                                              last_block_path=folder / "block.json")
        self.world = (ServerSources if SQL_SERVER else Sources)(folder, self.svc, self.egress)
        self.store = KnowledgeStore(replace(StoreSettings.from_config(self.svc), store_folder=str(folder / "store")))
        self.audit = AuditStore(folder / "audit.sqlite")
        self.auth = tr._auth(self.case)  # noqa: SLF001
        self.served = None
        self.names: dict[str, str] = {}
        self.kept = [0, 0]  # calls and talk the layer keeps although the source dropped them
        made = bp.build(self.world.sources(), svc=self.svc, data=self.data)
        self.service = BuildReviewService(self.data, svc=self.svc)
        self.service.publisher = self.publish
        bp.answer_on_the_pages(self.service, made)
        assert self.service.finish("admin") == "saved"
        assert self.service.publish("admin") == "saved"
        source, shown = self.served
        self.auth.grant_resource("analyst", [source.source_id])
        bp.confirm_figures(self.store, source.source_id, shown)

    def publish(self, actor: str) -> None:
        try:
            self.served = layer_publish.publish_run(self.data, svc=self.svc, store=self.store, egress=self.egress,
                                                    actor=actor, audit=self.audit)
        except Exception:  # the pages log the kind only; the data here is invented
            traceback.print_exc()
            raise

    def update(self, *, sources=None, cancelled=lambda: False, adapter=None) -> rw.Update:
        adapter = adapter or Scripted()
        began = time.monotonic()
        with pytest.MonkeyPatch.context() as patched:
            patched.setattr(build_layer, "package_snapshot", bp.opening)
            made = rw.update_layer(self.data, svc=self.svc, sources=sources or self.world.sources, adapter=adapter,
                                   publish=self.publish, cancelled=cancelled, today=dt.date(2026, 3, 1))
        print(f"update: {made.result} {made.key} {dict(made.values)} built={made.built} calls={made.calls} "
              f"read={len(made.tables_read)} changed={len(made.tables_changed)} {time.monotonic() - began:.1f} s",
              flush=True)
        return made

    def answers(self, first: dt.date, after: dt.date) -> tuple[int, int]:
        source, shown = self.served
        gate = af.make_gate(shown, AuthPolicySource(self.auth))
        engine, _entry, _admin = app_main.build_source_components(
            source, store=self.store, config=shown.load(), config_service=shown, pack={}, egress=self.egress,
            audit=self.audit, gate=gate, auth=self.auth)
        _outcome, _packages, approved = build_run.approve(self.data, self.svc)
        renamed = bp.Renamed(engine, approved.table_name, self.names)
        got = []
        for operation, column in ((gm.ROWS, "calls"), (gm.OP_SUM, "talk_seconds")):
            rows = tw.ask(renamed, published._plan(operation, column, (first, after)))  # noqa: SLF001
            got.append(int(rows[0][1]) if rows else 0)
        return got[0], got[1]

    PERIODS = ((dt.date(2024, 1, 1), dt.date(2025, 1, 1)), (dt.date(2025, 1, 1), dt.date(2025, 12, 1)),
               (dt.date(2025, 11, 1), dt.date(2025, 12, 1)))

    def shown(self) -> list[tuple[int, int]]:
        return [self.answers(*period) for period in self.PERIODS]

    def check(self, what: str) -> None:
        """Published = the independent calculation (plus what the admin asked to keep, which lies in 2025)."""
        wanted = [list(independent(self.world, *period)) for period in self.PERIODS]
        wanted[1] = [wanted[1][0] + self.kept[0], wanted[1][1] + self.kept[1]]
        got = self.shown()
        print(f"{what}: published {got} independent {wanted}", flush=True)
        assert got == [tuple(w) for w in wanted], what

    def answer_the_questions(self) -> None:
        """Only what is still open: the answers carried from before stay as they are."""
        outcome = build_run.replay(self.data, self.svc)
        states = self.service._load()[2]  # noqa: SLF001
        rest = []
        for question in outcome.questions:
            if states[question.id] not in ("open", "waiting"):
                continue
            print("asked:", question.kind, question.wording.split("\n")[0][:200], flush=True)
            if question.kind == "codes" and not {"right", "leave"} & {c.id for c in question.choices}:
                # no document says it for these months: the admin does not know either, the values stay unnamed
                self.service.answer("admin", question.id, question.proposal_hash, "dont_know", {}, False)
            else:
                rest.append(question)
        made = type("Made", (), {"outcome": type("Open", (), {"questions": rest}),
                                 "packages": build_run.load_packages(self.data, self.svc)})
        bp.answer_on_the_pages(self.service, made)

    def state(self) -> dict:
        return rw.read_state(self.data)


@pytest.fixture(scope="module")
def chain(tmp_path_factory):
    made = Chain(tmp_path_factory.mktemp("daily"))
    yield made
    made.case.doCleanups()


def _copy_rows(world, database: str, table: str, target: str, mark: str, where: str, **changed: str) -> str:
    """INSERT of existing rows under a new delivery id; `changed`: other SQL for some columns."""
    columns = world.columns(database, table)
    changed.setdefault("delivery_id", f"'{mark}'{world.cat}SUBSTRING(delivery_id,2,18)" if world.cat == "+"
                       else f"'{mark}'||substr(delivery_id,2)")
    return (f"INSERT INTO {world.q.format(target)} ({','.join(columns)}) SELECT "
            f"{','.join(changed.get(c, c) for c in columns)} FROM {world.q.format(table)} WHERE {where}")


def _share(world, table: str, percent: int, offset: int = 0) -> str:
    """A WHERE that hits about `percent` of the calls of a table."""
    number = "CAST(RIGHT(delivery_id,6) AS INT)" if world.cat == "+" else "CAST(substr(delivery_id,-6) AS INTEGER)"
    return f"call_id IN (SELECT call_id FROM {world.q.format(table)} WHERE {number} % {100 // percent} = {offset})"


def test_the_first_answers_are_the_independent_ones(chain):
    chain.check("after the first Publish")


def test_01_nothing_changed_nothing_is_built(chain):
    generation = chain.store.active_generation()
    made = chain.update()
    assert (made.result, made.built, made.calls, made.tables_changed) == ("unchanged", False, 0, ())
    assert chain.store.active_generation() == generation and chain.state()["data_read_at"]
    chain.check("unchanged")


def _published(chain, what: str) -> None:
    made = chain.update()
    if made.result == "waiting":
        chain.answer_the_questions()
        made = chain.update()
    assert made.result == "published", (made.result, made.key, made.values)
    chain.check(what)


def test_02_new_rows(chain):
    world, database = chain.world, chain.world.names[1]
    world.run(database, _copy_rows(world, database, "calls_2025_11", "calls_2025_11", "N",
                                   _share(world, "calls_2025_11", 10),
                                   call_id="'N'" + world.cat + "call_id"))
    _published(chain, "new rows")


def test_03_corrections(chain):
    world, database = chain.world, chain.world.names[1]
    world.run(database, f"UPDATE {world.q.format('calls_2025_11')} SET talk_seconds=CAST(talk_seconds AS BIGINT)+7 "
                        f"WHERE {_share(world, 'calls_2025_11', 2, 1)}")
    _published(chain, "corrections")


def test_04_a_repeated_delivery(chain):
    world, database = chain.world, chain.world.names[1]
    before = chain.shown()
    world.run(database, _copy_rows(world, database, "calls_2025_11", "calls_2025_11", "R",
                                   _share(world, "calls_2025_11", 5, 2) + " AND delivery_id LIKE 'D%'"))
    made = chain.update()
    print("repeated delivery:", made.result, made.key)
    assert chain.shown() == before  # counted once, or the old layer goes on
    chain.check("repeated delivery")


def test_05_a_lost_source_leaves_the_old_answers(chain):
    before = chain.shown()

    def lost():
        first, second = chain.world.sources()
        return [first, replace(second, connect=lambda allowed: (_ for _ in ()).throw(ConnectionError()))]

    made = chain.update(sources=lost)
    assert (made.result, made.key) == ("failed", "UI-UPDATE-SOURCE-FAILED"), made
    assert chain.state()["error"]["values"]["source"] == chain.world.names[1]
    assert chain.shown() == before


def test_06_stop_in_the_middle_then_the_next_run(chain):
    world, database = chain.world, chain.world.names[1]
    before = chain.shown()
    world.run(database, _copy_rows(world, database, "calls_2025_11", "calls_2025_11", "S",
                                   _share(world, "calls_2025_11", 4, 3), call_id="'S'" + world.cat + "call_id"))
    asked_to_stop = []
    made = chain.update(cancelled=lambda: asked_to_stop.append(1) or len(asked_to_stop) > 4)
    assert made.result == "stopped", made
    assert chain.shown() == before
    _published(chain, "after the stop")


def test_07_four_percent_gone_each_day_is_asked_at_the_second(chain):
    world, database = chain.world, chain.world.names[1]
    table = world.q.format("calls_2025_10")
    world.run(database, f"DELETE FROM {table} WHERE {_share(world, 'calls_2025_10', 4)}")
    _published(chain, "4 % gone")
    before = chain.shown()
    world.run(database, f"DELETE FROM {table} WHERE {_share(world, 'calls_2025_10', 4, 1)}")
    made = chain.update()
    assert (made.result, made.key) == ("question", "UI-UPDATE-QUESTION-ROWS"), made
    assert chain.state()["question"] and chain.shown() == before
    assert rw.answer_missing(chain.data, rw.KEPT)
    made = chain.update()
    if made.result == "waiting":
        chain.answer_the_questions()
        made = chain.update()
    assert made.result == "published", made
    assert chain.shown() == before, "cleaned up only: the layer keeps them"
    source = independent(world, *chain.PERIODS[1])
    chain.kept = [before[1][0] - source[0], before[1][1] - source[1]]
    assert chain.kept[0] > 0 and rw.only_in_layer(chain.data, chain.svc)


def test_08_a_whole_month_gone_and_deleted_on_purpose(chain):
    world, database = chain.world, chain.world.names[1]
    before = chain.shown()
    world.run(database, f"DELETE FROM {world.q.format('calls_2025_09')}")
    made = chain.update()
    assert made.result == "question" and "2025-09" in str(made.values["period"]), made
    assert chain.shown() == before
    assert rw.answer_missing(chain.data, rw.DELETED)
    made = chain.update()
    if made.result == "waiting":
        chain.answer_the_questions()
        made = chain.update()
    assert made.result == "published", made
    _outcome, _packages, approved = build_run.approve(chain.data, chain.svc)
    with closing(sqlite3.connect(build_run.file_of(chain.data, chain.svc, "ready_file"))) as db:
        print("columns:", [r[1] for r in db.execute(f'PRAGMA table_info("{approved.table_name}")')], flush=True)
        print("blocks:", [tuple(r) for r in db.execute("SELECT * FROM topic_blocks")] if db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='topic_blocks'").fetchone() else
              [r[0] for r in db.execute("SELECT name FROM sqlite_master")], flush=True)
    chain.check("a month deleted")


def test_09_a_new_month_waits_and_then_is_answered(chain):
    world, database = chain.world, chain.world.names[1]
    before = chain.shown()
    world.new_month(database, "calls_2026_01", "calls_2025_11")
    early = chain.update()  # the month's table is there before its first row
    assert early.result in ("published", "unchanged", "waiting"), early
    assert chain.shown() == before
    world.run(database, _copy_rows(world, database, "calls_2025_11", "calls_2026_01", "M", "delivery_id LIKE 'D%'",
                                   call_id="'M'" + world.cat + "call_id", call_date=world.date_later("call_date")))
    made = chain.update()
    assert made.result == "waiting" and 0 < made.values["count"] <= 8, made  # only what the new month raises
    assert chain.state()["status"] == "waiting" and chain.shown() == before
    chain.answer_the_questions()
    _published(chain, "new month")
    assert chain.answers(dt.date(2026, 1, 1), dt.date(2026, 2, 1)) == independent(world, dt.date(2026, 1, 1),
                                                                                 dt.date(2026, 2, 1))


def test_10_a_new_column(chain):
    world, database = chain.world, chain.world.names[1]
    before = chain.shown()
    table = world.q.format("calls_2025_11")
    world.run(database, f"ALTER TABLE {table} ADD campaign VARCHAR(20)",
              f"UPDATE {table} SET campaign='spring'")
    made = chain.update()
    if made.result == "waiting":
        assert chain.shown() == before
        chain.answer_the_questions()
        made = chain.update()
    assert made.result == "published", made
    chain.check("new column")


def answer_first_way(service: BuildReviewService) -> None:
    """Every open question on the pages: a list is confirmed, else the first answer (a month is complete, the sale number is one sale, a
    sale written twice counts once)."""
    clicks = 0
    while (page := service.page())["screen"] == "question":
        item, clicks = page["question"], clicks + 1
        assert clicks < 60
        if item.get("entries"):
            service.confirm_list("admin", item["id"], item["proposal_hash"], [e["key"] for e in item["entries"]])
            continue
        ids = [c["id"] for c in item["choices"]]
        choice = "complete" if "complete" in ids else ids[0]  # the shop is closed after the 27th
        result, _ = service.answer("admin", item["id"], item["proposal_hash"], choice, {}, False)
        if result == "confirm":
            service.answer("admin", item["id"], item["proposal_hash"], choice, {}, True)


def test_only_the_next_month_of_a_series_is_taken_over_without_asking():
    def table(ident: str, name: str, *columns: str):
        payload = SimpleNamespace(table=SimpleNamespace(name=name), columns=[
            SimpleNamespace(resource=SimpleNamespace(id=c)) for c in columns])
        return SimpleNamespace(payload_kind="TABLE", source_id="s", resource_id=ident, payload=payload,
                               extraction_name="discovery_snapshot")

    old = [table("t1", "sale_2024_01", "a"), table("t2", "sale_2024_02", "b")]
    new = [table("t2", "sale_2024_02", "b", "extra"), table("t3", "sale_2024_03", "c"), table("t4", "refunds", "d")]
    added, gone = rw.month_changes(old, new)
    assert added == {"t3", "c"} and gone == {"t1", "a"}


# ---- 3b. a second topic: ten updates of a shop's month tables in one SQLite file -------------------------------------------

# The line number is the table's key; the sale number is what one sale is told apart by, and the app asks about it
SHOP = "(line_id INTEGER PRIMARY KEY, sale_id INTEGER, sale_date TEXT, amount INTEGER)"


@pytest.mark.skipif(SQL_SERVER, reason="the SQLite topic")
@pytest.mark.parametrize("own_key_only", [False, True], ids=["sale-number", "own-key-only"])
def test_ten_updates_of_a_second_topic(tmp_path, own_key_only):
    """`own_key_only`: the tables' only record number is their own key, different in every month table."""
    number = "line_id" if own_key_only else "sale_id"  # what one sale is told apart by
    columns = "sale_date,amount" if own_key_only else "sale_id,sale_date,amount"
    layout = "(line_id INTEGER PRIMARY KEY, sale_date TEXT, amount INTEGER)" if own_key_only else SHOP
    case = unittest.TestCase()
    path, data = tmp_path / "shop.sqlite", tmp_path / "data"

    def run(*statements: str) -> None:
        with closing(sqlite3.connect(path)) as db, db:
            for statement in statements:
                db.execute(statement)

    def copy_of(source: str, add: int, where: str) -> str:
        """The rows of `where` once more, as new sales."""
        return f"INSERT INTO {source} ({number},sale_date,amount) SELECT {number}+{add},sale_date,amount FROM {source} {where}"

    with closing(sqlite3.connect(path)) as db, db:
        for month in range(1, 13):
            db.execute(f"CREATE TABLE sale_2024_{month:02d} {layout}")
            db.executemany(f"INSERT INTO sale_2024_{month:02d} ({number},sale_date,amount) VALUES (?,?,?)",
                           ((month * 100_000 + i, f"2024-{month:02d}-{i % 27 + 1:02d}", i % 90) for i in range(200)))
        if not own_key_only:  # some sales are written twice by the till: one sale, counted once
            db.execute("INSERT INTO sale_2024_12 (sale_id,sale_date,amount) SELECT sale_id,sale_date,amount FROM sale_2024_12 "
                       "WHERE sale_id%40=7")
    svc = ConfigService.for_settings_file(tmp_path / "settings.yaml")
    egress = EgressGuard.from_config(svc.load(), config_service=svc, audit_db_path=tmp_path / "egress.sqlite",
                                     last_block_path=tmp_path / "block.json")
    sources = lambda: [layer_publish.reading("shop", lambda: path, svc, None, egress)]  # noqa: E731
    store = KnowledgeStore(replace(StoreSettings.from_config(svc), store_folder=str(tmp_path / "store")))
    audit, auth, served = AuditStore(tmp_path / "audit.sqlite"), tr._auth(case), []  # noqa: SLF001

    def publish(actor: str) -> None:
        served.append(layer_publish.publish_run(data, svc=svc, store=store, egress=egress, actor=actor, audit=audit))

    data.mkdir()
    build_layer.build_layer(sources(), svc=svc, config=svc.load(), data_root=data, adapter=Scripted(),
                            token=build_layer.CancelToken())
    service = BuildReviewService(data, svc=svc)
    service.publisher = publish
    answer_first_way(service)
    assert service.finish("admin") == "saved" and service.publish("admin") == "saved"
    source, shown = served[-1]
    auth.grant_resource("analyst", [source.source_id])
    bp.confirm_figures(store, source.source_id, shown)

    year, late, january = ((dt.date(2024, 1, 1), dt.date(2025, 1, 1)), (dt.date(2024, 11, 1), dt.date(2025, 1, 1)),
                           (dt.date(2025, 1, 1), dt.date(2025, 2, 1)))
    kept = {year: [0, 0], late: [0, 0], january: [0, 0]}

    named: list = []

    def published_figures(period) -> list[int]:
        source, shown = served[-1]
        engine, _entry, _admin = app_main.build_source_components(
            source, store=store, config=shown.load(), config_service=shown, pack={}, egress=egress, audit=audit,
            gate=af.make_gate(shown, AuthPolicySource(auth)), auth=auth)
        with contextlib.suppress(build_run.RunError):  # after a stopped or asking update the work files are ahead
            named[:] = [build_run.approve(data, svc)[2].table_name]
        table = named[0]
        got = []
        for operation, column in ((gm.ROWS, table), (gm.OP_SUM, f"{table}.amount")):
            plan = {"operation": operation, "column": column, "from": period[0].isoformat(),
                    "to": (period[1] - dt.timedelta(1)).isoformat()}
            try:
                rows = tw.ask(engine, plan)
            except LookupError:  # say what the layer of this topic lists
                held = engine._catalogue_for(store.active_generation())  # noqa: SLF001
                print("asked for", column, "listed:", [(e.id, e.kind, e.role) for e in held.entries], flush=True)
                generation, hidden = store.active_generation(), kb.read_hidden_names(store, store.active_generation())
                structure = kb.read_structure(store, generation, source.source_id)
                print("scanned:", None if structure is None else [
                    (t.name, [(c.name, c.sensitive, c.sensitive_reason) for c in t.columns]) for t in structure.tables])
                made = kl.compute(store, generation, source.source_id, config_service=shown, pack={},
                                  hidden=tuple(hidden), confirm_groups=False)
                print("hidden:", hidden, "layer:", None if made is None else (
                    [t.name for t in made.model.tables], [e.id for e in made.entries]), flush=True)
                raise
            got.append(int(rows[0][1] or 0) if rows else 0)
        return got

    def independent_figures(period) -> list[int]:
        with closing(sqlite3.connect(path)) as db:
            names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE name LIKE 'sale%'")]
            parts = " UNION ALL ".join(f"SELECT {columns} FROM {name}" for name in names)
            once = "" if own_key_only else "DISTINCT "
            return list(db.execute(f"SELECT COUNT(*),COALESCE(SUM(amount),0) FROM (SELECT {once}{columns} "
                                   f"FROM ({parts})) WHERE sale_date>=? AND sale_date<?",
                                   (period[0].isoformat(), period[1].isoformat())).fetchone())

    def shown_now() -> list[list[int]]:
        return [published_figures(period) for period in (year, late)]

    def check(what: str, *periods) -> None:
        for period in periods or (year, late):
            wanted = [n + k for n, k in zip(independent_figures(period), kept[period])]
            got = published_figures(period)
            print(f"shop {what} {period[0]}: published {got} independent {wanted}", flush=True)
            assert got == wanted, what

    def update(*, lost: bool = False, cancelled=lambda: False) -> rw.Update:
        def refused(allowed):
            raise ConnectionError()

        found = (lambda: [replace(sources()[0], connect=refused)]) if lost else sources
        made = rw.update_layer(data, svc=svc, sources=found, adapter=Scripted(), publish=publish,
                               cancelled=cancelled, today=dt.date(2025, 3, 1))
        print(f"shop update: {made.result} {made.key} built={made.built} calls={made.calls}", flush=True)
        return made

    def settled() -> None:
        made = update()
        if made.result == "waiting":
            answer_first_way(service)
            made = update()
        assert made.result == "published", (made.result, made.key, made.values)

    check("first Publish")
    generation = store.active_generation()
    made = update()  # 1
    assert (made.result, made.built, made.calls) == ("unchanged", False, 0) and store.active_generation() == generation
    run(copy_of("sale_2024_12", 1000, f"WHERE {number}%10=0"))  # 2
    settled()
    check("new rows")
    run(f"UPDATE sale_2024_11 SET amount=amount+7 WHERE {number}%50=1")  # 3
    settled()
    check("corrections")
    run("CREATE TABLE again AS SELECT * FROM sale_2024_11", "DELETE FROM sale_2024_11",  # 4: the same delivery again
        "INSERT INTO sale_2024_11 SELECT * FROM again", "DROP TABLE again")
    made = update()
    assert (made.result, made.built, made.calls) == ("unchanged", False, 0), made
    check("repeated delivery")
    before = shown_now()
    made = update(lost=True)  # 5
    assert (made.result, made.key) == ("failed", "UI-UPDATE-SOURCE-FAILED") and shown_now() == before, made
    run(copy_of("sale_2024_12", 2000, f"WHERE {number}%25=0"))  # 6
    asked_to_stop: list = []
    made = update(cancelled=lambda: asked_to_stop.append(1) or len(asked_to_stop) > 4)
    assert made.result == "stopped" and shown_now() == before, made
    settled()
    check("after the stop")
    run(f"DELETE FROM sale_2024_10 WHERE {number}%25=0")  # 7: 4 % gone
    settled()
    check("4 % gone")
    before = shown_now()
    run(f"DELETE FROM sale_2024_10 WHERE {number}%25=1")  # 8: and again: asked
    made = update()
    assert (made.result, made.key) == ("question", "UI-UPDATE-QUESTION-ROWS") and shown_now() == before, made
    assert rw.answer_missing(data, rw.KEPT)
    settled()
    assert shown_now() == before, "cleaned up only: the layer keeps them"
    kept[year] = [a - b for a, b in zip(before[0], independent_figures(year))]
    assert kept[year][0] > 0
    check("kept")
    before = shown_now()
    run("DELETE FROM sale_2024_09")  # 9: a whole month gone, on purpose
    made = update()
    assert made.result == "question" and shown_now() == before, made
    assert rw.answer_missing(data, rw.DELETED)
    settled()
    check("a month deleted")
    run(f"CREATE TABLE sale_2025_01 {layout}",  # 10: a new month with a new column
        f"INSERT INTO sale_2025_01 ({number},sale_date,amount) SELECT DISTINCT {number}+5000000,"
        "'2025-01'||substr(sale_date,8),amount FROM sale_2024_12",
        "ALTER TABLE sale_2025_01 ADD COLUMN shop_note TEXT")
    settled()
    check("new month with a new column", year, late, january)
    case.doCleanups()


# ---- 3. about a million rows ------------------------------------------------------------------------------------------------

ROWS = int(os.environ.get("CORE_REFRESH_ROWS", "0"))


def _peak_mb() -> float:
    import psutil

    found = psutil.Process().memory_info()
    return getattr(found, "peak_wset", found.rss) / 1e6


@pytest.mark.skipif(not ROWS or SQL_SERVER, reason="measurement: set CORE_REFRESH_ROWS")
def test_time_and_memory_with_one_percent_changed(tmp_path):
    case = unittest.TestCase()
    path, data = tmp_path / "shop.sqlite", tmp_path / "data"
    each = ROWS // 12
    with closing(sqlite3.connect(path)) as db, db:
        for month in range(1, 13):
            db.execute(f"CREATE TABLE sale_2024_{month:02d} {SHOP}")
            db.executemany(f"INSERT INTO sale_2024_{month:02d} (sale_id,sale_date,amount) VALUES (?,?,?)",
                           ((month * 10_000_000 + i, f"2024-{month:02d}-{i % 27 + 1:02d}", i % 90) for i in range(each)))
    svc = ConfigService.for_settings_file(tmp_path / "settings.yaml")
    egress = EgressGuard.from_config(svc.load(), config_service=svc, audit_db_path=tmp_path / "egress.sqlite",
                                     last_block_path=tmp_path / "block.json")
    sources = lambda: [layer_publish.reading("shop", lambda: path, svc, None, egress)]  # noqa: E731
    store = KnowledgeStore(replace(StoreSettings.from_config(svc), store_folder=str(tmp_path / "store")))

    def publish(actor: str) -> None:
        layer_publish.publish_run(data, svc=svc, store=store, egress=egress, actor=actor)

    began = time.monotonic()
    data.mkdir()
    build_layer.build_layer(sources(), svc=svc, config=svc.load(), data_root=data, adapter=Scripted(),
                            token=build_layer.CancelToken())
    service = BuildReviewService(data, svc=svc)
    service.publisher = publish
    answer_first_way(service)
    assert service.finish("admin") == "saved" and service.publish("admin") == "saved"
    print(f"{ROWS} rows: first Build and Publish {time.monotonic() - began:.0f} s, peak {_peak_mb():.0f} MB")

    def update() -> rw.Update:
        return rw.update_layer(data, svc=svc, sources=sources, adapter=Scripted(), publish=publish,
                               cancelled=lambda: False)

    def published_as_the_source() -> None:
        """The layer holds every row and the same total as the source."""
        table = build_run.approve(data, svc)[2].table_name
        with closing(sqlite3.connect(store.gen_dir(store.active_generation()) / topic_answers.FILE_NAME)) as db:
            got = db.execute(f'SELECT COUNT(*),SUM(amount) FROM "{table}"').fetchone()
        with closing(sqlite3.connect(path)) as db:
            parts = " UNION ALL ".join(f"SELECT amount FROM sale_2024_{m:02d}" for m in range(1, 13))
            assert got == db.execute(f"SELECT COUNT(*),SUM(amount) FROM ({parts})").fetchone()

    published_as_the_source()
    began = time.monotonic()
    assert update().result == "unchanged"
    print(f"update with nothing changed {time.monotonic() - began:.0f} s, peak {_peak_mb():.0f} MB")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE sale_2024_12 SET amount=amount+1 WHERE sale_id % 100 < 12")
    began = time.monotonic()
    made = update()
    print(f"update with 1 % changed: {made.result} {made.key} {time.monotonic() - began:.0f} s, calls {made.calls}, "
          f"peak {_peak_mb():.0f} MB, python {sys.version.split()[0]}")
    assert made.result == "published", made
    published_as_the_source()
    case.doCleanups()
