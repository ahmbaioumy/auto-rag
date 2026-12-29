"""The proof on the invented month tables: map by hand -> ONE table -> the 40 questions, the accounting, the mistakes.

CORE_MAP_SIZE: calls per month (default 100; GitHub runs 2000 and 20000). CORE_MAP_OUT: folder for the report.
"""
from __future__ import annotations

import dataclasses
import json
import os
import sqlite3
import tempfile
import time
from contextlib import closing
from pathlib import Path

import pytest

from autorag.engine import generated_measures as gm
from autorag.engine.copy_writer import CopyWriteError
from autorag.engine.execution_map import check_period, read_readiness
from autorag.engine.mapped_reconcile import reconcile
from autorag.engine.mapped_relation import calculate, materialize
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm
from autorag.tests import topic_calls as tc
from scripts.coredata import expected, sqlserver_check

SIZE = int(os.environ.get("CORE_MAP_SIZE", "100"))
setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    folder = tmp_path_factory.mktemp("topic")
    copy, found = tc.copy(folder, SIZE)
    started = time.monotonic()
    approved = tc.approved(found)
    result = materialize(copy, approved)
    print(f"\nbuilt {result.rows} rows of {result.source_rows} in {time.monotonic() - started:.1f} s")
    wanted = {r["id"]: r for r in expected.build_expected(calls_per_month=SIZE)}
    return {"folder": folder, "copy": copy, "found": found, "approved": approved, "result": result, "wanted": wanted}


def _asker(path: Path):
    def ask(sql: str, *values):
        with closing(sqlite3.connect(path)) as connection:
            return calculate(connection, sql, values)

    return ask


def _state(path: Path, name: str):
    periods, columns, values = tc.NEEDS[name]
    with closing(sqlite3.connect(path)) as connection:
        ready = read_readiness(connection)
    checks = [check_period(ready, columns, first, after, values) for first, after in periods]
    for state in ("not_possible", "partial", "complete"):
        for check in checks:
            if check.state == state:
                return state, check.reasons


def test_the_one_table_accounts_for_every_row(built):
    report = reconcile(built["copy"], built["approved"])
    print("\n" + report.report)
    assert report.ok, report.failures
    result = built["result"]
    assert report.totals[0] == report.totals[1] + report.totals[2] + report.totals[3] + report.totals[4]
    assert result.rows == sum(1 for _ in _asker(built["copy"])("SELECT 1 FROM calls"))
    assert result.superseded > 0 and result.rejected == 0
    assert not result.findings, result.findings
    plan = " ".join(row[-1] for row in _asker(built["copy"])("EXPLAIN QUERY PLAN SELECT COUNT(DISTINCT caller_id) FROM calls"))
    assert "COVERING INDEX" in plan and "TEMP B-TREE" not in plan, plan


class _Topic(trm._World):  # noqa: SLF001
    """The app's own engine on the one table (in a file of its own, so that the copy's parts are not offered as tables)."""

    def __init__(self, case, copy: Path) -> None:
        super().__init__(case)
        self.db = self.root / "topic.sqlite"
        with closing(sqlite3.connect(self.db)) as target:
            target.execute("ATTACH ? AS src", (str(copy),))
            definition = target.execute("SELECT sql FROM src.sqlite_master WHERE name=?", (tc.NAME,)).fetchone()[0]
            target.execute(definition)
            target.execute(f"INSERT INTO main.{tc.NAME} SELECT * FROM src.{tc.NAME}")
            target.commit()
        self.svc = trm._service(self.db)  # noqa: SLF001
        self.cfg = self.svc.load()
        self.hidden = ()


def test_the_forty_questions(built):
    import unittest

    case = unittest.TestCase()
    try:
        world = _Topic(case, built["copy"])
        auth = tr._auth(case)  # noqa: SLF001
        auth.grant_resource("analyst", [trm.SRC])
        world.build()
        gm.confirm_all_clear(world.store, world.model(), by="admin")
        engine = world.engine(auth)
        refused: list[str] = []

        def one(plan):
            result = engine.calculate(plan, "ann")
            if result.answer.message_id is not None or len(result.rows) != 1:
                raise LookupError(f"{result.answer.message_id}: {result.answer.message}")
            return result.rows[0][1] or 0

        app = tc.Engine(one)
        ask = _asker(built["copy"])
        lines, wrong = [], []
        only = [n for n in os.environ.get("CORE_MAP_ONLY", "").split(",") if n]  # one question while developing
        for name, record in built["wanted"].items():
            if only and name not in only:
                continue
            started = time.monotonic()
            state, reasons = _state(built["copy"], name)
            if record["expect"] != "calculate":
                verdict = "blocked, right reason" if state != "complete" and reasons else "WRONG"
                lines.append((name, record["expect"], verdict, state, "; ".join(reasons)[:200]))
            elif state != "complete":
                lines.append((name, "calculate", "limited", state, "; ".join(reasons)[:200]))
                wrong.append(name)
            else:
                plain = tc.by_sql(name, ask)
                way = "sql"
                try:
                    got = app.answer(name)
                    if got is not None:
                        way = "engine"
                        if not sqlserver_check.same(got, record["answer"]):
                            wrong.append(f"{name} engine {got}")
                except LookupError as exc:
                    refused.append(f"{name}: {exc}")
                right = sqlserver_check.same(plain, record["answer"])
                if not right:
                    wrong.append(f"{name} sql {plain} != {record['answer']}")
                lines.append((name, "calculate", "right" if right else "WRONG", way, ""))
            if lines[-1][2] == "WRONG":
                wrong.append(name)
            print(f"{name}: {time.monotonic() - started:.1f} s", flush=True)
        for line in lines:
            print("  ".join(str(part) for part in line))
        print("engine refused:", refused)
        out = os.environ.get("CORE_MAP_OUT")
        if out:
            Path(out).mkdir(parents=True, exist_ok=True)
            Path(out, f"questions-{SIZE}.json").write_text(json.dumps({"lines": lines, "engine_refused": refused,
                                                                        "wrong": wrong}, indent=1), encoding="utf-8")
        assert not wrong, wrong
        if only:
            return
        assert len(lines) == 40
        assert sum(line[3] == "engine" for line in lines) >= 20, refused
    finally:
        case.doCleanups()


