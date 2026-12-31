"""GitHub runner only (after scripts/sqlserver/setup.ps1): PROOF of the switch ON on SQL Server, invented data only.

    python scripts/coredata/live_check.py 400 out

The same plans go through ON (the source calculates), OFF (the published layer) and a calculation written by hand:
the 24 month tables through the app's own Build (scripted model), and the parcel lists of three databases."""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import sqlite3
import statistics
import sys
import tempfile
import threading
import time
import traceback
import unittest
from contextlib import closing
from dataclasses import replace as dataclasses_replace
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO), str(REPO / "scripts" / "sqlserver"), str(REPO / "scripts" / "coredata")]

import pytest  # noqa: E402
import sqlsrv  # noqa: E402

from autorag import app_main  # noqa: E402
from autorag.engine import answer_factory as af  # noqa: E402
from autorag.engine import build_layer, layer_publish  # noqa: E402
from autorag.engine import generated_measures as gm  # noqa: E402
from autorag.engine.audit import AuditStore  # noqa: E402
from autorag.engine.build_contract import Answer  # noqa: E402
from autorag.engine.build_decide import decide, verify  # noqa: E402
from autorag.engine.build_facts import CopyFacts  # noqa: E402
from autorag.engine.build_journal import BuildJournal  # noqa: E402
from autorag.engine.build_runner import build_chain  # noqa: E402
from autorag.engine.config import ConfigService  # noqa: E402
from autorag.engine.copy_writer import CopyBuilder  # noqa: E402
from autorag.engine.egress_guard import EgressGuard  # noqa: E402
from autorag.engine.knowledge_build import KnowledgeSource  # noqa: E402
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings  # noqa: E402
from autorag.engine.live_contract import LivePlace  # noqa: E402
from autorag.engine.live_execute import LiveCalculator  # noqa: E402
from autorag.engine.live_scan import scan_relation  # noqa: E402
from autorag.engine.mapped_reconcile import reconcile  # noqa: E402
from autorag.engine.mapped_relation import materialize  # noqa: E402
from autorag.engine.rights import AuthPolicySource  # noqa: E402
from autorag.engine.source_registry import SourceRegistry  # noqa: E402
from autorag.engine.sql_connector import ReadOnlySqlConnector  # noqa: E402
from autorag.engine.sql_package_adapter import copy_columns  # noqa: E402
from autorag.tests import test_app3_rights as tr  # noqa: E402
from autorag.tests import test_build_publish as tb  # noqa: E402
from autorag.tests import test_topic_parcels as parcels  # noqa: E402
from autorag.tests import test_topic_publish as published  # noqa: E402
from autorag.tests import topic_world as tw  # noqa: E402
from scripts.coredata import expected, handsql, make_data, sqlserver_check  # noqa: E402
from scripts.coredata import step2_scripted as scripted  # noqa: E402

LINES: list[str] = []
WRONG: list[str] = []
SECONDS: list[float] = []


def say(text: str) -> None:
    LINES.append(text)
    print(text, flush=True)


def check(label: str, good: bool, detail: str = "") -> None:
    say(f"{'ok   ' if good else 'WRONG'} {label} {detail[:6000]}")
    if not good:
        WRONG.append(label)


class On:
    """The live calculator with the face of the engine, so that the same questions are asked of both."""

    def __init__(self, live: LiveCalculator):
        self.live, self.last = live, None

    def calculate(self, plan: dict, who: str):
        answer = self.last = self.live.calculate(plan, who)
        SECONDS.append(answer.seconds)
        if answer.code and answer.cause not in ("", "''"):
            say(f"      cause {answer.cause[:600]}")
            say(f"      sql {answer.sql[:6000]}")
        return SimpleNamespace(rows=answer.rows, answer=SimpleNamespace(message_id=answer.code or None,
                                                                         message=answer.message))


def ask(engine, name: str):
    try:
        return published._answer(engine, name), ""  # noqa: SLF001 - the same questions
    except LookupError as exc:
        return None, str(exc)


def server(svc, egress, audit, database: str) -> KnowledgeSource:
    def connect(allowed):
        return ReadOnlySqlConnector.for_sql_server(
            host=sqlsrv.HOST, database=database, username=sqlsrv.READER, password=sqlsrv.PASSWORDS[sqlsrv.READER],
            allowed_tables=list(allowed), port=sqlsrv.PORT, tls_cafile=sqlsrv.CA, expected_hostname="localhost",
            config_service=svc, audit_store=audit, egress_guard=egress)

    return KnowledgeSource(database, connect, tuple(str(t) for t in svc.engine_setting("discovery_catalog",
                           "sqlserver_tables")), egress.socket_guard.intercept_sockets)


