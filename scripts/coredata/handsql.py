"""Second calculation of many answers: plain SQL over the written tables, with a mapping written by hand.

It imports nothing of the generator. Works on SQLite (both files attached as y2024 / y2025) and on SQL Server
(three-part names). Every query returns whole numbers or texts; ratios are divided here.
"""
from __future__ import annotations

MONTHS = [(year, month) for year in (2024, 2025) for month in range(1, 13)]


def _member(dialect: str, year: int, month: int) -> str:
    ym = f"{year}-{month:02d}"
    table = f"calls_{year}_{month:02d}"
    name = f'y{year}."{table}"' if dialect == "sqlite" else f"[call_lab_{year}].[calls].[{table}]"
    if ym == "2024-07":
        wait = "CAST(NULL AS BIGINT)"
    elif ym <= "2024-05":
        wait = "wait_seconds"
    elif ym <= "2024-12":
        wait = "queue_delay_seconds"
    elif ym <= "2025-03":
        wait = "hold_before_answer_s"
    else:
        wait = "CAST(ROUND(wait_minutes * 60, 0) AS BIGINT)"
    service = ("CASE priority_code WHEN 'P' THEN 'priority' ELSE 'normal' END" if ym < "2024-07" else
               "CASE priority_code WHEN 'H' THEN 'priority' WHEN 'P' THEN 'overflow' ELSE 'normal' END")
    day = "call_date" if dialect == "sqlite" else "CONVERT(char(10), CAST(call_date AS date), 23)"
    survey = "CAST(NULL AS BIGINT)" if ym == "2024-08" else "survey_score"
    post = "CAST(NULL AS BIGINT)" if ym < "2024-04" else "post_call_work_seconds"
    keep = ""
    if month == 5:  # a later corrected delivery replaces the first one
        keep = (f" WHERE delivery_version = 'corrected' OR call_id NOT IN "
                f"(SELECT call_id FROM {name} WHERE delivery_version = 'corrected')")
    return (f"SELECT DISTINCT '{ym}' AS ym, {day} AS day, call_id, caller_id, {wait} AS wait_s, "
            f"CAST(talk_seconds AS BIGINT) AS talk_s, resolved, "
            f"CASE channel WHEN 'V' THEN 'voice' WHEN 'C' THEN 'chat' WHEN 'B' THEN 'callback' ELSE channel END AS channel, "
            f"{service} AS service, queue_id, agent_id, {survey} AS survey, {post} AS post_s FROM {name}{keep}")


def statement(dialect: str, select: str) -> str:
    view = " UNION ALL ".join(f"SELECT * FROM ({_member(dialect, y, m)}) AS t{y}{m:02d}" for y, m in MONTHS)
    lookup = 'y2024."{}"' if dialect == "sqlite" else "[call_lab_2024].[calls].[{}]"
    select = select.replace("{queues}", lookup.format("queue_directory")).replace("{agents}", lookup.format("agent_roster"))
    return f"WITH c AS ({view}) {select}"


def _between(first: str, last: str) -> str:
    return f"ym BETWEEN '{first}' AND '{last}'"


ALL = _between("2024-01", "2025-11")
Y24 = _between("2024-01", "2024-12")
QUEUED = "c JOIN {queues} AS q ON q.queue_id = c.queue_id"
TEAMED = "c JOIN {agents} AS a ON a.agent_id = c.agent_id"


def _count(where: str, source: str = "c") -> str:
    return f"SELECT COUNT(*) FROM {source} WHERE {where}"


def _sum(column: str, where: str) -> str:
    return f"SELECT SUM({column}) FROM c WHERE {where}"


def _ratio(column: str, where: str, source: str = "c") -> str:
    return f"SELECT SUM({column}), COUNT({column}) FROM {source} WHERE {where}"


def _pair(first: str, second: str, source: str = "c", extra: str = "1 = 1") -> str:
    return (f"SELECT SUM(CASE WHEN {first} THEN 1 ELSE 0 END), SUM(CASE WHEN {second} THEN 1 ELSE 0 END) "
            f"FROM {source} WHERE {extra}")


def one(rows):
    return rows[0][0]


def ratio(rows):
    return rows[0][0] / rows[0][1]


