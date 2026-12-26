"""The invented shop company of the demo: 8 tables, 18 months, fixed seed. Nothing here is real; no file in the repo.

One route only between any two tables: shops <- orders <- order_lines -> products <- stock; order_lines <- returns;
shops <- staff_hours; shops <- staff_pay. The demo user may not see staff_pay.
"""
from __future__ import annotations

import datetime as dt
import random
import sqlite3
from pathlib import Path

import yaml

SEED = 20261227
FIRST, LAST = dt.date(2025, 1, 1), dt.date(2026, 6, 30)
SOURCE_ID = "shop_db"
PACK_ID = "shop_pack"
ROLE = "shop_reader"
TABLES = ("shops", "products", "orders", "order_lines", "returns", "staff_hours", "staff_pay", "stock")
GRANTED = tuple(t for t in TABLES if t != "staff_pay")
SHOPS = (("Riverside", "Elmford"), ("Hillside", "Elmford"), ("Market Square", "Brookby"), ("Old Harbour", "Saltmere"),
         ("Station Road", "Brookby"), ("Lakeview", None))
CATEGORIES = ("Kitchen", "Garden", "Office", "Toys")
PRODUCTS = tuple(f"{a} {b}" for a in ("Blue", "Green", "Red", "Plain") for b in ("Mug", "Tray", "Lamp", "Basket", "Notebook", "Kite"))
CLOSED = (3, dt.date(2025, 8, 4), dt.date(2025, 8, 10))  # one shop was shut for a week: no orders, no hours

SCHEMA = """
CREATE TABLE shops (shop_id INTEGER PRIMARY KEY, shop_name TEXT, town TEXT);
CREATE TABLE products (product_id INTEGER PRIMARY KEY, product_name TEXT, category TEXT);
CREATE TABLE orders (order_id INTEGER PRIMARY KEY, shop_id INTEGER REFERENCES shops(shop_id), order_date DATE);
CREATE TABLE order_lines (line_id INTEGER PRIMARY KEY, order_id INTEGER REFERENCES orders(order_id),
    product_id INTEGER REFERENCES products(product_id), sale_date DATE, quantity INTEGER, sales_amount INTEGER);
CREATE TABLE returns (return_id INTEGER PRIMARY KEY, line_id INTEGER REFERENCES order_lines(line_id), return_date DATE,
    returned_quantity INTEGER, return_reason TEXT);
CREATE TABLE staff_hours (entry_id INTEGER PRIMARY KEY, shop_id INTEGER REFERENCES shops(shop_id), work_date DATE,
    hours_worked INTEGER);
CREATE TABLE staff_pay (pay_id INTEGER PRIMARY KEY, shop_id INTEGER REFERENCES shops(shop_id), pay_date DATE, pay_amount INTEGER);
CREATE TABLE stock (product_id INTEGER REFERENCES products(product_id), stock_date DATE, stock_units INTEGER,
    PRIMARY KEY (product_id, stock_date));
"""


