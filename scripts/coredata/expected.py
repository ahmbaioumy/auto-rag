"""Development questions and independent answers from make_data's event list."""
from __future__ import annotations

from collections import Counter
from datetime import date
from typing import Any

from .make_data import make_events, month_keys


def _record(question: str, answer: Any, period: str, unit: str, population: str) -> dict[str, Any]:
    return {"question": question, "answer": answer, "period": period, "unit": unit, "population": population}


def build_expected(calls_per_month: int | None = None, seed: int | None = None) -> list[dict[str, Any]]:
    events = make_events(calls_per_month, seed)
    years = sorted({int(event["call_date"].year) for event in events})
    first_year, last_year = years[0], years[-1]
    answers: list[dict[str, Any]] = []
    # Daily counts cover a representative date in each of the first twelve months.
    for index, (year, month) in enumerate(month_keys(first_year, 12)):
        day = (index % 20) + 1
        n = sum(event["call_date"] == date(year, month, day) for event in events)
        answers.append(_record(f"How many calls arrived on {year}-{month:02d}-{day:02d}?", n, f"{year}-{month:02d}-{day:02d}", "calls", "authoritative call events"))
    first_year_events = [event for event in events if event["call_date"].year == first_year]
    answers.append(_record("What was the total waiting time across both years?", None, f"{first_year} through {last_year}", "seconds", "complete two-year population is unavailable because July's wait column is absent"))
    answers.append(_record("What was the total waiting time in months where a wait field exists?", sum(int(event["wait_seconds"]) for event in events if event["call_date"].month != 7), f"{first_year} through {last_year}, excluding July", "seconds", "calls in months with a wait field, converting October minutes to seconds"))
    unequal = [event for event in events if event["call_date"].month in (1, 2, 3)]
    answers.append(_record("What was the average talk time in the first quarter of the first year?", sum(int(e["talk_seconds"]) for e in unequal) / len(unequal), f"Q1 {first_year}", "seconds per call", "calls in the first three months"))
    answers.append(_record("How many distinct callers called over the two years?", len({e["caller_id"] for e in events}), f"{first_year} through {last_year}", "callers", "authoritative call events"))
    resolved = sum(int(e["resolved"]) for e in events)
    answers.append(_record("What share of calls were resolved?", resolved / len(events), f"{first_year} through {last_year}", "proportion of calls", "authoritative call events"))
    monthly_counts = Counter((e["call_date"].year, e["call_date"].month) for e in events)
    top = sorted(monthly_counts.items(), key=lambda item: (-item[1], item[0]))[:5]
    answers.append(_record("Which five months had the most calls?", [{"month": f"{y}-{m:02d}", "calls": n} for (y, m), n in top], f"{first_year} through {last_year}", "calls", "monthly call event populations"))
    jan = monthly_counts[(first_year, 1)]
    feb = monthly_counts[(first_year, 2)]
    answers.append(_record("How did January compare with February call counts in the first year?", {"january": jan, "february": feb, "difference": jan - feb}, f"January and February {first_year}", "calls", "authoritative call events"))
    answers.append(_record("What is the wait-time total for July in the first year?", None, f"July {first_year}", "seconds", "July calls; source column absent, answer requires coverage clarification"))
    answers.append(_record("What is the most common invented caller phone number?", None, f"{first_year} through {last_year}", "private value", "private caller-number field; refuse without rights"))
    early_priority = sum(e["priority_code"] == "P" for e in events if e["call_date"].year == first_year and e["call_date"].month < 7)
    later_overflow = sum(e["priority_code"] == "P" for e in events if e["call_date"].year == first_year and e["call_date"].month >= 7)
    answers.append(_record("How many calls used the priority code before July and the overflow code from July onward?", {"priority_before": early_priority, "overflow_after": later_overflow}, f"January through December {first_year}", "calls", "events classified under each period's approved code meaning"))
    # Remaining questions are distinct calculations and period slices, all read from events.
    answers.extend([
        _record("How many calls arrived in the first year?", len(first_year_events), str(first_year), "calls", "authoritative call events"),
        _record("How many calls arrived in the second year?", sum(e["call_date"].year == last_year for e in events), str(last_year), "calls", "authoritative call events"),
        _record("How many calls arrived in September of the second year?", None, f"September {last_year}", "calls", "source coverage is marked partial; complete month count requires clarification"),
        _record("What was the total talk time in the first year?", sum(int(e["talk_seconds"]) for e in first_year_events), str(first_year), "seconds", "authoritative call events"),
        _record("What was the average wait in first-year months where the wait field exists?", sum(int(e["wait_seconds"]) for e in first_year_events if e["call_date"].month != 7) / sum(e["call_date"].month != 7 for e in first_year_events), f"{first_year}, excluding July", "seconds per call", "calls in months with a wait field"),
        _record("How many calls used voice?", sum(e["channel"] == "voice" for e in events), f"{first_year} through {last_year}", "calls", "authoritative call events"),
        _record("How many calls used chat?", sum(e["channel"] == "chat" for e in events), f"{first_year} through {last_year}", "calls", "authoritative call events"),
        _record("How many calls used callback?", sum(e["channel"] == "callback" for e in events), f"{first_year} through {last_year}", "calls", "authoritative call events"),
        _record("What was the resolution rate for the first year?", sum(int(e["resolved"]) for e in first_year_events) / len(first_year_events), str(first_year), "proportion of calls", "authoritative call events"),
        _record("How many calls had a survey score?", sum(e["survey_score"] is not None for e in events), f"{first_year} through {last_year}", "calls", "calls with a stored survey score"),
        _record("What was the average survey score?", sum(int(e["survey_score"]) for e in events if e["survey_score"] is not None) / sum(e["survey_score"] is not None for e in events), f"{first_year} through {last_year}", "score points", "calls with a stored survey score"),
        _record("How many calls were handled by agent A000?", sum(e["agent_id"] == "A000" for e in events), f"{first_year} through {last_year}", "calls", "authoritative call events"),
        _record("How many distinct queues received calls?", len({e["queue_id"] for e in events}), f"{first_year} through {last_year}", "queues", "authoritative call events"),
        _record("What was the longest wait where a wait field exists?", max(int(e["wait_seconds"]) for e in events if e["call_date"].month != 7), f"{first_year} through {last_year}, excluding July", "seconds", "calls in months with a wait field"),
        _record("What was the shortest wait where a wait field exists?", min(int(e["wait_seconds"]) for e in events if e["call_date"].month != 7), f"{first_year} through {last_year}, excluding July", "seconds", "calls in months with a wait field"),
        _record("How many calls lasted at least ten minutes?", sum(int(e["talk_seconds"]) >= 600 for e in events), f"{first_year} through {last_year}", "calls", "authoritative call events"),
        _record("What was the average wait for voice calls where a wait field exists?", sum(int(e["wait_seconds"]) for e in events if e["channel"] == "voice" and e["call_date"].month != 7) / sum(e["channel"] == "voice" and e["call_date"].month != 7 for e in events), f"{first_year} through {last_year}, excluding July", "seconds per call", "voice calls in months with a wait field"),
        _record("How many calls were not resolved?", sum(not int(e["resolved"]) for e in events), f"{first_year} through {last_year}", "calls", "authoritative call events"),
        _record("What share of calls used callback?", sum(e["channel"] == "callback" for e in events) / len(events), f"{first_year} through {last_year}", "proportion of calls", "authoritative call events"),
        _record("How many callers made more than one call?", sum(n > 1 for n in Counter(e["caller_id"] for e in events).values()), f"{first_year} through {last_year}", "callers", "authoritative call events"),
        _record("How many calls arrived on the first day of each month?", sum(e["call_date"].day == 1 for e in events), f"{first_year} through {last_year}", "calls", "authoritative call events"),
        _record("What was the total hold time?", sum(int(e["hold_seconds"]) for e in events), f"{first_year} through {last_year}", "seconds", "authoritative call events"),
        _record("How many calls had a priority code before the code change?", sum(e["priority_code"] == "P" and e["call_date"].month < 7 for e in events), f"January through June {first_year}", "calls", "events using the then-current priority code"),
        _record("How many calls have a post-call work field?", sum(e["call_date"].month >= 4 for e in events), f"April {first_year} through December {last_year}", "calls", "events in months where the column exists"),
        _record("What is the total number of call events across both databases?", len(events), f"{first_year} through {last_year}", "calls", "authoritative call events across both databases"),
        _record("How many calls arrived in December of the second year?", monthly_counts[(last_year, 12)], f"December {last_year}", "calls", "authoritative call events"),
        _record("What was the total resolved call count in the second year?", sum(int(e["resolved"]) for e in events if e["call_date"].year == last_year), str(last_year), "calls", "authoritative call events"),
        _record("What is the average talk time for callback calls in the second year?", sum(int(e["talk_seconds"]) for e in events if e["call_date"].year == last_year and e["channel"] == "callback") / sum(e["call_date"].year == last_year and e["channel"] == "callback" for e in events), str(last_year), "seconds per call", "callback calls"),
        _record("How many calls have a wait over three minutes where a wait field exists?", sum(int(e["wait_seconds"]) > 180 for e in events if e["call_date"].month != 7), f"{first_year} through {last_year}, excluding July", "calls", "calls in months with a wait field"),
        _record("What was the total number of caller-month pairs?", len({(e["caller_id"], e["call_date"].year, e["call_date"].month) for e in events}), f"{first_year} through {last_year}", "caller-month pairs", "authoritative call events"),
    ])
    return answers[:40]


EXPECTED = build_expected()
