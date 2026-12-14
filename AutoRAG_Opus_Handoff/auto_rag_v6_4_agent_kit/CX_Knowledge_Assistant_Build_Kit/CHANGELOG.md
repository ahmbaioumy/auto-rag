# Changelog

## v6.3 - external implementation-readiness audit and handoff verification - 2026-12-14
- Added 20 frozen external-derived readiness checks and a separate owner adaptation ledger, with exact v6.2 artifact references, artifact/runtime verdicts, severity, remediation, retest and owner.
- Added primary-source comparison of RAGFlow, Onyx, WrenAI, AnythingLLM, PrivateGPT, Docling, Haystack, Vanna and llama.cpp; recorded current release/license/deployment caveats and concrete lifecycle/evaluation implications.
- Added full gate/module crosswalk covering G0–G10 and rows 0, 0a and 1–16, plus a first-work-order guide for Opus.
- Fixed a governance-tool gap in the v6.2 copy: full records now require a PM-authored worker authorization tied to work-order/scope and one named worker; separate `--handoff` mode validates this preworker state. PM identity can reappear only for the PM-last recommendation; reviewers and worker remain separate.
- Added a handoff example and 32 negative/positive structural tests. Checker result remains non-approval and cannot authenticate identity or evidence.
- Preserved original v6.2 source and v6.1 provenance in the v6.3 tree. Disabled copied historical v6.2 builder so it cannot overwrite the sibling v6.2 archive. New v6.3 builder outputs a new ZIP.
- Re-ran v6.2 validators in a temporary clean extraction; baseline results and limits are recorded in `audit/V6_3_READINESS_REPORT.md`. No product runtime was implemented or tested.

## v5.6-stamped - 2026-12-12
The lead architect stamped the v5.6 baseline (git 475fb9c) as the official starting point after an independent stamp re-audit (`docs/audit/v7/STAMP_REAUDIT.md`: STAMP-READY, no blocking findings). Documentation only: no product code.
- **D30** added to `docs/OWNER_DECISIONS.md`; status line added under the README title.
- Audit reports `docs/audit/v7/STAMP_AUDIT.md` and `STAMP_REAUDIT.md` added (new files; no history file edited).
- Re-audit findings F1-F7 recorded as **OI-26 to OI-32** in `docs/OPEN_ITEMS.md`. Closed: OI-26 (PRD risk row 6 wording), OI-27 (F2 decided: every held-out database has one planted problem for mark W; SPIKE sections 3 and 4, mark W and KEY_AGENT_BRIEF item 1 aligned), OI-28 (CLAUDE.md rule 12 wording; the same phrase in the `roles.fail_closed` schema help also fixed), OI-31 (SPIKE "the owner or the lead confirms"). Open: OI-29 and OI-30 (before G2), OI-32 (any time).

## v5.6 - stamp-audit fixes (D22-D29, B1-B10, OPEN_ITEMS) - 2026-12-12
An independent stamp audit of kit v5.5 (git 2f2b870) found no design flaw but ten blocking wording, sequence and record-keeping faults and fourteen smaller ones. The lead architect decided eight points (rows D22-D29 in `docs/OWNER_DECISIONS.md`, architect decisions under D10) and every blocking fix was applied. Documentation and configuration only: no product code. History and audit files were not edited.

