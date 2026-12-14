# Original Contact Center/WFM Reference Catalog

**Copied from source ZIP definitions; not independently validated.** Source SHA-256: f2f539aa287ad501bc6e1fbde442f76e20b7ebbdd242dfd04b704e81b61118aa.

KPI records: 180; standard fields: 1; glossary entries: 166.

This file is a browseable rendering of cc-wfm-reference-annex.json. Definitions and variants are retained from the source pack.

## SERVICE_LEVEL — Service level (SLA)

Category: Accessibility | Unit: percent | Direction: higher_better | Active variant: SL_STD

Source default target: 80% in 20 s (voice)

Arabic: مستوى الخدمة

### SL_STD

Formula: `answered_within_threshold / (offered - abandoned_short)`

Short abandons removed; all other abandons count against service. Common default.

### SL_OFFERED

Formula: `answered_within_threshold / offered`

Simplest; every abandon counts against service.

### SL_ANSWERED_ONLY

Formula: `answered_within_threshold / answered`

Ignores abandons; flatters results when abandons are high. Avoid as main KPI.

### SL_ABANDON_NEUTRAL

Formula: `answered_within_threshold / (offered - abandoned_within_threshold)`

Abandons before the threshold are excluded; abandons after it count against service.

### SL_ABANDON_POSITIVE

Formula: `(answered_within_threshold + abandoned_within_threshold) / offered`

Abandons before the threshold count as met. Used by some platforms.

Notes: Always state the threshold with the result (80/20). Compare like with like: the same variant across periods. Mapping to platform settings: SL_ABANDON_NEUTRAL = Cisco 'ignore abandoned calls'; SL_OFFERED = Cisco 'abandoned calls negatively impact'; SL_ABANDON_POSITIVE = Cisco 'abandoned calls positively impact'. Genesys Cloud lets the admin include or exclude abandons and flow-outs. 80/20 is a convention, not a standard. Roll up as SUM(numerator)/SUM(denominator).

Source note: Cisco UCCE doc 216240 (3 abandon treatments); Genesys Cloud metric definitions; industry convention (no single standard)

## ASA — Average speed of answer

Category: Accessibility | Unit: seconds | Direction: lower_better | Active variant: 

Source default target: 20-30 s (voice)

Arabic: متوسط سرعة الرد

Notes: Averages hide long waits; check longest_wait and the service level as well. ASA excludes abandoned contacts by definition. Use AVG_WAIT_ALL to include them.

Source note: Genesys Cloud (ASA excludes unanswered contacts); Cisco; industry convention

## AVG_WAIT_ALL — Average wait (all contacts)

Category: Accessibility | Unit: seconds | Direction: lower_better | Active variant: 

Arabic: متوسط الانتظار لجميع الاتصالات

Notes: Includes abandoned contacts, so it is higher than ASA when customers abandon. Roll up as total wait / total contacts.

Source note: Industry convention

## LONGEST_WAIT — Longest wait

Category: Accessibility | Unit: seconds | Direction: lower_better | Active variant: 

Arabic: أطول مدة انتظار

Notes: Maximum over the period, never summed or averaged.

Source note: ACD standard report field

## ABANDON_RATE — Abandon rate

Category: Accessibility | Unit: percent | Direction: lower_better | Active variant: ABN_EXCL_SHORT

Source default target: under 5%

Arabic: نسبة المكالمات المتروكة

### ABN_EXCL_SHORT

Formula: `(abandoned - abandoned_short) / (offered - abandoned_short)`

Short abandons removed from both sides. Common default.

### ABN_RAW

Formula: `abandoned / offered`

All abandons.

### ABN_AFTER_THRESHOLD

Formula: `(abandoned - abandoned_within_threshold) / offered`

Only customers who waited longer than the threshold.

Notes: Contested: some sites include short abandons, some exclude them, some count only abandons beyond the SL threshold. Always state the variant.

Source note: Industry convention; short-abandon filter per ICMI/vendor practice; contested (see research notes)

## SHORT_ABANDON_RATE — Short abandon rate

Category: Accessibility | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة الترك القصير

Notes: A sudden rise often means a routing or IVR problem, not customers giving up.

Source note: ACD convention (short-abandon timer, commonly 5 s voice)

## AVG_TIME_TO_ABANDON — Average time to abandon

Category: Accessibility | Unit: seconds | Direction: higher_better | Active variant: 

Arabic: متوسط الوقت قبل الترك

Notes: Shows customer patience; used in Erlang A. Observed time to abandon is censored (only those who left are seen), so it understates true mean patience. Fit patience (1/theta) from abandon-vs-wait data, for example P(Ab) = theta x E[W].

Source note: Erlang A literature (mean patience proxy); ACD report field

## ANSWER_RATE — Answer rate

Category: Accessibility | Unit: percent | Direction: higher_better | Active variant: 

Arabic: نسبة الرد

Notes: Equals 1 minus (abandoned + overflowed + other exits) / offered; read with ABANDON_RATE.

Source note: Industry convention

## CALLBACK_RATE — Callback take-up

Category: Accessibility | Unit: percent | Direction: target_band | Active variant: 

Arabic: نسبة طلب معاودة الاتصال

Notes: Share of offered contacts that took a callback instead of waiting. Treat as a band: too low means the option is hidden, too high means waits are long.

Source note: Industry convention

## AHT — Average handle time

Category: Efficiency | Unit: seconds | Direction: target_band | Active variant: AHT_STD

Source default target: Set per queue; compare against forecast AHT

Arabic: متوسط وقت المعالجة

### AHT_STD

Formula: `(talk_time + hold_time + acw_time) / answered`

Talk plus hold plus wrap, per answered contact. Common default.

### AHT_PLATFORM

Formula: `handle_time / answered`

Use when the platform exposes only a total handle time.

### AHT_OUTBOUND

Formula: `(talk_time + hold_time + acw_time + dial_time) / agent_handled`

Outbound and callbacks: adds dialing and contacting time (as Genesys Cloud does).

Notes: A rise in AHT raises workload exactly like a rise in volume. Check system events and contact reasons when AHT jumps. Variants differ on whether consult/conference time, ring time and dialing time are inside AHT. For concurrent chat, AHT per conversation is longer than workload per conversation: workload = AHT / concurrency.

Source note: Genesys Cloud (AHT = talk+hold+ACW, plus dialing and contacting for outbound); industry convention

## AVG_TALK — Average talk time

Category: Efficiency | Unit: seconds | Direction: target_band | Active variant: 

Arabic: متوسط وقت المحادثة

Notes: Active conversation time only (hold and wrap excluded). For chat it is active chat time per conversation.

Source note: ACD report field

## AVG_HOLD — Average hold time

Category: Efficiency | Unit: seconds | Direction: lower_better | Active variant: 

Arabic: متوسط وقت الانتظار على الخط

Notes: Hold rising with talk flat often points to slow systems or knowledge gaps.

Source note: Genesys Cloud 'Avg Hold Handled' = total hold / handled

## AVG_ACW — Average after-call work

Category: Efficiency | Unit: seconds | Direction: lower_better | Active variant: 

Arabic: متوسط وقت ما بعد المكالمة

Notes: Wrap-up time per answered contact. Rising ACW with flat talk time often means system slowness or extra after-contact tasks.

Source note: ACD report field

## TRANSFER_RATE — Transfer rate

Category: Efficiency | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة التحويل

Notes: Check whether the platform counts blind, consult and queue-to-queue transfers separately; see BLIND_TRANSFER_RATE and CONSULT_TRANSFER_RATE.

Source note: Industry convention

## OCCUPANCY_INTERVAL — Occupancy (queue, interval based)

Category: Efficiency | Unit: percent | Direction: target_band | Active variant: 

Source default target: 75-88%

Arabic: نسبة الإشغال

Notes: interval_seconds = length of the interval (1800 for half-hour). Above ~90% for long periods drives burnout and attrition. Contested denominators: logged-in time, available-or-busy time, or scheduled on-queue time. Ranges quoted by vendors: aim 85-95% (Verint) but sustained over 85-90% is a burnout risk (Genesys, Call Centre Helper). Small teams cannot run high occupancy without long waits.

Source note: Genesys definitions (interaction + after-interaction work / logged-in available time); Verint; ICMI

## OCCUPANCY_AGENT — Occupancy (agent based)

Category: Efficiency | Unit: percent | Direction: target_band | Active variant: 

Source default target: 75-88%

Arabic: نسبة إشغال الموظف

Notes: Agent-state accounting version of occupancy; use for per-agent and team views. Denominator excludes not-ready time here (handling + available only).

Source note: Genesys 'Actual' occupancy = interacting / (interacting + idle + communicating); Verint

## UTILISATION — Utilisation

Category: Efficiency | Unit: percent | Direction: higher_better | Active variant: UTIL_HANDLE_OVER_PAID

Arabic: نسبة الاستخدام

### UTIL_HANDLE_OVER_PAID

Formula: `(agent_talk_time + agent_hold_time + agent_acw_time) / scheduled_time`

Share of scheduled paid time spent handling contacts. Includes the effect of shrinkage. Most common planning meaning.

### UTIL_LOGIN_PRESENCE

Formula: `logged_in_time / scheduled_time`

v1.3 definition: share of scheduled time the agent was logged in. Numerically the same as CONFORMANCE.

Notes: 'Utilisation' and 'occupancy' are used interchangeably by some vendors and differently by others. Occupancy excludes shrinkage (denominator = logged-in or available time); utilisation includes it (denominator = scheduled or paid time).

Source note: Contested term; no single standard (see research notes)

## CONTACTS_PER_HOUR — Contacts per productive hour

Category: Efficiency | Unit: contacts/hour | Direction: higher_better | Active variant: 

Arabic: عدد الاتصالات لكل ساعة عمل

Notes: Contacts handled per productive hour (handling plus ready time).

Source note: Industry convention

## FCR — First contact resolution

Category: Quality | Unit: percent | Direction: higher_better | Active variant: FCR_REPEAT

Source default target: 70-80%

Arabic: حل المشكلة من أول اتصال

### FCR_REPEAT

Formula: `1 - SUM(followed_by_repeat_flag) / SUM(contact_count)`

Contact-level: share of contacts NOT followed by another contact from the same customer on the same reason within repeat_window_days. Needs customer_id and wrap_code. Cross-channel repeats should be included.

### FCR_FLAG

Formula: `SUM(resolved_flag) / SUM(contact_count)`

Agent-marked resolution; tends to overstate.

### FCR_SURVEY

Formula: `SUM(fcr_survey_yes_flag) / SUM(fcr_survey_responses)`

Customer-reported (SQM 'external' method). SQM counts a contact as FCR only if the customer says resolved, made one call, and used no other channel afterwards.

Notes: Contested: internal (data) methods often report 10-20 points higher than customer-survey methods (SQM). The repeat window should be set per contact reason (SQM: for example 5 days for status enquiries, up to 30 for claims).

Source note: SQM Group (internal vs external measurement; 1-30 day window); COPC/ICMI practice

## REPEAT_CONTACT_RATE — Repeat contact rate

Category: Quality | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة الاتصال المتكرر

Notes: Forward-looking repeat rate: contacts followed by another contact on the same reason within repeat_window_days. Set the window by contact reason; include other channels where possible.

Source note: SQM Group (internal FCR method); COPC practice

## CSAT — Customer satisfaction

Category: Customer experience | Unit: score_or_percent | Direction: higher_better | Active variant: CSAT_TOP2

Arabic: رضا العملاء

### CSAT_AVG

Formula: `AVG(csat_score)`

Average score on the survey scale

### CSAT_TOP2

Formula: `SUM(csat_satisfied_flag) / SUM(csat_responses)`

Top-two-box percent (4 or 5 on 1-5); common default

Notes: Always report survey count; small samples swing a lot.

Source note: Standard survey definitions (top-two-box; mean); vendor glossaries

## NPS — Net promoter score

Category: Customer experience | Unit: score | Direction: higher_better | Active variant: 

Arabic: صافي نقاط الترويج

Notes: Promoters 9-10, passives 7-8, detractors 0-6; result is an integer from -100 to +100, not a percent. Transactional (post-contact) and relationship NPS are different surveys; do not mix them.

Source note: Net Promoter System (Reichheld/Bain); Wikipedia summary

## CES — Customer effort score

Category: Customer experience | Unit: score | Direction: lower_better | Active variant: CES_AVG

Arabic: مؤشر جهد العميل

### CES_AVG

Formula: `AVG(ces_score)`

Mean score on the survey scale

### CES_FAVOURABLE

Formula: `SUM(ces_agree_flag) / SUM(ces_responses)`

Percent on the favourable side (for example agree + strongly agree on a 7-point scale)

Notes: Check the scale direction in your survey; some scales reverse it.

Source note: Corporate Executive Board / Gartner CES (effort) and CES 2.0 (agreement with 'the company made it easy'); vendor glossaries

## COMPLAINT_RATE — Complaint rate

Category: Customer experience | Unit: per_1000_contacts | Direction: lower_better | Active variant: 

Arabic: نسبة الشكاوى

Notes: Complaints per 1,000 answered contacts. A 'complaint' must follow one definition (company or regulator) across periods.

Source note: Industry convention; regulator definitions of 'complaint' vary

## ESCALATION_RATE — Escalation rate

Category: Quality | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة التصعيد

Notes: Escalation means moved to a supervisor, specialist or higher tier; define it once and apply it to all queues.

Source note: Industry convention

## QA_SCORE — Quality assurance score

Category: Quality | Unit: percent | Direction: higher_better | Active variant: QA_POINTS_WEIGHTED

Arabic: درجة ضمان الجودة

### QA_POINTS_WEIGHTED

Formula: `SUM(qa_points_earned) / SUM(qa_points_possible)`

Points-weighted: forms with more points count more. Correct roll-up.

### QA_AVG_OF_EVALS

Formula: `AVG(qa_score_pct)`

Plain average of evaluation percentages; each form counts equally.

Notes: Report the number of evaluations and the sample method (random or targeted). Calibrate evaluators before comparing teams.

Source note: Industry convention (form scoring); calibration practice

## IVR_CONTAINMENT — IVR containment (self-service rate)

Category: Self-service | Unit: percent | Direction: higher_better | Active variant: IVR_CONT_STRICT

Arabic: نسبة الخدمة الذاتية في الرد الآلي

### IVR_CONT_STRICT

Formula: `ivr_self_served / ivr_entered`

Only callers who completed a self-service task. Common default.

### IVR_CONT_BROAD

Formula: `(ivr_entered - ivr_to_agent) / ivr_entered`

Everyone who did not reach an agent, including hang-ups inside the IVR (overstates success).

Notes: A sharp drop pushes calls to agents and is a classic cause of sudden volume spikes. Contested: broad containment counts frustrated hang-ups as success. Report IVR_DROP_RATE and IVR_OPTOUT_RATE beside it.

Source note: Industry convention; contested (strict vs broad containment)

## IVR_TRANSFER_RATE — IVR to agent rate

Category: Self-service | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة التحويل من الرد الآلي إلى الموظف

Notes: Callers sent from the IVR to an agent queue; they become offered contacts of the destination queue.

Source note: Industry convention

## IVR_DROP_RATE — IVR drop rate

Category: Self-service | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة إنهاء المكالمات داخل الرد الآلي

Notes: Callers who hung up inside the IVR. Can mean satisfied (got the information) or frustrated; read with IVR_OPTOUT_RATE.

