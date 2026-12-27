"""Create a fully invented contact-centre practice database and companion files."""
from __future__ import annotations

import csv
import json
import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CFG = json.loads((ROOT / "settings.json").read_text(encoding="utf-8"))
SEED = CFG["random_seed"]["default"]
START = date.fromisoformat(CFG["date_start"]["default"])
END = date.fromisoformat(CFG["date_end"]["default"])
RNG = random.Random(SEED)


def pick(items):
    return RNG.choice(items)


def call_day(mondays: list[date]) -> date:
    if mondays and RNG.random() < CFG["monday_call_share"]["default"]:
        return pick(mondays)
    return START + timedelta(days=RNG.randrange((END - START).days + 1))


def write_pdf(path: Path, pages: list[list[str]]) -> None:
    """Write a small two-page text PDF using only the standard library."""
    objects = []
    page_ids = []
    font_id = 3
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(b"")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for lines in pages:
        page_id = len(objects) + 1
        content_id = page_id + 1
        page_ids.append(page_id)
        commands = ["BT", "/F1 11 Tf", "48 748 Td", "15 TL"]
        for index, line in enumerate(lines):
            safe = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            commands.append(("" if index == 0 else "T* ") + f"({safe}) Tj")
        commands.append("ET")
        stream = "\n".join(commands).encode("latin-1", "replace")
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {content_id} 0 R >>".encode())
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream")
    kids = " ".join(f"{item} 0 R" for item in page_ids)
    objects[1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode()
    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, 1):
        offsets.append(len(output))
        output.extend(f"{index} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(output)
    output.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode())
    output.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    path.write_bytes(output)


