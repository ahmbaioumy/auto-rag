"""Private columns travel only as one-way codes: the REAL way (the app's Build, the admin's clicks on the question pages,
finish, Publish, the 40 questions) with nothing opened by hand, and no value of a private column in any file, prompt or page.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import re
import sqlite3
import unittest
from contextlib import closing
from dataclasses import replace as dataclasses_replace
from types import SimpleNamespace

import pytest

from autorag import app_main
from autorag.engine import answer_factory as af
from autorag.engine import build_layer, build_run, layer_publish, private_codes
from autorag.engine import generated_measures as gm
from autorag.engine.audit import AuditStore
from autorag.engine.auth_store import InMemoryVault
from autorag.engine.build_review_service import BuildReviewService
from autorag.engine.config import ConfigService
from autorag.engine.copy_writer import CopyBuilder, CopyColumn, CopyWriteError, copy_from_connector
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.execution_map import Readiness, read_readiness, write_readiness
from autorag.engine.sql_connector import ReadOnlySqlConnector, ReadStopped, cancel_running_reads
from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings
from autorag.engine.mapped_relation import ConversionError, order_key
from autorag.engine.model_adapter import CancelToken
from autorag.engine.rights import AuthPolicySource
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_topic_publish as published
from autorag.tests import topic_calls as tc
from autorag.tests import topic_support
from autorag.tests import topic_world as tw
from autorag.tests.test_build_layer import Scripted
from autorag.tests.test_build_publish import Renamed
from autorag.tests.test_build_review_service import answer_all
from autorag.ui import build_review_view
from scripts.coredata import expected, make_data, sqlserver_check

SIZE = 100
setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816
# every value of the three private columns of the invented data has one of these shapes
PRIVATE_VALUE = re.compile(rb"caller-\d{6}|invented-line-\d\d-\d{4}|C20(24|25|26)\d{8}")


@pytest.fixture(scope="module")
def vault():
    keys = InMemoryVault()
    private_codes.use_vault(keys)
    yield keys
    private_codes.use_vault(None)


class Seen(Scripted):
    """The scripted model, keeping everything it was shown."""

    def __init__(self) -> None:
        super().__init__()
        self.shown: list[str] = []

    def complete_json(self, user_prompt, required_keys, *, system_prompt, schema, cancel, **rest):
        self.shown += [system_prompt, user_prompt]
        return super().complete_json(user_prompt, required_keys, system_prompt=system_prompt, schema=schema,
                                     cancel=cancel, **rest)


@pytest.fixture(scope="module")
def real(tmp_path_factory, vault):
    case = unittest.TestCase()
    folder = tmp_path_factory.mktemp("private")
    data = folder / "data"
    databases = tc.sources(folder / "sources", SIZE)
    svc = ConfigService.for_settings_file(folder / "settings.yaml")
    config = svc.load()
    egress = EgressGuard.from_config(config, config_service=svc, audit_db_path=folder / "egress.sqlite",
                                     last_block_path=folder / "block.json")
    sources = [layer_publish.reading(name, lambda path=path: path, svc, None, egress) for name, path in databases.items()]
    data.mkdir()
    model = Seen()
    made = build_layer.build_layer(sources, svc=svc, config=config, data_root=data, adapter=model, token=CancelToken())

    service = BuildReviewService(data, svc=svc)
    columns = {c.resource.id: (p.resource_id, c.resource.name)
               for p in build_run.load_packages(data, svc) for c in p.payload.columns}
    pages = []

    def show() -> None:
        found = service.page()
        pages.append(build_review_view.page(found, lambda key, **values: f"{key} {values}", "csrf"))

    original = service.page
    service.page = lambda at=None: original(at)
    show()
    screen, _seen = answer_all(SimpleNamespace(column_name=columns), made.outcome, service)
    for at in range(len(made.outcome.questions)):
        pages.append(build_review_view.page(original(at), lambda key, **values: f"{key} {values}", "csrf"))
    pages.append(build_review_view.private(service.private_columns("ada"), lambda key, **values: f"{key} {values}", "csrf"))

    kept = {}
    with pytest.MonkeyPatch.context() as patched:
        decide = build_run.decide

        def keeping(*given, **named):
            kept["approved"] = decide(*given, **named)
            return kept["approved"]

        patched.setattr(build_run, "decide", keeping)
        assert service.finish("ada") == "saved"
    approved = kept["approved"]
    ready_screen = service.overview()
    pages.append(build_review_view.page(ready_screen, lambda key, **values: f"{key} {values}", "csrf"))

    store = KnowledgeStore(dataclasses_replace(StoreSettings.from_config(svc), store_folder=str(folder / "store")))
    source, shown = layer_publish.publish_layer(
        approved, build_run.file_of(data, svc, "ready_file"), statements=made.outcome.statements,
        source_ids=tuple(sorted(databases)), svc=svc, data_root=data, store=store, egress=egress, actor="ada")
    auth = tr._auth(case)  # noqa: SLF001
    auth.grant_resource("analyst", [source.source_id])
    gate = af.make_gate(shown, AuthPolicySource(auth))
    engine, _entry, _admin = app_main.build_source_components(
        source, store=store, config=shown.load(), config_service=shown, pack={}, egress=egress,
        audit=AuditStore(folder / "audit.sqlite"), gate=gate, auth=auth)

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
    yield {"engine": Renamed(engine, approved.table_name, names), "raw": engine, "table": approved.table_name,
           "svc": svc, "data": data, "store": folder / "store", "model": model, "pages": pages, "screen": screen,
           "clicks": screen.get("clicks"), "service": service,
           "wanted": {r["id"]: r for r in expected.build_expected(calls_per_month=SIZE)}}
    case.doCleanups()


def _private_plan(real, **more) -> dict:
    return {"operation": gm.ROWS, "column": real["table"], "from": "2024-01-01", "to": "2025-11-30", **more}


def test_the_forty_questions_with_nothing_opened_by_hand(real):
    lines, wrong = [], []
    for name, record in real["wanted"].items():
        try:
            if name == "private_number":  # "which number called most often": a ranking of a private column
                got = tw.ask(real["raw"], _private_plan(
                    real, split=[f"{real['table']}.{make_data.PRIVATE_COLUMN}"], top=1))
            else:
                got = published._answer(real["engine"], name)  # noqa: SLF001 - the same questions
            refusal = ""
        except LookupError as exc:
            got, refusal = None, str(exc)
        if record["expect"] == "calculate":
            good = not refusal and sqlserver_check.same(got, record["answer"])
        else:
            good = bool(refusal)
        lines.append(f"{name}  {record['expect']}  {'ok' if good else 'NOT'}  {refusal[:170] or str(got)[:80]}")
        print(lines[-1], flush=True)
        if not good:
            wrong.append(f"{name}: {refusal or got} wanted {record['answer']}")
    assert not wrong, (len(wrong), wrong)
    assert len(lines) == 40
    assert sum(r["expect"] == "calculate" for r in real["wanted"].values()) == 31


def test_a_private_column_is_counted_and_nothing_else(real):
    table = real["table"]
    counted = tw.ask(real["raw"], _private_plan(real, operation=gm.DIFFERENT,
                                                column=f"{table}.{make_data.PRIVATE_COLUMN}"))[0][1]
    assert counted > 1
    for plan in (_private_plan(real, filters=[{"column": f"{table}.caller_id", "value": "caller-000001"}]),
                 _private_plan(real, split=[f"{table}.caller_id"]),
                 _private_plan(real, operation=gm.OP_MAX, column=f"{table}.caller_id")):
        with pytest.raises(LookupError, match="is private"):
            tw.ask(real["raw"], plan)


def _where(path) -> list:
    """(source table, column, a value) of every column of a database file that holds a planted value."""
    with closing(sqlite3.connect(path)) as db:
        names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        layout = {(r[0], r[1]): (r[2], r[3]) for r in db.execute(
            "SELECT l.physical_table,l.physical_column,t.source_name,l.column_name FROM copy_layout l "
            "JOIN copy_tables t USING(table_id)")} if {"copy_layout", "copy_tables"} <= names else {}
        found = []
        for table in sorted(names):
            for column in [r[1] for r in db.execute(f'PRAGMA table_info("{table}")')]:
                for value, in db.execute(f'SELECT "{column}" FROM "{table}"'):
                    if PRIVATE_VALUE.search(str(value).encode()):
                        found.append((*layout.get((table, column), (table, column)), value))
                        break
    return found


def _judged(real) -> list:
    return sorted({(p.payload.table.name, c.resource.name, c.privacy, str(c.comment))
                   for p in build_run.load_packages(real["data"], real["svc"]) if p.payload_kind == "TABLE"
                   for c in p.payload.columns if c.resource.name in ("call_id", "caller_id")})


def test_no_value_of_a_private_column_is_in_a_file_a_prompt_or_a_page(real):
    files = [path for folder in (real["data"], real["store"]) for path in folder.rglob("*") if path.is_file()]
    assert any(path.name.endswith(".sqlite") for path in files) and len(files) > 5
    found = {path.name: match.group(0) for path in files if (match := PRIVATE_VALUE.search(path.read_bytes()))}
    assert not found, (found, {p.name: _where(p) for p in files if p.name in found and p.suffix == ".sqlite"},
                       _judged(real))
    for text in (*real["model"].shown, *real["pages"]):
        assert not PRIVATE_VALUE.search(text.encode("utf-8")), text[:300]
    assert real["clicks"] <= 25, real["clicks"]
    assert any("BUILD-M-PRIVATE" in page for page in real["pages"])  # marked in "do all the entries mean the same"


def test_the_private_columns_page_of_a_new_build(real):
    columns = {c["name"]: c for c in real["service"].private_columns("ada")}
    for name in ("call_id", "caller_id", make_data.PRIVATE_COLUMN):
        assert columns[name]["counted"] and not columns[name]["open"] and columns[name]["reason"], columns.get(name)
    wanted = columns["caller_id"]["id"]
    assert real["service"].set_private_open("ada", wanted, True) == "saved"
    assert {c["name"]: c for c in real["service"].private_columns("ada")}["caller_id"]["open"]
    assert real["service"].set_private_open("ada", wanted, False) == "saved"


def test_a_missing_or_changed_key_asks_for_a_new_build_and_gives_no_figure(real, vault):
    held = dict(vault._data)  # noqa: SLF001
    try:
        for change in (vault._data.clear, lambda: vault._data.update({k: "00" * 32 for k in held})):  # noqa: SLF001
            change()
            assert not build_run.key_matches(real["data"], real["svc"])
            assert real["service"].overview() == {"screen": "key"}
            with pytest.raises(build_run.RunError, match="private_key_changed"):
                build_run.finish(real["data"], real["svc"], "ada")
    finally:
        vault._data.clear()  # noqa: SLF001
        vault._data.update(held)  # noqa: SLF001


class _Rows:
    """A connector that hands out one table."""

    def __init__(self, rows, basis="transaction_snapshot") -> None:
        self.rows, self.basis = rows, basis

    def stream_table(self, *, schema, table, columns, batch_size, timeout_sec, on_rows):
        on_rows(self.rows)
        return {"count": len(self.rows), "catalog_count": len(self.rows), "basis": self.basis}


def _coded_copy(path, values, basis="transaction_snapshot", **more):
    columns = (CopyColumn("c", "c", "int", private=True, coded=True),)
    with CopyBuilder(path, batch_size=500, largest_copy_bytes=10 ** 9, max_sqlite_columns=100) as copy:
        copy_from_connector(copy, connector=_Rows([(v,) for v in values], basis), schema="s", table="t", table_id="t",
                            columns=columns, timeout_sec=5.0, copy_table_template=topic_support.template("t", columns),
                            **more)
        copy.finish()
    with closing(sqlite3.connect(path)) as db:
        return [r[0] for r in db.execute("SELECT c1 FROM t1 ORDER BY row_ordinal")]


def test_a_small_value_set_cannot_be_guessed_from_the_copy(tmp_path, vault):
    values = range(1, 10_000)
    codes = _coded_copy(tmp_path / "a.sqlite", values)
    assert len(set(codes)) == 9_999
    raw = (tmp_path / "a.sqlite").read_bytes()
    for value in (1, 77, 4321, 9999):  # no plain hash, and no hash with an empty key, finds a value
        said = str(value).encode()
        for digest in (hashlib.sha256(said), hashlib.sha1(said), hashlib.md5(said), hmac.new(b"", said, hashlib.sha256)):
            assert digest.digest()[:8] not in raw and digest.hexdigest()[:16].encode() not in raw
    held = dict(vault._data)  # noqa: SLF001
    vault._data.clear()  # noqa: SLF001 - another installation has another key
    try:
        assert not set(codes) & set(_coded_copy(tmp_path / "b.sqlite", values))
    finally:
        vault._data.clear()  # noqa: SLF001
        vault._data.update(held)  # noqa: SLF001
    assert private_codes.normalised(7) == private_codes.normalised("7") == private_codes.normalised(7.0) == "7"
    assert private_codes.normalised("007") == "007"


def test_equal_row_counts_without_a_snapshot_are_no_proof_of_one_moment(tmp_path, vault):
    with pytest.raises(CopyWriteError, match="source_changed_during_copy"):
        _coded_copy(tmp_path / "a.sqlite", [1, 2], basis="unestablished")
    _coded_copy(tmp_path / "a.sqlite", [1, 2], basis="unestablished", accept_unaligned=True)
    with closing(sqlite3.connect(tmp_path / "a.sqlite")) as db:
        assert db.execute("SELECT consistency_basis FROM copy_tables").fetchone()[0] == "not_one_common_moment"


def test_correction_marks_sort_exactly_over_several_columns():
    early, late = "2025-05-01T10:00:00.000001", "2025-05-01T10:00:00.000002"
    assert order_key(late, True) > order_key(early, True) and order_key(late, False) < order_key(early, False)
    assert order_key(-2, True) < order_key(1, True) < order_key(10, True)
    assert order_key("2025-05-01T12:00:00+02:00", True) == order_key("2025-05-01T10:00:00+00:00", True)
    for unreadable in ("later", "2025-05-01T10:00:00.0000001"):
        with pytest.raises(ConversionError, match="marker_unreadable"):
            order_key(unreadable, True)


def test_readiness_is_kept_group_by_group(tmp_path):
    one, two = (dt.date(2024, 1, 1), dt.date(2024, 2, 1)), (dt.date(2025, 1, 1), dt.date(2025, 2, 1))
    with closing(sqlite3.connect(tmp_path / "ready.sqlite")) as db:
        write_readiness(db, Readiness("a", {"a": "day"}, proven={"a": [one]}), "first")
        write_readiness(db, Readiness("b", {"b": "when"}, proven={"b": [two]}), "second")
        assert read_readiness(db, "first").usable("a") == [one] and read_readiness(db, "second").usable("b") == [two]
        with pytest.raises(ValueError, match="several_groups"):
            read_readiness(db)


def test_stop_ends_a_running_read_and_one_transaction_holds_all_tables(tmp_path):
    path = tmp_path / "source.sqlite"
    with closing(sqlite3.connect(path)) as db:
        for name in ("a", "b"):
            db.execute(f"CREATE TABLE {name} (n INTEGER)")
            db.executemany(f"INSERT INTO {name} VALUES (?)", ((i,) for i in range(5_000)))
        db.commit()
    svc = ConfigService.for_settings_file(tmp_path / "settings.yaml")
    egress = EgressGuard.from_config(svc.load(), config_service=svc, audit_db_path=tmp_path / "egress.sqlite",
                                     last_block_path=tmp_path / "block.json")
    connector = ReadOnlySqlConnector.for_sqlite(path, allowed_tables=["a", "b"], config_service=svc, egress_guard=egress)
    assert connector.test_connection().ok

    def read(table, on_rows):
        return connector.stream_table(schema="main", table=table, columns=("n",), batch_size=100, timeout_sec=60.0,
                                      on_rows=on_rows)

    connector.hold_snapshot()
    assert read("a", lambda rows: None)["basis"] == "transaction_snapshot"
    with closing(sqlite3.connect(path, timeout=0.1)) as writer:
        writer.execute("INSERT INTO b VALUES (-1)")
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            writer.commit()  # the read transaction of the first table still holds the file
    assert read("b", lambda rows: None)["count"] == 5_000
    batches: list = []

    def stop(rows):
        batches.append(len(rows))
        assert cancel_running_reads() == 1

    with pytest.raises(ReadStopped):
        read("a", stop)
    assert batches == [100] and cancel_running_reads() == 0
    connector.close()