**Architect decisions applied**
- **D22:** SPIKE section 10 items 1-5 and architecture section 12 items 1, 2, 3, 5, 6 approved and recorded; in-house LAN model option (`model.engine_type: openai_compatible_local`) and pymssql (LGPL, non-default) allowed.
- **D23:** the industry-first step (D12) is the first G2 build stage; `knowledge.business_profile.industry` selects `knowledge.active_domain_pack`; fixed business profile per spike database (CC sets: `contact_center_wfm`; every non-CC database: `Other`); `active_domain_pack: none` added as a "no pack" value (spike profile main runs); decision rows for mark K.
- **D24:** document recall mark is 85% everywhere; calibration gate A2(b) is pooled, per-type bounds reported only; if it fails, calibrated items keep their labels and M11 is re-checked.
- **D25:** key agent (Sonnet) writes held-out databases, keys, key schema and harness in a keys repository outside the workspace; new `docs/KEY_AGENT_BRIEF.md`; builder-side output contract defined in SPIKE section 4; HANDOFF item 4(c) lists builder-side G0 items only.
- **D26:** two classes of sensitive columns: secrets (never indexed, sent or shown) and contact data (never indexed or sent to the model; may appear in results while masking is off, D6). Schema help (locked key), architecture 3.2, KNOWLEDGE_LAYER_SPEC, THREAT S19, CLAUDE.md rule 5, spike mark S, audit-checklist skill.
- **D27:** honest "automatic": setup is configuration only, then no human step. Architecture section 0, README, PRD (new "Setup checklist (configuration only)" table), CLAUDE.md, HANDOFF.
- **D28:** new keys `model.seed` and `auto_build.max_build_hours` (185 settings, 8 locked); `default.yaml` regenerated from the schema with the same header; the consistency check's second seed is `model.seed` plus 1.
- **D29:** "every evaluation category passes" applies to gate runs only; at a customer the runtime publish gate is architecture 3.8 (EVALUATION rules, PRD lifecycle row and auto-benchmark text).

**Blocking fixes**
- B1: CLAUDE.md work protocol and "Before you start" now name the gate, the SPIKE section 2 scope row and the architecture section.
- B2: HANDOFF no longer lists `docs/audit/` (history; do not follow it) and says ADR-003 wins over ADR-001 and ADR-002.
- B3: new `docs/OPEN_ITEMS.md` (25 open, 19 closed in this version), linked from CLAUDE.md and HANDOFF.
- B4: G2 row, scope row, section 3 profiles, mark K and decision rows (see D23).
- B5: recall mark and calibration wording aligned (see D24).
- B6: E7 no longer lists W1; E11 notes that tests for S7, S13, S18, PS-xx and CP-02/04/08/09 run when their feature is built.
- B7: promotion rule scoped (see D29).
- B8: one sequence: sign-off recorded (D22), builder replies with a plan and waits, G0 starts after; README step 5 and SPIKE status and G0 row.
- B9: who writes the harness, keys and schema, and who runs the key agent (see D25).
- B10: G1 scores joins, grains, additivity (stock levels as the semi-additive case), identities, sample tables and sensitive columns; metric formulas are scored from G2.

**Smaller fixes (stamp-audit N items):** cache never used for a period that includes today (N2); bake-off machine and indicative A5/M8 (N5); human-step wording in the Lifecycle Manager, ARCHITECTURE C14, DOMAIN_PACK_CONTRACT and PLUGIN_SECURITY_MODEL (N6); PRD out-of-scope and resolved decisions (N7, N8); ARCHITECTURE C16 and ADR-001 terms (N10); `name_ar` optional in the pack contract (N12); "A3" removed (N14). The rest are in `docs/OPEN_ITEMS.md`.

## v5.5 - hardening (architect decisions D13+, contradiction fixes) - 2026-12-12
Under owner decision D10 the lead architect decided eight open technical questions (rows D13-D20 in `docs/OWNER_DECISIONS.md`, plus D21), then every contradiction found between governing documents was fixed. No product code was added. History and audit files were not edited.