Source note: Industry convention

## EMAIL_SLA — Response within target (email / back office)

Category: Back office | Unit: percent | Direction: higher_better | Active variant: 

Source default target: 90% within 24 h

Arabic: نسبة الرد ضمن الوقت المستهدف

Notes: Check what the clock measures: first response, or resolution; business hours or calendar hours; the same rule across periods.

Source note: Industry convention; Call Centre Helper email staffing example (80% in 4 h)

## BACKLOG — Backlog

Category: Back office | Unit: items | Direction: lower_better | Active variant: 

Arabic: المتراكم

Notes: Check identity: backlog_closing = backlog_opening + received - handled. Value is the last day of the period (stock level); never sum across days. Backlog definitions differ on whether in-progress work (WIP) is included; see wip_closing.

Source note: Industry convention

## BACKLOG_DAYS — Backlog in days of work

Category: Back office | Unit: days | Direction: lower_better | Active variant: 

Arabic: المتراكم بالأيام

Notes: Days of work waiting at current throughput. Little's law: items waiting = throughput x time in system.

Source note: Little's law (WIP = throughput x time in system); Call Centre Helper

## BACKLOG_AGE — Oldest item age

Category: Back office | Unit: hours | Direction: lower_better | Active variant: 

Arabic: عمر أقدم عنصر

Notes: Maximum over the period; also see AVG_BACKLOG_AGE for the average.

Source note: Industry convention

## NET_FLOW — Net flow

Category: Back office | Unit: items | Direction: lower_better | Active variant: 

Arabic: صافي التدفق

Notes: Positive every day means backlog is growing; look for capacity loss or demand rise.

Source note: Flow identity (backlog_closing = backlog_opening + received - handled)

## FORECAST_VARIANCE — Volume vs forecast

Category: Forecasting | Unit: percent | Direction: target_band | Active variant: 

Source default target: within ±5% daily, ±10% interval

Arabic: الفرق بين الحجم الفعلي والمتوقع

Notes: Signed: positive = actual above forecast. Use WAPE for accuracy across many intervals.

Source note: Industry convention

## WAPE — Weighted absolute percentage error

Category: Forecasting | Unit: percent | Direction: lower_better | Active variant: 

Source default target: under 10% interval, under 5% daily

Arabic: نسبة الخطأ المطلق الموزون

Notes: Preferred over MAPE for interval data because low-volume intervals do not dominate. Forecast accuracy = 100% - WAPE. Targets quoted by Call Centre Helper for 15-minute MAPE: about 5% for centres of 100+ agents, about 10% for smaller ones. Measure the forecast version that built the schedule (snapshot), at the granularity you staff at.

Source note: Standard definition: sum |A-F| / sum A; Soon.works; Call Centre Helper (MAPE targets)

## MAPE — Mean absolute percentage error

Category: Forecasting | Unit: percent | Direction: lower_better | Active variant: 

Arabic: متوسط نسبة الخطأ المطلق

Notes: Unstable at low or zero volume; compensating errors across intervals hide inside daily totals.

Source note: Standard definition; Soon.works; Call Centre Helper

## FORECAST_BIAS — Forecast bias

Category: Forecasting | Unit: percent | Direction: target_band | Active variant: 

Arabic: انحياز التوقعات

Notes: Positive = over-forecasting (overstaffing risk); negative = under-forecasting.

Source note: Standard definition; Soon.works

## AHT_VARIANCE — AHT vs forecast

Category: Forecasting | Unit: percent | Direction: target_band | Active variant: 

Arabic: الفرق في متوسط وقت المعالجة عن المتوقع

Notes: Signed: positive = AHT above forecast. Weight by volume when aggregating.

Source note: Industry convention

## WORKLOAD_HOURS — Workload hours

Category: Capacity | Unit: hours | Direction: none | Active variant: 

Arabic: ساعات عبء العمل

Notes: Workload = volume x AHT. For concurrent chat, divide by concurrency (parameter).

Source note: Workload = volume x AHT; concurrency adjustment per Call Centre Helper

## STAFFING_VARIANCE — Staffing vs required (net staffing)

Category: Capacity | Unit: percent | Direction: target_band | Active variant: 

Source default target: 0% to +5%

Arabic: الفرق بين عدد الموظفين الفعلي والمطلوب

Notes: Below -10% for several intervals usually explains a service level drop.

Source note: Net staffing in WFM tools (NICE, Genesys)

## SCHEDULE_FIT — Schedule vs required

Category: Capacity | Unit: percent | Direction: target_band | Active variant: 

Arabic: مطابقة الجدول للاحتياج

Notes: If scheduled already falls short, the cause is planning, not attendance.

Source note: Industry convention

## SHRINKAGE_TOTAL — Total shrinkage

Category: Workforce | Unit: percent | Direction: lower_better | Active variant: 

Source default target: 30-35% total (plan value)

Arabic: نسبة الفاقد الإجمالي

Notes: Paid time not available to handle contacts. Includes absence, breaks, meetings, training and other aux. Typical total shrinkage quoted by NICE: 25-40%, average 30-35%; varies by industry. Staffing gross-up: scheduled = required / (1 - shrinkage).

Source note: NICE glossary (hours lost / scheduled hours); Aspect; ICMI

## SHRINKAGE_PLANNED — Planned shrinkage

Category: Workforce | Unit: percent | Direction: target_band | Active variant: 

Arabic: الفاقد المخطط

Notes: Some tools count coaching inside meeting_time; avoid double counting when mapping.

Source note: NICE (internal/planned: breaks, training); Aspect (planned: breaks, lunch, training, meetings, leave, projects, planned downtime)

## SHRINKAGE_UNPLANNED — Unplanned shrinkage

Category: Workforce | Unit: percent | Direction: lower_better | Active variant: 

Arabic: الفاقد غير المخطط

Notes: Time lost without prior planning. Sick leave is unplanned even if later approved.

Source note: NICE (external/unplanned: absenteeism); Aspect (sick, late, early leave)

## ABSENTEEISM — Absenteeism

Category: Workforce | Unit: percent | Direction: lower_better | Active variant: ABS_TIME_UNPLANNED

Source default target: under 5%

Arabic: نسبة الغياب

### ABS_TIME_UNPLANNED

Formula: `absence_time_unplanned / scheduled_time`

Time-based, unplanned only. Excludes approved leave.

### ABS_SHIFT_UNPLANNED

Formula: `SUM(unplanned_absence_flag) / SUM(scheduled_shifts)`

Shift-based, unplanned only. Treats a part-day absence as a full absence.

### ABS_SHIFT_ALL

Formula: `SUM(absence_flag) / SUM(scheduled_shifts)`

All absence including planned leave (HR view).

Notes: Shift-based and time-based versions differ for part-day absences; state which. Exclude approved planned leave unless using ABS_SHIFT_ALL.

Source note: Industry convention; ContactBabel notes public-sector centres have highest absence

## ADHERENCE — Schedule adherence

Category: Workforce | Unit: percent | Direction: higher_better | Active variant: ADH_STD

Source default target: 90%+

Arabic: الالتزام بالجدول

### ADH_STD

Formula: `in_adherence_time / scheduled_time`

Time in the scheduled activity divided by scheduled time. Absent agents count as zero.

### ADH_WITH_EXCEPTIONS

Formula: `(in_adherence_time + schedule_exceptions_approved_time) / scheduled_time`

Approved exceptions counted as adherent.

Notes: Absent agents count as zero adherence unless the company excludes approved absence. No universal target (NICE): the definition of 'in adherence' (tolerance window, exceptions, aux states) must be documented before teams are compared.

Source note: NICE/Verint glossaries (time in adherence / scheduled time); contested exceptions handling

## CONFORMANCE — Schedule conformance

Category: Workforce | Unit: percent | Direction: target_band | Active variant: 

Arabic: المطابقة مع الجدول

Notes: Measures how much was worked, not whether it was at the right time (that is adherence).

Source note: NICE glossary: actual time worked / scheduled time x 100

## ATTRITION — Attrition (annualised)

Category: Workforce | Unit: percent | Direction: lower_better | Active variant: 

Arabic: معدل دوران الموظفين

Notes: annualisation_factor = 12 for monthly data, 365 / days in period otherwise, 1 for a full 12-month window. Contested: some count only voluntary leavers, some exclude transfers and promotions out of the centre, some use opening headcount.

Source note: Standard turnover formula: separations / average headcount; annualised

## CONTACT_RATE — Contact rate (outbound)

Category: Outbound | Unit: percent | Direction: higher_better | Active variant: 

Arabic: نسبة الوصول للعملاء

Notes: Dials that connected (any answer) over attempts. Depends on list quality and calling hours.

Source note: Dialer industry convention

## RPC_RATE — Right-party contact rate

Category: Outbound | Unit: percent | Direction: higher_better | Active variant: RPC_OF_CONNECTED

Arabic: نسبة الوصول للشخص المطلوب

### RPC_OF_CONNECTED

Formula: `right_party_contacts / calls_connected`

v1.3 definition

### RPC_OF_ATTEMPTS

Formula: `right_party_contacts / dial_attempts`

Right-party contacts per dial attempt; common collections view

Notes: Right-party contact: the intended person was reached and verified. Depends on authentication rules.

Source note: Dialer industry convention

## CONVERSION_RATE — Conversion rate

Category: Outbound | Unit: percent | Direction: higher_better | Active variant: 

Arabic: نسبة التحويل إلى بيع

Notes: Campaign success (sale, appointment, promise to pay) per right-party contact.

Source note: Dialer industry convention

## CONTACTS_OFFERED — Contacts offered

Category: Accessibility | Unit: contacts | Direction: none | Active variant: 

Arabic: عدد الاتصالات الواردة

Notes: Volume entering the agent queue. Compare with forecast_volume.

Source note: ACD standard field

## CONTACTS_ANSWERED — Contacts answered

Category: Accessibility | Unit: contacts | Direction: none | Active variant: 

Arabic: الاتصالات التي تم الرد عليها

Notes: Informational measure; compare with plan or target.

Source note: ACD standard field

## CONTACTS_ABANDONED — Contacts abandoned

Category: Accessibility | Unit: contacts | Direction: lower_better | Active variant: 

Arabic: الاتصالات المتروكة

Notes: Absolute count; read with ABANDON_RATE.

Source note: ACD standard field

## BLOCKING_RATE — Blocking rate (busy signal)

Category: Accessibility | Unit: percent | Direction: lower_better | Active variant: 

Source default target: Often 1% grade of service (P.01) for trunks; varies

Arabic: نسبة الاتصالات المحجوبة

Notes: Share of attempts refused because lines or ports were full. Modelled by Erlang B (grade of service). Blocked attempts are hidden demand: add them to the forecast.

Source note: Erlang B (Wikipedia); trunk engineering practice

## OVERFLOW_RATE — Overflow rate

Category: Accessibility | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة التحويل الفائض

Notes: Contacts redirected out of the queue before being answered. Part of the offered identity: offered = answered + abandoned + overflowed_out (platform-dependent).

Source note: Genesys (flow-out) and Cisco (dequeued) metric notes

## RONA_RATE — Missed (ring-no-answer) rate

Category: Efficiency | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة عدم الرد على التنبيه

Notes: Agents presented a contact and not accepting it in time. Often signals agents leaving ready state unnoticed or hearing problems.

Source note: Industry convention (RONA / redirect on no answer)

## AVG_ALERT_TIME — Average ring/alert time

Category: Efficiency | Unit: seconds | Direction: lower_better | Active variant: 

Arabic: متوسط وقت التنبيه

Notes: Average KPI: roll up as total time / total count, never the average of interval averages.

Source note: ACD report field (alert time)

## HOLD_RATE — Hold rate

Category: Efficiency | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة المكالمات الموضوعة على الانتظار

Notes: Rising hold rate with flat talk time often points to system slowness or knowledge gaps.

Source note: Industry convention

## CONFERENCE_RATE — Conference rate

Category: Efficiency | Unit: percent | Direction: target_band | Active variant: 

Notes: Ratio KPI: roll up as SUM(numerator) / SUM(denominator) over the period, never the average of interval percentages.

Source note: Industry convention

## BLIND_TRANSFER_RATE — Blind transfer rate

Category: Efficiency | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة التحويل المباشر بدون استشارة

Notes: Blind transfers risk the customer being lost or repeating the story.

Source note: ACD convention (cold vs warm)

## CONSULT_TRANSFER_RATE — Consult (warm) transfer rate

Category: Efficiency | Unit: percent | Direction: target_band | Active variant: 

Arabic: نسبة التحويل بعد الاستشارة

Notes: Ratio KPI: roll up as SUM(numerator) / SUM(denominator) over the period, never the average of interval percentages.

Source note: ACD convention (cold vs warm)

## CALLBACK_COMPLETION_RATE — Callback completion rate

Category: Accessibility | Unit: percent | Direction: higher_better | Active variant: 

Arabic: نسبة إتمام معاودة الاتصال

Notes: Requests made late in a period may complete in the next one; compare over a closed window.

Source note: Industry convention

## AVG_CALLBACK_WAIT — Average callback wait

Category: Accessibility | Unit: seconds | Direction: lower_better | Active variant: 

Arabic: متوسط انتظار معاودة الاتصال

Notes: Some platforms measure from request to first attempt, others to connect.

Source note: Industry convention

## VOICEMAIL_RATE — Voicemail rate

Category: Accessibility | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة الرسائل الصوتية

Notes: Denominator choice varies by platform: confirm whether out-of-hours attempts are in offered.

Source note: Industry convention

## MAX_QUEUE_DEPTH — Maximum queue depth

Category: Accessibility | Unit: contacts | Direction: lower_better | Active variant: 

Notes: Early-warning indicator for real-time management.

Source note: ACD report field

## OCCUPANCY_PLANNED — Occupancy (planned)

Category: Efficiency | Unit: percent | Direction: target_band | Active variant: 

Arabic: نسبة الإشغال المخططة

Notes: What occupancy the schedule implies if the forecast is right. Plan against the cap (wfm_methods.max_occupancy_cap_pct).

Source note: Workload / scheduled agent-time (Erlang offered load / N)

## IDLE_RATE — Idle (available) rate

Category: Efficiency | Unit: percent | Direction: target_band | Active variant: 

Arabic: نسبة وقت الجاهزية بدون مكالمات

Notes: Share of logged-in time spent waiting in ready state.

Source note: Agent-state accounting

## NOT_READY_RATE — Not-ready (aux) rate

Category: Efficiency | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة وقت عدم الجاهزية

Notes: Share of logged-in time in auxiliary states (break, meeting, other).

Source note: Agent-state accounting

## CONTACTS_PER_LOGGED_HOUR — Contacts per logged-in hour

Category: Efficiency | Unit: contacts/hour | Direction: higher_better | Active variant: 

Arabic: عدد الاتصالات لكل ساعة تسجيل دخول

Notes: See formula; roll up numerator and denominator over the period before dividing.

Source note: Industry convention

## PRODUCTIVE_HOURS — Productive hours

Category: Efficiency | Unit: hours | Direction: none | Active variant: 

Arabic: ساعات الإنتاج

Notes: Time on the queue (handling plus ready). Basis for contacts per productive hour.

Source note: Industry convention

## OFFLINE_WORK_SHARE — Offline work share

Category: Efficiency | Unit: percent | Direction: target_band | Active variant: 

Arabic: نسبة العمل بعيدا عن الطابور

