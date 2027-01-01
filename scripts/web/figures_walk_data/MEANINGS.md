# Larkspur Support (invented): what every table and column means

Written before the walk. Data: scripts/fields/cc_a.py, seed 4101 (no real company). The admin of the walk chooses
every confirmation from the screen and from this list only.

## Tables (32): what one line is
| table | one line is | own number of a line |
|---|---|---|
| queues | one call queue (Billing, Tech Support, Sales, Retention) | queue_id |
| agents | one call-centre agent | agent_id |
| acd_2025_01 .. acd_2026_12 (24) | one queue in one half hour of one day. The 24 monthly tables hold the same thing | none |
| agent_queue_intervals | one agent in one hour of one day for one queue (2026) | none |
| schedules | one planned shift of one agent on one day | none |
| forecast | what was forecast for one queue on one day; queue_name TOTAL lines are the sum of the queues | none |
| qa_forms | one quality check of one call | form_id |
| surveys | one answered customer survey | survey_id |

No table is a state at one moment (stock): every number may be added over days. No two lines are copies of one event.
No column changed its unit or the meaning of its values over the months. Different column names mean different things
(offered, answered, abandoned, handled, forecast_calls are five different figures).

## Columns
- queues: queue_id number of the queue; queue_name its name; sl_seconds answer target in seconds.
- agents: agent_id; agent_name (a person's name, private); team (team name, not private); hired_on hiring date; status Active or Left.
- acd_*: interval_date day; interval_start half hour; queue_id -> queues; offered calls that arrived (short hang-ups
  included); answered calls answered; abandoned callers who hung up (short included); abandoned_short hung up under 5 s;
  answered_in_sl answered within the target; talk_sec / hold_sec / wrap_sec total seconds; wait_sec total wait of answered
  calls in seconds; sl_pct stored percentage of the line (never averaged); aht stored mm:ss of the line (never averaged).
- agent_queue_intervals: agent_id -> agents; work_date day; hour; queue_id -> queues; handled calls handled; talk_sec,
  hold_sec, wrap_sec seconds; staffed_sec seconds signed on in the hour, repeated on every queue line of the hour (count
  once); available_sec seconds waiting for calls.
- schedules: agent_id -> agents; work_date; shift_start; shift_end; activity Work, Training, Leave or Sick; planned_minutes.
- forecast: forecast_date day; queue_name (queue name or TOTAL); forecast_calls; forecast_aht_sec; required_agents.
- qa_forms: form_id; agent_id -> agents; call_date day of the call (the date the score counts for); review_date day of the
  check; evaluator name of the checker; score_pct score 0-100; critical_fail 1 = critical fail; call_length mm:ss.
- surveys: survey_id; queue_id -> queues; agent_id -> agents; answered_date; csat 1-5; nps 0-10; resolved Yes or No.

## Figures (the company's definitions)
- calls (volume) = sum of offered. Abandoned = sum of abandoned.
- abandon rate = (abandoned - abandoned_short) / (offered - abandoned_short), ratio of sums.
- service level = answered_in_sl / (offered - abandoned_short), ratio of sums.
- average handling time = (talk_sec + hold_sec + wrap_sec) / answered, ratio of sums, seconds.
- average wait before answer = wait_sec / answered.
- forecast volume = sum of forecast_calls without the TOTAL lines.

## How the numbers combine (written out after the first run, same content as above)
- Added up: offered, answered, abandoned, abandoned_short, answered_in_sl, talk_sec, hold_sec, wrap_sec, wait_sec,
  handled, available_sec, forecast_calls, required_agents, planned_minutes, critical_fail.
- Averaged: forecast_aht_sec, score_pct, csat, nps.
- Never added: sl_pct, aht, staffed_sec, hour, sl_seconds, call_length.
