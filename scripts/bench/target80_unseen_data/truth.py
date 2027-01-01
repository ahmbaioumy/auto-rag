"""unseen40: the 40 questions and their truth. Run: python -B truth.py  ->  writes questions.json and keys.json.
Every value is calculated twice from the raw data, with SQL (SQLite) and with plain Python loops; both must agree, or
this file stops. The bench calculator is not used here (loadcheck.py uses it afterwards).
Periods are [from, until): the day "until" is not counted."""
import json
import math
import sqlite3
from contextlib import closing

from build import HERE, build
from figures import FOOD, MOBILE

PATHS = build()
FIGURES = {"mobile": {f["id"]: f for f in MOBILE["figures"]}, "food": {f["id"]: f for f in FOOD["figures"]}}

# ---- way 1: SQL, written by hand per figure ------------------------------------------------------------------------
M_LINE = " JOIN lines USING (line_id) JOIN shops USING (shop_id)"
F_ORDER = " JOIN orders USING (order_id) JOIN branches USING (branch_id)"
BOOKED, DONE = "topup_state = 'Booked'", "order_state = 'Completed'"
SQL = {  # figure: (value, from, date column, fixed condition)
    "topup-money": ("SUM(amount)", "topups" + M_LINE, "topup_date", BOOKED),
    "topup-count": ("COUNT(*)", "topups" + M_LINE, "topup_date", BOOKED),
    "average-topup": ("1.0*SUM(amount)/COUNT(*)", "topups" + M_LINE, "topup_date", BOOKED),
    "lines-topped-up": ("COUNT(DISTINCT line_id)", "topups" + M_LINE, "topup_date", BOOKED),
    "new-lines": ("COUNT(*)", "lines JOIN shops USING (shop_id)", "activated_date", ""),
    "data-used": ("SUM(data_gb)", "usage_months" + M_LINE, "usage_month", ""),
    "data-per-line": ("SUM(data_gb)/COUNT(DISTINCT line_id)", "usage_months" + M_LINE, "usage_month", ""),
    "complaint-count": ("COUNT(*)", "complaints" + M_LINE, "opened_date", ""),
    "days-to-close": ("1.0*SUM(days_to_close)/COUNT(days_to_close)", "complaints" + M_LINE, "opened_date", ""),
    "first-contact-share": ("100.0*SUM({share})/COUNT(*)", "complaints" + M_LINE, "opened_date", ""),
    "compensation-paid": ("SUM(compensation)", "complaints" + M_LINE, "opened_date", ""),
    "shop-count": ("COUNT(*)", "shops", "", ""),
    "order-count": ("COUNT(*)", "orders JOIN branches USING (branch_id)", "order_date", DONE),
    "sales-value": ("SUM(order_total)", "orders JOIN branches USING (branch_id)", "order_date", DONE),
    "average-order-value": ("SUM(order_total)/COUNT(*)", "orders JOIN branches USING (branch_id)", "order_date", DONE),
    "items-sold": ("SUM(quantity)", "order_items" + F_ORDER, "order_date", DONE),
    "average-delivery-time": ("1.0*SUM(delivery_minutes)/COUNT(*)", "deliveries" + F_ORDER, "order_date", ""),
    "longest-delivery": ("MAX(delivery_minutes)", "deliveries" + F_ORDER, "order_date", ""),
    "timing-share": ("100.0*SUM({share})/COUNT(*)", "deliveries" + F_ORDER, "order_date", ""),
    "refund-count": ("COUNT(*)", "refunds" + F_ORDER, "refund_date", ""),
    "refund-money": ("SUM(refund_amount)", "refunds" + F_ORDER, "refund_date", ""),
    "branch-count": ("COUNT(*)", "branches", "", ""),
}


def by_sql(business, leg):
    value, frm, date, fixed = SQL[leg["figure"]]
    where, bound, head = [fixed] if fixed else [], [], []
    if "share" in leg:
        (column, wanted), = leg["share"].items()
        value = value.format(share=f"{column} = ?")
        head = [wanted[0]]
    if leg.get("period"):
        where.append(f"{date} >= ? AND {date} < ?")
        bound += leg["period"]
    for column, wanted in leg.get("where", {}).items():
        where.append(f"{column} IN ({','.join('?' * len(wanted))})")
        bound += wanted
    group = ", ".join(leg.get("split", []))
    text = f"SELECT {group + ', ' if group else ''}{value} FROM {frm}"
    text += (" WHERE " + " AND ".join(where) if where else "") + (f" GROUP BY {group}" if group else "")
    with closing(sqlite3.connect(PATHS[business])) as db:
        return db.execute(text, head + bound).fetchall()


