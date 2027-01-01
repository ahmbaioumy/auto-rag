"""The confirmed figures of the two trap businesses, written from tables, columns and rows only (fixtures.py to line 303).

Rules, fixed before the questions were opened: one figure per stored measure and its plain average; subtotal lines called
"Total" are never counted; AED and USD are separate figures and never added; customer and renter numbers can only be
counted (masked by default), staff names may be filtered and split (no column is marked private)."""
import json
from pathlib import Path


def figure(id_, name, meaning, unit, source, kind, column="", num=(), den=(), exclude=None):
    return {"id": id_, "name": name, "meaning": meaning, "unit": unit, "source": source, "kind": kind, "column": column,
            "num": list(num), "den": list(den), "key": "", "part": [], "exclude": exclude or {}}


def source(table, date, record, names, numbers=()):
    return {"tables": [table], "join": None, "date": date, "record": record, "splits": list(names),
            "filters": list(names), "numbers": list(numbers)}


CONTACT = {"sources": {
    "calls": source("calls", "call_time", "one call", ["queue", "agent_name"], ["wait_seconds", "talk_seconds", "offered",
                                                                              "answered", "handled"]),
    "budget": source("budget", "budget_month", "one budget line of one month", ["line"]),
    "queue_report": source("queue_report", "report_month", "one queue in one month (monthly queue list)", ["queue"])},
    "figures": [
        figure("call-records", "Calls logged", "Every call record, offered or not", "calls", "calls", "count"),
        figure("calls-offered", "Calls offered", "Calls that were offered to the centre", "calls", "calls", "sum", "offered"),
        figure("calls-answered", "Calls answered", "Calls that were answered", "calls", "calls", "sum", "answered"),
        figure("calls-handled", "Calls handled", "Calls marked as handled", "calls", "calls", "sum", "handled"),
        figure("answer-rate", "Answer rate", "Percent of offered calls that were answered", "percent", "calls", "ratio",
               num=["answered"], den=["offered"]),
        figure("handled-rate", "Handled rate", "Percent of answered calls that were marked as handled", "percent", "calls",
               "ratio", num=["handled"], den=["answered"]),
        figure("average-wait", "Average wait", "Wait seconds per call record", "seconds", "calls", "average",
               "wait_seconds"),
        figure("average-talk", "Average talk time", "Talk seconds per answered call", "seconds", "calls", "ratio",
               num=["talk_seconds"], den=["answered"]),
        figure("talk-time", "Total talk time", "Talk seconds, added up", "seconds", "calls", "sum", "talk_seconds"),
        figure("customers", "Different customers", "Number of different customers who called", "customers", "calls",
               "distinct", "customer_no"),
        figure("agents", "Different agents", "Number of different agents on calls", "agents", "calls", "distinct",
               "agent_name"),
        figure("budget", "Budget amount", "Budgeted money in AED; the Total lines are not counted again", "AED", "budget",
               "sum", "amount_aed", exclude={"line": "Total"}),
        figure("staffed-hours", "Staffed hours", "Staffed hours of the monthly queue list", "hours", "queue_report", "sum",
               "staffed_hours"),
        figure("talk-minutes", "Talk minutes (monthly list)", "Talk minutes of the monthly queue list", "minutes",
               "queue_report", "sum", "talk_minutes")]}


def money(prefix, name, what, source_):
    out = []
    for currency, other in (("AED", "USD"), ("USD", "AED")):
        only = f"{what} billed in {currency} only; AED and USD are never added together"
        out += [figure(f"{prefix}-amount-{currency.lower()}", f"{name} in {currency}", f"Sum of {only}", currency, source_,
                       "sum", "amount", exclude={"currency": other}),
                figure(f"average-{prefix}-{currency.lower()}", f"Average {name.lower()} in {currency}",
                       f"Average amount of one record, {only}", currency, source_, "average", "amount",
                       exclude={"currency": other})]
    return out


HIRE = {"sources": {
    "contracts": source("contracts", "contract_date", "one rental contract", ["item"],
                        ["returned", "rental_days", "amount"]),
    "workshop_bills": source("workshop_bills", "bill_date", "one workshop bill", ["workshop", "mechanic_name", "item"],
                             ["amount"])},
    "figures": [
        figure("contracts", "Rental contracts", "Number of rental contracts", "contracts", "contracts", "count"),
        figure("returned-contracts", "Returned contracts", "Contracts marked as returned", "contracts", "contracts", "sum",
               "returned"),
        figure("return-rate", "Return rate", "Fraction (0 to 1) of contracts marked as returned", "fraction", "contracts",
               "average", "returned"),
        figure("rental-days", "Rental days", "Rental days of all contracts, added up", "days", "contracts", "sum",
               "rental_days"),
        figure("average-rental-days", "Average rental days", "Rental days per contract", "days", "contracts", "average",
               "rental_days"),
        figure("renters", "Different renters", "Number of different renters", "renters", "contracts", "distinct",
               "renter_no"),
        *money("rental", "Rental value", "contracts", "contracts"),
        figure("bills", "Workshop bills", "Number of workshop bills", "bills", "workshop_bills", "count"),
        figure("mechanics", "Different mechanics", "Number of different mechanics on bills", "mechanics", "workshop_bills",
               "distinct", "mechanic_name"),
        *money("workshop", "Workshop billing", "workshop bills", "workshop_bills")]}

if __name__ == "__main__":
    for name, data in (("contact", CONTACT), ("hire", HIRE)):
        Path(__file__).with_name(f"{name}.json").write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
