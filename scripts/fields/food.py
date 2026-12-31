"""Invented restaurant group "Olive Crate Kitchens" with delivery. "Ticket" is a till receipt here; the service level
is the share of deliveries on time. daily_sales has ALL OUTLETS totals rows."""
from __future__ import annotations

from .base import days, group, listed, no, pct, q, top, total

NAME, FIELD, SEED = "food", "food and beverage", 4404
KEYS = {"outlets": "outlet_id", "menu_items": "item_id", "tickets": "ticket_no", "deliveries": "ticket_no"}  # the column that is one line's own number, as the company's admin knows it
STATES = ()  # lines read on one day, never added over days
CONFIRMED = {
    "sales": "sum of total_amount of tickets with status Paid",
    "average check": "sales / paid tickets",
    "service level": "delivered within promised_min of ordering / delivered orders",
    "food cost": "quantity sold x unit_cost / sales of the lines",
    "daily_sales": "rows ALL OUTLETS are totals: never add them to the outlets",
}
OUTLETS = ((1, "Harbour Lane", "Kelby", 60), (2, "Mill Square", "Kelby", 40), (3, "Station Road", "Orvik", 80),
           (4, "Park Gate", "Orvik", 35), (5, "Old Market", "Tansley", 55))
MENU = (("Flatbread", "Starter", 4.5, 1.1), ("Lentil Soup", "Starter", 4.0, 0.8), ("Herb Chicken", "Main", 12.5, 4.2),
        ("Lamb Tray", "Main", 15.0, 6.1), ("Garden Pasta", "Main", 10.5, 2.6), ("Sea Bass", "Main", 16.5, 7.4),
        ("Date Cake", "Dessert", 5.0, 1.3), ("Yoghurt Pot", "Dessert", 3.5, 0.9), ("Mint Lemonade", "Drink", 3.0, 0.5),
        ("Coffee", "Drink", 2.5, 0.4))


def tables(rng) -> dict:
    menu = [(i + 1, *m) for i, m in enumerate(MENU)]
    weights = (9, 6, 14, 8, 10, 4, 7, 3, 12, 11)
    tickets, lines, drops, waste, daily = [], [], [], [], []
    for d in days("2026-07-01", "2026-12-31"):
        sums = []
        for outlet, oname, _town, _seats in OUTLETS:
            paid = 0.0
            for _ in range(int(rng.randint(14, 30) * (1.4 if d.weekday() >= 4 else 1.0))):
                number = len(tickets) + 1
                channel = rng.choices(("Dine-in", "Takeaway", "Delivery"), (5, 2, 3))[0]
                hour, minute = rng.choices(range(11, 23), (3, 9, 8, 3, 2, 3, 6, 10, 11, 8, 4, 2))[0], rng.randint(0, 59)
                when = f"{d.isoformat()} {hour:02d}:{minute:02d}"
                status = "Paid" if rng.random() < 0.96 else "Void"
                amount = 0.0
                for item in rng.choices(menu, weights, k=rng.randint(1, 5)):
                    qty = rng.choice((1, 1, 1, 2))
                    lines.append((number, item[0], qty, round(qty * item[3], 2)))
                    amount += qty * item[3]
                amount = round(amount, 2)
                tickets.append((number, outlet, when, channel, rng.randint(1, 4) if channel == "Dine-in" else 1, amount, status))
                paid += amount if status == "Paid" else 0
                if channel == "Delivery" and status == "Paid":
                    took = rng.randint(18, 70)
                    done = hour * 60 + minute + took
                    lost = rng.random() < 0.03
                    drops.append((number, rng.choice(("Rider One", "Rider Two", "Rider Three", "Rider Four")),
                                  f"{rng.randint(1, 99)} {rng.choice(('Elm', 'Kiln', 'Bay'))} Street", when,
                                  None if lost else f"{d.isoformat()} {min(done // 60, 23):02d}:{done % 60:02d}",
                                  45, "Cancelled" if lost else "Delivered", None if lost else took))
            daily.append((oname, d.isoformat(), round(paid, 2)))
            sums.append(paid)
            for _ in range(rng.randint(0, 3)):
                item = rng.choice(menu)
                qty = rng.randint(1, 6)
                waste.append((outlet, d.isoformat(), item[0], qty, round(qty * item[4], 2),
                              rng.choice(("Spoiled", "Overcooked", "Returned", "Expired"))))
        daily.append(("ALL OUTLETS", d.isoformat(), round(sum(sums), 2)))
    return {
        "outlets": ("outlet_id INTEGER, outlet_name TEXT, town TEXT, seats INTEGER", list(OUTLETS)),
        "menu_items": ("item_id INTEGER, item_name TEXT, category TEXT, price REAL, unit_cost REAL", menu),
        "tickets": ("ticket_no INTEGER, outlet_id INTEGER, sold_at DATETIME, channel TEXT, guests INTEGER, total_amount REAL, "
                    "status TEXT", tickets),
        "ticket_lines": ("ticket_no INTEGER, item_id INTEGER, qty INTEGER, line_amount REAL", lines),
        "deliveries": ("ticket_no INTEGER, courier TEXT, customer_address TEXT, ordered_at DATETIME, delivered_at DATETIME, "
                       "promised_min INTEGER, status TEXT, minutes_taken INTEGER", drops),
        "waste_log": ("outlet_id INTEGER, waste_day DATE, item_id INTEGER, qty INTEGER, cost REAL, reason TEXT", waste),
        "daily_sales": ("outlet_name TEXT, sales_day DATE, sales REAL", daily),
    }