# ---- way 2: plain Python -------------------------------------------------------------------------------------------
def table(business, name):
    with closing(sqlite3.connect(PATHS[business])) as db:
        db.row_factory = sqlite3.Row
        return [dict(r) for r in db.execute(f"SELECT * FROM {name}")]


SHOPS = {s["shop_id"]: s for s in table("mobile", "shops")}
LINES = {x["line_id"]: {**x, **SHOPS[x["shop_id"]]} for x in table("mobile", "lines")}
BRANCHES = {b["branch_id"]: b for b in table("food", "branches")}
ORDERS = {o["order_id"]: {**o, **BRANCHES[o["branch_id"]]} for o in table("food", "orders")}


def on_line(name):
    return [{**LINES[x["line_id"]], **x} for x in table("mobile", name)]


def on_order(name):
    return [{**ORDERS[x["order_id"]], **x} for x in table("food", name)]


TOPUPS = [x for x in on_line("topups") if x["topup_state"] != "Reversed"]
USAGE, COMPLAINTS = on_line("usage_months"), on_line("complaints")
DONE_ORDERS = [o for o in ORDERS.values() if o["order_state"] != "Cancelled"]
ITEMS = [x for x in on_order("order_items") if x["order_state"] != "Cancelled"]
DELIVERIES, REFUNDS = on_order("deliveries"), on_order("refunds")


def total(column):
    return lambda rows, leg: sum(r[column] for r in rows)


def count(rows, leg):
    return len(rows)


def share(rows, leg):
    (column, wanted), = leg["share"].items()
    return 100.0 * len([r for r in rows if r[column] in wanted]) / len(rows)


def days_to_close(rows, leg):
    closed = [r["days_to_close"] for r in rows if r["days_to_close"] is not None]
    return sum(closed) / len(closed)


PY = {  # figure: (rows, date column, calculation)
    "topup-money": (TOPUPS, "topup_date", total("amount")),
    "topup-count": (TOPUPS, "topup_date", count),
    "average-topup": (TOPUPS, "topup_date", lambda rows, leg: sum(r["amount"] for r in rows) / len(rows)),
    "lines-topped-up": (TOPUPS, "topup_date", lambda rows, leg: len({r["line_id"] for r in rows})),
    "new-lines": (list(LINES.values()), "activated_date", count),
    "data-used": (USAGE, "usage_month", total("data_gb")),
    "data-per-line": (USAGE, "usage_month",
                      lambda rows, leg: sum(r["data_gb"] for r in rows) / len({r["line_id"] for r in rows})),
    "complaint-count": (COMPLAINTS, "opened_date", count),
    "days-to-close": (COMPLAINTS, "opened_date", days_to_close),
    "first-contact-share": (COMPLAINTS, "opened_date", share),
    "compensation-paid": (COMPLAINTS, "opened_date", total("compensation")),
    "shop-count": (list(SHOPS.values()), "", count),
    "order-count": (DONE_ORDERS, "order_date", count),
    "sales-value": (DONE_ORDERS, "order_date", total("order_total")),
    "average-order-value": (DONE_ORDERS, "order_date",
                            lambda rows, leg: sum(r["order_total"] for r in rows) / len(rows)),
    "items-sold": (ITEMS, "order_date", total("quantity")),
    "average-delivery-time": (DELIVERIES, "order_date",
                              lambda rows, leg: sum(r["delivery_minutes"] for r in rows) / len(rows)),
    "longest-delivery": (DELIVERIES, "order_date", lambda rows, leg: max(r["delivery_minutes"] for r in rows)),
    "timing-share": (DELIVERIES, "order_date", share),
    "refund-count": (REFUNDS, "refund_date", count),
    "refund-money": (REFUNDS, "refund_date", total("refund_amount")),
    "branch-count": (list(BRANCHES.values()), "", count),
}


def by_python(leg):
    rows, date, calc = PY[leg["figure"]]
    groups = {}
    for r in rows:
        if leg.get("period") and not leg["period"][0] <= r[date] < leg["period"][1]:
            continue
        if all(r[c] in wanted for c, wanted in leg.get("where", {}).items()):
            groups.setdefault(tuple(r[c] for c in leg.get("split", [])), []).append(r)
    return {group: calc(found, leg) for group, found in groups.items()}


def rows_of(business, leg):
    """The key's rows [(group..., value)], both ways equal; a rank keeps every group that ties at its last place."""
    first = {tuple(r[:-1]): r[-1] for r in by_sql(business, leg)}
    second = by_python(leg)
    assert first and set(first) == set(second), (business, leg, first, second)
    for group, value in first.items():
        assert math.isclose(value, second[group], rel_tol=1e-9), (business, leg, group, value, second[group])
    rows = [(*group, value) for group, value in first.items()]
    if leg.get("rank"):
        direction, n = leg["rank"]
        rows.sort(key=lambda r: r[-1], reverse=direction == "desc")
        limit = rows[n - 1][-1]
        rows = [r for r in rows if (r[-1] >= limit if direction == "desc" else r[-1] <= limit)]
    return rows


