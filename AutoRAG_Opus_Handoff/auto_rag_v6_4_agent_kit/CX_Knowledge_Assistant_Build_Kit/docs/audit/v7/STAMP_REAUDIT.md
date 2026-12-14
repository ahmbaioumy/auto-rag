# STAMP RE-AUDIT: CX Knowledge Assistant Build Kit v5.6 (git HEAD 475fb9c = contents of file.zip)

Auditor: independent senior RAG auditor, 12 Dec 2026. No project file was modified; all checks ran on copies in /tmp/r8.

## Owner summary (plain English)
1. Verdict: STAMP-READY. All ten blocking fixes from the last audit (B1-B10) are really in the files, and I found nothing new that would mislead or stall the builder.
2. Every check I ran passes: settings files agree (185 settings, 8 locked), pack and Erlang checks pass, the probe output matches, and the test data rebuilds byte for byte. The zip is the same as the committed version.
3. The v5.6 edits introduced no real contradictions. The numbers (85% document recall, pooled calibration bound, one business-profile rule, the cache rule) agree everywhere I looked.
4. I found 7 small leftovers (a stale risk-table sentence in the PRD, who gets the business profile, the planted-problem count, and similar). None blocks the builder. I list them below with exact one-line fixes; please have them added to docs/OPEN_ITEMS.md as OI-26 to OI-32.
5. The builder knows what to do first: the builder-side G0 items, then G1, with measurable pass marks, and no pointer to old plans.

## Verdict: STAMP-READY

## B1-B10 (verified from files, not from CHANGELOG)
| # | Status | Evidence |
| --- | --- | --- |
| B1 weekly plan wording | CLOSED | CLAUDE.md:36 "name the gate (G0-G4), the scope row in SPIKE section 2 and the architecture section"; CLAUDE.md:102 "Work in gate order"; grep "weekly plan / week and part" finds nothing in CLAUDE, HANDOFF, README, SPIKE |
| B2 audit in reading list; ADR-003 precedence | CLOSED | HANDOFF_PROMPT.md:16 "ADR-003 wins over ADR-001 and ADR-002 ... docs/audit/ is history; do not follow it"; HANDOFF:11 history list |
| B3 open-items file | CLOSED | docs/OPEN_ITEMS.md (25 open rows, each with severity, decide-by gate, owner; 19 closed rows); linked from CLAUDE.md:9 and :102, HANDOFF:16, README:24 |
| B4 industry-first step in a gate; industry to pack; spike profile | CLOSED | D23 (OWNER_DECISIONS:48); SPIKE section 2 (line 46), section 3 profile paragraph (line 82), mark K (line 168), section 7 G2 row (line 204), section 8 K rows (lines 219-220); schema help of `knowledge.active_domain_pack` (line 126) and `business_profile` (line 129); KLS section 0b step 2; `spike.yaml` sets `none` with comment |
| B5 recall 85 vs 90; calibration per type vs pooled | CLOSED | schema line 201 default 85, default.yaml 183 = 85; EVALUATION:14 (85), :27; SPIKE:174 D1 85, :154 A2(b) pooled with consequence sentence; schema line 204 help pooled; architecture :151 and :280; no "90" recall anywhere in current docs (grep) |
| B6 W1 in E7; E11 with deferred tests | CLOSED | EVALUATION:17 "W1 is deferred"; :21 "Tests for S7, S13, S18, PS-xx and CP-02, CP-04, CP-08, CP-09 run when their feature is built ... Zero failures (of the tests that can run)" |
| B7 runtime promotion vs evaluation gate | CLOSED (one stale residue, see F1) | EVALUATION:35 scoped to gate runs, runtime = architecture 3.8 (D29); PRD:352 and :479 say the same |
| B8 approval sequence and record | CLOSED | D22 (OWNER_DECISIONS:47); SPIKE:7 status; README:73 step 5; architecture section 12 items marked "Approved (D22)"; SPIKE section 10 |
| B9 who writes harness and keys, key-agent brief | CLOSED | docs/KEY_AGENT_BRIEF.md (10 deliverables, never-share list, done-when); D25; SPIKE section 4 "Who does what" table (line 98 onward) and G0 row (line 202); HANDOFF:18 plan item (c) lists only builder-side items and says not to plan the key agent's work |
| B10 G1 item types | CLOSED | SPIKE scoring appendix "Item types scored at G1 (no model)" and G1 row (line 203): joins, grains, additivity, identities, stock levels, sample tables, sensitive columns; metric formulas from G2 |

