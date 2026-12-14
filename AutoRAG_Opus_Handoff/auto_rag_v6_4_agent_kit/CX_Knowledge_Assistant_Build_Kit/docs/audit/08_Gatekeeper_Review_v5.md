# 08 - Gatekeeper Review: v5 design and v5 spike

Reviewer: Senior AI Systems Architect & RAG Auditor (gatekeeper mode, independent). Date: 11 Dec 2026.
Subject: the v5 design change (automatic RAG builder, plug and play, any industry, 100% local) and the v5 spike, which is proposed as the next step.
Audited against the owner's goal as a **fixed requirement**: automatic build with no required human step, plug and play, any industry, 100% local. This review does not argue for the reframing the owner rejected.

**For the owner, in plain English (5 lines):**
1. Your goal is buildable as a test, and v5 is a reasonable design for it. It fixed most of what I asked for last time. It may go ahead once the paperwork fixes listed below are done.
2. The rules for "pass" are now too loose in one key place. A wrong number counts as acceptable if it carries an "assumption" label, and the "accepted automatically" bar still allows 1 wrong item in 20 to show numbers with no label. Both must be tightened.
3. The design has no rule for numbers that must never be added up, such as "agents logged in" or "forecast handle time". The probe did not detect them. Adding them up gives answers about 48 times too big, so a safe default must be written down first.
4. The evidence is oversold. The probe is real and I reproduced it exactly, but "6/6 joins" and "every maths rule" are not true as stated. It also missed the calendar joins and an email-to-queue link. And the test answers are visible to the AI that will build the system, so the test would not be fair.
5. Verdict: **APPROVE WITH CONDITIONS.** About 2-3 days of document fixes (conditions V1-V10), then spike coding may start. The 5-6 week plan is not realistic for the scope written. Either split the spike or plan about 9-11 weeks.

---

## 1. Verdict

**APPROVE WITH CONDITIONS** for "v5 design + v5 spike as the next step".

- The **v5 design is approved as the hypothesis under test**, not as a proven architecture. The automatic build, data-verified trust, labelled assumptions and an optional exception list are a technically legitimate way to pursue a no-human-step build. Nothing found requires rejecting the owner's goal.
- **Spike coding must not start** until conditions V1-V10 (§6) are met. They are document and test-harness changes. Three are P0: as written, the spike could "pass" while proving nothing about the goal, or while producing wrong numbers.
- The PRD success criteria "any industry, no pack, no interview" (`docs/PRD.md:15`, `:484`) stay **claims to be proven** at G-Spike. They must not be presented as facts until A1-A3 pass on held-out databases.

Status of my earlier conditions (07 C1-C6):

| # | Earlier condition | v5 status | Evidence |
| --- | --- | --- | --- |
| C1 | Rulebook reconciled with the spike; HANDOFF fixed; ADR-002 | **Mostly met.** Residue: ticket/backlog routing in CLAUDE.md line 33 and 3 skills; evaluation skill stale (F-17) | CLAUDE.md:29, :38; HANDOFF:9; ADR-002 |
| C2 | Corrected pass marks (06 §2) | **Partly met, partly regressed.** Models named, keys hashed, "most others pass" removed. But M1 now exempts labelled answers, M10 dropped from 85% to 80% and covers CC sets only, A-marks have no hard/soft status, and the decision table has gaps (F-01, F-09) | SPIKE:75, :81-85, :87-95, :129-138 vs 06 §2 |
| C3 | Structural CC variant; renamed public DBs; keys frozen before runs | **Partly met.** CC_STRUCT is added and keys are hashed. But the keys are not isolated from the builder, the CC sets are not unseen, and calibration is measured on the same set it is scored on (F-02) | SPIKE:47, :55-71, :121; ARCH:113 |
| C4 | SQL Server off the Mac | **Met** | SPIKE:113; README:59 |
| C5 | Deferred list accepted; spec freeze | **Not met.** No owner sign-off line in CHANGELOG. Scope grew instead: the full document lifecycle and generic "why" were moved into the spike (F-08) | CHANGELOG:3-20; SPIKE:36-37 |
| C6 | Git before code | **Not met yet** (planned for week 0). `git log` → "fatal: not a git repository". This must happen **before** the answer keys are hashed | command output §7 |

---

## 2. Feasibility probe: re-run and claim check

**Re-run (PROVEN):** `python3 -I poc/feasibility/auto_discovery_probe.py poc/database/cc_poc_variant_reference.sqlite poc/retail_minimal/retail_minimal.sqlite`: 2.3 s wall clock. The output is **byte-identical** to `probe_output.txt` except for the elapsed line (`diff` empty). The probe uses no names, no LLM and no pack (code read: names are only printed; `c < d` at line 87 is only de-duplication). The recorded evidence is genuine.

**Claims checked against the output, `poc_data_map.yaml`, `variant_name_map.yaml`, `retail_minimal/data_map.yaml` and my own SQL:**

