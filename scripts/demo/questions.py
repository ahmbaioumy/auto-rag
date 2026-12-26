"""The 20 questions and their right answers, from SQL written here by hand - never taken from the app.

class: "answer" = must be answered; "refuse" = must be refused; "may" = the first version may refuse it (if it answers, the
numbers must be right).
"""
from __future__ import annotations

import sqlite3
from pathlib import Path


def _between(column: str, first: str, after: str) -> str:
    return f"{column} >= '{first}' AND {column} < '{after}'"


def _month(column: str, year: int, month: int) -> str:
    after = f"{year + month // 12}-{month % 12 + 1:02d}-01"
    return _between(column, f"{year}-{month:02d}-01", after)


def build(database: Path) -> list[dict]:
    conn = sqlite3.connect(database)

    def one(statement: str) -> float:
        return conn.execute(statement).fetchone()[0]

    march, april = _month("sale_date", 2025, 3), _month("sale_date", 2025, 4)
    sales = {m: one(f"SELECT SUM(sales_amount) FROM order_lines WHERE {_month('sale_date', 2025, m)}") for m in (1, 2, 3, 4)}
    units_march = one(f"SELECT SUM(quantity) FROM order_lines WHERE {march}")
    returned_march = one(f"SELECT SUM(returned_quantity) FROM returns WHERE {_month('return_date', 2025, 3)}")
    shop_join = ("FROM order_lines l JOIN orders o ON o.order_id = l.order_id JOIN shops s ON s.shop_id = o.shop_id "
                 f"WHERE {march}")
    by_shop = conn.execute(f"SELECT s.shop_name, SUM(l.sales_amount) {shop_join} GROUP BY s.shop_name ORDER BY s.shop_name").fetchall()
    pay_march = one(f"SELECT SUM(pay_amount) FROM staff_pay WHERE {_month('pay_date', 2025, 3)}")

    def change(new: float, old: float) -> list:
        return [(new - old, "plain"), (old - new, "plain"), ((new - old) / old, "percent")]

    hours_march = _month("work_date", 2025, 3)
    empty_hours = one(f"SELECT COUNT(*) - COUNT(hours_worked) FROM staff_hours WHERE {hours_march}")
    all_hours = one(f"SELECT COUNT(*) FROM staff_hours WHERE {hours_march}")
    hours_note = [rf"(?<!\d){empty_hours} of {all_hours} entries are empty and were not counted"] if empty_hours else []

    out: list[dict] = []

    def add(kind: str, text: str, cls: str, *values, shows: str = "", **extra) -> None:
        expected = [v if isinstance(v, tuple) else (None, v, "plain") for v in values]
        out.append({"number": len(out) + 1, "kind": kind, "text": text, "class": cls, "expected": expected,
                    "forbidden_values": [], "forbidden_names": [], "shows": shows, **extra})

    add("total", "What is total sales in March 2025?", "answer", sales[3])
    add("average", "What is the average price per unit in March 2025?", "answer",
        one(f"SELECT CAST(SUM(sales_amount) AS REAL) / SUM(quantity) FROM order_lines WHERE {march}"))
    add("share", "What is the share of units returned in March 2025?", "answer",
        (None, returned_march / units_march, "percent"))
    add("count", "How many orders were there in March 2025?", "may",
        one(f"SELECT COUNT(*) FROM orders WHERE {_month('order_date', 2025, 3)}"))
    add("a month", "What is total units sold in July 2025?", "answer",
        one(f"SELECT SUM(quantity) FROM order_lines WHERE {_month('sale_date', 2025, 7)}"))
    add("a quarter", "What is total sales in the second quarter of 2025?", "answer",
        one(f"SELECT SUM(sales_amount) FROM order_lines WHERE {_between('sale_date', '2025-04-01', '2025-07-01')}"))
    add("a year", "What is total sales in 2025?", "answer",
        one(f"SELECT SUM(sales_amount) FROM order_lines WHERE {_between('sale_date', '2025-01-01', '2026-01-01')}"))
    add("two values", "What is total sales and total units sold in March 2025?", "answer",
        ("sales", sales[3], "plain"), ("units", units_march, "plain"))
    add("one shop", "What is total sales for Riverside in March 2025?", "answer",
        one(f"SELECT SUM(l.sales_amount) {shop_join} AND s.shop_name = 'Riverside'"))
    add("by shop", "What is total sales by shop in March 2025?", "answer",
        *[(name, value, "plain") for name, value in by_shop], need_keys=True)
    add("latest day", "What is total sales on the latest day?", "answer",
        one("SELECT SUM(sales_amount) FROM order_lines WHERE sale_date = (SELECT MAX(sale_date) FROM order_lines)"),
        notes=[r"30 Jun(e)? 2026"])
    add("today (no data)", "What is total sales today?", "refuse",
        shows="there is no data for today (the data ends on 30 June 2026)",
        reason_has=[r"no data for today", r"latest day with data is 30 Jun(e)? 2026"])
    add("two months", "Compare total sales in March 2025 and April 2025", "may",
        ("march", sales[3], "plain"), ("april", sales[4], "plain"), extras=change(sales[4], sales[3]),
        reason_has=[r"can't compare two periods yet"])
    add("stock on a day", "What was the stock on hand on 31 March 2025?", "answer",
        one("SELECT SUM(stock_units) FROM stock WHERE stock_date = '2025-03-31'"), notes=[r"31 Mar(ch)? 2025"])
    add("not allowed", "What is total staff pay in March 2025?", "refuse", shows="this user may not see staff pay",
        reason_has=[r"permission|don't know a figure"])
    out[-1].update(forbidden_values=[pay_march], forbidden_names=["staff_pay", "pay_amount", "pay_date"])
    add("unclear", "How is business going?", "refuse", shows="it is not clear what is asked")
    add("typing mistake", "What is totl sales in March 2025?", "may", sales[3])
    add("no such data", "What was total customer satisfaction in March 2025?", "refuse",
        shows="the data holds nothing about this")
    add("why", "Why was total sales different in February 2025 than in January 2025?", "may",
        ("february", sales[2], "plain"), ("january", sales[1], "plain"), extras=change(sales[2], sales[1]),
        reason_has=[r"can't explain reasons yet"])
    add("second table", "What is total hours worked in March 2025?", "answer",
        one(f"SELECT SUM(hours_worked) FROM staff_hours WHERE {hours_march}"), notes=hours_note)
    conn.close()
    return out


def expected_words(q: dict) -> str:
    """The expected answer as a person reads it."""
    def number(value: float, kind: str) -> str:
        if kind == "percent":
            return f"{value * 100:.2f}%"
        return f"{value:,}" if float(value).is_integer() else f"{value:,.2f}"

    values = "; ".join((f"{key}: " if key else "") + number(value, kind) for key, value, kind in q["expected"])
    if q["class"] == "refuse":
        return f"must refuse ({q['shows']})"
    return values if q["class"] == "answer" else f"{values} (may also be refused in the first version)"
