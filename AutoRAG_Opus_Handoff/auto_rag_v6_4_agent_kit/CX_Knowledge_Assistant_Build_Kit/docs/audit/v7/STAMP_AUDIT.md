# STAMP AUDIT: CX Knowledge Assistant Build Kit (git HEAD 2f2b870 = contents of file.zip)

Auditor: independent senior RAG auditor, 12 Dec 2026. No project file was modified. All checks were run on copies in /tmp/a7.

## Owner summary (plain English)
1. Verdict: NOT-READY, but only because of wording and record-keeping fixes. I found no problem in the design that would stop it being the starting point.
2. The numbers and checks are sound: every script passes, the settings files agree, the test data rebuilds exactly, and I re-computed 5 headline figures myself (1,192 calls, 64.4% vs 76.1%, 2,884 vs 13,702 backlog, 8.53 agents) from the database and they match.
3. All earlier serious audit findings are fixed in the documents, except a few that are not written down anywhere the builder would see (settings tiers, off-site backups, per-user sessions and others).
4. About ten small contradictions remain, for example: CLAUDE.md still tells the builder to follow a "weekly plan" that no longer exists, the handoff reading list sends the builder to the old audit, the document-search pass mark is 85% in one place and 90% in another, and your "industry file first" feature is not in any gate's build list.
5. Fixing the blocking list below is about half a day of editing. After that I would stamp it. The kit is a hypothesis with kill gates (G1 deterministic structure test first), which is the right shape.

## Verdict: NOT-READY (documentation fixes only; design is sound as a starting point)

| Criterion | Result |
| --- | --- |
| S1 No contradiction between governing docs | FAIL (about 10 real contradictions or stale instructions; none is a design flaw) |
| S2 Owner decisions closed or delegated | PASS with one recording action (spike section 10 sign-off) |
| S3 100% local has no hole | PASS with 3 non-blocking notes |
| S4 Earlier P0/P1 fixed or deferred with a record | FAIL (all P0 closed; 5 P1 items open or partial with no record) |
| S5 Checks pass when I run them | PASS |
| S6 Builder knows what to build first | FAIL (stale instructions, reading list, harness ownership, G1 item types) |
| S7 Open items recorded where builder sees them | FAIL (recorded only in docs/audit, which CLAUDE.md says is never followed) |

Labels: PROVEN = I ran it or read the cited line. ASSUMED = reasoning only.

