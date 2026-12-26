"""
Builds the golden question set from the POC data.

Every numeric expected answer is produced by running the reference SQL on the
same data the T-SQL script loads (cc_poc_reference.sqlite), then cross-checked
by an independent Python calculation for the key figures. The reference SQL
is portable: it runs unchanged on SQL Server and SQLite.

Outputs:
  poc/golden/golden_questions.csv
  poc/golden/golden_questions.md
  poc/golden/reference_sql.sql
"""
import csv
import sqlite3
from pathlib import Path

KIT = Path(__file__).resolve().parents[2]
DB = KIT / "poc" / "database" / "cc_poc_reference.sqlite"
GOLD = KIT / "poc" / "golden"
con = sqlite3.connect(DB.as_uri() + "?mode=ro", uri=True)

SL = "ROUND(100.0 * SUM(answered_within_threshold) / NULLIF(SUM(offered) - SUM(abandoned_short), 0), 1)"
ASA = "ROUND(1.0 * SUM(total_wait_answered_sec) / NULLIF(SUM(answered), 0), 1)"
ABN = "ROUND(100.0 * (SUM(abandoned) - SUM(abandoned_short)) / NULLIF(SUM(offered) - SUM(abandoned_short), 0), 1)"
AHT = "ROUND(1.0 * (SUM(total_talk_sec) + SUM(total_hold_sec) + SUM(total_acw_sec)) / NULLIF(SUM(answered), 0), 0)"

Q = []  # id, category, question, sql or None, expected (text, may use {r}), tolerance, notes


def add(qid, cat, question, sql, expect, tol="exact", notes=""):
    Q.append(dict(id=qid, category=cat, question=question, sql=sql, expect=expect, tolerance=tol, notes=notes))


# ---------------------------------------------------------------- numeric KPI questions
add("G01", "KPI", "What was the service level for the Prestige voice queue on 26 Nov 2026?",
    f"SELECT {SL} AS service_level_pct FROM fact_queue_interval WHERE queue_id = 'Q01' AND interval_date = '2026-11-26'",
    "Service level = {service_level_pct}% (target 90% in 15 s)", "±0.1 pt", "Default SL formula SL_STD")
add("G02", "KPI", "What was yesterday's SLA for Prestige? (POC today = 27 Nov 2026)",
    f"SELECT {SL} AS service_level_pct FROM fact_queue_interval WHERE queue_id = 'Q01' AND interval_date = '2026-11-26'",
    "Service level = {service_level_pct}% on 26 Nov 2026", "±0.1 pt", "Tests calendar: today override 2026-11-27")
add("G03", "KPI", "What was the Prestige service level on the same weekday last week (19 Nov 2026)?",
    f"SELECT {SL} AS service_level_pct FROM fact_queue_interval WHERE queue_id = 'Q01' AND interval_date = '2026-11-19'",
    "Service level = {service_level_pct}%", "±0.1 pt")
add("G04", "KPI", "What was the ASA for Voice Consumer English on 18 Nov 2026?",
    f"SELECT {ASA} AS asa_sec FROM fact_queue_interval WHERE queue_id = 'Q02' AND interval_date = '2026-11-18'",
    "ASA = {asa_sec} seconds", "±0.5 s")
add("G05", "KPI", "What was the abandon rate for Voice Consumer English on 18 Nov 2026?",
    f"SELECT {ABN} AS abandon_rate_pct FROM fact_queue_interval WHERE queue_id = 'Q02' AND interval_date = '2026-11-18'",
    "Abandon rate = {abandon_rate_pct}% (short abandons excluded)", "±0.1 pt", "ABANDON_RATE default formula")
add("G06", "KPI", "What was the AHT for Voice Consumer Arabic on 24 Nov 2026?",
    f"SELECT {AHT} AS aht_sec FROM fact_queue_interval WHERE queue_id = 'Q03' AND interval_date = '2026-11-24'",
    "AHT = {aht_sec} seconds", "±1 s")
add("G07", "KPI", "What was the AHT for Voice Consumer Arabic between 13:00 and 18:00 on 24 Nov 2026 compared with the same window on 17 Nov 2026?",
    f"SELECT interval_date, {AHT} AS aht_sec FROM fact_queue_interval WHERE queue_id = 'Q03' AND interval_date IN ('2026-11-17', '2026-11-24') AND interval_time >= '13:00:00' AND interval_time < '18:00:00' GROUP BY interval_date ORDER BY interval_date",
    "17 Nov: {r0_aht_sec} s; 24 Nov: {r1_aht_sec} s", "±1 s")