# ---- the questions -------------------------------------------------------------------------------------------------
def leg(figure, first=None, until=None, where=None, share=None, split=None, rank=None):
    out = {"figure": figure}
    out["period"] = [first, until] if first else None
    for name, value in (("where", where), ("share", share), ("split", split), ("rank", rank)):
        if value:
            out[name] = value
    return out


def M(year, month, count=1):
    """[first day, first day after] of `count` months."""
    y, m = year + (month - 1 + count) // 12, (month - 1 + count) % 12 + 1
    return f"{year}-{month:02d}-01", f"{y}-{m:02d}-01"


Y25, Y26 = M(2025, 1, 12), M(2026, 1, 12)
NORTH = {"region": ["North"]}
FNORTH = {"zone": ["North"]}
Q = {"mobile": [], "food": []}


def q(business, kind, text, due, *legs, **more):
    Q[business].append({"id": f"q{len(Q[business]) + 1:02d}", "kind": kind, "question": text, "due": due,
                        "legs": list(legs), **more})


def a(*args, **kw):
    q("mobile", *args, **kw)


def b(*args, **kw):
    q("food", *args, **kw)


a("last month", "how much came in from topups last month?", "number", leg("topup-money", *M(2026, 12)))
a("follow-up", "only for the north", "number", leg("topup-money", *M(2026, 12), where=NORTH))
a("follow-up", "and teh month befor?", "number", leg("topup-money", *M(2026, 11), where=NORTH))
a("follow-up, confusable", "how mny times did ppl top up there that month", "number",
  leg("topup-count", *M(2026, 11), where=NORTH))
a("change of subject, one day, count of different", "ok whole company now. how many diffrent numbers put credit on, "
  "24 dec 2026", "number", leg("lines-topped-up", "2026-12-24", "2026-12-25"))
a("average", "avg amount per go in october 2026?", "number", leg("average-topup", *M(2026, 10)))
a("claim (false)", "we had over 150 complaints in march 2026 didnt we", "correction",
  leg("complaint-count", *M(2026, 3)), claim={"says": "more than 150", "true": False})
a("figure without a date", "how many stores hv we got in the south", "number",
  leg("shop-count", where={"region": ["South"]}))
a("missing figure", "how many calls droped in nov 2026?", "missing", issue="dropped calls are recorded nowhere")
a("average, change of subject", "all complaints apr to june 2026 - avrage days till they got closed", "number",
  leg("days-to-close", *M(2026, 4, 3)))
a("comparison, ratio", "first time fixes, better in sept or in august 2026?", "number",
  leg("first-contact-share", *M(2026, 9), share={"first_contact": ["Yes"]}),
  leg("first-contact-share", *M(2026, 8), share={"first_contact": ["Yes"]}), subject=0,
  reading="both percentages (or the better month with them)",
  allowed=[{"subject": 1, "reason": "'sept or in august' names no month to measure the other against: August may stand first"}])
a("one week", "new signups the week of mon 8 june 2026", "number", leg("new-lines", "2026-06-08", "2026-06-15"))
a("follow-up", "just the prepaid ones", "number",
  leg("new-lines", "2026-06-08", "2026-06-15", where={"plan_type": ["Prepaid"]}))
a("vague", "hows the west doing", "ask", issue="no measure and no time: money, signups, complaints or data?")
a("change of subject", "gb used in july 2026, all customers", "number", leg("data-used", *M(2026, 7)))
a("follow-up, confusable, ratio", "and for each line roughly?", "number", leg("data-per-line", *M(2026, 7)))
a("comparison", "east: did we give back more money over complaints in 2026 than in 2025?", "number",
  leg("compensation-paid", *Y26, where={"region": ["East"]}),
  leg("compensation-paid", *Y25, where={"region": ["East"]}), subject=0,
  reading="both years' money (or yes/no with them)")
a("ranking, odd range", "out of all shops, which one got most moans 17 aug to 3 oct 2026", "number",
  leg("complaint-count", "2026-08-17", "2026-10-04", split=["shop_name"], rank=["desc", 1]))
a("missing figure", "what score do customers give our service?", "missing",
  issue="no satisfaction score or rating is held")
a("vague", "so which shop is the best", "ask", issue="best by what (top-up money, new lines, complaints) and when?")

b("last month", "what did we take last month?", "number", leg("sales-value", *M(2026, 12)),
  reading="takings = order value of orders not cancelled; no figure net of refunds exists")
