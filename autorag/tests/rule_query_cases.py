"""Invented report queries over three topics, with the expected verdict written by hand. Invented data only.

Every case: (kind of query, "ok" or the reason code of the first figure that has no form, T-SQL). "-" means the query
gives no figure at all. All figures of an "ok" case must have a form.
"""
from __future__ import annotations

from string import Template

# table and column names per topic: a contact centre, a bike rental, a test laboratory
TOPICS = {
    "contact": dict(F="calls", P="queues", C="call_events", fid="call_id", pid="queue_id", at="offered_at",
                    end="closed_at", wait="answer_seconds", dur="talk_seconds", flag="is_answered", st="outcome",
                    s1="answered", s2="abandoned", cost="cost", who="agent_code", pname="queue_name", region="site",
                    r1="North", cfk="call_id", cid="event_id", kind="event_kind", k1="transfer", amt="hold_seconds"),
    "rental": dict(F="rentals", P="stations", C="rental_charges", fid="rental_id", pid="station_id", at="started_at",
                   end="returned_at", wait="unlock_seconds", dur="ride_minutes", flag="is_completed", st="status",
                   s1="completed", s2="cancelled", cost="fare", who="bike_code", pname="station_name", region="zone",
                   r1="Harbour", cfk="rental_id", cid="charge_id", kind="charge_kind", k1="late_fee", amt="charge_cents"),
    "laboratory": dict(F="samples", P="instruments", C="sample_tests", fid="sample_id", pid="instrument_id",
                       at="received_at", end="reported_at", wait="queue_hours", dur="run_minutes", flag="is_passed",
                       st="verdict", s1="passed", s2="rejected", cost="price", who="technician", pname="instrument_name",
                       region="building", r1="East", cfk="sample_id", cid="test_id", kind="test_kind", k1="repeat",
                       amt="reading"),
}

_JAN = "$at >= '2026-01-01' AND $at < '2026-02-01'"

