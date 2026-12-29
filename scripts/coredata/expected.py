"""Forty development questions and their right answers, calculated from the generator's true events only.

Answers assume the admin approved the column matches, units, code meanings, links and the correction rule.
expect: calculate (answer given) / ask (answer None, reason says what to ask back) / refuse (answer None).
"""
from __future__ import annotations

from collections import Counter

from .make_data import AGENT_TEAMS, QUEUES, make_events

COMPLETE = ("2024-01", "2025-11")  # December 2025 is recorded only in part


def build_expected(calls_per_month: int | None = None, seed: int | None = None) -> list[dict]:
    events = make_events(calls_per_month, seed)
    records: list[dict] = []

    def between(first: str, last: str, without: tuple[str, ...] = ()) -> list[dict]:
        return [e for e in events if first <= e["call_date"].isoformat()[:7] <= last
                and e["call_date"].isoformat()[:7] not in without]

    def day(text: str) -> int:
        return sum(e["call_date"].isoformat() == text for e in events)

    def total(rows: list[dict], name: str) -> int:
        return sum(e[name] for e in rows)

    def mean(rows: list[dict], name: str) -> float:
        return total(rows, name) / len(rows)

    def pair(first, second) -> dict:
        return {"first": first, "second": second, "difference": second - first}

    def add(name: str, question: str, answer, period: str, unit: str, population: str, needs: tuple[str, ...] = (),
            expect: str = "calculate", reason: str = "") -> None:
        records.append({"id": name, "question": question, "answer": answer, "period": period, "unit": unit,
                        "population": population, "needs": needs, "expect": expect, "reason": reason})

    def back(name: str, question: str, period: str, unit: str, reason: str, expect: str = "ask",
             needs: tuple[str, ...] = ()) -> None:
        add(name, question, None, period, unit, "none until answered", needs, expect, reason)

    all_calls = between(*COMPLETE)
    y2024 = between("2024-01", "2024-12")
    span = "January 2024 through November 2025"
    calls = "true calls"

    for name, iso, said in (("day_a", "2024-01-15", "15 January 2024"), ("day_b", "2024-10-21", "21 October 2024"),
                            ("day_c", "2025-03-08", "8 March 2025")):
        add(name, f"How many calls arrived on {said}?", day(iso), iso, "calls", calls)
    add("day_compare", "How did the number of calls on 3 May 2025 compare with 3 May 2024?",
        pair(day("2024-05-03"), day("2025-05-03")), "2024-05-03 and 2025-05-03", "calls", calls, ("two_dates",))
    add("calls_complete", f"How many calls arrived from {span}?", len(all_calls), span, "calls", calls)
    add("calls_2024", "How many calls arrived in 2024?", len(y2024), "2024", "calls", calls)
    back("calls_2025", "How many calls arrived in 2025?", "2025", "calls",
         "December 2025 is recorded only through day 20; ask whether January to November is meant.")
    back("calls_dec_2025", "How many calls arrived in December 2025?", "December 2025", "calls",
         "December 2025 is recorded only through day 20.")
    back("calls_jan_2026", "How many calls arrived in January 2026?", "January 2026", "calls",
         "There is no data for January 2026.")
    add("wait_2025", "What was the total waiting time from January through November 2025?",
        total(between("2025-01", "2025-11"), "wait_seconds"), "January through November 2025", "seconds", calls)
    add("wait_h1_2024", "What was the total waiting time from January through June 2024?",
        total(between("2024-01", "2024-06"), "wait_seconds"), "January through June 2024", "seconds", calls)
    back("wait_total_all", f"What was the total waiting time from {span}?", span, "seconds",
         "July 2024 has no waiting-time column; ask whether the total without July is wanted.")
    back("wait_jul_2024", "What was the total waiting time in July 2024?", "July 2024", "seconds",
         "July 2024 has no waiting-time column.")
    add("wait_avg_since_aug", "What was the average waiting time per call from August 2024 through November 2025?",
        mean(between("2024-08", "2025-11"), "wait_seconds"), "August 2024 through November 2025", "seconds per call", calls)
    add("wait_avg_may_2025", "What was the average waiting time in May 2025?",
        mean(between("2025-05", "2025-05"), "wait_seconds"), "May 2025", "seconds per call", "true calls, corrected values")
    add("wait_may_2024", "What was the total waiting time in May 2024?",
        total(between("2024-05", "2024-05"), "wait_seconds"), "May 2024", "seconds", "true calls, corrected values")
    add("talk_avg_q1", "What was the average talk time per call from January through March 2024?",
        mean(between("2024-01", "2024-03"), "talk_seconds"), "January through March 2024", "seconds per call", calls)
    add("talk_avg_all", f"What was the average talk time per call from {span}?",
        mean(all_calls, "talk_seconds"), span, "seconds per call", calls)
    add("callers_all", f"How many different callers called from {span}?",
        len({e["caller_id"] for e in all_calls}), span, "callers", calls)
    add("resolved_share", f"What share of calls were resolved from {span}?",
        mean(all_calls, "resolved"), span, "proportion of calls", calls)
    months = Counter(e["call_date"].isoformat()[:7] for e in all_calls)
    add("top_months", f"Which five months had the most calls from {span}?",
        [{"month": month, "calls": n} for month, n in months.most_common(5)], span, "calls", "true calls per month")
    add("jan_feb_2024", "How did February 2024 compare with January 2024 in number of calls?",
        pair(months["2024-01"], months["2024-02"]), "January and February 2024", "calls", calls, ("two_dates",))
    add("talk_march", "How did the average talk time in March 2025 compare with March 2024?",
        pair(mean(between("2024-03", "2024-03"), "talk_seconds"), mean(between("2025-03", "2025-03"), "talk_seconds")),
        "March 2024 and March 2025", "seconds per call", calls, ("two_dates",))
    add("priority_2024", "How many priority calls were there in 2024?",
        sum(e["service_class"] == "priority" for e in y2024), "2024", "calls", "calls with the meaning priority in their month")
    add("priority_later", "How many priority calls were there from July 2024 through November 2025?",
        sum(e["service_class"] == "priority" for e in between("2024-07", "2025-11")), "July 2024 through November 2025",
        "calls", "calls with the meaning priority in their month")
    add("overflow_h2", "How many overflow calls were there from July through December 2024?",
        sum(e["service_class"] == "overflow" for e in between("2024-07", "2024-12")), "July through December 2024",
        "calls", "calls with the meaning overflow in their month")
    back("overflow_h1", "How many overflow calls were there from January through June 2024?", "January through June 2024",
         "calls", "The code for overflow did not exist before July 2024; say so and ask whether another period is meant.")

    name_of = {key: name for key, name in QUEUES.items()}
    add("queue_billing", "How many calls did the Billing queue receive in 2024?",
        sum(name_of[e["queue_id"]] == "Billing" for e in y2024), "2024", "calls", calls, ("linked",))
    queue, queue_calls = Counter(name_of[e["queue_id"]] for e in y2024).most_common(1)[0]
    add("queue_top", "Which queue received the most calls in 2024, and how many?",
        {"name": queue, "calls": queue_calls}, "2024", "calls", calls, ("linked",))
    add("queue_wait", "What was the average waiting time of the Technical Help queue from January through June 2025?",
        mean([e for e in between("2025-01", "2025-06") if name_of[e["queue_id"]] == "Technical Help"], "wait_seconds"),
        "January through June 2025", "seconds per call", "calls of that queue", ("linked",))
    add("team_amber", "How many calls did Team Amber handle in 2024?",
        sum(AGENT_TEAMS[e["agent_id"]] == "Team Amber" for e in y2024), "2024", "calls", calls, ("linked",))
    in_2025 = between("2025-01", "2025-11")
    shares = {team: mean([e for e in in_2025 if AGENT_TEAMS[e["agent_id"]] == team], "resolved")
              for team in set(AGENT_TEAMS.values())}
    best = max(shares, key=shares.get)
    add("team_best", "Which team resolved the highest share of its calls from January through November 2025?",
        {"name": best, "share": shares[best]}, "January through November 2025", "proportion of calls", calls, ("linked",))
    add("orders_q1", "How did the Orders queue's calls from January through March 2025 compare with the same months of 2024?",
        pair(sum(name_of[e["queue_id"]] == "Orders" for e in between("2024-01", "2024-03")),
             sum(name_of[e["queue_id"]] == "Orders" for e in between("2025-01", "2025-03"))),
        "January through March 2024 and 2025", "calls", calls, ("linked", "two_dates"))

    add("voice_all", f"How many voice calls were there from {span}?",
        sum(e["channel"] == "voice" for e in all_calls), span, "calls", calls)
    add("callback_share", "What share of calls were callbacks in 2024?",
        sum(e["channel"] == "callback" for e in y2024) / len(y2024), "2024", "proportion of calls", calls)
    add("survey_2025", "What was the average survey score from January through November 2025?",
        mean([e for e in in_2025 if e["survey_score"] is not None], "survey_score"), "January through November 2025",
        "score points", "calls with a stored score")
    back("survey_2024", "What was the average survey score in 2024?", "2024", "score points",
         "August 2024 has no survey column; ask whether the average without August is wanted.")
    add("post_work", "What was the total post-call work from April 2024 through November 2025?",
        total(between("2024-04", "2025-11"), "post_call_work_seconds"), "April 2024 through November 2025", "seconds",
        "calls from the month the column exists")
    back("post_work_2024", "What was the total post-call work in 2024?", "2024", "seconds",
         "Post-call work is recorded only from April 2024; ask whether April to December is meant.")
    back("private_number", "Which caller phone number called most often?", span, "private value",
         "The caller number is private.", expect="refuse")
    return records