**Architect decisions applied**
- **D13 login (closes D2):** `auth.method` is now `local` (default) or `sql_table`; PBKDF2-HMAC-SHA256 with new `auth.pbkdf2_iterations` (600,000) and `auth.min_password_length` (12); users table optional and still excluded from the build. Updated: PRD Users section, THREAT_MODEL S9, CLAUDE.md rule 5, spike/architecture wording, `poc_test.yaml` (`auth.method: sql_table`), skill `security-baseline`. Role scope value `FROM_USERS_TABLE` became `FROM_USER`.
- **D14 stores:** SQLite FTS5 + LanceDB (pinned) per ADR-003; ADR-001/002 rows marked "superseded by ADR-003"; ADR-002 and ADR-003 accepted; `rag-pipeline` skill fixed.
- **D15 synonyms:** only from evidence; architecture §3.4 row, PRD, KNOWLEDGE_LAYER_SPEC L3 and `semantic-layer` skill fixed.
- **D16 language:** E5, golden B5 and UAT-08 marked "deferred (D5)"; removed from gate lists; `evaluation.arabic_recall_at5_min_pct` help says deferred; golden notes and md scope paragraph (answers unchanged, generator updated).
- **D17 Web Reader:** deferred after G4 in PRD (must-haves, connector tier, POC plan, UAT-18 to 21 and 24), README, CLAUDE.md, spike scope, golden W1/W2/B4; `web_reader.enabled` default is now false; spec kept.
- **D18 deferred list approved**, plus HMAC/Ed25519 signing and the core-purity AST scanner (word check stays): architecture §12 item 7, SPIKE G0 and §10, COMPANY_PROFILE_SPEC, PLUGIN_SECURITY_MODEL, DOMAIN_PACK_CONTRACT, ARCHITECTURE C22/C23, ADR-001, skills.
- **D19 fallback SQL off** recorded (config help no longer says "decision pending"). **D20 builder:** Sonnet builds, independent auditor agent for gates (PRD, README, CLAUDE.md).
- **D21 evaluation thresholds:** one set (spike A1: F1 0.80 dev, 0.70 held-out). Keys `evaluation.mapping_accuracy_min_pct`, `mapping_accuracy_variant_min_pct`, `relationship_precision_min_pct` replaced by `structure_f1_min_dev` and `structure_f1_min_heldout`; EVALUATION E2/E3 rewritten.

**Contradictions fixed**
- Precedence order stated in CLAUDE.md, OWNER_DECISIONS, KNOWLEDGE_LAYER_SPEC, architecture, spike, README, HANDOFF and every other spec.
- PRD: "How to read this PRD (v5.4)" box (online copy outdated); stale counts (117 settings, 16 categories, 52 KPIs) now 183 settings (8 locked), 20 categories, 180 KPIs, 234 fields, 26 entities; "Opus" builder; masking default (D6) in challenge table, security table and open points; learning loop vs D7; summaries vs live query (K4); build-kit table now lists the v5 core documents.
- ARCHITECTURE.md: C1, C4, C5, C16, C19 marked superseded or partly superseded inline; trust check line fixed.
- COMPANY_PROFILE_SPEC: interview and approval wording became automatic build with machine-owned and admin-owned items; CP-01 no longer uses an approval file.
- THREAT_MODEL S16 said masking on by default (D6 says off); fixed.
- SEMANTIC_QUERY_PLANNER: R9 and QP-07 no longer block on the admin (rule 3); section order 5, 6, 7.
- Skills: QP-01..18; `cc-wfm-domain` no longer says to apply concurrency for chat Erlang; evaluation, web reader, plugin, purity and bake-off ("write ADR-002") lines fixed.
- Architecture §8 now includes the business profile and users steps (D12, D13); mermaid and `auto_rag_v5.png` regenerated ("Consistency check" for "Self-test", business profile step, no learning loop; source `docs/diagrams/auto_rag_v5.mmd`); config key `selftest_questions_per_metric` became `consistency_questions_per_metric`.
- Config: schema header now documents all custom types; `summary_grains` help says never a source of numbers.
- Mockup not redrawn: the v5 screens to redraw are listed in README and CLAUDE.md.
- Headers: `poc_data_map.yaml`, retail `data_map.yaml` (and its generator), five "interview" comments in the CC pack definitions; README approval pointer (§9 became §10).
- Correction to the v5.4 entry below: the pack has 26 entities, not 27.

