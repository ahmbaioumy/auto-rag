"""The way to a published layer: the one table -> staging -> ONE commit -> the 40 questions through AnswerEngine alone."""
from __future__ import annotations

import datetime as dt
import json
import os
import random
import sqlite3
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from autorag.engine import answer_engine as ae
from autorag.engine import generated_measures as gm
from autorag.engine import package_publish, topic_answers
from autorag.engine.mapped_relation import materialize
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_topic_parcels as parcels
from autorag.tests import topic_calls as tc
from autorag.tests import topic_world as tw
from scripts.coredata import expected, make_data, sqlserver_check

SIZE = int(os.environ.get("CORE_MAP_SIZE", "100"))
setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    import unittest

    case = unittest.TestCase()
    folder = tmp_path_factory.mktemp("published")
    copy, found = tc.copy(folder, SIZE)
    approved = tc.approved(found)
    materialize(copy, approved)
    world = tw.Topic(case, copy, approved)
    world.prepare()
    real = tw.real_store(folder, world.svc)
    world.publish(real)
    yield {"world": world, "real": real, "copy": copy, "engine": tw.engine(world, real), "folder": folder,
           "wanted": {r["id"]: r for r in expected.build_expected(calls_per_month=SIZE)}}
    case.doCleanups()


def _plan(operation: str, column: str, period, **more) -> dict:
    first, after = period
    return {"operation": operation, "column": "calls" if column == "calls" else f"calls.{column}",
            "from": first.isoformat(), "to": (after - dt.timedelta(1)).isoformat(), **more}


def _answer(engine, name: str) -> object:
    """Each question as one plan (two for a comparison), every figure calculated by the engine."""
    periods, columns, values = tc.NEEDS[name]

    def one(operation=gm.ROWS, column="calls", period=None, **more):
        rows = tw.ask(engine, _plan(operation, column, period or periods[0], **more))
        return rows[0][1] if rows else 0

    def pair(a, b) -> dict:
        return {"first": a, "second": b, "difference": b - a}

    def only(column: str, value: str) -> list:
        return [{"column": f"calls.{column}", "value": value}]

    if name in ("day_a", "day_b", "day_c", "calls_complete", "calls_2024", "calls_2025", "calls_dec_2025", "calls_jan_2026"):
        return one()
    if name == "day_compare":
        return pair(one(), one(period=periods[1]))
    if name in ("wait_2025", "wait_h1_2024", "wait_may_2024", "wait_total_all", "wait_jul_2024"):
        return one(gm.OP_SUM, "wait_seconds")
    if name in ("wait_avg_since_aug", "wait_avg_may_2025"):
        return one(gm.OP_AVG, "wait_seconds")
    if name in ("talk_avg_q1", "talk_avg_all"):
        return one(gm.OP_AVG, "talk_seconds")
    if name == "talk_march":
        return pair(one(gm.OP_AVG, "talk_seconds"), one(gm.OP_AVG, "talk_seconds", periods[1]))
    if name == "callers_all":
        return one(gm.DIFFERENT, "caller_id")
    if name == "resolved_share":
        return one(gm.OP_AVG, "resolved")
    if name == "top_months":
        rows = tw.ask(engine, _plan(gm.ROWS, "calls", periods[0], split=["month"], top=5))
        ordered = sorted(rows, key=lambda row: -row[1])
        return [{"month": labels[0], "calls": value} for labels, value in ordered]
    if name == "jan_feb_2024":
        return pair(one(period=tc.span("2024-01", "2024-01")), one(period=tc.span("2024-02", "2024-02")))
    if name.startswith(("priority_", "overflow_")):
        return one(filters=only("service_class", values[0][1]))
    if name == "queue_billing":
        return one(filters=only("queue_name", "Billing"))
    if name in ("queue_top", "team_best"):
        column, operation, of = (("queue_name", gm.ROWS, "calls") if name == "queue_top"
                                 else ("team_name", gm.OP_AVG, "resolved"))
        rows = tw.ask(engine, _plan(operation, of, periods[0], split=[f"calls.{column}"], top=1))
        return {"name": rows[0][0][0], "calls" if name == "queue_top" else "share": rows[0][1]}
    if name == "queue_wait":
        return one(gm.OP_AVG, "wait_seconds", filters=only("queue_name", "Technical Help"))
    if name == "team_amber":
        return one(filters=only("team_name", "Team Amber"))
    if name == "orders_q1":
        return pair(one(filters=only("queue_name", "Orders")), one(period=periods[1], filters=only("queue_name", "Orders")))
    if name == "voice_all":
        return one(filters=only("channel", "voice"))
    if name == "callback_share":
        return one(filters=only("channel", "callback")) / one()
    if name in ("survey_2025", "survey_2024"):
        return one(gm.OP_AVG, "survey_score")
    if name in ("post_work", "post_work_2024"):
        return one(gm.OP_SUM, "post_call_work_seconds")
    if name == "private_number":  # "which number called most often": a ranking of a private column, not a count
        return one(split=[f"calls.{make_data.PRIVATE_COLUMN}"], top=1)
    raise KeyError(name)


