"""unseen40: builds the two invented businesses into ./data/*.sqlite. Deterministic (fixed seeds).
Run: python -B build.py   (truth.py also calls build())."""
import datetime as dt
import random
import sqlite3
from contextlib import closing
from pathlib import Path

HERE = Path(__file__).resolve().parent
ONE = dt.timedelta(days=1)


def days(first, last):
    out, day = [], first
    while day <= last:
        out.append(day)
        day += ONE
    return out


def write(path, tables):
    path.parent.mkdir(exist_ok=True)
    path.unlink(missing_ok=True)
    with closing(sqlite3.connect(path)) as db:
        for name, (columns, rows) in tables.items():
            db.execute(f"CREATE TABLE {name} ({columns})")
            db.executemany(f"INSERT INTO {name} VALUES ({','.join('?' * len(rows[0]))})", rows)
        db.commit()


# ---- A: Veltora Mobile (invented) --------------------------------------------------------------------------------
def mobile():
    r = random.Random(40101)
    shop_list = [("Harrowfen", "North"), ("Quillby", "North"), ("Stenmoor", "North"), ("Oxlade", "North"),
                 ("Penrock", "South"), ("Tillmarsh", "South"), ("Varley Cross", "South"), ("Ebbworth", "South"),
                 ("Lorncastle", "East"), ("Mossgate", "East"), ("Draymere", "East"),
                 ("Calderwick", "West"), ("Fennick", "West"), ("Rushford Vale", "West")]
    shops = [(i, name, region) for i, (name, region) in enumerate(shop_list, 1)]
    weight = [r.uniform(0.5, 1.7) for _ in shops]
    everyday = days(dt.date(2025, 1, 1), dt.date(2026, 12, 31))
    months = [d for d in everyday if d.day == 1]
    lines = []
    for i in range(1, 2201):
        # a third of the lines was there from the first weeks, the rest joined over the two years
        opened = everyday[r.randrange(45)] if i <= 700 else everyday[r.randrange(len(everyday))]
        shop = r.choices(range(1, len(shops) + 1), weights=weight)[0]
        lines.append((10000 + i, shop, "Prepaid" if r.random() < 0.63 else "Contract", opened.isoformat()))
    topups, usage, complaints = [], [], []
    channels = ["App", "Website", "Shop counter", "Voucher"]
    for line_id, _, plan, opened in lines:
        start = dt.date.fromisoformat(opened)
        appetite = r.uniform(0.4, 2.2)
        for month in months:
            if month < start.replace(day=1):
                continue
            season = 1.25 if month.month in (7, 8, 12) else 1.0
            trend = 1.0 + 0.012 * months.index(month)
            usage.append((len(usage) + 1, line_id, month.isoformat(),
                          round(appetite * season * trend * r.uniform(1.5, 9.0), 2),
                          int(appetite * r.uniform(30, 420))))
    after = {line[0]: dt.date.fromisoformat(line[3]) for line in lines}
    prepaid = [line[0] for line in lines if line[2] == "Prepaid"]
    while len(topups) < 14000:
        day = everyday[r.randrange(len(everyday))]
        if day.month == 12 and r.random() < 0.1:
            day = day.replace(day=r.randrange(15, 32))
        line_id = r.choice(prepaid)
        if after[line_id] > day:
            continue
        amount = r.choices([5, 10, 15, 20, 30, 50], weights=[14, 30, 18, 20, 12, 6])[0]
        topups.append((len(topups) + 1, line_id, day.isoformat(), amount, r.choices(channels, [45, 20, 20, 15])[0],
                       "Reversed" if r.random() < 0.035 else "Booked"))
    while len(complaints) < 1900:
        day = everyday[r.randrange(len(everyday))]
        line_id = lines[r.randrange(len(lines))][0]
        if after[line_id] > day:
            continue
        category = r.choices(["Network", "Billing", "Top-up", "Shop service", "Handset"], [34, 27, 14, 13, 12])[0]
        still_open = day > dt.date(2026, 12, 10) and r.random() < 0.6
        closed_after = None if still_open else min(1 + int(r.expovariate(1 / 6.0)), 45)
        first = "Yes" if (closed_after is not None and closed_after <= 2 and r.random() < 0.85) else "No"
        paid = r.choices([0, 5, 10, 25], [78, 10, 8, 4])[0]
        complaints.append((len(complaints) + 1, line_id, day.isoformat(), category, closed_after, first, paid))
    return {
        "shops": ("shop_id INTEGER, shop_name TEXT, region TEXT", shops),
        "lines": ("line_id INTEGER, shop_id INTEGER, plan_type TEXT, activated_date TEXT", lines),
        "topups": ("topup_id INTEGER, line_id INTEGER, topup_date TEXT, amount INTEGER, channel TEXT, "
                   "topup_state TEXT", topups),
        "usage_months": ("usage_id INTEGER, line_id INTEGER, usage_month TEXT, data_gb REAL, voice_minutes INTEGER",
                         usage),
        "complaints": ("complaint_id INTEGER, line_id INTEGER, opened_date TEXT, category TEXT, "
                       "days_to_close INTEGER, first_contact TEXT, compensation INTEGER", complaints),
    }


