"""stop10: every fact of the sentence a person reads is compared with the plan and with what `catalogue.prepare` will read.
Invented data: names that look alike ("Customer ID", "Customer age", "Customer name") and several date columns."""

from __future__ import annotations

import datetime as dt
import itertools
import unittest
from dataclasses import replace
from types import SimpleNamespace

from autorag.engine import catalogue as cg
from autorag.engine import generated_measures as gm
from autorag.engine import metric_guards as mg
from autorag.engine import question_plan as qp

_ADD = ("sum", "average", "smallest", "largest")


def _table(name: str, one: str) -> gm.Entry:
    return gm.Entry(name, gm.TABLE, name, "", name, "", gm.R_TABLE, (("rows", True), ("share", True)),
                    parts=(("id", "int"),), one=one, numbered=True)


def _column(ident: str, name: str, role: str, operations: tuple[str, ...]) -> gm.Entry:
    table, column = ident.split(".")
    return gm.Entry(ident, gm.COLUMN, table, column, name, "", role, tuple((o, True) for o in operations),
                    "date" if role == gm.R_DATE else "int")


ENTRIES = (
    _table("orders", "order"), _table("customers", "customer"), _table("lines", "line"),
    _column("orders.customer_id", "customer ID", gm.R_LINK, ("different",)),
    _column("orders.customer_age", "customer age", gm.R_GROUP, ("different", *_ADD)),
    _column("orders.customer_city", "customer city", gm.R_GROUP, ("different",)),
    _column("orders.order_date", "order date", gm.R_DATE, ("smallest", "largest", "last")),
    _column("orders.ship_date", "ship date", gm.R_DATE, ("smallest", "largest", "last")),
    _column("orders.freight", "freight", gm.R_AMOUNT, _ADD),
    _column("customers.city", "city", gm.R_GROUP, ("different",)),
    _column("customers.joined", "joined date", gm.R_DATE, ("smallest", "largest", "last")),
    _column("lines.quantity", "quantity", gm.R_QUANTITY, _ADD),
    replace(_column("lines.stock", "stock level", gm.R_STOCK, (*_ADD, "last")), holds="daily"),
)
MODEL = mg.Model(
    tables=(mg.Table("orders", ("id",), "order_date", "day"), mg.Table("customers", ("id",), "joined", "day"),
            mg.Table("lines", ("id",), mg.ROW_DATE, "day", date_via=("order_id", "orders", "id", "order_date"))),
    measures=(),
    dimensions=tuple(mg.Dimension("d_" + e.id.replace(".", "_"), e.table, e.column) for e in ENTRIES
                     if e.kind == gm.COLUMN and e.role in (gm.R_GROUP, gm.R_LINK)),
    links=(mg.Link("orders", "customer_id", "customers", "id", True), mg.Link("lines", "order_id", "orders", "id", True)),
    time_units=("day",))
CATALOGUE = SimpleNamespace(entries=ENTRIES, model=MODEL, source_id="s", layer=())
LISTED = cg.Listing(cg.listing(CATALOGUE, lambda table, column: True), CATALOGUE)
NAMES = {e.id: e.name for e in ENTRIES}
# the date column each table and each asked date must be said as, written by hand
USUAL = {"orders": "order date", "customers": "joined date", "lines": "order date"}
FIGURE = {"rows": "How many", "different": "How many different", "sum": "total", "average": "average",
          "smallest": "smallest", "largest": "largest"}
CALCULATIONS = (
    ("rows", "orders"), ("rows", "customers"), ("rows", "lines"), ("different", "orders.customer_id"),
    ("different", "orders.customer_age"), ("sum", "orders.freight"), ("average", "orders.customer_age"),
    ("sum", "lines.quantity"), ("smallest", "orders.ship_date"), ("largest", "orders.order_date"),
    ("smallest", "customers.joined"), ("largest", "orders.freight"), ("largest", "orders.ship_date"),
    ("sum", "lines.stock"), ("average", "lines.stock"), ("share", "orders.freight"), ("share", "orders"),
)
SHAPES = (
    {}, {"year": 2017}, {"year": 2018, "month": 3}, {"split": ["orders.customer_age"]},
    {"split": ["orders.customer_id"], "top": 3}, {"split": ["orders.customer_city"], "top": 1},
    {"filters": [("orders.customer_city", "Cairo")]}, {"date": "orders.ship_date", "year": 2019},
    {"filters": [("orders.customer_age", "30"), ("customers.city", "Giza")]},
    {"split": ["orders.customer_age", "orders.customer_city"]},
    {"split": ["orders.customer_age", "orders.customer_city"], "top": 3},
    {"split": ["orders.customer_city", "orders.customer_age"], "top": 1, "year": 2017},
    {"split": ["orders.customer_city"], "top": 3, "year": 2017},
)


def _plans() -> list[dict]:
    """The plans the calculation itself accepts, one of each calculation with each shape."""
    out = []
    for (operation, column), shape in itertools.product(CALCULATIONS, SHAPES):
        form = {"operation": operation, "column": column, "split": list(shape.get("split", [])),
                "filters": [{"column": c, "value": v} for c, v in shape.get("filters", [])],
                "year": shape.get("year", 0), "month": shape.get("month", 0), "top": shape.get("top", 0),
                **({"date": shape["date"]} if "date" in shape else {})}
        try:
            cg.prepare(CATALOGUE, cg.read_plan(form))
        except cg.Refused:
            continue
        out.append(form)
    return out