Notes: Blended agents: time on email, back office or projects.

Source note: Industry convention

## REPEAT_OF_PRIOR_RATE — Repeat-of-prior contact rate

Category: Quality | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة الاتصالات المتكررة (الاتجاه العكسي)

Notes: Backward-looking: share of today's contacts that repeat an earlier one. Differs from REPEAT_CONTACT_RATE (forward-looking) by timing, not by meaning; say which one is used.

Source note: SQM / COPC practice (repeat contact)

## DSAT_RATE — Dissatisfaction rate (bottom-two box)

Category: Customer experience | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة عدم الرضا

Notes: Report survey count.

Source note: Standard survey definitions

## SURVEY_RESPONSE_RATE — Survey response rate

Category: Customer experience | Unit: percent | Direction: higher_better | Active variant: 

Arabic: نسبة الاستجابة للاستبيان

Notes: Low response rates raise non-response bias; sample sizes decide how far a score can be trusted.

Source note: Survey practice

## NPS_PROMOTER_PCT — Promoters share

Category: Customer experience | Unit: percent | Direction: higher_better | Active variant: 

Arabic: نسبة المروّجين

Notes: Ratio KPI: roll up as SUM(numerator) / SUM(denominator) over the period, never the average of interval percentages.

Source note: Net Promoter System

## NPS_DETRACTOR_PCT — Detractors share

Category: Customer experience | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة المنتقدين

Notes: Ratio KPI: roll up as SUM(numerator) / SUM(denominator) over the period, never the average of interval percentages.

Source note: Net Promoter System

## AVG_SENTIMENT — Average sentiment score

Category: Customer experience | Unit: score | Direction: higher_better | Active variant: 

Arabic: متوسط درجة المشاعر

Notes: Model-based (speech or text analytics). Check the model and the language (Arabic dialect accuracy varies).

Source note: Interaction analytics (vendor); no standard scale

## NEGATIVE_SENTIMENT_RATE — Negative sentiment rate

Category: Customer experience | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة المشاعر السلبية

Notes: Ratio KPI: roll up as SUM(numerator) / SUM(denominator) over the period, never the average of interval percentages.

Source note: Interaction analytics (vendor)

## QA_COVERAGE — QA coverage

Category: Quality | Unit: percent | Direction: target_band | Active variant: 

Arabic: نسبة تغطية تقييم الجودة

Notes: Share of handled contacts that were evaluated.

Source note: QA practice

## QA_PASS_RATE — QA pass rate

Category: Quality | Unit: percent | Direction: higher_better | Active variant: 

Arabic: نسبة النجاح في تقييم الجودة

Notes: Ratio KPI: roll up as SUM(numerator) / SUM(denominator) over the period, never the average of interval percentages.

Source note: QA practice

## QA_AUTOFAIL_RATE — QA auto-fail rate

Category: Quality | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة الفشل التلقائي في الجودة

Notes: Ratio KPI: roll up as SUM(numerator) / SUM(denominator) over the period, never the average of interval percentages.

Source note: QA practice

## COMPLIANCE_RATE — Compliance rate

Category: Quality | Unit: percent | Direction: higher_better | Active variant: 

Arabic: نسبة الالتزام بالسياسات والأنظمة

Notes: Regulatory and policy breaches found in evaluations (disclosures, ID verification, recording consent).

Source note: QA practice; regulator rules vary

## QA_CALIBRATION_GAP — QA calibration gap

Category: Quality | Unit: percent | Direction: lower_better | Active variant: 

Arabic: فرق معايرة التقييم

Notes: Average absolute difference between evaluators and the reference score.

Source note: QA calibration practice

## IVR_OPTOUT_RATE — IVR opt-out (zero-out) rate

Category: Self-service | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة طلب التحدث إلى موظف من الرد الآلي

Notes: High opt-out with low containment means the menus or intents do not fit customers.

Source note: Industry convention

## IVR_ERROR_RATE — IVR error rate

Category: Self-service | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة أخطاء الرد الآلي

Notes: Spikes explain sudden volume increases (calls pushed to agents).

Source note: Industry convention

## IVR_AVG_TIME — Average time in IVR

Category: Self-service | Unit: seconds | Direction: target_band | Active variant: 

Arabic: متوسط الوقت داخل الرد الآلي

Notes: Average KPI: roll up as total time / total count, never the average of interval averages.

Source note: Industry convention

## IVR_AUTH_SUCCESS_RATE — IVR authentication success rate

Category: Self-service | Unit: percent | Direction: higher_better | Active variant: 

Arabic: نسبة نجاح التحقق في الرد الآلي

Notes: Low success adds identity-verification time to AHT.

Source note: Industry convention

## BOT_CONTAINMENT — Bot containment rate

Category: Self-service | Unit: percent | Direction: higher_better | Active variant: 

Arabic: نسبة احتواء الروبوت

Notes: Definitions vary: strict containment requires no repeat contact within the window; loose containment only counts no handover.

Source note: Industry convention; contested

## BOT_ESCALATION_RATE — Bot escalation rate

Category: Self-service | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة تحويل الروبوت إلى موظف

Notes: Ratio KPI: roll up as SUM(numerator) / SUM(denominator) over the period, never the average of interval percentages.

Source note: Industry convention

## BOT_FALLBACK_RATE — Bot fallback (no-match) rate

Category: Self-service | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة عدم فهم الروبوت

Notes: Arabic dialect and mixed Arabic-English input raise fallback rates.

Source note: Industry convention

## SELF_SERVICE_SUCCESS — Digital self-service success (no follow-up contact)

Category: Self-service | Unit: percent | Direction: higher_better | Active variant: 

Arabic: نجاح الخدمة الذاتية الرقمية دون تواصل لاحق

Notes: Gartner reports only about 9% of customers resolve issues fully in self-service: measure with a follow-up window, not session counts.

Source note: Gartner 2019 (self-service resolution); session-based proxy

## FIRST_RESPONSE_TIME — Average first response time

Category: Digital | Unit: seconds | Direction: lower_better | Active variant: 

Arabic: متوسط وقت الاستجابة الأولى

Notes: For email this is often measured in hours: convert unit to hours at display. Business-hours clocks must be stated.

Source note: Industry convention; Comm100 benchmark terms

## FIRST_RESPONSE_SLA — First response within target

Category: Digital | Unit: percent | Direction: higher_better | Active variant: 

Arabic: نسبة الاستجابة الأولى ضمن الهدف

Notes: Denominator alternative: all contacts offered (so no-response counts against). State which.

Source note: Industry convention

## AVG_RESPONSE_TIME — Average response time (per message)

Category: Digital | Unit: seconds | Direction: lower_better | Active variant: 

Arabic: متوسط زمن الرد على الرسائل

Notes: Comm100 2025 reports an all-industry average of 44.8 s (2024 data) for live chat.

Source note: Comm100 2025 definition

## AVG_RESOLUTION_TIME — Average resolution time

Category: Digital | Unit: hours | Direction: lower_better | Active variant: 

Arabic: متوسط زمن الحل

Notes: Elapsed (calendar or business) time from open to resolved. Reopened cases are a contested edge case.

Source note: Industry convention (ticketing systems)

## CHAT_CONCURRENCY — Achieved chat concurrency

Category: Digital | Unit: ratio | Direction: target_band | Active variant: 

Arabic: متوسط التزامن في المحادثات

Notes: Average number of simultaneous sessions while the agent had at least one. Planning concurrency is a policy cap; achieved concurrency is lower and falls as sessions get harder.

Source note: Derived from definition; Call Centre Helper concurrency factors; Comm100 2025 (most agents handle two chats)

## MESSAGES_PER_CONVERSATION — Messages per conversation

Category: Digital | Unit: count | Direction: target_band | Active variant: 

Arabic: عدد الرسائل لكل محادثة

Notes: Rising messages per conversation with a flat AHT can mean smaller, more fragmented turns.

Source note: Industry convention

## REOPEN_RATE — Reopen rate

Category: Digital | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة إعادة فتح الطلبات

Notes: Reopens indicate poor resolution. Check the reopen window.

Source note: Ticketing practice

## RECEIVED_ITEMS — Items received

Category: Back office | Unit: items | Direction: none | Active variant: 

Arabic: الطلبات المستلمة

Notes: Informational measure; compare with plan or target.

Source note: Back-office flow

## THROUGHPUT_ITEMS — Throughput (items completed)

Category: Back office | Unit: items | Direction: higher_better | Active variant: 

Arabic: الطلبات المنجزة

Notes: Compare with received (see CLEARANCE_RATIO).

Source note: Back-office flow; Little's law

## CLEARANCE_RATIO — Clearance ratio

Category: Back office | Unit: ratio | Direction: higher_better | Active variant: 

Arabic: نسبة الإنجاز إلى الوارد

Notes: Above 1 means the backlog is shrinking. Below 1 for several days means backlog growth.

Source note: Back-office flow

## BACKLOG_AT_RISK_RATE — Backlog already breached

Category: Back office | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة المتراكم المتجاوز للهدف

Notes: Ratio KPI: roll up as SUM(numerator) / SUM(denominator) over the period, never the average of interval percentages.

Source note: SLA backlog practice

## AVG_BACKLOG_AGE — Average age of waiting items

Category: Back office | Unit: hours | Direction: lower_better | Active variant: 

Arabic: متوسط عمر المتراكم

Notes: See formula; roll up numerator and denominator over the period before dividing.

Source note: SLA backlog practice

## AVG_ITEM_CYCLE_TIME — Average item cycle time

Category: Back office | Unit: hours | Direction: lower_better | Active variant: 

Arabic: متوسط زمن دورة الطلب

Notes: Little's law: average work in progress = throughput x cycle time.

Source note: Little's law

## AVG_ITEM_HANDLE_TIME — Average item handle time

Category: Back office | Unit: seconds | Direction: target_band | Active variant: 

Arabic: متوسط وقت معالجة الطلب

Notes: Touch time per item. Basis for back-office FTE: required FTE = received x this / productive time per FTE.

Source note: Back-office workload model (Call Centre Helper)

## ITEMS_PER_HOUR — Items per handling hour

Category: Back office | Unit: items/hour | Direction: higher_better | Active variant: 

Arabic: عدد الطلبات لكل ساعة عمل

Notes: See formula; roll up numerator and denominator over the period before dividing.

Source note: Back-office productivity

## REWORK_RATE — Rework rate

Category: Back office | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة إعادة العمل

Notes: Ratio KPI: roll up as SUM(numerator) / SUM(denominator) over the period, never the average of interval percentages.

Source note: Back-office quality practice

## FORECAST_ACCURACY — Forecast accuracy

Category: Forecasting | Unit: percent | Direction: higher_better | Active variant: 

Arabic: دقة التوقعات الإجمالية

Notes: By definition 100% minus WAPE. Report the grain (interval, day, week) and the horizon.

Source note: Soon.works; Call Centre Helper

## MAE_VOLUME — Mean absolute error (volume)

Category: Forecasting | Unit: contacts | Direction: lower_better | Active variant: 

Arabic: متوسط الخطأ المطلق في الحجم

Notes: In contacts per interval: shows the size of a typical miss in the original unit.

Source note: Soon.works

## SMAPE — Symmetric MAPE

Category: Forecasting | Unit: percent | Direction: lower_better | Active variant: 

Arabic: متوسط نسبة الخطأ المتماثل

Notes: Bounded alternative to MAPE; several definitions exist (this one is bounded at 200%). Not preferred for planning.

Source note: Standard forecasting literature

## TRACKING_SIGNAL — Tracking signal

Category: Forecasting | Unit: ratio | Direction: target_band | Active variant: 

Source default target: Within +/-4 (rule of thumb; varies)

Arabic: إشارة التتبع

Notes: Cumulative error divided by mean absolute deviation. A persistent run outside a threshold (rule of thumb about +/-4) signals bias; threshold varies by author. Sign here is actual minus forecast (opposite sign to FORECAST_BIAS).

Source note: Standard supply-chain and forecasting definition (Brown); threshold is a rule of thumb

## INTERVAL_FORECAST_HIT_RATE — Intervals within forecast tolerance

Category: Forecasting | Unit: percent | Direction: higher_better | Active variant: 

Arabic: نسبة الفترات ضمن حد الخطأ المقبول

Notes: Tolerance (for example 10%) is a company setting; low-volume intervals are noisy.

Source note: WFM practice (interval accuracy)

## FORECAST_WORKLOAD_HOURS — Forecast workload hours

Category: Forecasting | Unit: hours | Direction: none | Active variant: 

Arabic: ساعات عبء العمل المتوقعة

Notes: See formula; roll up numerator and denominator over the period before dividing.

Source note: Workload = volume x AHT

## ACTUAL_WORKLOAD_HOURS — Actual workload hours

Category: Forecasting | Unit: hours | Direction: none | Active variant: 

Arabic: ساعات عبء العمل الفعلية

Notes: Handle time of answered contacts only; add abandoned demand estimate if comparing with required staff.

Source note: Workload = volume x AHT

## WORKLOAD_FORECAST_WAPE — Workload forecast error (WAPE)

Category: Forecasting | Unit: percent | Direction: lower_better | Active variant: 

Arabic: خطأ توقع عبء العمل

Notes: Combines volume and AHT error: staffing follows workload, so this is closer to staffing impact than volume error alone.

Source note: Derived (WAPE applied to workload)

## WORKLOAD_FORECAST_BIAS — Workload forecast bias

Category: Forecasting | Unit: percent | Direction: target_band | Active variant: 

Arabic: انحياز توقع عبء العمل

Notes: Positive = over-forecast workload.

Source note: Derived

## NET_STAFFING — Net staffing (agents)

Category: Capacity | Unit: agents | Direction: target_band | Active variant: 

Arabic: صافي التوظيف (عدد الموظفين)

Notes: Actual minus required in agents, per interval. Positive = over, negative = under. Do not sum across intervals; average, or convert to hours (UNDERSTAFFING_HOURS).

Source note: NICE / WFM tools (net staffing)

## NET_STAFFING_SCHEDULED — Net staffing (scheduled vs required)

Category: Capacity | Unit: agents | Direction: target_band | Active variant: 

Arabic: صافي التوظيف المجدول

Notes: Planning gap before attendance effects.

Source note: WFM tools

## UNDERSTAFFING_HOURS — Understaffing hours

Category: Capacity | Unit: hours | Direction: lower_better | Active variant: 

Arabic: ساعات نقص الموظفين

Notes: Agent-hours below requirement (never netted against overstaffing in another interval).

Source note: Derived from net staffing

## OVERSTAFFING_HOURS — Overstaffing hours

Category: Capacity | Unit: hours | Direction: lower_better | Active variant: 

Arabic: ساعات زيادة الموظفين

Notes: See formula; roll up numerator and denominator over the period before dividing.

Source note: Derived from net staffing

## SCHEDULE_EFFICIENCY — Schedule efficiency

Category: Capacity | Unit: percent | Direction: higher_better | Active variant: 

Arabic: كفاءة الجدولة

Notes: Contested: vendors differ on whether over- and under-coverage are both penalised and on the denominator (required or scheduled). This version penalises both and uses required.

Source note: WFM practice (no single standard)

## AGENT_COVERAGE_VS_SCHEDULE — Attendance vs schedule (interval)

Category: Capacity | Unit: percent | Direction: target_band | Active variant: 

Arabic: نسبة الحضور الفعلي إلى المجدول

