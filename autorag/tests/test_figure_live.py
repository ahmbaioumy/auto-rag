"""figexec: the published layer of the app's own Build, and the same data read from the source with the admin's switch on.

Every number must be the same both ways (and the expected one), or be refused with its reason. With FIGEXEC_SQL=1 (a GitHub
runner with its own SQL Server) the source is an SQL Server database and both ways are asked; without it the source is a
SQLite file and only the published layer is asked. Invented data only; the choices are typed by hand."""

from __future__ import annotations

import contextlib
import dataclasses
import datetime as dt
import math
import sqlite3
import unittest
from pathlib import Path
from typing import Any

import pytest

from autorag.engine import answer_engine as ae
from autorag.engine import business_figures as bf
from autorag.engine import figure_choice as fc
from autorag.engine import figure_execution as fx
from autorag.engine import generated_measures as gm
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_figure_execution as small
from autorag.tests.figcap import bind
from autorag.tests.figcap.test_figcap import _cases
from autorag.tests.figcap.test_figcap_app import REASONS
from autorag.tests.figure_layer_world import SQL, USER, LayerWorld, Server

if not SQL:  # the socket guard of the other tests; with an SQL Server the app's own guard has to let that one through
    setUpModule = tr.setUpModule  # noqa: N816
    tearDownModule = tr.tearDownModule  # noqa: N816

WAYS = (False, True) if SQL else (False,)


def _way(live: bool) -> str:
    return "live" if live else "layer"


def _world(tmp_path: Path, database: Path, specs: dict[str, bf.Spec], **more: Any) -> LayerWorld:
    return LayerWorld(tmp_path, database, specs, server=Server(database) if SQL else None, **more)


def _said(world: LayerWorld, plan: Any, live: bool) -> tuple[Any, Any]:
    """(rows by label, None) or (None, (message id, message)) of one way."""
    if isinstance(plan, fc.Refusal):
        return None, (plan.message_id, plan.message)
    world.live_on = live
    try:
        result = fx.execute_rows(plan, USER, world.engine)
    finally:
        world.live_on = False
    if result.answer.message_id:
        return None, (result.answer.message_id, result.answer.message)
    if live:  # the answer says itself where its figures were read
        assert any(note.kind.startswith("read_live") for note in result.answer.answer_notes), result.answer.note_texts
    return {"|".join(labels): float(value) for labels, value in result.rows}, None


def _near(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)


def _alike(one: dict[str, float], two: dict[str, float]) -> bool:
    return one.keys() == two.keys() and all(_near(one[k], two[k]) for k in one)


def test_the_independent_cases_from_the_layer_and_from_the_source(tmp_path):
    # the published layer has no own number of a list of single lines, so deliveries are counted by their different
    # delivery numbers: the same figure (the numbers are all different)
    specs = {**bind.SPECS, "delivery_count": bf.Spec("Deliveries", "different delivery numbers", bf.DIFFERENT, "deliveries",
                                                     add=("delivery_id",), date="delivered_on", source=bf.ADMIN)}
    world = _world(tmp_path, bind._database(tmp_path / "parcels.sqlite"), specs, not_persons=("weight",))  # noqa: SLF001
    wrong: list[str] = []
    untrue: list[str] = []  # refused, but not for the reason that holds: the source must name it as the layer does
    try:
        dims = world.dimensions()
        figures = []
        for name, spec in specs.items():
            figure = world.figures[name]
            print("FIGURE", name, figure and (figure.state, figure.blocked))
            figures.append(dataclasses.replace(
                figure, name=name,
                split_ids=tuple(dims[(spec.table, c)] for c in bind.SPLITS[name] if (spec.table, c) in dims),
                filter_ids=tuple(dims[(spec.table, c)] for c in bind.FILTERS[name] if (spec.table, c) in dims)))
        for live in WAYS:
            right, refused = 0, []
            for case in _cases():
                binding = world.binding(case.get("today", "2024-04-15"))
                plan = fc.compile_choice(bind.translate(case["choice"], figures, binding), figures, binding)
                said, why = _said(world, plan, live)
                if case["kind"] == "refusal":
                    if said is not None:
                        wrong.append(f"{_way(live)} {case['id']}: expected a refusal, app {said}")
                    elif why[0] == REASONS[case["reason_kind"]]:
                        right += 1
                    else:
                        refused.append(f"{case['id']} (expected {case['reason_kind']}): {why}")
                        if case["reason_kind"] == "incomplete_measure":
                            untrue.append(f"{_way(live)} {case['id']}: {why}")
                    continue
                expected = case["expected"]["value"]
                if said is None:
                    refused.append(f"{case['id']}: {why}")
                elif _alike(said, expected) if isinstance(expected, dict) else \
                        len(said) == 1 and _near(next(iter(said.values())), expected):
                    right += 1
                else:
                    wrong.append(f"{_way(live)} {case['id']}: expected {expected}, app {said}")
            print(f"PROOF figcap {_way(live)}: {right} right, {len(refused)} refused, "
                  f"{sum(w.startswith(_way(live)) for w in wrong)} wrong", flush=True)
            for line in refused:
                print("REFUSED figcap", _way(live), line, flush=True)
    finally:
        world.close()
    for line in wrong:
        print("WRONG", line, flush=True)
    assert wrong == []
    assert untrue == []