CASES: list[tuple[str, str, str]] = [
    # plain figures
    ("plain", "ok", "SELECT COUNT(*) AS n FROM $F"),
    ("plain", "ok", "SELECT COUNT(1) AS n FROM $F WHERE $flag = 1"),
    ("plain", "ok", "SELECT COUNT($end) AS n FROM $F"),
    ("plain", "ok", "SELECT SUM($dur) AS total, AVG($dur) AS mean, MIN($dur) AS low, MAX($dur) AS high FROM $F"),
    ("plain", "ok", "SELECT AVG($cost) AS mean_cost FROM $F WHERE $st = '$s1'"),
    ("plain", "ok", "SELECT AVG(CAST($dur AS float)) AS mean_exact FROM $F"),
    ("plain", "ok", "SELECT SUM($cost) AS total FROM $F WHERE $cost > 1000000"),
    ("plain", "ok", "SELECT COUNT(*) AS n FROM $F WITH (NOLOCK) WHERE $st <> '$s2'"),
    ("plain", "ok", "SELECT COUNT(*) AS n FROM $F WHERE $st IN ('$s1', '$s2') AND $wait IS NOT NULL"),
    ("plain", "ok", "SELECT COUNT(*) AS n FROM $F WHERE $st NOT IN ('$s2') AND ($flag = 1 OR $dur > 30)"),
    ("plain", "ok", "SELECT COUNT(*) AS n FROM $F WHERE $end IS NULL"),
    ("plain", "ok", "SELECT COUNT(*) AS n FROM $F WHERE $wait BETWEEN 5 AND 20"),
    ("plain", "ok", "SELECT COUNT(*) AS n FROM $F WHERE $who LIKE 'A%'"),
    ("plain", "ok", "SELECT COUNT(*) AS n FROM $F WHERE ISNULL($wait, 0) <= 20"),
    ("plain", "ok", "SELECT SUM($dur) AS total FROM $F WHERE 20 >= $wait"),
    ("plain", "ok", "SELECT ISNULL(SUM($cost), 0) AS total FROM $F WHERE $cost > 1000000"),
    ("plain", "ok", "SELECT SUM(ISNULL($cost, 0)) AS total FROM $F WHERE $flag = 0"),
    ("plain", "ok", "SELECT ROUND(AVG($cost), 1) AS mean_cost FROM $F"),
    ("plain", "ok", "SELECT SUM($dur) / 60.0 AS in_larger_unit FROM $F"),
    ("plain", "ok", "SELECT SUM($dur) / 60 AS whole_units FROM $F"),
    ("plain", "ok", "SELECT SUM($wait * $dur) AS weighted FROM $F"),
    # counting each thing once
    ("distinct", "ok", "SELECT COUNT(DISTINCT $who) AS n FROM $F"),
    ("distinct", "ok", "SELECT COUNT(DISTINCT $pid) AS n FROM $F WHERE $flag = 1"),
    ("distinct", "ok", "SELECT COUNT(DISTINCT CASE WHEN $st = '$s1' THEN $who END) AS n FROM $F"),
    ("distinct", "distinct_sum_or_average", "SELECT SUM(DISTINCT $dur) AS total FROM $F"),
    ("distinct", "select_distinct", "SELECT DISTINCT COUNT(*) AS n FROM $F GROUP BY $st"),
    # groups and periods
    ("group", "ok", "SELECT $st, COUNT(*) AS n FROM $F GROUP BY $st"),
    ("group", "ok", "SELECT COUNT(*) AS n FROM $F GROUP BY $pid"),
    ("group", "ok", "SELECT YEAR($at) AS y, MONTH($at) AS m, SUM($cost) AS total FROM $F GROUP BY YEAR($at), MONTH($at)"),
    ("group", "ok", "SELECT CAST($at AS date) AS d, COUNT(*) AS n FROM $F GROUP BY CAST($at AS date)"),
    ("group", "ok", "SELECT CONVERT(date, $at) AS d, COUNT(*) AS n FROM $F GROUP BY CONVERT(date, $at) ORDER BY d"),
    ("group", "ok", "SELECT $st, $flag, AVG($dur) AS mean FROM $F GROUP BY $st, $flag"),
    ("group", "group_expression", "SELECT $wait / 10 AS band, COUNT(*) AS n FROM $F GROUP BY $wait / 10"),
    ("group", "group_totals", "SELECT $st, COUNT(*) AS n FROM $F GROUP BY ROLLUP($st)"),
    # date limits
    ("date", "ok", "SELECT COUNT(*) AS n FROM $F WHERE " + _JAN),
    ("date", "ok", "SELECT COUNT(*) AS n FROM $F WHERE $at BETWEEN '2026-01-01' AND '2026-01-31'"),
    ("date", "ok", "SELECT COUNT(*) AS n FROM $F WHERE $at = '2026-01-01'"),
    ("date", "ok", "SELECT COUNT(*) AS n FROM $F WHERE CAST($at AS date) = '2026-01-31'"),
    ("date", "ok", "SELECT COUNT(*) AS n FROM $F WHERE CAST($at AS date) BETWEEN '2026-01-01' AND '2026-01-31'"),
    ("date", "ok", "SELECT SUM($cost) AS total FROM $F WHERE YEAR($at) = 2026 AND MONTH($at) = 2"),
    ("date", "ok", "SELECT COUNT(*) AS n FROM $F WHERE DATEDIFF(second, $at, $end) <= 600"),
    ("date", "ok", "SELECT COUNT(*) AS n FROM $F WHERE DATEDIFF(day, $at, $end) > 0"),
    ("date", "condition_function", "SELECT COUNT(*) AS n FROM $F WHERE $at >= DATEADD(day, -7, $end)"),
    ("date", "condition_between_columns", "SELECT COUNT(*) AS n FROM $F WHERE $end > $at"),
    # values the report fills in
    ("parameter", "value_missing", "SELECT COUNT(*) AS n FROM $F WHERE $at >= @from AND $at < @to"),
    ("parameter", "value_missing", "DECLARE @limit int = 20; SELECT COUNT(*) AS n FROM $F WHERE $wait <= @limit"),
    ("parameter", "value_missing", "SELECT SUM($cost) AS total FROM $F WHERE $pid = {{parameter:station}}"),
    ("parameter", "value_missing", "SELECT COUNT(*) AS n FROM $F WHERE $at >= {{cell:B2}}"),
    ("parameter", "value_missing", "SELECT COUNT(*) AS n FROM $F WHERE $at < GETDATE()"),
    # CASE inside sums and counts
    ("case", "ok", "SELECT SUM(CASE WHEN $st = '$s1' THEN 1 ELSE 0 END) AS n FROM $F"),
    ("case", "ok", "SELECT SUM(CASE WHEN $st = '$s1' THEN 1 END) AS n FROM $F"),
    ("case", "ok", "SELECT SUM(CASE WHEN $st = 'nothing' THEN 1 ELSE 0 END) AS n FROM $F GROUP BY $pid"),
    ("case", "ok", "SELECT SUM(CASE WHEN $st = 'nothing' THEN 1 END) AS n FROM $F GROUP BY $pid"),
    ("case", "ok", "SELECT $pid, SUM(CASE WHEN $st = '$s1' THEN $cost ELSE 0 END) AS total FROM $F GROUP BY $pid"),
    ("case", "ok", "SELECT $pid, SUM(CASE WHEN $st = '$s1' THEN $cost END) AS total FROM $F GROUP BY $pid"),
    ("case", "ok", "SELECT $st, SUM(CASE WHEN $flag = 1 THEN $dur ELSE 0 END) AS total FROM $F GROUP BY $st"),
    ("case", "ok", "SELECT SUM(CASE WHEN $flag = 1 THEN $cost ELSE 0 END) AS total FROM $F WHERE $cost > 1000000"),
    ("case", "ok", "SELECT $pid, SUM(CASE WHEN $flag = 1 THEN ISNULL($cost, 0) ELSE 0 END) AS total FROM $F GROUP BY $pid"),
    ("case", "ok", "SELECT COUNT(CASE WHEN $wait <= 20 THEN 1 END) AS n FROM $F"),
    ("case", "ok", "SELECT COUNT(CASE WHEN $st = '$s1' THEN $end END) AS n FROM $F"),
    ("case", "ok", "SELECT SUM(IIF($wait <= 20, 1, 0)) AS n FROM $F"),
    ("case", "ok", "SELECT SUM(CASE $st WHEN '$s2' THEN 1 ELSE 0 END) AS n FROM $F"),
    ("case", "ok", "SELECT AVG(CASE WHEN $flag = 1 THEN $dur END) AS mean FROM $F"),
    ("case", "ok", "SELECT MAX(CASE WHEN $flag = 1 THEN $dur END) AS high FROM $F"),
    ("case", "ok", "SELECT AVG(CASE WHEN $wait <= 20 THEN 1.0 ELSE 0 END) AS share FROM $F"),
    ("case", "ok", "SELECT AVG(CASE WHEN $wait <= 20 THEN 100.0 ELSE 0 END) AS share FROM $F GROUP BY $pid"),
    ("case", "ok", "SELECT AVG(CASE WHEN $wait <= 20 THEN 1 ELSE 0 END) AS cut_share FROM $F"),
    ("case", "count_else_nonnull_counts_all_rows", "SELECT COUNT(CASE WHEN $st = '$s1' THEN 1 ELSE 0 END) AS n FROM $F"),
    ("case", "avg_else_zero_changes_denominator", "SELECT AVG(CASE WHEN $flag = 1 THEN $dur ELSE 0 END) AS mean FROM $F"),
    ("case", "case_nonnull_else_contributes", "SELECT SUM(CASE WHEN $flag = 1 THEN 1 ELSE 2 END) AS n FROM $F"),
    ("case", "case_several_branches", "SELECT SUM(CASE WHEN $wait <= 10 THEN 1 WHEN $wait <= 20 THEN 1 ELSE 0 END) AS n FROM $F"),
    # ratios (the service-level kind)
    ("ratio", "ok", "SELECT SUM(CASE WHEN $st = '$s1' AND $wait <= 20 THEN 1 ELSE 0 END) * 100.0 / NULLIF(COUNT(*), 0) AS level FROM $F"),
    ("ratio", "ok", "SELECT $pid, 100.0 * SUM(CASE WHEN $st = '$s1' AND $wait <= 20 THEN 1 ELSE 0 END) / COUNT(*) AS level FROM $F GROUP BY $pid"),
    ("ratio", "ok", "SELECT CAST(SUM(CASE WHEN $st = '$s1' THEN 1 ELSE 0 END) AS float) / COUNT(*) AS level FROM $F"),
    ("ratio", "ok", "SELECT COUNT(CASE WHEN $wait <= 20 THEN 1 END) / COUNT(*) AS cut_level FROM $F"),
    ("ratio", "ok", "SELECT SUM(CASE WHEN $flag = 1 THEN 1 ELSE 0 END) * 100 / COUNT(*) AS whole_percent FROM $F GROUP BY $st"),
    ("ratio", "ok", "SELECT SUM(CASE WHEN $flag = 1 THEN 1 ELSE 0 END) / COUNT(*) * 100 AS early_cut FROM $F GROUP BY $pid"),
    ("ratio", "ok", "SELECT ROUND(100.0 * COUNT(CASE WHEN $st = '$s2' THEN 1 END) / NULLIF(COUNT($end), 0), 2) AS part FROM $F"),
    ("ratio", "ok", "SELECT $st, SUM($cost) / NULLIF(SUM(CASE WHEN $flag = 1 THEN 1 ELSE 0 END), 0) AS per_one FROM $F GROUP BY $st"),
    ("ratio", "ok", "SELECT ISNULL(SUM($cost) / NULLIF(COUNT(CASE WHEN $st = 'nothing' THEN 1 END), 0), 0) AS per_one FROM $F"),
    # the report itself fails here: one group has no matching row, and nothing guards the divisor
    ("ratio", "ok", "SELECT $pid, SUM($dur) / SUM(CASE WHEN $st = '$s1' THEN 1 ELSE 0 END) AS mean_cut FROM $F GROUP BY $pid"),
    ("ratio", "ok", "SELECT $pid, SUM($dur) / SUM(CASE WHEN $st = '$s1' THEN 1 ELSE 0 END) AS mean_cut FROM $F WHERE $pid IN (1, 2) GROUP BY $pid"),
    ("ratio", "ok", "SELECT SUM($dur) * 1.0 / SUM($wait) AS per_second FROM $F"),
    ("ratio", "ok", "SELECT CAST(COUNT(CASE WHEN $flag = 1 THEN 1 END) AS decimal(10, 2)) / NULLIF(COUNT(*), 0) AS part FROM $F"),
    ("ratio", "ok", "SELECT MONTH($at) AS m, 100.0 * SUM(CASE WHEN $st = '$s1' AND $wait <= 20 THEN 1 ELSE 0 END) / NULLIF(COUNT(*), 0) AS level FROM $F WHERE YEAR($at) = 2026 GROUP BY MONTH($at)"),
    ("ratio", "arithmetic_between_figures", "SELECT (SUM($dur) + SUM($wait)) / COUNT(*) AS both FROM $F"),
    ("ratio", "case_around_figures", "SELECT CASE WHEN COUNT(*) = 0 THEN 0 ELSE SUM($dur) / COUNT(*) END AS guarded FROM $F"),
    ("ratio", "arithmetic_between_figures", "SELECT COUNT(*) * 100.0 / (SUM($dur) + 1) AS odd FROM $F"),
    # joins
    ("join", "ok", "SELECT p.$pname, COUNT(*) AS n FROM $F f JOIN $P p ON p.id = f.$pid GROUP BY p.$pname"),
    ("join", "ok", "SELECT COUNT(*) AS n FROM $F f INNER JOIN $P p ON f.$pid = p.id WHERE p.$region = '$r1'"),
    ("join", "ok", "SELECT p.$region, SUM(f.$cost) AS total FROM $F f LEFT JOIN $P p ON p.id = f.$pid GROUP BY p.$region"),
    ("join", "ok", "SELECT COUNT(*) AS n FROM $F f LEFT JOIN $P p ON p.id = f.$pid WHERE p.$region = '$r1'"),
    ("join", "ok", "SELECT COUNT(*) AS n FROM $F f LEFT JOIN $P p ON p.id = f.$pid AND p.$region = '$r1'"),
    ("join", "figure_of_a_repeated_row", "SELECT COUNT(p.id) AS n FROM $F f LEFT JOIN $P p ON p.id = f.$pid AND p.$region = '$r1'"),
    ("join", "figure_of_a_repeated_row", "SELECT COUNT(p.id) AS n, SUM(p.sort_no) AS s FROM $F f JOIN $P p ON p.id = f.$pid"),
    ("join", "ok", "SELECT COUNT(*) AS n FROM $F f JOIN $C c ON c.$cfk = f.$fid"),
    ("join", "ok", "SELECT SUM(c.$amt) AS total FROM $F f JOIN $C c ON c.$cfk = f.$fid WHERE f.$flag = 1"),
    ("join", "ok", "SELECT COUNT(DISTINCT f.$fid) AS n FROM $F f JOIN $C c ON c.$cfk = f.$fid AND c.$kind = '$k1'"),
    ("join", "ok", "SELECT p.$pname, SUM(c.$amt) AS total FROM $C c JOIN $F f ON f.$fid = c.$cfk JOIN $P p ON p.id = f.$pid GROUP BY p.$pname"),
    ("join multiplies", "figure_of_a_repeated_row", "SELECT SUM(f.$cost) AS total FROM $F f JOIN $C c ON c.$cfk = f.$fid"),
    ("join multiplies", "join_can_multiply_rows", "SELECT COUNT(*) AS n FROM $F f LEFT JOIN $C c ON c.$cfk = f.$fid"),
    ("join multiplies", "join_can_multiply_rows", "SELECT COUNT(*) AS n FROM $F f JOIN $F g ON g.$who = f.$who"),
    ("join multiplies", "join_can_multiply_rows", "SELECT COUNT(*) AS n FROM $P p JOIN $F f ON f.$pid = p.id JOIN $F g ON g.$pid = p.id"),
    ("join", "join_kind", "SELECT COUNT(*) AS n FROM $F f RIGHT JOIN $P p ON p.id = f.$pid"),
    ("join", "join_kind", "SELECT COUNT(*) AS n FROM $F f FULL OUTER JOIN $P p ON p.id = f.$pid"),
    ("join", "join_condition_on_kept_side", "SELECT COUNT(*) AS n FROM $F f LEFT JOIN $P p ON p.id = f.$pid AND f.$flag = 1"),
    ("join", "join_kind", "SELECT COUNT(*) AS n FROM $F f CROSS JOIN $P p"),
    ("join", "join_without_columns", "SELECT COUNT(*) AS n FROM $F, $P"),
    # steps
    ("cte", "ok", "WITH base AS (SELECT * FROM $F WHERE $flag = 1) SELECT COUNT(*) AS n FROM base"),
    ("cte", "ok", "WITH base AS (SELECT $pid AS k, $dur AS d, CASE WHEN $wait <= 20 THEN 1 ELSE 0 END AS quick FROM $F) "
                  "SELECT k, SUM(quick) * 100.0 / COUNT(*) AS level, SUM(d) AS total FROM base GROUP BY k"),
    ("cte", "ok", ";WITH j AS (SELECT f.$fid, f.$st AS s, p.$region AS r FROM $F f JOIN $P p ON p.id = f.$pid WHERE p.$region = '$r1'), "
                  "k AS (SELECT s FROM j WHERE s <> '$s2') SELECT COUNT(*) AS n FROM k"),
    ("cte", "ok", "WITH quick AS (SELECT $fid, $pid FROM $F WHERE $wait <= 20) "
                  "SELECT p.$pname, COUNT(*) AS n FROM quick q JOIN $P p ON p.id = q.$pid GROUP BY p.$pname"),
    ("sub-query", "ok", "SELECT COUNT(*) AS n FROM (SELECT $fid FROM $F WHERE $st = '$s1') AS x"),
    ("sub-query", "ok", "SELECT SUM(x.d) AS total FROM (SELECT $dur AS d, $flag AS g FROM $F WHERE $wait > 10) x WHERE x.g = 1"),
    ("sub-query", "sub_query_condition", "SELECT COUNT(*) AS n FROM $F WHERE $pid IN (SELECT id FROM $P WHERE $region = '$r1')"),
    ("sub-query", "sub_query_condition", "SELECT COUNT(*) AS n FROM $F f WHERE EXISTS (SELECT 1 FROM $C c WHERE c.$cfk = f.$fid)"),
    ("sub-query", "sub_query_figure", "SELECT (SELECT COUNT(*) FROM $F WHERE $flag = 1) * 100.0 / (SELECT COUNT(*) FROM $F) AS level"),
    ("cte", "step_groups", "WITH per AS (SELECT $pid AS k, COUNT(*) AS n FROM $F GROUP BY $pid) SELECT AVG(n) AS mean FROM per"),
    ("cte", "step_window", "WITH r AS (SELECT $fid, ROW_NUMBER() OVER (PARTITION BY $who ORDER BY $at) AS rn FROM $F) SELECT COUNT(*) AS n FROM r WHERE rn = 1"),
    ("cte", "step_row_limit", "WITH t AS (SELECT TOP 10 $dur FROM $F ORDER BY $dur DESC) SELECT SUM($dur) AS total FROM t"),
    ("cte", "step_distinct", "WITH d AS (SELECT DISTINCT $who FROM $F) SELECT COUNT(*) AS n FROM d"),
    ("temp table", "ok", "SET NOCOUNT ON; SELECT $fid, $dur, $st INTO #t FROM $F WHERE " + _JAN + "; "
                         "SELECT $st, SUM($dur) AS total FROM #t GROUP BY $st; DROP TABLE #t"),
    ("temp table", "ok", "SET NOCOUNT ON; SELECT $fid, $wait INTO #a FROM $F; SELECT $fid INTO #b FROM #a WHERE $wait <= 20; "
                         "SELECT COUNT(*) AS n FROM #b"),
    ("temp table", "step_groups", "SET NOCOUNT ON; SELECT $pid AS k, COUNT(*) AS n INTO #g FROM $F GROUP BY $pid; SELECT MAX(n) AS high FROM #g"),
    ("temp table", "other_statement", "SET NOCOUNT ON; SELECT $fid, $flag INTO #t FROM $F; DELETE FROM #t WHERE $flag = 0; SELECT COUNT(*) AS n FROM #t"),
    ("temp table", "temp_table_not_made_here", "SELECT COUNT(*) AS n FROM #made_elsewhere"),
    # union, having, top, window
    ("union", "union_result", "SELECT COUNT(*) AS n FROM $F WHERE $flag = 1 UNION ALL SELECT COUNT(*) AS n FROM $F WHERE $flag = 0"),
    ("union", "step_union", "WITH u AS (SELECT $dur FROM $F WHERE $flag = 1 UNION ALL SELECT $dur FROM $F WHERE $flag = 0) SELECT SUM($dur) AS total FROM u"),
    ("having", "having_not_in_notation", "SELECT $pid, COUNT(*) AS n FROM $F GROUP BY $pid HAVING COUNT(*) > 40"),
    ("having", "having_not_in_notation", "SELECT $st, SUM($cost) AS total FROM $F GROUP BY $st HAVING AVG($dur) > 10"),
    ("top", "row_limit", "SELECT TOP 3 $pid, COUNT(*) AS n FROM $F GROUP BY $pid ORDER BY n DESC"),
    ("top", "row_limit", "SELECT TOP (1) WITH TIES $pid, SUM($cost) AS total FROM $F GROUP BY $pid ORDER BY total DESC"),
    ("top", "row_limit", "SELECT $pid, COUNT(*) AS n FROM $F GROUP BY $pid ORDER BY n DESC OFFSET 0 ROWS FETCH NEXT 2 ROWS ONLY"),
    ("window", "window_function", "SELECT $pid, COUNT(*) * 100.0 / SUM(COUNT(*)) OVER () AS part FROM $F GROUP BY $pid"),
    ("window", "window_function", "SELECT $fid, SUM($cost) OVER (PARTITION BY $pid ORDER BY $at) AS running FROM $F"),
    ("list", "-", "SELECT $fid, $st, $dur FROM $F WHERE $flag = 1"),
    ("other", "other_statement", "UPDATE $F SET $flag = 0; SELECT COUNT(*) AS n FROM $F"),
    ("other", "figure_function", "SELECT STDEV($dur) AS spread FROM $F"),
    # the other ways reports write the same things
    ("plain", "ok", "SELECT n = COUNT(*), total = SUM($cost) FROM dbo.$F"),
    ("plain", "ok", "SELECT COUNT(*) n FROM [dbo].[$F] AS [f] WHERE [f].[$st] = N'$s1'"),
    ("join", "ok", "SELECT $P.$pname, COUNT(*) AS n FROM $F JOIN $P ON $P.id = $F.$pid GROUP BY $P.$pname"),
    ("date", "ok", "SELECT COUNT(*) AS n FROM $F WHERE $at >= '20260101' AND $at < '20260201'"),
    ("plain", "ok", "SELECT COUNT(*) AS n FROM $F WHERE $wait NOT BETWEEN 5 AND 20"),
    ("plain", "ok", "SELECT COUNT(*) AS n FROM $F WHERE $who NOT LIKE 'A%' AND $st != 'other'"),
    ("plain", "ok", "SELECT COUNT(*) AS n FROM $F WHERE ISNULL($st, '') = ''"),
    ("plain", "condition_function", "SELECT COUNT(*) AS n FROM $F WHERE ISNULL($st, 'not_known_at_all_long_text') = 'other'"),
    ("plain", "condition_function", "SELECT COUNT(*) AS n FROM $F WHERE ISNULL($wait, 20.5) <= 20"),
    ("plain", "condition_not", "SELECT COUNT(*) AS n FROM $F WHERE NOT ($st = '$s1')"),
    ("plain", "comparison_with_null", "SELECT COUNT(*) AS n FROM $F WHERE $st = NULL"),
    ("date", "condition_function", "SELECT COUNT(*) AS n FROM $F WHERE TRY_CAST($at AS date) = '2026-01-31'"),
    ("date", "condition_function", "SELECT COUNT(*) AS n FROM $F WHERE CONVERT(varchar(7), $at, 120) = '2026-01'"),
    ("date", "condition_function", "SELECT COUNT(*) AS n FROM $F WHERE DATEPART(weekday, $at) = 2"),
    ("plain", "conversion_in_figure", "SELECT SUM(CAST($flag AS int)) AS n FROM $F"),
    ("other", "other_statement", "SET ROWCOUNT 5; SELECT COUNT(*) AS n FROM $F"),
    ("other", "other_statement", "SET ANSI_NULLS OFF; SELECT COUNT(*) AS n FROM $F WHERE $st = NULL"),
]