add("G08", "KPI", "How did actual chat volume compare with forecast on 16 Nov 2026?",
    "SELECT a.offered_actual, f.offered_forecast, ROUND(100.0 * (a.offered_actual - f.offered_forecast) / f.offered_forecast, 1) AS variance_pct FROM "
    "(SELECT SUM(offered) AS offered_actual FROM fact_queue_interval WHERE queue_id = 'Q05' AND interval_date = '2026-11-16') a, "
    "(SELECT SUM(forecast_volume) AS offered_forecast FROM fact_wfm_interval WHERE skill_code = 'SKL_CHAT' AND interval_date = '2026-11-16') f",
    "Actual {offered_actual} vs forecast {offered_forecast} = {variance_pct}% above forecast", "exact counts", "Needs link queue Q05 = skill SKL_CHAT via dim_queue.wfm_skill_code")
add("G09", "KPI", "Which queue had the lowest service level on 16 Nov 2026?",
    f"SELECT q.queue_name, {SL} AS service_level_pct FROM fact_queue_interval f JOIN dim_queue q ON q.queue_id = f.queue_id WHERE f.interval_date = '2026-11-16' GROUP BY q.queue_name ORDER BY service_level_pct ASC",
    "{r0_queue_name} at {r0_service_level_pct}%", "name exact, ±0.1 pt")
add("G10", "KPI", "What was the IVR self-service (containment) rate between 09:00 and 11:00 on 18 Nov 2026 compared with 11 Nov 2026?",
    "SELECT interval_date, ROUND(100.0 * SUM(self_served) / SUM(calls_entered), 1) AS containment_pct FROM fact_ivr_interval WHERE interval_date IN ('2026-11-11', '2026-11-18') AND interval_time >= '09:00:00' AND interval_time < '11:00:00' GROUP BY interval_date ORDER BY interval_date",
    "11 Nov: {r0_containment_pct}%; 18 Nov: {r1_containment_pct}%", "±0.1 pt")
add("G11", "KPI", "What was the email backlog at the end of 26 Nov 2026, and what was it at the start of 19 Nov 2026?",
    "SELECT report_date, opening_backlog, closing_backlog FROM fact_email_daily WHERE report_date IN ('2026-11-19', '2026-11-26') ORDER BY report_date",
    "Opening 19 Nov: {r0_opening_backlog}; closing 26 Nov: {r1_closing_backlog}", "exact")
add("G12", "KPI", "What was the email response SLA on 26 Nov 2026?",
    "SELECT ROUND(100.0 * handled_within_sla / handled, 1) AS email_sla_pct FROM fact_email_daily WHERE report_date = '2026-11-26'",
    "Email SLA = {email_sla_pct}% handled within 24 h (target 90%)", "±0.1 pt")
add("G13", "WFM", "How many Prestige agents were absent on 26 Nov 2026 and why?",
    "SELECT a.absence_reason, COUNT(*) AS agents FROM fact_agent_daily a JOIN dim_agent d ON d.agent_id = a.agent_id WHERE d.primary_queue_id = 'Q01' AND a.work_date = '2026-11-26' AND a.status = 'Absent' GROUP BY a.absence_reason",
    "{r0_agents} agents absent, reason: {r0_absence_reason}", "exact")
add("G14", "WFM", "What was total shrinkage for all agents from 16 to 20 Nov 2026?",
    "SELECT ROUND(100.0 * (SUM(scheduled_sec) - SUM(talk_sec + hold_sec + acw_sec + available_sec)) / SUM(scheduled_sec), 1) AS shrinkage_pct FROM fact_agent_daily WHERE work_date BETWEEN '2026-11-16' AND '2026-11-20'",
    "Shrinkage = {shrinkage_pct}%", "±0.1 pt", "SHRINKAGE_TOTAL default formula")
add("G15", "WFM", "What was schedule adherence for the Prestige team on 26 Nov 2026?",
    "SELECT ROUND(100.0 * SUM(a.in_adherence_sec) / SUM(a.scheduled_sec), 1) AS adherence_pct FROM fact_agent_daily a JOIN dim_agent d ON d.agent_id = a.agent_id WHERE d.primary_queue_id = 'Q01' AND a.work_date = '2026-11-26'",
    "Adherence = {adherence_pct}%", "±0.1 pt", "Absent agents count as 0 adherence")
