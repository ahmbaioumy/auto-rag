/* Reference SQL for the golden questions. Written by hand, independent of the app.
   Runs unchanged on SQL Server (database CC_POC) and SQLite. */

-- G01: What was the service level for the Prestige voice queue on 26 Nov 2026?
SELECT ROUND(100.0 * SUM(answered_within_threshold) / NULLIF(SUM(offered) - SUM(abandoned_short), 0), 1) AS service_level_pct FROM fact_queue_interval WHERE queue_id = 'Q01' AND interval_date = '2026-11-26';

-- G02: What was yesterday's SLA for Prestige? (POC today = 27 Nov 2026)
SELECT ROUND(100.0 * SUM(answered_within_threshold) / NULLIF(SUM(offered) - SUM(abandoned_short), 0), 1) AS service_level_pct FROM fact_queue_interval WHERE queue_id = 'Q01' AND interval_date = '2026-11-26';

-- G03: What was the Prestige service level on the same weekday last week (19 Nov 2026)?
SELECT ROUND(100.0 * SUM(answered_within_threshold) / NULLIF(SUM(offered) - SUM(abandoned_short), 0), 1) AS service_level_pct FROM fact_queue_interval WHERE queue_id = 'Q01' AND interval_date = '2026-11-19';

-- G04: What was the ASA for Voice Consumer English on 18 Nov 2026?
SELECT ROUND(1.0 * SUM(total_wait_answered_sec) / NULLIF(SUM(answered), 0), 1) AS asa_sec FROM fact_queue_interval WHERE queue_id = 'Q02' AND interval_date = '2026-11-18';

-- G05: What was the abandon rate for Voice Consumer English on 18 Nov 2026?
SELECT ROUND(100.0 * (SUM(abandoned) - SUM(abandoned_short)) / NULLIF(SUM(offered) - SUM(abandoned_short), 0), 1) AS abandon_rate_pct FROM fact_queue_interval WHERE queue_id = 'Q02' AND interval_date = '2026-11-18';

-- G06: What was the AHT for Voice Consumer Arabic on 24 Nov 2026?
SELECT ROUND(1.0 * (SUM(total_talk_sec) + SUM(total_hold_sec) + SUM(total_acw_sec)) / NULLIF(SUM(answered), 0), 0) AS aht_sec FROM fact_queue_interval WHERE queue_id = 'Q03' AND interval_date = '2026-11-24';

-- G07: What was the AHT for Voice Consumer Arabic between 13:00 and 18:00 on 24 Nov 2026 compared with the same window on 17 Nov 2026?
SELECT interval_date, ROUND(1.0 * (SUM(total_talk_sec) + SUM(total_hold_sec) + SUM(total_acw_sec)) / NULLIF(SUM(answered), 0), 0) AS aht_sec FROM fact_queue_interval WHERE queue_id = 'Q03' AND interval_date IN ('2026-11-17', '2026-11-24') AND interval_time >= '13:00:00' AND interval_time < '18:00:00' GROUP BY interval_date ORDER BY interval_date;

-- G08: How did actual chat volume compare with forecast on 16 Nov 2026?
SELECT a.offered_actual, f.offered_forecast, ROUND(100.0 * (a.offered_actual - f.offered_forecast) / f.offered_forecast, 1) AS variance_pct FROM (SELECT SUM(offered) AS offered_actual FROM fact_queue_interval WHERE queue_id = 'Q05' AND interval_date = '2026-11-16') a, (SELECT SUM(forecast_volume) AS offered_forecast FROM fact_wfm_interval WHERE skill_code = 'SKL_CHAT' AND interval_date = '2026-11-16') f;

-- G09: Which queue had the lowest service level on 16 Nov 2026?
SELECT q.queue_name, ROUND(100.0 * SUM(answered_within_threshold) / NULLIF(SUM(offered) - SUM(abandoned_short), 0), 1) AS service_level_pct FROM fact_queue_interval f JOIN dim_queue q ON q.queue_id = f.queue_id WHERE f.interval_date = '2026-11-16' GROUP BY q.queue_name ORDER BY service_level_pct ASC;

-- G10: What was the IVR self-service (containment) rate between 09:00 and 11:00 on 18 Nov 2026 compared with 11 Nov 2026?
SELECT interval_date, ROUND(100.0 * SUM(self_served) / SUM(calls_entered), 1) AS containment_pct FROM fact_ivr_interval WHERE interval_date IN ('2026-11-11', '2026-11-18') AND interval_time >= '09:00:00' AND interval_time < '11:00:00' GROUP BY interval_date ORDER BY interval_date;

-- G11: What was the email backlog at the end of 26 Nov 2026, and what was it at the start of 19 Nov 2026?
SELECT report_date, opening_backlog, closing_backlog FROM fact_email_daily WHERE report_date IN ('2026-11-19', '2026-11-26') ORDER BY report_date;

-- G12: What was the email response SLA on 26 Nov 2026?
SELECT ROUND(100.0 * handled_within_sla / handled, 1) AS email_sla_pct FROM fact_email_daily WHERE report_date = '2026-11-26';

-- G13: How many Prestige agents were absent on 26 Nov 2026 and why?
SELECT a.absence_reason, COUNT(*) AS agents FROM fact_agent_daily a JOIN dim_agent d ON d.agent_id = a.agent_id WHERE d.primary_queue_id = 'Q01' AND a.work_date = '2026-11-26' AND a.status = 'Absent' GROUP BY a.absence_reason;

