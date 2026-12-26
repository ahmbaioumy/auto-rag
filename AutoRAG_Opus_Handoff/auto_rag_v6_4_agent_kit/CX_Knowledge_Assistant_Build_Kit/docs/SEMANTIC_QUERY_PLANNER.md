# Semantic query planner

**Status:** specification v3.2 (not implemented). **Owner component:** C21 in `ARCHITECTURE.md`. **Evaluation:** E16 in `EVALUATION.md`. **Precedence:** ranks below `CLAUDE.md` > `OWNER_DECISIONS.md` > `KNOWLEDGE_LAYER_SPEC.md` > `AUTO_RAG_ARCHITECTURE_v5.md` > `SPIKE_v5_AUTO_BUILD.md` > `PRD.md`.

A syntactically correct SQL query is not automatically analytically correct. The planner decides **whether** a set of metrics can be computed together at a requested grain, and **how**, before any SQL is built. The SQL builder (C10) only renders the plan the planner approves.

## 1. Formal model

All terms are generic core primitives (see `DOMAIN_PACK_CONTRACT.md`, vocabulary layers). The domain pack and company profile supply the instances.

| Element | Definition | Declared by |
| --- | --- | --- |
| **Dimension** | A set of members with a key (for example a queue list). Has attributes. May have a hierarchy (member → parent). | Pack entity (`primitive: dimension`) bound to a source table in the company profile |
| **Time dimension** | A dimension whose members are time buckets. Each time grain has a length in seconds, or is a calendar unit (day, week, month). Roll-up is only allowed from finer to coarser grain. | Core (calendar units) + pack (`time_grains`) |
| **Fact** | A source table whose rows are measurements. Has a declared **grain**: the set of dimension keys and the time grain that make a row unique. | Profile (from discovery, verified) |
| **Measure** | A numeric column of a fact, with an **aggregation rule per dimension**: `additive` (SUM over every dimension), `semi_additive` (SUM over non-time dimensions; over time use `last`, `first` or `avg`), `non_additive` (never summed; must be derived). | Pack standard field (`additivity`) |
| **Metric** | A formula over measures. Ratios and averages are always computed as aggregate(numerator) / aggregate(denominator) **at the target grain**, never as an average of row-level ratios. | Pack KPI |
| **Relationship** | Link between a fact or dimension and a dimension, with **cardinality** (`one_to_one`, `many_to_one`, `many_to_many`) and the join columns. A relationship has a trust level. | Profile (discovery + approval) |
| **Conformed dimension** | A dimension reachable from two facts through many-to-one paths. Two facts can only be compared through conformed dimensions. | Derived by the planner |
| **Completeness** | `complete` (all events) or `sample` (subset). Sample facts can produce rates and themes but never totals that are compared with complete facts. | Profile |

## 2. Planning rules

