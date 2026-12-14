# CX / WFM domain pack v2.0.1 - research notes

## v2.0.1 v6 review correction (2026-12-13)

This patch preserves all 180 KPI IDs and 234 standard-field IDs. It narrows the declared Erlang C method to voice-only, single-skill synchronous operation. The reference pack plugin spec rejects chat, messaging and email; the YAML method now matches that contract and removes the unsupported concurrency scalar from the queueing formula. Video is also excluded until an explicit matching implementation/model is validated. Erlang X remains documentation-only and must not be computed from the current pack.

`WAPE` remains `SUM(ABS(actual - forecast))/SUM(actual)`, with declared forecast snapshot, horizon and staffed grain. It is undefined when aggregate actuals sum to zero; use signed bias and MAE/RMSE alongside it where material. `FORECAST_ACCURACY` is retained for stable-ID compatibility but clarified as a mathematical complement `1-WAPE`, which may be negative; do not label it as a universal accuracy metric. Existing benchmark records remain historical source material and must not be treated as WAPE targets when their evidence is MAPE-specific.

Service-level ratios must aggregate numerator and denominator at the requested grain. Fixture example on Q01 / 26 Nov: **64.37389771%** correct versus **76.05765079%** when naïvely averaging interval percentages. The v6 review harness also measured false join inflations of 6x at interval-time-only join and 288x for a daily balance joined to 288 half-hour queue rows by date alone. These examples are proof of arithmetic on synthetic fixture data, not production frequency claims.

This is a proposed review correction, not domain-owner or native-Arabic expert approval. The inherited validator is structural and does not prove a formula's source semantics. Refer to `../../../docs/V6_PROOF_RESULTS.md` for commands/results. The manifest still references plugin entrypoints absent from this archive; no executable pack plugin is provided here.

---

# Historical v2.0 research notes follow

Date: 12 Dec 2026. Output: `definitions.yaml` (v2.0), `validate_pack.py`, `check_erlang.py`. Build scripts that regenerate the YAML from the v1.3 file are in `src/` (not part of the pack).

## 1. Summary (10 lines)

1. v1.3 had 52 KPIs, 57 standard fields and 17 glossary terms. v2.0 has 180 KPIs, 234 standard fields and 166 glossary terms. All v1.3 KPI ids, field names, glossary terms, channels and the executable `diagnosis` section are kept.
2. Every standard field now declares type, unit, grain, additivity and meaning (meaning = the description). Every KPI declares additivity, applies_to channels, notes and source.
3. v1.3 KPI formulas written as prose (FCR, NPS, QA, shrinkage, attrition, absenteeism and others) were rewritten in standard field names so they can be validated.
4. Interaction flags and row-count helpers (`contact_count`, `followed_by_repeat_flag`, `csat_satisfied_flag` and so on) make ratio KPIs computable as SUM(num) / SUM(den) without new formula syntax.
5. New sections: `parameters`, `field_name_hints`, `forecasting_methods`, `capacity_planning`, `driver_chains` (15 contributing-driver chains), `benchmarks` (20 entries with source and caveat).
6. `wfm_methods` now covers Erlang C, A, B, X (X documented, not computed), square-root staffing, chat and messaging concurrency, back-office deferred work, multi-skill principles, occupancy cap, dialer pacing and intraday actions.
7. Validation rules grew from 6 to 36 (identities, state sums, stock and flow checks, dialer and survey checks, forecast snapshot rule, Arabic normalisation).
8. Erlang C is checked against the three vectors in `plugins/SPEC.md`; Erlang B, Erlang A and the abandonment identity are checked independently (`check_erlang.py`).
9. Several definitions are contested (section 4); the pack keeps them as named variants instead of picking one silently.
10. Arabic is the weakest area: 90 KPI names and 68 glossary entries are marked medium confidence and 35 KPI names and 61 glossary entries low. A native Gulf contact-center reviewer is needed before users see them.

## 2. Coverage map (my estimate of how much of the field the pack covers)