# (kind, expected, contact-centre query) that only one topic has
CONTACT_CASES: list[tuple[str, str, str]] = [
    ("ratio", "ok", "SELECT q.queue_name, CAST(100.0 * SUM(CASE WHEN c.outcome = 'answered' AND c.answer_seconds <= 20 THEN 1 ELSE 0 END) "
                    "/ NULLIF(COUNT(*), 0) AS decimal(5, 1)) AS answered_within_20 FROM calls c JOIN queues q ON q.id = c.queue_id "
                    "WHERE c.offered_at >= '2026-01-01' AND c.offered_at < '2026-02-01' GROUP BY q.queue_name"),
    ("ratio", "ok", "SELECT ISNULL(COUNT(CASE WHEN outcome = 'abandoned' AND answer_seconds > 5 THEN 1 END) * 100.0 "
                    "/ NULLIF(COUNT(*), 0), 0) AS abandoned_after_5 FROM calls WHERE queue_id = 3"),
    ("plain", "ok", "SELECT q.site, COUNT(*) AS offered, SUM(CASE WHEN c.is_answered = 1 THEN 1 ELSE 0 END) AS answered, "
                    "SUM(CASE WHEN c.outcome = 'abandoned' THEN 1 ELSE 0 END) AS abandoned, AVG(c.talk_seconds) AS talk, "
                    "AVG(CASE WHEN c.is_answered = 1 THEN c.answer_seconds END) AS speed "
                    "FROM calls c LEFT JOIN queues q ON q.id = c.queue_id GROUP BY q.site"),
    ("ratio", "ok", "SELECT CONVERT(date, offered_at) AS d, SUM(CASE WHEN answer_seconds <= 20 AND is_answered = 1 THEN 1.0 ELSE 0 END) "
                    "/ COUNT(*) AS level FROM calls GROUP BY CONVERT(date, offered_at)"),
    ("parameter", "value_missing", "SELECT COUNT(*) AS offered FROM calls WHERE queue_id = @queue AND offered_at >= {{cell:B1}}"),
]