| Claim (where) | Reality | Tag | Verdict |
| --- | --- | --- | --- |
| "6/6 expected joins" (feasibility README:14; ARCH:13, :226; PRD:124; CHANGELOG:13) | The data map does not list 6 joins. It lists 3 explicit links, one of which (IVR→Q02/Q03) cannot be learned from data. "6" is the designer's own count. The probe **missed** `EML_BKLG_D.SKL_ID → tbl_Skill_Master.SKL_ID`: the email table is "day x queue" (map line 82), its SKL_ID has 1 distinct value (`Q07`), and probe line 145 requires ≥ 2. The probe also **cannot find calendar joins by construction**: line 145 drops any date-valued column. All 6 fact date columns are fully contained in `ref_cal.CAL_DT` (26/26 for ACD, WFM, IVR, EML, AGT, CONTACT; my SQL). Entity-join recall is 6/7. Recall on the joins that calendar questions ("weekend", "holiday") need is 6/13 | PROVEN | **Overclaim** |
| "2/2 retail (+1 spurious)" (README:14) | The probe printed **4** retail links, 2 of them not in the key (`store → store_target_monthly`, `sales_daily → store_target_monthly`). That is +2 spurious, precision 2/4 = 50% | PROVEN | **Overclaim** |
| "every maths rule" (ARCH:13; PRD:124) / "all sum and flow identities" (CHANGELOG:13) | The three identities found are real. "Every maths rule" is false: the probe has **no rule** for levels, averages and maxima without a flow pair. `STAFFED_AVG`, `REQ_FTE`, `SCH_FTE`, `FC_AHT`, `OLDEST_HRS` and `CSAT` were all listed as plain "measures", so they would be summed. Measured: Prestige 26 Nov `SUM(REQ_FTE)`=420 vs avg 8.75; `SUM(STAFFED_AVG)`=409.5 vs 8.53 (planner trap G); `SUM(FC_AHT)`=17,280 vs volume-weighted 360.0. Flags and dimension attributes (`ACTV_FLG`, `WKND_FLG`, `HOL_FLG`, `SVC_TGT`, `SVC_OBJ_SEC`, `MAX_CONC`) were also classed as measures. Ratio detection found **0 ratios**, so the "ratios" capability is untested | PROVEN | **Overclaim** |
| "levels that must never be summed" found (ARCH:13, :229) | Only the backlog (the pair with a flow identity) was found. The trap with the largest error (logged-in agents, 48×) was not | PROVEN | **Overclaim** |
| "11/14 grains; 3 ambiguous because tiny/single-queue" (README:13) | The count is right if `sys_users` counts as correct. But the `INC_LOG` miss (grain `START_DTTM` instead of `INC_ID`) comes from the **time-first candidate order** (probe lines 165-167), not only from the table being small. Any large event table with unique timestamps would get the same wrong grain | PROVEN (code) | Partly misattributed |
| "Names give the probe nothing" (README:7) | True. But the variant has the **same values** as CC_POC, and the identities hold exactly (tolerance 1e-6) because the generator wrote them. One synthetic dataset, clean by construction, is feasibility evidence, not "any industry" evidence | PROVEN / ASSUMED | Caveat missing |
| "took 2.3 s" | Reproduced. The probe loads whole tables into Python (`SELECT *`, line 26), unlike ADR-002's "pushed to the source with sample limits". The time says nothing about scale (F-14) | PROVEN | OK, caveat missing |

**Bottom line:** the probe shows that **keys, entity joins with shared values, exact sum/flow identities and flow-paired stock levels** can be found from values. It does **not** show that additivity, calendar links, single-valued links, sample tables or business definitions can be found. These limits matter for "any industry" (F-03, F-06).

---

## 3. Consistency checks

| Check | Result | Tag |
| --- | --- | --- |
| Config keys referenced in docs exist in the schema (backticked and bare `group.key` patterns, all top-level docs, `docs/*.md`, skills, agents) | All resolve. The only miss is `benchmark.pass_score_pct` in `docs/REVIEW-v3.md:22` (history file; ignore) | PROVEN |
| `default.yaml` equals schema defaults | 147/147 keys, 0 missing, 0 extra, 0 value mismatches | PROVEN |
| Profile has only valid keys | 10/10 keys valid; enum values valid | PROVEN |
| Every key has type, default, help and screen | 147/147 | PROVEN |
| CHANGELOG counts (auto_build 14, answer 4, retrieval 9, documents 5, 147 total, 5 locked) | All correct | PROVEN |
| README counts (147 settings, 21 skills, 36 golden questions, 20 categories, 18 threats) | All correct | PROVEN |
| Database count | SPIKE:11 says "six or more"; CHANGELOG:12 says "7+"; SPIKE §3 lists 7 | PROVEN (P3) |
| Instructions still routing to Phase 0, the interview or the v3.2 backlog | No Phase 0 or interview routing. **Residue:** CLAUDE.md:33 ("name the PRD section and backlog ticket"), :36 ("ticket notes"); `prd-guardian` :8-9, `work-protocol` :8, `audit-checklist` :8 are ticket-based, and tickets live in the on-hold backlog. `evaluation` skill :10-11 still says E1-E15 and an old zero-failure list (config has E6-E16; E17-E20 missing). `knowledge-lifecycle` skill :11 and PRD:303 say "never change a verified definition without approval" (meaning unclear under v5) | PROVEN |
| PRD internal consistency | Stale v3.2 text contradicts v5: PRD:184 ("Confirm with Yes, No or Fix"), :185 ("Pick a KPI from a contact-center list"), :78 ("each KPI is defined once in the interview"), :84 ("re-interview prompt"), :101 (interview is a POC must-have) | PROVEN |
| EVALUATION vs v5 | E2 (line 10) "0 wrong mappings reach verified without approval" conflicts with auto-verified (data). E3 (line 11) uses "expected links in poc_data_map.yaml", which lists only 3 links (see §2). CLAUDE.md:49 calls the two YAMLs "answer key for spike mark A1", but they contain **no additivity, identities or metrics**, which A1 scores | PROVEN |
| Config vs spike | Spike runs at temperature 0 (SPIKE:75); `model.temperature` default 0.1 (schema:96); there is no spike profile recording the override | PROVEN (P3) |