| Area | Est. coverage | Covered | Not covered |
| --- | --- | --- | --- |
| A. WFM core | about 85% | forecasting methods and accuracy metrics (WAPE, MAPE, MAE, SMAPE, bias, tracking signal, hit rate, workload error), capacity chain, shrinkage categories and in/out-of-office cut, attrition, ramp, hiring class sizing, schedule fit and efficiency, net staffing, adherence and conformance variants, occupancy and utilisation, Erlang C, A, B, square-root rule, concurrency, deferred work, dialer pacing | Erlang X formula (no open reference found), multi-skill mathematics (principles only), shift-pattern and break optimisation rules, skills-routing algorithms, simulation method details, ramp curves (company data) |
| B. Accessibility and operations | about 85% | SL variants mapped to Cisco's three types, ASA, abandon variants, short abandons, longest wait, handle-time parts, transfers (blind and consult), conference, hold, callbacks, voicemail, blocking, overflow, RONA, IVR and bot metrics, digital first response, resolution time, messages per conversation, back-office flow | Vendor-specific field names (only generic hints and three Cisco names), trunk and SIP capacity planning beyond Erlang B, voicebot metrics beyond containment |
| C. Quality and customer outcomes | about 75% | FCR variants and methods, repeat contact (forward and backward), CSAT, DSAT, NPS, CES, QA score, coverage, pass rate, compliance, calibration, sentiment, complaints (volume, rate, SLA, resolution time, escalation, external escalation, upheld, reopen), retention save, sales conversion, churn | Regulator-specific complaint taxonomies, CSAT scale conventions per survey, text analytics topic metrics, verified UAE regulatory deadlines |
| D. Agent and people | about 75% | attrition (annualised, voluntary, involuntary, early), absenteeism variants, tenure, training and coaching hours, time to proficiency, eNPS, engagement, span of control, vacancy, overtime | burnout scoring models, pay and incentive metrics, performance-management scorecards |
| E. Cost and efficiency | about 70% | cost per contact, resolution, minute, FTE, paid hour; labour share; contacts per FTE; revenue per contact; productive hours; seat utilisation | activity-based costing, outsourcing rate cards, cost of attrition model, ROI of self-service |
| F. Data fields, entities, validation, additivity | about 80% | 234 fields all with additivity, 27 entities, 17 relationships, 36 validation rules | vendor table schemas, CRM case state models, full dialer disposition lists |
| G. Diagnosis knowledge | about 65% | 15 chains with checks and evidence, worded as contributing drivers | quantified effect sizes (company-specific), cross-chain interaction rules, seasonal rule sets |
| H. Glossary and Arabic | about 60% | 166 terms, 484 English and 261 Arabic synonyms, roles, platforms | Arabic is mostly unverified (see section 5); no dialect coverage; no Gulf vendor-specific jargon |
| I. Benchmarks | about 55% | 20 sourced entries with caveats | most ranges are US-centric or vendor data; no verified Gulf telecom benchmarks; no NPS, CSAT or AHT benchmark by industry |

Overall: roughly 75% of the KPIs, formulas, fields and terms a WFM and CX analyst uses in daily work. This is my judgement, not a measured figure.

## 3. Formula sources and confidence

"Verified" = the definition was read on the source page during this session. "Standard" = a textbook definition I applied from background knowledge (not re-read here). "Pack convention" = the pack's own choice.

