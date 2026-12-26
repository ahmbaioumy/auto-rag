# Planted problems (answer key)

The POC database covers **1 to 26 November 2026**, half-hour intervals, 7 queues. POC "today" is **27 Nov 2026**. Normal days meet target; these five problems were planted on purpose so root-cause answers can be checked. Exact figures are in `poc/golden/golden_questions.md`.

| ID | Date and time | Queue | What was planted | Main contributing driver (claim level L3) | Evidence the app should use |
| --- | --- | --- | --- | --- | --- |
| P1 | 26 Nov, 10:00-17:00 | Q01 Voice - Prestige | Logged-in agents cut to about 55% of plan; 7 scheduled Prestige agents absent (Sick) | Understaffing from absence | fact_queue_interval.logged_in_agents vs fact_wfm_interval.required_agents; fact_agent_daily status and absence_reason; volume and AHT normal |
| P2 | 18 Nov, 09:00-11:30 | Q02 and Q03 Voice - Consumer | IVR self-service failed; calls to agents +60% (09:00-11:00) and +20% (11:00-11:30) | IVR outage pushing self-service calls to agents | fact_ivr_interval self_served and ivr_errors; event EV-1003; offered vs forecast; notes about failed IVR payment |
| P3 | 24 Nov, 13:00-18:00 | Q03 Voice - Consumer Arabic | AHT +45% | Billing system slowness | AHT vs forecast AHT and vs 17 Nov; event EV-1004; Arabic notes about slow billing screens |
| P4 | 16 Nov, all day | Q05 Chat - Consumer | Volume +35% above forecast; staffing on plan | Volume above forecast after SMS campaign | offered vs forecast; event EV-1002 (campaign); notes about Double Data offer |
| P5 | 19-26 Nov | Q07 Email - Consumer | Received +25%; 2 of 10 email agents on annual leave | Demand up and capacity down, backlog grows daily | fact_email_daily received > handled every day; fact_agent_daily Annual leave |

**Natural noise (not planted):** Voice - Consumer Arabic misses its 80% target slightly on 23 and 26 Nov (about 77%). A good answer calls these small misses, not incidents.

**Rules for a correct root-cause answer:** name the main contributing driver first with its numbers, attach the supporting evidence (event, absence records, notes) that raises it to claim level L3, and state what was normal (for example "volume was on forecast"). Never say "root cause" or "proven" (`docs/DIAGNOSTIC_VALIDATION.md`). P4 (chat) must not quote an Erlang staffing figure: Erlang C is not supported for chat.