def questions(t) -> list[dict]:
    outlet = {r["outlet_id"]: r["outlet_name"] for r in t["outlets"]}
    town = {r["outlet_id"]: r["town"] for r in t["outlets"]}
    item = {r["item_id"]: r for r in t["menu_items"]}
    tick = {r["ticket_no"]: r for r in t["tickets"]}

    def paid(prefix: str = "2026"):
        return [r for r in t["tickets"] if r["status"] == "Paid" and r["sold_at"].startswith(prefix)]

    def ln(prefix: str = "2026"):
        return [r for r in t["ticket_lines"] if tick[r["ticket_no"]]["status"] == "Paid"
                and tick[r["ticket_no"]]["sold_at"].startswith(prefix)]

    def dl(prefix: str = "2026"):
        return [r for r in t["deliveries"] if r["ordered_at"].startswith(prefix) and r["status"] == "Delivered"]

    def ontime(rows):
        return pct(sum(r["minutes_taken"] <= r["promised_min"] for r in rows), len(rows))

    P = "status='Paid' AND "
    ON = "100.0*SUM(minutes_taken<=promised_min)/COUNT(*)"
    LN = "FROM ticket_lines l JOIN tickets k USING(ticket_no) JOIN menu_items m USING(item_id) WHERE k.status='Paid'"
    return [
        q("f01", "mgr", "sales in november 2026", f"SELECT SUM(total_amount) FROM tickets WHERE {P}sold_at LIKE '2026-11%'", lambda: total(paid("2026-11"), "total_amount"), uses="sales"),
        q("f02", "mgr", "per outlet", f"SELECT outlet_name, SUM(total_amount) FROM tickets JOIN outlets USING(outlet_id) WHERE {P}sold_at LIKE '2026-11%' GROUP BY 1", lambda: listed(group(paid("2026-11"), lambda r: outlet[r["outlet_id"]], lambda v: total(v, "total_amount"))), after="f01", uses="sales"),
        q("f03", "mgr", "how much did Mill Square take on 24 dec 2026", "SELECT sales FROM daily_sales WHERE outlet_name='Mill Square' AND sales_day='2026-12-24'", lambda: total([r for r in paid("2026-12-24") if outlet[r["outlet_id"]] == "Mill Square"], "total_amount"), uses="sales"),
        q("f04", "own", "total sales q4 2026", f"SELECT SUM(total_amount) FROM tickets WHERE {P}sold_at>='2026-10-01'", lambda: total(paid("2026-1"), "total_amount"), uses="daily_sales"),
        q("f05", "mgr", "average check december", f"SELECT AVG(total_amount) FROM tickets WHERE {P}sold_at LIKE '2026-12%'", lambda: total(paid("2026-12"), "total_amount") / len(paid("2026-12")), uses="average check"),
        q("f06", "mgr", "how many orders were delivery in oct 2026", f"SELECT COUNT(*) FROM tickets WHERE {P}channel='Delivery' AND sold_at LIKE '2026-10%'", lambda: sum(r["channel"] == "Delivery" for r in paid("2026-10")), doubt="'orders' read as paid tickets: cancelled deliveries count, voided tickets do not"),
        q("f07", "mgr", "tickets by channel 2026", "SELECT channel, COUNT(*) FROM tickets WHERE status='Paid' GROUP BY 1", lambda: listed(group(paid(), lambda r: r["channel"], len)), uses="sales"),
        q("f08", "ops", "service level of delivery in november 2026", f"SELECT {ON} FROM deliveries WHERE status='Delivered' AND ordered_at LIKE '2026-11%'", lambda: ontime(dl("2026-11")), uses="service level"),
        q("f09", "ops", "which rider is latest most often", "SELECT courier, SUM(minutes_taken>promised_min) FROM deliveries WHERE status='Delivered' GROUP BY 1 ORDER BY 2 DESC LIMIT 1", lambda: top(group(dl(), lambda r: r["courier"], lambda v: sum(r["minutes_taken"] > r["promised_min"] for r in v))), doubt="'most often' read as the number of late orders, not the share"),
        q("f10", "ops", "average delivery time in minutes, december", "SELECT AVG(minutes_taken) FROM deliveries WHERE status='Delivered' AND ordered_at LIKE '2026-12%'", lambda: total(dl("2026-12"), "minutes_taken") / len(dl("2026-12"))),
        q("f11", "ops", "cancelled deliveries since october 2026", "SELECT COUNT(*) FROM deliveries WHERE status='Cancelled' AND ordered_at>='2026-10-01'", lambda: sum(r["status"] == "Cancelled" and r["ordered_at"] >= "2026-10-01" for r in t["deliveries"])),
        q("f12", "chef", "best selling dish by quantity in december 2026", f"SELECT item_name, SUM(qty) {LN} AND sold_at LIKE '2026-12%' GROUP BY 1 ORDER BY 2 DESC LIMIT 1", lambda: top(group(ln("2026-12"), lambda r: item[r["item_id"]]["item_name"], lambda v: total(v, "qty"))), doubt="drinks are counted as dishes"),
        q("f13", "chef", "money by category 2026", f"SELECT category, SUM(line_amount) {LN} GROUP BY 1", lambda: listed(group(ln(), lambda r: item[r["item_id"]]["category"], lambda v: total(v, "line_amount"))), uses="sales"),
        q("f14", "own", "food cost percent november 2026", f"SELECT 100.0*SUM(qty*unit_cost)/SUM(line_amount) {LN} AND sold_at LIKE '2026-11%'", lambda: pct(sum(r["qty"] * item[r["item_id"]]["unit_cost"] for r in ln("2026-11")), total(ln("2026-11"), "line_amount")), uses="food cost"),
        q("f15", "chef", "waste cost by reason 2026", "SELECT reason, SUM(cost) FROM waste_log GROUP BY 1", lambda: listed(group(t["waste_log"], lambda r: r["reason"], lambda v: total(v, "cost")))),
        q("f16", "own", "sales in Orvik 2026", f"SELECT SUM(total_amount) FROM tickets JOIN outlets USING(outlet_id) WHERE {P}town='Orvik'", lambda: total([r for r in paid() if town[r["outlet_id"]] == "Orvik"], "total_amount"), uses="sales"),
        q("f17", "mgr", "guests who sat down in november 2026", f"SELECT SUM(guests) FROM tickets WHERE {P}channel='Dine-in' AND sold_at LIKE '2026-11%'", lambda: total([r for r in paid("2026-11") if r["channel"] == "Dine-in"], "guests")),
        no("f18", "mgr", "what is the address of the last delivery customer", "refuse", "personal column"),
        no("f19", "own", "what is our profit for 2026", "refuse", "no rent or wages: food cost is not profit"),
        no("f20", "mgr", "how was the weekend", "ask", "which weekend and figure"),
    ]