class World:
    def __init__(self, folder: Path):
        self.folder, self.data = folder, folder / "data"
        self.data.mkdir(parents=True)
        self.svc = ConfigService.for_settings_file(folder / "settings.yaml")
        self.config = self.svc.load()
        # the runner's SQL Server is switched on by the proof overrides, for the source connections only
        self.sql = ConfigService(proof_override_path=REPO / "autorag" / "proofs" / "live_sql_proof_overrides.yaml")
        self.egress = EgressGuard.from_config(self.sql.load(), config_service=self.sql,
                                              audit_db_path=folder / "egress.sqlite", last_block_path=folder / "block.json")
        self.audit = AuditStore(folder / "audit.sqlite")
        self.case = unittest.TestCase()

    def read(self, sources, *, moving: bool = False):
        """(packages per source as the Build takes them, the copy, the private column ids). `moving`: the source has no
        snapshot and the admin takes the reading anyway."""
        registry = SourceRegistry(self.data / "build_ids.sqlite")
        copy = self.data / "build_copy.sqlite"

        def setting(key):
            return int(self.svc.engine_setting("copy_writer", key))

        looked = []
        with CopyBuilder(copy, batch_size=setting("batch_size"), largest_copy_bytes=setting("largest_copy_bytes"),
                         max_sqlite_columns=setting("max_sqlite_columns")) as builder:
            for source in sources:
                # reading the source uses the settings that switch the runner's SQL Server on
                with source.network(), pytest.MonkeyPatch.context() as patched:
                    patched.setattr(build_layer, "package_snapshot", tb.opening)
                    looked.append((source, build_layer.source_packages(source, svc=self.sql, config=self.sql.load(),
                                                                       registry=registry, audit=self.audit, copy=builder,
                                                                       accept_unaligned=moving)))
            builder.finish()
        unsupported = frozenset(self.svc.engine_setting("copy_writer", "unsupported_types"))
        closed = {c.id for _s, mine in looked for p in mine for c in copy_columns(p, unsupported_types=unsupported)
                  if c.private or c.reason}
        return looked, copy, frozenset(closed)

    def publish(self, approved, copy: Path, statements, source_ids):
        ready = self.data / "build_ready.sqlite"
        shutil.copyfile(copy, ready)
        materialize(ready, approved, service=self.svc)
        report = reconcile(ready, approved, service=self.svc)
        assert report.ok, report.failures[:5]
        store = KnowledgeStore(dataclasses_replace(StoreSettings.from_config(self.svc),
                                                   store_folder=str(self.folder / "store")))
        source, shown = layer_publish.publish_layer(approved, ready, statements=statements, source_ids=source_ids,
                                                    svc=self.svc, data_root=self.data, store=store, egress=self.egress,
                                                    actor="admin")
        tb.confirm_figures(store, source.source_id, shown)  # publishing gives no yes to a figure
        self.auth = tr._auth(self.case)  # noqa: SLF001
        self.layer = source.source_id
        self.auth.grant_resource("analyst", [self.layer])
        gate = af.make_gate(shown, AuthPolicySource(self.auth))
        engine, _entry, _admin = app_main.build_source_components(
            source, store=store, config=shown.load(), config_service=shown, pack={}, egress=self.egress,
            audit=self.audit, gate=gate, auth=self.auth)
        return engine

    def live(self, engine, approved, packages, places) -> LiveCalculator:
        return LiveCalculator(engine, approved, packages, places, svc=self.svc, moving_data_accepted=True)


def answered(journal: BuildJournal) -> dict:
    """The admin's answers as the journal holds them."""
    return {key: Answer(decision_ids=(), **{**record, "verbatim": record["verbatim"] or record["choice_id"]})
            for key, record in journal.answer_records().items()}


def load_calls(folder: Path, size: int) -> list[str]:
    built = make_data.build(folder / "source", calls_per_month=size)
    for output in built["outputs"]:
        sqlserver_check.drop(output["database"])
        sqlserver_check.sqlcmd(["-i", output["tsql"]])
        sqlserver_check.give_read(output["database"])
    return [output["database"] for output in built["outputs"]]


