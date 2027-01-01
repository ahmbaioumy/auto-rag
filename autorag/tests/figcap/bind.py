"""The independent cases bound to the app (figexec): the file is built by the app's own Build, each case's figure is a business
figure confirmed as the admin confirms it (README.txt: its calculation, date, filters and splits), and the names of the cases
become the app's ids. No expected value is read or changed here.

Two things the app's figure form can not say as the README says it:
  * late_rate divides by the NUMBER of lines; a ratio of the app divides sums. The file gets a column `one` that is 1 on every
    line, so SUM(one) is that number.
  * which splits and filters a figure allows is narrowed to the README's list (the app offers every group of the list).

One setting of the app is changed as an admin would: the lists have 7 to 24 lines, fewer than the app's privacy rule asks of a
column before it shows it (auto_build.min_value_check_rows), so that number is 1 here. A second one: "weight" stands among the
words of personal columns (a person's weight), and here it is a parcel's, so the word is taken off the list. Without that the
app refuses the confirmed figure over weight_kg even after an admin's "use" (business_figures refuses every personal column).
The dates of the file are declared DATE instead of TEXT: the same values."""

from __future__ import annotations

import contextlib
import dataclasses
import datetime as dt
import sqlite3
import unittest
from pathlib import Path
from typing import Any

from autorag.engine import answer_model as am
from autorag.engine import business_figures as bf
from autorag.engine import figure_choice as fc
from autorag.engine import figure_execution as fx
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_build as kb
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as rm
from autorag.tests.figcap.data import build_database

SPECS = {
    "delivery_count": bf.Spec("Deliveries", "count delivery rows", bf.ROWS, "deliveries", date="delivered_on",
                              source=bf.ADMIN),
    "weight_total": bf.Spec("Delivered weight", "sum of weight", bf.TOTAL, "deliveries", add=("weight_kg",),
                            date="delivered_on", source=bf.ADMIN),
    "late_rate": bf.Spec("Late delivery rate", "share delivered late", bf.RATIO, "deliveries", add=("late",),
                         over_add=("one",), unit=bf.PERCENT, date="delivered_on", source=bf.ADMIN),
    "plan_total": bf.Spec("Planned weight", "sum of planned weight", bf.TOTAL, "daily_plan", add=("planned_kg",),
                          date="planned_on", leave_out=(("depot", "TOTAL"),), source=bf.ADMIN),
    "daily_reading_total": bf.Spec("Measured parcel total", "sum of measured weight", bf.TOTAL, "daily_readings",
                                   add=("measured_kg",), date="read_on", source=bf.ADMIN),
}
TABLES = {name: spec.table for name, spec in SPECS.items()}
SPLITS = {"delivery_count": ("depot", "vehicle_type"), "weight_total": ("depot", "vehicle_type"), "late_rate": (),
          "plan_total": ("depot",), "daily_reading_total": ("depot",)}
FILTERS = {"delivery_count": ("depot", "vehicle_type"), "weight_total": ("depot", "vehicle_type"), "late_rate": ("depot",),
           "plan_total": ("depot",), "daily_reading_total": ("depot",)}


def _service(db: Path) -> Any:
    base = _USUAL(db)
    data = base.load().to_dict()
    data["auto_build"]["min_value_check_rows"] = 1
    built = base._validate_and_build(data)  # noqa: SLF001 - the settings an admin would save

    class _Svc(type(base)):  # type: ignore[misc]
        def load(self, overrides: Any = None):  # type: ignore[override]
            return built

        def engine_setting(self, section: str, key: str) -> Any:
            found = super().engine_setting(section, key)
            return [w for w in found if w != "weight"] if key == "personal_words" else found

    return _Svc()


_USUAL = rm._service  # noqa: SLF001