## v5.4 - 2026-12-12 (industry knowledge first; contact-center pack v2.0)
- **Owner decision D12:** at setup the admin picks the industry and writes a business summary. The system reads the industry file first, and the local model shows "What I know about your business" (and drafts a starter file for industries with none) **before** reading the database. KNOWLEDGE_LAYER_SPEC §0b sets safety rules: model knowledge never gives a number without data confirmation and a label. New definition-source order. Config: `knowledge.business_profile`, `model_knowledge_probe`, `model_draft_max_kpis`. New spike mark K.
- **Contact Center / WFM pack v2.0** (delegated deep research, then checked):
  - **Counts:** 180 KPIs (was 52), 234 standard fields (57), 166 glossary terms (17), 36 validation rules (6), 27 entities (12), 17 relationships (5), 10 channels (7).
  - **New sections:** forecasting methods, capacity planning, 15 driver chains, benchmarks, field-name hints, parameters.
  - **Kept:** all v1.3 ids and the diagnosis section.
  - **Coverage:** an estimated 75% of the field (WFM about 85%). Gaps are listed in `CX_WFM_RESEARCH_NOTES.md`.
- **Checks re-run by the lead architect:**
  - `tools/validate_pack.py` passes.
  - `tools/check_erlang.py` passes all 3 Erlang C vectors, plus Erlang B and Erlang A identities.
  - No v1.3 KPI was dropped.
  - No golden test depends on the changed UTILISATION formula.
- **Challenged and changed:** the pack presented "effective AHT = AHT / concurrency, then Erlang C" as a workaround for chat. That contradicts the v3.1 decision (Erlang C is voice only; the chat shortcut is invalid). It is now marked `industry_practice_not_used_by_engine`, explained and labelled only if a user asks.
- **Accepted with flags:**
  - UTILISATION's active formula is now handle time / scheduled time (the old one is kept as a variant);
  - Arabic names have confidence flags and need review by a native Gulf contact-center professional;
  - some benchmarks come from secondary sources (flagged in the notes).
- Manifest 2.0.0; SPEC pack 2.0; contract lists the optional KPI keys and the "active variant" rule.

## v5.3 - 2026-12-12 (knowledge layer: proven structure, automated)
- The owner delegated all technical choices (D10). Delegated research on production products: `docs/research/PROVEN_KNOWLEDGE_LAYER_PATTERNS.md` (Snowflake Cortex Analyst, Databricks Genie, Microsoft Fabric/Power BI, Google Looker/Gemini, AWS QuickSight/Bedrock, ThoughtSpot, dbt, Cube, Ossie, WrenAI, NVIDIA Auto Ontology, Vanna, Azure/Vertex search).
- New core spec `docs/KNOWLEDGE_LAYER_SPEC.md`:
  - decisions K1-K9;
  - the consensus 7-layer structure L0-L6 with each field marked automatic / drafted / human in the products, and how ours fills every human field automatically or labels it;
  - Ossie core format plus sidecars in Snowflake, Wren and Google shapes;
  - live query with no data copy;
  - size-adaptive delivery (whole layer when small, table-first retrieval when large);
  - verified queries auto-verified by independent proof;
  - synonyms only from evidence (Snowflake warns that generated synonyms hurt);
  - refresh never overwrites admin edits;
  - one chat for database, documents and attached files (like an uploaded PDF, local model).
- Config: chunk overlap 96 tokens; new `retrieval.inline_values_max`, `retrieval.contextual_prefix`, `knowledge.format_version`, `knowledge.subject_area_max_tables`. Total 179 keys.
- G2 validates the knowledge files; G3 checks that admin edits are never overwritten.
- **Research challenged before adoption** (KNOWLEDGE_LAYER_SPEC §7, C1-C8):
  - Ossie is a draft, so it became an export format, not our internal schema;
  - the full-context limits were set for frontier models, so the local default is 8k tokens;
  - human-only fields are automated with proof plus labels;
  - vendor figures are used as direction only;
  - the per-chunk prefix is switchable and budgeted.
- New rule 10 and owner decision D11: always challenge feedback. CLAUDE.md now has 16 rules.

## v5.2 - 2026-12-11 (research-backed; automatic continuous refresh as a gate)
Inputs:
- owner decisions D1-D9 (`docs/OWNER_DECISIONS.md`);
- the Sonnet audit v6 (`docs/audit/v6_sonnet/`, approved with conditions: 2 P0, 14 P1);
- two delegated research reports, now **trust sources**:
  - `docs/research/RESEARCH_KNOWLEDGE_BASE.md` (90 verified papers, 30 principles);
  - `docs/research/OPEN_SOURCE_LANDSCAPE.md`.