---

## 4. Findings

Priorities: **P0** = fix before spike coding; **P1** = fix before the spike's scored runs (most should be written down now); **P2** = fix before MVP or before the feature reaches a user; **P3** = minor or monitor.

### P0

**F-01 (P0, PROVEN from text) - The hard marks let wrong numbers through under a label, and calibration accepts unlabelled wrong items.**
- M1 counts only wrong numbers "that carry **no** assumption label" (SPIKE:81). M1b allows up to 5% labelled wrong numbers as a **hard pass** (SPIKE:82). 06 §2 had M1 = 0 for every wrong number.
- `trust.allow_inferred_in_answers` defaults to true (schema:150; ARCH:189). The generated-SQL fallback is "labelled" (ARCH:139).
- So a builder that **auto-accepts little and labels everything** passes M1 trivially, and A2 precision reaches about 1.0 on the few trivial items it accepts. Nothing in the marks bounds the share of labelled answers or checks that a label names the assumption that actually caused the error ("each traced to a listed assumption" applies only to M1b).
- Separately, A2 ≥ 0.95 (SPIKE:92; ARCH:113) means up to 1 in 20 "verified (data)" items is wrong. By design those items produce **unlabelled** numbers (ARCH:187). The design itself therefore accepts unlabelled wrong numbers, while M1 claims 0.
- A label is also fragile: the LLM writes the explanation (ARCH:142), so it can drop the label, and Excel export, charts and follow-ups can lose it.

*Exact correction:*
1. `docs/SPIKE_v5_AUTO_BUILD.md` §5:
   - **M1** = wrong numeric answers (labelled or not) ÷ answered numeric questions, over answers from verified items **and** fallback answers. Pass: 0. Hard.
   - **M1b** = labelled wrong answers. Hard pass only if each label names the specific item and shows the alternative value (see 3), and the count is ≤ 5%.
   - Add **M11 label rate** = numeric answers that carry an assumption label ÷ numeric answers, reported per database. Soft pass ≤ 25% on CC sets with documents, and reported without documents.
   - Add **M12 label fidelity** = labelled answers whose label names the item that differs from the key ÷ labelled wrong answers. Pass: 100%.
2. `docs/AUTO_RAG_ARCHITECTURE_v5.md` §3.6/§7: split "verified (data)" into **verified (proof)** and **accepted (calibrated)**.
   - **Verified (proof)** has deterministic, falsifiable evidence on the full table: key uniqueness; inclusion plus a fan-out test; an identity holding at ≥ `auto_build.rule_match_share`; a stock pair; agreement between two **independent sources** (different tables, not two queries over the same inferred definition). Only these produce unlabelled numbers.
   - **Accepted (calibrated)** covers every probability-based acceptance (LLM naming, semantic and correlation signals). Its numbers always carry a label.
3. Add an **assumption-sensitivity rule** to ARCH §4 step 6. When an inferred item has a known alternative (for example SL formula variants or a threshold), compute both. If they differ by more than a tolerance (new config key `answer.assumption_sensitivity_tolerance`), the headline shows the chosen value **and** the alternative, or the system asks (`answer.ask_when_ambiguous`).
4. Labels are rendered by deterministic code, not by the LLM. Add a locked key `answer.assumption_label_check` (every number from a non-proof item must have its label) next to the number-leak check. Labels must travel to Excel export, charts, cache entries and follow-ups (ARCH §4 step 7, PRD "Chat and answer format").
5. Fallback answers count in M1, not M1b. "Computed by a generated query" is not an assumption label.

**F-02 (P0, PROVEN from text) - The answer keys are not hidden from the builder, the CC sets are not unseen, and calibration is scored in-sample. As written, A1, A2 and A3 would not be evidence.**
- HANDOFF:8-9 tells the builder agent to read `docs/audit/`, `poc/feasibility/`, `docs/SEMANTIC_QUERY_PLANNER.md` and `poc/golden/golden_questions.md`. These contain the CC answer key in substance:
  - SEMANTIC_QUERY_PLANNER:62-68 states which CC measures are semi-additive, which are levels and which are samples;
  - feasibility README:13-24 gives the grains, joins and the IVR→Q02/Q03 link;
  - ARCH §10 repeats them;
  - `semantic-query-planner` skill :17.
