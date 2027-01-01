"""figures1: ready business figures on a real Build of a small invented file, every expected number from SQL on that file.

The AI is scripted: what is proved here is what the CODE accepts, refuses and calculates from a checked proposal.
The names are invented and the code under test holds none of them."""

from __future__ import annotations

import contextlib
import dataclasses
import re
import sqlite3
import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any

from autorag.engine import business_figures as bf
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_build as kb
from autorag.engine import metric_guards as mg
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as rm
from autorag.tests.test_build_publish import built  # noqa: F401 - the published layer of 24 monthly lists
from autorag.ui import columns_view
from autorag.ui.server import _text

setUpModule = tr.setUpModule  # noqa: N816
tearDownModule = tr.tearDownModule  # noqa: N816

WORDS = ("total", "totals")
LIMITS = {"max_parts": 6, "max_name": 80, "max_meaning": 300, "max_figures_per_list": 8, "max_definition_chars": 3000,
          "sample_values": 4}
DOCUMENT = ("company", "service level = in_time / (offered - short), ratio of sums.\nshort hang-ups are left out")


def _db(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE slots (day DATE NOT NULL, slot TEXT NOT NULL, offered INTEGER NOT NULL, "
                     "in_time INTEGER NOT NULL, short INTEGER NOT NULL, level_pct REAL NOT NULL)")
        rows = []
        for d in range(1, 32):
            for n, offered in enumerate((1, 200, 7, 90)):  # very unequal half hours: a mean of percentages is wrong
                in_time = offered // 2 if n != 1 else offered // 10
                rows.append((f"2026-03-{d:02d}", f"{n:02d}:00", offered + d % 3, in_time, n % 2, 100.0 * in_time / offered))
        conn.executemany("INSERT INTO slots VALUES (?,?,?,?,?,?)", rows)
        conn.execute("CREATE TABLE plan_lines (day DATE NOT NULL, line_name TEXT NOT NULL, planned INTEGER NOT NULL)")
        plan = []
        for d in range(1, 32):
            day = f"2026-03-{d:02d}"
            plan += [(day, "Red", 10 + d), (day, "Blue", 20), (day, "TOTAL", 30 + d)]
        conn.executemany("INSERT INTO plan_lines VALUES (?,?,?)", plan)
        conn.execute("CREATE TABLE jobs (job_id INTEGER PRIMARY KEY, opened DATE NOT NULL, hours INTEGER NOT NULL)")
        conn.executemany("INSERT INTO jobs VALUES (?,?,?)",
                         [(i, f"2026-03-{(i % 31) + 1:02d}", i % 5 + 1) for i in range(1, 121)])
        # two dates per line: booked in one month, done in the next
        conn.execute("CREATE TABLE visits (visit_id INTEGER PRIMARY KEY, booked DATE NOT NULL, done DATE NOT NULL, "
                     "minutes INTEGER NOT NULL, travel INTEGER NOT NULL)")
        conn.executemany("INSERT INTO visits VALUES (?,?,?,?,?)",
                         [(i, f"2026-03-{(i % 31) + 1:02d}", f"2026-04-{(i % 30) + 1:02d}", i % 7 + 10, i % 4 + 1)
                          for i in range(1, 91)])
    _more(path)
    return path


def _more(path: Path) -> None:
    with sqlite3.connect(path) as conn:  # "checks" repeats the date and the travel of its visit
        conn.execute("CREATE TABLE checks (check_id INTEGER PRIMARY KEY, visit_id INTEGER NOT NULL REFERENCES visits, "
                     "checked DATE NOT NULL, booked DATE NOT NULL, travel INTEGER NOT NULL)")
        conn.executemany("INSERT INTO checks VALUES (?,?,?,?,?)",
                         [(i, i, "2026-05-02", f"2026-03-{(i % 31) + 1:02d}", i % 4 + 1) for i in range(1, 61)])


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

    def read(self, statement: str) -> tuple[list[str], list[tuple]]:
        with contextlib.closing(sqlite3.connect(self.db)) as conn:
            cursor = conn.execute(statement)
            return [d[0] for d in cursor.description], cursor.fetchall()

    def values(self, table: str, column: str) -> list[str]:
        return [str(r[0]) for r in self.read(f'SELECT DISTINCT "{column}" FROM "{table}" ORDER BY 1 LIMIT 50')[1]]

    def say(self, key: str, **values: Any) -> str:
        return _text(self.svc, key, **values)


def _figure(name: str, table: str, kind: str, add=(), subtract=(), over=(), over_less=(), unit="number", leave=("", ""),
            quote="") -> dict[str, Any]:
    return {"name": name, "meaning": name, "kind": kind, "add": list(add), "subtract": list(subtract),
            "divide_by_add": list(over), "divide_by_subtract": list(over_less), "unit": unit, "date": "",
            "leave_out_column": leave[0], "leave_out_value": leave[1], "company_definition": quote}


REPLIES = {
    "slots": [_figure("Service level", "slots", "ratio", ["in_time"], (), ["offered"], ["short"], "percent",
                      quote="service level = in_time / (offered - short)"),
              _figure("Number of calls", "slots", "rows"),
              _figure("Average stored level", "slots", "average", ["level_pct"], unit="percent")],
    "plan_lines": [_figure("Planned work", "plan_lines", "total", ["planned"], leave=("line_name", "TOTAL"))],
    "jobs": [_figure("Jobs", "jobs", "rows"), _figure("Hours", "jobs", "total", ["hours"], unit="hours")],
}


def _no_usual_date(build: Any, table: str) -> Any:
    """The layer as it is when nothing says which of a list's dates is the usual one."""
    model = dataclasses.replace(build.model, tables=tuple(
        dataclasses.replace(t, time_column=None) if t.name == table else t for t in build.model.tables))
    entries = tuple(dataclasses.replace(e, date="") if e.kind == gm.TABLE and e.table == table else e for e in build.entries)
    return dataclasses.replace(build, model=model, entries=type(build.entries)(entries))


def _proposed(world: _World) -> tuple[Any, list[bf.Record], dict[str, bf.ApprovedFigure]]:
    build = world.model()
    asked: list[str] = []

    def ask(table: str, schema: Any, text: str) -> dict[str, Any]:
        asked.append(text)
        return {"figures": REPLIES.get(table, [])}

    specs = bf.propose(build, [DOCUMENT], ask, world.say, limits=LIMITS, total_words=WORDS, values=world.values,
                       read=world.read)
    records = bf.merge([], specs)
    figures = bf.compile_figures(build, records, world.say, total_words=WORDS, values=world.values)
    return build, records, {f.name: f for f in figures}


def _approve(world: _World, names: list[str]) -> tuple[Any, list[bf.Record]]:
    build, records, figures = _proposed(world)
    chosen = [r for name in names for r in bf.decide(records, figures[name].id, bf.APPROVED)]
    kb.save_confirmations(world.store, bf.confirmations_of(chosen, build, by="admin"))
    return world.model(), bf.stored_records(world.store)


WRITTEN = ("handbook", "work per job = hours / job_id, ratio of sums, hours.\n"
                       "share in time = in_time / (offered - short).\n"
                       "Volume. Arrived = offered - short\n"
                       "busy = sum of offered\n"
                       "level = 100 * in_time\n"
                       "odd = nothing_here / offered")


class Figures(unittest.TestCase):
    def test_a_line_that_only_names_a_column_makes_nothing_sure(self) -> None:
        notes = [("notes", "hours: time spent")]
        self.assertEqual(bf.source_of("hours: time spent", ("hours",), notes, ("hours",)), bf.AI)
        self.assertEqual(bf.source_of("work = hours", ("hours",), [("notes", "work = hours")], ("hours",)),
                         "document:notes")

    def test_a_formula_written_in_a_document_is_a_figure_without_the_ai(self) -> None:
        world = _World(self)
        layer = bf.Layer(world.model())
        found = {s.name: s for s in bf.written_figures(layer, [WRITTEN], WORDS, world.values, world.read)}
        self.assertEqual(set(found), {"Work per job", "Share in time", "Arrived"})  # no other form is guessed at
        self.assertEqual({s.source for s in found.values()}, {"document:handbook"})
        self.assertEqual((found["Share in time"].unit, found["Work per job"].unit), (bf.PERCENT, "hours"))
        figures = {f.name: f for f in bf.compile_figures(world.model(), bf.merge([], list(found.values())), world.say,
                                                           total_words=WORDS, values=world.values)}
        true = {"Share in time": "SELECT 100.0 * SUM(in_time) / (SUM(offered) - SUM(short)) FROM slots",
                "Arrived": "SELECT SUM(offered) - SUM(short) FROM slots",
                "Work per job": "SELECT 1.0 * SUM(hours) / SUM(job_id) FROM jobs"}
        if figures["Work per job"].blocked:  # a number of a line is never added up
            true.pop("Work per job")
        for name, statement in true.items():
            self.assertEqual((figures[name].blocked, figures[name].question), ("", ""), name)
            shown, _month = bf.example_value(figures[name], world.model(), world.read)
            self.assertAlmostEqual(Decimal(shown.replace(" %", "").replace(",", "")), Decimal(str(world.sql(statement))),
                                   delta=Decimal("0.01"), msg=name)

    def test_a_list_the_build_gave_no_key_is_counted_by_its_own_number(self) -> None:
        world = _World(self)
        build = world.model()
        model = dataclasses.replace(build.model, tables=tuple(
            dataclasses.replace(t, grain=()) if t.name == "jobs" else t for t in build.model.tables))
        bare = dataclasses.replace(build, model=model)
        self.assertEqual(bf.Layer(bare).own_key("jobs"), "")
        self.assertEqual(bf.Layer(bare, world.read).own_key("jobs"), "job_id")
        self.assertEqual(bf.Layer(bare, world.read).own_key("slots"), "")
        # a link that only equal values point to, never accepted, takes nothing away
        guess = mg.Link("jobs", "job_id", "visits", "visit_id", False)
        guessed = dataclasses.replace(bare, model=dataclasses.replace(model, links=(*model.links, guess)))
        self.assertEqual(bf.Layer(guessed, world.read).own_key("jobs"), "job_id")

    def test_things_are_offered_as_a_question_and_word_counts_stand_apart(self) -> None:
        world = _World(self)
        build = world.model()
        layer = bf.Layer(build)
        self.assertEqual({s.table for s in bf.counted_things(layer, world.say)}, {"jobs", "visits", "checks"})
        specs = [bf.Spec("Slot names", "x", bf.DIFFERENT, "slots", add=("slot",)),
                 bf.Spec("Jobs", "x", bf.DIFFERENT, "jobs", add=("job_id",)),
                 bf.Spec("Lines", "x", bf.ROWS, "jobs")]
        figures = {f.name: f for f in bf.compile_figures(build, bf.merge([], specs), world.say, total_words=WORDS)}
        self.assertEqual((figures["Slot names"].extra, figures["Jobs"].extra), (True, False))
        self.assertEqual((figures["Lines"].alone, figures["Jobs"].alone), (True, False))

    def test_a_column_repeated_from_the_linked_line_is_no_own_date_or_amount(self) -> None:
        world = _World(self)
        build = world.model()
        link = mg.Link("checks", "visit_id", "visits", "visit_id", True)
        build = dataclasses.replace(build, model=dataclasses.replace(
            build.model, links=(*(k for k in build.model.links if k.child_table != "checks"), link)))
        layer = bf.Layer(build, world.read)
        self.assertEqual(layer.copied("checks"), frozenset({"booked", "travel"}))
        self.assertEqual(layer.date_columns("checks"), ("checked",))
        spec = bf.Spec("Travel again", "x", bf.TOTAL, "checks", add=("travel",))
        figure, = bf.compile_figures(build, bf.merge([], [spec]), world.say, total_words=WORDS, read=world.read)
        self.assertEqual(figure.blocked, world.say("BF-OTHER-LIST", column=layer.column("checks", "travel").name))

    def test_the_model_can_not_leave_out_lines_of_its_own_choosing(self) -> None:
        world = _World(self)
        layer = bf.Layer(world.model())
        reply = {"figures": [_figure("Planned", "plan_lines", "total", ["planned"], leave=("line_name", "Red"))]}
        spec, = bf.from_reply(reply, layer, "plan_lines", [], WORDS, world.values)
        self.assertEqual(spec.leave_out, (("line_name", "TOTAL"),))

    def test_a_total_less_a_name_is_the_total_alone(self) -> None:
        world = _World(self)
        layer = bf.Layer(world.model())
        junk = _figure("Planned", "plan_lines", "total", ["planned"])
        junk["subtract"] = ["line_name"]
        spec, = bf.from_reply({"figures": [junk]}, layer, "plan_lines", [], WORDS, world.values)
        self.assertEqual((spec.add, spec.subtract), (("planned",), ()))
        real = _figure("Calls", "slots", "total", ["offered"])
        real["subtract"] = ["short"]
        spec, = bf.from_reply({"figures": [real]}, layer, "slots", [], WORDS, world.values)
        self.assertEqual(spec.subtract, ("short",))

    def test_two_lines_of_one_name_say_their_list(self) -> None:
        world = _World(self)
        specs = [bf.Spec("Travel", "x", bf.TOTAL, "visits", add=("travel",)),
                 bf.Spec("Travel", "x", bf.TOTAL, "checks", add=("travel",))]
        figures = bf.compile_figures(world.model(), bf.merge([], specs), world.say, total_words=WORDS)
        self.assertEqual(sorted(f.name for f in figures), ["Travel (checks)", "Travel (visits)"])

    def test_the_companys_name_is_never_offered_calculated_another_way(self) -> None:
        world = _World(self)
        specs = [bf.Spec("Service level", "x", bf.RATIO, "slots", add=("in_time",), over_add=("offered",),
                         over_subtract=("short",), unit=bf.PERCENT, source="document:company"),
                 bf.Spec("service level", "x", bf.RATIO, "slots", add=("offered",), over_add=("in_time",), source=bf.AI)]
        right, wrong = bf.compile_figures(world.model(), bf.merge([], specs), world.say, total_words=WORDS)
        self.assertEqual(right.blocked, "")
        self.assertEqual(wrong.blocked, world.say("BF-OTHERWISE-WRITTEN", name="service level"))

    def test_a_different_count_is_offered_only_for_a_named_column_or_a_counted_things_number(self) -> None:
        world = _World(self)
        replies = {"slots": [_figure("Different slots", "slots", "different", ["slot"])],
                   "jobs": [_figure("Different jobs", "jobs", "different", ["job_id"])],
                   "plan_lines": [_figure("Different lines", "plan_lines", "different", ["line_name"])]}

        def asked(documents: list[tuple[str, str]]) -> set[str]:
            specs = bf.propose(world.model(), documents, lambda t, s, x: {"figures": replies.get(t, [])}, world.say,
                               limits=LIMITS, total_words=WORDS, values=world.values, read=world.read)
            return {s.name for s in specs if s.kind == bf.DIFFERENT}

        self.assertEqual(asked([]), {"Different jobs"})
        self.assertEqual(asked([("company", "lines in use = different line_name")]), {"Different jobs", "Different lines"})

    def test_a_total_no_company_definition_uses_is_seldom_needed(self) -> None:
        world = _World(self)
        replies = {"slots": [_figure("Calls", "slots", "total", ["offered"]),
                             _figure("Short ones", "slots", "total", ["short"])],
                   "jobs": [_figure("Hours", "jobs", "total", ["hours"], unit="hours")]}

        def listed(documents: list[tuple[str, str]]) -> dict[str, bool]:
            build = world.model()
            specs = bf.propose(build, documents, lambda t, s, x: {"figures": replies.get(t, [])}, world.say,
                               limits=LIMITS, total_words=WORDS, values=world.values, read=world.read)
            return {f.name: f.extra for f in bf.compile_figures(build, bf.merge([], specs), world.say,
                                                                  total_words=WORDS, values=world.values)}

        with_rules = listed([("company", "calls = sum of offered")])
        self.assertEqual((with_rules["Calls"], with_rules["Short ones"], with_rules["Hours"]), (False, True, True))
        without = listed([])  # nothing is written down: nothing is put aside for that
        self.assertEqual((without["Calls"], without["Short ones"], without["Hours"]), (False, False, False))

    def test_unequal_half_hours_give_the_ratio_of_sums(self) -> None:
        world = _World(self)
        build, _records, figures = _proposed(world)
        level = figures["Service level"]
        self.assertEqual((level.blocked, level.question), ("", ""))  # the company's own words say so
        self.assertEqual(level.spec.source, "document:company")
        shown, month = bf.example_value(level, build, world.read)
        true = world.sql("SELECT 100.0 * SUM(in_time) / (SUM(offered) - SUM(short)) FROM slots")
        mean = world.sql("SELECT AVG(100.0 * in_time / (offered - short)) FROM slots WHERE offered > short")
        self.assertEqual(month, "2026-03")
        self.assertAlmostEqual(Decimal(shown.replace(" %", "")), true, delta=Decimal("0.01"))
        self.assertGreater(abs(true - mean), 1)
        self.assertIn("level_pct", figures["Average stored level"].spec.add)
        self.assertTrue(figures["Average stored level"].blocked)  # never a mean of stored percentages

    def test_the_example_is_the_last_month_that_has_a_line(self) -> None:
        world = _World(self)
        build, _records, figures = _proposed(world)

        def read(statement: str) -> tuple[list[str], list[tuple]]:
            if statement.startswith("SELECT MIN("):  # the dates of the table reach further than this figure's lines
                return ["a", "b"], [("2026-03-01", "2026-05-31")]
            return world.read(statement)

        shown, month = bf.example_value(figures["Hours"], build, read)
        self.assertEqual((month, Decimal(shown)), ("2026-03", world.sql("SELECT SUM(hours) FROM jobs")))

    def test_a_total_line_is_not_counted_twice(self) -> None:
        world = _World(self)
        build, _records, figures = _proposed(world)
        plan = figures["Planned work"]
        self.assertEqual(plan.blocked, "")
        self.assertIn(("line_name", "TOTAL"), plan.spec.leave_out)
        shown, _month = bf.example_value(plan, build, world.read)
        true = world.sql("SELECT SUM(planned) FROM plan_lines WHERE line_name <> 'TOTAL'")
        self.assertEqual(Decimal(shown.replace(",", "")), true)

    def test_lines_without_an_own_number_are_never_counted_as_things(self) -> None:
        world = _World(self)
        _build, _records, figures = _proposed(world)
        calls = figures["Number of calls"]
        self.assertTrue(calls.blocked)
        self.assertIsNone(calls.metric)
        self.assertEqual(calls.state, bf.WAITING)  # listed with its reason, not silently dropped
        jobs = figures["Jobs"]
        self.assertEqual(jobs.blocked, "")
        self.assertTrue(jobs.question)  # one line = one job: only the admin says so
        self.assertEqual(jobs.state, bf.WAITING)

    def test_a_confirmed_figure_is_stored_and_a_changed_column_closes_only_it(self) -> None:
        world = _World(self)
        build, records = _approve(world, ["Service level", "Hours"])
        figures = {f.name: f for f in bf.compile_figures(build, records, world.say, total_words=WORDS)}
        self.assertEqual({n: f.state for n, f in figures.items()}, {"Service level": bf.APPROVED, "Hours": bf.APPROVED})
        self.assertEqual(figures["Hours"].version, 1)
        # the column of one figure is another column now
        changed = [dataclasses.replace(r, marks=tuple((p, "text" if p == "jobs.hours" else k) for p, k in r.marks))
                   for r in records]
        figures = {f.name: f for f in bf.compile_figures(build, changed, world.say, total_words=WORDS)}
        self.assertEqual((figures["Hours"].state, figures["Service level"].state), (bf.WAITING, bf.APPROVED))
        self.assertIn("hours", figures["Hours"].question)

    def test_only_who_may_see_every_column_gets_the_figure(self) -> None:
        world = _World(self)
        _approve(world, ["Service level"])

        class Knowledge:
            store = world.store

            def __init__(self, hidden: str) -> None:
                self.hidden = hidden

            def _build(self) -> Any:
                return world.model()

            def _may_see(self, principal: str, path: str) -> bool:
                return principal == "ann" and not path.endswith(self.hidden)

        self.assertEqual([f.name for f in bf.figures_for(Knowledge("nothing"), "ann", world.say)], ["Service level"])
        self.assertEqual(bf.figures_for(Knowledge("/short"), "ann", world.say), [])
        self.assertEqual(bf.figures_for(Knowledge("nothing"), "bob", world.say), [])

    def test_the_admins_yes_allows_the_figure_and_nothing_else(self) -> None:
        world = _World(self)
        build, records = _approve(world, ["Service level", "Hours"])
        # no column is opened for adding up everywhere: that would leave out the figure's fixed exclusions
        self.assertEqual({p.subject: p.decision for p in gm.list_proposals(build) if p.decision}, {})
        figures = bf.compile_figures(build, records, world.say, total_words=WORDS)
        self.assertEqual({(f.state, f.blocked) for f in figures}, {(bf.APPROVED, "")})
        self.assertTrue(all(bf.example_value(f, build, world.read)[0] for f in figures))

    def test_number_conditions_are_declared_apart_from_the_splits(self) -> None:
        world = _World(self)
        build, _records, figures = _proposed(world)
        hours = figures["Hours"]
        self.assertEqual(hours.number_ids, ("jobs.hours",))  # never the number of a line, never a date
        self.assertEqual(hours.filter_ids, hours.split_ids)
        self.assertFalse(set(hours.number_ids) & set(hours.filter_ids))
        self.assertIn("slots.offered", figures["Service level"].number_ids)

    def test_the_admin_is_asked_which_date_when_no_usual_one_is_known(self) -> None:
        world = _World(self)
        build = _no_usual_date(world.model(), "visits")
        spec = bf.Spec("Visit minutes", "x", bf.TOTAL, "visits", add=("minutes",), source=bf.APP)
        records = bf.merge([], [spec])
        figure, = bf.compile_figures(build, records, world.say, total_words=WORDS)
        self.assertEqual((figure.date_id, figure.dates), ("", ("booked", "done")))
        self.assertEqual(figure.question, world.say("BF-ASK-WHICH-DATE"))
        self.assertTrue(figure.alone)  # never in "tick all"
        # a yes without a date is no yes
        figure, = bf.compile_figures(build, bf.decide(records, figure.id, bf.APPROVED), world.say, total_words=WORDS)
        self.assertEqual(figure.state, bf.WAITING)
        chosen = [dataclasses.replace(records[0], state=bf.APPROVED, spec=dataclasses.replace(spec, date="done"))]
        figure, = bf.compile_figures(build, chosen, world.say, total_words=WORDS)
        self.assertEqual((figure.state, figure.date_id), (bf.APPROVED, "visits.done"))
        # a date the AI picked is still asked
        guessed = bf.merge([], [dataclasses.replace(spec, date="booked", source=bf.AI)])
        figure, = bf.compile_figures(build, guessed, world.say, total_words=WORDS)
        self.assertTrue(figure.question and figure.alone)

    def test_two_figures_of_one_table_calculate_each_with_its_own_date(self) -> None:
        world = _World(self)
        build = world.model()
        specs = [bf.Spec("Booked minutes", "x", bf.TOTAL, "visits", add=("minutes",), date="booked"),
                 bf.Spec("Done travel", "x", bf.TOTAL, "visits", add=("travel",), date="done")]
        records = [dataclasses.replace(r, state=bf.APPROVED) for r in bf.merge([], specs)]
        figures = {f.name: f for f in bf.compile_figures(build, records, world.say, total_words=WORDS)}
        for name, column, date, month in (("Booked minutes", "minutes", "booked", "2026-03"),
                                          ("Done travel", "travel", "done", "2026-04")):
            shown, said = bf.example_value(figures[name], build, world.read)
            true = world.sql(f"SELECT SUM({column}) FROM visits WHERE substr({date}, 1, 7) = '{month}'")
            self.assertEqual((said, Decimal(shown.replace(",", ""))), (month, true), name)
        # one model has one date per list: asked to hold both, it says so and never takes one of them silently
        with self.assertRaises(ValueError):
            bf.model_for(build, [f.spec for f in figures.values()])

    def test_the_words_people_say_are_kept_with_the_figure_and_do_not_change_which_one_it_is(self) -> None:
        plain = bf.Spec("calls", "", bf.TOTAL, "half_hours", add=("offered",))
        said = bf.Spec.read({**plain.record(), "said_as": ["calls"]})
        self.assertEqual((said.said_as, said.ident, plain.said_as), (("calls",), plain.ident, ()))

    def test_a_definition_naming_other_columns_does_not_carry_a_figure(self) -> None:
        self.assertEqual(bf.source_of("service level = in_time / (offered - short)", ("in_time", "offered"), [DOCUMENT],
                                      ("in_time", "offered", "short")), bf.AI)
        self.assertEqual(bf.source_of("not in the document", ("in_time",), [DOCUMENT], ("in_time",)), bf.AI)


def _row(ident: str, **more: Any) -> dict[str, Any]:
    row = {"id": ident, "shown": "m", "name": ident, "meaning": "meaning of " + ident, "calculation": "sum", "unit": "number",
           "unit_id": "number", "date": "day", "date_column": "day", "dates": [("day", "day")], "splits": [], "source": "AI",
           "value": "12", "month": "2026-03", "state": "waiting", "question": "", "blocked": "", "extra": False,
           "alone": False, "columns": [("offered", "offered", "add")], "kind": "total", "kinds": list(bf.KINDS),
           "units": list(bf.UNITS), "leave": ("", "")}
    return {**row, **more}


def _section(rows: list[dict[str, Any]]) -> str:
    say = lambda key, **values: key + "".join(" " + str(v) for v in values.values())  # noqa: E731
    return columns_view.figures_section({"rows": rows, "state": "done"}, say, "")


def _red(body: str) -> list[str]:
    buttons = re.findall(r"<button[^>]*>|<a class=\"button-link[^\"]*\"", body)
    return [b for b in buttons if "secondary" not in b]


def test_the_list_is_one_short_row_per_figure_with_one_red_button() -> None:
    rows = [_row("ready"), _row("doubt", question="NOT-SURE"), _row("lines", alone=True, question="ONE-LINE"),
            _row("broken", blocked="WHY-NOT"), _row("rare", extra=True), _row("done", state="approved")]
    body = _section(rows)
    assert len(_red(body)) == 1 and "BF-TICK-ALL 2" in body  # the count of lines keeps its own tick
    assert body.index("BF-UNSURE 2") < body.index('id="doubt"') < body.index("BF-READY 1") < body.index('id="ready"')
    assert body.index('id="ready"') < body.index("BF-EXTRA 1") < body.index('id="rare"')
    assert body.index("BF-CONFIRMED 1") < body.index('id="done"') and body.count("<details open") == 0
    one = body[body.index('id="doubt"'):body.index("</article>", body.index('id="doubt"'))]
    summary = one[one.index("<summary>"):one.index("</summary>")]
    assert all(part in summary for part in ("doubt", "sum", "number", "day", "12", "NOT-SURE"))
    assert 'aria-label="BF-TICK: doubt"' in one and 'aria-label="BF-CROSS: doubt"' in one and "<dl" not in summary
    assert "meaning of doubt" in one[one.index("</summary>"):]
    broken = body[body.index('id="broken"'):]
    assert "WHY-NOT" in broken[:broken.index("</summary>")] and "BF-BLOCKED-DO" in broken[:broken.index("</summary>")]
    assert 'href="/admin/users"' in body and "button-link secondary" in body


def test_when_nothing_is_left_to_tick_the_red_button_leads_on() -> None:
    body = _section([_row("done", state="approved")])
    assert _red(body) == ['<a class="button-link source-primary"']


def test_a_page_somebody_looks_at_does_not_keep_the_ai_from_proposing(monkeypatch, tmp_path) -> None:
    """The app keeps the AI's background work quiet while pages are looked at; the admin waits on such a page."""
    asked = []

    class Quiet:
        gave_way = 0
        now = False

        def ready_adapter(self) -> Any:
            return self

        def learn_at_once(self) -> None:
            self.now = True

        def learn_form(self, text: str, **_more: Any) -> dict[str, Any] | None:
            if not self.now:
                self.gave_way += 1
                return None
            return {"figures": []}

    def propose(build, documents, ask, say, **_more: Any) -> list[Any]:
        asked.append(ask("jobs", {}, "text"))
        return []

    monkeypatch.setattr(bf, "propose", propose)
    monkeypatch.setattr(bf, "values_of", lambda read: None)
    path = tmp_path / "proposed.json"
    bf.propose_to_file(path, "mark", None, [], Quiet(), None, system="", total_words=(), read=None,
                       limits={"seconds_per_list": 5, "pause_seconds": 0.01, "max_reply_tokens": 10})
    assert asked == [{"figures": []}] and bf.read_proposed(path)["state"] == "done"


def test_twenty_four_monthly_lists_are_one_figure(built) -> None:  # noqa: F811
    store, source = built["store"], built["source"]
    hidden = kb.read_hidden_names(store, store.active_generation())
    from autorag.engine import layer_publish

    svc = built["svc"]
    prepared = layer_publish.LayerSettings(svc, source.source_id, lambda: store.gen_dir(store.active_generation()) / "topic.sqlite")
    build = gm.current_build(store, source.source_id, config_service=prepared, pack={}, hidden_names=hidden)
    say = lambda key, **values: _text(svc, key, **values)  # noqa: E731
    layer = bf.Layer(build)
    named = [(t, c) for t in layer.table_names() for c in layer.columns.get(t, {}) if c.endswith("talk_seconds")]
    # the 24 month lists of the two databases are one table of the layer; the source's other lists (a yearly running
    # snapshot, wide report sheets) are no months and stay their own
    assert not [t for t, _ in named if re.search(r"\d{4}_\d{2}", t)], named
    named = [(t, c) for t, c in named if t == "calls"]
    assert len(named) == 1, layer.table_names()
    table, column = named[0]
    spec = bf.Spec("Talk time", "Talk time", bf.TOTAL, table, add=(column,))
    figure, = bf.compile_figures(build, bf.merge([], [spec]), say)
    assert figure.blocked == "" and figure.metric is not None

    def read(statement: str):
        with contextlib.closing(sqlite3.connect(store.gen_dir(store.active_generation()) / "topic.sqlite")) as conn:
            cursor = conn.execute(statement)
            return [d[0] for d in cursor.description], cursor.fetchall()

    shown, month = bf.example_value(figure, build, read)
    total = 0
    for path in built["databases"].values():
        with contextlib.closing(sqlite3.connect(path)) as conn:
            for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name GLOB 'calls_[0-9][0-9][0-9][0-9]_[0-9][0-9]'"):
                total += conn.execute(f"SELECT COALESCE(SUM(talk_seconds), 0) FROM {name} WHERE substr(call_date,1,7)=?",
                                      (month,)).fetchone()[0]
    assert month and Decimal(shown.replace(",", "")) == total, (month, shown, total)


def test_the_page_lists_the_ais_figures_and_one_click_confirms_the_sure_ones(built, tmp_path) -> None:  # noqa: F811
    """The Confirm data page on the published layer: the AI's proposal arrives, "tick all" stores the figures in the layer."""
    import html
    import re
    import time
    from types import SimpleNamespace

    from autorag.engine import layer_publish
    from autorag.ui import admin_pages

    store, source, svc = built["store"], built["source"], built["svc"]
    prepared = layer_publish.LayerSettings(svc, source.source_id,
                                           lambda: store.gen_dir(store.active_generation()) / "topic.sqlite")

    def build() -> Any:
        return gm.current_build(store, source.source_id, config_service=prepared, pack={},
                                hidden_names=kb.read_hidden_names(store, store.active_generation()))

    ctx = SimpleNamespace(config=prepared, sources=SimpleNamespace(data_root=built["data"]),
                          knowledge=SimpleNamespace(store=store, _build=build))
    request = SimpleNamespace(cookies={"csrf": "x"})
    layer = bf.Layer(build())
    table = next(t for t in layer.table_names() if any(c.endswith("talk_seconds") for c in layer.columns.get(t, {})))
    column = next(c for c in layer.columns[table] if c.endswith("talk_seconds"))

    class Ai:
        gave_way = 0

        def ready_adapter(self) -> Any:
            return self

        def learn_form(self, text: str, **_more: Any) -> dict[str, Any]:
            return {"figures": [_figure("Talk time", table, "total", [column], unit="seconds")]
                    if column in text else []}

    until = time.monotonic() + 300
    while True:
        body, waiting = admin_pages._figures_body(ctx, request, Ai())  # noqa: SLF001
        if 'http-equiv="refresh"' not in body:
            break
        assert time.monotonic() < until, body
        time.sleep(1)
    assert waiting and "Talk time" in body
    form = re.search(r'action="/admin/data/figures/all">(.*?)</form>', body, re.S).group(1)
    sent = {k: html.unescape(v) for k, v in re.findall(r'name="([^"]+)" value="([^"]*)"', form)}
    assert sent["state"] == "approved"
    outcome, _ = admin_pages._decide_figures(ctx, "admin", "all", sent)  # noqa: SLF001
    assert outcome == "saved"
    stored = {r.ident: r.state for r in bf.stored_records(store)}
    assert {stored[k[2:]] for k in sent if k.startswith("i:")} == {bf.APPROVED}
    assert admin_pages._decide_figures(ctx, "admin", "all", {**sent, "i:bf_none": "x"})[0] != "saved"  # noqa: SLF001