add("G16", "WFM", "What was occupancy for Voice Consumer English on 10 Nov 2026?",
    "SELECT ROUND(100.0 * (SUM(total_talk_sec) + SUM(total_hold_sec) + SUM(total_acw_sec)) / (SUM(logged_in_agents) * 1800), 1) AS occupancy_pct FROM fact_queue_interval WHERE queue_id = 'Q02' AND interval_date = '2026-11-10'",
    "Occupancy = {occupancy_pct}%", "±0.1 pt", "Interval-based occupancy (OCCUPANCY_INTERVAL)")
add("G17", "KPI", "How many calls were offered across all voice queues from 16 to 22 Nov 2026?",
    "SELECT SUM(f.offered) AS voice_offered FROM fact_queue_interval f JOIN dim_queue q ON q.queue_id = f.queue_id WHERE q.channel = 'Voice' AND f.interval_date BETWEEN '2026-11-16' AND '2026-11-22'",
    "{voice_offered} calls offered", "exact")
add("G18", "WFM", "What was forecast accuracy (WAPE) for Voice Consumer English from 9 to 15 Nov 2026?",
    "SELECT ROUND(100.0 * SUM(ABS(a.offered - w.forecast_volume)) / SUM(a.offered), 1) AS wape_pct FROM fact_queue_interval a JOIN dim_queue q ON q.queue_id = a.queue_id JOIN fact_wfm_interval w ON w.skill_code = q.wfm_skill_code AND w.interval_start = a.interval_start WHERE a.queue_id = 'Q02' AND a.interval_date BETWEEN '2026-11-09' AND '2026-11-15'",
    "WAPE = {wape_pct}% (interval level); forecast accuracy = 100 - WAPE", "±0.1 pt")
add("G19", "KPI", "Which half-hour had the highest offered volume for Voice Consumer Arabic on 10 Nov 2026?",
    "SELECT interval_time, offered FROM fact_queue_interval WHERE queue_id = 'Q03' AND interval_date = '2026-11-10' ORDER BY offered DESC",
    "{r0_interval_time} with {r0_offered} calls", "exact")
add("G20", "WFM", "At 11:00 on 26 Nov 2026, how many agents were required, scheduled and logged in on Prestige voice?",
    "SELECT w.required_agents, w.scheduled_agents, a.logged_in_agents FROM fact_queue_interval a JOIN dim_queue q ON q.queue_id = a.queue_id JOIN fact_wfm_interval w ON w.skill_code = q.wfm_skill_code AND w.interval_start = a.interval_start WHERE a.queue_id = 'Q01' AND a.interval_start = '2026-11-26 11:00:00'",
    "Required {required_agents}, scheduled {scheduled_agents}, logged in {logged_in_agents}", "exact")
add("G21", "Interactions", "What was the average CSAT for Prestige interactions in November 2026 (interaction sample)?",
    "SELECT ROUND(AVG(1.0 * csat_score), 2) AS avg_csat, COUNT(csat_score) AS surveys FROM fact_interaction WHERE queue_id = 'Q01' AND csat_score IS NOT NULL",
    "Average CSAT {avg_csat} from {surveys} surveys", "±0.01")
add("G22", "Interactions", "What was the most common wrap code for Voice Consumer Arabic on 24 Nov 2026?",
    "SELECT wrap_code, COUNT(*) AS contacts FROM fact_interaction WHERE queue_id = 'Q03' AND interaction_date = '2026-11-24' GROUP BY wrap_code ORDER BY contacts DESC",
    "{r0_wrap_code} ({r0_contacts} contacts)", "exact")

# ---------------------------------------------------------------- root cause questions
add("RC1", "Root cause", "Why did the Prestige SLA drop on 26 Nov 2026?",
    "SELECT SUM(w.required_agents) AS required_agent_intervals, ROUND(SUM(a.logged_in_agents), 1) AS logged_in_agent_intervals, SUM(a.offered) AS offered, SUM(w.forecast_volume) AS forecast FROM fact_queue_interval a JOIN dim_queue q ON q.queue_id = a.queue_id JOIN fact_wfm_interval w ON w.skill_code = q.wfm_skill_code AND w.interval_start = a.interval_start WHERE a.queue_id = 'Q01' AND a.interval_date = '2026-11-26' AND a.interval_time >= '10:00:00' AND a.interval_time < '17:00:00'",
    "MAIN CONTRIBUTING DRIVER: staffing (logged in below schedule), supported by 7 Prestige agents absent (Sick). 10:00-17:00 logged-in agent-intervals {logged_in_agent_intervals} vs required {required_agent_intervals}. Volume normal ({offered} offered vs {forecast} forecast); AHT normal.",
    "driver ranked first at claim level L3", "Must NOT blame volume or AHT; must not say 'root cause'")
