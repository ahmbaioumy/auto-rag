/* Golden reference SQL translated to CC_POC_VARIANT names. Results are identical to CC_POC. */

/* Reference SQL for the golden questions. Written by hand, independent of the app.
   Runs unchanged on SQL Server (database CC_POC) and SQLite. */

-- G01: What was the service level for the Prestige voice queue on 26 Nov 2026?
SELECT ROUND(100.0 * SUM(ANS_IN_SVC) / NULLIF(SUM(CALLS_OFF) - SUM(ABN_LT5), 0), 1) AS service_level_pct FROM ACD_HH_STATS WHERE SKL_ID = 'Q01' AND RPT_DT = '2026-11-26';


-- G02: What was yesterday's SLA for Prestige? (POC today = 27 Nov 2026)
SELECT ROUND(100.0 * SUM(ANS_IN_SVC) / NULLIF(SUM(CALLS_OFF) - SUM(ABN_LT5), 0), 1) AS service_level_pct FROM ACD_HH_STATS WHERE SKL_ID = 'Q01' AND RPT_DT = '2026-11-26';


-- G03: What was the Prestige service level on the same weekday last week (19 Nov 2026)?
SELECT ROUND(100.0 * SUM(ANS_IN_SVC) / NULLIF(SUM(CALLS_OFF) - SUM(ABN_LT5), 0), 1) AS service_level_pct FROM ACD_HH_STATS WHERE SKL_ID = 'Q01' AND RPT_DT = '2026-11-19';


-- G04: What was the ASA for Voice Consumer English on 18 Nov 2026?
SELECT ROUND(1.0 * SUM(Q_TM_ANS) / NULLIF(SUM(CALLS_ANS), 0), 1) AS asa_sec FROM ACD_HH_STATS WHERE SKL_ID = 'Q02' AND RPT_DT = '2026-11-18';


-- G05: What was the abandon rate for Voice Consumer English on 18 Nov 2026?
SELECT ROUND(100.0 * (SUM(CALLS_ABN) - SUM(ABN_LT5)) / NULLIF(SUM(CALLS_OFF) - SUM(ABN_LT5), 0), 1) AS abandon_rate_pct FROM ACD_HH_STATS WHERE SKL_ID = 'Q02' AND RPT_DT = '2026-11-18';


-- G06: What was the AHT for Voice Consumer Arabic on 24 Nov 2026?
SELECT ROUND(1.0 * (SUM(TALK_TM) + SUM(HOLD_TM) + SUM(WRAP_TM)) / NULLIF(SUM(CALLS_ANS), 0), 0) AS aht_sec FROM ACD_HH_STATS WHERE SKL_ID = 'Q03' AND RPT_DT = '2026-11-24';


-- G07: What was the AHT for Voice Consumer Arabic between 13:00 and 18:00 on 24 Nov 2026 compared with the same window on 17 Nov 2026?
SELECT RPT_DT, ROUND(1.0 * (SUM(TALK_TM) + SUM(HOLD_TM) + SUM(WRAP_TM)) / NULLIF(SUM(CALLS_ANS), 0), 0) AS aht_sec FROM ACD_HH_STATS WHERE SKL_ID = 'Q03' AND RPT_DT IN ('2026-11-17', '2026-11-24') AND HH_TM >= '13:00:00' AND HH_TM < '18:00:00' GROUP BY RPT_DT ORDER BY RPT_DT;


-- G08: How did actual chat volume compare with forecast on 16 Nov 2026?
SELECT a.offered_actual, f.offered_forecast, ROUND(100.0 * (a.offered_actual - f.offered_forecast) / f.offered_forecast, 1) AS variance_pct FROM (SELECT SUM(CALLS_OFF) AS offered_actual FROM ACD_HH_STATS WHERE SKL_ID = 'Q05' AND RPT_DT = '2026-11-16') a, (SELECT SUM(FC_VOL) AS offered_forecast FROM WFM_PLAN_30M WHERE WFM_GRP = 'SKL_CHAT' AND RPT_DT = '2026-11-16') f;


