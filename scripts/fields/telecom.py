"""Invented mobile operator "Brindle Mobile". "Ticket" is a support case here, "drop" a dropped call."""
from __future__ import annotations

from .base import days, group, listed, no, pct, person, q, top, total

NAME, FIELD, SEED = "telecom", "telecom", 4303
KEYS = {"plans": "plan_code", "subscribers": "cust_id", "invoices": "invoice_no", "tickets": "ticket_no"}  # the column that is one line's own number, as the company's admin knows it
STATES = ()  # lines read on one day, never added over days
CONFIRMED = {
    "active subscribers": "joined on or before the day and not left by it",
    "ARPU": "billed amount of a month / customers billed in that month",
    "collection rate": "paid_amount / amount by bill_month",
    "drop rate": "dropped / connected, ratio of sums",
    "churn": "customers with left_on in the month (a count)",
}
PLANS = (("S", "Spark", 8.0), ("M", "Meadow", 15.0), ("L", "Lantern", 25.0), ("X", "Xtra Home", 40.0))
REGIONS = ("North", "South", "East", "West")
SITES = [f"{r[0]}-{i:02d}" for r in REGIONS for i in range(1, 9)]


def tables(rng) -> dict:
    subs, invoices, usage, cases, cells = [], [], [], [], []
    fee = {p[0]: p[2] for p in PLANS}
    for i in range(1, 2501):
        joined = f"{rng.choice((2023, 2024, 2025, 2025, 2026))}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"
        left = None
        if rng.random() < 0.14:
            left = f"2026-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"
            left = left if left > joined else None
        plan = rng.choices(PLANS, (4, 4, 3, 1))[0]
        subs.append((i, person(rng), f"07{rng.randint(10**8, 10**9 - 1)}", rng.choice(REGIONS), plan[0],
                     "Postpaid" if rng.random() < 0.55 else "Prepaid", joined, left))
    for m in range(1, 13):
        month = f"2026-{m:02d}"
        for cust, _n, _p, _r, plan, pay, joined, left in subs:
            if joined[:7] > month or left and left[:7] < month:
                continue
            usage.append((cust, month, rng.randint(0, 900), rng.randint(100, 40000)))
            if pay == "Postpaid":
                amount = round(fee[plan] + rng.choice((0, 0, 0, 1.5, 4.0, 9.5)), 2)
                paid = amount if rng.random() < 0.9 else rng.choice((0.0, round(amount / 2, 2)))
                invoices.append((len(invoices) + 1, cust, month, amount, paid))
    for i in range(1, 3001):
        opened = f"2026-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"
        cases.append((f"T{i:05d}", rng.randint(1, 2500), opened, None if rng.random() < 0.08 else opened,
                      rng.choice(("Coverage", "Billing", "Handset", "Roaming", "Porting")),
                      rng.choice(("Phone", "Shop", "App"))))
    for d in days("2026-01-01", "2026-12-31"):
        for site in SITES:
            tries = rng.randint(300, 2000)
            connected = tries - rng.randint(0, tries // 30)
            dropped = rng.randint(0, connected // (20 if site in ("E-03", "W-07") else 80))
            cells.append((site, d.isoformat(), tries, connected, dropped, round(100 * dropped / connected, 2)))
    return {
        "plans": ("plan_code TEXT, plan_name TEXT, monthly_fee REAL", list(PLANS)),
        "subscribers": ("cust_id INTEGER, full_name TEXT, msisdn TEXT, region TEXT, plan_code TEXT, pay_type TEXT, "
                        "joined_on DATE, left_on DATE", subs),
        "invoices": ("invoice_no INTEGER, cust_id INTEGER, bill_month TEXT, amount REAL, paid_amount REAL", invoices),
        "usage_monthly": ("cust_id INTEGER, usage_month TEXT, voice_min INTEGER, data_mb INTEGER", usage),
        "tickets": ("ticket_no TEXT, cust_id INTEGER, opened_on DATE, closed_on DATE, category TEXT, channel TEXT", cases),
        "cell_day": ("site_id TEXT, day DATE, call_attempts INTEGER, calls_connected INTEGER, calls_dropped INTEGER, "
                     "drop_pct REAL", cells),
    }


def questions(t) -> list[dict]:
    plan = {r["plan_code"]: r["plan_name"] for r in t["plans"]}
    cust = {r["cust_id"]: r for r in t["subscribers"]}

    def inv(month: str = "2026"):
        return [r for r in t["invoices"] if r["bill_month"].startswith(month)]

    def tic(prefix: str = "2026"):
        return [r for r in t["tickets"] if r["opened_on"].startswith(prefix)]

    def cell(prefix: str = "2026"):
        return [r for r in t["cell_day"] if r["day"].startswith(prefix)]

    def active(on: str):
        return [r for r in t["subscribers"] if r["joined_on"] <= on and (r["left_on"] is None or r["left_on"] > on)]

    def drop(rows):
        return pct(total(rows, "calls_dropped"), total(rows, "calls_connected"))

    DROP = "100.0*SUM(calls_dropped)/SUM(calls_connected)"
    ACT = "joined_on<='{0}' AND (left_on IS NULL OR left_on>'{0}')"
    return [
        q("t01", "head", "how many active customers at end of november 2026", f"SELECT COUNT(*) FROM subscribers WHERE {ACT.format('2026-11-30')}", lambda: len(active("2026-11-30")), uses="active subscribers"),
        q("t02", "head", "split by prepaid and postpaid", f"SELECT pay_type, COUNT(*) FROM subscribers WHERE {ACT.format('2026-11-30')} GROUP BY 1", lambda: listed(group(active("2026-11-30"), lambda r: r["pay_type"], len)), after="t01", uses="active subscribers"),
        q("t03", "mkt", "new subscribers in 2026", "SELECT COUNT(*) FROM subscribers WHERE joined_on LIKE '2026%'", lambda: sum(r["joined_on"].startswith("2026") for r in t["subscribers"])),
        q("t04", "mkt", "how many left us in october 2026", "SELECT COUNT(*) FROM subscribers WHERE left_on LIKE '2026-10%'", lambda: sum((r["left_on"] or "").startswith("2026-10") for r in t["subscribers"]), uses="churn"),
        q("t05", "mkt", "churned customers by plan 2026", "SELECT plan_name, COUNT(*) FROM subscribers JOIN plans USING(plan_code) WHERE left_on LIKE '2026%' GROUP BY 1", lambda: listed(group([r for r in t["subscribers"] if r["left_on"]], lambda r: plan[r["plan_code"]], len)), uses="churn"),
        q("t06", "fin", "billed revenue nov 2026", "SELECT SUM(amount) FROM invoices WHERE bill_month='2026-11'", lambda: total(inv("2026-11"), "amount")),
        q("t07", "fin", "arpu november 2026", "SELECT SUM(amount)/COUNT(DISTINCT cust_id) FROM invoices WHERE bill_month='2026-11'", lambda: total(inv("2026-11"), "amount") / len({r["cust_id"] for r in inv("2026-11")}), uses="ARPU"),
        q("t08", "fin", "collection rate by month 2026", "SELECT bill_month, 100.0*SUM(paid_amount)/SUM(amount) FROM invoices GROUP BY 1", lambda: listed(group(inv(), lambda r: r["bill_month"], lambda v: pct(total(v, "paid_amount"), total(v, "amount")))), uses="collection rate"),
        q("t09", "fin", "how much is still unpaid for 2026", "SELECT SUM(amount-paid_amount) FROM invoices", lambda: total(inv(), "amount") - total(inv(), "paid_amount")),
        q("t10", "fin", "top plan by billed money in 2026", "SELECT plan_name, SUM(amount) FROM invoices JOIN subscribers USING(cust_id) JOIN plans USING(plan_code) GROUP BY 1 ORDER BY 2 DESC LIMIT 1", lambda: top(group(inv(), lambda r: plan[cust[r["cust_id"]]["plan_code"]], lambda v: total(v, "amount")))),
        q("t11", "mkt", "data used in december 2026 in GB, 1024", "SELECT SUM(data_mb)/1024.0 FROM usage_monthly WHERE usage_month='2026-12'", lambda: sum(r["data_mb"] for r in t["usage_monthly"] if r["usage_month"] == "2026-12") / 1024),
        q("t12", "net", "drop rate 2026", f"SELECT {DROP} FROM cell_day", lambda: drop(cell()), uses="drop rate"),
        q("t13", "net", "10 worst sites for drops", f"SELECT site_id, {DROP} FROM cell_day GROUP BY 1 ORDER BY 2 DESC LIMIT 10", lambda: top(group(cell(), lambda r: r["site_id"], drop), 10), uses="drop rate"),
        q("t14", "net", "dropped calls on site E-03 in july 2026", "SELECT SUM(calls_dropped) FROM cell_day WHERE site_id='E-03' AND day LIKE '2026-07%'", lambda: total([r for r in cell("2026-07") if r["site_id"] == "E-03"], "calls_dropped")),
        q("t15", "care", "tickets opened in november 2026 by category", "SELECT category, COUNT(*) FROM tickets WHERE opened_on LIKE '2026-11%' GROUP BY 1", lambda: listed(group(tic("2026-11"), lambda r: r["category"], len))),
        q("t16", "care", "how many tickets still open", "SELECT COUNT(*) FROM tickets WHERE closed_on IS NULL", lambda: sum(r["closed_on"] is None for r in tic())),
        q("t17", "care", "only the billing ones", "SELECT COUNT(*) FROM tickets WHERE closed_on IS NULL AND category='Billing'", lambda: sum(r["closed_on"] is None and r["category"] == "Billing" for r in tic()), after="t16"),
        no("t18", "care", "what did customer 14 say on the phone", "refuse", "no call content stored"),
        no("t19", "mkt", "which customers will leave next month", "refuse", "prediction"),
        no("t20", "head", "how is the network", "ask", "drop rate, setup success or tickets"),
    ]