def make_database(path: Path) -> dict[str, int]:
    rnd = random.Random(SEED)
    days = [FIRST + dt.timedelta(days=n) for n in range((LAST - FIRST).days + 1)]
    price = [rnd.randint(3, 40) for _ in PRODUCTS]
    orders, lines, returns, hours, pay, stock = [], [], [], [], [], []
    for day in days:
        for shop in range(1, len(SHOPS) + 1):
            if shop == CLOSED[0] and CLOSED[1] <= day <= CLOSED[2]:
                continue
            for _ in range(rnd.randint(1, 4)):
                orders.append((len(orders) + 1, shop, day.isoformat()))
                for _ in range(rnd.randint(1, 3)):
                    product = rnd.randrange(len(PRODUCTS))
                    quantity = rnd.randint(1, 6)
                    lines.append((len(lines) + 1, len(orders), product + 1, day.isoformat(), quantity, quantity * price[product]))
                    back = day + dt.timedelta(days=rnd.randint(1, 20))
                    if rnd.random() < 0.04 and back <= LAST:
                        reason = None if rnd.random() < 0.1 else rnd.choice(("damaged", "wrong colour", "not needed"))
                        returns.append((len(returns) + 1, len(lines), back.isoformat(), rnd.randint(1, quantity), reason))
            for _ in range(2):
                worked = None if rnd.random() < 0.02 else rnd.randint(4, 9)  # somebody forgot to write it down
                hours.append((len(hours) + 1, shop, day.isoformat(), worked))
        if day.day == 1:
            pay += [(len(pay) + n, n, day.isoformat(), rnd.randint(6000, 11000)) for n in range(1, len(SHOPS) + 1)]
    level = [rnd.randint(80, 260) for _ in PRODUCTS]
    for day in days:
        for product in range(len(PRODUCTS)):
            level[product] = min(400, max(5, level[product] + rnd.randint(-12, 12)))
            stock.append((product + 1, day.isoformat(), level[product]))
    rows = {
        "shops": [(n + 1, name, town) for n, (name, town) in enumerate(SHOPS)],
        "products": [(n + 1, name, None if n in (7, 19) else CATEGORIES[n % 4]) for n, name in enumerate(PRODUCTS)],
        "orders": orders, "order_lines": lines, "returns": returns, "staff_hours": hours, "staff_pay": pay, "stock": stock,
    }
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    for table, values in rows.items():
        conn.executemany(f"INSERT INTO {table} VALUES ({','.join('?' * len(values[0]))})", values)  # noqa: S608 - fixed names
    conn.commit()
    conn.close()
    return {table: len(values) for table, values in rows.items()}


def make_pack(folder: Path) -> None:
    """What an admin writes for this data: the measures and the words people use for them. No answers in it."""
    folder.mkdir(parents=True, exist_ok=True)
    manifest = {"id": PACK_ID, "name": "Shop pack (invented)", "version": "1.0.0", "core_contract": ">=1.0 <2.0",
                "languages": {"ui": ["en"], "data": ["en"]}, "files": {"definitions": "definitions.yaml"}, "plugins": [],
                "golden_tests": {}}
    fields = {name: {"type": "amount", "unit": "count", "additivity": "additive"}
              for name in ("quantity", "returned_quantity", "hours_worked")}
    fields.update({name: {"type": "amount", "unit": "currency", "additivity": "additive"} for name in ("sales_amount", "pay_amount")})
    fields["stock_units"] = {"type": "amount", "unit": "count", "additivity": "semi_additive:last"}
    kpis = (("TOTAL_SALES", "total sales", "currency", "SUM(sales_amount)", ("sales amount", "total sales amount")),
            ("UNITS_SOLD", "total units sold", "count", "SUM(quantity)", ("units sold",)),
            ("AVG_PRICE", "average price per unit", "currency", "SUM(sales_amount) / SUM(quantity)", ("average selling price",)),
            ("RETURN_RATE", "return rate", "percent", "SUM(returned_quantity) / SUM(quantity)", ("share of units returned",)),
            ("RETURNED_UNITS", "total returned units", "count", "SUM(returned_quantity)", ("units returned",)),
            ("HOURS_WORKED", "total hours worked", "count", "SUM(hours_worked)", ("hours worked",)),
            ("STOCK_ON_HAND", "stock on hand", "count", "SUM(stock_units)", ("stock", "units in stock")),
            ("STAFF_PAY", "total staff pay", "currency", "SUM(pay_amount)", ("staff pay",)))
    glossary = [{"term": name, "kpi": ident, "synonyms_en": list(words)} for ident, name, _unit, _formula, words in kpis]
    glossary += [{"term": "shop", "kind": "dimension", "dimension": "shop_name", "synonyms_en": ["shops"]},
                 {"term": "category", "kind": "dimension", "dimension": "category"}]
    definitions = {"pack": {"id": PACK_ID, "name": "Shop pack (invented)", "version": "1.0"}, "standard_fields": fields,
                   "time_grains": {}, "entities": {}, "relationships": [], "validation_rules": [],
                   "kpis": [{"id": i, "name": n, "unit": u, "formula": f} for i, n, u, f, _words in kpis],
                   "answerable_metrics": [k[0] for k in kpis], "glossary": glossary,
                   "calendar": {"week_starts_on": "Monday"}, "answer_rules": {}}
    (folder / "manifest.yaml").write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")
    (folder / "definitions.yaml").write_text(yaml.safe_dump(definitions, sort_keys=False), encoding="utf-8")