class EveryFactOfTheSentenceIsAFactOfThePlan(unittest.TestCase):
    def test_at_least_forty_plans(self) -> None:
        plans = _plans()
        self.assertGreaterEqual(len(plans), 40)
        for form in plans:
            with self.subTest(form=form):
                self._compare(form)

    def _compare(self, form: dict) -> None:
        line, facts = qp.lines(form, LISTED)
        self._calculated(form, qp.two_lines(line, facts))
        if not facts:  # no true sentence: the bare facts as a list
            self._listed(form, line)
            return
        said = qp.two_lines(line, facts)
        operation, column, split, top = form["operation"], form["column"], form["split"], form["top"]
        table = column.split(".")[0]
        state = column == "lines.stock" and operation == "sum"  # the newest one, never added over days
        # figure and table
        if top:  # "Which ... have the most / the largest total ...?"
            self.assertIn({"rows": f"most {table}", "different": "most different", "sum": "newest" if state else "total"}.get(operation, operation), line)
        else:
            self.assertIn("newest" if state else FIGURE[operation], line)
            if operation == "rows":
                self.assertIn(f"How many {table}", line)
        # column: by its full name, except a key that is called by its thing
        if column == "orders.customer_id":
            self.assertIn("different customers", line)
        elif "." in column and not (operation in ("smallest", "largest") and top):
            self.assertIn(NAMES[column], line)
        if column == "orders.customer_age":
            self.assertNotIn("different customers", line)
        # split and filters: "customer age" is never "customer"
        for part in split:
            want = "customer" if part == "orders.customer_id" else NAMES[part].removesuffix("y")
            # another table's column says whose it is ("per order customer age")
            self.assertRegex(line, rf"(per|and|Which( \d+)?) (order )?{want}(s|ies|y)?\b")
        for found in form["filters"]:
            self.assertIn(found["value"], said)
            self.assertIn(NAMES[found["column"]], said)
        # date column: the one the calculation reads
        edge = operation in ("smallest", "largest") and column in ("orders.ship_date", "orders.order_date", "customers.joined")
        date = NAMES[column] if edge else NAMES[form["date"]] if "date" in form else USUAL[table]
        self.assertIn(f"(by {date})", facts[0])
        # period
        if form["month"]:
            self.assertIn(f"March {form['year']}", facts[0])
        else:
            self.assertIn(str(form["year"] or "all dates"), facts[0])
        # N, and that equal places are all kept
        self.assertEqual(any(f == "Tied places are all shown" for f in facts), bool(top), said)
        if top > 1:
            self.assertIn(f"Which {top} ", line)


    def _calculated(self, form: dict, said: str) -> None:
        """Every sentence, a list too, says what `prepare` calculates."""
        prepared = cg.prepare(CATALOGUE, cg.read_plan(form))
        if prepared.operation == gm.OP_LAST:  # a state of a day: never "total" or "added up"
            self.assertIn("newest", said)
            self.assertNotIn("total", said)
            self.assertNotIn("the sum of", said)
        cut = not prepared.edge and bool(cg.date_read(CATALOGUE, prepared)) \
            and (not form["year"] or form["year"] >= dt.date.today().year)
        self.assertEqual("up to today" in said, cut, said)
        self.assertEqual("Tied places are all shown" in said, bool(form["top"]), said)

    def _listed(self, form: dict, line: str) -> None:
        self.assertIn("I read your question as: ", line)
        for part in form["split"]:
            self.assertIn(NAMES[part], line)
        if form["top"]:
            self.assertIn(f"only the {form['top']} largest", line)

    def test_each_kind_is_among_them(self) -> None:
        plans = _plans()
        for kind in (lambda f: f["column"] == "lines.stock" and f["top"], lambda f: len(f["split"]) == 2 and f["top"],
                     lambda f: f["operation"] == "share", lambda f: f["operation"] == "largest" and "ship" in f["column"]):
            self.assertTrue(any(kind(f) for f in plans))

    def test_top_of_a_daily_stock_is_asked_as_the_newest(self) -> None:
        form = {"operation": "sum", "column": "lines.stock", "split": ["orders.customer_city"], "filters": [],
                "year": 0, "month": 0, "top": 3}
        self.assertIn("largest newest stock level", qp.lines(form, LISTED)[0])

    def test_a_button_without_a_sentence_shows_what_is_calculated(self) -> None:
        form = {"operation": "sum", "column": "lines.stock", "split": ["orders.customer_age", "orders.customer_city"],
                "filters": [], "year": 0, "month": 0, "top": 3}
        sent = qp.plan_words(form, LISTED)
        (label,), _ = qp.buttons({sent: form}, LISTED)
        self.assertIn("newest", label)
        self.assertIn("Tied places are all shown", label)


class NamesThatLookAlike(unittest.TestCase):
    def test_only_the_key_of_a_thing_is_called_by_the_thing(self) -> None:
        self.assertEqual(qp.thing_of("orders.customer_id", LISTED, counted=True), "customers")
        self.assertEqual(qp.thing_of("orders.customer_age", LISTED), "")
        named = [*LISTED, {**LISTED[3], "id": "orders.customer_name", "name": "customer name", "role": gm.R_NAME}]
        self.assertEqual(qp.thing_of("orders.customer_id", named), "")  # two columns would read "customer"
        self.assertEqual(qp.thing_of("orders.customer_name", named, counted=True), "")  # names may repeat


if __name__ == "__main__":
    unittest.main()
