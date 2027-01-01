"""figexec: a typed choice of a confirmed figure calculated through the app's guarded path, every expected number from SQL
on the same small invented file. The names are invented and the code under test holds none of them."""

from __future__ import annotations

import contextlib
import dataclasses
import datetime as dt
import sqlite3
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

from autorag.engine import answer_engine as ae
from autorag.engine import answer_model as am
from autorag.engine import business_figures as bf
from autorag.engine import catalogue as cg
from autorag.engine import generated_measures as gm
from autorag.engine import figure_choice as fc
from autorag.engine import figure_execution as fx
from autorag.engine import knowledge_build as kb
from autorag.engine import metric_builder as mb
from autorag.engine import metric_guards as mg
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as rm

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816

TODAY = dt.date(2026, 4, 15)
QUEUES = ("Amber", "Birch", "Cedar")


def _db(path: Path) -> Path:
    """Deliveries of two months and one day of April (an unfinished month), one day without a line, a queue whose lines
    of one day divide by nothing, and a plan with a stored TOTAL row."""
    with contextlib.closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TABLE slots (day DATE NOT NULL, queue_name TEXT NOT NULL, offered INTEGER NOT NULL, "
                     "in_time INTEGER NOT NULL, short INTEGER NOT NULL)")
        conn.execute("CREATE TABLE plan_lines (day DATE NOT NULL, line_name TEXT NOT NULL, planned INTEGER NOT NULL)")
        rows, plan = [], []
        start = dt.date(2026, 2, 1)
        for number in range((dt.date(2026, 4, 2) - start).days):
            day = start + dt.timedelta(days=number)
            if day == dt.date(2026, 3, 9):
                continue
            total = 0
            for at, queue in enumerate(QUEUES):
                for slot in range(1 + at):
                    offered = 10 + (number * 7 + at * 13 + slot) % 40
                    short = (number + at) % 3
                    if day == dt.date(2026, 2, 14) and queue == "Cedar":
                        offered = short = 2  # nothing is left to divide by
                    rows.append((day.isoformat(), queue, offered, max(0, offered - short - 3), short))
                plan.append((day.isoformat(), queue, 20 + at + number % 5))
                total += 20 + at + number % 5
            plan.append((day.isoformat(), "TOTAL", total))
        conn.executemany("INSERT INTO slots VALUES (?,?,?,?,?)", rows)
        conn.executemany("INSERT INTO plan_lines VALUES (?,?,?)", plan)
    return path


class _World(rm._World):  # noqa: SLF001 - the same real Build and engine parts, another file
    def __init__(self, case: unittest.TestCase) -> None:
        original = rm._db  # noqa: SLF001
        rm._db = _db  # noqa: SLF001
        try:
            super().__init__(case)
        finally:
            rm._db = original  # noqa: SLF001
        self.hidden = ()
        self.build()


SPECS = (
    bf.Spec("Service level", "share answered in time", bf.RATIO, "slots", add=("in_time",), over_add=("offered",),
            over_subtract=("short",), unit=bf.PERCENT, date="day", source=bf.ADMIN),
    bf.Spec("Offered", "calls offered", bf.TOTAL, "slots", add=("offered",), date="day", source=bf.ADMIN),
    bf.Spec("Served", "offered less short", bf.TOTAL, "slots", add=("offered",), subtract=("short",), date="day",
            source=bf.ADMIN),
    bf.Spec("Planned", "planned work", bf.TOTAL, "plan_lines", add=("planned",), date="day",
            leave_out=(("line_name", "TOTAL"),), source=bf.ADMIN),
)


def _approve(world: _World) -> tuple[Any, list[bf.ApprovedFigure]]:
    gm.confirm_all_clear(world.store, world.model(), by="admin")  # "Use the recommended choices"
    am.accept_recommended(world.store, world.model, by="admin")
    build = world.model()
    records = bf.merge([], SPECS)
    chosen = [r for record in records for r in bf.decide(records, record.ident, bf.APPROVED)]
    kb.save_confirmations(world.store, bf.confirmations_of(chosen, build, by="admin"))
    build = world.model()
    figures = bf.compile_figures(build, bf.stored_records(world.store), lambda key, **values: key)
    for figure in figures:
        print("FIGURE", figure.name, figure.state, figure.blocked, figure.split_ids)
    for entry in build.entries:
        print("ENTRY", entry.id, entry.role, entry.operations)
    return build, [f for f in figures if f.state == bf.APPROVED]


def _period(start: str, until: str) -> dict[str, Any]:
    return {"t": "period", "from": start, "until": until, "e": []}


def _filter(dimension: str, op: str, *values: Any) -> dict[str, Any]:
    return {"t": "filter", "dimension": dimension, "op": op, "values": list(values), "e": []}


def _split(*names: str) -> dict[str, Any]:
    return {"t": "split", "dimensions": list(names), "e": []}


def _rank(direction: str, n: int = 1) -> dict[str, Any]:
    return {"t": "rank", "direction": direction, "n": n, "ties": "all", "e": []}


LEVEL = "100.0 * SUM(in_time) / (SUM(offered) - SUM(short))"
FEB = _period("2026-02-01", "2026-03-01")
MAR = _period("2026-03-01", "2026-04-01")