Notes: Separates attendance and adherence effects from planning gaps. Matches the 'attendance gap' term in wfm.driver_decomposition.

Source note: plugins/SPEC.md (driver decomposition)

## FTE_GAP — FTE gap (scheduled minus required)

Category: Capacity | Unit: fte | Direction: target_band | Active variant: 

Arabic: فجوة معادل الدوام الكامل

Notes: Informational measure; compare with plan or target.

Source note: Capacity planning practice

## HEADCOUNT_VS_PLAN — Headcount vs plan

Category: Capacity | Unit: percent | Direction: target_band | Active variant: 

Arabic: الفرق بين عدد الموظفين والخطة

Notes: Ratio KPI: roll up as SUM(numerator) / SUM(denominator) over the period, never the average of interval percentages.

Source note: Capacity planning practice

## HIRING_PLAN_ATTAINMENT — Hiring plan attainment

Category: Capacity | Unit: percent | Direction: higher_better | Active variant: 

Arabic: نسبة تحقيق خطة التوظيف

Notes: Ratio KPI: roll up as SUM(numerator) / SUM(denominator) over the period, never the average of interval percentages.

Source note: Capacity planning practice

## ATTRITION_VS_PLAN — Attrition vs plan

Category: Capacity | Unit: percent | Direction: target_band | Active variant: 

Arabic: الفرق بين الاستقالات والخطة

Notes: Above plan means the hiring plan will fall short.

Source note: Capacity planning practice

## NEW_AGENT_SHARE — New-agent share of headcount

Category: Capacity | Unit: percent | Direction: target_band | Active variant: 

Arabic: نسبة الموظفين الجدد

Notes: Agents in ramp have higher AHT and lower quality: a rising share lifts AHT forecasts.

Source note: ICMI (ramp-up, nesting, about 6 months to full productivity)

## TRAINING_GRADUATION_RATE — Training graduation rate

Category: Workforce | Unit: percent | Direction: higher_better | Active variant: 

Arabic: نسبة التخرج من التدريب

Notes: 1 minus this is training attrition: size classes for it.

Source note: Hiring plan practice

## PROFICIENCY_RATE — New-hire proficiency rate

Category: Workforce | Unit: percent | Direction: higher_better | Active variant: 

Arabic: نسبة وصول الموظفين الجدد إلى الكفاءة

Notes: Measured at a fixed age (for example 90 days).

Source note: Ramp practice (ICMI)

## TIME_TO_PROFICIENCY — Time to proficiency

Category: Workforce | Unit: days | Direction: lower_better | Active variant: 

Arabic: الوقت اللازم للوصول إلى الكفاءة

Notes: ICMI: classroom about 3-4 weeks, nesting 1-2 weeks, full productivity around 6 months (typical).

Source note: ICMI (Contact Center Pipeline / ICMI articles)

## TIME_TO_HIRE — Time to hire

Category: Workforce | Unit: days | Direction: lower_better | Active variant: 

Arabic: الوقت اللازم للتوظيف

Notes: Informational measure; compare with plan or target.

Source note: HR practice

## VACANCY_RATE — Vacancy rate

Category: Workforce | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة الشواغر

Notes: Ratio KPI: roll up as SUM(numerator) / SUM(denominator) over the period, never the average of interval percentages.

Source note: HR practice

## SPAN_OF_CONTROL — Agents per supervisor

Category: Workforce | Unit: ratio | Direction: target_band | Active variant: 

Arabic: عدد الموظفين لكل مشرف

Notes: Varies by industry and complexity.

Source note: Contact center practice

## OVERTIME_RATE — Overtime rate

Category: Workforce | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة العمل الإضافي

Notes: Ratio KPI: roll up as SUM(numerator) / SUM(denominator) over the period, never the average of interval percentages.

Source note: Industry convention

## SHRINKAGE_IN_OFFICE — In-office (in-centre) shrinkage

Category: Workforce | Unit: percent | Direction: target_band | Active variant: 

Arabic: الفاقد داخل المركز

Notes: Agent is at work but off the queue. Location-based cut (at work but off the queue). Not the same as NICE 'internal' (planned activities) vs 'external' (unplanned absence): contested split, say which is used.

Source note: Pack convention (location-based cut). NICE glossary splits internal/planned vs external/unplanned instead; in/out-of-office wording is common WFM usage, not verified in a primary source

## SHRINKAGE_OUT_OF_OFFICE — Out-of-office shrinkage

Category: Workforce | Unit: percent | Direction: lower_better | Active variant: 

Arabic: الفاقد خارج المركز

Notes: Agent not at work: leave, sickness, lateness. Location-based cut; includes planned leave, unlike NICE 'external'.

Source note: Pack convention (location-based cut); see SHRINKAGE_IN_OFFICE note

## SHRINKAGE_VARIANCE — Shrinkage vs plan

Category: Workforce | Unit: percentage_points | Direction: lower_better | Active variant: 

Arabic: الفرق بين الفاقد الفعلي والمخطط

Notes: Positive = more lost time than the plan assumed, which becomes understaffing.

Source note: WFM practice

## LATE_LOGIN_RATE — Late-login rate

Category: Workforce | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة التأخر في تسجيل الدخول

Notes: Ratio KPI: roll up as SUM(numerator) / SUM(denominator) over the period, never the average of interval percentages.

Source note: WFM practice

## NO_SHOW_RATE — No-show rate

Category: Workforce | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة الغياب دون إشعار

Notes: Ratio KPI: roll up as SUM(numerator) / SUM(denominator) over the period, never the average of interval percentages.

Source note: WFM practice

## ATTRITION_VOLUNTARY — Voluntary attrition (annualised)

Category: Workforce | Unit: percent | Direction: lower_better | Active variant: 

Arabic: معدل الاستقالات الطوعية

Notes: Ratio KPI: roll up as SUM(numerator) / SUM(denominator) over the period, never the average of interval percentages.

Source note: HR practice

## ATTRITION_INVOLUNTARY — Involuntary attrition (annualised)

Category: Workforce | Unit: percent | Direction: lower_better | Active variant: 

Arabic: معدل إنهاء الخدمة غير الطوعي

Notes: Ratio KPI: roll up as SUM(numerator) / SUM(denominator) over the period, never the average of interval percentages.

Source note: HR practice

## EARLY_ATTRITION_90D — Early attrition (first 90 days)

Category: Workforce | Unit: percent | Direction: lower_better | Active variant: 

Arabic: معدل ترك الموظفين الجدد خلال 90 يوما

Notes: Cohort measure: compare leavers within 90 days with hires in the same cohort, not the same calendar month.

Source note: HR practice; ContactBabel notes new-agent attrition within 6 months varies with starting salary

## AVG_TENURE — Average agent tenure

Category: Workforce | Unit: days | Direction: higher_better | Active variant: 

Arabic: متوسط مدة الخدمة

Notes: Informational measure; compare with plan or target.

Source note: HR practice

## ENPS — Employee NPS (eNPS)

Category: People | Unit: score | Direction: higher_better | Active variant: 

Arabic: صافي نقاط ترويج الموظفين

Notes: See formula; roll up numerator and denominator over the period before dividing.

Source note: Net Promoter System applied to employees

## AGENT_ENGAGEMENT — Agent engagement score

Category: People | Unit: score | Direction: higher_better | Active variant: 

Arabic: درجة ارتباط الموظفين

Notes: Scales differ by survey; compare within the same survey only.

Source note: HR survey practice

## TRAINING_HOURS_PER_AGENT — Training hours per agent

Category: People | Unit: hours | Direction: target_band | Active variant: 

Arabic: ساعات التدريب لكل موظف

Notes: See formula; roll up numerator and denominator over the period before dividing.

Source note: HR practice

## COACHING_HOURS_PER_AGENT — Coaching hours per agent

Category: People | Unit: hours | Direction: target_band | Active variant: 

Arabic: ساعات التوجيه لكل موظف

Notes: See formula; roll up numerator and denominator over the period before dividing.

Source note: HR practice

## COACHING_COMPLETION — Coaching completion rate

Category: People | Unit: percent | Direction: higher_better | Active variant: 

Arabic: نسبة إتمام جلسات التوجيه

Notes: Ratio KPI: roll up as SUM(numerator) / SUM(denominator) over the period, never the average of interval percentages.

Source note: HR practice

## COST_PER_CONTACT — Cost per contact

Category: Cost | Unit: currency | Direction: lower_better | Active variant: 

Arabic: تكلفة الاتصال الواحد

Notes: Cost definitions differ (labour only vs all-in). Gartner 2019: live channels average $8.01 per contact, self-service about $0.10; ContactBabel US 2021 mean $7.46 per inbound call. Varies by industry and country.

Source note: Gartner 2019 press release; ContactBabel US HROB 2021

## COST_PER_RESOLUTION — Cost per resolution

Category: Cost | Unit: currency | Direction: lower_better | Active variant: 

Arabic: تكلفة الحل الواحد

Notes: Uses agent-marked resolution; prefer a validated FCR or resolved count where available.

Source note: Industry convention

## COST_PER_HANDLE_MINUTE — Cost per handle minute

Category: Cost | Unit: currency | Direction: lower_better | Active variant: 

Arabic: التكلفة لكل دقيقة معالجة

Notes: See formula; roll up numerator and denominator over the period before dividing.

Source note: Industry convention

## COST_PER_FTE — Cost per FTE

Category: Cost | Unit: currency | Direction: lower_better | Active variant: 

Arabic: التكلفة لكل معادل دوام كامل

Notes: See formula; roll up numerator and denominator over the period before dividing.

Source note: Finance practice

## COST_PER_PAID_HOUR — Labour cost per paid hour

Category: Cost | Unit: currency | Direction: lower_better | Active variant: 

Arabic: تكلفة العمالة لكل ساعة مدفوعة

Notes: See formula; roll up numerator and denominator over the period before dividing.

Source note: Finance practice

## LABOR_COST_SHARE — Labour share of cost

Category: Cost | Unit: percent | Direction: target_band | Active variant: 

Arabic: نسبة تكلفة العمالة من الإجمالي

Notes: Labour is usually the largest cost line in a contact center; the share varies by operation.

Source note: Industry rule of thumb (varies)

## CONTACTS_PER_FTE — Contacts per FTE

Category: Cost | Unit: contacts/fte | Direction: higher_better | Active variant: 

Arabic: عدد الاتصالات لكل معادل دوام كامل

Notes: Compare over the same period length.

Source note: Industry convention

## REVENUE_PER_CONTACT — Revenue per contact

Category: Cost | Unit: currency | Direction: higher_better | Active variant: 

Arabic: الإيراد لكل اتصال

Notes: See formula; roll up numerator and denominator over the period before dividing.

Source note: Industry convention

## SEAT_UTILISATION — Seat utilisation

Category: Cost | Unit: percent | Direction: target_band | Active variant: 

Arabic: نسبة استخدام المقاعد

Notes: Seat and shift design (hot-desking) change the answer.

Source note: Facilities practice

## DIALER_ABANDON_RATE — Dialer abandon rate

Category: Outbound | Unit: percent | Direction: lower_better | Active variant: 

Source default target: Regulatory cap 3% (US FTC, UK Ofcom)

Arabic: نسبة المكالمات المتروكة من المنسّق الآلي

Notes: Regulatory: abandoned = live person not connected to an agent within about 2 seconds. Ofcom (UK): no more than 3% of live calls per campaign over 24 hours. FTC TSR (US): no more than 3% of answered calls, per day per campaign or over 30 days per campaign. Rules vary by country; check the local regulator (UAE: telemarketing rules apply).

Source note: Ofcom persistent misuse statement; FTC TSR (2008 amendment, Federal Register)

## AMD_FALSE_POSITIVE_RATE — AMD false-positive rate

Category: Outbound | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة الخطأ في كشف الرد الآلي

Notes: Humans misread as machines are dropped; Ofcom expects an estimate of AMD false positives in the abandoned-call rate.

Source note: Ofcom persistent misuse statement

## NO_ANSWER_RATE — No-answer rate

Category: Outbound | Unit: percent | Direction: target_band | Active variant: 

Arabic: نسبة عدم الرد

Notes: Ratio KPI: roll up as SUM(numerator) / SUM(denominator) over the period, never the average of interval percentages.

Source note: Dialer convention

## INVALID_NUMBER_RATE — Invalid-number rate

Category: Outbound | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة الأرقام غير الصالحة

Notes: Ratio KPI: roll up as SUM(numerator) / SUM(denominator) over the period, never the average of interval percentages.

Source note: Dialer convention

## LIST_PENETRATION — List penetration

Category: Outbound | Unit: percent | Direction: target_band | Active variant: 

Arabic: نسبة استهلاك قائمة الاتصال

Notes: Stock measure: take the last value of the period.

Source note: Dialer convention

## PROMISE_TO_PAY_RATE — Promise-to-pay rate

Category: Outbound | Unit: percent | Direction: higher_better | Active variant: 

Arabic: نسبة الحصول على وعد بالدفع

Notes: Collections.

Source note: Collections practice

## PROMISE_KEPT_RATE — Promise-kept rate

Category: Outbound | Unit: percent | Direction: higher_better | Active variant: 

Arabic: نسبة الالتزام بوعود الدفع

Notes: Measure on promises whose due date has passed.

Source note: Collections practice

## COLLECTED_VS_PROMISED — Collected vs promised amount

Category: Outbound | Unit: percent | Direction: higher_better | Active variant: 

Arabic: المبلغ المحصل إلى الموعود

Notes: Ratio KPI: roll up as SUM(numerator) / SUM(denominator) over the period, never the average of interval percentages.

Source note: Collections practice

## DIALS_PER_LOGGED_HOUR — Dials per logged-in hour

Category: Outbound | Unit: dials/hour | Direction: higher_better | Active variant: 

Arabic: عدد المكالمات الصادرة لكل ساعة

Notes: See formula; roll up numerator and denominator over the period before dividing.

Source note: Dialer convention

## COMPLAINT_RESOLUTION_TIME — Average complaint resolution time

Category: Complaints | Unit: hours | Direction: lower_better | Active variant: 

Arabic: متوسط زمن حل الشكوى

Notes: Regulators set deadlines; check whether the clock pauses while waiting for the customer.

Source note: Industry convention; regulator rules vary

## COMPLAINT_SLA — Complaints resolved within deadline

Category: Complaints | Unit: percent | Direction: higher_better | Active variant: 

Arabic: نسبة الشكاوى المحلولة ضمن المدة

Notes: Ratio KPI: roll up as SUM(numerator) / SUM(denominator) over the period, never the average of interval percentages.

Source note: Industry convention

## COMPLAINT_OPEN — Open complaints

Category: Complaints | Unit: items | Direction: lower_better | Active variant: 

Arabic: الشكاوى المفتوحة

Notes: Stock level: last value of the period.

Source note: Industry convention

## COMPLAINT_ESCALATION_EXTERNAL_RATE — Complaints escalated to regulator/ombudsman

Category: Complaints | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة الشكاوى المصعدة إلى الجهة التنظيمية

Notes: UAE telecom: customers first complain to the provider, then may go to the TRA, which generally handles disputes within three months of the provider's last handling (Al Tamimi). Check current rules.

Source note: Al Tamimi summary of UAE TRA consumer protection regulations

## COMPLAINT_UPHELD_RATE — Complaints upheld rate

Category: Complaints | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة الشكاوى المقبولة لصالح العميل