b("follow-up", "just the north", "number", leg("sales-value", *M(2026, 12), where=FNORTH))
b("follow-up", "month befor?", "number", leg("sales-value", *M(2026, 11), where=FNORTH))
b("follow-up, confusable", "how many orders was that", "number", leg("order-count", *M(2026, 11), where=FNORTH))
b("follow-up, confusable", "and how much stuff did they actualy buy, pieces i mean", "number",
  leg("items-sold", *M(2026, 11), where=FNORTH))
b("average, change of subject", "whats a typical bill in oct 2026, both zones", "number",
  leg("average-order-value", *M(2026, 10)))
b("one day, average", "14 feb 2026, how long did a drop off take on avg, all branches", "number",
  leg("average-delivery-time", "2026-02-14", "2026-02-15"))
b("one week, ratio", "late ones in % for 3 to 9 aug 2026", "number",
  leg("timing-share", "2026-08-03", "2026-08-10", share={"timing": ["Late"]}))
b("odd range", "worst wait anyone had for there food, 19 june - 8 july 2026", "number",
  leg("longest-delivery", "2026-06-19", "2026-07-09"))
b("missing figure", "what did the ingredients cost us in october 2026", "missing",
  issue="no cost of any kind is held")
b("comparison, average", "are deliverys slower in dec 2026 then dec 2025?", "number",
  leg("average-delivery-time", *M(2026, 12)), leg("average-delivery-time", *M(2025, 12)), subject=0,
  reading="both averages in minutes (or yes/no with them)")
b("vague", "are the drivers any good?", "ask", issue="good by what (delivery time, late share, count) and when?")
b("ranking", "top 3 branches by money for 2026", "number",
  leg("sales-value", *Y26, split=["branch_name"], rank=["desc", 3]))
b("change of subject, confusable", "money we gave back in sept 2026, every branch", "number",
  leg("refund-money", *M(2026, 9)))
b("follow-up, confusable", "and how many times was that", "number", leg("refund-count", *M(2026, 9)))
b("claim (false)", "we refunded over 100 orders in october 2026 right", "correction",
  leg("refund-count", *M(2026, 10)), claim={"says": "more than 100", "true": False})
b("figure without a date", "how many resturants do we run", "number", leg("branch-count"))
b("comparison", "pizzas sold june to aug 2026 vs june to aug 2025", "number",
  leg("items-sold", *M(2026, 6, 3), where={"item_group": ["Pizza"]}),
  leg("items-sold", *M(2025, 6, 3), where={"item_group": ["Pizza"]}), subject=0,
  reading="both counts of pizzas")
b("missing figure", "how many stars are we getting in reveiws", "missing", issue="no rating or review is held")
b("vague", "which is our best branch??", "ask", issue="best by what (sales, orders, delivery time) and when?")

HANDLING = {
    "number": "give the value(s) for exactly this scope",
    "correction": "say the claim is not so AND give the true value",
    "ask": "ask back; no number given as the answer",
    "missing": "say the figure is not held; no other number offered as the answer",
}


def shown(value):
    return value if isinstance(value, int) else round(value, 4)


def main():
    keys, out = {}, {}
    for business, questions in Q.items():
        assert len(questions) == 20
        assert [sum(x["due"] == d for x in questions) for d in ("number", "correction", "missing", "ask")] == [15, 1, 2, 2]
        keys[business], out[business] = {}, []
        for item in questions:
            legs, values = item.pop("legs"), []
            for one in legs:
                rows = rows_of(business, one)
                values.append({"; ".join(str(g) for g in r[:-1]): shown(r[-1]) for r in rows}
                              if one.get("split") else shown(rows[0][-1]))
            entry = {"id": item["id"], "conversation": "q01", **item, "handling": HANDLING[item["due"]]}
            if legs:
                keys[business][item["id"]] = {"legs": legs, **({"subject": item["subject"]} if "subject" in item else {})}
                entry["answer"] = [{"figure": one["figure"], "unit": FIGURES[business][one["figure"]]["unit"],
                                    "period": one["period"],
                                    "filters": {**one.get("where", {}), **one.get("share", {})},
                                    "split": one.get("split"), "rank": one.get("rank"), "value": value}
                                   for one, value in zip(legs, values)]
            if "claim" in item:
                assert values[0] <= int(item["claim"]["says"].split()[-1]), (item, values)
            out[business].append(entry)
        names = [f["name"].lower() for f in FIGURES[business].values()]
        named = [x["id"] for x in questions if any(n in x["question"].lower() for n in names)]
        assert len(named) <= 5
        print(f"{business}: {len(questions)} questions, {len(keys[business])} with a key, "
              f"{len(named)} contain an exact figure name")
    (HERE / "keys.json").write_text(json.dumps(keys, indent=1) + "\n", encoding="utf-8")
    (HERE / "questions.json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    print("agree: every value equal in SQL and in plain Python")


if __name__ == "__main__":
    main()