def _factored(path: Path) -> Path:
    """The parcel file of the independent cases, the planned weight kept with two decimals (the layer then keeps it in
    whole hundredths, which the source does not)."""
    bind._database(path)  # noqa: SLF001
    with contextlib.closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("ALTER TABLE daily_plan RENAME TO old_plan")
        conn.execute("CREATE TABLE daily_plan (planned_on DATE NOT NULL, depot TEXT NOT NULL, "
                     "planned_kg DECIMAL(10,2) NOT NULL)")
        conn.execute("INSERT INTO daily_plan SELECT * FROM old_plan")
        conn.execute("DROP TABLE old_plan")
    return path


def test_typed_conditions_statements_and_stored_lines_from_the_layer_and_from_the_source(tmp_path):
    database = _factored(tmp_path / "factord.sqlite")
    specs = {name: bind.SPECS[name] for name in ("weight_total", "late_rate", "plan_total")}
    world = _world(tmp_path, database, specs, not_persons=("weight",))
    wrong: list[str] = []
    try:
        figures = {name: f for name, f in world.figures.items() if f is not None and f.state == bf.APPROVED}
        assert sorted(figures) == sorted(specs), {n: f and (f.state, f.blocked) for n, f in world.figures.items()}
        dims = world.dimensions()
        depot, vehicle = dims[("deliveries", "depot")], dims[("deliveries", "vehicle_type")]
        planned = dims[("daily_plan", "depot")]
        january = small._period("2024-01-30", "2024-02-01")  # noqa: SLF001
        march = small._period("2024-03-01", "2024-04-01")  # noqa: SLF001
        of = small._filter  # noqa: SLF001
        jan = "delivered_on IN ('2024-01-30', '2024-01-31')"
        choices = (
            ("one figure", "weight_total", (january,), f"SELECT SUM(weight_kg) FROM deliveries WHERE {jan}"),
            ("a ratio", "late_rate", (january,), f"SELECT 100.0 * SUM(late) / SUM(one) FROM deliveries WHERE {jan}"),
            ("two values", "weight_total", (of(depot, "in", "Harbor", "Hill"),), "SELECT SUM(weight_kg) FROM deliveries"),
            ("all but one", "weight_total", (of(vehicle, "not_in", "bike"),),
             "SELECT SUM(weight_kg) FROM deliveries WHERE vehicle_type = 'van'"),
            ("a number condition", "weight_total", (of("deliveries.weight_kg", ">", 10),),
             "SELECT SUM(weight_kg) FROM deliveries WHERE weight_kg > 10"),
            ("several numbers", "weight_total", (of("deliveries.weight_kg", "in", 10, 5),),
             "SELECT SUM(weight_kg) FROM deliveries WHERE weight_kg IN (10, 5)"),
            ("two decimals", "plan_total", (of("daily_plan.planned_kg", ">", 20.5),),
             "SELECT SUM(planned_kg) FROM daily_plan WHERE planned_kg > 20.5 AND depot <> 'TOTAL'"),
            ("per month", "weight_total", (small._split("month"),),  # noqa: SLF001
             "SELECT substr(delivered_on, 1, 7), SUM(weight_kg) FROM deliveries GROUP BY 1"),
            ("per depot", "weight_total", (march, small._split(depot)),  # noqa: SLF001
             "SELECT depot, SUM(weight_kg) FROM deliveries WHERE delivered_on LIKE '2024-03%' GROUP BY 1"),
            ("the planned total", "plan_total", (january,),
             "SELECT SUM(planned_kg) FROM daily_plan WHERE planned_on IN ('2024-01-30', '2024-01-31') AND depot <> 'TOTAL'"),
            ("the stored total line", "plan_total",
             (january, {"t": "stored", "dimension": planned, "value": "TOTAL", "e": []}),
             "SELECT SUM(planned_kg) FROM daily_plan WHERE planned_on IN ('2024-01-30', '2024-01-31') AND depot = 'TOTAL'"),
        )

        def plan_of(name: str, parts: tuple) -> Any:
            return fc.compile_choice({"action": "answer", "figure": figures[name].id, "e": [], "parts": list(parts)},
                                     list(figures.values()), world.binding("2024-04-15"))

        def hand(statement: str) -> dict[str, float]:
            with contextlib.closing(sqlite3.connect(database)) as conn:
                return {"|".join(str(c) for c in row[:-1]): float(row[-1]) for row in conn.execute(statement)}

        def asked(live: bool, plan: Any) -> Any:
            world.live_on = live
            try:
                return fx.execute_rows(plan, USER, world.engine)
            finally:
                world.live_on = False

        for live in WAYS:
            right, refused = 0, []
            for label, name, parts, statement in choices:
                said, why = _said(world, plan_of(name, parts), live)
                want = hand(statement)
                if said is None:
                    refused.append(f"{label}: {why}")
                elif (_alike(said, want) if len(want) > 1 else
                      len(said) == 1 and _near(next(iter(said.values())), next(iter(want.values())))):
                    right += 1
                else:
                    wrong.append(f"{_way(live)} {label}: expected {want}, app {said}")
            print(f"PROOF conditions {_way(live)}: {right} right, {len(refused)} refused", flush=True)
            for text in refused:
                print("REFUSED conditions", _way(live), text, flush=True)

        # a statement: the same verdict both ways, and never right with a missing day
        total = int(hand(f"SELECT SUM(weight_kg) FROM deliveries WHERE {jan}")[""])
        for label, parts, expected in (
                ("right", (january, {"t": "claim", "relation": "eq", "number": total, "e": []}), "true"),
                ("not right", (january, {"t": "claim", "relation": "lt", "number": total, "e": []}), "false"),
                ("a day is missing", (march, {"t": "claim", "relation": "gt", "number": 1, "e": []}), "unknown")):
            for live in WAYS:
                result = asked(live, plan_of("weight_total", parts))
                found = [dict(n.values)["verdict"] for n in result.answer.answer_notes if n.kind == "claim_verdict"]
                verdict = found[0] if found else "unknown"
                print("VERDICT", _way(live), label, verdict, result.answer.message or result.answer.note_texts, flush=True)
                if verdict != expected and not (live and verdict == "unknown"):
                    wrong.append(f"{_way(live)} statement {label}: {verdict}")

        # the days with data are said alike both ways
        for live in WAYS:
            result = asked(live, plan_of("weight_total", (march,)))
            notes = [dict(n.values) for n in result.answer.answer_notes if n.kind == "days_with_data"]
            print("DAYS", _way(live), notes, result.answer.message, flush=True)
            if result.answer.message_id is None and [(n["have"], n["asked"]) for n in notes] != [(4, 31)]:
                wrong.append(f"{_way(live)} days said: {notes}")

        # the existing question way with a condition on a column of two decimals (not a typed choice)
        want = hand("SELECT SUM(planned_kg) FROM daily_plan WHERE planned_kg = 20 AND depot <> 'TOTAL'")[""]
        print("SCALES", world.engine.catalogue_now().topic.scales, flush=True)
        for live in WAYS:
            world.live_on = live
            found = world.engine.calculate({"operation": gm.OP_SUM, "column": "daily_plan.planned_kg", "split": [], "top": 0,
                                            "year": 0, "month": 0,
                                            "filters": [{"column": "daily_plan.planned_kg", "value": "20"}]}, USER)
            world.live_on = False
            said = [float(value) for _, value in found.rows]
            print("QUESTION WAY planned_kg = 20", _way(live), said, want, found.answer.message, flush=True)
            if said and not _near(said[0], want):
                wrong.append(f"{_way(live)} planned_kg = 20: {said} for {want}")
    finally:
        world.close()
    for line_ in wrong:
        print("WRONG", line_, flush=True)
    assert wrong == []