def cases(topic: str) -> list[tuple[str, str, str]]:
    names = TOPICS[topic]
    found = []
    for kind, expected, text in CASES:
        for _ in range(2):  # a text such as _JAN holds names itself
            text = Template(text).substitute(names)
        found.append((kind, expected, text))
    return found + (CONTACT_CASES if topic == "contact" else [])


def schema(topic: str) -> dict[str, list[tuple[str, str]]]:
    """table -> [(column, SQL type)]; the first column of each table is its key."""
    n = TOPICS[topic]
    return {
        n["P"]: [("id", "int"), (n["pname"], "varchar(30)"), (n["region"], "varchar(20)"), ("sort_no", "int")],
        n["F"]: [(n["fid"], "int"), (n["pid"], "int"), (n["at"], "datetime2(0)"), (n["end"], "datetime2(0)"),
                 (n["wait"], "int"), (n["dur"], "int"), (n["flag"], "int"), (n["st"], "varchar(20)"),
                 (n["cost"], "decimal(10,2)"), (n["who"], "varchar(10)")],
        n["C"]: [(n["cid"], "int"), (n["cfk"], "int"), (n["kind"], "varchar(20)"), (n["amt"], "int")],
    }


def catalog(topic: str) -> dict[str, dict]:
    return {table: {"columns": dict(columns), "keys": [[columns[0][0]]]} for table, columns in schema(topic).items()}