| Formula or rule | Source | Status |
| --- | --- | --- |
| Service level variants (answered within threshold over offered, over offered minus abandoned, positive treatment) | Cisco doc 216240 (ignore, negative, positive) | Verified. The Cisco page notes a variant subtracting router-dequeued calls and its own example is inconsistent with the simple form |
| SL = answered within target / conversations included; abandons and flow-outs included or excluded by admin | Genesys Cloud metric definitions | Verified |
| AHT = talk + hold + ACW (+ dialing and contacting for outbound); ASA excludes unanswered | Genesys Cloud metric definitions | Verified |
| Occupancy = interacting (plus after-interaction work) / logged-in available time; predicted vs actual | Genesys metric definitions; Genesys agent-occupancy page; Verint | Verified |
| Shrinkage % = hours lost to non-productive activities / total scheduled hours; gross-up = required / (1 - shrinkage) | NICE glossary; Aspect | Verified |
| Planned categories (breaks, lunch, training, meetings, leave, projects, planned downtime) and unplanned (absenteeism, sick, late, early leave) | Aspect; NICE (internal vs external) | Verified |
| In-office vs out-of-office shrinkage | Pack convention (location-based cut) | NICE and Aspect pages do not use this split |
| Schedule conformance = actual time worked / scheduled time | NICE glossary | Verified |
| Adherence = time in adherence / scheduled adherence time; exceptions are a company decision | NICE (German page); Verint | Verified (NICE gives no target) |
| FCR internal and external methods, repeat window 1-30 days, 70% average, 80% world class, internal method 10-20 points higher | SQM Group pages | Verified |
| WAPE = sum abs error / sum actual; MAPE unstable at low volume; bias check separately; use seasonal naive baseline | Soon.works; Call Centre Helper | Verified in words. The formulas themselves are standard (the Soon.works page gives no formulas) |
| Tracking signal = cumulative error / MAD; threshold about +/-4 | Standard forecasting definition | Not verified here; threshold is a rule of thumb |
| SMAPE as 2 abs(F-A) / (abs(A) + abs(F)) | Standard | Not verified; several variants exist |
| Erlang B recursion, Erlang C from Erlang B, traffic A = lambda x h | Wikipedia (Erlang unit) and my own check | Recursion checked numerically (10 erlangs on 15 lines gives 3.65%); the Wikipedia text did not render the equations |
| Erlang C vectors (21 agents, SL 82.63% and two others) | plugins/SPEC.md | Reproduced exactly by `check_erlang.py` |
| Erlang A: M/M/N+M, P(Ab) = theta x E[W], reduces to Erlang C as theta tends to 0 | Technion Erlang A note (read); Gans, Koole and Mandelbaum 2003 (search result only, not read in full) | Verified identity numerically |
| Square-root staffing N = R + beta sqrt(R); delay probability and wait approximations | Koole and Mandelbaum 2002 (the page at math.vu.nl, first 100,000 of 114,910 characters read) | Verified. Title of the paper inferred from the URL; confirm |
| Erlang X = Erlang A plus retrials and finite capacity, credited to Koole | Call Centre Helper blog | Blog only; the page cites no paper. No formula in the pack |
| Concurrency factors 1, 1.7, 2.5, 2.9, 3.5 for 1 to 5 chats; EAHT = AHT / factor | Call Centre Helper (Erlang C for chat) | Verified; the page says Erlang C needs adjustment but does not say it is invalid. The reasons given in the pack for invalidity are standard queueing arguments plus the plugin rule in SPEC.md |
| Email FTE example (336 emails per day, AHT 480 s, 80% in 4 h, 85% occupancy, 19.5% shrinkage, 9 h gives about 8.6 FTE) | Call Centre Helper | Verified as an example only |
| Little's law (WIP = throughput x time in system) | Standard | Not re-read |
| NPS = % promoters (9-10) minus % detractors (0-6) | Wikipedia (NPS) | Verified |
| CES 2.0 style "agree" share and mean score | Standard practice (CEB/Gartner) | Not verified in this session; search returned vendor glossaries only |
| CSAT top-two box | Standard practice | Not verified in this session |
| Attrition = separations / average headcount x 100, annualised | Parloa knowledge hub (formula example); standard | Verified on the secondary page |
| Dialer abandon: 3% of live calls per campaign; Ofcom 24 hours; FTC per day or 30-day campaign | Ofcom statement; FTC Federal Register 2008 | Verified. FTC page read only in part (first 100,000 of 377,027 characters); later rule changes (a 2026 FCC notice appears in search titles) not checked |
| Abandoned call = not connected to an agent within 2 seconds of the greeting | FTC Federal Register 2008; Ofcom (2 seconds for the information message) | Verified |
| Occupancy ranges (85% ceiling; 85-95% aim; above 90% burnout risk) | Call Centre Helper; Verint; Genesys | Verified; the sources disagree (see contested list) |
| Ramp, nesting, 6 months to full productivity, ramp example (9,700 vs 10,000 calls) | ICMI article | Verified |
| UAE telecom complaint path (provider first, then TRA within about 3 months, provider replies in 3 business days) | Al Tamimi | Verified; law-firm summary of the 2017 amendment; the page says TRA, current authority is TDRA |
| Live chat benchmarks (wait 23.6 s, response 44.8 s, duration 8m50s, CSAT 79.9%) | Comm100 2025 report | Verified; vendor data, 2024 |
| Cost per contact ($8.01 live, $0.10 self-service; 9% fully resolve in self-service) | Gartner press release 25 Sep 2019 | Verified |
| Attrition figures (SQM 35% and 38%, ContactBabel 31% mean and 24% median, Gartner 25% median, COPC 87% outsourced median, $14,113 replacement cost) | Parloa knowledge hub, which cites the originals | Secondary only; primary reports not read |
| Mean speed to answer 75 s, call duration over 6.5 min, cost per inbound call $7.46 | ContactBabel US decision-makers guide (2021 summary) | Verified on the summary PDF |
| Schedule efficiency, net staffing, understaffing hours, planned occupancy | WFM practice; pack definitions | Pack convention (contested) |
| Derived field and flag definitions (contact_count, followed_by_repeat_flag, interval_within_tolerance_flag and similar) | Pack convention | Not from any source |