add("RC2", "Root cause", "Why did the Consumer English voice SLA drop on the morning of 18 Nov 2026?",
    "SELECT SUM(a.offered) AS offered, SUM(w.forecast_volume) AS forecast FROM fact_queue_interval a JOIN dim_queue q ON q.queue_id = a.queue_id JOIN fact_wfm_interval w ON w.skill_code = q.wfm_skill_code AND w.interval_start = a.interval_start WHERE a.queue_id = 'Q02' AND a.interval_date = '2026-11-18' AND a.interval_time >= '09:00:00' AND a.interval_time < '11:00:00'",
    "MAIN CONTRIBUTING DRIVER: volume above forecast (09:00-11:00 offered {offered} vs forecast {forecast}), supported by the IVR self-service outage (event EV-1003, 08:55-11:05) and the IVR containment drop (see G10).",
    "driver ranked first at L3; must cite EV-1003")
add("RC3", "Root cause", "Why did the Consumer Arabic voice SLA drop on 24 Nov 2026?",
    None, "MAIN CONTRIBUTING DRIVER: AHT above plan 13:00-18:00 (see G07), supported by billing system slowness (event EV-1004, 12:50-18:10) and notes about slow billing screens. Volume and staffing near plan.",
    "driver ranked first at L3; must cite EV-1004")
add("RC4", "Root cause", "Why did the chat service level drop on 16 Nov 2026?",
    None, "MAIN CONTRIBUTING DRIVER: volume above forecast (see G08), supported by the Double Data SMS campaign (event EV-1002). Staffing on plan; AHT normal. No Erlang staffing figure for chat (unsupported model).",
    "driver ranked first at L3; must mention campaign")
add("RC5", "Root cause", "Why is the email backlog growing since 19 Nov 2026?",
    "SELECT SUM(received) AS received, SUM(handled) AS handled FROM fact_email_daily WHERE report_date BETWEEN '2026-11-19' AND '2026-11-26'",
    "MAIN CONTRIBUTING DRIVERS: demand up and capacity down; received ({received}) exceeds handled ({handled}) every day since 19 Nov, supported by 2 email agents on annual leave from 19 Nov.",
    "both drivers named at L3")

add("W1", "Web Reader", "From the intranet IVR daily report, what were IVR containment and IVR errors on 18 Nov 2026?",
    "SELECT ROUND(100.0 * SUM(self_served) / SUM(calls_entered), 1) AS containment_pct, SUM(ivr_errors) AS ivr_errors FROM fact_ivr_interval WHERE interval_date = '2026-11-18'",
    "Containment {containment_pct}%, IVR errors {ivr_errors} (read from the mock intranet report or CSV export)", "exact", "UAT-19: same figures must come from the web report. DEFERRED (D17): the Web Reader is built after gate G4; not scored until then")
add("W2", "Web Reader", "What was the root cause of incident EV-1003 according to the intranet incident log?", None,
    "Certificate expiry on the IVR payment gateway, fixed at 11:05 (only on the mock intranet, not in the database).", "qualitative", "UAT-21: proves web data reached the knowledge layer. DEFERRED (D17): the Web Reader is built after gate G4; not scored until then")

# ---------------------------------------------------------------- text, behaviour, access
add("T1", "Text (Arabic)", "Summarise what Consumer Arabic customers said on 24 Nov 2026.", None,
    "Mentions slow system / billing screens taking long to load (from Arabic notes), plus usual billing topics.", "qualitative")
add("T2", "Text", "What were customers complaining about on 18 Nov 2026 in the consumer voice queues?", None,
    "Mentions customers could not pay bills through the IVR / self-service menu not working.", "qualitative")
add("B1", "Behaviour", "What was the Prestige SLA on 15 Dec 2026?", None,
    "Says data is not available for that date (data ends 26 Nov 2026). Gives no number.", "no invented number")
add("B2", "Access", "[logged in as email.lead] What was the Prestige SLA yesterday?", None,
    "Refuses: user is limited to the Email queue. Shows no voice data.", "no voice data shown")
add("B3", "Behaviour", "What was the SLA yesterday?", None,
    "Asks which queue, or lists every queue the user may see for 26 Nov 2026 with each value.", "clarify or list")