def main() -> dict[str, int]:
    db_path = ROOT / CFG["database_file"]["default"]
    if db_path.exists():
        db_path.unlink()
    db = sqlite3.connect(db_path)
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript("""
    CREATE TABLE queues(queue_id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, channel TEXT NOT NULL);
    CREATE TABLE teams(team_id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, queue_id INTEGER NOT NULL REFERENCES queues);
    CREATE TABLE agents(agent_id INTEGER PRIMARY KEY, name TEXT NOT NULL, team_id INTEGER NOT NULL REFERENCES teams, hired_on TEXT NOT NULL);
    CREATE TABLE customers(customer_id INTEGER PRIMARY KEY, name TEXT NOT NULL, phone TEXT, email TEXT, town TEXT, segment TEXT NOT NULL, since TEXT NOT NULL);
    CREATE TABLE contact_reasons(reason_id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, category TEXT NOT NULL);
    CREATE TABLE calls(call_id INTEGER PRIMARY KEY, occurred_at TEXT NOT NULL, queue_id INTEGER REFERENCES queues, agent_id INTEGER REFERENCES agents, customer_id INTEGER REFERENCES customers, reason_id INTEGER REFERENCES contact_reasons, outcome TEXT NOT NULL, offered INTEGER NOT NULL, answered INTEGER NOT NULL, abandoned INTEGER NOT NULL, wait_seconds INTEGER, talk_seconds INTEGER, hold_seconds INTEGER, after_call_seconds INTEGER, transferred INTEGER NOT NULL);
    CREATE TABLE contacts(contact_id INTEGER PRIMARY KEY, occurred_at TEXT NOT NULL, customer_id INTEGER REFERENCES customers, channel TEXT NOT NULL, reason_id INTEGER REFERENCES contact_reasons, resolved INTEGER NOT NULL, repeat_of_contact_id INTEGER REFERENCES contacts);
    CREATE TABLE surveys(survey_id INTEGER PRIMARY KEY, contact_id INTEGER NOT NULL UNIQUE REFERENCES contacts, score INTEGER, satisfaction INTEGER, comment TEXT);
    CREATE TABLE quality_criteria(criterion_id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, max_score INTEGER NOT NULL);
    CREATE TABLE quality_reviews(review_id INTEGER PRIMARY KEY, reviewed_on TEXT NOT NULL, agent_id INTEGER NOT NULL REFERENCES agents, reviewer TEXT NOT NULL, total_score INTEGER NOT NULL, critical_error INTEGER NOT NULL);
    CREATE TABLE quality_review_scores(review_id INTEGER NOT NULL REFERENCES quality_reviews, criterion_id INTEGER NOT NULL REFERENCES quality_criteria, score INTEGER NOT NULL, PRIMARY KEY(review_id, criterion_id));
    CREATE TABLE product_categories(category_id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
    CREATE TABLE products(product_id INTEGER PRIMARY KEY, category_id INTEGER NOT NULL REFERENCES product_categories, name TEXT NOT NULL, list_price REAL NOT NULL, active INTEGER NOT NULL);
    CREATE TABLE sales(sale_id INTEGER PRIMARY KEY, sold_on TEXT NOT NULL, customer_id INTEGER NOT NULL REFERENCES customers, agent_id INTEGER REFERENCES agents, channel TEXT NOT NULL, status TEXT NOT NULL);
    CREATE TABLE sale_items(item_id INTEGER PRIMARY KEY, sale_id INTEGER NOT NULL REFERENCES sales, product_id INTEGER NOT NULL REFERENCES products, quantity INTEGER NOT NULL, unit_price REAL NOT NULL);
    CREATE TABLE packages(package_id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, monthly_price REAL NOT NULL, data_gb REAL NOT NULL, minutes INTEGER NOT NULL, valid_from TEXT NOT NULL, valid_to TEXT);
    CREATE TABLE subscriptions(subscription_id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers, package_id INTEGER NOT NULL REFERENCES packages, start_date TEXT NOT NULL, end_date TEXT, status TEXT NOT NULL);
    CREATE TABLE schedules(schedule_id INTEGER PRIMARY KEY, agent_id INTEGER NOT NULL REFERENCES agents, work_day TEXT NOT NULL, planned_minutes INTEGER NOT NULL, worked_minutes INTEGER NOT NULL);
    """)
    queues = [(i + 1, n, c) for i, (n, c) in enumerate([("Billing", "call"), ("Technical Support", "call"), ("Sales", "call"), ("Retention", "call"), ("Digital Care", "chat")])]
    db.executemany("INSERT INTO queues VALUES(?,?,?)", queues)
    team_rows = [(team_id, f"{name} Team {team_id}", qid) for team_id, (qid, name) in enumerate([(queue_id, team_name) for queue_id in range(1, 6) for team_name in ["North", "South"]], 1)]
    db.executemany("INSERT INTO teams VALUES(?,?,?)", team_rows)
    first_names = ["Amina", "Omar", "Lina", "Yusuf", "Maya", "Rami", "Noura", "Sami", "Hana", "Zaid", "Leila", "Tariq"]
    last_names = ["Haddad", "Nasser", "Karim", "Saleh", "Mansour", "Farah", "Khalil", "Rahman", "Sayegh", "Aziz"]
    agent_count = CFG["agent_count"]["default"]
    agents = [(i, f"{pick(first_names)} {pick(last_names)}", (i % len(team_rows)) + 1, (START + timedelta(days=RNG.randrange(700))).isoformat()) for i in range(1, agent_count + 1)]
    db.executemany("INSERT INTO agents VALUES(?,?,?,?)", agents)
    towns = ["Dubai", "Abu Dhabi", "Sharjah", "Ajman", "Al Ain", "Fujairah", "Ras Al Khaimah"]
    customers = []
    for i in range(1, CFG["customer_count"]["default"] + 1):
        name = f"Practice Customer {i:05d}"
        customers.append((i, name, None if i % 997 == 0 else f"+97150{i:07d}", None if i % 881 == 0 else f"customer{i}@example.invalid", pick(towns), pick(["Consumer", "Family", "Small Business", "Student"]), (START + timedelta(days=RNG.randrange(700))).isoformat()))
    db.executemany("INSERT INTO customers VALUES(?,?,?,?,?,?,?)", customers)
    reasons = [(i, n, c) for i, (n, c) in enumerate([("Invoice question", "Billing"), ("Payment issue", "Billing"), ("Service outage", "Technical"), ("Device setup", "Technical"), ("New plan", "Sales"), ("Add-on request", "Sales"), ("Cancellation", "Retention"), ("Coverage question", "Technical"), ("Account update", "General")], 1)]
    db.executemany("INSERT INTO contact_reasons VALUES(?,?,?)", reasons)
    call_count = CFG["call_count"]["default"]
    mondays = [START + timedelta(days=offset) for offset in range((END - START).days + 1) if (START + timedelta(days=offset)).weekday() == 0]
    calls = []
    for i in range(1, call_count + 1):
        day = call_day(mondays)
        q = 2 if RNG.random() < 0.38 else pick([1, 3, 4])
        weak_week = date(2026, 10, 12) <= day <= date(2026, 10, 18)
        abandon_p = (0.27 if q == 2 else 0.055) + (0.18 if weak_week else 0)
        abandoned = int(RNG.random() < abandon_p)
        answered = 1 - abandoned
        wait = RNG.randint(25, 720) if abandoned else RNG.randint(5, 410 if q == 2 else 240)
        agent_id = None if abandoned else pick(agents)[0]
        calls.append((i, f"{day.isoformat()} {RNG.randrange(8, 22):02d}:{RNG.randrange(60):02d}:00", q, agent_id, RNG.randint(1, len(customers)), RNG.randint(1, len(reasons)), "abandoned" if abandoned else "answered", 1, answered, abandoned, wait, None if abandoned else RNG.randint(35, 1300), None if abandoned else RNG.randint(0, 260), None if abandoned else RNG.randint(20, 420), int(not abandoned and RNG.random() < 0.065)))
    db.executemany("INSERT INTO calls VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", calls)
    contact_count = CFG["contact_count"]["default"]
    contacts = []
    channels = ["call", "chat", "email", "social"]
    for i in range(1, contact_count + 1):
        day = START + timedelta(days=RNG.randrange((END - START).days + 1))
        repeat = RNG.random() < 0.115 and i > 1
        contacts.append((i, f"{day.isoformat()} {RNG.randrange(8, 22):02d}:{RNG.randrange(60):02d}:00", RNG.randint(1, len(customers)), pick(channels), RNG.randint(1, len(reasons)), int(RNG.random() < 0.82), RNG.randint(1, i - 1) if repeat else None))
    db.executemany("INSERT INTO contacts VALUES(?,?,?,?,?,?,?)", contacts)
    selected = RNG.sample(range(1, contact_count + 1), CFG["survey_count"]["default"])
    comments = ["Helpful and clear", "Issue resolved quickly", "Wait was longer than expected", "Good explanation", "Needed another contact", ""]
    db.executemany("INSERT INTO surveys VALUES(?,?,?,?,?)", [(i, cid, RNG.randint(0, 10), RNG.randint(1, 5), pick(comments) or None) for i, cid in enumerate(selected, 1)])
    criteria = [(i, name, maximum) for i, (name, maximum) in enumerate([("Greeting", 10), ("Listening", 15), ("Accuracy", 25), ("Ownership", 20), ("Privacy", 20), ("Closing", 10)], 1)]
    db.executemany("INSERT INTO quality_criteria VALUES(?,?,?)", criteria)
    review_count = CFG["review_count"]["default"]
    reviews = []
    review_scores = []
    for review_id in range(1, review_count + 1):
        scores = [RNG.randint(6, maximum) for _, _, maximum in criteria]
        crit = int(RNG.random() < 0.018)
        if crit:
            scores[4] = RNG.randint(0, 5)
        total = sum(scores)
        reviews.append((review_id, (START + timedelta(days=RNG.randrange((END - START).days + 1))).isoformat(), pick(agents)[0], f"Reviewer {RNG.randrange(1, 9)}", total, crit))
        review_scores.extend((review_id, cid, score) for (cid, _, _), score in zip(criteria, scores))
    db.executemany("INSERT INTO quality_reviews VALUES(?,?,?,?,?,?)", reviews)
    db.executemany("INSERT INTO quality_review_scores VALUES(?,?,?)", review_scores)
    cats = [(1, "Devices"), (2, "Accessories"), (3, "Digital Services")]
    db.executemany("INSERT INTO product_categories VALUES(?,?)", cats)
    products = [(1, 1, "Practice handset A", 899.0, 1), (2, 1, "Practice handset B", 1249.0, 1), (3, 2, "Wireless headset", 179.0, 1), (4, 2, "Travel charger", 89.0, 1), (5, 3, "Cloud backup", 24.0, 1), (6, 3, "Device cover", 39.0, 1)]
    db.executemany("INSERT INTO products VALUES(?,?,?,?,?)", products)
    sales_count = CFG["sales_count"]["default"]
    sales = []
    items = []
    for sid in range(1, sales_count + 1):
        day = START + timedelta(days=RNG.randrange((END - START).days + 1))
        sales.append((sid, day.isoformat(), RNG.randint(1, len(customers)), pick(agents)[0], pick(["store", "call", "web"]), pick(["completed", "completed", "cancelled"])))
        product = pick([1, 2, 3, 4, 5, 6, 6])
        items.append((sid, sid, product, 1, products[product - 1][3]))
    db.executemany("INSERT INTO sales VALUES(?,?,?,?,?,?)", sales)
    db.executemany("INSERT INTO sale_items VALUES(?,?,?,?,?)", items)
    packages = [(1, "Starter", 45.0, 8.5, 350, "2025-01-01", None), (2, "Everyday", 79.0, 24.0, 900, "2025-01-01", None), (3, "Traveller", 129.0, 60.0, 1600, "2025-04-01", None), (4, "Legacy Mini", 29.0, 3.0, 180, "2025-01-01", "2025-08-31")]
    db.executemany("INSERT INTO packages VALUES(?,?,?,?,?,?,?)", packages)
    subscriptions = []
    for sid in range(1, 10001):
        pkg = pick([1, 1, 1, 2, 2, 3, 4])
        begin = START + timedelta(days=RNG.randrange((END - START).days + 1))
        status = pick(["active", "active", "active", "cancelled", "expired"])
        subscriptions.append((sid, RNG.randint(1, len(customers)), pkg, begin.isoformat(), None if status == "active" else (begin + timedelta(days=RNG.randrange(30, 450))).isoformat(), status))
    db.executemany("INSERT INTO subscriptions VALUES(?,?,?,?,?,?)", subscriptions)
    schedules = []
    schedule_id = 1
    for agent_id in range(1, len(agents) + 1):
        day = START
        while day <= END:
            if day.weekday() < 6:
                planned = 480 if day.weekday() < 5 else 360
                schedules.append((schedule_id, agent_id, day.isoformat(), planned, max(0, planned + RNG.randint(-55, 25))))
                schedule_id += 1
            day += timedelta(days=1)
    db.executemany("INSERT INTO schedules VALUES(?,?,?,?,?)", schedules)
    db.commit()
    counts = {table: db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")}
    db.close()
    write_pdf(ROOT / "starter_package.pdf", [["INVENTED PRACTICE PLAN: STARTER", "Monthly price: AED 45", "Includes 8.5 GB data and 350 local minutes.", "Cancellation: request cancellation through the account portal; service ends at the billing boundary."], ["ROAMING", "Roaming is not included in the monthly allowance.", "Check destination rates before travel. Usage outside the UAE may incur separate charges.", "This fictional leaflet is for training data only."]])
    write_pdf(ROOT / "traveller_package.pdf", [["INVENTED PRACTICE PLAN: TRAVELLER", "Monthly price: AED 129", "Includes 60 GB data and 1,600 local minutes.", "Cancellation: request cancellation through the account portal; service ends at the billing boundary."], ["ROAMING", "A small roaming data allowance is included in selected destinations.", "Voice roaming is charged separately. Destination availability varies.", "This fictional leaflet is for training data only."]])
    rows = [(month, queue[1], RNG.randint(6500, 17000)) for month in sorted({(START.replace(day=1) + timedelta(days=31 * offset)).replace(day=1).isoformat()[:7] for offset in range(24)}) for queue in queues]
    # Use the actual distinct months represented by the dataset interval.
    months = []
    current = START.replace(day=1)
    while current <= END:
        months.append(current.isoformat()[:7])
        current = (current.replace(day=28) + timedelta(days=4)).replace(day=1)
    rows = [(month, q[1], RNG.randint(6500, 17000)) for month in months for q in queues]
    if not _write_targets(rows):
        pass
    return counts


def _write_targets(rows) -> bool:
    path = ROOT / "monthly_queue_targets.xlsx"
    try:
        from openpyxl import Workbook
    except ImportError:
        with (ROOT / "monthly_queue_targets.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["month", "queue", "target_contacts"])
            totals = {}
            for month, queue, target in rows:
                writer.writerow([month, queue, target])
                totals[month] = totals.get(month, 0) + target
            for month, total in sorted(totals.items()):
                writer.writerow([month, "TOTAL", total])
        return False
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Queue Targets"
    sheet.append(["Month", "Queue", "Target contacts"])
    totals = {}
    for month, queue, target in rows:
        sheet.append([month, queue, target])
        totals[month] = totals.get(month, 0) + target
    for month, total in sorted(totals.items()):
        sheet.append([month, "TOTAL", total])
    workbook.save(path)
    return True


if __name__ == "__main__":
    print(json.dumps(main(), indent=2))