## 4. Contested definitions and the variants kept

| Topic | Variants | How the pack handles it |
| --- | --- | --- |
| Service level and abandons | Abandons ignored, counted against (negative), counted as met (positive); short abandons removed or not | Five variants of SERVICE_LEVEL, mapped to Cisco's three types; always show the variant |
| Abandon rate | Raw; excluding short abandons; only abandons after the threshold | Three variants; state which |
| AHT | With or without consult, conference, ring and dialing time; platform total vs parts | Three variants |
| Occupancy vs utilisation | Occupancy denominator: logged-in, available or scheduled on-queue time. Utilisation: handle time / paid or scheduled time. Some vendors use the words interchangeably | Occupancy KPIs keep logged-in time; UTILISATION now defaults to handle / scheduled time and keeps the v1.3 formula as UTIL_LOGIN_PRESENCE (which equals CONFORMANCE) |
| Occupancy target | 85% ceiling (Call Centre Helper); 85-95% aim (Verint); above 85-90% risk (Genesys) | Pack cap stays 90%; benchmark B07 shows all three |
| Shrinkage | Planned vs unplanned (NICE internal/external, Aspect); in-office vs out-of-office; paid vs unpaid; whether leave is included | Planned, unplanned, in-office and out-of-office KPIs; V36 checks consistency |
| Adherence vs conformance | Adherence = right activity at the right time. Conformance = total time worked vs scheduled. Tools differ; exceptions handling differs | Two KPIs; adherence has a with-exceptions variant |
| FCR | Customer survey (SQM external), repeat-contact data (internal), agent flag; repeat window 1-30 days; same or any channel | Three variants and a window parameter |
| Repeat contact | Forward-looking (followed by a repeat) vs backward-looking (is a repeat) | Two KPIs and two flags |
| Containment | Strict (completed task) vs broad (did not reach an agent); bot containment with or without a repeat window | Variants for IVR; notes for bots |
| Absenteeism | Time-based vs shift-based; planned leave in or out | Three variants |
| Attrition | Voluntary only or all; opening or average headcount; cohort vs calendar | Average headcount, all leavers; voluntary, involuntary and 90-day versions as separate KPIs |
| Forecast accuracy | MAPE (per-interval, unstable) vs WAPE (volume-weighted); measure forecast snapshot or later reforecast | WAPE preferred; MAPE kept; V31 requires the locked snapshot |
| Schedule efficiency | Penalise only under-coverage, or both; denominator required or scheduled | One version; notes mark it as contested |
| Dialer abandon measurement | Per day per campaign vs over 30 days; with or without AMD false positives | Rate defined as dialer-abandoned / live answers; regulatory text in notes |
| Chat concurrency | Policy cap vs achieved; AHT per chat vs workload per chat | CHAT_CONCURRENCY (achieved) and the channel setting (policy cap) |
| Cost per contact | Labour only vs all-in; per answered vs per handled; self-service included or not | One variant; scope note |
| Backlog | With or without work in progress; calendar vs business-hours age | Notes; wip_closing field is separate |
| SLA for email | First response vs resolution; calendar vs business hours | Notes on EMAIL_SLA |

