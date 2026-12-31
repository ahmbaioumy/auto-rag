"""Invented contact centre "Larkspur Support": interval tables of an ACD (one per month, 24), agent intervals per queue,
schedules, forecast with TOTAL rows, quality forms, surveys."""
from __future__ import annotations

from .base import days, group, listed, no, person, pct, q, top, total

NAME, FIELD, SEED = "cc_a", "contact centre", 4101
KEYS = {"queues": "queue_id", "agents": "agent_id", "qa_forms": "form_id", "surveys": "survey_id"}  # the column that is one line's own number, as the company's admin knows it
STATES = ()  # lines read on one day, never added over days
CONFIRMED = {
    "offered": "sum of offered, short abandons included",
    "answered": "sum of answered",
    "abandoned": "sum of abandoned, short abandons included",
    "abandon rate": "(abandoned - abandoned_short) / (offered - abandoned_short), ratio of sums; short = under 5 s",
    "service level": "answered_in_sl / (offered - abandoned_short), ratio of sums",
    "average handle time": "(talk_sec + hold_sec + wrap_sec) / answered, ratio of sums, seconds",
    "average speed of answer": "wait_sec / answered (wait of answered calls only)",
    "occupancy": "handle / (handle + available) over agent_queue_intervals",
    "staffed time": "staffed_sec is repeated on every queue row of the hour: count it once per agent, day, hour",
    "CSAT": "share of surveys with csat 4 or 5",
    "NPS": "percent nps 9-10 minus percent nps 0-6",
    "quality score": "mean of score_pct over forms, by call_date",
    "forecast": "rows with queue_name TOTAL are sums of the queue rows: never add them to the queues",
}
QUEUES = ((1, "Billing", 20), (2, "Tech Support", 30), (3, "Sales", 20), (4, "Retention", 60))
TEAMS = ("Falcons", "Herons", "Otters", "Lynx")
MONTHS = [f"{y}_{m:02d}" for y in (2025, 2026) for m in range(1, 13)]