Notes: Ratio KPI: roll up as SUM(numerator) / SUM(denominator) over the period, never the average of interval percentages.

Source note: Industry convention

## COMPLAINT_REOPEN_RATE — Complaints reopened rate

Category: Complaints | Unit: percent | Direction: lower_better | Active variant: 

Arabic: نسبة إعادة فتح الشكاوى

Notes: Ratio KPI: roll up as SUM(numerator) / SUM(denominator) over the period, never the average of interval percentages.

Source note: Industry convention

## COMPLAINT_FIRST_CONTACT_RESOLUTION — Complaints resolved at first contact

Category: Complaints | Unit: percent | Direction: higher_better | Active variant: 

Arabic: نسبة الشكاوى المحلولة من أول اتصال

Notes: Telecom regulators encourage first-contact resolution (TRA regulations).

Source note: Al Tamimi summary of UAE TRA regulations

## COMPENSATION_PER_COMPLAINT — Compensation per complaint

Category: Complaints | Unit: currency | Direction: lower_better | Active variant: 

Arabic: التعويض لكل شكوى

Notes: See formula; roll up numerator and denominator over the period before dividing.

Source note: Industry convention

## RETENTION_SAVE_RATE — Retention save rate

Category: Sales and retention | Unit: percent | Direction: higher_better | Active variant: 

Arabic: نسبة الاحتفاظ بالعملاء

Notes: Measure the save at a fixed later date (for example 30 or 60 days): a save that churns soon after is not a save.

Source note: Industry convention

## SALES_OFFER_RATE — Offer rate (sales in service)

Category: Sales and retention | Unit: percent | Direction: higher_better | Active variant: 

Arabic: نسبة تقديم العروض

Notes: Ratio KPI: roll up as SUM(numerator) / SUM(denominator) over the period, never the average of interval percentages.

Source note: Industry convention

## SALES_CONVERSION_SERVICE — Offer-to-sale conversion (service)

Category: Sales and retention | Unit: percent | Direction: higher_better | Active variant: 

Arabic: نسبة قبول العروض

Notes: Ratio KPI: roll up as SUM(numerator) / SUM(denominator) over the period, never the average of interval percentages.

Source note: Industry convention

## CHURN_RATE — Customer churn rate

Category: Sales and retention | Unit: percent | Direction: lower_better | Active variant: 

Arabic: معدل فقدان العملاء

Notes: Business KPI used as an outcome in service analysis.

Source note: Industry convention

# Standard fields

## offered

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Contacts that entered the agent queue (after IVR or bot)

## answered

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Contacts answered or accepted by an agent

## abandoned

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Contacts that left the queue before an agent answered

## abandoned_short

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Abandoned within the short-abandon limit (usually 5 s); often wrong numbers

## abandoned_within_threshold

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Abandoned before the service level threshold (includes short abandons)

## answered_within_threshold

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Answered within the service level threshold (for example 20 s)

## wait_time_answered

Type: duration | Unit: seconds | Grain: interval | Additivity: additive

Total queue wait of answered contacts

## wait_time_abandoned

Type: duration | Unit: seconds | Grain: interval | Additivity: additive

Total queue wait of abandoned contacts

## longest_wait

Type: duration | Unit: seconds | Grain: interval | Additivity: non_additive:max

Longest single wait in the period

## talk_time

Type: duration | Unit: seconds | Grain: interval | Additivity: additive

Total talk or active chat time

## hold_time

Type: duration | Unit: seconds | Grain: interval | Additivity: additive

Total customer hold time

## acw_time

Type: duration | Unit: seconds | Grain: interval | Additivity: additive

Total after-call work (wrap-up) time

## transfers

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Answered contacts transferred to another queue or agent

## callbacks_requested

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Customers who chose a callback instead of waiting

## logged_in_agents

Type: level | Unit: agents | Grain: interval | Additivity: semi_additive:avg

Average agents logged in and serving the queue in the interval

## forecast_volume

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Forecast contacts offered

## forecast_aht

Type: duration | Unit: seconds | Grain: interval | Additivity: non_additive:weighted_avg(forecast_volume)

Forecast average handle time

## required_agents

Type: level | Unit: agents | Grain: interval | Additivity: semi_additive:avg

Agents needed to meet target (Erlang C or WFM tool)

## scheduled_agents

Type: level | Unit: agents | Grain: interval | Additivity: semi_additive:avg

Agents scheduled on productive work

## scheduled_time

Type: duration | Unit: seconds | Grain: agent_day | Additivity: additive

Paid scheduled time

## logged_in_time

Type: duration | Unit: seconds | Grain: agent_day | Additivity: additive

Time logged into the contact platform

## available_time

Type: duration | Unit: seconds | Grain: agent_day | Additivity: additive

Ready and waiting for a contact (idle)

## agent_talk_time

Type: duration | Unit: seconds | Grain: agent_day | Additivity: additive

Agent talk time

## agent_hold_time

Type: duration | Unit: seconds | Grain: agent_day | Additivity: additive

Agent hold time

## agent_acw_time

Type: duration | Unit: seconds | Grain: agent_day | Additivity: additive

Agent after-call work

## break_time

Type: duration | Unit: seconds | Grain: agent_day | Additivity: additive

Breaks and lunch

## meeting_time

Type: duration | Unit: seconds | Grain: agent_day | Additivity: additive

Team meetings, huddles, coaching

## training_time

Type: duration | Unit: seconds | Grain: agent_day | Additivity: additive

Training

## other_aux_time

Type: duration | Unit: seconds | Grain: agent_day | Additivity: additive

Other not-ready states (system issues, personal, admin)

## in_adherence_time

Type: duration | Unit: seconds | Grain: agent_day | Additivity: additive

Time the agent was in the activity the schedule said

## absence_flag

Type: flag | Unit: flag | Grain: agent_day | Additivity: additive

Scheduled but absent (sick, unplanned, leave)

## absence_reason

Type: text | Unit: text | Grain: agent_day | Additivity: non_additive

Reason for absence

## agent_handled

Type: count | Unit: contacts | Grain: agent_day | Additivity: additive

Contacts handled by the agent

## ivr_entered

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Calls that entered the IVR

## ivr_self_served

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Calls completed in the IVR without an agent (contained)

## ivr_to_agent

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Calls transferred from IVR to an agent queue

## ivr_dropped

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Calls that hung up inside the IVR

## ivr_errors

Type: count | Unit: count | Grain: interval | Additivity: additive

IVR technical errors

## backlog_opening

Type: level | Unit: items | Grain: day | Additivity: semi_additive:first

Items waiting at start of day

## received

Type: count | Unit: items | Grain: day | Additivity: additive

New items received

## handled

Type: count | Unit: items | Grain: day | Additivity: additive

Items completed

## handled_within_sla

Type: count | Unit: items | Grain: day | Additivity: additive

Items completed within the response target

## backlog_closing

Type: level | Unit: items | Grain: day | Additivity: semi_additive:last

Items waiting at end of day

## oldest_item_age

Type: duration | Unit: hours | Grain: day | Additivity: non_additive:max

Age of the oldest waiting item

## interaction_id

Type: id | Unit: id | Grain: interaction | Additivity: non_additive

Unique contact id

## customer_id

Type: id | Unit: id | Grain: interaction | Additivity: non_additive

Customer reference (for repeat contact and FCR)

## wrap_code

Type: text | Unit: text | Grain: interaction | Additivity: non_additive

Contact reason or disposition

## notes_text

Type: text | Unit: text | Grain: interaction | Additivity: non_additive

Agent notes or transcript (Arabic and/or English)

## csat_score

Type: score | Unit: score | Grain: interaction | Additivity: non_additive:avg

Customer satisfaction survey score

## nps_score

Type: score | Unit: score | Grain: interaction | Additivity: non_additive

Likelihood to recommend, 0-10

## ces_score

Type: score | Unit: score | Grain: interaction | Additivity: non_additive:avg

Customer effort score

## resolved_flag

Type: flag | Unit: flag | Grain: interaction | Additivity: additive

Resolved on this contact

## outcome

Type: text | Unit: text | Grain: interaction | Additivity: non_additive

Resolved, transferred, callback, escalated

## event_start

Type: datetime | Unit: datetime | Grain: event | Additivity: non_additive

Start of an outage, degradation, maintenance or campaign

## event_end

Type: datetime | Unit: datetime | Grain: event | Additivity: non_additive

End of the event

## event_type

Type: text | Unit: text | Grain: event | Additivity: non_additive

Outage, Degradation, Maintenance, Campaign, Weather, Other

## event_system

Type: text | Unit: text | Grain: event | Additivity: non_additive

Affected system or source (IVR, CRM, Billing, Network, Marketing)

## handle_time

Type: duration | Unit: seconds | Grain: interval | Additivity: additive

Total handle time as reported by the platform: talk + hold + wrap (plus dialing/contacting time for outbound). Use when the platform does not expose the parts

## overflowed_out

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Contacts that left the queue to another queue, group, voicemail or flow without being answered or abandoned (overflow, timeout redirect, flow-out)

## overflowed_in

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Contacts that arrived in this queue from another queue by overflow or redirect

## blocked_contacts

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Attempts refused entry because lines, ports or queue capacity were full (busy signal) - Erlang B territory

## voicemails_received

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Voicemails or out-of-hours messages left instead of speaking to an agent

## held_calls

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Answered contacts placed on hold at least once

## transfers_blind

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Transfers completed without the agent speaking to the target first (cold or blind)

## transfers_consult

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Transfers completed after consulting the target (warm or attended)

## conferences

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Answered contacts that became a conference (three or more parties)

## consult_time

Type: duration | Unit: seconds | Grain: interval | Additivity: additive

Agent time spent consulting another party while the customer is on hold or waiting (some platforms count it inside hold or talk)

## dial_time

Type: duration | Unit: seconds | Grain: interval | Additivity: additive

Agent time spent dialing or waiting for the customer to connect on outbound or callback contacts

## alert_time

Type: duration | Unit: seconds | Grain: interval | Additivity: additive

Total time contacts rang or alerted at agents before being accepted or missed

## agent_alerts

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Contacts presented (rung) to agents, accepted or not

## rona_count

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Presented contacts the agent did not accept in time (ring no answer, redirect on no answer, missed)

## callbacks_offered

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Times the system offered a callback option to a waiting customer

## callbacks_completed

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Callbacks that reached the customer and were handled by an agent

## callback_wait_time

Type: duration | Unit: seconds | Grain: interval | Additivity: additive

Total time between callback request and callback completion (or first successful connect, per platform)

## max_queue_depth

Type: level | Unit: contacts | Grain: interval | Additivity: non_additive:max

Largest number of contacts waiting at the same moment in the period

## available_agents

Type: level | Unit: agents | Grain: interval | Additivity: semi_additive:avg

Average agents in the ready (available) state in the interval

## required_scheduled_agents

Type: level | Unit: agents | Grain: interval | Additivity: semi_additive:avg

Required agents grossed up for planned shrinkage (what must be on the schedule)

## required_fte

Type: level | Unit: fte | Grain: day | Additivity: semi_additive:avg

Full-time-equivalent staff required (workload / productive hours per FTE, after shrinkage and occupancy cap)

## scheduled_fte

Type: level | Unit: fte | Grain: day | Additivity: semi_additive:avg

Full-time-equivalent staff on the schedule or roster

## understaffing_agents

Type: level | Unit: agents | Grain: interval | Additivity: semi_additive:avg

Derived: MAX(0, required_agents - logged_in_agents) per interval. Agent-hours = SUM x interval_seconds / 3600

## overstaffing_agents

Type: level | Unit: agents | Grain: interval | Additivity: semi_additive:avg

Derived: MAX(0, logged_in_agents - required_agents) per interval

## forecast_version

Type: text | Unit: text | Grain: interval | Additivity: non_additive

Identifier of the forecast snapshot (the locked version used to build schedules); accuracy must be measured against it

## forecast_horizon_days

Type: number | Unit: days | Grain: interval | Additivity: non_additive

Lead time between the forecast snapshot date and the interval it predicts

## forecast_received

Type: count | Unit: items | Grain: day | Additivity: additive

Forecast items arriving (email, back office, cases)

## planned_shrinkage_pct

Type: ratio | Unit: percent | Grain: day | Additivity: non_additive:avg

Shrinkage assumption used in the plan for the period

## interval_count

Type: count | Unit: count | Grain: interval | Additivity: additive

1 per interval row; lets ratios of interval flags be summed

## interval_within_tolerance_flag

Type: flag | Unit: flag | Grain: interval | Additivity: additive

Derived: 1 when the interval forecast was within the accepted error band (for example +/-10%)

## coaching_time

Type: duration | Unit: seconds | Grain: agent_day | Additivity: additive

Coaching and feedback sessions (a subset of meeting time in some tools)

## not_ready_time

Type: duration | Unit: seconds | Grain: agent_day | Additivity: additive

All logged-in time in not-ready (auxiliary) states, including break, meeting, training, other

## late_login_time

Type: duration | Unit: seconds | Grain: agent_day | Additivity: additive

Scheduled time before the agent logged in at shift start or after break

## early_logout_time

Type: duration | Unit: seconds | Grain: agent_day | Additivity: additive

Scheduled time after the agent logged out early

## absence_time_planned

Type: duration | Unit: seconds | Grain: agent_day | Additivity: additive

Scheduled time lost to approved or planned absence (annual leave, public holiday, approved leave)

## absence_time_unplanned

Type: duration | Unit: seconds | Grain: agent_day | Additivity: additive

Scheduled time lost to unplanned absence (sick, no-show, unapproved)

## unplanned_absence_flag

Type: flag | Unit: flag | Grain: agent_day | Additivity: additive

Scheduled shift lost to unplanned absence (1 per absent shift)

## no_show_flag

Type: flag | Unit: flag | Grain: agent_day | Additivity: additive

Agent did not attend and gave no notice

## scheduled_shifts

Type: count | Unit: shifts | Grain: agent_day | Additivity: additive

Number of scheduled agent shifts (denominator for shift-based absence rates)

## schedule_exceptions_approved_time

Type: duration | Unit: seconds | Grain: agent_day | Additivity: additive

Time outside the schedule that a supervisor approved as an exception (counted as adherent in exception-adjusted adherence)

## overtime_time

Type: duration | Unit: seconds | Grain: agent_day | Additivity: additive

Paid time worked beyond the scheduled shift

## paid_time

Type: duration | Unit: seconds | Grain: agent_day | Additivity: additive

Paid hours (shift length including paid breaks, plus overtime, minus unpaid absence)

## offline_work_time

Type: duration | Unit: seconds | Grain: agent_day | Additivity: additive

Productive time off the phone/chat queue on offline work: email, back office, callbacks, projects

## chat_session_time

Type: duration | Unit: seconds | Grain: agent_day | Additivity: additive

Sum of the durations of all chat/messaging sessions handled (each session counted separately)

## chat_engaged_time

Type: duration | Unit: seconds | Grain: agent_day | Additivity: additive

Wall-clock time the agent had at least one active chat/messaging session

## ivr_time

Type: duration | Unit: seconds | Grain: interval | Additivity: additive

Total time callers spent in the IVR

## ivr_optout

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Callers who asked for an agent (zero-out, opt-out) before completing a self-service task

## ivr_auth_attempts

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Callers who attempted IVR authentication

## ivr_auth_success

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Callers authenticated successfully in the IVR