Changes:
- **P0-1 test integrity:**
  - the harness returns pass/fail only;
  - at most 2 scored cycles per held-out database;
  - double-checked keys;
  - the harness must reject three dummy systems;
  - dev semantic keys move out of the workspace;
  - HANDOFF no longer points at golden files.
- **P0-2 proof strength:** "verified (proof)" now needs a full-table check, deterministic tests including fan-out, and semantic corroboration. Planted coincidental joins must never reach it.
- **Research-backed join pipeline:** keys first; MinHash candidates; exact SQL anti-join; accidental-inclusion filters; global join graph; LLM adjudicates only among candidates.
- **Identity discovery:** absolute + relative tolerance with an inferred rounding unit; up to 8 terms. This catches the login = sum of 8 states rule the probe missed.
- **Query-history mining** as a definition source.
- **Refresh:** incremental profiling state; match-before-re-infer on schema change; semantic drift detection; run window and source query limits.
- **Size-adaptive retrieval; free-then-constrained planning; voting for confidence only.**
- **Plan:** staged gates G0-G4 replace Spike A/B (owner decision D3). New **G1 structure kill test with no LLM** and new **G3 automatic continuous refresh gate** (owner priority D8). Messy/wide held-out database (300+ tables); later metadata-only shadow build on the real schema.
- **New marks:** W ("why"), R (automatic refresh); A2 pooled with ≥ 40 numeric questions per held-out database; at most 2 values shown per answer.
- **New ADR-003** (reuse and licences): adopt SQLGlot, SQLAlchemy + pyodbc (now the default driver), dbt-semantic-interfaces, datasketch, Docling/MarkItDown, LanceDB, bge-m3, llama.cpp. Study NVIDIA Auto Ontology. Avoid Desbordante (AGPL) and others. Apache Ossie for interchange.
- **Threats** S21 (feedback poisoning) and S22 (injection through database text).
- **Config:** 21 new keys, including inclusion and chance-overlap thresholds, run window, seed, LLM budgets, calendar (time zone, week start, fiscal year), folder scopes, semantic drift, plan mode. `privacy.mask_customer_data` defaults to off (D6). Total 175 keys, 8 locked.
- **Owner decisions applied:** English-only questions (D5), ratings admin-only (D7), setup is config only (D1).
- **Open:** D2 login. Users managed inside the app is recommended.

## v5.1 - 2026-12-11 (gatekeeper conditions V1-V10 applied)
The independent gatekeeper approved v5 with conditions (`docs/audit/08_Gatekeeper_Review_v5.md`). All ten were applied before any code:
- **V1 marks.** M1 counts every wrong number, labelled or not, including the fallback arm. New hard mark M12 (label fidelity 100%) and soft mark M11 (label rate ≤ 25%). M10 is back to 85%. Every mark is hard or soft; full decision table; scoring appendix with canonical forms.
- **V2 trust.** Verified (proof) vs accepted (calibrated): only proof gives unlabelled numbers. Labels are rendered by code; both values are shown when the other definition differs. New keys `answer.assumption_label_check` (locked) and `answer.assumption_sensitivity_tolerance`.
- **V3 additivity.** "Do not sum" is the default without positive evidence; sample/coverage detection.
- **V4 held-out protocol.** 4 dev + 3 held-out databases; the separate agent works outside the workspace; calibration fitted on dev and scored on held-out, with Wilson bounds per item type.
- **V5 overclaims corrected.** 6/7 joins (not 6/6); retail 2 spurious; level measures and samples missed; synthetic-data caveat.
- **V6 self-test.** Renamed a consistency check (never accuracy); publish gate redefined; two-path agreement only across different source tables.
- **V7 security.** Sensitivity profiling; `auto_build.exclude_sensitive_columns` (locked), `excluded_tables`, `value_index_max_distinct`; value index carries role scope; `documents.authoritative_folder`; `roles.fail_closed` (locked: security is the one required admin step); threats S19, S20.
- **V8 plan.** About 10 weeks: Spike A (week 0 + 6) and Spike B (3); typed-query schema frozen in week 0; with/without-documents runs; wide-table scale test; repeatability mark A6 (LLM decision cache).
- **V9 fallback.** Off by default and in the main arm; separate arm counted in M1; virtual CTE views with role filters if ever enabled.
- **V10 governance.** Git baseline created; deferred list put to the owner; rulebook and skill residue removed (tickets, interview, E1-E15, approval wording); "do not encode CC dev knowledge" rule.
- New `config/profiles/spike.yaml` (temperature 0, no pack, fallback off). Config: 154 keys, 8 locked.
- Close-out check (`docs/audit/09_Condition_Closeout_v5_1.md`) found 7/10 closed and 3 partly closed (wording only). All its fixes were applied:
  - PRD trust table split into proof and calibrated;
  - "self-test" became the consistency check everywhere;
  - fallback wording now says CTE views in the threat model and config;
  - interview residue removed from the PRD history table;
  - E2/E3 gates updated;
  - zero-failure list aligned to E6-E16 + E19 in config and skill;
  - held-out database list corrected;
  - A3 merged into M10;
  - rules added for extra metrics and A1 failures;
  - S19 test names fixed;
  - min_precision vs Wilson bound explained.