## S1-S7
| Criterion | Result | Evidence |
| --- | --- | --- |
| S1 No contradiction among governing docs | PASS | Precedence chain identical in CLAUDE, OWNER_DECISIONS, SPIKE, README, HANDOFF, PRD box, ARCHITECTURE. v5.6 hunts below found only non-blocking residue (F1-F7). D1 (doc recall) = 85 in config, default, EVALUATION, SPIKE, D24. A2(b) pooled in SPIKE, EVALUATION, architecture, schema, skill. D26 two classes identical in CLAUDE rule 5, schema line 120, architecture :85, KLS :105, THREAT S19, PRD :137, SPIKE mark S, audit skill. Cache rule identical in schema line 166, PRD :285, THREAT S5. D27 checklist (architecture line 251) matches CLAUDE rule 3 (see F3). `none` vs empty is defined consistently in schema line 126, KLS 0b, SPIKE 3, spike.yaml |
| S2 Owner decisions closed or delegated | PASS | D1-D29 all present; D22 records the section 10 and architecture section 12 sign-off; D22-D29 are labelled architect decisions under D10, overrulable. No TBD or pending in current docs (only history rows and the mockup "provisional" note) |
| S3 100% local, no design hole | PASS | CLAUDE rule 1 now records the in-house LAN model (D22); ADR-003 records pymssql; OI-07 records the native-process / offline dependency check and OCR model listing (due G2); default `allowed_hosts` 127.0.0.1 only |
| S4 Earlier P0/P1 fixed or recorded | PASS | Previous S4 items 1-5 now OI-01, OI-02, C-11 (D27), C-08 (D28), OI-16. All prior N1-N14 are in OPEN_ITEMS as open or closed with a pointer, which I spot-checked in the files (C-04 four places, C-05 PRD :748, C-06 PRD :767-773, C-07 ARCHITECTURE C16 and ADR-001, C-09 contract :70, C-13 ADR-003:12) |
| S5 Checks pass when run | PASS | See commands |
| S6 Builder knows what to build first | PASS | HANDOFF item 4(c): builder-side G0 items (typed-query schema freeze, output contract and export command, CC_POC_DIRTY, spike profile, consistency script) then G1; G0 pass = items done, harness self-tests as required, hashes recorded; G1 pass = A1 F1 >= 0.80 dev / >= 0.70 held-out, A1-add = 0, all 7 databases, A5 scale test. No pointer to weekly plan, Phase 0, backlog or audit |
| S7 Open items recorded with decide-by gate | PASS | OPEN_ITEMS OI-01..OI-25: every row has gate and owner. Cross-check against the previous S7 list (config tiers, backups, schema_version, sessions, judge cost, mockup, Arabic glossary, data-protection note, mock-intranet injection, K-10, K-18, K-25, K-26, weak retail data, generic why, N1-N14, offline check, OCR): all present |

## Blocking findings
None.