-- G09: Which queue had the lowest service level on 16 Nov 2026?
SELECT q.SKL_NM, ROUND(100.0 * SUM(ANS_IN_SVC) / NULLIF(SUM(CALLS_OFF) - SUM(ABN_LT5), 0), 1) AS service_level_pct FROM ACD_HH_STATS f JOIN tbl_Skill_Master q ON q.SKL_ID = f.SKL_ID WHERE f.RPT_DT = '2026-11-16' GROUP BY q.SKL_NM ORDER BY service_level_pct ASC;


-- G10: What was the IVR self-service (containment) rate between 09:00 and 11:00 on 18 Nov 2026 compared with 11 Nov 2026?
SELECT RPT_DT, ROUND(100.0 * SUM(IVR_SELF) / SUM(IVR_IN), 1) AS containment_pct FROM IVR_SUMMARY_HH WHERE RPT_DT IN ('2026-11-11', '2026-11-18') AND HH_TM >= '09:00:00' AND HH_TM < '11:00:00' GROUP BY RPT_DT ORDER BY RPT_DT;


-- G11: What was the email backlog at the end of 26 Nov 2026, and what was it at the start of 19 Nov 2026?
SELECT RPT_DT, BKLG_OPEN, BKLG_CLOSE FROM EML_BKLG_D WHERE RPT_DT IN ('2026-11-19', '2026-11-26') ORDER BY RPT_DT;


-- G12: What was the email response SLA on 26 Nov 2026?
SELECT ROUND(100.0 * HNDL_IN_SLA / HNDL, 1) AS email_sla_pct FROM EML_BKLG_D WHERE RPT_DT = '2026-11-26';


-- G13: How many Prestige agents were absent on 26 Nov 2026 and why?
SELECT a.ABS_RSN, COUNT(*) AS agents FROM AGT_DAY_ACT a JOIN HR_EMP d ON d.EMP_ID = a.EMP_ID WHERE d.HOME_SKL = 'Q01' AND a.RPT_DT = '2026-11-26' AND a.ATT_STS = 'Absent' GROUP BY a.ABS_RSN;


-- G14: What was total shrinkage for all agents from 16 to 20 Nov 2026?
SELECT ROUND(100.0 * (SUM(SCH_SEC) - SUM(TALK_SEC + HOLD_SEC + ACW_SEC + AVAIL_SEC)) / SUM(SCH_SEC), 1) AS shrinkage_pct FROM AGT_DAY_ACT WHERE RPT_DT BETWEEN '2026-11-16' AND '2026-11-20';


-- G15: What was schedule adherence for the Prestige team on 26 Nov 2026?
SELECT ROUND(100.0 * SUM(a.ADH_SEC) / SUM(a.SCH_SEC), 1) AS adherence_pct FROM AGT_DAY_ACT a JOIN HR_EMP d ON d.EMP_ID = a.EMP_ID WHERE d.HOME_SKL = 'Q01' AND a.RPT_DT = '2026-11-26';


-- G16: What was occupancy for Voice Consumer English on 10 Nov 2026?
SELECT ROUND(100.0 * (SUM(TALK_TM) + SUM(HOLD_TM) + SUM(WRAP_TM)) / (SUM(STAFFED_AVG) * 1800), 1) AS occupancy_pct FROM ACD_HH_STATS WHERE SKL_ID = 'Q02' AND RPT_DT = '2026-11-10';


-- G17: How many calls were offered across all voice queues from 16 to 22 Nov 2026?
SELECT SUM(f.CALLS_OFF) AS voice_offered FROM ACD_HH_STATS f JOIN tbl_Skill_Master q ON q.SKL_ID = f.SKL_ID WHERE q.MEDIA_TYPE = 'Voice' AND f.RPT_DT BETWEEN '2026-11-16' AND '2026-11-22';