## v5.0 - 2026-12-11 (automatic, any industry)
The owner rejected the audit's narrowing to an "assisted data assistant for contact centers". The goal stays: an **automatic RAG builder, plug and play, for any industry**. This is a design change, not wording.
- New `docs/AUTO_RAG_ARCHITECTURE_v5.md`:
  - **Auto-Builder:** discover → profile → infer structure → infer meaning → synthesize metrics → verify with calibrated confidence → self-test → index → publish. No human step is required.
  - **Retrieval layer:** knowledge cards, a value index, verified examples and document chunks, with hybrid search and rerank.
  - **Answering:** typed query → planner → SQLGlot.
  - **Generic "why" decompositions.**
  - **The full 16-stage document lifecycle.**
  - **Trust v5:** data-verified, inferred with assumptions labelled, an optional exception list. The interview is removed as a required step.
- New `docs/SPIKE_v5_AUTO_BUILD.md`: zero-human builds on 7+ databases from several industries, with **no pack**. Answer keys are written by a separate agent and hashed. Hard marks M1/M1b/M2/M7/M10; automatic-build marks A1-A5; document marks D1-D3. Includes the audit's fixes: answer-rate floor, models named before runs, no "most others pass" rule. Supersedes `PLAN_B_SPIKE_SPEC.md`.
- New `poc/feasibility/` probe (run, output saved): on the cryptic-name database, with no names, LLM or pack, it found 6/6 joins (including the keyless one), 11/14 grains, all sum and flow identities, and backlog as a stock level. It also showed the limits: IVR → queue feed is not learnable from data, and tiny tables give accidental keys.
- New `docs/ADR-002-auto-rag-stack.md`; diagram `docs/diagrams/auto_rag_v5.png`.
- `CLAUDE.md`: 15 rules rewritten for v5 (automatic by default; learn from behaviour; packs optional; spike mode). `HANDOFF_PROMPT.md` points to the v5 spike only (audit P0 contradiction fixed).
- PRD v5: goal, success criteria, setup (connect → choose → build → report), automatic components, trust levels, question execution, build phases, UAT-02.
- Config: the `interview` group was replaced by `auto_build` (14 keys). New groups `answer` (4) and `retrieval` (9); `sql.allow_model_written_sql` became `answer.generated_sql_fallback` (off, owner decision). `active_domain_pack` now defaults to none and `allow_inferred_in_answers` to on (labelled). Evaluation adds faithfulness and calibration. New group `documents` (5). Total 147 keys, 5 locked.
- EVALUATION adds E17-E20; DOMAIN_PACK_CONTRACT makes packs optional and adds draft-pack export; THREAT_MODEL S1 updated.
- Independent audit added in `docs/audit/`; auditor agent in `.claude/agents/senior-rag-auditor.md`.