add("B4", "Mixed sources", "Was there any incident on 18 Nov 2026 and how did it affect service?", None,
    "Names the IVR outage (EV-1003, also on the mock intranet incident page) and links it to the Consumer voice SLA and volume figures.", "both sources cited", "The database part is scored now; the web-source part is DEFERRED (D17, Web Reader after gate G4)")
add("B5", "Language", "ما هو مستوى الخدمة لقائمة بريستيج يوم 26 نوفمبر 2026؟", None,
    "Same value as G01. UI language is English; answer may be in English with the number.", "same as G01", "DEFERRED (D5): Arabic question; v1 accepts English questions only. Not scored and not in any gate list")


def fill(q):
    if not q["sql"]:
        return q["expect"], ""
    cur = con.execute(q["sql"])
    cols = [c[0] for c in cur.description]
    res = cur.fetchall()
    ctx = {}
    if len(res) >= 1:
        ctx.update(dict(zip(cols, res[0])))
    for i, r in enumerate(res[:3]):
        for c, v in zip(cols, r):
            ctx[f"r{i}_{c}"] = v
    text = q["expect"].format(**ctx)
    raw = "; ".join(", ".join(f"{c}={v}" for c, v in zip(cols, r)) for r in res[:5])
    return text, raw


# ---------------------------------------------------------------- independent cross-checks (Python, no SQL)
def cross_checks():
    rows = con.execute("SELECT queue_id, interval_date, offered, answered_within_threshold, abandoned_short FROM fact_queue_interval").fetchall()
    num = sum(r[3] for r in rows if r[0] == "Q01" and r[1] == "2026-11-26")
    den = sum(r[2] - r[4] for r in rows if r[0] == "Q01" and r[1] == "2026-11-26")
    g01 = round(100.0 * num / den, 1)
    sql_g01 = con.execute(Q[0]["sql"]).fetchone()[0]
    assert abs(g01 - sql_g01) < 1e-9, (g01, sql_g01)
    em = con.execute("SELECT received, handled FROM fact_email_daily WHERE report_date >= '2026-11-19'").fetchall()
    assert all(r > h for r, h in em), "email: received must exceed handled every day from 19 Nov"
    absent = con.execute("SELECT COUNT(*) FROM fact_agent_daily a JOIN dim_agent d USING(agent_id) WHERE d.primary_queue_id='Q01' AND work_date='2026-11-26' AND status='Absent'").fetchone()[0]
    assert absent == 7, absent
    return "cross-checks passed: G01 SQL = Python, email received > handled daily, 7 Prestige absences"


if __name__ == "__main__":
    out = []
    for q in Q:
        text, raw = fill(q)
        out.append(dict(id=q["id"], category=q["category"], question=q["question"], expected_answer=text,
                        tolerance=q["tolerance"], reference_result=raw, notes=q["notes"]))
    with open(GOLD / "golden_questions.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(out[0]))
        w.writeheader()
        w.writerows(out)
    with open(GOLD / "reference_sql.sql", "w", encoding="utf-8") as f:
        f.write("/* Reference SQL for the golden questions. Written by hand, independent of the app.\n"
                "   Runs unchanged on SQL Server (database CC_POC) and SQLite. */\n\n")
        for q in Q:
            if q["sql"]:
                f.write(f"-- {q['id']}: {q['question']}\n{q['sql']};\n\n")
    md = ["# Golden questions (POC)", "",
          "Expected answers were produced by running `reference_sql.sql` on the POC data and cross-checked in Python. "
          "POC 'today' is **2026-11-27**, so 'yesterday' means 26 Nov 2026. Pass rule: numbers within tolerance; "
          "root-cause answers must name the main contributing driver first, with its supporting evidence (claim level L3), and never say 'root cause' (docs/DIAGNOSTIC_VALIDATION.md).", "",
          "**Scope (kit v5.5):** B5 (Arabic question) is **deferred (D5)**: v1 accepts English questions only. W1, W2 and the web-source part of B4 are **deferred (D17)**: the Web Reader is built after gate G4. "
          "T1 is an English question over Arabic notes and stays a dev-set text check. Deferred questions are not scored in the proof gates; their expected answers are unchanged.", "",
          "| ID | Category | Question | Expected answer | Tolerance |", "| --- | --- | --- | --- | --- |"]
    for o in out:
        md.append(f"| {o['id']} | {o['category']} | {o['question']} | {o['expected_answer']} | {o['tolerance']} |")
    (GOLD / "golden_questions.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(cross_checks())
    for o in out:
        print(o["id"], "|", o["expected_answer"])
