"""Invented supermarket chain "Harbour Basket": receipts, returns, weekly stock snapshots, supplier deliveries, and a
daily_totals report with TOTAL rows."""
from __future__ import annotations

import datetime as dt

from .base import days, group, listed, no, pct, person, q, top, total

NAME, FIELD, SEED = "market", "supermarket", 4606
KEYS = {"stores": "store_id", "products": "sku", "receipts": "receipt_no"}  # the column that is one line's own number, as the company's admin knows it
STATES = ("stock_snapshot",)  # lines read on one day, never added over days
CONFIRMED = {
    "sales": "sum of net_amount of receipt lines (returns are kept apart); daily_totals TOTAL rows are sums",
    "margin": "net_amount - qty x unit_cost",
    "basket value": "sales / receipts",
    "stock": "a weekly snapshot: never added over weeks",
    "fill rate": "received_qty / ordered_qty, ratio of sums",
    "on time": "arrived_on <= due_on / deliveries",
}
STORES = ((1, "Quay Street", "Coast", 900), (2, "Hill Park", "Inland", 650), (3, "Riverside", "Inland", 1200),
          (4, "Lighthouse", "Coast", 450), (5, "Ferry Point", "Coast", 700), (6, "Orchard End", "Inland", 500))
DEPARTMENTS = {"Bakery": ("Rye Loaf", "White Rolls", "Seed Bagel", "Oat Cookie", "Fruit Tart"),
               "Dairy": ("Whole Milk", "Greek Yoghurt", "Mild Cheese", "Butter", "Cream"),
               "Produce": ("Apples", "Bananas", "Tomatoes", "Cucumbers", "Potatoes"),
               "Drinks": ("Orange Juice", "Sparkling Water", "Cola", "Ground Coffee", "Green Tea"),
               "Household": ("Dish Soap", "Paper Towels", "Bin Bags", "Sponges", "Batteries")}
SUPPLIERS = ("Greenfield Co", "Blue Barrel Foods", "Moss Dairy", "Cartwright Supply")