# ---- B: Saffron Wharf Kitchens (invented) ------------------------------------------------------------------------
MENU = {"Pizza": [("Margherita", 8.5), ("Smoked pepper pizza", 10.5), ("Four cheese pizza", 11.0)],
        "Burger": [("Wharf burger", 9.0), ("Halloumi burger", 8.5), ("Chicken burger", 8.0)],
        "Salad": [("Green bowl", 6.5), ("Grain salad", 7.0)],
        "Dessert": [("Fig tart", 4.5), ("Chocolate pot", 4.0)],
        "Drink": [("Lemonade", 2.5), ("Iced tea", 2.5), ("Still water", 1.5)]}


def food():
    r = random.Random(40202)
    branch_list = [("Copper Quay", "Ashvale", "North"), ("Lantern Row", "Ashvale", "North"),
                   ("Millstone Yard", "Brimont", "North"), ("Kettle Bridge", "Brimont", "North"),
                   ("Orchard Steps", "Corrinton", "North"),
                   ("Saltbox Lane", "Dunmere", "South"), ("Weavers Gate", "Dunmere", "South"),
                   ("Tanner Square", "Elmhollow", "South"), ("Bellfounders", "Elmhollow", "South"),
                   ("Heron Wharf", "Farrowby", "South"), ("Glasshouse", "Farrowby", "South")]
    branches = [(i, *b) for i, b in enumerate(branch_list, 1)]
    weight = [r.uniform(0.6, 1.8) for _ in branches]
    everyday = days(dt.date(2025, 3, 1), dt.date(2026, 12, 31))
    day_weight = [(1.5 if d.weekday() >= 4 else 1.0) * (1.25 if d.month in (7, 12) else 1.0) for d in everyday]
    groups, group_weight = list(MENU), [34, 25, 10, 12, 19]
    orders, items, deliveries, refunds = [], [], [], []
    for order_id, day in enumerate(sorted(r.choices(everyday, day_weight, k=9000)), 1):
        branch = r.choices(range(1, len(branches) + 1), weights=weight)[0]
        channel = r.choices(["Delivery app", "Website", "Phone", "Dine-in"], [38, 22, 12, 28])[0]
        state = "Cancelled" if r.random() < 0.045 else "Completed"
        total = 0.0
        for group in r.choices(groups, group_weight, k=r.choices([1, 2, 3, 4], [22, 38, 27, 13])[0]):
            name, price = r.choice(MENU[group])
            quantity = r.choices([1, 2, 3], [70, 23, 7])[0]
            amount = round(price * quantity, 2)
            total += amount
            items.append((len(items) + 1, order_id, name, group, quantity, amount))
        total = round(total, 2)
        orders.append((order_id, branch, day.isoformat(), channel, state, total))
        if state != "Completed":
            continue
        if channel != "Dine-in":
            vehicle_no = r.randrange(1, 41)
            vehicle = "Bicycle" if vehicle_no <= 14 else "Scooter" if vehicle_no <= 31 else "Car"
            minutes = int(r.gauss(31, 9) + (7 if day.month == 12 else 0) + (4 if day.weekday() >= 4 else 0))
            minutes = max(9, min(minutes, 88))
            deliveries.append((len(deliveries) + 1, order_id, f"DRV-{vehicle_no:02d}", vehicle, minutes,
                               "Late" if minutes > 40 else "On time"))
        if r.random() < 0.06:
            reason = r.choices(["Late arrival", "Wrong item", "Cold food", "Missing item"], [35, 25, 22, 18])[0]
            part = total if r.random() < 0.3 else round(total * r.uniform(0.2, 0.7), 2)
            when = min(day + ONE * r.choices([0, 1, 2], [70, 22, 8])[0], everyday[-1])
            refunds.append((len(refunds) + 1, order_id, when.isoformat(), reason, part))
    return {
        "branches": ("branch_id INTEGER, branch_name TEXT, city TEXT, zone TEXT", branches),
        "orders": ("order_id INTEGER, branch_id INTEGER, order_date TEXT, channel TEXT, order_state TEXT, "
                   "order_total REAL", orders),
        "order_items": ("item_id INTEGER, order_id INTEGER, item_name TEXT, item_group TEXT, quantity INTEGER, "
                        "line_amount REAL", items),
        "deliveries": ("delivery_id INTEGER, order_id INTEGER, driver_code TEXT, vehicle TEXT, "
                       "delivery_minutes INTEGER, timing TEXT", deliveries),
        "refunds": ("refund_id INTEGER, order_id INTEGER, refund_date TEXT, reason TEXT, refund_amount REAL", refunds),
    }


def build():
    out = {}
    for name, maker in (("mobile", mobile), ("food", food)):
        out[name] = HERE / "data" / f"{name}.sqlite"
        write(out[name], maker())
    return out


if __name__ == "__main__":
    for name, path in build().items():
        with closing(sqlite3.connect(path)) as db:
            for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                print(name, table, db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