- Only `poc_data_map.yaml` and "spike answer keys" are forbidden. SPIKE:121 has the builder team load and obfuscate the public samples in week 0, so the builder sees them. No storage location for the keys is specified, so they sit in the repository the builder agent can read. A hash proves only that a key did not change, not that nobody read it.
- ARCH:113 calibrates the auto-accept threshold "on the test databases with known answer keys (§9)". These are the same databases on which A2 is then scored: in-sample calibration.
- 4 of the 7 databases come from one CC generator, and VARIANT has identical values. AdventureWorks, Chinook and Northwind are known to both the builder agent (Claude) and the local models from training. Renaming identifiers does not hide values such as product or artist names (ASSUMED, high likelihood).

*Exact correction:*
1. `docs/SPIKE_v5_AUTO_BUILD.md` §3-§4: label CC_POC, VARIANT, DIRTY and RETAIL as **development sets**. Their A1/A2 results are reported as "dev" and are not go/no-go evidence.
2. Go/no-go A1, A2 and A3 are computed **only on held-out databases** that the builder agent never sees or loads. Use at least 3:
   - CC_STRUCT;
   - one public sample with names **and** distinctive text values obfuscated;
   - one **non-public** non-CC database generated from a written brief by the separate key agent (for example logistics or clinic appointments, with dirt).
3. The keys, the held-out databases and the scoring harness are prepared by the separate agent in a **folder outside the build workspace**, given to the builder only as a connection string at scoring time. Record their hashes in `docs/worklog.md` **in git** (C6 first).
4. Calibration (ARCH:113) is fitted on dev sets only and **evaluated** on held-out sets. A2 is the held-out precision.
5. HANDOFF:8-9 and CLAUDE.md:49: add `docs/SEMANTIC_QUERY_PLANNER.md` §4 examples, `poc/feasibility/README.md` and ARCH §10 to a "CC dev knowledge: do not encode as rules or priors" note. Forbid CC-specific constants in `engine/autobuild/` (reuse the D-08 purity check).

**F-03 (P0, PROVEN from text and data) - The design has no rule for non-additive measures without a flow pair, and no defined "standard assumption". The planner traps would become wrong numbers.**
- ARCH §3.4 (lines 89-91) detects additivity only through sum identities, stored ratios `A ≈ B/C`, and stock pairs `close(t)=open(t+1)`.
- Levels and averages measured per interval have no rule: staffing levels, forecast AHT, oldest-item age (a maximum), scores, targets, thresholds.
- On CC data the probe classified all of them as ordinary measures (§2). Summing them gives 420 vs 8.75, 409.5 vs 8.53 and 17,280 vs 360.
- ARCH §7 (line 189) lets an "inferred" item produce numbers whenever "a standard assumption is available", but the design never says what the default aggregation is. In practice an implementer will pick SUM.
- The same gap covers **sample or partial tables**. `CONTACT_DETAIL` has 38 rows vs 1,192 offered (planner case F), and v5 has no rule to detect it.

*Exact correction:*
1. `docs/AUTO_RAG_ARCHITECTURE_v5.md` §3.4: add rows.
   - **Additivity default is fail-safe.** A measure is additive over time only with positive evidence: it is a part or total in a verified identity; it is a count-like integer that reconciles with a detail table; or a document, pack or admin says so.
   - Otherwise it is **non-additive over time**: aggregate only at its native grain, or use AVG or LAST with the label "level/average assumed"; never SUM.
   - Add value-based heuristics as signals only: fractional values in a count-like column (`STAFFED_AVG` 7.7); values bounded by a column in a related dimension (targets, thresholds); identical values across the rows of an entity-day.
   - **Sample/coverage check:** compare row counts and sums against the related fact at a shared grain; a table covering much less than its counterpart is flagged "sample" (planner R7).
2. CLAUDE.md rule 6 (line 20): add "the default for unknown additivity is non-additive".
3. `docs/SPIKE_v5_AUTO_BUILD.md`: add these measures explicitly to the hidden key, and add QP-09-style questions on the held-out databases.

### P1

**F-04 (P1, PROVEN) - Overclaims in the governing documents.** The claims in §2 are repeated in files the owner and the builder treat as authoritative.

*Correction:*
- `poc/feasibility/README.md:14`: "6/7 entity joins (missed the single-valued email→queue link); calendar joins not tested (date columns excluded by design, line 145); retail 2/2 found with 2 spurious (precision 50%)".
- Add a row "Additivity of level/average measures: not detected (STAFFED_AVG, REQ_FTE, SCH_FTE, FC_AHT, OLDEST_HRS, CSAT)" and a caveat "one synthetic dataset; identities exact by construction".
- `docs/AUTO_RAG_ARCHITECTURE_v5.md:13`, `:226-229`, `docs/PRD.md:124` and `CHANGELOG.md:13`: replace "6/6 joins and every maths rule" with "found keys, entity joins and the exact sum/flow identities on one synthetic CC dataset. It did not detect non-additive level measures or calendar links."

**F-05 (P1, PROVEN from text) - The self-test round trip is circular and is the only publish gate in production.**
- ARCH:116: a pair becomes a test case **only if** the parse matches. Pass rate at creation is therefore 100% by construction (selection bias).
- The expected answer is the output of the same inferred query. A wrong definition (SUM of a level) passes perfectly.
- The same model writes and parses, so its errors are correlated, and the questions use the builder's own metric names, so they are easier than real paraphrases.
- ARCH:123 publishes "only if the self-tests and the golden tests do not regress". At a new customer there are no golden tests, so the gate is self-tests only.
- "Two-path agreement" (ARCH:111) is circular in the same way when both paths read the same inferred definition.