-- G18: What was forecast accuracy (WAPE) for Voice Consumer English from 9 to 15 Nov 2026?
SELECT ROUND(100.0 * SUM(ABS(a.CALLS_OFF - w.FC_VOL)) / SUM(a.CALLS_OFF), 1) AS wape_pct FROM ACD_HH_STATS a JOIN tbl_Skill_Master q ON q.SKL_ID = a.SKL_ID JOIN WFM_PLAN_30M w ON w.WFM_GRP = q.WFM_MAP AND w.HH_START = a.HH_START WHERE a.SKL_ID = 'Q02' AND a.RPT_DT BETWEEN '2026-11-09' AND '2026-11-15';


-- G19: Which half-hour had the highest offered volume for Voice Consumer Arabic on 10 Nov 2026?
SELECT HH_TM, CALLS_OFF FROM ACD_HH_STATS WHERE SKL_ID = 'Q03' AND RPT_DT = '2026-11-10' ORDER BY CALLS_OFF DESC;


-- G20: At 11:00 on 26 Nov 2026, how many agents were required, scheduled and logged in on Prestige voice?
SELECT w.REQ_FTE, w.SCH_FTE, a.STAFFED_AVG FROM ACD_HH_STATS a JOIN tbl_Skill_Master q ON q.SKL_ID = a.SKL_ID JOIN WFM_PLAN_30M w ON w.WFM_GRP = q.WFM_MAP AND w.HH_START = a.HH_START WHERE a.SKL_ID = 'Q01' AND a.HH_START = '2026-11-26 11:00:00';


-- G21: What was the average CSAT for Prestige interactions in November 2026 (interaction sample)?
SELECT ROUND(AVG(1.0 * CSAT), 2) AS avg_csat, COUNT(CSAT) AS surveys FROM CONTACT_DETAIL WHERE SKL_ID = 'Q01' AND CSAT IS NOT NULL;


-- G22: What was the most common wrap code for Voice Consumer Arabic on 24 Nov 2026?
SELECT DISP_CD, COUNT(*) AS contacts FROM CONTACT_DETAIL WHERE SKL_ID = 'Q03' AND CONTACT_DT = '2026-11-24' GROUP BY DISP_CD ORDER BY contacts DESC;


-- RC1: Why did the Prestige SLA drop on 26 Nov 2026?
SELECT SUM(w.REQ_FTE) AS required_agent_intervals, ROUND(SUM(a.STAFFED_AVG), 1) AS logged_in_agent_intervals, SUM(a.CALLS_OFF) AS CALLS_OFF, SUM(w.FC_VOL) AS forecast FROM ACD_HH_STATS a JOIN tbl_Skill_Master q ON q.SKL_ID = a.SKL_ID JOIN WFM_PLAN_30M w ON w.WFM_GRP = q.WFM_MAP AND w.HH_START = a.HH_START WHERE a.SKL_ID = 'Q01' AND a.RPT_DT = '2026-11-26' AND a.HH_TM >= '10:00:00' AND a.HH_TM < '17:00:00';


-- RC2: Why did the Consumer English voice SLA drop on the morning of 18 Nov 2026?
SELECT SUM(a.CALLS_OFF) AS CALLS_OFF, SUM(w.FC_VOL) AS forecast FROM ACD_HH_STATS a JOIN tbl_Skill_Master q ON q.SKL_ID = a.SKL_ID JOIN WFM_PLAN_30M w ON w.WFM_GRP = q.WFM_MAP AND w.HH_START = a.HH_START WHERE a.SKL_ID = 'Q02' AND a.RPT_DT = '2026-11-18' AND a.HH_TM >= '09:00:00' AND a.HH_TM < '11:00:00';


-- RC5: Why is the email backlog growing since 19 Nov 2026?
SELECT SUM(RCVD) AS RCVD, SUM(HNDL) AS HNDL FROM EML_BKLG_D WHERE RPT_DT BETWEEN '2026-11-19' AND '2026-11-26';


-- W1: From the intranet IVR daily report, what were IVR containment and IVR errors on 18 Nov 2026?
SELECT ROUND(100.0 * SUM(IVR_SELF) / SUM(IVR_IN), 1) AS containment_pct, SUM(IVR_ERR) AS IVR_ERR FROM IVR_SUMMARY_HH WHERE RPT_DT = '2026-11-18';