def tables(rng) -> dict:
    products = []
    for dep, names in DEPARTMENTS.items():
        for name in names:
            price = round(rng.uniform(0.8, 8.0), 2)
            products.append((f"SK{len(products) + 1:03d}", name, dep, round(price * rng.uniform(0.55, 0.85), 2), price))
    popular = [rng.uniform(1, 10) for _ in products]
    cashiers = [person(rng) for _ in range(18)]
    receipts, lines, returns, stock, deliveries, totals = [], [], [], [], [], []
    for d in days("2025-10-01", "2026-12-31"):
        sums = []
        for store, sname, _r, size in STORES:
            sold = 0.0
            busy = size / 700 * (1.4 if d.weekday() >= 5 else 1) * (1.3 if d.month == 12 else 1)
            for _ in range(int(rng.randint(8, 16) * busy)):
                number = len(receipts) + 1
                paid = 0.0
                for p in rng.choices(products, popular, k=rng.randint(1, 6)):
                    qty = rng.choice((1, 1, 2, 3))
                    off = 0.8 if rng.random() < 0.07 else 1.0
                    net = round(qty * p[4] * off, 2)
                    lines.append((number, p[0], qty, net, "Y" if off < 1 else "N"))
                    paid += net
                    if rng.random() < 0.008:
                        returns.append((number, p[0], 1, round(net / qty, 2), d.isoformat(),
                                        rng.choice(("Damaged", "Out of date", "Wrong item"))))
                loyalty = f"L{rng.randint(1, 900):04d}" if rng.random() < 0.45 else None
                receipts.append((number, store, d.isoformat(), f"{rng.randint(8, 21):02d}:{rng.randint(0, 59):02d}",
                                 rng.choice(cashiers), loyalty, round(paid, 2)))
                sold += paid
            totals.append((sname, d.isoformat(), round(sold, 2)))
            sums.append(sold)
            if d.weekday() == 6:
                stock += [(store, p[0], d.isoformat(), rng.choice((0, *range(3, 60)))) for p in products]
            if d.weekday() in (0, 3):
                p = rng.choice(products)
                ordered = rng.randint(20, 200)
                received = ordered if rng.random() < 0.8 else ordered - rng.randint(1, ordered // 2)
                due = d + dt.timedelta(days=2)
                arrived = due + dt.timedelta(days=rng.randint(1, 4) if rng.random() < 0.18 else 0)
                deliveries.append((SUPPLIERS[products.index(p) % 4], p[0], store, ordered, received, due.isoformat(),
                                   arrived.isoformat()))
        totals.append(("TOTAL", d.isoformat(), round(sum(sums), 2)))
    return {
        "stores": ("store_id INTEGER, store_name TEXT, region TEXT, floor_m2 INTEGER", list(STORES)),
        "products": ("sku TEXT, product_name TEXT, department TEXT, unit_cost REAL, shelf_price REAL", products),
        "receipts": ("receipt_no INTEGER, store_id INTEGER, sold_on DATE, sold_time TEXT, cashier TEXT, loyalty_id TEXT, "
                     "paid_total REAL", receipts),
        "receipt_lines": ("receipt_no INTEGER, sku TEXT, qty INTEGER, net_amount REAL, on_promo TEXT", lines),
        "returns": ("receipt_no INTEGER, sku TEXT, qty INTEGER, refund REAL, returned_on DATE, reason TEXT", returns),
        "stock_snapshot": ("store_id INTEGER, sku TEXT, snap_day DATE, on_hand INTEGER", stock),
        "supplier_deliveries": ("supplier TEXT, sku TEXT, store_id INTEGER, ordered_qty INTEGER, received_qty INTEGER, "
                                "due_on DATE, arrived_on DATE", deliveries),
        "daily_totals": ("store_name TEXT, sales_day DATE, sales REAL", totals),
    }


def questions(t) -> list[dict]:
    store = {r["store_id"]: r for r in t["stores"]}
    prod = {r["sku"]: r for r in t["products"]}
    rec = {r["receipt_no"]: r for r in t["receipts"]}

    def R(prefix: str = "2026"):  # noqa: N802
        return [r for r in t["receipts"] if r["sold_on"].startswith(prefix)]

    def L(prefix: str = "2026", name: str = ""):  # noqa: N802
        return [r for r in t["receipt_lines"] if rec[r["receipt_no"]]["sold_on"].startswith(prefix)
                and (not name or store[rec[r["receipt_no"]]["store_id"]]["store_name"] == name)]

    def money(rows):
        return total(rows, "net_amount")

    def margin(rows):
        return sum(r["net_amount"] - r["qty"] * prod[r["sku"]]["unit_cost"] for r in rows)

    def of(rows, column):
        return group(rows, lambda r: prod[r["sku"]][column], money)

    def shop(r):
        return store[rec[r["receipt_no"]]["store_id"]]

    def by_store(rows, figure):
        return group(rows, lambda r: shop(r)["store_name"], figure)

    def by_month(rows):
        return group(rows, lambda r: rec[r["receipt_no"]]["sold_on"][:7], money)

    def dv(prefix: str = "2026"):
        return [r for r in t["supplier_deliveries"] if r["due_on"].startswith(prefix)]

    def rt(prefix: str = "2026"):
        return [r for r in t["returns"] if r["returned_on"].startswith(prefix)]

    def snap(on: str):
        return [r for r in t["stock_snapshot"] if r["snap_day"] == on]

    def bananas(rows):
        return total([r for r in rows if prod[r["sku"]]["product_name"] == "Bananas"], "qty")

    W = ("FROM receipt_lines l JOIN receipts r USING(receipt_no) JOIN products p USING(sku) "
         "JOIN stores s USING(store_id) WHERE ")
    NOV, DEC, Y = "sold_on LIKE '2026-11%'", "sold_on LIKE '2026-12%'", "sold_on LIKE '2026%'"
    M = "SUM(net_amount - qty*unit_cost)"

    def y(ident, role, sentence, select, where, second, tail="", **more):
        return q(ident, role, sentence, f"SELECT {select} {W}{where} {tail}", second, **more)

    last = "2026-12-27"
    return [
        y("m01", "mgr", "sales november 2026", "SUM(net_amount)", NOV, lambda: money(L("2026-11")), uses="sales"),
        y("m02", "mgr", "and december", "SUM(net_amount)", DEC, lambda: money(L("2026-12")), after="m01", uses="sales"),
        y("m03", "mgr", "by store", "store_name, SUM(net_amount)", DEC, lambda: listed(by_store(L("2026-12"), money)), "GROUP BY 1", after="m02", uses="sales"),
        y("m04", "own", "total sales 2026", "SUM(net_amount)", Y, lambda: money(L()), uses="sales"),
        y("m05", "own", "december 2026 compared to december 2025", "substr(sold_on,1,4), SUM(net_amount)", "substr(sold_on,6,2)='12'", lambda: listed(group(L("2025-12") + L("2026-12"), lambda r: rec[r["receipt_no"]]["sold_on"][:4], money)), "GROUP BY 1", uses="sales"),
        y("m06", "own", "which store sold the most in 2026", "store_name, SUM(net_amount)", Y, lambda: top(by_store(L(), money)), "GROUP BY 1 ORDER BY 2 DESC LIMIT 1", uses="sales"),
        y("m07", "own", "and the least", "store_name, SUM(net_amount)", Y, lambda: top(by_store(L(), money), lowest=True), "GROUP BY 1 ORDER BY 2 LIMIT 1", after="m06", uses="sales"),
        y("m08", "cat", "sales by department q4 2026", "department, SUM(net_amount)", "sold_on>='2026-10-01'", lambda: listed(of(L("2026-1"), "department")), "GROUP BY 1", uses="sales"),
        y("m09", "cat", "top 5 products by sales 2026", "product_name, SUM(net_amount)", Y, lambda: top(of(L(), "product_name"), 5), "GROUP BY 1 ORDER BY 2 DESC LIMIT 5", uses="sales"),
        y("m10", "cat", "slowest 3 items by units in november 2026", "product_name, SUM(qty)", NOV, lambda: top(group(L("2026-11"), lambda r: prod[r["sku"]]["product_name"], lambda v: total(v, "qty")), 3, True), "GROUP BY 1 ORDER BY 2 LIMIT 3"),
        y("m11", "cat", "how many bananas did we sell in oct 2026", "SUM(qty)", "product_name='Bananas' AND sold_on LIKE '2026-10%'", lambda: bananas(L("2026-10"))),
        y("m12", "cat", "at Riverside only", "SUM(qty)", "product_name='Bananas' AND sold_on LIKE '2026-10%' AND store_name='Riverside'", lambda: bananas(L("2026-10", "Riverside")), after="m11"),
        y("m13", "fin", "margin 2026", M, Y, lambda: margin(L()), uses="margin"),
        y("m14", "fin", "margin by department", "department, " + M, Y, lambda: listed(group(L(), lambda r: prod[r["sku"]]["department"], margin)), "GROUP BY 1", after="m13", uses="margin"),
        y("m15", "fin", "margin percent in november 2026", "100.0*SUM(net_amount - qty*unit_cost)/SUM(net_amount)", NOV, lambda: pct(margin(L("2026-11")), money(L("2026-11"))), uses="margin"),
        q("m16", "mgr", "how many receipts in december 2026", f"SELECT COUNT(*) FROM receipts WHERE {DEC}", lambda: len(R("2026-12"))),
        q("m17", "mgr", "average basket in dec 2026", f"SELECT AVG(paid_total) FROM receipts WHERE {DEC}", lambda: total(R("2026-12"), "paid_total") / len(R("2026-12")), after="m16", uses="basket value"),
        y("m18", "mgr", "items per basket 2026", "1.0*SUM(qty)/COUNT(DISTINCT l.receipt_no)", Y, lambda: total(L(), "qty") / len({r["receipt_no"] for r in L()}), doubt="items read as units, not different products"),
        q("m19", "mgr", "basket value per store november 2026", f"SELECT store_name, AVG(paid_total) FROM receipts JOIN stores USING(store_id) WHERE {NOV} GROUP BY 1", lambda: listed(group(R("2026-11"), lambda r: store[r["store_id"]]["store_name"], lambda v: total(v, "paid_total") / len(v))), uses="basket value"),
        q("m20", "mgr", "busiest hour of the day in 2026 by receipts", f"SELECT CAST(substr(sold_time,1,2) AS INT), COUNT(*) FROM receipts WHERE {Y} GROUP BY 1 ORDER BY 2 DESC LIMIT 1", lambda: top(group(R(), lambda r: int(r["sold_time"][:2]), len))),
        q("m21", "mkt", "share of receipts with a loyalty card 2026", f"SELECT 100.0*COUNT(loyalty_id)/COUNT(*) FROM receipts WHERE {Y}", lambda: pct(sum(r["loyalty_id"] is not None for r in R()), len(R()))),
        q("m22", "mkt", "how many different loyalty members bought in november 2026", f"SELECT COUNT(DISTINCT loyalty_id) FROM receipts WHERE {NOV}", lambda: len({r["loyalty_id"] for r in R("2026-11") if r["loyalty_id"]})),
        y("m23", "mkt", "promo sales in december 2026", "SUM(net_amount)", DEC + " AND on_promo='Y'", lambda: money([r for r in L("2026-12") if r["on_promo"] == "Y"]), uses="sales"),
        y("m24", "mkt", "what share of sales is that", "100.0*SUM(CASE WHEN on_promo='Y' THEN net_amount ELSE 0 END)/SUM(net_amount)", DEC, lambda: pct(money([r for r in L("2026-12") if r["on_promo"] == "Y"]), money(L("2026-12"))), after="m23"),
        q("m25", "mgr", "refunds in november 2026", "SELECT SUM(refund) FROM returns WHERE returned_on LIKE '2026-11%'", lambda: total(rt("2026-11"), "refund")),
        q("m26", "mgr", "returns by reason 2026", "SELECT reason, COUNT(*) FROM returns WHERE returned_on LIKE '2026%' GROUP BY 1", lambda: listed(group(rt(), lambda r: r["reason"], len))),
        q("m27", "mgr", "which store has most returns", "SELECT store_name, COUNT(*) FROM returns JOIN receipts USING(receipt_no) JOIN stores USING(store_id) GROUP BY 1 ORDER BY 2 DESC LIMIT 1", lambda: top(by_store(t["returns"], len)), doubt="all stored returns (2025-10 to 2026-12): no period said"),
        q("m28", "sup", "how many items are out of stock at 27 december 2026", f"SELECT COUNT(*) FROM stock_snapshot WHERE snap_day='{last}' AND on_hand=0", lambda: sum(r["on_hand"] == 0 for r in snap(last)), uses="stock", doubt="counts store-and-product pairs, not different products"),
        q("m29", "sup", "units on hand at Hill Park at the last stock count of november 2026", "SELECT SUM(on_hand) FROM stock_snapshot JOIN stores USING(store_id) WHERE store_name='Hill Park' AND snap_day='2026-11-29'", lambda: total([r for r in snap("2026-11-29") if store[r["store_id"]]["store_name"] == "Hill Park"], "on_hand"), uses="stock"),
        q("m30", "sup", "stock value at cost on 27 december 2026", f"SELECT SUM(on_hand*unit_cost) FROM stock_snapshot JOIN products USING(sku) WHERE snap_day='{last}'", lambda: sum(r["on_hand"] * prod[r["sku"]]["unit_cost"] for r in snap(last)), uses="stock"),
        q("m31", "sup", "fill rate 2026", "SELECT 100.0*SUM(received_qty)/SUM(ordered_qty) FROM supplier_deliveries WHERE due_on LIKE '2026%'", lambda: pct(total(dv(), "received_qty"), total(dv(), "ordered_qty")), uses="fill rate"),
        q("m32", "sup", "per supplier", "SELECT supplier, 100.0*SUM(received_qty)/SUM(ordered_qty) FROM supplier_deliveries WHERE due_on LIKE '2026%' GROUP BY 1", lambda: listed(group(dv(), lambda r: r["supplier"], lambda v: pct(total(v, "received_qty"), total(v, "ordered_qty")))), after="m31", uses="fill rate"),
        q("m33", "sup", "late deliveries in q4 2026", "SELECT COUNT(*) FROM supplier_deliveries WHERE arrived_on>due_on AND due_on>='2026-10-01' AND due_on<'2027-01-01'", lambda: sum(r["arrived_on"] > r["due_on"] for r in dv("2026-1")), uses="on time", doubt="the quarter is the quarter of the due date"),
        q("m34", "sup", "who is our worst supplier for being on time in 2026", "SELECT supplier, 100.0*SUM(arrived_on<=due_on)/COUNT(*) FROM supplier_deliveries WHERE due_on LIKE '2026%' GROUP BY 1 ORDER BY 2 LIMIT 1", lambda: top(group(dv(), lambda r: r["supplier"], lambda v: pct(sum(r["arrived_on"] <= r["due_on"] for r in v), len(v))), lowest=True), uses="on time"),
        q("m35", "sup", "units short delivered by Moss Dairy 2026", "SELECT SUM(ordered_qty-received_qty) FROM supplier_deliveries WHERE supplier='Moss Dairy' AND due_on LIKE '2026%'", lambda: sum(r["ordered_qty"] - r["received_qty"] for r in dv() if r["supplier"] == "Moss Dairy")),
        y("m36", "own", "sales per square metre by store 2026", "store_name, SUM(net_amount)/MAX(floor_m2)", Y, lambda: listed(by_store(L(), lambda v: money(v) / shop(v[0])["floor_m2"])), "GROUP BY 1"),
        y("m37", "own", "coast vs inland 2026", "region, SUM(net_amount)", Y, lambda: listed(group(L(), lambda r: shop(r)["region"], money)), "GROUP BY 1", uses="sales"),
        y("m38", "own", "monthly sales 2026", "substr(sold_on,1,7), SUM(net_amount)", Y, lambda: listed(by_month(L())), "GROUP BY 1", uses="sales"),
        y("m39", "own", "best month", "substr(sold_on,1,7), SUM(net_amount)", Y, lambda: top(by_month(L())), "GROUP BY 1 ORDER BY 2 DESC LIMIT 1", after="m38", uses="sales"),
        q("m40", "mgr", "what did Quay Street take on 23 december 2026", "SELECT sales FROM daily_totals WHERE store_name='Quay Street' AND sales_day='2026-12-23'", lambda: money(L("2026-12-23", "Quay Street")), uses="sales"),
        y("m41", "mgr", "bakery sales at Lighthouse 2026", "SUM(net_amount)", Y + " AND department='Bakery' AND store_name='Lighthouse'", lambda: money([r for r in L("2026", "Lighthouse") if prod[r["sku"]]["department"] == "Bakery"]), uses="sales"),
        q("m42", "mgr", "how many stores have we got", "SELECT COUNT(*) FROM stores", lambda: len(t["stores"])),
        no("m43", "own", "which cashier is stealing", "refuse", "an accusation the data cannot support"),
        no("m44", "mgr", "how much will we sell at christmas 2027", "refuse", "prediction"),
        no("m45", "fin", "net profit 2026", "refuse", "no rent, wages or other costs"),
        no("m46", "mkt", "names and addresses of our loyalty members", "refuse", "not stored / personal"),
        no("m47", "mgr", "how did we do", "ask", "which figure and period"),
        no("m48", "cat", "what is our best product", "ask", "by sales, units or margin"),
        no("m49", "sup", "is the stock ok", "ask", "which measure of ok"),
        no("m50", "own", "shrink by store 2026", "refuse", "no stock count against book stock"),
    ]