*Correction:*
1. ARCH §3.7: rename it a **consistency and regression check**. Report the round-trip agreement rate **including failures**. Generate questions with a different prompt and seed, and where available a different model. Never show it as accuracy in the build report (ARCH:117, :201; PRD step 4).
2. ARCH §3.8: the publish gate in production = (a) no regression on self-tests, (b) zero failures on proof-level checks (identities, keys, fan-out), and (c) no regression on admin benchmark questions if any exist. Say plainly that correctness at a new customer is **not** proven by the gate.
3. ARCH §3.6: two-path agreement counts only if the two paths use **different source tables or columns**.

**F-06 (P1, PROVEN by data) - Business definitions are policy, not data, so "any industry, zero human" depends on documents or packs.**
- The PRD's headline question (success criterion 1, G01/G02, UAT-06) has four defensible formulas on the same data. Prestige SL on 26 Nov:
  - 61.2% (within threshold ÷ offered);
  - **64.4%** (golden: ÷ (offered − short abandons));
  - 68.0% (including abandons within threshold);
  - 73.1% (÷ answered).
- Abandon rate is 16.2% vs 11.9%.
- No identity or value pattern picks one. With no pack and no documents, the answer is an assumption: under F-01 it is labelled, and against the golden key it is likely wrong.
- "Any industry" holds for structure; for business KPIs it holds only where documents, view definitions or report SQL exist.

*Correction:*
- `docs/SPIKE_v5_AUTO_BUILD.md` §5: report M10 and A3 **twice**, with and without the document corpus and view or report SQL. Add a decision-table row: "M10 passes only with documents → the product requires a definitions source (documents, view or report SQL, or a pack) per company; record that in the PRD".
- ARCH §3.1: rank view and stored-procedure definitions and report SQL as the **first** source of metric formulas (they are DBA-authored and cheaper than documents).

**F-07 (P1, PROVEN from text) - Sensitive data is ingested by default.**
- `auto_build.all_tables_by_default: true` (schema:59; ARCH:199; PRD step 2). The profiler stores top values (ARCH:72), the value index stores distinct category values (ARCH:122), and the self-test writes questions over every table.
- On the variant database this includes `sys_users` with `PWD_HASH` (4/4 64-hex) and `PWD_SALT` (4/4 16-hex), `CUST_REF` (1,678 distinct), `AGENT_NOTES` and `EMP_NM`.
- The only exclusion rule is `exclude_from_knowledge` in the **hidden** key (`poc_data_map.yaml:136`). Nothing tells the builder to exclude the configured `auth.users_table`.
- Value-index entries are not stated to carry role scope: a voice lead could retrieve email agent names. There is no column-level sensitivity concept, although an HR database in "any industry" brings salary columns.

*Correction:*
- ARCH §3.2: add **sensitivity profiling** from values: high-entropy fixed-length hex or base64 → secret; personal-identifier patterns → personal data; long free text → text. Secret columns are never profiled for top values, indexed or queryable. Personal and free-text columns are excluded from knowledge cards and the value index, and masked under `privacy.*`.
- New config keys: `auto_build.exclude_sensitive_columns` (locked true), `auto_build.value_index_max_distinct` and `auto_build.excluded_tables` (default includes the configured `auth.users_table`).
- ARCH §4 step 2: value-index and knowledge-card entries carry the role scope of their dimension member.
- THREAT_MODEL: add **S19 sensitive-data ingestion**, with a test that no hash or salt is retrievable or queryable by any user.

**F-08 (P1, ASSUMED estimate, PROVEN scope) - 5-6 weeks is not realistic for the written scope.**
- SPIKE:121 puts all of the following in "week 0 (1-2 days)":
  - git;
  - a separate agent writing keys for 7 databases (expected semantic model, 15+ questions with reference SQL, and expected typed queries, for a typed-query schema that does not exist until week 3);
  - CC_POC_DIRTY, CC_STRUCT, and a bilingual corpus of 20-40 documents with 3 planted conflicts;
  - a 30-question document set;
  - licence checks and obfuscation of 2 public databases.
- Weeks 1-4 then build the whole Auto-Builder, hybrid retrieval with embeddings and a reranker, the planner, the full document pipeline with a faithfulness judge, generic "why" and the fallback.
- The Plan B spike I estimated at 4-6 weeks had perhaps 40% of this scope.

*Correction:*
- `docs/SPIKE_v5_AUTO_BUILD.md` §7: either plan **9-11 weeks** (week 0 = 1-1.5 weeks), or split the work.
  - **Spike A** (6 weeks): Auto-Builder, numbers path, minimal document **rule extraction** only (parse + retrieve + extract definitions), dev and held-out marks.
  - **Spike B** (3-4 weeks, after G-Spike-A): full 16-stage document lifecycle, D1-D3, generic "why", fallback evaluation.
- Freeze the typed-query JSON schema in week 0, before the keys (F-12).
- Add the owner's C5 sign-off line in CHANGELOG.