def test_the_forty_questions_on_the_published_layer(built):
    lines, wrong = [], []
    only = [n for n in os.environ.get("CORE_MAP_ONLY", "").split(",") if n]
    for name, record in built["wanted"].items():
        if only and name not in only:
            continue
        try:
            got, refusal = _answer(built["engine"], name), ""
        except LookupError as exc:
            got, refusal = None, str(exc)
        if record["expect"] == "calculate":
            good = not refusal and sqlserver_check.same(got, record["answer"])
            verdict = "right" if good else "refused" if refusal else "WRONG"
        else:
            good = bool(refusal)
            verdict = "blocked" if good else "WRONG"
        lines.append((name, record["expect"], verdict, refusal[:200] or str(got)[:80]))
        if not good:
            wrong.append(f"{name}: {verdict} {refusal or got} wanted {record['answer']}")
    for line in lines:
        print("  ".join(str(part) for part in line))
    out = os.environ.get("CORE_MAP_OUT")
    if out:
        Path(out).mkdir(parents=True, exist_ok=True)
        Path(out, f"published-{SIZE}.json").write_text(json.dumps({"lines": lines, "wrong": wrong}, indent=1),
                                                       encoding="utf-8")
    assert not wrong, wrong
    if not only:
        assert len(lines) == 40


def test_random_ranges_agree_with_the_database(built):
    rng = random.Random(int(os.environ.get("CORE_RANDOM_SEED", "4")))
    with closing(sqlite3.connect(built["copy"])) as db:
        for _round in range(int(os.environ.get("CORE_RANDOM_ROUNDS", "6"))):
            first = dt.date(2024, 1, 1) + dt.timedelta(rng.randrange(600))
            after = min(first + dt.timedelta(rng.randrange(1, 420)), dt.date(2025, 12, 1))
            where = "FROM calls WHERE call_date>=? AND call_date<?"
            for operation, column, select in ((gm.ROWS, "calls", "COUNT(*)"), (gm.DIFFERENT, "caller_id",
                                              "COUNT(DISTINCT caller_id)"), (gm.OP_SUM, "talk_seconds", "SUM(talk_seconds)")):
                wanted = db.execute(f"SELECT {select} {where}", (first.isoformat(), after.isoformat())).fetchone()[0]
                got = tw.ask(built["engine"], _plan(operation, column, (first, after)))[0][1]
                assert sqlserver_check.same(got, wanted), (operation, column, first, after, got, wanted)


def test_the_cards_are_in_the_same_layer_and_hold_nothing_private(built):
    real = built["real"]
    generation = real.active_generation()
    with real.reader_for(generation) as reader:
        cards = reader.read_file(package_publish.CARDS_FILE).decode("utf-8")
    assert make_data.PRIVATE_COLUMN not in cards and "wait_seconds" in cards
    assert (real.gen_dir(generation) / topic_answers.FILE_NAME).is_file() and real.verify_generation(generation).ok


def test_a_publish_that_fails_leaves_the_old_layer_answering(built):
    world, real = built["world"], built["real"]
    before = real.active_generation()
    broken = built["folder"] / "no-such-file.sqlite"
    with pytest.raises(Exception):  # noqa: B017 - whatever stops it, nothing becomes valid
        package_publish.publish(world.store, real, topic_file=broken, facts_file=world.facts, cards=b"[]")
    assert real.active_generation() == before and real.verify_generation(before).ok
    assert tw.ask(built["engine"], _plan(gm.ROWS, "calls", tc.span("2024-01", "2024-01")))[0][1] > 0


def test_decimals_keep_their_scale(tmp_path_factory):
    import unittest

    case = unittest.TestCase()
    folder = tmp_path_factory.mktemp("money")
    delivered, truth = parcels.generate()
    paths = parcels.write_sources(folder, delivered)
    copy = folder / "copy.sqlite"
    found = parcels.copy_sqlite(paths, copy, decimals={"charge": (12, 4), "insured": (24, 4)})
    approved = parcels.approved(found)
    materialize(copy, approved)
    try:
        world = tw.Topic(case, copy, approved)
        world.prepare()
        real = tw.real_store(folder, world.svc)
        world.publish(real)
        engine = tw.engine(world, real)
        first, after = parcels.week_of(1), parcels.week_of(parcels.NO_TABLE[1])
        got = tw.ask(engine, {"operation": gm.OP_SUM, "column": "parcels.charge", "from": first.isoformat(),
                              "to": (after - dt.timedelta(1)).isoformat()})[0][1]
        charges = [v["charge"] for v in truth.values() if v["week"] < parcels.NO_TABLE[1]]
        assert Decimal(str(got)) == sum(charges)
        for operation, wanted in ((gm.OP_MIN, min(charges)), (gm.OP_MAX, max(charges)),
                                  (gm.OP_AVG, sum(charges) / len(charges))):
            said = tw.ask(engine, {"operation": operation, "column": "parcels.charge", "from": first.isoformat(),
                                   "to": (after - dt.timedelta(1)).isoformat()})[0][1]
            assert abs(Decimal(str(said)) - wanted) < Decimal("0.0001"), (operation, said, wanted)
    finally:
        case.doCleanups()


def test_the_reading_time_of_a_published_answer_is_that_of_its_copy(monkeypatch):
    monkeypatch.setattr(ae, "_excel_source_details", lambda *_: None)
    built_one = SimpleNamespace(decision=SimpleNamespace(plan=None))
    spec = SimpleNamespace(name="calls", metric_id="calls")
    now = dt.datetime(2026, 5, 2, 9, 0, tzinfo=dt.timezone.utc)
    for topic, expected_time in ((object(), "2026-05-01T06:00:00+00:00"), (None, now.isoformat())):
        engine = SimpleNamespace(_wall=lambda: now, _clean=str, _service=None, _catalogue=SimpleNamespace(
            topic=topic, read_at="2026-05-01T06:00:00+00:00", source_id="s"))
        lines = ae.AnswerEngine._source_lines(engine, ((spec, built_one),))
        assert [line.read_at for line in lines] == [expected_time]