## bot_sessions

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Conversations handled by a chatbot or voicebot

## bot_contained

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Bot conversations that ended without handover to an agent and without a repeat within the containment window

## bot_escalated

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Bot conversations handed to an agent

## bot_fallbacks

Type: count | Unit: count | Grain: interval | Additivity: additive

Bot turns where the bot did not understand (fallback or no-match)

## bot_turns

Type: count | Unit: count | Grain: interval | Additivity: additive

Customer utterances processed by the bot

## self_service_sessions

Type: count | Unit: sessions | Grain: day | Additivity: additive

Web or app self-service sessions on a service task (help centre, account page)

## self_service_to_contact

Type: count | Unit: sessions | Grain: day | Additivity: additive

Self-service sessions followed by an agent contact on the same topic within the follow-up window

## first_response_time_total

Type: duration | Unit: seconds | Grain: interval | Additivity: additive

Total time from conversation start (or customer message) to the first agent response, over contacts with a first response

## first_response_count

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Contacts that received a first agent response

## first_response_within_threshold

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Contacts whose first agent response came within the target time

## response_time_total

Type: duration | Unit: seconds | Grain: interval | Additivity: additive

Total agent response time across all customer messages (each agent reply timed from the customer message)

## response_count

Type: count | Unit: count | Grain: interval | Additivity: additive

Agent replies timed in response_time_total

## messages_agent

Type: count | Unit: messages | Grain: interval | Additivity: additive

Messages sent by agents (and bots acting as agents if mapped)

## messages_customer

Type: count | Unit: messages | Grain: interval | Additivity: additive

Messages sent by customers

## backlog_within_sla

Type: level | Unit: items | Grain: day | Additivity: semi_additive:last

Waiting items still inside the response target at end of day

## backlog_breached

Type: level | Unit: items | Grain: day | Additivity: semi_additive:last

Waiting items already past the response target at end of day

## wip_closing

Type: level | Unit: items | Grain: day | Additivity: semi_additive:last

Items being worked (assigned, in progress) at end of day; backlog may or may not include them, check the platform

## handling_time_items

Type: duration | Unit: seconds | Grain: day | Additivity: additive

Agent work time spent on items (touch time)

## items_reopened

Type: count | Unit: items | Grain: day | Additivity: additive

Closed items reopened by the customer or agent

## items_rework

Type: count | Unit: items | Grain: day | Additivity: additive

Items sent back for correction (internal rework)

## item_age_total_closed

Type: duration | Unit: hours | Grain: day | Additivity: additive

Sum of ages (receipt to completion) of items completed in the period

## backlog_age_total

Type: level | Unit: hours | Grain: day | Additivity: semi_additive:last

Sum of ages of items waiting at end of day

## cases_resolved

Type: count | Unit: items | Grain: day | Additivity: additive

Cases or conversations closed as resolved

## resolution_time_total

Type: duration | Unit: hours | Grain: day | Additivity: additive

Total elapsed time from opening to resolution over cases_resolved

## complaints_received

Type: count | Unit: items | Grain: day | Additivity: additive

Complaints logged (as defined by company or regulator, separate from enquiries)

## complaints_resolved

Type: count | Unit: items | Grain: day | Additivity: additive

Complaints closed with a response to the customer

## complaints_resolved_within_sla

Type: count | Unit: items | Grain: day | Additivity: additive

Complaints closed within the internal or regulatory deadline

## complaints_open_closing

Type: level | Unit: items | Grain: day | Additivity: semi_additive:last

Complaints open at end of day

## complaints_escalated_external

Type: count | Unit: items | Grain: day | Additivity: additive

Complaints escalated to a regulator, ombudsman or external dispute body

## complaints_upheld

Type: count | Unit: items | Grain: day | Additivity: additive

Complaints (internal or external) decided in the customer's favour

## complaints_reopened

Type: count | Unit: items | Grain: day | Additivity: additive

Closed complaints reopened by the customer

## complaints_resolved_first_contact

Type: count | Unit: items | Grain: day | Additivity: additive

Complaints resolved at the first contact without a case being raised

## complaint_resolution_time_total

Type: duration | Unit: hours | Grain: day | Additivity: additive

Total elapsed time from receipt to closure over complaints_resolved

## compensation_amount

Type: money | Unit: currency | Grain: day | Additivity: additive

Compensation, credits or goodwill paid on complaints

## contact_count

Type: count | Unit: contacts | Grain: interaction | Additivity: additive

1 per interaction row; row-count helper so interaction flags can be summed and divided

## contact_start

Type: datetime | Unit: datetime | Grain: interaction | Additivity: non_additive

Time the contact entered the queue or was created

## contact_end

Type: datetime | Unit: datetime | Grain: interaction | Additivity: non_additive

Time the contact ended or the case was closed

## contact_direction

Type: text | Unit: text | Grain: interaction | Additivity: non_additive

Inbound, outbound or callback

## followed_by_repeat_flag

Type: flag | Unit: flag | Grain: interaction | Additivity: additive

Forward-looking: same customer contacted again on the same reason within repeat_window_days (used for FCR and repeat rate)

## is_repeat_contact_flag

Type: flag | Unit: flag | Grain: interaction | Additivity: additive

Backward-looking: this contact repeats an earlier contact on the same reason within repeat_window_days

## escalated_flag

Type: flag | Unit: flag | Grain: interaction | Additivity: additive

Contact escalated to a supervisor, specialist or next tier

## transfer_flag

Type: flag | Unit: flag | Grain: interaction | Additivity: additive

Contact was transferred at least once

## fcr_survey_yes_flag

Type: flag | Unit: flag | Grain: interaction | Additivity: additive

Customer said the issue was resolved (survey)

## fcr_survey_responses

Type: count | Unit: responses | Grain: interaction | Additivity: additive

Surveys answering the resolved question

## csat_responses

Type: count | Unit: responses | Grain: interaction | Additivity: additive

Surveys with a CSAT answer

## csat_satisfied_flag

Type: flag | Unit: flag | Grain: interaction | Additivity: additive

CSAT answer in the top-two box (4 or 5 on a 5-point scale)

## csat_dissatisfied_flag

Type: flag | Unit: flag | Grain: interaction | Additivity: additive

CSAT answer in the bottom-two box (1 or 2 on a 5-point scale)

## nps_responses

Type: count | Unit: responses | Grain: interaction | Additivity: additive

Surveys with an NPS answer

## nps_promoter_flag

Type: flag | Unit: flag | Grain: interaction | Additivity: additive

NPS answer of 9 or 10

## nps_detractor_flag

Type: flag | Unit: flag | Grain: interaction | Additivity: additive

NPS answer of 0 to 6

## ces_responses

Type: count | Unit: responses | Grain: interaction | Additivity: additive

Surveys with a CES answer

## ces_agree_flag

Type: flag | Unit: flag | Grain: interaction | Additivity: additive

CES answer on the favourable side (for example agree or strongly agree that the company made it easy)

## survey_invited

Type: count | Unit: contacts | Grain: interaction | Additivity: additive

Contacts selected or invited to a post-contact survey

## survey_completed

Type: count | Unit: responses | Grain: interaction | Additivity: additive

Surveys completed

## sentiment_score

Type: score | Unit: score | Grain: interaction | Additivity: non_additive:avg

Model or agent sentiment of the contact, usually -1 (negative) to +1 (positive)

## sentiment_scored_flag

Type: flag | Unit: flag | Grain: interaction | Additivity: additive

Contact has a sentiment score

## sentiment_negative_flag

Type: flag | Unit: flag | Grain: interaction | Additivity: additive

Contact classified as negative sentiment

## qa_evaluation_count

Type: count | Unit: evaluations | Grain: interaction | Additivity: additive

Quality evaluations completed

## qa_points_earned

Type: count | Unit: points | Grain: interaction | Additivity: additive

Points earned on evaluations

## qa_points_possible

Type: count | Unit: points | Grain: interaction | Additivity: additive

Maximum points available on the same evaluations

## qa_score_pct

Type: ratio | Unit: percent | Grain: interaction | Additivity: non_additive:avg

Evaluation score as a percent of maximum (one evaluation)

## qa_passed_flag

Type: flag | Unit: flag | Grain: interaction | Additivity: additive

Evaluation met the pass mark

## qa_autofail_flag

Type: flag | Unit: flag | Grain: interaction | Additivity: additive

Evaluation failed on a critical (auto-fail) item

## qa_compliance_failed_flag

Type: flag | Unit: flag | Grain: interaction | Additivity: additive

Evaluation found a regulatory, legal or policy compliance breach

## qa_calibration_gap

Type: score | Unit: percent | Grain: interaction | Additivity: non_additive:avg

Absolute gap between an evaluator's score and the calibration reference score

## retention_attempts

Type: count | Unit: contacts | Grain: interaction | Additivity: additive

Contacts where a retention or save offer was made to a customer at risk

## retention_saves

Type: count | Unit: contacts | Grain: interaction | Additivity: additive

Retention attempts where the customer stayed

## sales_offers_made

Type: count | Unit: contacts | Grain: interaction | Additivity: additive

Contacts where a sales or cross-sell offer was made

## sales_conversions

Type: count | Unit: contacts | Grain: interaction | Additivity: additive

Offers accepted or orders taken

## sales_revenue

Type: money | Unit: currency | Grain: interaction | Additivity: additive

Revenue booked from service-channel sales

## customers_opening

Type: level | Unit: customers | Grain: day | Additivity: semi_additive:first

Customers in the base at start of period

## customers_lost

Type: count | Unit: customers | Grain: day | Additivity: additive

Customers who churned in the period

## dial_attempts

Type: count | Unit: attempts | Grain: interval | Additivity: additive

Outbound dial attempts

## calls_connected

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Dials that connected to something other than no-answer, busy or invalid (person, machine or fax)

## live_answers

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Calls answered by a live person (after answer-machine detection)

## right_party_contacts

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Live answers with the intended person (verified)

## dialer_abandoned_calls

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Live answers not connected to an agent within the legal or configured time (about 2 seconds) - regulatory abandon

## amd_machine_detected

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Calls classified by answer-machine detection as a machine

## amd_false_positives

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Live people wrongly classified as machines (from sampling or audit)

## outbound_successes

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Campaign success outcomes (sale, appointment, promise to pay, payment)

## promises_to_pay

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Collections: promises to pay obtained

## promises_kept

Type: count | Unit: contacts | Grain: interval | Additivity: additive

Promises to pay honoured by the due date

## promise_to_pay_amount

Type: money | Unit: currency | Grain: interval | Additivity: additive

Amount promised

## collected_amount

Type: money | Unit: currency | Grain: interval | Additivity: additive

Amount actually collected

## invalid_numbers

Type: count | Unit: attempts | Grain: interval | Additivity: additive

Dials to invalid, disconnected or wrong numbers

## no_answer_attempts

Type: count | Unit: attempts | Grain: interval | Additivity: additive

Dials that rang out or returned busy

## list_records_total

Type: level | Unit: records | Grain: day | Additivity: semi_additive:last

Records in the dialing list

## list_records_attempted

Type: level | Unit: records | Grain: day | Additivity: semi_additive:last

Records dialed at least once (list penetration numerator)

## headcount_opening

Type: level | Unit: agents | Grain: day | Additivity: semi_additive:first

Agent headcount at start of period

## headcount_closing

Type: level | Unit: agents | Grain: day | Additivity: semi_additive:last

Agent headcount at end of period

## headcount_average

Type: level | Unit: agents | Grain: day | Additivity: semi_additive:avg

Average agent headcount in the period (denominator for attrition)

## fte

Type: level | Unit: fte | Grain: day | Additivity: semi_additive:avg

Contracted full-time equivalents (hours contracted / full-time hours)

## hires

Type: count | Unit: agents | Grain: day | Additivity: additive

Agents who started in the period

## leavers

Type: count | Unit: agents | Grain: day | Additivity: additive

Agents who left in the period (all reasons)

## leavers_voluntary

Type: count | Unit: agents | Grain: day | Additivity: additive

Leavers who resigned

## leavers_involuntary

Type: count | Unit: agents | Grain: day | Additivity: additive

Leavers dismissed, end of contract, or redundancy

## leavers_within_90d

Type: count | Unit: agents | Grain: day | Additivity: additive

Leavers who left within 90 days of start

## agent_tenure_days

Type: number | Unit: days | Grain: agent_day | Additivity: non_additive:avg

Days since the agent's start date

## headcount_new_agents

Type: level | Unit: agents | Grain: day | Additivity: semi_additive:avg

Agents still inside the ramp period (for example under 6 months)

## supervisors

Type: level | Unit: agents | Grain: day | Additivity: semi_additive:avg

Team leaders or supervisors headcount

## planned_headcount

Type: level | Unit: agents | Grain: day | Additivity: semi_additive:last

Headcount in the hiring plan for period end

## planned_hires

Type: count | Unit: agents | Grain: day | Additivity: additive

Hires in the plan

## planned_leavers

Type: count | Unit: agents | Grain: day | Additivity: additive

Leavers assumed in the plan

## new_hire_class_size

Type: count | Unit: agents | Grain: day | Additivity: additive

Agents who started a new-hire training class

## new_hire_graduates

Type: count | Unit: agents | Grain: day | Additivity: additive

Class members who passed training and reached the floor

## new_hires_proficient

Type: count | Unit: agents | Grain: day | Additivity: additive

New hires who reached the proficiency target (for example AHT and quality at standard)

## days_to_proficiency

Type: number | Unit: days | Grain: agent_day | Additivity: non_additive:avg

Days from start to reaching the proficiency target

## time_to_hire_days

Type: number | Unit: days | Grain: day | Additivity: non_additive:avg

Days from requisition approval to start date

## open_requisitions

Type: level | Unit: count | Grain: day | Additivity: semi_additive:last

Approved agent vacancies not yet filled

## engagement_score

Type: score | Unit: score | Grain: day | Additivity: non_additive:avg

Agent satisfaction or engagement survey score

## enps_responses

Type: count | Unit: responses | Grain: day | Additivity: additive

Employee NPS answers

## enps_promoter_flag

Type: flag | Unit: flag | Grain: day | Additivity: additive

Employee NPS answer of 9 or 10

## enps_detractor_flag

Type: flag | Unit: flag | Grain: day | Additivity: additive

Employee NPS answer of 0 to 6

## coaching_sessions

Type: count | Unit: count | Grain: day | Additivity: additive

Coaching sessions delivered

## coaching_sessions_planned

Type: count | Unit: count | Grain: day | Additivity: additive

Coaching sessions that were due

## cost_total

Type: money | Unit: currency | Grain: day | Additivity: additive

All-in cost of the operation (labour, technology, facilities, overhead) for the period

## cost_labor

Type: money | Unit: currency | Grain: day | Additivity: additive

Agent and supervisor payroll and benefits (plus overtime)

## cost_technology

Type: money | Unit: currency | Grain: day | Additivity: additive

Telephony, licences, platform and IT cost

## seat_hours_available

Type: duration | Unit: hours | Grain: day | Additivity: additive

Seat-hours available (seats x opening hours)

## seat_hours_used

Type: duration | Unit: hours | Grain: day | Additivity: additive

Seat-hours occupied by a logged-in agent

## interval_start

Type: datetime | Unit: datetime | Grain: interval | Additivity: non_additive

Start timestamp of the interval (the time key)

## queue_id

Type: id | Unit: id | Grain: interval | Additivity: non_additive

Queue, skill or split identifier