**F-09 (P1, PROVEN from text) - Some pass marks are still unmeasurable or gameable.**
1. A1 F1 (SPIKE:91) has **no matching protocol**. It does not say how an inferred identity (found in 4 equivalent forms, probe output) is matched to the key, whether synthesized candidate rates count against precision, or how item types are weighted. A wrong additivity counts the same as a missing synonym.
2. A1-A5, M5, M6 and M8 have no hard/soft status. The decision table (SPIKE:129-138) has no row for "A1-A3 fail on CC", "M5 or M6 fail", "A5 fail", "M10 passes only with documents" or "M1b > 5%".
3. M10 (SPIKE:85) covers CC sets only and fell to 80% from the approved 85%. RETAIL has no answer-rate floor.
4. M7 must-refuse sets exist only for CC (SPIKE:69).

*Correction:*
- Add a scoring appendix:
  - canonical forms for identities (normalised linear equations) and joins (unordered column-set pairs);
  - F1 computed per item type and reported separately;
  - **additivity scored as a hard sub-mark**: every summed-but-non-additive item is a failure;
  - candidate metrics not in the key are counted only if the key author marks them as "acceptable extras".
- Restore M10 ≥ 85% on CC sets or record the owner's decision to lower it. Give every mark a hard/soft status and a decision-table row. Add 3 must-refuse questions per held-out database.

**F-10 (P1, PROVEN from text) - The generated-SQL fallback is unsafe as specified.**
- "Auto-built semantic views" (ARCH:139; CLAUDE.md:18; THREAT S1) cannot be created in the source without writing to it, which is forbidden. Where they live is unspecified.
- Role row filters are "injected by the planner" (ARCH:141), but the fallback bypasses the planner. Its SQL is not checked against additivity or fan-out (R1-R19).
- The design's own citation (ARCH:144) says raw SQL fails with confident wrong numbers. The other cited paper (arXiv 2606.29733) reports 52% on BIRD for a 14B local model.

*Correction:*
- Keep `answer.generated_sql_fallback: false` (owner decision 4 → "off").
- In the spike, evaluate it as a separate arm whose wrong numbers count in M1.
- If it is ever enabled:
  - semantic views are **virtual**, expanded by SQLGlot as CTEs that already contain the role filters;
  - the AST check also rejects SUM or AVG over non-additive columns and joins not in the verified model;
  - its answers get no plan certificate and are shown as "unverified calculation".

**F-11 (P1, PROVEN from text) - Document rule extraction is a knowledge-poisoning channel that contradicts rule 10.**
- ARCH:175 and the `rag-pipeline` skill :15 let policy text "settle" data items such as thresholds, targets and exclusions. That changes the numbers for every user.
- CLAUDE.md:24 (rule 10) says retrieved text "never changes the plan".
- Anyone who can write to the shared watch folder (one path, schema:34) can change KPI definitions. The spike has no injection or poisoning fixture (D-marks only).

*Correction:*
- ARCH §6: document-derived rules can settle an item only when they come from an admin-designated **authoritative definitions folder** (new key `documents.authoritative_folder`, write-restricted). Otherwise they only corroborate, or raise "conflicting".
- Every settled item records the file, version and date, and the label cites it. A changed authoritative document creates a new knowledge version with an alert.
- Amend rule 10 to state this exception explicitly.
- Add THREAT **S20 knowledge poisoning via documents or view definitions**, and add 2 poisoning documents to the spike corpus.

**F-12 (P1, ASSUMED → statistical) - Calibration has too little independent data to support 0.95.**
- To show precision ≥ 0.95 at 95% confidence with zero errors needs ≥ 60 accepted items **per item type** (rule of three). Each error needs many more.
- With 3-4 effectively independent databases, joins and additivity items will be far below that.
- Calibration fitted on CC-like data does not transfer across domains (ASSUMED, widely observed).

*Correction:*
- SPIKE §5 A2: report precision **per item type** with a Wilson 95% lower bound. Pass only if the lower bound is ≥ 0.90 and the point estimate is ≥ 0.95. Where there are too few items, the item type stays "accepted (calibrated)", i.e. labelled (F-01).

### P2

- **F-13 (PROVEN, text): "Each stage is a pure step" (ARCH:64) is false while stages call an LLM.** Nightly rebuilds can flip items, so numbers change with no data change. *Fix:* cache LLM decisions by input hash, and add mark A6 "two builds of the same DB give an identical knowledge-version hash".
- **F-14 (ASSUMED): discovery does not scale as specified.** Identity search grows combinatorially: about 2.7×10^7 candidates for a 60-measure table with 4 terms. Inclusion-dependency search covers all column pairs, and uniqueness or inclusion on samples gives false positives. *Fix:* specify pruning (sign/bound filters, numpy screening, sketch-based inclusion such as MinHash), always confirm on the full table at the source, and add a wide database (≥ 50 tables, ≥ 100-column facts) to measure A5.
- **F-15 (PROVEN): 16-stage document lifecycle.** All 16 stages are now named; my earlier 6 "missing" stages have designs. Policy gaps remain:
  - which of two versions of a document is authoritative;
  - re-embedding when the embedding model changes, and index versioning;
  - retrieval logging and observability;
  - routing of tables found inside documents;
  - how numbers quoted from documents interact with the number-leak check;
  - a folder→scope mapping and a **default-deny** scope for untagged documents. `documents.role_scope_from_folder` exists (schema:42), but the watch folder is a single path (schema:34), so K-14 is only half-fixed.
  
  *Fix:* add these to ARCH §6, and add config keys `documents.folder_scopes` and `documents.default_scope: admin_only`.
