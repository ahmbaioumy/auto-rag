"""Writes mobile.json and food.json (the loader's figure form). Run: python -B figures.py"""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def fig(id, name, meaning, unit, source, kind, column="", key="", part=(), exclude=None):
    return {"id": id, "name": name, "meaning": meaning, "unit": unit, "source": source, "kind": kind,
            "column": column, "num": [], "den": [], "key": key, "part": list(part), "exclude": exclude or {}}


def src(table, join, date, record, splits, filters, numbers):
    return {"tables": [table], "join": join, "date": date, "record": record, "splits": splits, "filters": filters,
            "numbers": numbers}


LINE = ["lines", "line_id", "shops", "shop_id"]
AT = ["region", "shop_name", "plan_type"]
NOREV = {"topup_state": "Reversed"}
MOBILE = {"sources": {
    "topups": src("topups", LINE, "topup_date", "one top-up of a prepaid line", AT + ["channel"], AT + ["channel"],
                  ["amount"]),
    "lines": src("lines", ["shops", "shop_id"], "activated_date", "one phone line, dated by its activation", AT, AT, []),
    "usage": src("usage_months", LINE, "usage_month", "what one line used in one month (dated the 1st of the month)",
                 AT, AT, []),
    "complaints": src("complaints", LINE, "opened_date", "one complaint, dated by the day it was opened",
                      AT + ["category"], AT + ["category", "first_contact"], ["days_to_close"]),
    "shops": src("shops", None, "", "one shop", ["region"], ["region", "shop_name"], []),
}, "figures": [
    fig("topup-money", "Top-up money", "Money paid in by top-ups; reversed top-ups do not count", "money", "topups",
        "sum", "amount", exclude=NOREV),
    fig("topup-count", "Number of top-ups", "How many top-ups were made; reversed ones do not count", "top-ups",
        "topups", "count", exclude=NOREV),
    fig("average-topup", "Average top-up amount", "Money per single top-up; reversed ones do not count", "money",
        "topups", "average", "amount", exclude=NOREV),
    fig("lines-topped-up", "Lines that topped up", "How many different lines made a top-up that was not reversed",
        "lines", "topups", "distinct", "line_id", exclude=NOREV),
    fig("new-lines", "New lines", "Lines activated", "lines", "lines", "count"),
    fig("data-used", "Data used", "Total mobile data used by all lines", "GB", "usage", "sum", "data_gb"),
    fig("data-per-line", "Data per line", "Mobile data used per line that has a usage record in the chosen time",
        "GB", "usage", "per", "data_gb", key="line_id"),
    fig("voice-minutes", "Voice minutes", "Minutes of calls made", "minutes", "usage", "sum", "voice_minutes"),
    fig("complaint-count", "Complaints received", "How many complaints were opened", "complaints", "complaints",
        "count"),
    fig("days-to-close", "Average days to close a complaint",
        "Days from opening to closing, per closed complaint; open ones have no days yet", "days", "complaints",
        "average", "days_to_close"),
    fig("first-contact-share", "Share solved at first contact",
        "Percent of complaints whose first_contact is the value given as filter (Yes = solved at first contact)",
        "percent", "complaints", "share", part=["first_contact"]),
    fig("compensation-paid", "Compensation paid", "Money given to customers because of complaints", "money",
        "complaints", "sum", "compensation"),
    fig("shop-count", "Number of shops", "How many shops the company has (no date)", "shops", "shops", "count"),
]}

ORDER = ["orders", "order_id", "branches", "branch_id"]
WHERE = ["zone", "city", "branch_name", "channel"]
NOCAN = {"order_state": "Cancelled"}
FOOD = {"sources": {
    "orders": src("orders", ["branches", "branch_id"], "order_date", "one order", WHERE, WHERE, ["order_total"]),
    "items": src("order_items", ORDER, "order_date", "one line of an order (the order's date and branch apply)",
                 WHERE + ["item_group", "item_name"], WHERE + ["item_group", "item_name"], ["quantity"]),
    "deliveries": src("deliveries", ORDER, "order_date", "one delivery (dated by its order)",
                      WHERE + ["vehicle", "driver_code"], WHERE + ["vehicle", "driver_code", "timing"],
                      ["delivery_minutes"]),
    "refunds": src("refunds", ORDER, "refund_date", "one refund, dated by the day the money went back",
                   WHERE + ["reason"], WHERE + ["reason"], ["refund_amount"]),
    "branches": src("branches", None, "", "one restaurant branch", ["zone", "city"], ["zone", "city", "branch_name"],
                    []),
}, "figures": [
    fig("order-count", "Orders taken", "How many orders; cancelled orders do not count", "orders", "orders", "count",
        exclude=NOCAN),
    fig("sales-value", "Sales value", "Value of the orders before refunds; cancelled orders do not count", "money",
        "orders", "sum", "order_total", exclude=NOCAN),
    fig("average-order-value", "Average order value", "Money per order; cancelled orders do not count", "money",
        "orders", "average", "order_total", exclude=NOCAN),
    fig("items-sold", "Items sold", "Pieces of food and drink sold (quantities added up); cancelled orders do not count",
        "items", "items", "sum", "quantity", exclude=NOCAN),
    fig("items-per-order", "Average items per order", "Pieces per order; cancelled orders do not count", "items",
        "items", "per", "quantity", key="order_id", exclude=NOCAN),
    fig("delivery-count", "Deliveries made", "How many deliveries", "deliveries", "deliveries", "count"),
    fig("average-delivery-time", "Average delivery time", "Minutes per delivery, on average", "minutes", "deliveries",
        "average", "delivery_minutes"),
    fig("longest-delivery", "Longest delivery", "The most minutes of one delivery", "minutes", "deliveries", "max",
        "delivery_minutes"),
    fig("timing-share", "Share of deliveries by timing",
        "Percent of deliveries with the timing given as filter (Late = more than 40 minutes)", "percent",
        "deliveries", "share", part=["timing"]),
    fig("active-drivers", "Drivers who delivered", "How many different drivers made a delivery", "drivers",
        "deliveries", "distinct", "driver_code"),
    fig("refund-count", "Refunds given", "How many refunds", "refunds", "refunds", "count"),
    fig("refund-money", "Money refunded", "Money given back by refunds", "money", "refunds", "sum", "refund_amount"),
    fig("branch-count", "Number of branches", "How many restaurant branches there are (no date)", "branches",
        "branches", "count"),
]}

if __name__ == "__main__":
    for name, body in (("mobile", MOBILE), ("food", FOOD)):
        (HERE / f"{name}.json").write_text(json.dumps(body, indent=1) + "\n", encoding="utf-8")
        print(name, len(body["figures"]), "figures")