def _database(path: Path) -> Path:
    build_database(path)
    with contextlib.closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("ALTER TABLE deliveries ADD COLUMN one INTEGER NOT NULL DEFAULT 1")
        made = conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table'").fetchall()
        for name, ddl in made:  # a date is declared a date; the values stay
            dated = ddl.replace("delivered_on TEXT", "delivered_on DATE").replace("planned_on TEXT", "planned_on DATE") \
                .replace("read_on TEXT", "read_on DATE")
            if dated != ddl:
                conn.execute(f"ALTER TABLE {name} RENAME TO old_{name}")
                conn.execute(dated)
                conn.execute(f"INSERT INTO {name} SELECT * FROM old_{name}")
                conn.execute(f"DROP TABLE old_{name}")
    return path


class App:
    """The app's Build of the cases' file with the five figures confirmed."""

    def __init__(self, case: unittest.TestCase) -> None:
        original = rm._db, rm._service  # noqa: SLF001
        rm._db, rm._service = _database, _service  # noqa: SLF001
        try:
            self.world = rm._World(case)  # noqa: SLF001
        finally:
            rm._db, rm._service = original  # noqa: SLF001
        self.world.hidden = ()
        self.world.build()
        auth = tr._auth(case)  # noqa: SLF001
        auth.grant_resource("analyst", [rm.SRC])
        store = self.world.store
        gm.confirm_all_clear(store, self.world.model(), by="admin")
        am.accept_recommended(store, self.world.model, by="admin")
        records = bf.merge([], tuple(SPECS.values()))
        chosen = [r for record in records for r in bf.decide(records, record.ident, bf.APPROVED)]
        kb.save_confirmations(store, bf.confirmations_of(chosen, self.world.model(), by="admin"))
        found = {f.id: f for f in bf.compile_figures(self.world.model(), bf.stored_records(store), lambda key, **v: key)}
        self.engine = self.world.engine(auth)
        dims = {(d.table, d.column): d.id for d in self.engine.catalogue_now().model.dimensions}
        self.figures = []
        for name, spec in SPECS.items():
            figure = found[spec.ident]
            print("FIGURE", name, figure.state, figure.blocked, figure.split_ids)
            self.figures.append(dataclasses.replace(
                figure, name=name, split_ids=tuple(dims[(spec.table, c)] for c in SPLITS[name] if (spec.table, c) in dims),
                filter_ids=tuple(dims[(spec.table, c)] for c in FILTERS[name] if (spec.table, c) in dims)))

    def binding(self, today: str) -> fc.LayerBinding:
        return fx.binding_of(self.engine, dt.date.fromisoformat(today))


def translate(choice: dict[str, Any], figures: list[Any], binding: fc.LayerBinding) -> dict[str, Any]:
    """The case's figure and column names as the app's ids; anything unknown is left as written (the app refuses it)."""
    ids = {f.name: f.id for f in figures}
    dims = {(c.table, c.column): ident for ident, c in binding.dimensions.items()}

    def column(figure: str, name: str) -> str:
        table = TABLES.get(figure, "")
        return dims.get((table, name)) or (f"{table}.{name}" if f"{table}.{name}" in binding.numbers else name)

    def part(figure: str, raw: dict[str, Any]) -> dict[str, Any]:
        if raw["t"] == "filter":
            name = column(figure, raw["dimension"])
            if raw["op"] in fc.NUMBER_OPS:
                name = f"{TABLES.get(figure, '')}.{raw['dimension']}"
            return {**raw, "dimension": name}
        if raw["t"] == "split":
            return {**raw, "dimensions": [dims.get((TABLES.get(figure, ""), n), n) for n in raw["dimensions"]]}
        if raw["t"] == "compare":
            other = raw["other"]
            return {**raw, "other": {**other, "figure": ids.get(other["figure"], other["figure"]),
                                     "parts": [part(other["figure"], p) for p in other["parts"]]}}
        return raw

    return {**choice, "figure": ids.get(choice["figure"], choice["figure"]),
            "parts": [part(choice["figure"], p) for p in choice["parts"]]}