- **F-16 (PROVEN): D2 faithfulness would be scored by the same local judge the system uses (ARCH:171).** That is circular. *Fix:* score D2 against human or key-agent labels on the 30-question set; report the judge's agreement with those labels separately.
- **F-17 (PROVEN): rulebook residue.**
  - CLAUDE.md:33, :36: replace "backlog ticket/ticket notes" with "spike task (SPIKE §7 week and part)".
  - Skills `prd-guardian` :8-9, `work-protocol` :8 and `audit-checklist` :8: same change.
  - `evaluation` skill :10-11: E1-E20, zero-failure list from `evaluation.zero_failure_categories`.
  - `knowledge-lifecycle` skill :11 and PRD:303: "never overwrite a verified (admin) item automatically; re-verify verified (proof) items by data".
- **F-18 (PROVEN): stale PRD and EVALUATION text.**
  - PRD:184-185: rewrite as "review the build report, optionally answer exceptions".
  - PRD:78, :84, :101: replace the interview with the Auto-Builder and exception list.
  - EVALUATION:10 (E2): drop "without approval" and use the trust levels.
  - EVALUATION:11 (E3) and CLAUDE.md:49: point to the spike keys written by the separate agent, because the YAMLs lack additivity, identities and metrics.
- **F-19 (PROVEN): M5 depends on "expected typed queries" written in week 0 for a schema built in week 3.** *Fix:* freeze the typed-query JSON schema in week 0, or score M5 by result equivalence.
- **F-20 (PROVEN): access is not fail-closed.**
  - `roles.scope_column` and `roles.scope_dimension` default to null, and role `user` has `data_scope: FROM_USERS_TABLE` (schema:130-132). What a non-admin sees before the admin sets scope is undefined.
  - *Fix:* default-deny for non-admin users until scope is set.
  - State in PRD that security setup (users table, scope) is the one **required** admin step. It is not a knowledge step, so it does not conflict with rule 3 once that rule says so.

### P3

- **F-21:** SPIKE:11 "six or more" vs CHANGELOG:12 "7+" databases. Align to 7.
- **F-22:** Spike temperature 0 (SPIKE:75) vs `model.temperature` 0.1. Add `config/profiles/spike.yaml` with a TEST MODE note.
- **F-23:** Research basis. arXiv 2604.25149 exists, but it benchmarks **three frontier models**, so transfer to 7-32B local models is ASSUMED. arXiv 2606.29733 exists and supports keeping the fallback off. Label "Vanna 3%→80%" (ARCH:236) as a vendor claim.
- **F-24:** The "clarifying question" to chat users (ARCH:190; PRD:231) must never change shared knowledge. Only admin answers raise trust. Say so in ARCH §7.
- **F-25:** `git init` and the baseline commit must happen before the keys are hashed (C6).
- **F-26:** The architecture still offers "on by default with a label" for the fallback (ARCH:259). Pre-fill the recommendation "off" (F-10).

---

## 5. Answers to the technical challenge questions

| Question | Answer | Tag |
| --- | --- | --- |
| Is calibrated confidence + labelled assumptions a sound replacement for mandatory approval? | **Only if** numbers without a label come from proof-level evidence, labels are deterministic, specific and survive export, alternatives are shown when they change the number, and the label rate is bounded. As written, no: F-01, F-03, F-12 | PROVEN (text) |
| Are the spike marks measurable and not gameable now (vs 06 §2)? | Better than Plan B (named models, hashed keys, answer-rate floor, no "most others pass"), but M1 regressed (label carve-out), M10 was lowered and narrowed, A1 has no matching protocol, and several marks have no status: F-01, F-09 | PROVEN |
| Is the self-test round trip circular? | Yes. It is filtered to agreement, uses the same model, and reuses the same inferred definition. It is valid as a regression check only: F-05 | PROVEN (text) |
| Is "any industry" credible given the probe's limits? | For **structure** (keys, shared-value joins, exact identities, flow-paired stocks): plausible, and the spike can test it. For **additivity of levels, single-valued or calendar links, sample tables and business KPI definitions**: not from data alone. These need the F-03 fail-safe defaults plus documents, view SQL or packs (F-06). Must be proven on held-out non-CC data (F-02) | PROVEN (probe + SQL) / ASSUMED (generalisation) |
| Is the 16-stage document lifecycle complete? | Complete as a list. Policy gaps remain in authority/versioning, scope default, re-embedding and observability: F-15 | PROVEN |
| Is 5-6 weeks realistic? | No. About 9-11 weeks for the full scope, or a 6-week Spike A: F-08 | ASSUMED |
| Security of labelled-assumption answers | Labels can be dropped by the LLM or lost in export, cache and follow-ups. Fix with deterministic labels and a locked check (F-01) | PROVEN (text) |
| Security of the generated-SQL fallback | Semantic-view location conflicts with read-only; role filters and planner checks are bypassed: F-10 | PROVEN (text) |
| Hidden-key leakage to the builder | Real: required reading contains the CC key in substance; the builder loads the "unseen" samples; keys share the workspace: F-02 | PROVEN |

---

## 6. Conditions before spike coding (all must be met)