class Execution(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.case = unittest.TestCase()
        cls.world = _World(cls.case)
        cls.auth = tr._auth(cls.case)  # noqa: SLF001
        cls.auth.grant_resource("analyst", [rm.SRC])
        _, figures = _approve(cls.world)
        cls.figures = {f.name: f for f in figures}
        cls.engine = cls.world.engine(cls.auth)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.case.doCleanups()

    # ------------------------------------------------------------------------------------------------ helpers
    def dimension(self, table: str, column: str) -> str:
        return next(d.id for d in self.engine.catalogue_now().model.dimensions if (d.table, d.column) == (table, column))

    def choice(self, name: str, *parts: dict[str, Any]) -> dict[str, Any]:
        return {"action": "answer", "figure": self.figures[name].id, "e": [], "parts": list(parts)}

    def compare(self, op: str, name: str, *parts: dict[str, Any]) -> dict[str, Any]:
        return {"t": "compare", "op": op, "other": {"figure": self.figures[name].id, "e": [], "parts": list(parts)}, "e": []}

    def plan(self, choice: dict[str, Any]) -> Any:
        return fc.compile_choice(choice, list(self.figures.values()), fx.binding_of(self.engine, TODAY))

    def run_choice(self, choice: dict[str, Any], who: str = "ann") -> Any:
        plan = self.plan(choice)
        self.assertNotIsInstance(plan, fc.Refusal, getattr(plan, "message", ""))
        return fx.execute_rows(plan, who, self.engine)

    def sql(self, statement: str) -> list[tuple]:
        with contextlib.closing(sqlite3.connect(self.world.db)) as conn:
            return conn.execute(statement).fetchall()

    def same(self, result: Any, statement: str) -> None:
        """The rows as (labels, value) equal to the rows of the statement (last column the value), in any order."""
        self.assertIsNone(result.answer.message_id, result.answer.message)
        want = sorted((tuple(str(c) for c in row[:-1]), Decimal(str(row[-1]))) for row in self.sql(statement))
        got = sorted((tuple(labels), Decimal(str(value))) for labels, value in result.rows)
        self.assertEqual([g[0] for g in got], [w[0] for w in want])
        for (_, value), (_, true) in zip(got, want):
            self.assertAlmostEqual(float(value), float(true), places=7)

    def refused(self, result: Any, message_id: str) -> None:
        self.assertEqual(result.answer.message_id, message_id, result.answer.message or result.answer.text)
        self.assertEqual(result.rows, ())

    # ------------------------------------------------------------------------------------------------ numbers
    def test_ratio_of_sums_for_a_period_and_a_queue(self) -> None:
        where = "WHERE day >= '2026-02-01' AND day < '2026-03-01'"
        self.same(self.run_choice(self.choice("Service level", FEB)), f"SELECT {LEVEL} FROM slots {where}")
        queue = _filter(self.dimension("slots", "queue_name"), "in", "Birch")
        self.same(self.run_choice(self.choice("Service level", MAR, queue)),
                  f"SELECT {LEVEL} FROM slots WHERE day >= '2026-03-01' AND day < '2026-04-01' AND queue_name = 'Birch'")

    def test_no_period_means_all_the_data_and_the_end_of_a_range_is_not_in_it(self) -> None:
        self.same(self.run_choice(self.choice("Offered")), "SELECT SUM(offered) FROM slots")
        self.same(self.run_choice(self.choice("Offered", _period("2026-02-03", "2026-02-05"))),
                  "SELECT SUM(offered) FROM slots WHERE day IN ('2026-02-03', '2026-02-04')")

    def test_relative_periods_are_counted_from_the_given_clock(self) -> None:
        last = {"t": "relative", "unit": "month", "offset": -1, "count": 1, "e": []}
        self.same(self.run_choice(self.choice("Offered", last)),
                  "SELECT SUM(offered) FROM slots WHERE day >= '2026-03-01' AND day < '2026-04-01'")
        year = {"t": "relative", "unit": "year", "offset": 0, "count": 1, "e": []}
        self.same(self.run_choice(self.choice("Offered", year)), "SELECT SUM(offered) FROM slots")

    def test_one_value_or_another_and_all_but_some(self) -> None:
        dim = self.dimension("slots", "queue_name")
        self.same(self.run_choice(self.choice("Offered", _filter(dim, "in", "Amber", "Cedar"))),
                  "SELECT SUM(offered) FROM slots WHERE queue_name IN ('Amber', 'Cedar')")
        self.same(self.run_choice(self.choice("Service level", MAR, _filter(dim, "not_in", "Amber", "Cedar"))),
                  f"SELECT {LEVEL} FROM slots WHERE day LIKE '2026-03%' AND queue_name NOT IN ('Amber', 'Cedar')")
        plan = self.dimension("plan_lines", "line_name")
        self.same(self.run_choice(self.choice("Planned", _filter(plan, "not_in", "Amber"))),
                  "SELECT SUM(planned) FROM plan_lines WHERE line_name NOT IN ('Amber', 'TOTAL')")
        self.refused(self.run_choice(self.choice("Offered", _filter(dim, "in", "Amber", "Nowhere"))), cg.VALUE)

    def test_number_conditions_and_two_of_them_on_one_column(self) -> None:
        self.same(self.run_choice(self.choice("Offered", _filter("slots.offered", ">", 20), _filter("slots.offered", "<=", 30))),
                  "SELECT SUM(offered) FROM slots WHERE offered > 20 AND offered <= 30")

    def test_day_month_year_and_two_splits(self) -> None:
        dim = self.dimension("slots", "queue_name")
        self.same(self.run_choice(self.choice("Offered", _split("month"))),
                  "SELECT substr(day, 1, 7), SUM(offered) FROM slots GROUP BY 1")
        self.same(self.run_choice(self.choice("Offered", _split("year"))),
                  "SELECT substr(day, 1, 4), SUM(offered) FROM slots GROUP BY 1")
        self.same(self.run_choice(self.choice("Offered", _period("2026-03-07", "2026-03-12"), _split("day"))),
                  "SELECT day, SUM(offered) FROM slots WHERE day >= '2026-03-07' AND day < '2026-03-12' GROUP BY 1")
        self.same(self.run_choice(self.choice("Service level", MAR, _split(dim, "month"))),
                  f"SELECT queue_name, substr(day, 1, 7), {LEVEL} FROM slots WHERE day LIKE '2026-03%' GROUP BY 1, 2")

    def test_busiest_day_and_lowest_queue(self) -> None:
        self.same(self.run_choice(self.choice("Offered", FEB, _split("day"), _rank("desc"))),
                  "WITH t AS (SELECT day, SUM(offered) AS v FROM slots WHERE day LIKE '2026-02%' GROUP BY day) "
                  "SELECT day, v FROM t WHERE v = (SELECT MAX(v) FROM t)")
        dim = self.dimension("slots", "queue_name")
        self.same(self.run_choice(self.choice("Service level", MAR, _split(dim), _rank("asc"))),
                  f"SELECT queue_name, {LEVEL} FROM slots WHERE day LIKE '2026-03%' GROUP BY 1 ORDER BY 2 LIMIT 1")

    def test_ties_at_the_last_place_are_all_shown(self) -> None:
        result = self.run_choice(self.choice("Planned", _period("2026-02-01", "2026-02-11"), _split("day"), _rank("desc", 3)))
        true = self.sql("SELECT day, SUM(planned) FROM plan_lines WHERE day < '2026-02-11' AND line_name <> 'TOTAL' "
                        "GROUP BY day ORDER BY 2 DESC")
        cut = true[2][1]
        self.assertGreater(len([r for r in true if r[1] >= cut]), 3)  # the data has a tie at the last place
        self.assertEqual(sorted(labels[0] for labels, _ in result.rows), sorted(r[0] for r in true if r[1] >= cut))

    def test_values_difference_change_and_percent_of_another_figure(self) -> None:
        offered = "SELECT SUM(offered) FROM slots WHERE day LIKE '2026-03%'"
        planned = "SELECT SUM(planned) FROM plan_lines WHERE day LIKE '2026-03%' AND line_name <> 'TOTAL'"
        (a,), = self.sql(offered)
        (b,), = self.sql(planned)
        for op, true in (("difference", a - b), ("percent_change", 100 * (a - b) / b), ("percent_of", 100 * a / b)):
            result = self.run_choice(self.choice("Offered", MAR, self.compare(op, "Planned", MAR)))
            self.assertIsNone(result.answer.message_id, result.answer.message)
            self.assertAlmostEqual(float(result.rows[0][1]), true, places=7, msg=op)
        both = self.run_choice(self.choice("Offered", MAR, self.compare("values", "Offered", FEB)))
        (feb,), = self.sql("SELECT SUM(offered) FROM slots WHERE day LIKE '2026-02%'")
        self.assertEqual([float(v) for _, v in both.rows], [a, feb])
        self.assertIn("2026-02-01..2026-02-28", both.answer.text)

    def test_a_percent_of_with_a_split_and_a_part_that_has_no_line(self) -> None:
        dim = self.dimension("slots", "queue_name")
        narrow = _filter("slots.offered", ">", 45)
        result = self.run_choice(self.choice("Offered", _split(dim), narrow, self.compare("percent_of", "Offered", _split(dim))))
        self.same(result, "SELECT queue_name, 100.0 * SUM(CASE WHEN offered > 45 THEN offered ELSE 0 END) / SUM(offered) "
                          "FROM slots GROUP BY 1")

    def test_a_number_column_in_a_list_or_not_in_it(self) -> None:
        for op, words in (("in", "IN"), ("not_in", "NOT IN")):
            self.same(self.run_choice(self.choice("Offered", _filter("slots.short", op, 1, 2))),
                      f"SELECT SUM(offered) FROM slots WHERE short {words} (1, 2)")

    def test_what_a_figure_always_leaves_out_is_handed_out_as_data(self) -> None:
        plan = self.plan(self.choice("Planned"))
        self.assertEqual(plan.primary.fixed_scope, (("plan_lines.line_name", "not_in", ("TOTAL",)),))
        self.assertEqual(self.plan(self.choice("Offered")).primary.fixed_scope, ())

    # ------------------------------------------------------------------------------------------------ refusals
    def test_zero_below_the_line_is_said_and_never_a_number(self) -> None:
        dim = self.dimension("slots", "queue_name")
        day = _period("2026-02-14", "2026-02-15")
        self.refused(self.run_choice(self.choice("Service level", day, _filter(dim, "in", "Cedar"))), fc.ZERO)
        self.refused(self.run_choice(self.choice("Service level", day, _split(dim))), fc.ZERO)
        self.refused(self.run_choice(self.choice("Service level", _period("2026-02-13", "2026-02-16"),
                                                 _filter(dim, "in", "Cedar"), _split("day"))), fc.ZERO)
        self.refused(self.run_choice(self.choice(
            "Offered", MAR, self.compare("percent_of", "Offered", MAR, _filter("slots.offered", ">", 10000)))),
            ae.MSG_NO_DATA)

    def test_sides_that_do_not_cover_the_same_items_are_not_compared(self) -> None:
        self.refused(self.run_choice(self.choice(
            "Offered", _split("month"), self.compare("difference", "Offered", MAR, _split("month")))), fc.SCOPE)
        dim = self.dimension("slots", "queue_name")
        plan = self.plan(self.choice("Offered", _split(dim), self.compare("difference", "Planned")))
        self.assertEqual(plan.message_id, fc.SCOPE)

    def test_two_figures_are_set_against_each_other_only_over_the_same_scope(self) -> None:
        dim = self.dimension("slots", "queue_name")
        line = self.dimension("plan_lines", "line_name")
        for op in ("difference", "percent_change", "percent_of"):
            for mine, theirs in (((), (MAR,)), ((MAR,), (FEB,)), ((_filter(dim, "in", "Amber"),), ()),
                                 ((_filter(dim, "in", "Amber"),), (_filter(line, "in", "Birch"),))):
                plan = self.plan(self.choice("Offered", *mine, self.compare(op, "Planned", *theirs)))
                self.assertEqual(getattr(plan, "message_id", ""), fc.SCOPE, (op, mine, theirs))
        self.assertNotIsInstance(self.plan(self.choice("Offered", MAR, self.compare("values", "Planned", FEB))), fc.Refusal)

    def test_two_conditions_that_exclude_each_other_are_said(self) -> None:
        dim = self.dimension("slots", "queue_name")
        for parts in ((_filter(dim, "in", "Amber"), _filter(dim, "in", "Birch")),
                      (_filter(dim, "in", "Amber"), _filter(dim, "not_in", "Amber"))):
            self.assertEqual(self.plan(self.choice("Offered", *parts)).message_id, fc.EMPTY, parts)
        self.same(self.run_choice(self.choice("Offered", _filter(dim, "in", "Amber", "Birch"), _filter(dim, "in", "Birch"))),
                  "SELECT SUM(offered) FROM slots WHERE queue_name = 'Birch'")

    def test_read_from_the_source_a_number_condition_is_not_in_the_layers_whole_units(self) -> None:
        """The layer keeps decimals as whole numbers; the source holds the value itself."""
        real = self.engine.catalogue_now()
        topic = SimpleNamespace(scales={("slots", "offered"): 1}, refuse_private=lambda asked: None, of=lambda table: None,
                                require=lambda prepared, period: None)
        catalogue = dataclasses.replace(real, topic=topic)
        plan = self.plan(self.choice("Offered", _filter("slots.offered", ">", 20)))
        engine = self.world.engine(self.auth)
        engine.catalogue_now = lambda: catalogue  # type: ignore[method-assign]
        prepared = fx._Run(engine, plan, "ann").prepared(  # noqa: SLF001
            plan.primary, plan.primary.figure.spec, plan.primary.figure.metric)
        self.assertEqual([values for _, _, values in prepared.numbers], [("200",)])  # as the layer stores it
        (name, op, values), = prepared.numbers
        stub = SimpleNamespace(_catalogue=catalogue)
        call = SimpleNamespace(plan=prepared, live_filters=(mg.Filter(name, op, values, True, op),))
        found, _ = ae.AnswerEngine._live_conditions(stub, call)  # noqa: SLF001
        self.assertEqual([(n, o, Decimal(v)) for n, o, v in found], [("offered", ">", Decimal(20))])  # as the source holds it

    def test_a_walk_over_days_stays_inside_the_period_asked(self) -> None:
        """The source names the first and last day of its lists, whatever period was asked."""
        plan = self.plan(self.choice("Offered", _period("2026-03-02", "2026-03-04"), _split("day")))
        prepared = fx._Run(self.engine, plan, "ann").prepared(  # noqa: SLF001
            plan.primary, plan.primary.figure.spec, plan.primary.figure.metric)
        self.assertTrue(prepared.walk)
        asked: list = []

        def one(found: Any, principal: str, period: Any) -> tuple:
            if found.range_only:
                return ae.Answer(ae.ar.REFUSAL), SimpleNamespace(date_range=(dt.date(2024, 1, 1), dt.date(2026, 4, 1)))
            asked.append(period)
            return ae.Answer(ae.ar.REFUSAL, message_id=ae.MSG_NO_DATA), None

        stub = SimpleNamespace(_calculate_one=one, _worded=lambda answer: answer,
                               _service=SimpleNamespace(engine_setting=lambda *a: 10))
        ae.AnswerEngine._over_time(stub, prepared, "ann", "day")  # noqa: SLF001
        self.assertEqual([p[0].isoformat() for p in asked], ["2026-03-02", "2026-03-03"])

    def test_a_period_without_data_and_an_unfinished_period(self) -> None:
        self.refused(self.run_choice(self.choice("Offered", _period("2025-01-01", "2025-02-01"))), ae.MSG_NO_DATA)
        april = self.run_choice(self.choice("Offered", _period("2026-04-01", "2026-05-01")))
        self.same(april, "SELECT SUM(offered) FROM slots WHERE day >= '2026-04-01'")
        self.assertIn("partial_data_range", {n.kind for n in april.answer.answer_notes})

    # ------------------------------------------------------------------------------------------------ what each number says
    def claims(self, result: Any) -> list[dict[str, str]]:
        self.assertIsNone(result.answer.message_id, result.answer.message)
        found = [dict(n.values) for n in result.answer.answer_notes if n.kind == "claim"]
        for claim in found:  # as data and readable: every part of it stands in one sentence of the answer
            self.assertTrue(any(all(v in text for k, v in claim.items() if k != "figure_id")  # the id is data only
                                for text in result.answer.note_texts),
                            (claim, result.answer.note_texts))
        return found

    def test_every_number_says_figure_days_filters_split_unit_and_version(self) -> None:
        dim = self.dimension("slots", "queue_name")
        version = str(fx.binding_of(self.engine, TODAY).generation)
        one, = self.claims(self.run_choice(self.choice("Offered", MAR, _filter(dim, "not_in", "Amber"), _split("month"))))
        self.assertIn("Offered", one["figure"])
        self.assertEqual(one["period"], "2026-03-01 - 2026-03-31")
        self.assertIn("queue name", one["filters"])
        self.assertIn("Amber", one["filters"])
        self.assertEqual(one["split"], "month")
        self.assertEqual(one["version"], version)
        self.assertTrue(one["unit"])
        walk = self.run_choice(self.choice("Offered", _split("month")))
        self.assertNotIn("2026-04-01 - ", " ".join(line.period for line in walk.answer.source_lines))

    def test_each_side_of_a_comparison_says_its_own_days(self) -> None:
        result = self.run_choice(self.choice("Offered", MAR, self.compare("percent_change", "Offered", FEB)))
        first, second = self.claims(result)
        self.assertEqual((first["period"], second["period"]), ("2026-03-01 - 2026-03-31", "2026-02-01 - 2026-02-28"))
        self.assertIn("claim_result", {n.kind for n in result.answer.answer_notes})

    def test_a_count_has_a_unit_and_what_a_figure_leaves_out_is_said(self) -> None:
        one, = self.claims(self.run_choice(self.choice("Planned", FEB)))
        self.assertIn("TOTAL", one["filters"])
        self.assertTrue(one["unit"])

    def test_the_form_is_strict_and_only_listed_things_are_taken(self) -> None:
        dim = self.dimension("slots", "queue_name")
        cases = (
            ({**self.choice("Offered"), "sql": "SELECT 1"}, fc.BAD_CHOICE),
            (self.choice("Offered", {**FEB, "month": 2}), fc.BAD_CHOICE),
            (self.choice("Offered", *[FEB] * 9), fc.BAD_CHOICE),
            (self.choice("Offered", FEB, MAR), fc.TWO_PERIODS),
            (self.choice("Offered", _period("2026-03-01", "2026-03-01")), fc.BAD_PERIOD),
            (self.choice("Offered", _split("weekday")), fc.TIME_UNSUPPORTED),
            (self.choice("Offered", _split("hour")), fc.TIME_UNSUPPORTED),
            (self.choice("Offered", _split("day", "month")), fc.BAD_SPLIT),
            (self.choice("Offered", _split(self.dimension("plan_lines", "line_name"))), fc.BAD_SPLIT),
            (self.choice("Offered", _filter(dim, ">", 1)), fc.BAD_FILTER),
            (self.choice("Offered", _filter("plan_lines.planned", ">", 1)), fc.BAD_FILTER),
            (self.choice("Offered", _rank("desc")), fc.BAD_RANK),
            ({**self.choice("Offered"), "figure": "bf_unknown"}, fc.NOT_APPROVED),
            ({"action": "ask", "issue": "which queue?"}, fc.OPEN),
        )
        for choice, expected in cases:
            found = self.plan(choice)
            self.assertIsInstance(found, fc.Refusal, choice)
            self.assertEqual(found.message_id, expected, choice)
        waiting = [dataclasses.replace(f, state=bf.WAITING) for f in self.figures.values()]
        found = fc.compile_choice(self.choice("Offered"), waiting, fx.binding_of(self.engine, TODAY))
        self.assertEqual(found.message_id, fc.NOT_APPROVED)

    def test_the_legs_read_from_the_source_give_what_one_statement_gives(self) -> None:
        """The switch adds every column up on its own (the source statement has one measure): the same plan, the same rows."""
        dim = self.dimension("slots", "queue_name")
        for name, parts in (("Service level", (MAR, _split(dim))), ("Served", (FEB,)),
                            ("Planned", (_split("month"),)), ("Service level", (_split(dim, "month"), _rank("desc", 2)))):
            plan = self.plan(self.choice(name, *parts))
            run = fx._Run(self.engine, plan, "ann")  # noqa: SLF001
            self.engine._tls.part_resources = []  # noqa: SLF001
            legs = run.added_up(plan.primary, plan.top)
            one = fx.execute_rows(plan, "ann", self.engine)
            self.assertIsNone(legs.answer.message_id, legs.answer.message)
            self.assertEqual({tuple(k): round(float(v), 7) for k, v in legs.rows},
                             {tuple(k): round(float(v), 7) for k, v in one.rows}, (name, parts))

    def test_a_statement_of_the_source_never_takes_a_figure_of_several_sums(self) -> None:
        plan = self.plan(self.choice("Service level"))
        prepared = fx._Run(self.engine, plan, "ann").prepared(  # noqa: SLF001
            plan.primary, plan.primary.figure.spec, plan.primary.figure.metric)
        self.assertTrue(prepared.composite)
        call = SimpleNamespace(plan=prepared, latest_forced=False)
        stub = SimpleNamespace(_row_rules=lambda builds, principal: {}, _crowd_columns=set, _state_of=lambda builds: None,
                               _live_refusal=lambda code: SimpleNamespace(code=code, message_id=None))
        with self.assertRaises(ae._Stop) as raised:  # noqa: SLF001
            ae.AnswerEngine._live_possible(stub, None, "how many", "ann",  # noqa: SLF001
                                             [(None, SimpleNamespace(row_limited=False))], call)
        self.assertEqual(raised.exception.answer.code, "PLAN_UNSUPPORTED")


    def test_the_source_card_says_each_numbers_figure_days_filters_split_unit_and_version(self) -> None:
        from autorag.ui import server

        dim = self.dimension("slots", "queue_name")
        result = self.run_choice(self.choice("Offered", MAR, _filter(dim, "not_in", "Amber"), _split("month"),
                                             self.compare("values", "Offered", FEB, _split("month"))))
        released = server._released_answer(result.answer, self.world.svc)  # noqa: SLF001
        page = server._evidence_html(released, released["sources"], self.world.svc)  # noqa: SLF001
        cards = page.split('<dl class="source-card">')[1:]
        self.assertEqual(len(cards), 2, page)
        version = str(fx.binding_of(self.engine, TODAY).generation)
        for card, wanted in zip(cards, (("Offered", "31", "Amber", "month", "number", version),
                                        ("Offered", "28", "month", "number", version))):
            for word in ("Figure", "Period", "Filters", "Split by", "Unit", "Layer version", *wanted):
                self.assertIn(word, card.split("</dl>")[0])

    def test_a_share_says_the_condition_of_its_upper_part_on_its_one_card_and_as_data(self) -> None:
        dim = self.dimension("slots", "queue_name")
        result = self.run_choice(self.choice("Offered", FEB, _filter(dim, "in", "Amber"),
                                             self.compare("percent_of", "Offered", FEB)))
        said = self.claims(result)
        self.assertEqual(len(said), 1, said)
        self.assertIn("Amber", said[0]["filters"])
        self.assertEqual((said[0]["unit"], said[0]["figure_id"]), ("%", self.figures["Offered"].id))

    # ------------------------------------------------------------------------------------------------ statements
    def claim(self, relation: str, *, number: Any = None, other: tuple[str, tuple[dict, ...]] | None = None) -> dict[str, Any]:
        part: dict[str, Any] = {"t": "claim", "relation": relation, "e": []}
        if number is not None:
            part["number"] = number
        else:
            name, parts = other  # type: ignore[misc]
            part["other"] = {"figure": self.figures[name].id, "e": [], "parts": list(parts)}
        return part

    def verdict(self, result: Any) -> str:
        if result.answer.message_id == "FIG-VERDICT-UNKNOWN":
            return "unknown"
        self.assertIsNone(result.answer.message_id, result.answer.message)
        found, = [dict(n.values) for n in result.answer.answer_notes if n.kind == "claim_verdict"]
        self.assertTrue(any(found["said"] in text for text in result.answer.note_texts), result.answer.note_texts)
        return found["verdict"]

    def test_a_statement_is_calculated_and_called_true_or_false_with_the_real_numbers(self) -> None:
        feb = int(self.sql("SELECT SUM(offered) FROM slots WHERE day LIKE '2026-02%'")[0][0])
        two = int(self.sql("SELECT SUM(offered) FROM slots WHERE day IN ('2026-02-03', '2026-02-04')")[0][0])
        short = _period("2026-02-03", "2026-02-05")
        for relation, number, expected in (("eq", feb, "true"), ("eq", feb + 1, "false"), ("ne", feb, "false"),
                                           ("lt", feb + 1, "true"), ("le", feb, "true"), ("gt", feb, "false"),
                                           ("ge", feb, "true")):
            result = self.run_choice(self.choice("Offered", FEB, self.claim(relation, number=number)))
            self.assertEqual(self.verdict(result), expected, (relation, number))
            self.assertEqual([float(v) for _, v in result.rows], [float(feb)])
        result = self.run_choice(self.choice("Offered", FEB, self.claim("lt", other=("Offered", (short,)))))
        self.assertEqual(self.verdict(result), "false")
        self.assertEqual(sorted(float(v) for _, v in result.rows), sorted([float(feb), float(two)]))
        said = " ".join(result.answer.note_texts)
        self.assertIn(str(two), said.replace(",", "").replace("\u202f", ""))
        level = Decimal(str(self.sql(f"SELECT {LEVEL} FROM slots WHERE day LIKE '2026-02%'")[0][0]))
        rounded = str(level.quantize(Decimal("0.1"), rounding="ROUND_HALF_UP"))
        result = self.run_choice(self.choice("Service level", FEB, self.claim("eq", number=rounded)))
        self.assertEqual(self.verdict(result), "true")  # compared at the places the statement names

    def test_a_statement_with_missing_data_is_never_true(self) -> None:
        for parts in ((MAR, self.claim("gt", number=1)),  # one day of March has no line
                      (MAR, self.claim("lt", number=1)),
                      (FEB, self.claim("lt", other=("Offered", (MAR,)))),
                      (_period("2025-01-01", "2025-02-01"), self.claim("lt", number=1)),
                      (FEB, self.claim("gt", other=("Offered", (_period("2025-01-01", "2025-02-01"),))))):
            result = self.run_choice(self.choice("Offered", *parts))
            self.assertEqual(self.verdict(result), "unknown", parts)

    def test_a_statement_is_one_number_against_one_number(self) -> None:
        dim = self.dimension("slots", "queue_name")
        for parts, expected in (((_split(dim), self.claim("gt", number=1)), fc.BAD_CHOICE),
                                ((self.claim("gt", number=1), self.claim("lt", number=1)), fc.BAD_CHOICE),
                                ((self.claim("gt", other=("Planned", ())), ), fc.UNITS),
                                (({"t": "claim", "relation": "about", "number": 1, "e": []},), fc.BAD_CHOICE),
                                (({"t": "claim", "relation": "gt", "number": "many", "e": []},), fc.BAD_CHOICE)):
            choice = self.choice("Service level" if expected == fc.UNITS else "Offered", *parts)
            found = self.plan(choice)
            self.assertIsInstance(found, fc.Refusal, parts)
            self.assertEqual(found.message_id, expected, parts)

    # ------------------------------------------------------------------------------------------------ days with data
    def days_said(self, result: Any) -> list[tuple[str, int, int]]:
        self.assertIsNone(result.answer.message_id, result.answer.message)
        return [(v["period"], v["have"], v["asked"]) for v in
                (dict(n.values) for n in result.answer.answer_notes if n.kind == "days_with_data")]

    def test_a_missing_day_and_an_unfinished_month_are_said_with_their_numbers(self) -> None:
        self.assertEqual(self.days_said(self.run_choice(self.choice("Offered", FEB))), [])
        self.assertEqual(self.days_said(self.run_choice(self.choice("Offered", MAR))),
                         [("2026-03-01 - 2026-03-31", 30, 31)])
        april = self.run_choice(self.choice("Offered", _period("2026-04-01", "2026-05-01")))
        self.assertEqual(self.days_said(april), [("2026-04-01 - 2026-04-30", 1, 15)])  # today is the 15th
        both = self.run_choice(self.choice("Offered", FEB, self.compare("difference", "Offered", MAR)))
        self.assertEqual(self.days_said(both), [("2026-03-01 - 2026-03-31", 30, 31)])
        dim = self.dimension("slots", "queue_name")  # a condition of the question does not make a day missing
        self.assertEqual(self.days_said(self.run_choice(self.choice("Offered", FEB, _filter(dim, "in", "Amber")))), [])

    # ------------------------------------------------------------------------------------------------ stored items
    def test_a_fixed_exclusion_whose_line_the_layer_no_longer_holds_does_not_refuse(self) -> None:
        # the Build can leave stored total lines out of the layer while the source still has them: a condition the
        # figure itself carries is not a value somebody asked for, so it is not looked up among the stored values
        figure = self.figures["Planned"]
        spec = dataclasses.replace(figure.spec, leave_out=(("line_name", "TOTAL"), ("line_name", "GRAND TOTAL")))
        plan = self.plan(self.choice("Planned", FEB))
        operand = dataclasses.replace(plan.primary, figure=dataclasses.replace(figure, spec=spec))
        with mock.patch.object(fx._Run, "whole", lambda run: run.column_sum(operand, "planned")), \
                mock.patch.object(fx._Run, "claimed", lambda run, side: side):  # noqa: SLF001
            result = fx.execute_rows(plan, "ann", self.engine)
        self.same(result, "SELECT SUM(planned) FROM plan_lines WHERE line_name <> 'TOTAL' AND day LIKE '2026-02%'")

    def test_a_stored_total_line_is_another_thing_than_the_calculated_total(self) -> None:
        dim = self.dimension("plan_lines", "line_name")
        for values in (("TOTAL",), ("Amber", "total")):
            found = self.plan(self.choice("Planned", _filter(dim, "in", *values)))
            self.assertIsInstance(found, fc.Refusal, values)
            self.assertEqual(found.message_id, "FIG-STORED", values)
            self.assertIn("TOTAL", found.message.upper())
        stored = {"t": "stored", "dimension": dim, "value": "TOTAL", "e": []}
        result = self.run_choice(self.choice("Planned", FEB, stored))
        self.same(result, "SELECT SUM(planned) FROM plan_lines WHERE line_name = 'TOTAL' AND day LIKE '2026-02%'")
        self.assertIn("TOTAL", self.claims(result)[0]["figure"])
        wrong = self.plan(self.choice("Planned", {**stored, "value": "Amber"}))
        self.assertEqual(wrong.message_id, fc.BAD_FILTER)

class Changes(unittest.TestCase):
    """Each on a world of its own: rights and approvals are changed."""

    def setUp(self) -> None:
        self.world = _World(self)
        self.auth = tr._auth(self)  # noqa: SLF001
        self.auth.grant_resource("analyst", [rm.SRC])
        _, figures = _approve(self.world)
        self.figures = {f.name: f for f in figures}
        self.engine = self.world.engine(self.auth)

    def plan(self, name: str) -> Any:
        return fc.compile_choice({"action": "answer", "figure": self.figures[name].id, "e": [], "parts": []},
                                 list(self.figures.values()), fx.binding_of(self.engine, TODAY))

    def test_a_right_taken_away_gives_no_number(self) -> None:
        plan = self.plan("Service level")
        self.assertIsNone(fx.execute_figure_plan(plan, "ann", self.engine).message_id)
        self.auth.revoke_resource("analyst", [rm.SRC])
        self.engine = self.world.engine(self.auth)
        answer = fx.execute_figure_plan(plan, "ann", self.engine)
        self.assertIsNotNone(answer.message_id)
        self.assertFalse(answer.text)
        self.assertIsNotNone(fx.execute_figure_plan(self.plan("Offered"), "bob", self.engine).message_id)

    def test_two_figures_whose_data_do_not_start_and_end_alike_are_not_compared(self) -> None:
        with contextlib.closing(sqlite3.connect(self.world.db)) as conn, conn:
            conn.execute("DELETE FROM plan_lines WHERE day > '2026-03-20'")

        def choice(op: str, *parts: dict[str, Any]) -> Any:
            other = {"figure": self.figures["Planned"].id, "e": [], "parts": list(parts)}
            return fc.compile_choice(
                {"action": "answer", "figure": self.figures["Offered"].id, "e": [],
                 "parts": [*parts, {"t": "compare", "op": op, "other": other, "e": []}]},
                list(self.figures.values()), fx.binding_of(self.engine, TODAY))

        for parts in ((), (MAR,)):
            for op in ("difference", "percent_of"):
                found = fx.execute_rows(choice(op, *parts), "ann", self.engine)
                self.assertEqual(found.answer.message_id, fc.SCOPE, (op, parts, found.answer.text))
                self.assertEqual(found.rows, ())
        self.assertIsNone(fx.execute_rows(choice("percent_of", FEB), "ann", self.engine).answer.message_id)

    def test_a_month_with_lines_and_no_value_gives_no_number_and_is_named(self) -> None:
        with contextlib.closing(sqlite3.connect(self.world.db)) as conn, conn:
            conn.execute("CREATE TABLE loose AS SELECT * FROM slots")  # the same lines, and a value may be missing
            conn.execute("DROP TABLE slots")
            conn.execute("ALTER TABLE loose RENAME TO slots")
            conn.execute("UPDATE slots SET offered = NULL WHERE day LIKE '2026-03%'")
            conn.execute("UPDATE slots SET short = 0 WHERE day LIKE '2026-02%'")  # a zero is a value

        def run(name: str, *parts: dict[str, Any]) -> Any:
            plan = fc.compile_choice({"action": "answer", "figure": self.figures[name].id, "e": [], "parts": list(parts)},
                                     list(self.figures.values()), fx.binding_of(self.engine, TODAY))
            return fx.execute_rows(plan, "ann", self.engine)

        queue = next(d.id for d in self.engine.catalogue_now().model.dimensions if d.column == "queue_name")
        for name, parts in (("Offered", ()), ("Offered", (MAR,)), ("Service level", (MAR,)), ("Offered", (_split("month"),)),
                            ("Offered", (_split(queue),)), ("Offered", (_period("2026-02-27", "2026-03-03"), _split("day"))),
                            ("Offered", (FEB, {"t": "compare", "op": "difference", "e": [], "other": {
                                "figure": self.figures["Offered"].id, "e": [], "parts": [MAR]}}))):
            found = run(name, *parts)
            self.assertEqual(found.answer.message_id, "FIG-INCOMPLETE", (name, parts, found.answer.text))
            self.assertIn("2026-03", found.answer.message)
            self.assertIn("offered", found.answer.message)
            self.assertEqual(found.rows, ())
        for name, parts in (("Offered", (FEB,)), ("Service level", (FEB,)), ("Offered", (_period("2026-04-01", "2026-05-01"),))):
            self.assertIsNone(run(name, *parts).answer.message_id, (name, parts))

    def test_a_column_the_person_may_not_see_gives_no_number_by_it(self) -> None:
        whole = mb.table_paths(("slots",), rm.SRC)[0]
        auth = tr._auth(self)  # noqa: SLF001
        auth.grant_resource("analyst", [f"{whole}/day", f"{whole}/offered"])
        engine = self.world.engine(auth)
        queue = next(d.id for d in engine.catalogue_now().model.dimensions if d.column == "queue_name")
        for parts in ([_split(queue)], [_filter(queue, "in", "Amber")], [_split("month", queue)]):
            plan = fc.compile_choice({"action": "answer", "figure": self.figures["Offered"].id, "e": [], "parts": parts},
                                     list(self.figures.values()), fx.binding_of(engine, TODAY))
            found = fx.execute_rows(plan, "ann", engine)
            self.assertIsNotNone(found.answer.message_id, (parts, found.answer.text))
            self.assertEqual(found.rows, ())
            self.assertNotIn("queue", found.answer.message or "")

    def test_an_approval_changed_after_the_choice_gives_no_number(self) -> None:
        plan = self.plan("Offered")
        records = bf.stored_records(self.world.store)
        closed = bf.decide(records, self.figures["Offered"].id, bf.CLOSED)
        kb.save_confirmations(self.world.store, bf.confirmations_of(closed, self.world.model(), by="admin"))
        self.engine = self.world.engine(self.auth)
        answer = fx.execute_figure_plan(plan, "ann", self.engine)
        self.assertEqual(answer.message_id, fc.STALE)
        self.assertFalse(answer.text)


_ONE_DATE = _db


def _two_dates(path: Path) -> Path:
    _ONE_DATE(path)
    with contextlib.closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("ALTER TABLE plan_lines ADD COLUMN made_on DATE")
        conn.execute("UPDATE plan_lines SET made_on = date(day, '-10 days')")
    return path


class TwoDates(unittest.TestCase):
    """Two figures of one list, each by its own date."""

    def test_each_figure_is_counted_by_its_own_date(self) -> None:
        usual = _db
        globals()["_db"] = _two_dates
        try:
            world = _World(self)
        finally:
            globals()["_db"] = usual
        auth = tr._auth(self)  # noqa: SLF001
        auth.grant_resource("analyst", [rm.SRC])
        gm.confirm_all_clear(world.store, world.model(), by="admin")
        am.accept_recommended(world.store, world.model, by="admin")
        specs = (SPECS[3], bf.Spec("Made", "planned work by the day it was made", bf.TOTAL, "plan_lines", add=("planned",),
                                   date="made_on", source=bf.ADMIN))
        records = bf.merge([], specs)
        chosen = [r for record in records for r in bf.decide(records, record.ident, bf.APPROVED)]
        kb.save_confirmations(world.store, bf.confirmations_of(chosen, world.model(), by="admin"))
        figures = {f.name: f for f in bf.compile_figures(world.model(), bf.stored_records(world.store),
                                                          lambda key, **values: key)}
        engine = world.engine(auth)
        for name, statement in (
                ("Planned", "SELECT SUM(planned) FROM plan_lines WHERE day LIKE '2026-03%' AND line_name <> 'TOTAL'"),
                ("Made", "SELECT SUM(planned) FROM plan_lines WHERE made_on LIKE '2026-03%'")):
            plan = fc.compile_choice({"action": "answer", "figure": figures[name].id, "e": [], "parts": [MAR]},
                                     list(figures.values()), fx.binding_of(engine, TODAY))
            found = fx.execute_rows(plan, "ann", engine)
            self.assertIsNone(found.answer.message_id, found.answer.message)
            with contextlib.closing(sqlite3.connect(world.db)) as conn:
                self.assertEqual(Decimal(str(found.rows[0][1])), Decimal(conn.execute(statement).fetchone()[0]), name)


if __name__ == "__main__":
    unittest.main()


def _depots(path: Path) -> Path:
    """Two depots carry one name."""
    with contextlib.closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TABLE depots (depot_id INTEGER PRIMARY KEY, depot_name TEXT NOT NULL)")
        conn.executemany("INSERT INTO depots VALUES (?,?)", [(1, "North"), (2, "North"), (3, "Harbour")])
        conn.execute("CREATE TABLE jobs (job_id INTEGER PRIMARY KEY, day DATE NOT NULL, "
                     "depot_id INTEGER NOT NULL REFERENCES depots(depot_id), hours INTEGER NOT NULL)")
        conn.executemany("INSERT INTO jobs VALUES (?,?,?,?)",
                         [(n, f"2026-02-{1 + n % 28:02d}", 1 + n % 3, 1 + n % 7) for n in range(1, 91)])
    return path


def _every_value(db: Path) -> Any:
    """The admin's setting that a short list is a list of values too (the app's privacy rule asks for more lines)."""
    base = _USUAL(db)
    data = base.load().to_dict()
    data["auto_build"]["min_value_check_rows"] = 1
    built = base._validate_and_build(data)  # noqa: SLF001

    class _Svc(type(base)):  # type: ignore[misc]
        def load(self, overrides: Any = None):  # type: ignore[override]
            return built

    return _Svc()


_USUAL = rm._service  # noqa: SLF001


class SameName(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.case = unittest.TestCase()
        original = rm._db, rm._service  # noqa: SLF001
        rm._db, rm._service = _depots, _every_value  # noqa: SLF001
        try:
            cls.world = rm._World(cls.case)  # noqa: SLF001
        finally:
            rm._db, rm._service = original  # noqa: SLF001
        cls.world.hidden = ()
        cls.world.build()
        auth = tr._auth(cls.case)  # noqa: SLF001
        auth.grant_resource("analyst", [rm.SRC])
        store = cls.world.store
        gm.confirm_all_clear(store, cls.world.model(), by="admin")
        am.accept_recommended(store, cls.world.model, by="admin")
        records = bf.merge([], (bf.Spec("Hours", "hours worked", bf.TOTAL, "jobs", add=("hours",), date="day",
                                        source=bf.ADMIN),))
        chosen = [r for record in records for r in bf.decide(records, record.ident, bf.APPROVED)]
        kb.save_confirmations(store, bf.confirmations_of(chosen, cls.world.model(), by="admin"))
        cls.figure, = [f for f in bf.compile_figures(cls.world.model(), bf.stored_records(store), lambda key, **v: key)
                       if f.state == bf.APPROVED]
        cls.engine = cls.world.engine(auth)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.case.doCleanups()

    def run_parts(self, *parts: dict[str, Any]) -> Any:
        plan = fc.compile_choice({"action": "answer", "figure": self.figure.id, "e": [], "parts": list(parts)},
                                 [self.figure], fx.binding_of(self.engine, TODAY))
        self.assertNotIsInstance(plan, fc.Refusal, getattr(plan, "message", ""))
        return fx.execute_rows(plan, "ann", self.engine)

    def dimension(self) -> str:
        return next(d.id for d in self.engine.catalogue_now().model.dimensions if d.column == "depot_name")

    def sum_of(self, where: str) -> float:
        with contextlib.closing(sqlite3.connect(self.world.db)) as conn:
            return float(conn.execute(f"SELECT SUM(hours) FROM jobs j JOIN depots d USING (depot_id) WHERE {where}")
                         .fetchone()[0])

    def test_two_depots_of_one_name_stay_two_and_the_app_asks(self) -> None:
        split = self.run_parts(_split(self.dimension()))
        self.assertIsNone(split.answer.message_id, split.answer.message)
        self.assertEqual(len(split.rows), 3)
        asked = self.run_parts(_filter(self.dimension(), "in", "North"))
        self.assertEqual(asked.answer.message_id, "FIG-SAME-NAME", asked.answer.text)
        self.assertEqual(asked.rows, ())
        one = self.run_parts(_filter(self.dimension(), "in", "Harbour"))
        self.assertEqual([float(v) for _, v in one.rows], [self.sum_of("d.depot_name = 'Harbour'")], one.answer.message)

    def test_a_depot_asked_by_its_number_is_that_one(self) -> None:
        result = self.run_parts({"t": "item", "dimension": self.dimension(), "key": 2, "e": []})
        self.assertIsNone(result.answer.message_id, result.answer.message)
        self.assertEqual([float(v) for _, v in result.rows], [self.sum_of("d.depot_id = 2")])