def _variant(built, name: str, **changes):
    copy = built["folder"] / f"{name}.sqlite"
    copy.write_bytes(built["copy"].read_bytes())
    approved = tc.approved(built["found"], **changes)
    return copy, approved, materialize(copy, approved)


def _blocked(result, code: str) -> bool:
    return any(block.code == code for block in result.readiness.blocks)


def test_wrong_factor_left_in_minutes_is_blocked(built):
    copy, _map, result = _variant(built, "factor1", wait_factor="1")
    assert _blocked(result, "values_not_converted") or _blocked(result, "unit_jump")
    assert _state(copy, "wait_2025")[0] != "complete"


def test_wrong_factor_hundred_is_far_names_sixty_and_waits_for_a_second_yes(built):
    copy, approved, result = _variant(built, "factor100", wait_factor="100")
    assert not sqlserver_check.same(tc.by_sql("wait_2025", _asker(copy)), built["wanted"]["wait_2025"]["answer"])
    found = result.plausibility["wait_seconds"]
    assert found.result == "far" and found.applied_factor == 100 and found.better_factor == 60, found
    assert _blocked(result, "conversion_better") and _state(copy, "wait_2025")[0] != "complete"
    confirmed = materialize(copy, dataclasses.replace(approved, confirmed_far=frozenset({"wait_seconds"})))
    assert not _blocked(confirmed, "conversion_better") and any(f.startswith("conversion_far") for f in confirmed.findings)


def test_the_right_factor_is_near_in_every_column(built):
    assert {k: v.result for k, v in built["result"].plausibility.items() if v.result == "far"} == {}
    assert built["result"].plausibility["wait_seconds"].result == "near"


@pytest.mark.parametrize("which", ["new", "old"])
def test_one_code_meaning_for_all_months_is_blocked(built, which):
    priority = {"new": tc._NEW_PRIORITY, "old": tc._OLD_PRIORITY}[which]
    copy, _map, result = _variant(built, f"codes-{which}", priority=priority)
    assert _blocked(result, "code_set_differs" if which == "new" else "values_not_converted")
    assert _state(copy, "priority_2024")[0] != "complete"


def test_a_repeated_delivery_counted_twice_is_blocked(built):
    copy, _map, result = _variant(built, "keep", repeat="keep_all")
    assert _blocked(result, "identity_repeats")
    assert _state(copy, "calls_2024")[0] != "complete"


def test_an_ignored_correction_is_blocked(built):
    copy, _map, result = _variant(built, "nocorrection", correction=False)
    assert _blocked(result, "conflicting_rows")
    assert _state(copy, "wait_may_2024")[0] != "complete"


def test_one_month_left_out_is_not_a_full_year(built):
    copy, _map, _result = _variant(built, "leftout", leave_out="calls_2024_06")
    state, reasons = _state(copy, "calls_2024")
    assert state == "partial" and reasons


def test_average_of_averages_and_added_distinct_counts_differ(built):
    ask = _asker(built["copy"])
    where = "FROM calls WHERE call_date>='2024-01-01' AND call_date<'2025-12-01'"
    of_averages = ask(f"SELECT AVG(a) FROM (SELECT AVG(talk_seconds) a {where} GROUP BY substr(call_date,1,7))")[0][0]
    assert not sqlserver_check.same(of_averages, built["wanted"]["talk_avg_all"]["answer"])
    added = ask(f"SELECT SUM(n) FROM (SELECT COUNT(DISTINCT caller_id) n {where} GROUP BY substr(call_date,1,7))")[0][0]
    assert added != built["wanted"]["callers_all"]["answer"]


def test_a_missing_table_in_the_copy_blocks_its_month(built):
    database = sorted({d for d, _t in built["found"]})[0]
    found = dict(built["found"])
    table_id, ids = found.pop((database, "calls_2024_03"))
    with tempfile.TemporaryDirectory(dir=built["folder"]) as folder:
        copy = Path(folder) / "c.sqlite"
        copy.write_bytes(built["copy"].read_bytes())
        with closing(sqlite3.connect(copy)) as connection:
            connection.execute("DELETE FROM copy_tables WHERE table_id=?", (table_id,))
            connection.commit()
        result = materialize(copy, tc.approved(built["found"]))
    assert _blocked(result, "table_missing") and ids


def test_a_number_beyond_63_bits_is_a_named_refusal(tmp_path):
    with closing(sqlite3.connect(tmp_path / "n.sqlite")) as connection:
        connection.execute("CREATE TABLE t (v INTEGER)")
        connection.executemany("INSERT INTO t VALUES(?)", [(2 ** 62,), (2 ** 62,)])
        with pytest.raises(CopyWriteError, match="larger than"):
            calculate(connection, "SELECT SUM(v) FROM t")
