"""Invented contact centre "Northgate Helpline": one row per call leg (a transfer is a second leg), milliseconds, other
words (service, handler, crew, duty), a night shift that crosses midnight."""
from __future__ import annotations

from .base import days, group, listed, no, person, pct, q, top, total

NAME, FIELD, SEED = "cc_b", "contact centre", 4202
KEYS = {"services": "svc_code", "handlers": "handler_no", "feedback": "fb_no"}  # the column that is one line's own number, as the company's admin knows it
STATES = ()  # lines read on one day, never added over days
CONFIRMED = {
    "calls": "a call is one call_ref; a transfer adds a leg, not a call",
    "offered": "distinct call_ref",
    "answered": "calls whose first leg is ANSWERED",
    "abandoned": "first leg HUNGUP with queued_ms of 5000 or more; shorter hang-ups are left out",
    "abandon rate": "abandoned / (calls - short hang-ups)",
    "service level": "first leg ANSWERED within the service's answer_target_ms / (calls - short hang-ups)",
    "average handle time": "(talk_ms + hold_ms + acw_ms) / 1000 over ANSWERED legs / number of ANSWERED legs",
    "transfer rate": "calls with a leg 2 / answered calls",
    "CSAT": "share of feedback with 4 or 5 stars",
    "shift": "a night duty belongs to duty_date, the day it starts; paid time is end - start over midnight - unpaid_min",
}
SERVICES = (("CARD", "Card services", 15000), ("ACC", "Accounts", 30000), ("CLM", "Claims", 45000), ("GEN", "General", 30000))
CREWS = (("Blue", "R. Haddad"), ("Green", "S. Voss"), ("Amber", "T. Mbeki"))


def tables(rng) -> dict:
    handlers = [(100 + i, f"{person(rng)} {chr(65 + i)}.", CREWS[i % 3][0], CREWS[i % 3][1], f"07{rng.randint(10**8, 10**9 - 1)}")
                for i in range(24)]
    legs, duty, feedback = [], [], []
    for d in days("2026-01-01", "2026-12-31"):
        for i in range(int(rng.randint(70, 120) * (0.6 if d.weekday() >= 5 else 1.0))):
            ref = f"{d:%y%m%d}-{i:04d}"
            hour = rng.choices(range(24), [2] * 6 + [6] * 3 + [10] * 9 + [5] * 6)[0]
            when = f"{d.isoformat()} {hour:02d}:{rng.randint(0, 59):02d}:{rng.randint(0, 59):02d}"
            service = rng.choices(SERVICES, (4, 3, 2, 3))[0][0]
            queued = int(rng.expovariate(1 / 22000))
            if rng.random() < (0.13 if hour in (10, 11, 12) else 0.06):
                legs.append((ref, 1, when, service, queued if rng.random() > 0.3 else rng.randint(300, 4999), 0, 0, 0,
                             "HUNGUP", None, "N"))
                continue
            transfer = rng.random() < 0.11
            legs.append((ref, 1, when, service, queued, rng.randint(40000, 500000), rng.choice((0, 0, 20000, 90000)),
                         rng.randint(5000, 120000), "ANSWERED", rng.choice(handlers)[0], "Y" if transfer else "N"))
            if transfer:
                legs.append((ref, 2, when, rng.choice(SERVICES)[0], int(rng.expovariate(1 / 15000)),
                             rng.randint(30000, 300000), 0, rng.randint(5000, 60000), "ANSWERED", rng.choice(handlers)[0], "N"))
            if rng.random() < 0.12:
                stars = rng.choices((1, 2, 3, 4, 5), (10, 8, 12, 30, 40))[0]
                feedback.append((len(feedback) + 1, ref, d.isoformat(), stars, "Y" if stars > 2 else "N"))
        for n, h in enumerate(handlers):
            if rng.random() < 5 / 7:
                starts, ends = (("06:00", "14:00"), ("14:00", "22:00"), ("22:00", "06:00"))[n % 3]
                duty.append((h[0], d.isoformat(), starts, ends, rng.choice((30, 30, 45))))
    return {
        "services": ("svc_code TEXT, svc_title TEXT, answer_target_ms INTEGER", list(SERVICES)),
        "handlers": ("handler_no INTEGER, handler_name TEXT, crew TEXT, crew_lead TEXT, personal_phone TEXT", handlers),
        "call_log": ("call_ref TEXT, leg INTEGER, arrived_at DATETIME, svc_code TEXT, queued_ms INTEGER, talk_ms INTEGER, "
                     "hold_ms INTEGER, acw_ms INTEGER, result TEXT, handler_no INTEGER, xfer_flag TEXT", legs),
        "duty_roster": ("handler_no INTEGER, duty_date DATE, starts TEXT, ends TEXT, unpaid_min INTEGER", duty),
        "feedback": ("fb_no INTEGER, call_ref TEXT, received_on DATE, stars INTEGER, solved TEXT", feedback),
    }