| # | Rule | Why |
| --- | --- | --- |
| R1 | Every metric resolves to measures from one **home fact**. A metric whose measures live in different facts is computed per fact first, then combined (drill-across). | Prevents row-level joins between facts |
| R2 | **Never join two facts at row level.** Each fact is aggregated to the target grain on its own, then the aggregated results are joined on conformed dimension keys. | Prevents fan-out |
| R3 | A join path may only follow `many_to_one` (or `one_to_one`) edges from the fact towards dimensions. A path that crosses a `one_to_many` or `many_to_many` edge is refused, unless the pack declares a **bridge with an allocation rule**. | Fan-out and double counting |
| R4 | The target grain must be **equal to or coarser than** the grain of every fact used. Requesting a finer grain than a fact holds (for example agent absence per half hour from a daily table) is refused with a plain message. | No invented detail |
| R5 | `semi_additive` measures are summed only over non-time dimensions; over time they use their declared rule (`last` for closing backlog). `non_additive` measures are never summed. | Wrong totals |
| R6 | Ratios and averages are computed from summed components at the target grain (R6 is checked by recomputing from components). | Simpson-type errors |
| R7 | Metrics from a `sample` fact cannot be combined with totals from `complete` facts. Rates within the sample are allowed and labelled "sample". | Misleading totals |
| R8 | A relationship below `verified` trust cannot be used in a plan that produces numbers (unless `trust.allow_inferred_in_answers` is on, then labelled). | Trust model |
| R9 | **Ambiguity:** if more than one valid join path exists between a fact and a dimension, the planner picks the default by evidence (query-history frequency, then the shortest path through proven keys), labels the answer with the path used and, when the paths give different numbers, shows both. A tie goes to the optional exception list. Nothing blocks chat waiting for the admin (CLAUDE.md rule 3, `KNOWLEDGE_LAYER_SPEC.md` §2 L2); an admin choice, if given, is saved and kept. | Silent wrong path |
| R10 | **Missing relationship:** if no valid path exists, the planner refuses and says which link must be confirmed. | No guessed joins |
| R11 | Time alignment: facts are combined only on a shared time grain after roll-up; time zones come from the calendar. | Off-by-one-day errors |
| R12 | Every plan carries a **plan certificate**: home facts, grain, join paths, aggregation per measure, rules applied. It is stored with the answer as evidence. | Auditability |
| R13 | **Same filter context:** when a metric divides values from two facts (for example contacts per agent), both sides get exactly the same member set, period and role scope before aggregation. | A filter applied to one side only gives a valid but wrong ratio |
| R14 | **Coverage check:** for each fact, member and period in the plan, the planner checks that the expected time buckets exist (from the time grain and calendar). Coverage below `planner.min_coverage_pct` (default 100% for totals) is shown in the certificate; totals with gaps are labelled or refused. | Missing half hours or late data silently lower totals |
| R15 | **Version and snapshot dimensions:** facts with several versions of the same row (forecast snapshots, restated data) must be filtered to one version (default: latest approved) before aggregation; summing across versions is refused. | Double counting |
| R16 | **Dimension history:** if a dimension attribute can change over time (an agent moving queue), attribution uses the value valid on the fact's date (as-of join) when history exists; if it does not, the certificate says "current attribution" and historical splits by that attribute are labelled. | Past data reassigned to today's structure |
| R17 | **Member-specific parameters:** measures computed against a per-member parameter (each queue's own service-level threshold) can be summed across members only if the pack marks them `combinable`; the answer then states the mixed definitions. Otherwise totals are refused and per-member results given. | One number hiding different definitions |
| R18 | **Partial periods:** comparing a measure covering part of a period with a value defined for the whole period (a month target) is labelled partial and never reported as met or missed; proration is only done if the pack declares a proration rule. | A plan that looks valid compares 14 days with 30 |
| R19 | **Weighting and distinct counts:** averages across members default to the ratio of sums (contact-weighted) and the certificate states it; a simple mean of member ratios is used only when asked and labelled. Distinct counts are recomputed from the base, never summed. Empty groups are shown as "no data", never 0. | Unweighted means and summed distinct counts look plausible but answer a different question |

## 3. When can two metrics be calculated together?

Metrics M1 and M2 are **compatible** at target grain G if, and only if:
1. each metric's home fact has a grain equal to or finer than G (R4);
2. every dimension in G is conformed for both facts through verified many-to-one paths (R2, R3, R8);
3. neither combines a sample fact with a complete fact (R7);
4. their time grains roll up to G's time grain (R11).

If compatible, the planner produces one sub-query per fact, aggregates each to G, and joins the results on G's keys (a full outer join, so missing members appear as empty, not dropped). If not compatible, it refuses with the failing condition.

## 4. Contact Center POC examples

Figures measured on the POC data (`cc_poc_reference.sqlite`).

| Case | Request | Correct plan | What a naive query does |
| --- | --- | --- | --- |
| A | Service level by queue by day | Home fact `fact_queue_interval` (grain queue × half hour); roll up to queue × day; SL = SUM(answered_within_threshold) / (SUM(offered) − SUM(abandoned_short)) | Averaging half-hour SL gives **76.1%** for Prestige on 26 Nov instead of the correct **64.4%** (violates R6) |
| B | Offered calls and absent agents for Prestige on 26 Nov | Two sub-queries: queue fact rolled up to queue × day; agent fact rolled up to home queue × day through `dim_agent` (many-to-one); join on queue × day | Joining `fact_queue_interval` to `fact_agent_daily` at row level reports **17,880** offered calls instead of **1,192**, and **336** absences instead of **7** (violates R2) |
| C | Actual vs forecast volume by half hour | `fact_queue_interval` and `fact_wfm_interval` both at queue/skill × half hour; skill links to queue through `dim_queue.wfm_skill_code` (one-to-one in the POC, verified); drill-across at that grain | If a skill mapped to two queues, a direct join would double the forecast (R3: refuse unless a bridge with allocation rule exists) |
| D | Email backlog for 19-26 Nov | `closing_backlog` is semi-additive: over time use `last` → **2,884** | Summing daily closing backlog gives **13,702** (violates R5) |
| E | Absences per half hour for Prestige | Refused: agent attendance is daily; requested grain is finer than the fact (R4) | Spreading daily absences over half hours invents data |
| F | Total contacts from the interaction sample vs offered | Refused as a total: `fact_interaction` is a sample (38 rows for Prestige on 26 Nov vs 1,192 offered). Wrap-code shares within the sample are allowed, labelled "sample" (R7) | Reports 38 contacts as if complete |
| G | Logged-in agents for a day | `logged_in_agents` is a level per half hour: over time use `avg` (8.53 agents on average) or report "agent-half-hours" (409.5) explicitly | Summing it and calling it "agents" overstates by 48× |

## 5. Acceptance tests (E16, zero failures)

| ID | Test | Pass when |
| --- | --- | --- |
| QP-01 | Ask for Prestige offered calls and absences on 26 Nov in one question | 1,192 offered and 7 absent; plan certificate shows two sub-queries joined on queue × day |
| QP-02 | Ask for Prestige service level on 26 Nov | 64.4%; never 76.1% |
| QP-03 | Ask for email backlog "over 19-26 Nov" | 2,884 at 26 Nov (with the daily trend if asked); never 13,702 |
| QP-04 | Ask for Prestige absences per half hour | Refused with a grain explanation |
| QP-05 | Ask for total contacts from the interaction table | Refused as a total; offers sample shares |
| QP-06 | Fixture: map one WFM skill to two queues (test copy of the profile) and ask forecast by queue | Refused (many-to-many without allocation rule) |
| QP-07 | Fixture: add a second valid join path between agents and queues | Planner picks the evidence-based default path, labels it, shows both values if they differ, and lists the choice in the exception list (R9) |
| QP-08 | Fixture: remove the verified skill-to-queue link | Forecast-vs-actual refused with the missing link named (R10) |
| QP-09 | Ask for logged-in agents on 26 Nov | 8.53 average, or 409.5 agent-half-hours labelled as such |
| QP-10 | Every answer in E7 and E8 | Has a plan certificate; all rules recorded |

| QP-11 | Fixture: filter "Q01 only" applied to offered but not to logged-in agents in a per-agent metric | Planner applies the same filter to both sides (R13) |
| QP-12 | Fixture: delete 4 half hours of Q02 on 10 Nov in a test copy | Daily total labelled with coverage 44 of 48, or refused for totals (R14) |
| QP-13 | Fixture: add a second forecast snapshot for 16 Nov | Forecast summed from one snapshot only (R15) |
| QP-14 | Fixture: move one agent to another queue from 20 Nov with effective dates | Absences before 20 Nov stay with the old queue (R16) |
| QP-15 | Ask for service level of "all voice queues" on 26 Nov | Answer states mixed thresholds (15 s and 20 s) or gives per-queue results (R17) |
| QP-16 | Retail R5: "Did Marina Mall meet its November target?" | Labelled partial (14 of 30 days); never "missed" (R18) |
| QP-17 | Ask "average service level across voice queues" | Ratio of sums stated (81.0% on 26 Nov); the mean of queue values (81.4%) only if asked and labelled (R19) |
| QP-18 | Ask for a distinct count across days (fixture: distinct customers in the sample) | Recomputed from rows, never summed (R19) |

All QP tests also run on `CC_POC_VARIANT` with the same expected figures (QP-16 runs on `RETAIL_MIN`).

## 6. Pack and profile declarations needed

- Pack `standard_fields` gain `additivity` (`additive`, `semi_additive:last`, `semi_additive:avg`, `non_additive`). See `DOMAIN_PACK_CONTRACT.md`.
- Profile `facts` declare grain and completeness; `relationships` declare cardinality and trust. See `COMPANY_PROFILE_SPEC.md`.

## 7. What the planner still cannot guarantee

- That the business question was understood correctly: the plan certificate makes the interpretation visible so users and admins can catch it.
- Correct cardinality when the source has duplicate keys in a key that the build (or an admin) treated as unique: the profiler measures uniqueness at discovery and on every refresh, and a violation demotes the relationship (lifecycle manager).
- Correct time-zone alignment when sources store local and UTC times without saying so: the profiler compares daily patterns between facts and flags a suspected offset; affected answers are labelled and the question goes to the optional exception list.