## 5. Arabic: what is reliable and what is not

- Original v1.3 Arabic names and glossary Arabic (52 KPIs and 17 glossary terms) were kept unchanged and marked high; I did not re-verify them.
- New names are my own translations. Medium = a natural, common translation (for example نسبة الغياب, التصعيد, الشكاوى, الوردية, ساعة الذروة). Low = my best guess where Gulf practice may differ or the English term is often used untranslated (for example RONA, blind transfer, tracking signal, schedule efficiency, intraday distribution, deferred work, ombudsman).
- Web searches for Arabic WFM terminology returned vendor blog pages, not authoritative glossaries; no Gulf-specific glossary was found. Many Gulf WFM teams use English terms (shrinkage, adherence, AHT) in Arabic speech. Add those in the company glossary.
- Items to check first: ombudsman and regulator names, "الفاقد" for shrinkage, "الدوران الوظيفي" vs "التسرب" for attrition, "الشفت" vs "الوردية", and the NPS name.
- Two KPIs have name_ar null (CONFERENCE_RATE and MAX_QUEUE_DEPTH). CONTACTS_ABANDONED carries no confidence flag; it reuses the existing Arabic for abandoned calls.

## 6. Things I was unsure about

- Erlang X: no open formula was found; the pack only describes it and says not to compute it.
- Tracking signal threshold (about +/-4) is a rule of thumb; I did not find a source.
- Genesys Cloud WFM definitions page returned no adherence or forecasting definitions in the fetched text; adherence, conformance and shrinkage rely on NICE, Verint and Aspect pages.
- COPC CX Standard KPI definitions are behind registration; the public pages name no KPI. The pack does not claim COPC definitions.
- Gans, Koole and Mandelbaum 2003 appeared in search results and is cited for the model taxonomy, but I did not read the PDF in full.
- The `where` key on MAPE and the new KPI keys (applies_to, additivity, source, name_ar_confidence) and new sections are not in the contract's KPI key list; the contract says the core ignores sections it does not know. Confirm the loader tolerates unknown KPI keys, and that MAPE is not computed without the `where: offered > 0` filter (division by zero).
- `manifest.yaml` still says version 1.3.0 and `plugins/SPEC.md` says pack 1.3; both need a bump (not edited, per instruction). `meaning` is kept as the field description key to match v1.3.
- Fields without a KPI formula (16, listed by the validator) are kept because they feed method sections, validation rules or mapping (for example available_agents, backlog_opening, wip_closing).

## 7. Sources

Type key: OFFICIAL = regulator or standards body; VENDOR = software or services vendor; ANALYST = research firm or industry association; ACADEMIC = papers and lecture notes; BLOG = practitioner blog, Wikipedia or law-firm summary.