## agent_id

Type: id | Unit: id | Grain: agent_day | Additivity: non_additive

Agent or employee identifier

## team_id

Type: id | Unit: id | Grain: agent_day | Additivity: non_additive

Team or supervisor group identifier

## site_id

Type: id | Unit: id | Grain: agent_day | Additivity: non_additive

Site or location identifier

## channel

Type: text | Unit: text | Grain: interval | Additivity: non_additive

Channel: voice, chat, email, messaging, social, complaint, outbound

## event_id

Type: id | Unit: id | Grain: event | Additivity: non_additive

Identifier of the outage, campaign or other event

## event_severity

Type: text | Unit: text | Grain: event | Additivity: non_additive

Severity or impact level of the event

# Glossary

## service level

KPI ID: SERVICE_LEVEL | Kind: kpi
English synonyms: SL, SLA, service level agreement, 80/20, answered within threshold
Arabic synonyms: مستوى الخدمة, نسبة الرد خلال الوقت المحدد, اتفاقية مستوى الخدمة

## average speed of answer

KPI ID: ASA | Kind: kpi
English synonyms: ASA, speed of answer, average wait, wait time
Arabic synonyms: متوسط سرعة الرد, وقت الانتظار

## abandon rate

KPI ID: ABANDON_RATE | Kind: kpi
English synonyms: abandonment, abandoned calls, drop rate, lost calls
Arabic synonyms: المكالمات المتروكة, نسبة الترك, المكالمات المفقودة

## average handle time

KPI ID: AHT | Kind: kpi
English synonyms: AHT, handle time, handling time, call duration
Arabic synonyms: متوسط وقت المعالجة, مدة المكالمة

## occupancy

KPI ID: OCCUPANCY_INTERVAL | Kind: kpi
English synonyms: occ, agent busy rate
Arabic synonyms: نسبة الإشغال

## shrinkage

KPI ID: SHRINKAGE_TOTAL | Kind: kpi
English synonyms: shrink, lost time, non-productive time
Arabic synonyms: الفاقد, نسبة الفاقد, الوقت غير المنتج

## adherence

KPI ID: ADHERENCE | Kind: kpi
English synonyms: schedule adherence, compliance to schedule
Arabic synonyms: الالتزام بالجدول

## forecast accuracy

KPI ID: WAPE | Kind: kpi
English synonyms: forecast error, accuracy, WAPE, MAPE, forecast vs actual
Arabic synonyms: دقة التوقعات, خطأ التوقعات

## first contact resolution

KPI ID: FCR | Kind: kpi
English synonyms: FCR, first call resolution, one-touch resolution
Arabic synonyms: الحل من أول اتصال

## customer satisfaction

KPI ID: CSAT | Kind: kpi
English synonyms: CSAT, satisfaction, survey score
Arabic synonyms: رضا العملاء, تقييم العملاء

## backlog

KPI ID: BACKLOG | Kind: kpi
English synonyms: pending, queue backlog, open items, WIP
Arabic synonyms: المتراكم, المعلق, الطلبات المفتوحة

## IVR containment

KPI ID: IVR_CONTAINMENT | Kind: kpi
English synonyms: self-service rate, IVR self-service, containment
Arabic synonyms: الخدمة الذاتية, نسبة الخدمة الذاتية, الرد الآلي

## agent

English synonyms: advisor, CSR, representative, rep, associate
Arabic synonyms: موظف خدمة العملاء, ممثل خدمة العملاء, الموظف

## queue

English synonyms: skill, split, line of business, LOB, VDN
Arabic synonyms: قائمة الانتظار, الطابور, المهارة

## interval

English synonyms: half hour, 30 minutes, time slot
Arabic synonyms: الفترة, نصف ساعة

## required agents

English synonyms: requirement, required staff, need, FTE required
Arabic synonyms: الموظفون المطلوبون, الاحتياج

## logged in agents

English synonyms: staffed, actual staff, agents on, headcount on floor
Arabic synonyms: الموظفون المسجلون, الموظفون الفعليون

## short abandon

KPI ID: SHORT_ABANDON_RATE | Kind: kpi
English synonyms: short abandons, abandon under 5 seconds, flash abandon
Arabic synonyms: الترك القصير, المكالمات المتروكة سريعا

## longest wait

KPI ID: LONGEST_WAIT | Kind: kpi
English synonyms: longest delay, oldest waiting call, max wait
Arabic synonyms: أطول مدة انتظار

## answer rate

KPI ID: ANSWER_RATE | Kind: kpi
English synonyms: answered percentage, calls answered rate
Arabic synonyms: نسبة الرد

## average wait all contacts

KPI ID: AVG_WAIT_ALL | Kind: kpi
English synonyms: average queue time, average queue wait
Arabic synonyms: متوسط الانتظار لجميع الاتصالات

## average time to abandon

KPI ID: AVG_TIME_TO_ABANDON | Kind: kpi
English synonyms: time to abandon, patience, customer patience
Arabic synonyms: متوسط الوقت قبل الترك, صبر العميل

## callback

KPI ID: CALLBACK_RATE | Kind: kpi
English synonyms: call back, virtual hold, courtesy callback, queue callback
Arabic synonyms: معاودة الاتصال, الاتصال المرتجع, معاودة الاتصال بالعميل

## blocked call

KPI ID: BLOCKING_RATE | Kind: kpi
English synonyms: busy signal, trunk blocking, no line available, grade of service
Arabic synonyms: المكالمات المحجوبة, إشارة مشغول

## overflow

KPI ID: OVERFLOW_RATE | Kind: kpi
English synonyms: overflow routing, flow-out, redirect
Arabic synonyms: الفائض, تحويل الفائض

## ring no answer

KPI ID: RONA_RATE | Kind: kpi
English synonyms: RONA, redirect on no answer, missed call at agent, agent no answer
Arabic synonyms: عدم الرد على التنبيه

## hold time

KPI ID: AVG_HOLD | Kind: kpi
English synonyms: customer hold, put on hold, held time
Arabic synonyms: وقت الانتظار على الخط, وضع المكالمة قيد الانتظار

## talk time

KPI ID: AVG_TALK | Kind: kpi
English synonyms: conversation time, active talk
Arabic synonyms: وقت المحادثة, مدة الحديث

## after-call work

KPI ID: AVG_ACW | Kind: kpi
English synonyms: ACW, wrap-up, wrap up, wrap time, post-call work, after contact work
Arabic synonyms: وقت ما بعد المكالمة, العمل بعد المكالمة, إغلاق المكالمة

## transfer

KPI ID: TRANSFER_RATE | Kind: kpi
English synonyms: call transfer, transferred calls, handoff
Arabic synonyms: التحويل, تحويل المكالمة

## blind transfer

KPI ID: BLIND_TRANSFER_RATE | Kind: kpi
English synonyms: cold transfer, unattended transfer
Arabic synonyms: التحويل المباشر

## warm transfer

KPI ID: CONSULT_TRANSFER_RATE | Kind: kpi
English synonyms: consult transfer, attended transfer, supervised transfer
Arabic synonyms: التحويل مع الاستشارة

## conference

KPI ID: CONFERENCE_RATE | Kind: kpi
English synonyms: three-way call, conference call
Arabic synonyms: مكالمة جماعية

## hold rate

KPI ID: HOLD_RATE | Kind: kpi
English synonyms: percent held
Arabic synonyms: نسبة وضع المكالمات قيد الانتظار

## maximum queue depth

KPI ID: MAX_QUEUE_DEPTH | Kind: kpi
English synonyms: queue length, calls waiting, CWT
Arabic synonyms: عدد المتصلين في الانتظار

## callback completion

KPI ID: CALLBACK_COMPLETION_RATE | Kind: kpi
English synonyms: callback success
Arabic synonyms: إتمام معاودة الاتصال

## voicemail

KPI ID: VOICEMAIL_RATE | Kind: kpi
English synonyms: VM, message left
Arabic synonyms: البريد الصوتي

## contacts offered

KPI ID: CONTACTS_OFFERED | Kind: kpi
English synonyms: calls offered, call volume, volume, presented, arrivals
Arabic synonyms: الاتصالات الواردة, حجم الاتصالات, عدد المكالمات

## contacts answered

KPI ID: CONTACTS_ANSWERED | Kind: kpi
English synonyms: calls answered, handled calls
Arabic synonyms: الاتصالات المجاب عليها

## contacts abandoned

KPI ID: CONTACTS_ABANDONED | Kind: kpi
English synonyms: calls abandoned, abandons
Arabic synonyms: المكالمات المتروكة

## utilisation

KPI ID: UTILISATION | Kind: kpi
English synonyms: utilization, paid time utilisation, productivity
Arabic synonyms: نسبة الاستخدام, الاستخدام

## planned occupancy

KPI ID: OCCUPANCY_PLANNED | Kind: kpi
English synonyms: scheduled occupancy, planned utilisation
Arabic synonyms: الإشغال المخطط

## idle time

KPI ID: IDLE_RATE | Kind: kpi
English synonyms: idle, waiting for contact, ready time
Arabic synonyms: وقت الخمول, وقت الجاهزية

## not ready

KPI ID: NOT_READY_RATE | Kind: kpi
English synonyms: aux, auxiliary, unavailable, AUX code, not available
Arabic synonyms: غير جاهز, وقت عدم الجاهزية

## contacts per hour

KPI ID: CONTACTS_PER_HOUR | Kind: kpi
English synonyms: calls per hour, CPH, productivity per hour
Arabic synonyms: عدد الاتصالات في الساعة

## productive hours

KPI ID: PRODUCTIVE_HOURS | Kind: kpi
English synonyms: productive time, handling plus ready time
Arabic synonyms: ساعات الإنتاج

## repeat contact

KPI ID: REPEAT_CONTACT_RATE | Kind: kpi
English synonyms: repeat call, repeat caller, callbacks within 7 days, recontact, repeat rate
Arabic synonyms: الاتصال المتكرر, تكرار الاتصال

## net promoter score

KPI ID: NPS | Kind: kpi
English synonyms: NPS, promoter score, likelihood to recommend
Arabic synonyms: صافي نقاط الترويج, مؤشر صافي نقاط التوصية

## customer effort score

KPI ID: CES | Kind: kpi
English synonyms: CES, effort score, customer effort
Arabic synonyms: مؤشر جهد العميل, درجة جهد العميل

## dissatisfaction

KPI ID: DSAT_RATE | Kind: kpi
English synonyms: DSAT, bottom two box
Arabic synonyms: عدم رضا العملاء

## survey response rate

KPI ID: SURVEY_RESPONSE_RATE | Kind: kpi
English synonyms: response rate, survey take-up
Arabic synonyms: نسبة الاستجابة للاستبيان

## sentiment

KPI ID: AVG_SENTIMENT | Kind: kpi
English synonyms: customer sentiment, emotion score, tone
Arabic synonyms: المشاعر, تحليل المشاعر

## quality assurance score

KPI ID: QA_SCORE | Kind: kpi
English synonyms: QA, QM score, quality score, monitoring score, evaluation score, call scoring
Arabic synonyms: درجة ضمان الجودة, تقييم الجودة, درجة المراقبة

## compliance

KPI ID: COMPLIANCE_RATE | Kind: kpi
English synonyms: policy compliance, regulatory compliance, script compliance
Arabic synonyms: الالتزام بالسياسات, الامتثال

## calibration

KPI ID: QA_CALIBRATION_GAP | Kind: kpi
English synonyms: QA calibration, evaluator calibration
Arabic synonyms: معايرة التقييم

## complaint

KPI ID: COMPLAINT_RATE | Kind: kpi
English synonyms: complaints, grievance, dissatisfaction case
Arabic synonyms: الشكاوى, شكوى

## escalation

KPI ID: ESCALATION_RATE | Kind: kpi
English synonyms: escalated, tier 2, supervisor call
Arabic synonyms: التصعيد, تصعيد

## complaint resolution time

KPI ID: COMPLAINT_RESOLUTION_TIME | Kind: kpi
English synonyms: time to resolve complaint, complaint closure time
Arabic synonyms: زمن حل الشكوى

## ombudsman

English synonyms: regulator escalation, external dispute, TRA complaint, TDRA complaint, dispute body
Arabic synonyms: أمين المظالم, الجهة التنظيمية, هيئة تنظيم الاتصالات

## retention save

KPI ID: RETENTION_SAVE_RATE | Kind: kpi
English synonyms: save rate, retained customers, win-back save
Arabic synonyms: الاحتفاظ بالعميل, إنقاذ العميل

## churn

KPI ID: CHURN_RATE | Kind: kpi
English synonyms: customer loss, cancellation rate, disconnect rate
Arabic synonyms: فقدان العملاء, إلغاء الخدمة

## conversion rate

KPI ID: CONVERSION_RATE | Kind: kpi
English synonyms: sales conversion, success rate
Arabic synonyms: نسبة التحويل إلى بيع

## IVR drop

KPI ID: IVR_DROP_RATE | Kind: kpi
English synonyms: IVR abandon, hang up in IVR
Arabic synonyms: إنهاء المكالمة داخل الرد الآلي

## IVR opt-out

KPI ID: IVR_OPTOUT_RATE | Kind: kpi
English synonyms: zero out, press zero, agent request in IVR
Arabic synonyms: طلب التحدث إلى موظف

## IVR transfer rate

KPI ID: IVR_TRANSFER_RATE | Kind: kpi
English synonyms: IVR to agent
Arabic synonyms: التحويل من الرد الآلي إلى الموظف

## bot containment

KPI ID: BOT_CONTAINMENT | Kind: kpi
English synonyms: chatbot containment, virtual agent containment, bot resolution, deflection
Arabic synonyms: احتواء الروبوت, الرد الآلي الذكي

## self-service success

KPI ID: SELF_SERVICE_SUCCESS | Kind: kpi
English synonyms: digital containment, web self-service, app self-service
Arabic synonyms: نجاح الخدمة الذاتية

## first response time

KPI ID: FIRST_RESPONSE_TIME | Kind: kpi
English synonyms: FRT, first reply time, time to first response
Arabic synonyms: زمن الاستجابة الأولى, وقت الرد الأول

## resolution time

KPI ID: AVG_RESOLUTION_TIME | Kind: kpi
English synonyms: time to resolution, TTR, time to resolve
Arabic synonyms: زمن الحل

## chat concurrency

KPI ID: CHAT_CONCURRENCY | Kind: kpi
English synonyms: concurrent chats, simultaneous chats, multi-chat, chat capacity
Arabic synonyms: التزامن في المحادثات, المحادثات المتزامنة

## messages per conversation

KPI ID: MESSAGES_PER_CONVERSATION | Kind: kpi
English synonyms: message count, turns per conversation
Arabic synonyms: عدد الرسائل في المحادثة

## reopen rate

KPI ID: REOPEN_RATE | Kind: kpi
English synonyms: reopened tickets, reopened cases
Arabic synonyms: إعادة فتح الطلبات

## response time per message

KPI ID: AVG_RESPONSE_TIME | Kind: kpi
English synonyms: agent response time, reply time
Arabic synonyms: زمن الرد على الرسائل

## throughput

KPI ID: THROUGHPUT_ITEMS | Kind: kpi
English synonyms: items completed, processed items, output
Arabic synonyms: الطلبات المنجزة, الإنتاجية

## backlog days

KPI ID: BACKLOG_DAYS | Kind: kpi
English synonyms: days of work in backlog, days to clear
Arabic synonyms: المتراكم بالأيام