def pair(rows):
    return {"first": rows[0][0], "second": rows[0][1], "difference": rows[0][1] - rows[0][0]}


def pair_of_means(rows):
    first, second = rows[0][0] / rows[0][1], rows[0][2] / rows[0][3]
    return {"first": first, "second": second, "difference": second - first}


def months_top(rows):
    ordered = sorted(rows, key=lambda row: (-row[1], row[0]))[:5]
    return [{"month": row[0], "calls": row[1]} for row in ordered]


def name_top(rows):
    name, calls = max(((row[0], row[1]) for row in rows), key=lambda item: item[1])
    return {"name": name, "calls": calls}


def share_top(rows):
    name, share = max(((row[0], row[1] / row[2]) for row in rows), key=lambda item: item[1])
    return {"name": name, "share": share}


QUERIES = {
    "day_a": (_count("day = '2024-01-15'"), one),
    "day_b": (_count("day = '2024-10-21'"), one),
    "day_compare": (_pair("day = '2024-05-03'", "day = '2025-05-03'"), pair),
    "calls_complete": (_count(ALL), one),
    "calls_2024": (_count(Y24), one),
    "wait_2025": (_sum("wait_s", _between("2025-01", "2025-11")), one),
    "wait_h1_2024": (_sum("wait_s", _between("2024-01", "2024-06")), one),
    "wait_avg_since_aug": (_ratio("wait_s", _between("2024-08", "2025-11")), ratio),
    "wait_avg_may_2025": (_ratio("wait_s", "ym = '2025-05'"), ratio),
    "wait_may_2024": (_sum("wait_s", "ym = '2024-05'"), one),
    "talk_avg_q1": (_ratio("talk_s", _between("2024-01", "2024-03")), ratio),
    "talk_avg_all": (_ratio("talk_s", ALL), ratio),
    "callers_all": (f"SELECT COUNT(DISTINCT caller_id) FROM c WHERE {ALL}", one),
    "resolved_share": (_ratio("resolved", ALL), ratio),
    "top_months": (f"SELECT ym, COUNT(*) FROM c WHERE {ALL} GROUP BY ym", months_top),
    "jan_feb_2024": (_pair("ym = '2024-01'", "ym = '2024-02'"), pair),
    "talk_march": ("SELECT SUM(CASE WHEN ym = '2024-03' THEN talk_s END), COUNT(CASE WHEN ym = '2024-03' THEN 1 END), "
                   "SUM(CASE WHEN ym = '2025-03' THEN talk_s END), COUNT(CASE WHEN ym = '2025-03' THEN 1 END) FROM c",
                   pair_of_means),
    "priority_2024": (_count(f"service = 'priority' AND {Y24}"), one),
    "priority_later": (_count(f"service = 'priority' AND {_between('2024-07', '2025-11')}"), one),
    "overflow_h2": (_count(f"service = 'overflow' AND {_between('2024-07', '2024-12')}"), one),
    "queue_billing": (_count(f"q.queue_name = 'Billing' AND {Y24}", QUEUED), one),
    "queue_top": (f"SELECT q.queue_name, COUNT(*) FROM {QUEUED} WHERE {Y24} GROUP BY q.queue_name", name_top),
    "queue_wait": (_ratio("wait_s", f"q.queue_name = 'Technical Help' AND {_between('2025-01', '2025-06')}", QUEUED), ratio),
    "team_amber": (_count(f"a.team_name = 'Team Amber' AND {Y24}", TEAMED), one),
    "team_best": (f"SELECT a.team_name, SUM(resolved), COUNT(*) FROM {TEAMED} WHERE {_between('2025-01', '2025-11')} "
                  "GROUP BY a.team_name", share_top),
    "orders_q1": (_pair(_between("2024-01", "2024-03"), _between("2025-01", "2025-03"), QUEUED, "q.queue_name = 'Orders'"), pair),
    "voice_all": (_count(f"channel = 'voice' AND {ALL}"), one),
    "callback_share": (f"SELECT SUM(CASE WHEN channel = 'callback' THEN 1 ELSE 0 END), COUNT(*) FROM c WHERE {Y24}", ratio),
    "survey_2025": (_ratio("survey", _between("2025-01", "2025-11")), ratio),
    "post_work": (_sum("post_s", _between("2024-04", "2025-11")), one),
}