## S5 Checks (PROVEN, commands run)
- Zip equals HEAD: `git archive HEAD` extracted vs unzipped `file.zip`: `diff -rq` shows only the `.git` folder differs; the zip's `.git` is at 2f2b870, status clean.
- YAML parse: `python3 -I` yaml.safe_load on all 12 `*.yaml` files: all parse.
- Config: `/tmp/a7/cfgcheck.py` (my script, saved as /home/claude/audit_v7/cfgcheck.py): schema 183 keys, default.yaml 183 keys, 0 missing either way, 0 value mismatches, 0 range or type problems, every key has type, default, help and screen, enum defaults are allowed; `poc_test.yaml` (10 keys) and `spike.yaml` (5 keys): every key exists, enums valid, no locked key overridden. 8 locked keys (matches README, PRD).
- Every `group.key` in current docs, skills and config (backticked and bare, wide regex): 0 unknown keys (3 hits are wildcard prefixes `faithfulness_*`, `chunk_*`, `rerank_*`).
- Counts: 183 settings and 8 locked, 21 skills, 36 golden rows, 180 KPIs, 234 fields, 166 glossary terms, 36 validation rules, 15 driver chains, 20 benchmarks, 26 entities, 17 relationships, 22 threats (S1-S22), 20 eval categories (E1-E20), 23 components (C1-C23), 13 mockup screens, 7 queues, 136 agents, 1,680 interactions, 20,690 rows, CLAUDE.md 16 rules: all match README, PRD and CHANGELOG. (CHANGELOG v5.4 says 27 entities, but the same file's v5.5 entry corrects it to 26.)
- `python3 -I domain/packs/contact_center_wfm/tools/validate_pack.py domain/packs/contact_center_wfm/definitions.yaml`: "PASS: all checks passed" (only an informational warning: 16 measure fields unused by KPI formulas).
- `python3 -I .../check_erlang.py`: "OVERALL: ALL PASS" (3 Erlang C vectors, Erlang B, Erlang A identities).
- `python3 -I poc/feasibility/auto_discovery_probe.py poc/database/cc_poc_variant_reference.sqlite poc/retail_minimal/retail_minimal.sqlite` vs `probe_output.txt`: identical except one timing line ("elapsed 2.5s" vs "2.3s"). 6/7 joins, 11/14 grains as documented.
- Generators in a temp git copy: `generate_poc_data.py`, `build_golden.py`, `make_variant.py`, `make_retail_minimal.py` then `git status --short`: empty. All tracked files (SQL, sqlite, golden csv/md) reproduce byte for byte. Note: `make_variant.py` fails under `python3 -I` (needs its own folder on the path); README tells users to run it without `-I`, so this is fine (P3).
- Independent re-computation from `cc_poc_reference.sqlite`: Prestige 26 Nov offered 1,192; service level 64.37% (ratio of sums) vs 76.06% (mean of intervals); average logged-in agents 8.53; email Q07 backlog 19-26 Nov: sum 13,702, last value 2,884. All match SEMANTIC_QUERY_PLANNER section 4 and golden values.
- Side finding (not a gate failure): `validate_pack.py` run on `contract_test_minimal/definitions.yaml` gives 25 errors. The tool lives in the CC pack and demands CC sections (`channels`, `wfm_methods`, `activity_groups`, `name_ar`). The contract (`DOMAIN_PACK_CONTRACT.md` section 4) calls those pack-specific, but it does say KPIs need `name_ar` and the minimal pack has none. So the contract and the minimal pack disagree slightly (P3, see N12).

## S1 Contradiction hunt: findings (file:line)

Checked and consistent: precedence chain (identical in CLAUDE.md, OWNER_DECISIONS, KLS, architecture, spike, README, PRD box, EVALUATION, specs); trust level names and number rules (CLAUDE rule 6, architecture section 3.6 and 7, PRD trust table, skills, M12); definition source order (KLS 0b and L2, architecture 3.5, PRD 205: same order); store choice (ADR-001, 002, 003, D14, architecture, KLS, skills all say SQLite FTS5 + LanceDB); auth (D13, PRD, THREAT S9, schema, security skill, poc_test profile); synonyms D15; fallback off (D19, rule 4, architecture 4b, PRD, THREAT S1, config, spike profile); masking off (D6, S16, PRD, config); web reader deferred (D17 in PRD, README, schema default off, skills, golden W1/W2); Arabic deferred (D5, D16); ratings admin-only (D7, S21, architecture 3.9, PRD); rule numbering R1-R19 and QP-01..18 contiguous; E1-E20 and S1-S22 complete; D1-D21 all present.

### Blocking contradictions or stale instructions (fix before stamping)

| # | Where | Problem | Fix |
| --- | --- | --- | --- |
| B1 | CLAUDE.md:36 and :102 | Work protocol says "name the spike task (week and part from SPIKE section 7)" and "order inside the spike follows its weekly plan". SPIKE section 7 is now the gate table G0-G4 with no weeks or parts. First instruction a builder reads is unusable. | Reword: "name the gate (G0-G4), the SPIKE section 2 scope row and the architecture section"; delete "weekly plan". |
| B2 | HANDOFF_PROMPT.md:16 | Reading list includes "the audit in docs/audit/", but CLAUDE.md (precedence paragraph) says docs/audit/* is history, never followed. The v6 audit contains recommendations the architect deliberately rejected or changed (Argon2id, `ldap` enum, rename to "Structurally verified", `feedback.*` keys). Also lists ADR-001/002 without saying ADR-003 wins. | Remove the audit from the reading list (or say "history, evidence only, never an instruction"); add "ADR-003 wins over ADR-001/002". |
| B3 | whole kit (S7) | Open items are not recorded where a builder reads. See S7. | Add `docs/OPEN_ITEMS.md` and link it from CLAUDE.md and HANDOFF (list in S7). |
| B4 | SPIKE section 2 (lines 40-60) and section 7 (G2 row); schema `knowledge.business_profile`, `knowledge.active_domain_pack` | D12 (industry file first, local model probe, model-drafted file for unknown industries) is the owner's stated goal, but it is in no gate's build list. It appears only as soft mark K (line 146), and section 8 has no decision row for K. Also undefined: how `business_profile.industry` (an installed pack id) relates to `active_domain_pack` (default empty = "no pack"); and what the business profile is in the spike's "press Build and do nothing else" runs (it is "required", default null). | Add a G2 row "Business profile, industry file load, model knowledge probe, model-drafted file (KLS 0b)" with pass = mark K plus its hard part; state that choosing an industry loads that pack (or that `active_domain_pack` is derived from it); state the profile value for spike main runs (for example industry `other`, empty summary) and for arm K. |
| B5 | EVALUATION.md:14 + schema `evaluation.retrieval_recall_at5_min_pct` (default 85) vs SPIKE:152 mark D1 (90%); schema `calibration_min_lower_bound` help ("of one type must reach") vs SPIKE A2(b) line 132 (pooled bound gated, per-type only reported) | Same measure, two numbers; config is what code reads, and EVALUATION says the spike wins. Calibration help describes a per-type gate the spike removed. Note also that "accepted" items are always labelled, so "types stay labelled" has no user-visible effect; say what A2(b) failing actually changes. | Set E4 and the config default to 90 (or change D1 to 85, one decision); reword the calibration help to "pooled across item types; per-type bounds are reported"; one sentence in the decision table row for A2(b) on the consequence. |
| B6 | EVALUATION.md:17 (E7 test set "G01-G22, W1") and E11 (lists S7, S13, S18, PS-xx, CP-04/08/09) | W1 is deferred with the Web Reader (golden notes, PRD:676, README). E11 includes tests for deferred features (THREAT_MODEL header says they wait; EVALUATION does not). A zero-failure gate cannot include a test that cannot run. | Remove W1 from E7; add to E11 "tests for S7, S13, S18, PS-xx, CP-02/04/08/09 run when their feature is built (D17, D18)". |
| B7 | EVALUATION.md:35 ("promoted only if every zero-failure category passes and every threshold category meets its gate"), PRD:463 ("Auto benchmark ... any failed gate keeps the previous version"), PRD Lifecycle table "Evaluation suites run; switch only if every gate passes" vs architecture 3.8 publish gate and `refresh.require_benchmark_pass` | At a customer there are no golden sets, held-out sets or planted problems (E7, E8 and others need them). A builder implementing the EVALUATION rule at refresh time would make every refresh on a new database fail or wait for a human. Architecture 3.8 is the correct runtime rule (deterministic checks, closed-period regression, company benchmarks "where they have them"). | Scope the EVALUATION line to "gate runs on the test databases"; in PRD say the runtime promotion rule is architecture 3.8. |
| B8 | README.md:71, SPIKE:7 and :179 (G0 row), SPIKE section 10 | README: approve section 10 items 1-5 before pasting the handoff. SPIKE:7: no code until approved. SPIKE G0 lists "owner sign-off on section 10 items 1 to 5" as a G0 completion item. HANDOFF: builder replies, then "wait for my approval". Sequence is unclear and no record of the answer exists (see S2). | Pick one sequence (sign-off before the builder starts G0 work other than the plan reply) and add the recorded answer to OWNER_DECISIONS (see S2). |
| B9 | HANDOFF_PROMPT.md:18, SPIKE:50 and :179 vs SPIKE section 4 | HANDOFF asks the builder to plan "harness with its three dummy-system tests". SPIKE says the harness reads keys outside the builder workspace and the builder is never given the path. Not stated: who writes and runs the harness, how the key file format is agreed before the key agent writes keys, and who launches the key agent (no key-agent brief exists in `.claude/agents/`). | One paragraph in SPIKE G0: builder writes harness code and the key schema (no keys, no path); key agent (separate session, brief to be written) writes keys and held-out databases; lead runs scored cycles. Add a key-agent brief file or say the lead architect runs it. |
| B10 | SPIKE:180 (G1 row) and soft mark A1 (:140ish) | G1 passes on "A1 structure sub-marks and A1-add". A1 has 7 item types including "metric formulas", which need LLM or templates and are not in G1 (no LLM). The builder cannot tell which types G1 scores. | List G1 item types: joins, grains, additivity, identities, sample tables, sensitive columns (and which dev and held-out thresholds apply); metric formulas move to G2. |

### Non-blocking inconsistencies (fix soon; record in OPEN_ITEMS if not fixed)

| # | Where | Problem |
| --- | --- | --- |
| N1 | schema `auto_build.exclude_sensitive_columns` help (line 119, locked): "never indexed, shown or sent to the model" for phone, email, ID, card numbers vs `privacy.mask_customer_data` (line 242, D6: off, so phone numbers and IDs may appear in answers) | A locked "never shown" rule and an owner decision "no restrictions" collide for personal identifier columns. Decide: build-time exclusion only (index, cards, prompts: mark S) while query results may show them when masking is off. Fix before G2. |
| N2 | PRD:269 "Today's numbers are always live" vs `conversation.cache_answers_until_refresh` default true | Answer cache is keyed by scope and knowledge version, not by source freshness. Intraday data changes between nightly refreshes, so a cached number can be wrong (M1 = 0 in production). Key the cache on source watermark, or bypass it for windows that include today. |
| N3 | PRD:267 "Text index: interaction text, nightly refresh" and golden T2 vs KLS K4 line 76 "no data copy" and no pipeline in architecture for free-text database columns | Retrieval over database free text (notes) is required by golden T2 but has no designed path. Decide before G4: indexed corpus (a deliberate exception to K4) or none. |
| N4 | `knowledge.summary_grains` (PRD:266) | "Speed aid" that is "never the source of a number": purpose undefined. This was audit P2-9, still ambiguous. Define a use or remove it. |
| N5 | OWNER_DECISIONS D4 (buy hardware after build) vs PRD:491 ("One Mac mini, budget about 10,000 AED"), SPIKE:172 ("Models run on the Mac mini, 64 GB preferred") and marks M8/A5 "on target hardware" | Which machine runs the G2 bake-off and M8/A5 is not stated. Say: existing machine, M8/A5 indicative until hardware is bought. |
| N6 | PRD:326 and ARCHITECTURE.md C14 "never changes a verified business definition without approval"; DOMAIN_PACK_CONTRACT.md:115 "until the admin re-approves" vs COMPANY_PROFILE_SPEC lifecycle "Automatic"; PLUGIN_SECURITY_MODEL.md:51 "Admin approves the plugin version and hash"; architecture line 20 "The admin is never required to answer anything" | Automatic-vs-human wording. Intended meaning is "admin-owned items are never overwritten; everything else re-proves automatically". Reword so none reads as a human step (rule 3). Plugin approval is deferred (D18), so low risk. |
| N7 | PRD:732 "Domain packs other than CC/WFM out of scope" vs D12 (model-drafted industry file, pack draft export) | D12 wins; update the PRD line. |
| N8 | PRD:750-753 ("Decisions awaiting your approval (v3.1)": materiality 10%, chat diagnosis, retail pack) | Not marked resolved. They are resolved in specs (`diagnosis.materiality` 0.10 in the pack, DIAGNOSTIC_VALIDATION, retail pack kept). Mark them. |
| N9 | KLS:36 and D12 "about 80% coverage" vs delivered "about 75%" (README, CHANGELOG v5.4) | Gap is recorded in CHANGELOG but not accepted in OWNER_DECISIONS. Record it. |
| N10 | ARCHITECTURE.md C16 ("S1-S18") vs THREAT_MODEL S1-S22; ADR-001:15 "Phase 1 bake-off" (it is G2); COMPANY_PROFILE_SPEC import row "high-confidence inference" (not a v5 level) and its sample YAML (`trust: verified` with `approval: A-0007`); SQP section 1 "Declared by: Pack" for additivity, grain, metric (v5 learns these from data) | Terminology residue in files that are lower in precedence. |
| N11 | schema: no key for the LLM seed or for the consistency check's "different seed" (architecture 3.7) | Rule 2 (no hardcoding). Audit v6 P1-13 asked for `model.seed`. Add before G2. |
| N12 | DOMAIN_PACK_CONTRACT section 4 (`name_ar` required in KPIs) vs `contract_test_minimal` (no `name_ar`) and the CC-only validator | Make `name_ar` optional ("one name per data language"); rename or document `validate_pack.py` as CC-pack-specific, and write the generic contract validator (D-01..D-10) as a G0/G1 task. |
| N13 | `retrieval.full_context_max_tokens` 8000 + `retrieval.context_tokens` 6000 vs `model.context_tokens` 16384 | 14,000 of 16,384 leaves 2,384 for prompt, question, examples and answer. The bake-off should confirm; add a note. |
| N14 | A3 and "R" names | "A3" has no row (defined as a note on M10); mark R (refresh) collides with planner rules R1-R19 and retail questions R1-R5. Cosmetic; use "mark R" consistently. |

## S2 Owner decisions: PASS, with one recording action
- D1-D21 all present and closed or delegated: D2 closed by D13; D10 delegates all technical choices; D13-D21 are architect decisions under D10 (OWNER_DECISIONS:30-41). D7 (ratings design "finished later") is an explicit deferral, mirrored in architecture 3.9 and S21.
- grep for pending, TBD, awaiting, undecided in current docs: only the mockup ("provisional, pending product-owner review", CLAUDE.md:63, README:33; explicitly not built until product phase) and SPIKE section 10 items 1-5 (owner sign-off, a named G0 item).
- Action: when the owner stamps the kit, add one OWNER_DECISIONS row (for example D22) recording approval of SPIKE section 10 items 1-5 and architecture section 12 items 1, 2, 3, 5, 6 (items 5 and 6 are IT facts: read-only service accounts, who may write to the authoritative folder). Without that row, "No code until the product owner approves section 10" (SPIKE:7, architecture line 11) has no recorded answer. PRD "Open points" (in-house model address, host machine, real table list) are IT facts needed at company move, not owner decisions; add "not needed before G4".
- Also record N9 (pack coverage 75% vs 80% target) and the LAN model carve-out (S3 note 1) as accepted.

## S3 100% local: PASS (3 non-blocking notes)
Evidence of controls: CLAUDE.md:17 rule 1; ADR-003 rule (adopt only if it "works with networking disabled", pinned, permissive licence); ADR-001 lines 31-35 (network guard, `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, bundled Chromium, no update checks, CI test with networking off); PRD:30-31 (everything bundled, models imported from file, never downloaded); THREAT S11 (model checksum), S12 (allow-list, host firewall in production, UAT-22 to 24 traffic capture); SPIKE:89 (public samples downloaded once on a dev machine, product never connects out) and SPIKE section 6 (networking disabled in scored runs, traffic capture); DOMAIN_PACK_CONTRACT:116 (packs imported from file); auto-update only from the shared folder (skill, PRD:721). Research sources (papers, repos) are design-time only. The web reader is deferred and has its own DNS, redirect and scheme controls (S13). Default `network.allowed_hosts` is 127.0.0.1 only.
Notes:
1. `model.engine_type: openai_compatible_local` lets the model run on another machine in the company network (schema:147, ADR-001, PRD "Open points"). That is local-network, not internet, and is allow-listed, but the owner said "model file". Record it as an explicit decision (or remove it from v1).
2. The "network guard" is an in-process Python socket check. Native child processes (llama-server, a future Chromium, ODBC drivers) are not covered by it. The kit relies on host firewall rules (production) and traffic capture (spike). Add to G0: an offline dependency check script (run all tests with networking blocked, for example in a network namespace or with firewall rules) and a per-dependency telemetry review. Docling or OCR model files and any tokenizer data must be bundled; the OCR model (`documents.ocr_enabled`) is not in ADR-003.
3. pymssql (LGPL) is allowed by `sources.sql_driver` while ADR-003 says LGPL needs owner approval first. Default is pyodbc, so no impact now.

## S4 Earlier P0/P1 findings: FAIL on records, not on design

P0: all closed in the documents.
- v6 P0-1 (spike integrity): SPIKE section 4 (pass/fail-only feedback, 2-cycle cap, dummy-system tests, dev keys leave workspace, key double-check, hashes) and G0 row. Design closed; implementation is the G0 task.
- v6 P0-2 (proof means semantic corroboration): architecture 3.6, CLAUDE rule 6, PRD trust table, M12, A2(a).
- audit 05 P0s: K-01 (spec without code: now start building; no new spec docs advisable), K-02 (contradictory instructions: this audit found the residue B1-B2), K-03 (marks rewritten), K-07 (SQL Server on Windows, SPIKE section 6).
- audit 08 V1-V10 and 09 residue items 1-8: all verified fixed (PRD trust table split, one public sample, THREAT S1 CTE wording, no "self-test" or "interview" in live text, A3 note, E2/E3 and zero-failure list now agree, S19 uses VARIANT names).

P1 closed (evidence): P1-1 D13; P1-2 R1-R19 in G2 scope (SPIKE:48); P1-3 mark W; P1-4 A2(b) pooled, 40+ numeric questions per held-out; P1-5 `answer.max_alternative_values` and main-value rule (SPIKE appendix); P1-6 `rule_tolerance`, `rule_rel_tolerance`, `max_rule_terms` 8; P1-7 run window, `max_parallel_queries`, push-down, wide-DB scale test; P1-8 bake-off dense vs MoE, M8 per model, D4; P1-9 messy and wide held-out and shadow build; P1-10 D7 and S21; P1-11 S22 and fixture in every spike database; P1-14 gates G0-G4 with 16-20 weeks. Older: K-11 (deferred with Web Reader, D17, service accounts in architecture 12.5), K-12 (S10), K-14 (folder scopes default admin only), K-17 (SQLGlot allow-list, S2), K-21 (ADR-003: check model card at pinning), K-24 (render from AST).

P1 still open or partial with no builder-visible record:
1. K-20 / v6 P2-11 settings sprawl (config tiers): 183 keys, no Basic/Advanced tiers (was 117 when raised).
2. K-23 documentation drift: no consistency script in the repo; I found about 14 drift instances. Recommend committing my `/tmp/a7/cfgcheck.py` as `tools/check_kit.py` and running it at each gate.
3. v6 P1-12 "unavoidable inputs" table: D1 reworded, but no table of the required setup inputs (business profile, roles, connection, model file, folders, tables) and architecture line 20 still says never required to answer anything.
4. v6 P1-13: no `model.seed`, no build time cap key (N11).
5. K-15 mock intranet has no injection page (`grep -ic ignore poc/mock_website/mock_intranet.py` = 0); S7 test needs it. Deferred with the Web Reader but not recorded.
No P0 is open. If items 1-5 are written into OPEN_ITEMS with owners and a gate, S4 passes.

## S6 Builder start: FAIL until B1, B2, B8, B9, B10 are fixed
What works: G0 and G1 are specified with pass conditions (G0: all items done and hashes recorded; harness must fail "refuse everything" on M10, pass "copy from key", fail "naive text-to-SQL" on M1; G1: A1 structure sub-marks and A1-add on all 7 databases plus the wide-table scale test A5; G1 failure = stop, SPIKE section 8). Databases and DIRTY contents are specified (SPIKE section 3). Typed-query schema freeze, spike profile and keys repository are named.
What would mislead or stall a builder: B1 (weekly plan), B2 (audit reading list), B8 (approval sequence), B9 (who builds the harness and runs the key agent), B10 (G1 item types). Also the HANDOFF plan request (c) omits the key agent and held-out databases.

## S7 Open items recorded: FAIL (documentation only)
Not in CLAUDE.md, HANDOFF, README, SPIKE or any current doc: config tiers (K-20), backup defaults (local relative folder, no off-box copy, no restore drill: `backup.folder` default "backups"), config and app-state `schema_version` and migration, per-user sessions (THREAT S8, only "production"; `network.client_token` is a shared key), faithfulness judge runtime cost (architecture stage 14), mockup redraw (recorded in CLAUDE.md, README: OK), Arabic glossary native review (recorded only in CHANGELOG v5.4), data-protection note, mock-intranet injection page, K-10 circular diagnosis validation (planted data and plugins share formulas, DIAGNOSTIC_VALIDATION section 8), K-18 production load on OLTP sources, K-25 off-box backup, K-26 Arabic or transliterated table and column names, retail test database is 3 tables and 2 measures (weak genericity test), generic "why" algorithm (only one paragraph in architecture 4; DIAGNOSTIC_VALIDATION is CC maths; mark W needs it on a non-CC held-out database), N1-N14 above.
Recorded now only inside docs/audit/v6_sonnet/05_Risk_Register.md sections C-E, which CLAUDE.md marks "never followed".
Fix: create `docs/OPEN_ITEMS.md` (one table: id, item, source, severity, gate by which it must be decided, owner), link it from CLAUDE.md "Before you start" and HANDOFF step 2.

## Design judgement (brief, evidence-based)
Sound, not a reason to withhold the stamp:
- The structure is right for the goal: live read-only queries (K4), typed query then deterministic planner then SQLGlot then execution, labels rendered by code, number-leak check, "unknown additivity means do not sum", refusals rather than guesses. The probe numbers (13,702 vs 2,884; 17,880 vs 1,192) show these rules matter, and I reproduced them.
- Risk is front-loaded correctly: G1 is deterministic and kills the project early if structure discovery fails on held-out databases; answer keys sit outside the workspace with a 2-cycle cap.
- Fully local stack with permissive licences and an explicit "avoid" list.
Risks to carry (PROVEN from the documents, not defects):
- The feasibility evidence is one synthetic dataset where identities hold exactly (architecture section 10 says so). A1 thresholds (0.70 on held-out) and A2(a) = 0 wrong unlabelled items are ambitious; the plan already treats failure as a stop (SPIKE section 8).
- Overengineering pressure: 183 settings, 21 skills, 23 components, 20 evaluation categories, about 43k words of spec and zero lines of product code. For Sonnet agents with limited context this is the main execution risk. Mitigation: build only G0 and G1 scope, load skills per task, and add the consistency script so drift is caught by a tool.
- Verified (proof) can include "strong statistics plus LLM agreement" (architecture 3.6). That is the path most likely to let a planted coincidental join through; A2(a) tests it directly. Keep it measured, and be ready to drop that route.
- Generic "why" (mark W on a non-CC database) has no algorithm spec beyond one paragraph; specify before G4.
- Dependency on a 14-32B local model for typed queries: M5, M6, M8 and bake-off decide; the design correctly makes refusal the failure mode.

## Fix list

### Blocking (about half a day; all documents; none touches design)
1. CLAUDE.md:36 and :102: replace week and part and "weekly plan" with gate and section references (B1).
2. HANDOFF_PROMPT.md:16: remove "the audit in docs/audit/" from the reading list (or mark history only); add "ADR-003 wins over ADR-001 and ADR-002" (B2).
3. Create docs/OPEN_ITEMS.md with the S7 list and N1-N14; link from CLAUDE.md and HANDOFF (B3).
4. SPIKE section 2 and section 7 G2 row, schema help for `knowledge.business_profile` and `knowledge.active_domain_pack`: add the D12 step to G2, define industry to pack loading, define spike main-run profile values, add a section 8 row for mark K (B4).
5. EVALUATION.md E4 and schema `evaluation.retrieval_recall_at5_min_pct` vs SPIKE D1: one number; schema `calibration_min_lower_bound` help; A2(b) consequence sentence (B5).
6. EVALUATION.md E7: remove W1; E11: note the deferred tests (B6).
7. EVALUATION.md:35, PRD:463 and the PRD lifecycle row: runtime promotion rule = architecture 3.8 (B7).
8. README.md:71, SPIKE:7, SPIKE G0 row, OWNER_DECISIONS: one approval sequence and a recorded row for section 10 items 1-5 (B8, S2).
9. SPIKE G0: who writes the harness and key schema, who runs the key agent; add key-agent brief or state the lead runs it; align HANDOFF item 4(c) (B9).
10. SPIKE G1 row: list the item types scored at G1 (B10).

### Non-blocking (put in OPEN_ITEMS, fix by the gate named)
- Before G2: N1 (sensitive columns vs D6), N2 (cache vs live), N5 (hardware for the bake-off), N11 (seed keys), N13 (context budget), B4 follow-ups, offline check script and OCR model entry (S3 note 2).
- Before G3: N6 wording (human steps), N4 (summary_grains).
- Before G4: N3 (DB free-text retrieval), generic "why" algorithm spec, mock-intranet injection page, N7, N8.
- Any time: N9, N10, N12, N14, config tiers, backup defaults and restore drill, config and state `schema_version`, per-user sessions, faithfulness judge cost, Arabic glossary review, data-protection note, commit the consistency script.

After the blocking list is applied and `check_kit` (my config script) still passes, I would mark STAMP-READY. No re-audit beyond a grep of the ten items is needed.