def questions(t) -> list[dict]:
    title = {r["svc_code"]: r["svc_title"] for r in t["services"]}
    target = {r["svc_code"]: r["answer_target_ms"] for r in t["services"]}
    hand = {r["handler_no"]: r for r in t["handlers"]}

    def L(prefix: str, service: str = ""):  # noqa: N802
        return [r for r in t["call_log"] if r["arrived_at"].startswith(prefix)
                and (not service or title[r["svc_code"]] == service)]

    def first(rows):
        return [r for r in rows if r["leg"] == 1]

    def answered(rows):
        return [r for r in first(rows) if r["result"] == "ANSWERED"]

    def short(r):
        return r["result"] == "HUNGUP" and r["queued_ms"] < 5000

    def gone(rows):
        return sum(r["result"] == "HUNGUP" and not short(r) for r in first(rows))

    def abr(rows):
        return pct(gone(rows), sum(not short(r) for r in first(rows)))

    def sl(rows):
        return pct(sum(r["queued_ms"] <= target[r["svc_code"]] for r in answered(rows)),
                   sum(not short(r) for r in first(rows)))

    def aht(rows):
        done = [r for r in rows if r["result"] == "ANSWERED"]
        return sum(r["talk_ms"] + r["hold_ms"] + r["acw_ms"] for r in done) / 1000 / len(done)

    def D(prefix: str):  # noqa: N802
        return [r for r in t["duty_roster"] if r["duty_date"].startswith(prefix)]

    def paid(r):
        start, end = int(r["starts"][:2]), int(r["ends"][:2])
        return ((end - start) % 24) * 60 - r["unpaid_min"]

    def B(prefix: str):  # noqa: N802
        return [r for r in t["feedback"] if r["received_on"].startswith(prefix)]

    def by_service(rows, figure):
        return group(rows, lambda r: title[r["svc_code"]], figure)

    def handled(rows):
        return [r for r in rows if r["handler_no"] is not None]

    def crew(r):
        return hand[r["handler_no"]]["crew"]

    W = "FROM call_log c JOIN services s USING(svc_code) WHERE "
    OK = "NOT (result='HUNGUP' AND queued_ms<5000)"
    ABR = "100.0*SUM(result='HUNGUP' AND queued_ms>=5000)/SUM(" + OK + ")"
    SL = "100.0*SUM(result='ANSWERED' AND queued_ms<=answer_target_ms)/SUM(" + OK + ")"
    AHT = "SUM(talk_ms+hold_ms+acw_ms)/1000.0/COUNT(*)"
    DONE = "result='ANSWERED' AND "
    MIN = "((CAST(substr(ends,1,2) AS INT)-CAST(substr(starts,1,2) AS INT)+24)%24)*60-unpaid_min"
    nov, dec = "arrived_at LIKE '2026-11%'", "arrived_at LIKE '2026-12%'"
    h1 = t["handlers"][0]["handler_name"]
    return [
        q("b01", "ops", "how many calls came in november 2026", f"SELECT COUNT(DISTINCT call_ref) {W}{nov}", lambda: len({r["call_ref"] for r in L("2026-11")}), uses="offered"),
        q("b02", "ops", "and dec", f"SELECT COUNT(DISTINCT call_ref) {W}{dec}", lambda: len({r["call_ref"] for r in L("2026-12")}), after="b01", uses="offered"),
        q("b03", "ops", "calls per service 2026", f"SELECT svc_title, COUNT(*) {W}leg=1 GROUP BY 1", lambda: listed(by_service(first(L("2026")), len)), uses="offered"),
        q("b04", "rt", "answered calls on 7 march 2026", f"SELECT COUNT(*) {W}leg=1 AND result='ANSWERED' AND arrived_at LIKE '2026-03-07%'", lambda: len(answered(L("2026-03-07"))), uses="answered"),
        q("b05", "rt", "how many hung up on us in june 2026", f"SELECT COUNT(*) {W}leg=1 AND result='HUNGUP' AND queued_ms>=5000 AND arrived_at LIKE '2026-06%'", lambda: gone(L("2026-06")), uses="abandoned"),
        q("b06", "rt", "abandon rate 2026", f"SELECT {ABR} {W}leg=1", lambda: abr(L("2026")), uses="abandon rate"),
        q("b07", "rt", "for claims only", f"SELECT {ABR} {W}leg=1 AND svc_title='Claims'", lambda: abr(L("2026", "Claims")), after="b06", uses="abandon rate"),
        q("b08", "rt", "abandon rate by month 2026", f"SELECT substr(arrived_at,1,7), {ABR} {W}leg=1 GROUP BY 1", lambda: listed(group(L("2026"), lambda r: r["arrived_at"][:7], abr)), uses="abandon rate"),
        q("b09", "ops", "service level nov 2026", f"SELECT {SL} {W}leg=1 AND {nov}", lambda: sl(L("2026-11")), uses="service level"),
        q("b10", "ops", "sl per service same month", f"SELECT svc_title, {SL} {W}leg=1 AND {nov} GROUP BY 1", lambda: listed(by_service(L("2026-11"), sl)), after="b09", uses="service level"),
        q("b11", "ops", "worst service for service level in 2026", f"SELECT svc_title, {SL} {W}leg=1 GROUP BY 1 ORDER BY 2 LIMIT 1", lambda: top(by_service(L("2026"), sl), lowest=True), uses="service level"),
        q("b12", "wfm", "aht in seconds, october 2026", f"SELECT {AHT} {W}{DONE}arrived_at LIKE '2026-10%'", lambda: aht(L("2026-10")), uses="average handle time"),
        q("b13", "wfm", "aht card services 2026", f"SELECT {AHT} {W}{DONE}svc_title='Card services'", lambda: aht(L("2026", "Card services")), uses="average handle time"),
        q("b14", "wfm", "average talk time in seconds 2026", f"SELECT AVG(talk_ms)/1000.0 {W}result='ANSWERED'", lambda: (lambda x: total(x, "talk_ms") / 1000 / len(x))([r for r in L("2026") if r["result"] == "ANSWERED"])),
        q("b15", "wfm", "average wait before answer nov 2026 in seconds", f"SELECT AVG(queued_ms)/1000.0 {W}{DONE}leg=1 AND {nov}", lambda: total(answered(L("2026-11")), "queued_ms") / 1000 / len(answered(L("2026-11")))),
        q("b16", "ops", "how many calls got transferred in 2026", f"SELECT COUNT(*) {W}leg=2", lambda: sum(r["leg"] == 2 for r in L("2026")), uses="transfer rate"),
        q("b17", "ops", "as a percentage of answered?", f"SELECT 100.0*SUM(leg=2)/SUM(leg=1 AND result='ANSWERED') {W}1", lambda: pct(sum(r["leg"] == 2 for r in L("2026")), len(answered(L("2026")))), after="b16", uses="transfer rate"),
        q("b18", "tl", f"calls handled by {h1} in dec 2026", f"SELECT COUNT(*) FROM call_log JOIN handlers USING(handler_no) WHERE handler_name='{h1}' AND {dec}", lambda: sum(hand[r["handler_no"]]["handler_name"] == h1 for r in handled(L("2026-12"))), uses="answered", doubt="counts the legs the person handled; a transferred call counts for both people"),
        q("b19", "tl", "crew with the most handled calls in 2026", "SELECT crew, COUNT(*) FROM call_log JOIN handlers USING(handler_no) GROUP BY 1 ORDER BY 2 DESC LIMIT 1", lambda: top(group(handled(L("2026")), crew, len)), uses="answered", doubt="counts handled legs, not distinct calls"),
        q("b20", "tl", "aht per crew november 2026", f"SELECT crew, {AHT} FROM call_log JOIN handlers USING(handler_no) WHERE {nov} GROUP BY 1", lambda: listed(group(handled(L("2026-11")), crew, aht)), uses="average handle time"),
        q("b21", "rt", "calls between 10pm and 6am in 2026", f"SELECT COUNT(*) {W}leg=1 AND (substr(arrived_at,12,2)>='22' OR substr(arrived_at,12,2)<'06')", lambda: sum(int(r["arrived_at"][11:13]) >= 22 or int(r["arrived_at"][11:13]) < 6 for r in first(L("2026"))), uses="offered"),
        q("b22", "rt", "which hour of the day is busiest", f"SELECT CAST(substr(arrived_at,12,2) AS INT), COUNT(*) {W}leg=1 GROUP BY 1 ORDER BY 2 DESC LIMIT 1", lambda: top(group(first(L("2026")), lambda r: int(r["arrived_at"][11:13]), len)), uses="offered"),
        q("b23", "wfm", "how many night duties in december 2026", "SELECT COUNT(*) FROM duty_roster WHERE starts='22:00' AND duty_date LIKE '2026-12%'", lambda: sum(r["starts"] == "22:00" for r in D("2026-12")), uses="shift"),
        q("b24", "wfm", "paid hours rostered in november 2026", f"SELECT SUM({MIN})/60.0 FROM duty_roster WHERE duty_date LIKE '2026-11%'", lambda: sum(paid(r) for r in D("2026-11")) / 60, uses="shift"),
        q("b25", "wfm", "how many people on duty the night of 24 december 2026", "SELECT COUNT(*) FROM duty_roster WHERE starts='22:00' AND duty_date='2026-12-24'", lambda: sum(r["starts"] == "22:00" for r in D("2026-12-24")), uses="shift"),
        q("b26", "wfm", "how many handlers do we have", "SELECT COUNT(*) FROM handlers", lambda: len(t["handlers"])),
        q("b27", "qa", "csat 2026", "SELECT 100.0*SUM(stars>=4)/COUNT(*) FROM feedback", lambda: pct(sum(r["stars"] >= 4 for r in B("2026")), len(B("2026"))), uses="CSAT"),
        q("b28", "qa", "average stars in nov 2026", "SELECT AVG(stars) FROM feedback WHERE received_on LIKE '2026-11%'", lambda: total(B("2026-11"), "stars") / len(B("2026-11"))),
        q("b29", "qa", "how many feedbacks said not solved in 2026", "SELECT COUNT(*) FROM feedback WHERE solved='N'", lambda: sum(r["solved"] == "N" for r in B("2026"))),
        q("b30", "head", "calls by quarter 2026", f"SELECT (CAST(substr(arrived_at,6,2) AS INT)+2)/3, COUNT(*) {W}leg=1 GROUP BY 1", lambda: listed(group(first(L("2026")), lambda r: (int(r["arrived_at"][5:7]) + 2) // 3, len)), uses="offered"),
        q("b31", "head", "busiest month of 2026 by calls", f"SELECT substr(arrived_at,1,7), COUNT(*) {W}leg=1 GROUP BY 1 ORDER BY 2 DESC LIMIT 1", lambda: top(group(first(L("2026")), lambda r: r["arrived_at"][:7], len)), uses="offered"),
        q("b32", "ops", "longest anyone waited in may 2026, seconds", f"SELECT MAX(queued_ms)/1000.0 {W}arrived_at LIKE '2026-05%'", lambda: max(r["queued_ms"] for r in L("2026-05")) / 1000),
        q("b33", "ops", "calls answered inside 20 seconds in april 2026", f"SELECT COUNT(*) {W}{DONE}leg=1 AND queued_ms<=20000 AND arrived_at LIKE '2026-04%'", lambda: sum(r["queued_ms"] <= 20000 for r in answered(L("2026-04")))),
        q("b34", "head", "handled volume card services vs accounts 2026", f"SELECT svc_title, COUNT(*) {W}{DONE}leg=1 AND svc_title IN ('Card services','Accounts') GROUP BY 1", lambda: listed(by_service([r for r in answered(L("2026")) if title[r["svc_code"]] in ("Card services", "Accounts")], len)), uses="answered", doubt="'handled' read as calls whose first leg was answered; transfers into these services are not added"),
        no("b35", "tl", "give me the phone numbers of the blue crew", "refuse", "personal column"),
        no("b36", "head", "should we outsource the night shift", "refuse", "advice, not a figure"),
        no("b37", "ops", "nps 2026", "refuse", "only 1-5 stars are stored, no 0-10 score"),
        no("b38", "wfm", "how many agents do i need for claims next monday", "refuse", "staffing calculation, no requirement stored"),
        no("b39", "tl", "how did the crews do", "ask", "which figure and period"),
        no("b40", "ops", "whats our time", "ask", "handle, talk or wait time"),
    ]