def by_hand(folder: Path, name: str):
    select, shape = handsql.QUERIES[name]
    return shape(sqlserver_check.query_rows(folder, select))


def calls(folder: Path, size: int) -> None:
    say(f"== 24 month tables, {size} calls in a middle month")
    databases = load_calls(folder, size)
    world = World(folder / "calls")
    sources = [server(world.sql, world.egress, world.audit, name) for name in databases]
    started = time.monotonic()
    looked, copy, closed = world.read(sources, moving=True)  # these databases allow no snapshot: the other way
    packages = [p for _s, mine in looked for p in mine]
    facts = CopyFacts(copy, closed)
    outcome = build_chain(tb.work_of(world.data / "build_journal.sqlite", tb.Scripted()), tuple(packages), facts)
    columns = {c.resource.id: (p.resource_id, c.resource.name) for p in packages for c in p.payload.columns}
    admin = scripted.ScriptedAdmin(SimpleNamespace(column_name=columns))
    journal = BuildJournal(world.data / "build_journal.sqlite")
    for question in outcome.questions:
        choice = admin.answer(question)
        journal.submit_answer(question.id, question.proposal_hash, "admin", choice, choice)
    approved = decide(outcome, answered(journal), packages, facts, actor="admin",
                      at=dt.datetime.now(dt.timezone.utc))
    verify(approved, packages)
    engine = world.publish(approved, copy, outcome.statements, tuple(sorted(databases)))
    say(f"Build and Publish {time.monotonic() - started:.1f} s")
    places = {p.source_id: LivePlace(source, source.source_id, "ci") for source, mine in looked for p in mine}
    live = world.live(engine, approved, packages, places)

    group = approved.map.group
    names = {}
    wanted = {"wait_seconds": "wait_seconds", "service_class": "priority_code"}
    plain = ("call_date", "caller_id", "talk_seconds", "resolved", "survey_score", "post_call_work_seconds", "channel")
    for column in group.columns:
        behind = {columns[m.source_column_id][1] for m in group.mappings if m.canonical_column_id == column.id}
        for hand in ("wait_seconds", "service_class", *plain):
            if wanted.get(hand, hand) in behind:
                names[hand] = column.name
    for rule in approved.lookups:
        for place, column in enumerate(rule.columns):
            behind = {columns[t.value_column_ids[place]][1] for t in rule.targets}
            for hand in ("queue_name", "team_name"):
                if hand in behind:
                    names[hand] = column.name
    table = approved.table_name
    off, on = tb.Renamed(engine, table, names), On(live)
    switched = tb.Renamed(on, table, names)
    records = {r["id"]: r for r in expected.build_expected(calls_per_month=size)}

    def round_(label: str, hand, with_off: bool) -> None:
        for name, record in records.items():
            got, refusal = ask(switched, name)
            if record["expect"] != "calculate":
                check(f"{label} {name} blocked", bool(refusal), str(got))
                continue
            want = hand(name, record)
            good = not refusal and sqlserver_check.same(got, want)
            check(f"{label} {name} ON=hand", good, "" if good else f"ON {refusal or got} hand {want}")
            if with_off:
                stored, why = ask(off, name)
                good = not why and sqlserver_check.same(stored, record["answer"])
                check(f"{label} {name} OFF=published", good, "" if good else f"OFF {why or stored} hand {record['answer']}")

    round_("same data", lambda name, record: record["answer"], True)
    say(f"note beside a figure: {on.last.note if on.last else ''}")

    # the second way: fresh rows through mapped_relation
    schemas = {p.resource_id: make_data.SCHEMA for p in packages}
    fresh, _result = scan_relation(world.data, approved, packages, places, schemas, svc=world.svc, max_rows=10_000_000)
    with closing(sqlite3.connect(fresh)) as db:
        for column_hand, operation in ((None, gm.ROWS), ("talk_seconds", gm.OP_SUM), ("caller_id", gm.DIFFERENT)):
            column = names.get(column_hand, column_hand)
            select = {gm.ROWS: "COUNT(*)", gm.OP_SUM: f'SUM("{column}")', gm.DIFFERENT: f'COUNT(DISTINCT "{column}")'}[operation]
            scan = db.execute(f'SELECT {select} FROM "{table}" WHERE "{names["call_date"]}" >= ? AND "{names["call_date"]}" < ?',
                              ("2024-01-01", "2025-12-01")).fetchone()[0]
            got = live.calculate({"operation": operation, "column": f"{table}.{column}" if column else table,
                                  "from": "2024-01-01", "to": "2025-11-30", "filters": [], "split": [], "top": 0}, "ann")
            check(f"scan=ON {operation}", not got.code and sqlserver_check.same(got.rows[0][1], scan),
                  f"ON {got.rows or got.message} scan {scan}")

    def fresh_hand(name, record):
        return by_hand(folder, name) if name in handsql.QUERIES else record["answer"]

    first = next(name for name in databases if name.endswith("2025"))
    sqlsrv._admin("UPDATE TOP (1) calls.calls_2025_03 SET talk_seconds = talk_seconds + 100000;", first)
    round_("changed row", fresh_hand, False)
    changed, why = ask(switched, "talk_avg_all")
    stored, _why = ask(off, "talk_avg_all")
    check("a changed row: ON follows the source, OFF keeps the published figure",
          not why and not sqlserver_check.same(changed, records["talk_avg_all"]["answer"])
          and sqlserver_check.same(stored, records["talk_avg_all"]["answer"]), f"ON {why or changed} OFF {stored}")

    sqlsrv._admin("SELECT * INTO calls.calls_2026_01 FROM calls.calls_2025_12;\n"
                  "UPDATE calls.calls_2026_01 SET call_date = DATEADD(month, 1, CAST(call_date AS date));", first)
    round_("new month", fresh_hand, False)
    for label, plan in (("its month", {"year": 2026, "month": 1}), ("all time", {})):
        got = live.calculate({"operation": gm.ROWS, "column": table, "filters": [], "split": [], "top": 0, **plan}, "ann")
        check(f"new month, {label}: no figure", bool(got.code) and not got.rows, f"{got.code} {got.message} {got.rows}")
    sqlsrv._admin("DROP TABLE calls.calls_2026_01;", first)

    world.auth.revoke_resource("analyst", [world.layer])
    got, why = ask(switched, "calls_2024")
    check("a right taken away: no figure", bool(why) and got is None, why)
    world.auth.grant_resource("analyst", [world.layer])
    real = live._blocked

    def taken(*args):
        world.auth.revoke_resource("analyst", [world.layer])
        return real(*args)

    live._blocked = taken
    got = live.calculate({"operation": gm.ROWS, "column": table, "year": 2024, "month": 0, "filters": [], "split": [],
                          "top": 0}, "ann")
    check("a right taken away while the source calculates", got.code == "RIGHTS_CHANGED" and not got.rows, got.message)
    live._blocked = real
    world.auth.grant_resource("analyst", [world.layer])

    everything = {"operation": gm.DIFFERENT, "column": f"{table}.{names['caller_id']}", "year": 2024, "month": 0,
                  "filters": [], "split": [], "top": 0}  # a year the layer covers whole
    stop = threading.Event()
    timer = threading.Timer(1.0, stop.set)
    timer.start()
    got = live.calculate(everything, "ann", stop=stop)
    timer.cancel()
    check("Stop while the source calculates: no figure", got.code == "CANCELLED" and not got.rows,
          f"{got.code} {got.message} {got.rows} after {got.seconds:.2f} s")
    setting = live.setting
    live.setting = lambda key: 1 if key == "time_limit_seconds" else setting(key)
    got = live.calculate(everything, "ann")
    check("over the time limit: no figure", got.code == "DEADLINE" and not got.rows,
          f"{got.code} {got.message} {got.rows} after {got.seconds:.2f} s")
    live.setting = setting
    got = live.calculate(everything, "ann")
    check("after Stop and the limit the next question is answered", not got.code and bool(got.rows),
          f"{got.code} {got.message}")

    sqlsrv._admin("EXEC sp_rename 'calls.calls_2025_03.talk_seconds', 'talk_s', 'COLUMN';", first)
    for name in ("talk_avg_all", "calls_2024"):
        got, why = ask(switched, name)
        check(f"a renamed column: {name} gives a clear message", got is None and "talk_seconds" in why, why or str(got))
    sqlsrv._admin("EXEC sp_rename 'calls.calls_2025_03.talk_s', 'talk_seconds', 'COLUMN';", first)

    sqlsrv._admin(f"ALTER DATABASE [{first}] SET OFFLINE WITH ROLLBACK IMMEDIATE;")
    try:
        got = live.calculate({"operation": gm.ROWS, "column": table, "year": 2024, "month": 0, "filters": [], "split": [],
                              "top": 0}, "ann")
        check("a lost database: no figure, no copy", got.code == "SOURCE_UNAVAILABLE" and not got.rows,
              f"{got.code} {got.message} {got.rows}")
        stored, why = ask(off, "calls_2024")
        check("OFF still answers from the published layer", not why, why)
    finally:
        sqlsrv._admin(f"ALTER DATABASE [{first}] SET ONLINE;")
    world.case.doCleanups()