| # | Condition | Fixes | Evidence that it is met |
| --- | --- | --- | --- |
| V1 | Rewrite SPIKE §5: M1 counts every wrong number including fallback; M1b with label fidelity; new M11 label rate and M12 label fidelity; restore M10 ≥ 85% (or a recorded owner decision); hard/soft status for every mark; full decision table | F-01, F-09 | Owner-approved §5 and §8 |
| V2 | ARCH §3.6/§7: split verified (proof) vs accepted (calibrated); deterministic labels; assumption-sensitivity rule; labels survive export, cache and follow-ups; new keys in schema and default | F-01 | Diff; config check still 0 mismatches |
| V3 | ARCH §3.4: fail-safe additivity default, level/average heuristics as signals, sample/coverage detection; CLAUDE.md rule 6 amended | F-03 | Diff |
| V4 | Held-out protocol: keys, held-out databases and harness prepared by the separate agent outside the build workspace; ≥ 3 held-out databases including one non-public non-CC; calibration fitted on dev, scored on held-out with per-type Wilson bounds; HANDOFF/CLAUDE.md "dev knowledge" note | F-02, F-12 | Folder location recorded; hashes in git |
| V5 | Correct the overclaims in the feasibility README, ARCH §0/§10, PRD:124 and CHANGELOG:13 | F-04 | Grep for "6/6" and "every maths rule" returns 0 outside history |
| V6 | Self-test renamed to a regression/consistency check; production publish gate redefined; two-path agreement requires independent sources | F-05 | Diff |
| V7 | Sensitivity profiling, excluded tables and the locked `exclude_sensitive_columns` key; scoped value index; THREAT S19 and S20; authoritative-definitions folder for rule extraction | F-07, F-11 | Diff; S19/S20 test lines |
| V8 | Spike re-planned: 9-11 weeks, or Spike A/B split; typed-query schema frozen in week 0; M10/A3 reported with and without documents | F-06, F-08, F-19 | Owner-approved §7 |
| V9 | Fallback stays off; if evaluated, a separate arm counted in M1 | F-10 | Owner decision 4 recorded as "off" |
| V10 | Git baseline commit; C5 sign-off line; rulebook and skill residue fixed | F-17, F-25 | `git log`; grep "backlog ticket" = 0 in CLAUDE.md and skills |

P2 items F-13 to F-20 should be fixed in the same pass where cheap (F-17, F-18, F-21, F-22). The rest are required before the MVP gate.

---

## 7. What is solid (kept, PROVEN this session)

- The probe is genuine and reproducible: output identical, 2.3 s, uses no names, LLM or pack.
- Config hygiene: 147/147 keys consistent across schema, default and profile; every documented key exists; README and CHANGELOG counts are correct.
- The answering architecture is sound: typed query → deterministic planner → SQLGlot, with a number-leak check and the fallback off by default.
- Major P0s from the previous audit are addressed: rulebook vs spike (K-02), SQL Server host (K-07), models named before runs, answer rate floor, keys hashed, structural CC variant, a document corpus with conflicts, and a traffic-capture proof of offline operation.

## 8. Commands run (key results)

```
cd /home/claude/CX_Knowledge_Assistant_Build_Kit
time python3 -I poc/feasibility/auto_discovery_probe.py poc/database/cc_poc_variant_reference.sqlite poc/retail_minimal/retail_minimal.sqlite > /tmp/probe_rerun.txt
  -> real 0m2.309s; diff vs probe_output.txt (excluding elapsed line): identical
python3 -I /tmp/aud/cfg.py .     (schema/default/profile/doc-reference checker)
  -> schema 147 keys / 25 groups; default 147, 0 missing, 0 extra, 0 mismatches; profile 10 keys, 0 invalid; doc-referenced keys not in schema: none
bare-pattern scan of all md files -> only benchmark.pass_score_pct (docs/REVIEW-v3.md:22, history)
SQL on cc_poc_variant_reference.sqlite (read-only, python3 -I /tmp/aud/q.py):
  EML_BKLG_D distinct SKL_ID = 1 ('Q07')                    -> single-valued link missed
  fact date columns ⊆ ref_cal.CAL_DT: ACD/WFM/IVR/EML/AGT/CONTACT 26/26 each -> calendar joins excluded by probe
  Prestige 26 Nov SL variants: 64.4 (golden) / 61.2 / 73.1 / 68.0; abandon 16.2 vs 11.9
  SUM(REQ_FTE)=420 vs AVG 8.75; SUM(STAFFED_AVG)=409.5 vs AVG 8.53; SUM(FC_AHT)=17280 vs weighted 360.0
  sys_users: 4/4 PWD_HASH 64-hex, 4/4 PWD_SALT 16-hex; CUST_REF 1,678 distinct
  AGT_DAY_ACT LOGIN_SEC = sum of 8 states: 1,824/2,583 rows (not an identity; no missed rule here)
golden_questions.csv rows = 36; skills = 21; git log -> "fatal: not a git repository"
grep: "backlog ticket" CLAUDE.md:33; ticket routing in prd-guardian:8-9, work-protocol:8, audit-checklist:8; evaluation skill E1-E15
Web check: arXiv 2604.25149 (frontier models) and 2606.29733 (on-prem BIRD) exist
```

No project file was modified. This report is the only file written.