-- G14: What was total shrinkage for all agents from 16 to 20 Nov 2026?
SELECT ROUND(100.0 * (SUM(scheduled_sec) - SUM(talk_sec + hold_sec + acw_sec + available_sec)) / SUM(scheduled_sec), 1) AS shrinkage_pct FROM fact_agent_daily WHERE work_date BETWEEN '2026-11-16' AND '2026-11-20';

-- G15: What was schedule adherence for the Prestige team on 26 Nov 2026?
SELECT ROUND(100.0 * SUM(a.in_adherence_sec) / SUM(a.scheduled_sec), 1) AS adherence_pct FROM fact_agent_daily a JOIN dim_agent d ON d.agent_id = a.agent_id WHERE d.primary_queue_id = 'Q01' AND a.work_date = '2026-11-26';

-- G16: What was occupancy for Voice Consumer English on 10 Nov 2026?
SELECT ROUND(100.0 * (SUM(total_talk_sec) + SUM(total_hold_sec) + SUM(total_acw_sec)) / (SUM(logged_in_agents) * 1800), 1) AS occupancy_pct FROM fact_queue_interval WHERE queue_id = 'Q02' AND interval_date = '2026-11-10';

-- G17: How many calls were offered across all voice queues from 16 to 22 Nov 2026?
SELECT SUM(f.offered) AS voice_offered FROM fact_queue_interval f JOIN dim_queue q ON q.queue_id = f.queue_id WHERE q.channel = 'Voice' AND f.interval_date BETWEEN '2026-11-16' AND '2026-11-22';

-- G18: What was forecast accuracy (WAPE) for Voice Consumer English from 9 to 15 Nov 2026?
SELECT ROUND(100.0 * SUM(ABS(a.offered - w.forecast_volume)) / SUM(a.offered), 1) AS wape_pct FROM fact_queue_interval a JOIN dim_queue q ON q.queue_id = a.queue_id JOIN fact_wfm_interval w ON w.skill_code = q.wfm_skill_code AND w.interval_start = a.interval_start WHERE a.queue_id = 'Q02' AND a.interval_date BETWEEN '2026-11-09' AND '2026-11-15';

-- G19: Which half-hour had the highest offered volume for Voice Consumer Arabic on 10 Nov 2026?
SELECT interval_time, offered FROM fact_queue_interval WHERE queue_id = 'Q03' AND interval_date = '2026-11-10' ORDER BY offered DESC;

-- G20: At 11:00 on 26 Nov 2026, how many agents were required, scheduled and logged in on Prestige voice?
SELECT w.required_agents, w.scheduled_agents, a.logged_in_agents FROM fact_queue_interval a JOIN dim_queue q ON q.queue_id = a.queue_id JOIN fact_wfm_interval w ON w.skill_code = q.wfm_skill_code AND w.interval_start = a.interval_start WHERE a.queue_id = 'Q01' AND a.interval_start = '2026-11-26 11:00:00';

-- G21: What was the average CSAT for Prestige interactions in November 2026 (interaction sample)?
SELECT ROUND(AVG(1.0 * csat_score), 2) AS avg_csat, COUNT(csat_score) AS surveys FROM fact_interaction WHERE queue_id = 'Q01' AND csat_score IS NOT NULL;

-- G22: What was the most common wrap code for Voice Consumer Arabic on 24 Nov 2026?
SELECT wrap_code, COUNT(*) AS contacts FROM fact_interaction WHERE queue_id = 'Q03' AND interaction_date = '2026-11-24' GROUP BY wrap_code ORDER BY contacts DESC;

-- RC1: Why did the Prestige SLA drop on 26 Nov 2026?
SELECT SUM(w.required_agents) AS required_agent_intervals, ROUND(SUM(a.logged_in_agents), 1) AS logged_in_agent_intervals, SUM(a.offered) AS offered, SUM(w.forecast_volume) AS forecast FROM fact_queue_interval a JOIN dim_queue q ON q.queue_id = a.queue_id JOIN fact_wfm_interval w ON w.skill_code = q.wfm_skill_code AND w.interval_start = a.interval_start WHERE a.queue_id = 'Q01' AND a.interval_date = '2026-11-26' AND a.interval_time >= '10:00:00' AND a.interval_time < '17:00:00';

-- RC2: Why did the Consumer English voice SLA drop on the morning of 18 Nov 2026?
SELECT SUM(a.offered) AS offered, SUM(w.forecast_volume) AS forecast FROM fact_queue_interval a JOIN dim_queue q ON q.queue_id = a.queue_id JOIN fact_wfm_interval w ON w.skill_code = q.wfm_skill_code AND w.interval_start = a.interval_start WHERE a.queue_id = 'Q02' AND a.interval_date = '2026-11-18' AND a.interval_time >= '09:00:00' AND a.interval_time < '11:00:00';

-- RC5: Why is the email backlog growing since 19 Nov 2026?
SELECT SUM(received) AS received, SUM(handled) AS handled FROM fact_email_daily WHERE report_date BETWEEN '2026-11-19' AND '2026-11-26';

-- W1: From the intranet IVR daily report, what were IVR containment and IVR errors on 18 Nov 2026?
SELECT ROUND(100.0 * SUM(self_served) / SUM(calls_entered), 1) AS containment_pct, SUM(ivr_errors) AS ivr_errors FROM fact_ivr_interval WHERE interval_date = '2026-11-18';

