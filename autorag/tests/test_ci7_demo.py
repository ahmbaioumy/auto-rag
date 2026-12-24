"""ci7: demo questions 2, 4, 6, 12-14 and 16-19 word for word on a small invented shop database; every expected figure comes
from SQL written here, never from the app."""

from __future__ import annotations

import dataclasses
import sqlite3
import unittest
import warnings

from autorag.engine import answer_engine as ae
from autorag.engine import metric_builder as mb
from autorag.engine import metric_guards as mg
from autorag.tests import test_g4_engine as te

_SHOP_SQL = (
    "CREATE TABLE lines (line_id INTEGER, sale_date TEXT, quantity INTEGER, sales_amount INTEGER)",
    "INSERT INTO lines VALUES (1, '2025-01-10', 4, 40), (2, '2025-02-11', 5, 75), (3, '2025-03-01', 3, 30), "
    "(4, '2025-03-31', 7, 140), (5, '2025-04-15', 2, 50), (6, '2025-06-30', 6, 66), (7, '2025-07-01', 9, 900)",
    "CREATE TABLE stock (product_id INTEGER, stock_date TEXT, stock_units INTEGER)",
    "INSERT INTO stock VALUES (1, '2025-03-30', 500), (2, '2025-03-30', 600), (1, '2025-03-31', 80), (2, '2025-03-31', 45), "
    "(1, '2025-04-01', 700), (2, '2025-04-01', 800)",
)


def setUpModule() -> None:
    te.setUpModule()


def tearDownModule() -> None:
    te.tearDownModule()


def _shop(case: unittest.TestCase) -> te.World:
    world = te.World(case, extra_sql=_SHOP_SQL, extra_tables=("lines", "stock"))
    catalogue = world.engine._catalogue
    model = dataclasses.replace(
        catalogue.model,
        tables=(*catalogue.model.tables,
                mg.Table("lines", ("line_id",), time_column="sale_date", time_unit="day", label="order line"),
                mg.Table("stock", ("product_id", "stock_date"), time_column="stock_date", time_unit="day", label="stock",
                         entity_columns=("product_id",))),
        measures=(*catalogue.model.measures,
                  mg.Measure("quantity", "lines", "quantity", column_type="int", additivity="additive"),
                  mg.Measure("sales_amount", "lines", "sales_amount", column_type="int", additivity="additive"),
                  mg.Measure("stock_units", "stock", "stock_units", column_type="int", additivity="semi_additive:last")))
    metrics = (
        mb.MetricSpec("SALES", "v", "SUM(sales_amount)", None, ("total sales",), "count", "Total sales"),
        mb.MetricSpec("UNITS", "v", "SUM(quantity)", None, ("total units sold",), "count", "Total units sold"),
        mb.MetricSpec("PRICE", "v", "SUM(sales_amount) / SUM(quantity)", None, ("average price per unit",), "",
                      "Average price per unit"),
        mb.MetricSpec("STOCK", "v", "SUM(stock_units)", None, ("stock on hand",), "count", "Stock on hand"),
    )
    world.engine._catalogue = dataclasses.replace(catalogue, model=model, metrics=metrics)
    return world


class DemoQuestionTests(unittest.TestCase):
    def test_demo_questions_give_the_reference_figure_or_the_plain_reason(self) -> None:
        world = _shop(self)
        conn = sqlite3.connect(world.db)
        self.addCleanup(conn.close)

        def one(statement: str) -> float:
            return conn.execute(statement).fetchone()[0]

        march = "sale_date >= '2025-03-01' AND sale_date < '2025-04-01'"
        price = one(f"SELECT SUM(sales_amount) * 1.0 / SUM(quantity) FROM lines WHERE {march}")
        quarter = one("SELECT SUM(sales_amount) FROM lines WHERE sale_date >= '2025-04-01' AND sale_date < '2025-07-01'")
        march_total = one(f"SELECT SUM(sales_amount) FROM lines WHERE {march}")
        stock = one("SELECT SUM(stock_units) FROM stock WHERE stock_date = '2025-03-31'")
        # number -> (question, figure that must be shown or None, message id of the refusal or None)
        cases = {
            2: ("What is the average price per unit in March 2025?", f"{price:.2f}", None),
            4: ("How many orders were there in March 2025?", None, ae.MSG_NOTHING_FOUND),
            6: ("What is total sales in the second quarter of 2025?", str(quarter), None),
            12: ("What is total sales today?", None, ae.MSG_NO_DATA),
            13: ("Compare total sales in March 2025 and April 2025", None, ae.MSG_COMPARE_PERIODS),
            14: ("What was the stock on hand on 31 March 2025?", str(stock), None),
            16: ("How is business going?", None, ae.MSG_NOTHING_FOUND),
            17: ("What is totl sales in March 2025?", str(march_total), None),  # OWN-28: obvious typo, answered and said
            18: ("What was total customer satisfaction in March 2025?", None, ae.MSG_NOTHING_FOUND),
            19: ("Why was total sales different in February 2025 than in January 2025?", None, ae.MSG_WHY_UNSUPPORTED),
        }
        wrong, reads = [], {}
        for number, (question, figure, refusal) in cases.items():
            before = len(world.sql)
            out = world.ask(question)
            reads[number] = len(world.sql) - before
            right = (out.message_id == refusal and (figure is None and out.text == "" and bool(out.message)
                                                    or figure is not None and figure in out.text))
            print(f"DEMO | {number} | {question} | {out.text or out.message} {' '.join(out.note_texts)} | {out.message_id} | "
                  f"{'yes' if right else 'NO'}")
            if not right:
                wrong.append(number)
        warnings.warn(f"J4 queries per demo question (number: count), no limit: {reads}", stacklevel=1)  # shown by pytest -q
        self.assertEqual(wrong, [])
        cat = world.engine._catalogue  # noqa: SLF001 - J3: no measure of the test database has unreadable dependencies
        self.assertEqual([m.metric_id for m in cat.metrics
                          if mb.dependencies(m, cat.model, parameters=cat.parameters) is None], [])

    def test_a_plain_figure_over_all_dates_is_not_refused(self) -> None:
        world = _shop(self)  # J2: a plain sum or ratio over a dated table must not be refused as "could not be checked"
        for question in ("What is total sales?", "What is total units sold?", "What is average price per unit?",
                         "What is stock on hand?"):
            out = world.ask(question)
            self.assertEqual(out.message_id, None, (question, out.note_texts))


if __name__ == "__main__":
    unittest.main()