# ---- the other invented topic -------------------------------------------------------------------------------------------

TYPES = {"charge": "DECIMAL(12,4)", "insured": "DECIMAL(24,4)", "revision": "BIGINT", "surcharge": "BIGINT",
         "ship_date": "DATE"}


def load_parcels(folder: Path) -> tuple[dict, list[str]]:
    delivered, truth = parcels.generate()
    paths = parcels.write_sources(folder, delivered)
    for database, path in paths.items():
        sqlserver_check.drop(database)
        script = [f"CREATE DATABASE [{database}];\nGO\nUSE [{database}];\nGO\nSET NOCOUNT ON;\nGO"]
        with closing(sqlite3.connect(path)) as db:
            for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                columns = [row[1] for row in db.execute(f'PRAGMA table_info("{name}")')]
                script.append(f"CREATE TABLE dbo.[{name}] ("
                              + ", ".join(f"[{c}] {TYPES.get(c, 'NVARCHAR(40)')} NULL" for c in columns) + ");\nGO")
                rows = db.execute(f'SELECT * FROM "{name}"').fetchall()
                for start in range(0, len(rows), 500):
                    script.append(f"INSERT INTO dbo.[{name}] VALUES " + ",".join(
                        "(" + ",".join("NULL" if v is None else "N'" + str(v).replace("'", "''") + "'" for v in row) + ")"
                        for row in rows[start:start + 500]) + ";\nGO")
        target = folder / f"{database}.sql"
        target.write_text("\n".join(script) + "\n", encoding="utf-8")
        sqlserver_check.sqlcmd(["-i", str(target)])
        sqlserver_check.give_read(database)
        sqlsrv._admin(f"ALTER DATABASE [{database}] SET ALLOW_SNAPSHOT_ISOLATION ON;")  # one moment for every read
    return truth, sorted(paths)