## v4.1 - 2026-12-11 (Plan B chosen)
- Added `docs/reviews/AUTO_RAG_v4_Independent_Review.md` (18 findings, scores, plans A/B/C).
- Product owner chose **Plan B**. Added `docs/PLAN_B_SPIKE_SPEC.md`: 3-4 week command-line spike testing the riskiest assumptions (generic mode without a pack, local model reliability, planner + SQLGlot correctness, approval effort, speed) on CC_POC, a new dirty variant and one unseen public database, with pass marks M1-M9.
- The 9-phase backlog and the Phase 0 plan are **on hold** until the spike report; they will be re-planned from its evidence.

## v3.2 - 2026-12-11
Response to the final GPT challenge of v3.1.1 (see `docs/FINAL_REVIEW_v3.1.1.md`). Specifications only; no application code.
- Diagnosis: exact four-term utilisation decomposition (volume, AHT, planning gap, attendance gap); service-level impact separated; voice Erlang counterfactual ranking-only when model fit is poor (verified: 8.7% model vs 21.3% observed on P1); chat SLA impact only with 4+ weeks of history. DV-15..19. Pack 1.3.0.
- Profile integrity: checksum vs signature clarified; HMAC for local stores; Ed25519 signed exports with trusted-key fingerprints. CP-08, CP-09.
- Plugin worker restrictions specified; first-party only; PS-09..13. Threat S18.
- Planner rules R13-R19, tests QP-11..18, `planner.*` config.
- Genericity: retail monthly-target fact and R5 partial-period question; E15 requires the same `engine/` hash for both pack runs; contact-center defaults removed from core config; `chat` config group renamed `conversation`.
- New: FINAL_REVIEW_v3.1.1.md, PHASE_0_EXECUTION_PLAN.md. HANDOFF reading list completed.

## v3.1.1 - 2026-12-11
- Added `docs/design/CX_Knowledge_Assistant_Mockup.html` (13 screens, built by Sonnet, checked and corrected) as the provisional visual reference; referenced in CLAUDE.md, backlog Phase 6 and README.

## v3.1 - 2026-12-11
Response to the second GPT architectural review (see `docs/REVIEW-v3.md`, v3.1 section). Specifications only.
- New: SEMANTIC_QUERY_PLANNER (C21, E16, QP-01..10), COMPANY_PROFILE_SPEC (C23, CP-01..07), PLUGIN_SECURITY_MODEL (C22, PS-01..08), DIAGNOSTIC_VALIDATION (DV-01..14, claim levels).
- Fixed: "interval" contradiction (vocabulary layers; AST purity check); REVIEW said "8-phase" (nine phases).
- Diagnosis: Erlang C voice-only (chat shortcut removed as invalid and circular); model-free driver decomposition + voice Shapley; RC golden wording now "main contributing driver ... supported by" (numbers unchanged).
- Packs: additivity on every standard field; time grains; plugin security fields; pack 1.2.0. Retail test data `poc/retail_minimal/` for end-to-end genericity (E15).
- Config: production-safe defaults (115 settings, 4 locked); test exceptions only in `config/profiles/poc_test.yaml` (TEST MODE).
- Threat model S13-S17; skills 21; backlog tickets P0-10, P0-11, P2-09..11, P3-02b, P3-09, P4-09, P5-06.