| Type | Source | URL |
| --- | --- | --- |
| OFFICIAL | Ofcom, persistent misuse statement (abandoned calls 3%, 2 s message, 72-hour rule) | https://www.ofcom.org.uk/phones-and-broadband/unwanted-calls-and-messages/persistent_misuse |
| OFFICIAL | FTC Telemarketing Sales Rule amendment, Federal Register 29 Aug 2008 | https://www.govinfo.gov/content/pkg/FR-2008-08-29/html/E8-20253.htm |
| OFFICIAL (standards body, no public definitions) | COPC CX Standard release pages | https://www.copc.com/copc-standards/copc-cx-standards-release-6-0/ |
| VENDOR | Cisco, how to perform service level calculation (doc 216240) | https://www.cisco.com/c/en/us/support/docs/contact-center/unified-contact-center-enterprise/216240-how-to-perform-service-level-calculation.html |
| VENDOR | Genesys Cloud metric definitions | https://help.genesys.cloud/articles/metric-definitions/ |
| VENDOR | Genesys Cloud workforce management metric definitions (fetched text held no WFM definitions) | https://help.genesys.cloud/articles/workforce-management-metric-definitions/ |
| VENDOR | Genesys agent occupancy | https://www.genesys.com/en-gb/definitions/agent-occupancy |
| VENDOR | NICE glossary: shrinkage | https://www.nice.com/glossary/shrinkage |
| VENDOR | NICE glossary: schedule conformance | https://nice.com/glossary/schedule-conformance |
| VENDOR | NICE glossary: schedule adherence (German page) | https://www.nice.com/de/glossary/what-is-schedule-adherence |
| VENDOR | NICE CXone WFM staffing requirement calculations | https://help.nicecxone.com/content/workforcemanagement/staffingrequirementcalculations.htm |
| VENDOR | Aspect: call center shrinkage | https://www.aspect.com/resources/call-center-shrinkage-optimize-agent-scheduling |
| VENDOR | Verint: occupancy rate guide | https://www.verint.com/guides/calculating-occupancy-rate-in-contact-centers/ |
| VENDOR | Comm100 Live Chat Benchmark Report 2025 | https://www.comm100.com/wp-content/uploads/2025/03/application/pdf/Comm100-Live-Chat-Benchmark-Report-2025.pdf |
| ANALYST | SQM Group: calculating first call resolution rate | https://sqmgroup.com/resources/library/blog/calculate-first-call-resolution-rate |
| ANALYST | SQM Group: What is a good FCR rate (2022) | https://www.sqmgroup.com/pdf/WhatIsAGoodFCRRate2022.pdf |
| ANALYST | Gartner press release 25 Sep 2019 (cost per contact, self-service resolution) | https://www.gartner.com/en/newsroom/press-releases/2019-09-25-gartner-says-only-9--of-customers-report-solving-thei |
| ANALYST | ContactBabel US HROB 2021 summary | https://www.contactbabel.com/wp-content/uploads/2021/01/US-HROB-2021-Marketing-v3-WEBSITE.pdf |
| ANALYST (industry association) | ICMI: the true cost of contact center agent attrition | https://icmi.com/resources/2017/the-true-cost-of-contact-center-agent-attrition |
| ACADEMIC | Koole and Mandelbaum, queueing models of call centers (paper at the URL) | https://www.math.vu.nl/~koole/publications/2002aor/art.pdf |
| ACADEMIC | Technion, Erlang A note | https://aviman.technion.ac.il/files/References/Erlang_A.pdf |
| ACADEMIC | Gans, Koole and Mandelbaum, Telephone call centers: tutorial, review and research prospects (search result only) | https://aviman.technion.ac.il/files/References/Gans-Koole-Mandelbaum-CCReview.pdf |
| BLOG | Call Centre Helper: Erlang C for chat | https://www.callcentrehelper.com/erlang-c-for-chat-206984.htm |
| BLOG | Call Centre Helper: chat concurrency | https://www.callcentrehelper.com/chat-concurrency-206992.htm |
| BLOG | Call Centre Helper: Erlang X | https://www.callcentrehelper.com/erlang-x-206889.htm |
| BLOG | Call Centre Helper: methods to calculate forecast accuracy | https://www.callcentrehelper.com/methods-to-calculate-forecast-accuracy-230366.htm |
| BLOG | Call Centre Helper: required FTE for email | https://www.callcentrehelper.com/calculating-required-fte-for-email-206973.htm |
| BLOG | Call Centre Helper: maximum occupancy 85% | https://www.callcentrehelper.com/forecasting-fundamentals-9-maximum-occupancy-231177.htm |
| BLOG | Soon.works: forecast error metrics | https://soon.works/blog/understanding-performance-metrics-making-sense-of-forecast-errors |
| BLOG | Parloa: call center turnover rate (secondary compilation) | https://www.parloa.com/knowledge-hub/call-center-turnover-rate/ |
| BLOG (law firm) | Al Tamimi: resolving complaints relating to telecoms in the UAE | https://www.tamimi.com/law-update-articles/resolving-complaints-relating-to-telecoms-in-the-uae |
| BLOG (encyclopedia) | Wikipedia: Erlang (unit) | https://en.wikipedia.org/wiki/Erlang_(unit) |
| BLOG (encyclopedia) | Wikipedia: Net promoter score | https://en.wikipedia.org/wiki/Net_promoter_score |

Searched but not used for any claim: Verint/Calabrio shrinkage and adherence blogs, Assembled, Freshworks and LiveChat benchmark reports, Gartner CES pages, Forrester turnover blog, McKinsey talent factory, Ofcom annexes.