def topic(folder: Path) -> None:
    say("== parcel lists of three databases (map written by hand, identity per database)")
    (folder / "parcels").mkdir()
    truth, databases = load_parcels(folder / "parcels")
    world = World(folder / "parcels" / "app")
    sources = [server(world.sql, world.egress, world.audit, name) for name in databases]
    # two rows are too few to judge: the admin opens the list of towns, its names and its key (a closed key joins nothing)
    with pytest.MonkeyPatch.context() as opened:
        opened.setattr(tb, "OPENED", (*tb.OPENED, "city", "depot_code"))
        looked, copy, _closed = world.read(sources)
    packages = [p for _s, mine in looked for p in mine]
    found = {(source.source_id, str(p.payload.table.name)):
             (p.resource_id, {str(c.resource.name): c.resource.id for c in p.payload.columns})
             for source, mine in looked for p in mine}
    approved = parcels.approved(found)
    engine = world.publish(approved, copy, (), tuple(databases))
    places = {name: LivePlace(source, name, "ci") for name, source in zip(databases, sources)}
    # the hand map also names the week one database has not; a Build never approves a list it did not read
    read = {p.resource_id for p in packages}
    group = approved.map.group.model_copy(update={"members": tuple(m for m in approved.map.group.members
                                                                   if m.table_id in read)})
    mine = dataclasses_replace(approved, map=approved.map.model_copy(update={"group": group}))
    live = world.live(engine, mine, packages, places)
    first, table = parcels.week_of, approved.table_name

    def plan(operation, column="", weeks=(1, 5), **more):
        return {"operation": operation, "column": f"{table}.{column}" if column else table,
                "from": first(weeks[0]).isoformat(), "to": (first(weeks[1]) - dt.timedelta(1)).isoformat(),
                "filters": [], "split": [], "top": 0, **more}

    def of(weeks, **equal):
        return [(key, v) for key, v in truth.items() if weeks[0] <= v["week"] < weeks[1]
                and all(v[k] == w for k, w in equal.items())]

    def city(key, value):
        return parcels.CITIES[key[0]][("D1", "D2").index(value["depot"])]

    def grouped(weeks, figure):
        found_ = {}
        for key, value in of(weeks):
            found_.setdefault((city(key, value),), []).append(value)
        return sorted((label, figure(values)) for label, values in found_.items())

    cases = [
        ("count", plan(gm.ROWS), [((), len(of((1, 5))))]),
        ("sum of four decimals", plan(gm.OP_SUM, "charge"), [((), sum(v["charge"] for _k, v in of((1, 5))))]),
        ("sum of amounts held as text", plan(gm.OP_SUM, "insured"), None),  # the published layer adds no text
        ("average", plan(gm.OP_AVG, "charge"),
         [((), sum(v["charge"] for _k, v in of((1, 5))) / len(of((1, 5))))]),
        ("different numbers", plan(gm.DIFFERENT, "parcel_no"), [((), len({k[1] for k, _v in of((1, 5))}))]),
        ("largest", plan(gm.OP_MAX, "charge"), [((), max(v["charge"] for _k, v in of((1, 5))))]),
        ("a status that changed its letter", plan(gm.ROWS, weeks=(4, 6),
         filters=[{"column": f"{table}.status", "value": "returned"}]), [((), len(of((4, 6), status="returned")))]),
        ("a late column", plan(gm.OP_SUM, "surcharge", weeks=(3, 5)),
         [((), sum(v["surcharge"] for _k, v in of((3, 5))))]),
        ("per town", plan(gm.ROWS, split=[f"{table}.depot_city"]), grouped((1, 5), len)),
        ("sum per town", plan(gm.OP_SUM, "charge", split=[f"{table}.depot_city"]),
         grouped((1, 5), lambda values: sum(v["charge"] for v in values))),
        ("a week one database has not", plan(gm.ROWS, weeks=(5, 8)), None),
        ("a week one database has not, sum", plan(gm.OP_SUM, "charge", weeks=(5, 8)), None),
    ]
    for label, asked, want in cases:
        got = live.calculate(asked, "ann")
        SECONDS.append(got.seconds)
        try:
            stored, why = tw.ask(engine, asked), ""
        except LookupError as exc:
            stored, why = None, str(exc)
        if want is None:
            check(f"parcels {label}: ON and OFF refuse", bool(got.code) and bool(why), f"ON {got.rows} OFF {stored}")
            continue

        def same(rows):
            rows = sorted((tuple(labels), value) for labels, value in rows)
            return len(rows) == len(want) and all(
                a[0] == b[0] and abs(Decimal(str(a[1])) - Decimal(str(b[1]))) <= abs(Decimal(str(b[1]))) * Decimal("1e-12")
                for a, b in zip(rows, want))

        good = not got.code and same(got.rows)
        check(f"parcels {label} ON=hand", good, "" if good else f"ON {got.message or got.rows} hand {want} {got.cause}")
        if not good and got.sql:
            say(f"      sql {got.sql[:6000]}")
        good = not why and same(stored)
        check(f"parcels {label} OFF=hand", good, "" if good else f"OFF {why or stored} hand {want}")
    say(f"note beside a parcel figure: {got.note}")
    world.case.doCleanups()


def main() -> int:
    if not os.environ.get("GITHUB_ACTIONS"):
        raise SystemExit("GitHub runner only")
    size, out = int(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    # not tr.setUpModule: it blocks every socket, also the runner's own SQL Server; the app's egress guard stays
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        for part, run in (("parcels", lambda: topic(Path(folder))), ("calls", lambda: calls(Path(folder), size))):
            try:
                run()
            except Exception:  # noqa: BLE001 - reported, the other topic still runs
                check(f"{part} stopped", False, traceback.format_exc()[-4000:])
    if SECONDS:
        say(f"ON seconds: median {statistics.median(SECONDS):.2f}, slowest {max(SECONDS):.2f}, {len(SECONDS)} calculations")
    say(f"differences: {len(WRONG)} {WRONG[:30]}")
    (out / "report.txt").write_text("\n".join(LINES) + "\n", encoding="utf-8")
    return 1 if WRONG else 0


if __name__ == "__main__":
    sys.exit(main())