def tables(rng) -> dict:
    agents = []
    names: set[str] = set()
    for i in range(1, 31):
        name = person(rng)
        while name in names:
            name = person(rng)
        names.add(name)
        agents.append((i, name, TEAMS[i % 4], f"20{rng.randint(21, 25)}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}",
                       "Active" if i % 11 else "Left"))
    acd = {m: [] for m in MONTHS}
    forecast = []
    for d in days("2025-01-01", "2026-12-31"):
        month, per_day = f"{d.year}_{d.month:02d}", {}
        for queue, qname, limit in QUEUES:
            busy = (1.0, 1.3, 0.8, 0.4)[queue - 1] * (0.45 if d.weekday() >= 5 else 1.2 if d.weekday() == 0 else 1.0)
            busy *= 1.25 if d.month in (1, 11, 12) else 1.0
            calls = 0
            for slot in range(24):
                offered = 0 if rng.random() < 0.07 else max(0, int(rng.gauss(9 * busy * (1.4 if 4 <= slot <= 9 else 1), 3)))
                abandoned = sum(rng.random() < (0.10 if 4 <= slot <= 9 else 0.05) for _ in range(offered))
                short = sum(rng.random() < 0.3 for _ in range(abandoned))
                answered = offered - abandoned
                inside = sum(rng.random() < (0.62 if 4 <= slot <= 9 else 0.84) for _ in range(answered))
                talk = sum(rng.randint(90, 420) for _ in range(answered))
                hold = sum(rng.choice((0, 0, 0, 30, 60)) for _ in range(answered))
                wrap = sum(rng.randint(10, 90) for _ in range(answered))
                wait = sum(rng.randint(1, 70) for _ in range(answered))
                aht = (talk + hold + wrap) // answered if answered else 0
                acd[month].append((d.isoformat(), f"{8 + slot // 2:02d}:{30 * (slot % 2):02d}", queue, offered, answered,
                                   abandoned, short, inside, talk, hold, wrap, wait,
                                   round(100 * inside / offered, 1) if offered else 100.0, f"{aht // 60:02d}:{aht % 60:02d}"))
                calls += offered
            per_day[qname] = (max(0, int(calls * rng.uniform(0.8, 1.2))), rng.randint(280, 380), rng.randint(3, 12))
        for qname, (calls, aht, need) in per_day.items():
            forecast.append((d.isoformat(), qname, calls, aht, need))
        forecast.append((d.isoformat(), "TOTAL", sum(v[0] for v in per_day.values()),
                         sum(v[1] for v in per_day.values()) // 4, sum(v[2] for v in per_day.values())))
    intervals, schedules = [], []
    for d in days("2026-01-01", "2026-12-31"):
        for agent, _n, _t, _h, status in agents:
            if d.weekday() >= 5 and rng.random() < 0.75 or status == "Left" and d.month > 6:
                continue
            activity = rng.choices(("Work", "Training", "Leave", "Sick"), (88, 4, 5, 3))[0]
            start = rng.choice((8, 9, 10, 11))
            schedules.append((agent, d.isoformat(), f"{start:02d}:00", f"{start + 8:02d}:00", activity, 480))
            if activity != "Work":
                continue
            queues = (1 + agent % 4,) if agent % 3 else (1 + agent % 4, 1 + (agent + 1) % 4)
            for hour in range(start, start + 8):
                available = rng.randint(200, 900)
                for queue in queues:
                    handled = rng.randint(2, 9) if len(queues) == 1 else rng.randint(1, 4)
                    talk = handled * rng.randint(150, 300)
                    hold, wrap = handled * rng.randint(0, 30), handled * rng.randint(20, 60)
                    intervals.append((agent, d.isoformat(), hour, queue, handled, talk, hold, wrap, 3600,
                                      available // len(queues)))
    qa = []
    for i in range(1, 1801):
        called = f"2026-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"
        seconds = rng.randint(60, 900)
        qa.append((i, rng.randint(1, 30), called, called, rng.choice(("M. Stein", "L. Ortega", "J. Kamau")),
                   float(rng.randint(55, 100)), int(rng.random() < 0.06), f"{seconds // 60:02d}:{seconds % 60:02d}"))
    surveys = []
    for i in range(1, 9001):
        when = f"{rng.choice((2025, 2026))}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"
        queue = rng.randint(1, 4)
        good = (0.7, 0.55, 0.8, 0.5)[queue - 1]
        happy = rng.random() < good
        surveys.append((i, queue, rng.randint(1, 30), when, rng.randint(4, 5) if happy else rng.randint(1, 3),
                        rng.choice((9, 10, 8)) if happy else rng.randint(0, 8), "Yes" if happy or rng.random() < 0.3 else "No"))
    out = {"queues": ("queue_id INTEGER, queue_name TEXT, sl_seconds INTEGER", list(QUEUES)),
           "agents": ("agent_id INTEGER, agent_name TEXT, team TEXT, hired_on DATE, status TEXT", agents)}
    for month in MONTHS:
        out[f"acd_{month}"] = ("interval_date DATE, interval_start TEXT, queue_id INTEGER, offered INTEGER, answered INTEGER, "
                               "abandoned INTEGER, abandoned_short INTEGER, answered_in_sl INTEGER, talk_sec INTEGER, "
                               "hold_sec INTEGER, wrap_sec INTEGER, wait_sec INTEGER, sl_pct REAL, aht TEXT", acd[month])
    out["agent_queue_intervals"] = ("agent_id INTEGER, work_date DATE, hour INTEGER, queue_id INTEGER, handled INTEGER, "
                                    "talk_sec INTEGER, hold_sec INTEGER, wrap_sec INTEGER, staffed_sec INTEGER, "
                                    "available_sec INTEGER", intervals)
    out["schedules"] = ("agent_id INTEGER, work_date DATE, shift_start TEXT, shift_end TEXT, activity TEXT, "
                        "planned_minutes INTEGER", schedules)
    out["forecast"] = ("forecast_date DATE, queue_name TEXT, forecast_calls INTEGER, forecast_aht_sec INTEGER, "
                       "required_agents INTEGER", forecast)
    out["qa_forms"] = ("form_id INTEGER, agent_id INTEGER, call_date DATE, review_date DATE, evaluator TEXT, "
                       "score_pct REAL, critical_fail INTEGER, call_length TEXT", qa)
    out["surveys"] = ("survey_id INTEGER, queue_id INTEGER, agent_id INTEGER, answered_date DATE, csat INTEGER, nps INTEGER, "
                      "resolved TEXT", surveys)
    return out


def acd_sql(months: str, select: str, where: str = "1", tail: str = "") -> str:
    """`months`: "2026_11", "2026" or "all"."""
    used = [m for m in MONTHS if months == "all" or m.startswith(months)]
    union = " UNION ALL ".join(f"SELECT * FROM acd_{m}" for m in used)
    return f"SELECT {select} FROM ({union}) a JOIN queues u USING (queue_id) WHERE {where} {tail}"


def questions(t) -> list[dict]:
    names = {r["queue_id"]: r["queue_name"] for r in t["queues"]}
    who = {r["agent_id"]: r["agent_name"] for r in t["agents"]}
    team = {r["agent_id"]: r["team"] for r in t["agents"]}

    def A(months: str, queue: str = "", day: str = ""):  # noqa: N802
        return [r for m in MONTHS if months == "all" or m.startswith(months) for r in t[f"acd_{m}"]
                if (not queue or names[r["queue_id"]] == queue) and (not day or r["interval_date"] == day)]

    def sl(rows):
        return pct(total(rows, "answered_in_sl"), total(rows, "offered") - total(rows, "abandoned_short"))

    def abr(rows):
        short = total(rows, "abandoned_short")
        return pct(total(rows, "abandoned") - short, total(rows, "offered") - short)

    def aht(rows):
        return (total(rows, "talk_sec") + total(rows, "hold_sec") + total(rows, "wrap_sec")) / total(rows, "answered")

    def per_queue(rows, figure):
        return group(rows, lambda r: names[r["queue_id"]], figure)

    def I(prefix: str, agent: str = ""):  # noqa: N802,E743
        return [r for r in t["agent_queue_intervals"] if r["work_date"].startswith(prefix)
                and (not agent or who[r["agent_id"]] == agent)]

    def S(prefix: str, queue: str = ""):  # noqa: N802
        return [r for r in t["surveys"] if r["answered_date"].startswith(prefix)
                and (not queue or names[r["queue_id"]] == queue)]

    def F(prefix: str):  # noqa: N802
        return [r for r in t["qa_forms"] if r["call_date"].startswith(prefix)]

    def P(prefix: str, queue: str = ""):  # noqa: N802
        return [r for r in t["forecast"] if r["forecast_date"].startswith(prefix)
                and (r["queue_name"] == queue if queue else r["queue_name"] != "TOTAL")]

    def nps(rows):
        return pct(sum(r["nps"] >= 9 for r in rows), len(rows)) - pct(sum(r["nps"] <= 6 for r in rows), len(rows))

    def csat(rows):
        return pct(sum(r["csat"] >= 4 for r in rows), len(rows))

    SL = "100.0*SUM(answered_in_sl)/(SUM(offered)-SUM(abandoned_short))"
    ABR = "100.0*(SUM(abandoned)-SUM(abandoned_short))/(SUM(offered)-SUM(abandoned_short))"
    AHT = "1.0*(SUM(talk_sec)+SUM(hold_sec)+SUM(wrap_sec))/SUM(answered)"
    NPS = "100.0*SUM(nps>=9)/COUNT(*)-100.0*SUM(nps<=6)/COUNT(*)"
    CSAT = "100.0*SUM(csat>=4)/COUNT(*)"
    a1, a2 = who[1], who[2]
    out = [
        q("a01", "ops", "calls offered nov 2026", acd_sql("2026_11", "SUM(offered)"), lambda: total(A("2026_11"), "offered"), uses="offered"),
        q("a02", "ops", "and december?", acd_sql("2026_12", "SUM(offered)"), lambda: total(A("2026_12"), "offered"), after="a01", uses="offered"),
        q("a03", "ops", "just tech support", acd_sql("2026_12", "SUM(offered)", "queue_name='Tech Support'"), lambda: total(A("2026_12", "Tech Support"), "offered"), after="a02", uses="offered"),
        q("a04", "tl", "how many calls did billing answer in march 2026", acd_sql("2026_03", "SUM(answered)", "queue_name='Billing'"), lambda: total(A("2026_03", "Billing"), "answered"), uses="answered"),
        q("a05", "head", "total calls 2026", acd_sql("2026", "SUM(offered)"), lambda: total(A("2026"), "offered"), uses="offered"),
        q("a06", "head", "vs 2025?", acd_sql("2025", "SUM(offered)"), lambda: total(A("2025"), "offered"), after="a05", uses="offered"),
        q("a07", "rt", "abandoned calls 14 dec 2026", acd_sql("2026_12", "SUM(abandoned)", "interval_date='2026-12-14'"), lambda: total(A("2026_12", day="2026-12-14"), "abandoned"), uses="abandoned"),
        q("a08", "rt", "sl billing november 2026", acd_sql("2026_11", SL, "queue_name='Billing'"), lambda: sl(A("2026_11", "Billing")), uses="service level"),
        q("a09", "rt", "and sales", acd_sql("2026_11", SL, "queue_name='Sales'"), lambda: sl(A("2026_11", "Sales")), after="a08", uses="service level"),
        q("a10", "ops", "sl by queue oct 2026", acd_sql("2026_10", "queue_name, " + SL, tail="GROUP BY 1"), lambda: listed(per_queue(A("2026_10"), sl)), uses="service level"),
        q("a11", "ops", "which queue had the worst service level in 2026", acd_sql("2026", "queue_name, " + SL, tail="GROUP BY 1 ORDER BY 2 LIMIT 1"), lambda: top(per_queue(A("2026"), sl), lowest=True), uses="service level"),
        q("a12", "head", "whats our service level for dec 2026", acd_sql("2026_12", SL), lambda: sl(A("2026_12")), uses="service level"),
        q("a13", "rt", "abandon rate 2026", acd_sql("2026", ABR), lambda: abr(A("2026")), uses="abandon rate"),
        q("a14", "rt", "abandon % per queue november 26", acd_sql("2026_11", "queue_name, " + ABR, tail="GROUP BY 1"), lambda: listed(per_queue(A("2026_11"), abr)), uses="abandon rate"),
        q("a15", "rt", "aband rate tech support jan 2026", acd_sql("2026_01", ABR, "queue_name='Tech Support'"), lambda: abr(A("2026_01", "Tech Support")), uses="abandon rate"),
        q("a16", "wfm", "aht june 2026", acd_sql("2026_06", AHT), lambda: aht(A("2026_06")), uses="average handle time"),
        q("a17", "wfm", "aht per queue for q4 2026", acd_sql("2026_1", "queue_name, " + AHT, tail="GROUP BY 1"), lambda: listed(per_queue(A("2026_1"), aht)), uses="average handle time"),
        q("a18", "ops", "avg speed of answer sales 2026", acd_sql("2026", "1.0*SUM(wait_sec)/SUM(answered)", "queue_name='Sales'"), lambda: total(A("2026", "Sales"), "wait_sec") / total(A("2026", "Sales"), "answered"), uses="average speed of answer"),
        q("a19", "wfm", "busiest half hour in nov 2026 by calls offered", acd_sql("2026_11", "interval_start, SUM(offered)", tail="GROUP BY 1 ORDER BY 2 DESC LIMIT 1"), lambda: top(group(A("2026_11"), lambda r: r["interval_start"], lambda v: total(v, "offered"))), uses="offered"),
        q("a20", "wfm", "which day had most calls in december 2026", acd_sql("2026_12", "interval_date, SUM(offered)", tail="GROUP BY 1 ORDER BY 2 DESC LIMIT 1"), lambda: top(group(A("2026_12"), lambda r: r["interval_date"], lambda v: total(v, "offered"))), uses="offered"),
        q("a21", "ops", "calls per month 2026", acd_sql("2026", "substr(interval_date,1,7), SUM(offered)", tail="GROUP BY 1"), lambda: listed(group(A("2026"), lambda r: r["interval_date"][:7], lambda v: total(v, "offered"))), uses="offered"),
        q("a22", "wfm", "how many half hours had no calls in billing in may 2026", acd_sql("2026_05", "COUNT(*)", "offered=0 AND queue_name='Billing'"), lambda: sum(r["offered"] == 0 for r in A("2026_05", "Billing"))),
        q("a23", "tl", "how many calls did %s handle in nov 2026" % a1, f"SELECT SUM(handled) FROM agent_queue_intervals JOIN agents USING(agent_id) WHERE agent_name='{a1}' AND work_date LIKE '2026-11%'", lambda: total(I("2026-11", a1), "handled"), uses="answered"),
        q("a24", "tl", "same for %s" % a2, f"SELECT SUM(handled) FROM agent_queue_intervals JOIN agents USING(agent_id) WHERE agent_name='{a2}' AND work_date LIKE '2026-11%'", lambda: total(I("2026-11", a2), "handled"), after="a23", uses="answered"),
        q("a25", "tl", "who took most calls in october 2026", "SELECT agent_name, SUM(handled) FROM agent_queue_intervals JOIN agents USING(agent_id) WHERE work_date LIKE '2026-10%' GROUP BY agent_id ORDER BY 2 DESC LIMIT 1", lambda: top(group(I("2026-10"), lambda r: who[r["agent_id"]], lambda v: total(v, "handled"))), uses="answered"),
        q("a26", "wfm", "occupancy november 2026", "SELECT 100.0*SUM(talk_sec+hold_sec+wrap_sec)/SUM(talk_sec+hold_sec+wrap_sec+available_sec) FROM agent_queue_intervals WHERE work_date LIKE '2026-11%'", lambda: pct(sum(r["talk_sec"] + r["hold_sec"] + r["wrap_sec"] for r in I("2026-11")), sum(r["talk_sec"] + r["hold_sec"] + r["wrap_sec"] + r["available_sec"] for r in I("2026-11"))), uses="occupancy"),
        q("a27", "wfm", "how many staffed hours did we have in sept 2026", "SELECT COUNT(*)*1.0 FROM (SELECT DISTINCT agent_id, work_date, hour FROM agent_queue_intervals WHERE work_date LIKE '2026-09%')", lambda: float(len({(r["agent_id"], r["work_date"], r["hour"]) for r in I("2026-09")})), uses="staffed time"),
        q("a28", "wfm", "sick days in 2026", "SELECT COUNT(*) FROM schedules WHERE activity='Sick'", lambda: sum(r["activity"] == "Sick" for r in t["schedules"])),
        q("a29", "tl", "which month had the most of them", "SELECT substr(work_date,1,7), COUNT(*) FROM schedules WHERE activity='Sick' GROUP BY 1 ORDER BY 2 DESC LIMIT 1", lambda: top(group([r for r in t["schedules"] if r["activity"] == "Sick"], lambda r: r["work_date"][:7], len)), after="a28"),
        q("a30", "wfm", "how many people are scheduled to work on 15 dec 2026", "SELECT COUNT(DISTINCT agent_id) FROM schedules WHERE work_date='2026-12-15' AND activity='Work'", lambda: len({r["agent_id"] for r in t["schedules"] if r["work_date"] == "2026-12-15" and r["activity"] == "Work"})),
        q("a31", "wfm", "forecast calls for november 2026", "SELECT SUM(forecast_calls) FROM forecast WHERE queue_name<>'TOTAL' AND forecast_date LIKE '2026-11%'", lambda: total(P("2026-11"), "forecast_calls"), uses="forecast"),
        q("a32", "wfm", "and what actually came in?", acd_sql("2026_11", "SUM(offered)"), lambda: total(A("2026_11"), "offered"), after="a31", uses="offered"),
        q("a33", "wfm", "forecast vs actual billing 2026, how far off in percent", "SELECT 100.0*((SELECT SUM(forecast_calls) FROM forecast WHERE queue_name='Billing' AND forecast_date LIKE '2026%')-x.n)/x.n FROM (" + acd_sql("2026", "SUM(offered) n", "queue_name='Billing'") + ") x", lambda: pct(total(P("2026", "Billing"), "forecast_calls") - total(A("2026", "Billing"), "offered"), total(A("2026", "Billing"), "offered")), uses="forecast", doubt="'how far off' can also be the sum of daily absolute errors (WAPE); the set means forecast minus actual over actual"),
        q("a34", "wfm", "required agents on 3 november 2026 all queues", "SELECT SUM(required_agents) FROM forecast WHERE forecast_date='2026-11-03' AND queue_name<>'TOTAL'", lambda: total(P("2026-11-03"), "required_agents"), uses="forecast"),
        q("a35", "qa", "average quality score 2026", "SELECT AVG(score_pct) FROM qa_forms WHERE call_date LIKE '2026%'", lambda: total(F("2026"), "score_pct") / len(F("2026")), uses="quality score"),
        q("a36", "qa", "how many evaluations in nov 2026", "SELECT COUNT(*) FROM qa_forms WHERE call_date LIKE '2026-11%'", lambda: len(F("2026-11"))),
        q("a37", "qa", "critical fails by evaluator 2026", "SELECT evaluator, SUM(critical_fail) FROM qa_forms GROUP BY 1", lambda: listed(group(F("2026"), lambda r: r["evaluator"], lambda v: total(v, "critical_fail")))),
        q("a38", "qa", "score by team q4 2026", "SELECT team, AVG(score_pct) FROM qa_forms JOIN agents USING(agent_id) WHERE call_date>='2026-10-01' GROUP BY 1", lambda: listed(group(F("2026-1"), lambda r: team[r["agent_id"]], lambda v: total(v, "score_pct") / len(v))), uses="quality score"),
        q("a39", "head", "nps december 2026", f"SELECT {NPS} FROM surveys WHERE answered_date LIKE '2026-12%'", lambda: nps(S("2026-12")), uses="NPS"),
        q("a40", "head", "nps per queue 2026", f"SELECT queue_name, {NPS} FROM surveys JOIN queues USING(queue_id) WHERE answered_date LIKE '2026%' GROUP BY 1", lambda: listed(group(S("2026"), lambda r: names[r["queue_id"]], nps)), uses="NPS"),
        q("a41", "qa", "csat retention 2026", f"SELECT {CSAT} FROM surveys WHERE queue_id=4 AND answered_date LIKE '2026%'", lambda: csat(S("2026", "Retention")), uses="CSAT"),
        q("a42", "qa", "how many detractors in nov 2026", "SELECT COUNT(*) FROM surveys WHERE nps<=6 AND answered_date LIKE '2026-11%'", lambda: sum(r["nps"] <= 6 for r in S("2026-11")), uses="NPS"),
        no("a43", "head", "why did service level drop in december", "refuse", "a cause is not in the data"),
        no("a44", "wfm", "how many calls will we get in january 2027", "refuse", "no forecast for 2027 is stored; the app must not predict"),
        no("a45", "ops", "cost per call 2026", "refuse", "no cost anywhere"),
        no("a46", "tl", "how good were we last month", "ask", "which figure"),
        no("a47", "tl", "who is the best agent", "ask", "best by calls, quality, csat?"),
        no("a48", "wfm", "what is the adherence of my team", "refuse", "no real login or state times to compare with the schedule"),
        no("a49", "qa", "compare the queues", "ask", "which figure and period"),
        no("a50", "ops", "first call resolution from repeat calls 2026", "refuse", "no customer identity on the calls"),
    ]
    return out