## net flow

KPI ID: NET_FLOW | Kind: kpi
English synonyms: inflow minus outflow, backlog growth
Arabic synonyms: صافي التدفق

## oldest item age

KPI ID: BACKLOG_AGE | Kind: kpi
English synonyms: oldest case, aging, oldest ticket
Arabic synonyms: عمر أقدم عنصر

## cycle time

KPI ID: AVG_ITEM_CYCLE_TIME | Kind: kpi
English synonyms: lead time, turnaround time, TAT
Arabic synonyms: زمن الدورة, مدة الإنجاز

## rework

KPI ID: REWORK_RATE | Kind: kpi
English synonyms: rework rate, re-do, errors
Arabic synonyms: إعادة العمل

## clearance ratio

KPI ID: CLEARANCE_RATIO | Kind: kpi
English synonyms: handled to received, drain ratio
Arabic synonyms: نسبة الإنجاز إلى الوارد

## work in progress

English synonyms: WIP, in progress, open work
Arabic synonyms: قيد التنفيذ, العمل الجاري

## deferred work

English synonyms: deferrable work, non-real-time work, asynchronous work
Arabic synonyms: العمل المؤجل, الأعمال غير الفورية

## MAPE

KPI ID: MAPE | Kind: kpi
English synonyms: mean absolute percentage error
Arabic synonyms: متوسط نسبة الخطأ المطلق

## forecast bias

KPI ID: FORECAST_BIAS | Kind: kpi
English synonyms: over-forecast, under-forecast, bias
Arabic synonyms: انحياز التوقعات, تحيز التوقعات

## tracking signal

KPI ID: TRACKING_SIGNAL | Kind: kpi
English synonyms: cumulative forecast error, bias signal
Arabic synonyms: إشارة التتبع

## forecast accuracy percent

KPI ID: FORECAST_ACCURACY | Kind: kpi
English synonyms: accuracy percent, 1 - WAPE
Arabic synonyms: دقة التوقعات الإجمالية

## forecast variance

KPI ID: FORECAST_VARIANCE | Kind: kpi
English synonyms: volume vs forecast, actual vs forecast
Arabic synonyms: الفرق بين الحجم الفعلي والمتوقع

## AHT variance

KPI ID: AHT_VARIANCE | Kind: kpi
English synonyms: AHT vs forecast
Arabic synonyms: الفرق في متوسط وقت المعالجة

## workload

KPI ID: WORKLOAD_HOURS | Kind: kpi
English synonyms: workload hours, work content, volume times AHT
Arabic synonyms: عبء العمل, ساعات عبء العمل

## interval hit rate

KPI ID: INTERVAL_FORECAST_HIT_RATE | Kind: kpi
English synonyms: intervals within tolerance, interval accuracy
Arabic synonyms: نسبة الفترات ضمن الدقة المقبولة

## seasonality

English synonyms: seasonal pattern, day of week effect, time of day pattern
Arabic synonyms: الموسمية, النمط الموسمي

## intraday distribution

English synonyms: interval profile, intraday profile, distribution, arrival pattern
Arabic synonyms: التوزيع خلال اليوم, نمط الوصول

## forecast horizon

English synonyms: lead time, planning horizon
Arabic synonyms: أفق التوقع

## reforecast

English synonyms: intraday forecast, forecast refresh
Arabic synonyms: إعادة التوقع

## hidden demand

English synonyms: unconstrained demand, lost demand, blocked demand
Arabic synonyms: الطلب غير المرئي

## outlier

English synonyms: anomaly, special event day
Arabic synonyms: قيمة شاذة

## net staffing

KPI ID: NET_STAFFING | Kind: kpi
English synonyms: staffing variance, over under staffing, net staffing gap, staffing gap
Arabic synonyms: صافي التوظيف, الفرق بين المطلوب والفعلي

## staffing variance

KPI ID: STAFFING_VARIANCE | Kind: kpi
English synonyms: staffing vs required, staffing percent
Arabic synonyms: الفرق بين عدد الموظفين الفعلي والمطلوب

## understaffing

KPI ID: UNDERSTAFFING_HOURS | Kind: kpi
English synonyms: understaffed, short staffed, shortage of agents
Arabic synonyms: نقص الموظفين, نقص الكوادر

## overstaffing

KPI ID: OVERSTAFFING_HOURS | Kind: kpi
English synonyms: overstaffed, excess staff, surplus agents
Arabic synonyms: زيادة الموظفين, فائض الموظفين

## schedule efficiency

KPI ID: SCHEDULE_EFFICIENCY | Kind: kpi
English synonyms: schedule fit quality, coverage efficiency
Arabic synonyms: كفاءة الجدولة

## schedule fit

KPI ID: SCHEDULE_FIT | Kind: kpi
English synonyms: coverage, schedule coverage
Arabic synonyms: مطابقة الجدول للاحتياج, تغطية الجدول

## FTE

English synonyms: full-time equivalent, FTEs
Arabic synonyms: معادل الدوام الكامل, موظف بدوام كامل

## headcount

English synonyms: HC, staff count, head count
Arabic synonyms: عدد الموظفين, العدد الفعلي للموظفين

## hiring plan

KPI ID: HIRING_PLAN_ATTAINMENT | Kind: kpi
English synonyms: recruitment plan, hiring classes, class plan
Arabic synonyms: خطة التوظيف

## headcount vs plan

KPI ID: HEADCOUNT_VS_PLAN | Kind: kpi
English synonyms: actual vs plan headcount
Arabic synonyms: الفرق بين عدد الموظفين والخطة

## new-agent share

KPI ID: NEW_AGENT_SHARE | Kind: kpi
English synonyms: new hire share, agents in ramp, nesting population
Arabic synonyms: نسبة الموظفين الجدد

## ramp-up

English synonyms: learning curve, nesting, speed to proficiency, time to competency
Arabic synonyms: مرحلة التهيئة, منحنى التعلم

## time to proficiency

KPI ID: TIME_TO_PROFICIENCY | Kind: kpi
English synonyms: speed to proficiency, time to competency, ramp time
Arabic synonyms: الوقت اللازم للوصول إلى الكفاءة

## occupancy cap

English synonyms: max occupancy, occupancy limit
Arabic synonyms: حد الإشغال الأقصى

## erlang

English synonyms: erlangs, traffic intensity, offered load, erlang C, erlang B, erlang A, erlang X
Arabic synonyms: إيرلانغ, نظرية الطوابير

## square-root staffing

English synonyms: QED, Halfin-Whitt, safety staffing
Arabic synonyms: قاعدة الجذر التربيعي للتوظيف

## concurrency

English synonyms: max concurrent chats, multi-tasking, parallel chats
Arabic synonyms: التزامن, عدد المحادثات المتزامنة

## multi-skill

English synonyms: cross-skilled, skills-based routing, multi skilling, blended agent
Arabic synonyms: تعدد المهارات, التوجيه حسب المهارة

## roster

English synonyms: rota, shift pattern, work pattern, shift plan
Arabic synonyms: جدول الدوام, نمط الدوام

## shift

English synonyms: shift, tour, work day
Arabic synonyms: الوردية, الشفت

## shift bidding

English synonyms: schedule bidding, shift bid
Arabic synonyms: اختيار الورديات

## shift swap

English synonyms: shift trade, swap
Arabic synonyms: تبديل الورديات

## voluntary time off

English synonyms: VTO, voluntary leave early
Arabic synonyms: إجازة اختيارية, وقت مستقطع طوعي

## overtime

KPI ID: OVERTIME_RATE | Kind: kpi
English synonyms: OT, extra hours, extra shift
Arabic synonyms: العمل الإضافي, الوقت الإضافي

## exception

English synonyms: schedule exception, adherence exception, approved deviation
Arabic synonyms: استثناء من الجدول

## time off

English synonyms: leave, annual leave, vacation, holiday request
Arabic synonyms: الإجازة, إجازة سنوية

## planned shrinkage

KPI ID: SHRINKAGE_PLANNED | Kind: kpi
English synonyms: internal shrinkage, scheduled activities lost time
Arabic synonyms: الفاقد المخطط

## unplanned shrinkage

KPI ID: SHRINKAGE_UNPLANNED | Kind: kpi
English synonyms: external shrinkage, unscheduled lost time
Arabic synonyms: الفاقد غير المخطط

## in-office shrinkage

KPI ID: SHRINKAGE_IN_OFFICE | Kind: kpi
English synonyms: in-centre shrinkage, on-site shrinkage
Arabic synonyms: الفاقد داخل المركز

## out-of-office shrinkage

KPI ID: SHRINKAGE_OUT_OF_OFFICE | Kind: kpi
English synonyms: out-of-centre shrinkage, absence shrinkage
Arabic synonyms: الفاقد خارج المركز

## absenteeism

KPI ID: ABSENTEEISM | Kind: kpi
English synonyms: absence, absence rate, sickness, no show
Arabic synonyms: نسبة الغياب, الغياب

## schedule conformance

KPI ID: CONFORMANCE | Kind: kpi
English synonyms: conformance, hours worked vs scheduled
Arabic synonyms: المطابقة مع الجدول

## attrition

KPI ID: ATTRITION | Kind: kpi
English synonyms: turnover, employee turnover, churn of agents, staff turnover, leavers rate, resignation rate
Arabic synonyms: معدل دوران الموظفين, الدوران الوظيفي, الاستقالات

## early attrition

KPI ID: EARLY_ATTRITION_90D | Kind: kpi
English synonyms: new hire attrition, first 90 days attrition
Arabic synonyms: ترك الموظفين الجدد مبكرا

## tenure

KPI ID: AVG_TENURE | Kind: kpi
English synonyms: length of service, years of service
Arabic synonyms: مدة الخدمة

## employee NPS

KPI ID: ENPS | Kind: kpi
English synonyms: eNPS
Arabic synonyms: صافي نقاط ترويج الموظفين

## agent engagement

KPI ID: AGENT_ENGAGEMENT | Kind: kpi
English synonyms: agent satisfaction, ESAT, employee satisfaction
Arabic synonyms: رضا الموظفين, ارتباط الموظفين

## training hours

KPI ID: TRAINING_HOURS_PER_AGENT | Kind: kpi
English synonyms: training per agent
Arabic synonyms: ساعات التدريب

## coaching

KPI ID: COACHING_HOURS_PER_AGENT | Kind: kpi
English synonyms: coaching hours, feedback sessions, one to one, 1:1
Arabic synonyms: التوجيه, جلسات التوجيه

## span of control

KPI ID: SPAN_OF_CONTROL | Kind: kpi
English synonyms: agents per team leader, team size
Arabic synonyms: نطاق الإشراف

## late login

KPI ID: LATE_LOGIN_RATE | Kind: kpi
English synonyms: late start, lateness, tardiness
Arabic synonyms: التأخر في تسجيل الدخول, التأخير

## cost per contact

KPI ID: COST_PER_CONTACT | Kind: kpi
English synonyms: CPC, cost per call, unit cost, cost to serve
Arabic synonyms: تكلفة الاتصال, تكلفة المكالمة الواحدة

## cost per resolution

KPI ID: COST_PER_RESOLUTION | Kind: kpi
English synonyms: cost per resolved contact
Arabic synonyms: تكلفة الحل

## cost per FTE

KPI ID: COST_PER_FTE | Kind: kpi
English synonyms: cost per agent, labour cost per FTE
Arabic synonyms: تكلفة الموظف

## contacts per FTE

KPI ID: CONTACTS_PER_FTE | Kind: kpi
English synonyms: productivity per FTE, calls per agent per period
Arabic synonyms: إنتاجية الموظف

## seat utilisation

KPI ID: SEAT_UTILISATION | Kind: kpi
English synonyms: seat usage, desk utilisation, seat occupancy
Arabic synonyms: استخدام المقاعد

## revenue per contact

KPI ID: REVENUE_PER_CONTACT | Kind: kpi
English synonyms: sales per contact
Arabic synonyms: الإيراد لكل اتصال

## contact rate

KPI ID: CONTACT_RATE | Kind: kpi
English synonyms: connect rate, answer rate (outbound)
Arabic synonyms: نسبة الوصول للعملاء

## right-party contact

KPI ID: RPC_RATE | Kind: kpi
English synonyms: RPC, right party contact, verified contact
Arabic synonyms: الوصول للشخص المطلوب

## dialer abandon

KPI ID: DIALER_ABANDON_RATE | Kind: kpi
English synonyms: predictive dialer abandon, silent call, nuisance call rate
Arabic synonyms: المكالمات المتروكة من المنسق الآلي

## answering machine detection

English synonyms: AMD, voicemail detection
Arabic synonyms: كشف الرد الآلي

## promise to pay

KPI ID: PROMISE_TO_PAY_RATE | Kind: kpi
English synonyms: PTP, payment promise
Arabic synonyms: وعد بالدفع

## list penetration

KPI ID: LIST_PENETRATION | Kind: kpi
English synonyms: list usage, dialled share of list
Arabic synonyms: استهلاك القائمة

## predictive dialer

English synonyms: power dialer, progressive dialer, preview dialer, auto dialer
Arabic synonyms: المنسق الآلي, الاتصال الآلي التنبؤي

## ACD

English synonyms: automatic call distributor, contact routing, platform queue
Arabic synonyms: موزع المكالمات الآلي

## IVR

English synonyms: voice menu, auto attendant, phone menu
Arabic synonyms: الرد الآلي, نظام الرد الصوتي التفاعلي

## workforce management

English synonyms: WFM, workforce planning, resource planning
Arabic synonyms: إدارة القوى العاملة, التخطيط للقوى العاملة

## real-time management

English synonyms: RTA, real-time adherence, intraday management, command center
Arabic synonyms: الإدارة اللحظية, مراقبة الأداء اللحظي

## quality monitoring

English synonyms: QM, QA, call monitoring, call evaluation
Arabic synonyms: مراقبة الجودة, ضمان الجودة

## voice of the customer

English synonyms: VoC, customer feedback
Arabic synonyms: صوت العميل

## service level agreement

English synonyms: SLA, OLA, operational level agreement
Arabic synonyms: اتفاقية مستوى الخدمة

## wrap code

English synonyms: disposition code, contact reason, call reason, reason code, dispo
Arabic synonyms: رمز الإغلاق, سبب الاتصال, رمز نتيجة المكالمة

## skill group

English synonyms: skill, split, hunt group, service group, LOB, line of business, VDN
Arabic synonyms: مجموعة المهارة, خط الأعمال

## blended

English synonyms: blended agent, blending, multichannel agent
Arabic synonyms: موظف متعدد القنوات

## virtual hold

English synonyms: virtual queue, callback in queue
Arabic synonyms: الانتظار الافتراضي

## WFM analyst

English synonyms: forecaster, scheduler, planner, resource planner, capacity planner
Arabic synonyms: محلل التخطيط, مخطط القوى العاملة

## real-time analyst

English synonyms: RTA analyst, intraday analyst, traffic controller
Arabic synonyms: محلل الأداء اللحظي

## team leader

English synonyms: supervisor, TL, line manager, team lead
Arabic synonyms: قائد الفريق, المشرف

## peak hour

English synonyms: busy hour, busy period, peak interval, rush
Arabic synonyms: ساعة الذروة, فترة الذروة

## Ramadan hours

English synonyms: Ramadan schedule, Ramadan shift
Arabic synonyms: دوام رمضان, ساعات رمضان