## Non-blocking findings (add to docs/OPEN_ITEMS.md; none stops G0 or G1)
| ID | Where | Finding | Fix | Suggested gate |
| --- | --- | --- | --- | --- |
| F1 | PRD.md:91 (risk row 6) | "A new version goes live only if every evaluation gate passes" repeats the pre-D29 rule. PRD:352 and :479 and EVALUATION:35 are correct, and the PRD ranks below the architecture, but a builder reading the risk table could build a runtime gate that needs golden sets | Replace with "goes live only if the publish gate passes (architecture 3.8)" | G3 |
| F2 | SPIKE section 3 (non-CC row: "one planted problem for the why mark") vs section 4 ("one planted problem per held-out database") and mark W ("on each held-out database") vs KEY_AGENT_BRIEF item 1 (planted problem only in the non-CC database) | The number of databases with a planted problem is stated two ways. Affects the key agent and mark W (G4) only | Lead decides: one (non-CC) or all three; make section 3, section 4, W and the brief say the same | G1 (before the key agent builds the held-out databases) |
| F3 | CLAUDE.md rule 12 "This is the one required admin step" vs architecture setup checklist (business profile, connection, model are also required) | Rule 12 means "the one required step that blocks chat", as architecture section 0 item 6 says exactly. Loose wording at the highest precedence | Reword to "the one setup step that blocks chat" | Any time |
| F4 | Business profile delivery | SPIKE and D23 say the key agent writes a fixed profile per database and the builder never edits it; nothing says how the builder's dev runs and the harness's held-out runs receive it (a profile file in the workspace for dev databases, harness-supplied for held-out). Not needed for G1 (no model); needed for G2 | Add one sentence to SPIKE section 4 output contract or the key-agent brief: where the profile file lives for dev runs and that the harness injects it for held-out runs | G2 |
| F5 | `none` semantics | With `active_domain_pack: none` and `model_knowledge_probe: true` (default), does step 3 still draft a model file for a CC database? Mark K(a) compares "pack" vs `none`, so the answer changes what is measured. OI-08 only asks if `none` is "enough" | Extend OI-08: state that under `none` the probe still runs (or does not) in the main arm and in K(a) | G2 |
| F6 | Who confirms the builder's plan | SPIKE:7 "the lead confirms it", README:73 and HANDOFF "waits for your go / my approval" (owner). Same chat, two readers | Say "the owner or the lead architect confirms" | Any time |
| F7 | Cosmetic | KLS:218 "A1-A3" (A3 no longer exists); EVALUATION E11 note names CP-02 but the list names CP-04, 05, 08, 09; G0 row lists "spike profile" as a builder item though `config/profiles/spike.yaml` exists (the item is to confirm its keys); OI-09 / C-01 builder test "contact data in results at G2" is only in the closed row C-01 | Tidy wording; add the C-01 follow-up test as an open row | Any time |

Design remarks carried over from the previous audit are unchanged: feasibility evidence is one synthetic dataset; 185 settings, 21 skills and about 43k words of spec with zero product code is the main execution risk; mitigation is to build only G0 and G1 scope and run the consistency script at each gate.

## Commands run (key results)
- Zip vs HEAD: `unzip file.zip` and `git archive HEAD`: `diff -rq` shows only the zip's `.git` folder differs; zip `.git` HEAD = 475fb9c, same as the repo, status clean.
- YAML: `python3 -I` `yaml.safe_load` on all 12 `*.yaml`: all parse.
- Config: `python3 -I /home/claude/audit_v7/cfgcheck.py /tmp/r8/work`: schema 185 keys, default.yaml 185 keys, 0 missing, 0 mismatches, enum defaults allowed; `poc_test.yaml` 10 keys and `spike.yaml` 5 keys valid (enum `none` accepted as a free string); the only "MISSING" hit is `knowledge.business_profile.industry`, a sub-field of the `business_profile` type (not a key). Locked keys counted in the schema: 8 (README, PRD say 8, 185).
- Counts: 185 settings, 8 locked, 21 skills, 20 CLAUDE.md rules/protocol items match README:43, PRD:685, CHANGELOG, OPEN_ITEMS OI-01. Pack: 180 KPIs, 234 fields, 166 glossary terms, 36 validation rules, 15 driver chains, 20 benchmarks.
- `python3 -I domain/packs/contact_center_wfm/tools/validate_pack.py .../definitions.yaml`: "PASS: all checks passed" (informational warning on 16 unused measure fields).
- `python3 -I .../check_erlang.py`: "OVERALL: ALL PASS".
- `python3 -I poc/feasibility/auto_discovery_probe.py <variant sqlite> <retail sqlite>` vs `probe_output.txt`: identical except the timing line ("elapsed 2.2s" vs "2.3s").
- Generators in a temp copy of the repo (`generate_poc_data.py`, `build_golden.py`, `make_variant.py`, `make_retail_minimal.py`): `git status --short` empty, so every tracked SQL, sqlite, golden file reproduces byte for byte.
- Greps (current docs only, history excluded): "weekly plan", "S1-S18", "Phase 1 bake", "Opus", "TBD", "D1-D21": no hits; recall "90": none; "every evaluation gate": only PRD:91 (F1).