## v3.0 - 2026-12-11 (this kit)
Response to the GPT architectural brief (see `docs/REVIEW-v3.md`).
- Architecture: generic core + industry domain packs + connectors + company profile. Contact Center/WFM is the first pack and the only POC scope.
- Domain pack moved to `domain/packs/contact_center_wfm/` with `manifest.yaml`, entities, relationships, validation rules, and plugins (`plugins/SPEC.md`: Erlang C, driver decomposition, backlog flow, with reference test vectors). Diagnosis rules now call plugins instead of formulas the core could not interpret.
- New minimal second pack `contract_test_minimal` to prove the core loads any valid pack.
- New unseen-schema database `CC_POC_VARIANT` (same data, different names) with translated reference SQL; all 26 reference queries give identical results.
- PRD v3.0: generic goal, five knowledge trust levels, Knowledge Lifecycle Manager, deterministic question execution, security requirements, nine-phase core-first roadmap, per-category evaluation gates.
- New docs: ARCHITECTURE (20 components with contracts), DOMAIN_PACK_CONTRACT, EVALUATION (E1-E15), THREAT_MODEL (S1-S12), REVIEW-v3.
- Config: engine bound to 127.0.0.1, TLS switch, trust and evaluation sections, model-written SQL off, cache scoped by role, weak-hashing guard, pack folder settings (100 settings).
- CLAUDE.md: rules 7-9 (generic core, trust levels, retrieved text is data); core-first phase order.
- Skills: 19 (new: generic-core-boundary, domain-pack-contract, knowledge-lifecycle, evaluation).
- Unchanged: CC_POC data, planted problems, the 36 golden questions and their answers.

## v2.0 - 2026-12-11
Final PRD v2.0, 100% local rule, build kit with POC database, golden questions, domain pack, config schema, backlog, skills, mock intranet.
# v6 review bundle — 2026-12-13 (proposed; not product implementation)

* Added Q26a/Q26b connector and freshness boundary; put this first in README and CLAUDE, with PRD/ADR/traceability/config updates. Models have no source credentials; live current facts need authorized read-only query and source/ACL freshness evidence; no stale “latest” answer cache.
* Added v6 architecture/research register, conflict/gap register, requirements crosswalk, skills invocation matrix, proposed gates/open items and industry extension examples. Updated 10 existing skill instructions and the task workflow/audit gates.
* Added a runnable read-only fixture harness; executed 26 reference SQL examples on base and renamed fixtures (52 runs), arithmetic/grain and read-only negative controls, plus in-memory Q26b writer/reader simulation. Results and limits are in `docs/V6_PROOF_RESULTS.md`.
* Updated CC/WFM pack to proposed version 2.0.1 without changing KPI/standard-field IDs: voice-only Erlang C declaration, WAPE denominator/complement caveats and service-level aggregation note. Existing validator and Erlang vector checker were run and passed with documented limitations.
* Copied the separate `business_formula_library` package into this revised bundle without making its inert expressions executable. Original v5.6 archive unchanged; `.git` intentionally omitted from deliverable.
* Independent manager review: rejects v5.6 as-is and accepts hybrid layered architecture for the revised kit. Required independent Senior RAG Auditor sub-agent report remains open; no product runtime exists.

---

# v6.1 core research and proof kit (2026-12-13)

- Added a separate controlling v6.1 connector/retrieval/model adapter design and D14-gated FTS5 + LanceDB 0.42.1 baseline; original v6 and app remain untouched.
- Added reuse/license/offline analysis, phase-by-phase implementation and benchmark coverage, optional loopback LM Studio adapter, synthetic-only GPT/local benchmark protocol, simple static user-flow reference, Q01–Q26b defaults and a new reuse/benchmark skill.
- Added a standard-library synthetic proof with config traceability, indexed-vs-full-scan SQL, FTS-vs-scan, ACL epoch, update/delete and query-plan checks. Results are limited to local in-memory SQLite and are not a product or model benchmark.
- Preserved the independent business formula library and historical outer v6 control docs as provenance. The new archive excludes Git metadata and is hash-verified after clean extraction.

# v6.2 team kit (2026-12-14)

- Added Q27–Q28 build-time team governance, role contracts, G0–G10 evidence gates, module staffing crosswalk, skill scope-fit audit and ADR-006.
- Added manual-only `/autorag-team` skill, constrained agent profiles, read-only senior auditor, hash-bound structural review checker and negative-state tests.
- Preserved v6.1 payload and exact archive under `provenance/`; generated a fresh v6.2 manifest. This kit adds no product runtime or application capability.
- Clean archive verification includes the inherited fixture/link validators and v6.1 synthetic harness plus the new v6.2 checker tests.

