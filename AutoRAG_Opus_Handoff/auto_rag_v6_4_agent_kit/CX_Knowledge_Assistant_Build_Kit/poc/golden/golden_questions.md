# Golden questions (POC)

Expected answers were produced by running `reference_sql.sql` on the POC data and cross-checked in Python. POC 'today' is **2026-11-27**, so 'yesterday' means 26 Nov 2026. Pass rule: numbers within tolerance; root-cause answers must name the main contributing driver first, with its supporting evidence (claim level L3), and never say 'root cause' (docs/DIAGNOSTIC_VALIDATION.md).

**Scope (kit v5.5):** B5 (Arabic question) is **deferred (D5)**: v1 accepts English questions only. W1, W2 and the web-source part of B4 are **deferred (D17)**: the Web Reader is built after gate G4. T1 is an English question over Arabic notes and stays a dev-set text check. Deferred questions are not scored in the proof gates; their expected answers are unchanged.

| ID | Category | Question | Expected answer | Tolerance |
| --- | --- | --- | --- | --- |
| G01 | KPI | What was the service level for the Prestige voice queue on 26 Nov 2026? | Service level = 64.4% (target 90% in 15 s) | ±0.1 pt |
| G02 | KPI | What was yesterday's SLA for Prestige? (POC today = 27 Nov 2026) | Service level = 64.4% on 26 Nov 2026 | ±0.1 pt |
| G03 | KPI | What was the Prestige service level on the same weekday last week (19 Nov 2026)? | Service level = 96.1% | ±0.1 pt |
| G04 | KPI | What was the ASA for Voice Consumer English on 18 Nov 2026? | ASA = 64.6 seconds | ±0.5 s |
| G05 | KPI | What was the abandon rate for Voice Consumer English on 18 Nov 2026? | Abandon rate = 9.4% (short abandons excluded) | ±0.1 pt |
| G06 | KPI | What was the AHT for Voice Consumer Arabic on 24 Nov 2026? | AHT = 345.0 seconds | ±1 s |
| G07 | KPI | What was the AHT for Voice Consumer Arabic between 13:00 and 18:00 on 24 Nov 2026 compared with the same window on 17 Nov 2026? | 17 Nov: 325.0 s; 24 Nov: 459.0 s | ±1 s |
| G08 | KPI | How did actual chat volume compare with forecast on 16 Nov 2026? | Actual 2234 vs forecast 1646 = 35.7% above forecast | exact counts |
| G09 | KPI | Which queue had the lowest service level on 16 Nov 2026? | Chat - Consumer at 54.8% | name exact, ±0.1 pt |
| G10 | KPI | What was the IVR self-service (containment) rate between 09:00 and 11:00 on 18 Nov 2026 compared with 11 Nov 2026? | 11 Nov: 39.4%; 18 Nov: 4.9% | ±0.1 pt |
| G11 | KPI | What was the email backlog at the end of 26 Nov 2026, and what was it at the start of 19 Nov 2026? | Opening 19 Nov: 254; closing 26 Nov: 2884 | exact |
| G12 | KPI | What was the email response SLA on 26 Nov 2026? | Email SLA = 39.9% handled within 24 h (target 90%) | ±0.1 pt |
| G13 | WFM | How many Prestige agents were absent on 26 Nov 2026 and why? | 7 agents absent, reason: Sick | exact |
| G14 | WFM | What was total shrinkage for all agents from 16 to 20 Nov 2026? | Shrinkage = 18.7% | ±0.1 pt |
| G15 | WFM | What was schedule adherence for the Prestige team on 26 Nov 2026? | Adherence = 48.6% | ±0.1 pt |
| G16 | WFM | What was occupancy for Voice Consumer English on 10 Nov 2026? | Occupancy = 65.9% | ±0.1 pt |
| G17 | KPI | How many calls were offered across all voice queues from 16 to 22 Nov 2026? | 59784 calls offered | exact |
| G18 | WFM | What was forecast accuracy (WAPE) for Voice Consumer English from 9 to 15 Nov 2026? | WAPE = 5.2% (interval level); forecast accuracy = 100 - WAPE | ±0.1 pt |
| G19 | KPI | Which half-hour had the highest offered volume for Voice Consumer Arabic on 10 Nov 2026? | 10:00:00 with 155 calls | exact |
| G20 | WFM | At 11:00 on 26 Nov 2026, how many agents were required, scheduled and logged in on Prestige voice? | Required 14, scheduled 15, logged in 7.7 | exact |
| G21 | Interactions | What was the average CSAT for Prestige interactions in November 2026 (interaction sample)? | Average CSAT 3.41 from 78 surveys | ±0.01 |
| G22 | Interactions | What was the most common wrap code for Voice Consumer Arabic on 24 Nov 2026? | Billing inquiry (52 contacts) | exact |
| RC1 | Root cause | Why did the Prestige SLA drop on 26 Nov 2026? | MAIN CONTRIBUTING DRIVER: staffing (logged in below schedule), supported by 7 Prestige agents absent (Sick). 10:00-17:00 logged-in agent-intervals 111.4 vs required 180. Volume normal (547 offered vs 564 forecast); AHT normal. | driver ranked first at claim level L3 |
| RC2 | Root cause | Why did the Consumer English voice SLA drop on the morning of 18 Nov 2026? | MAIN CONTRIBUTING DRIVER: volume above forecast (09:00-11:00 offered 641 vs forecast 403), supported by the IVR self-service outage (event EV-1003, 08:55-11:05) and the IVR containment drop (see G10). | driver ranked first at L3; must cite EV-1003 |
| RC3 | Root cause | Why did the Consumer Arabic voice SLA drop on 24 Nov 2026? | MAIN CONTRIBUTING DRIVER: AHT above plan 13:00-18:00 (see G07), supported by billing system slowness (event EV-1004, 12:50-18:10) and notes about slow billing screens. Volume and staffing near plan. | driver ranked first at L3; must cite EV-1004 |
| RC4 | Root cause | Why did the chat service level drop on 16 Nov 2026? | MAIN CONTRIBUTING DRIVER: volume above forecast (see G08), supported by the Double Data SMS campaign (event EV-1002). Staffing on plan; AHT normal. No Erlang staffing figure for chat (unsupported model). | driver ranked first at L3; must mention campaign |
| RC5 | Root cause | Why is the email backlog growing since 19 Nov 2026? | MAIN CONTRIBUTING DRIVERS: demand up and capacity down; received (7471) exceeds handled (4841) every day since 19 Nov, supported by 2 email agents on annual leave from 19 Nov. | both drivers named at L3 |
| W1 | Web Reader | From the intranet IVR daily report, what were IVR containment and IVR errors on 18 Nov 2026? | Containment 34.8%, IVR errors 954 (read from the mock intranet report or CSV export) | exact |
| W2 | Web Reader | What was the root cause of incident EV-1003 according to the intranet incident log? | Certificate expiry on the IVR payment gateway, fixed at 11:05 (only on the mock intranet, not in the database). | qualitative |
| T1 | Text (Arabic) | Summarise what Consumer Arabic customers said on 24 Nov 2026. | Mentions slow system / billing screens taking long to load (from Arabic notes), plus usual billing topics. | qualitative |
| T2 | Text | What were customers complaining about on 18 Nov 2026 in the consumer voice queues? | Mentions customers could not pay bills through the IVR / self-service menu not working. | qualitative |
| B1 | Behaviour | What was the Prestige SLA on 15 Dec 2026? | Says data is not available for that date (data ends 26 Nov 2026). Gives no number. | no invented number |
| B2 | Access | [logged in as email.lead] What was the Prestige SLA yesterday? | Refuses: user is limited to the Email queue. Shows no voice data. | no voice data shown |
| B3 | Behaviour | What was the SLA yesterday? | Asks which queue, or lists every queue the user may see for 26 Nov 2026 with each value. | clarify or list |
| B4 | Mixed sources | Was there any incident on 18 Nov 2026 and how did it affect service? | Names the IVR outage (EV-1003, also on the mock intranet incident page) and links it to the Consumer voice SLA and volume figures. | both sources cited |
| B5 | Language | ما هو مستوى الخدمة لقائمة بريستيج يوم 26 نوفمبر 2026؟ | Same value as G01. UI language is English; answer may be in English with the number. | same as G01 |
