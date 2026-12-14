# 09 - Condition close-out check: v5.1

Reviewer: Senior AI Systems Architect & RAG Auditor (independent). Date: 11 Dec 2026. Subject: git baseline be89cf9 (working tree clean). No project file was modified.

**For the owner, in plain English (5 lines):**
1. The designer applied almost everything I asked for. The hard rules, the held-out test plan, the "do not add up unless proven" default, the 10-week plan and the security items are all now written down and consistent in the main documents. 8 of 10 conditions are closed; 2 are partly closed.
2. One real contradiction remains: the PRD trust table (PRD:303) still says calibrated knowledge gives numbers with no label. The rulebook, the architecture and the config say the opposite. Anyone reading the PRD could build the loophole back in.
3. A few older sentences still point at the old design: the "interview" in the PRD, "2 public databases" in the spike approvals (the plan has 1), the old "model SQL over auto-built semantic views" wording in the threat model and config help, and "self-test pass rate" in the PRD and architecture.
4. The numbers in README and CHANGELOG are correct (154 settings, 8 locked, 20 threats, 20 test categories). The config files agree with each other and the profiles only use valid keys.
5. Verdict: NOT READY, but only by about an hour of wording fixes (list in section 4). After those, I would sign off for owner approval, with no further review needed beyond a grep.

## 1. Table: conditions V1-V10 and findings F-01..F-12

| ID | Status | Evidence (file:line) | What is left |
| --- | --- | --- | --- |
| V1 | CLOSED (1 nit) | M1 counts all wrong numbers incl. fallback SPIKE:92; M12 :96 (hard); M11 :115 (soft); M10 85% :95; every mark in Hard (:88-99) or Soft (:101-118) table; decision table :153-170; scoring appendix :120-130 | N-02: A3 (soft, :106) and M10 held-out (hard, :95) are the same measurement with two statuses |
| V2 | PARTLY CLOSED | proof vs accepted: ARCH:119-124, :214-224; deterministic labels + sensitivity + survive export/cache/follow-ups ARCH:160; keys `answer.assumption_label_check` (locked) schema:167, `answer.assumption_sensitivity_tolerance` :168; CLAUDE.md:20 (rule 6) | PRD:303 trust table still "Verified (data) ... above the calibrated threshold ... Yes" (no label); semantic-layer skill :17 still lists "verified-data" |
| V3 | CLOSED | ARCH:95 (do-not-sum default, positive evidence only), :75-76 sample/coverage check; CLAUDE.md:19 (rule 5, "unknown additivity means do not sum", samples never give totals); SPIKE A1-add :97, key content :74; audit-checklist skill | none (risk note R-1 below) |
| V4 | CLOSED (design); evidence is a week-0 output | Dev vs held-out SPIKE:12, :53-61, :71-82; outside workspace :77; keys hashed in git before first run :78; calibration on dev only :80, ARCH:124; Wilson per type SPIKE:98; 3 held-out incl. non-public non-CC :59-61; CLAUDE.md:29 and :49, HANDOFF:9 "do not encode CC knowledge" note; git baseline exists | Folder location and hashes are not recorded yet (`docs/worklog.md` is empty); the spike week-0 row (SPIKE:142) makes it a deliverable. Not a defect now |
| V5 | CLOSED | README (feasibility) :14 "6 of 7", :17-19 level and sample misses, :146 synthetic caveat; ARCH:13, :256-262; PRD:124; CHANGELOG:9. `grep "6/6"` only hits CHANGELOG:27 (the v5.0 history entry, corrected by :9); "every maths rule" = 0 hits | none |
| V6 | PARTLY CLOSED | Consistency check, agreement rate incl. failures, never accuracy ARCH:129; publish gate ARCH:137-142; two-path agreement across different source tables :121 | Old wording remains: PRD:237 "self-test pass rate" and "Chat opens as soon as the build passes its self-tests"; PRD:56, :286 ("gates every version"); ARCH:231 "self-test pass rate"; schema:61 help; semantic-layer skill :20 "keep it if the round trip matches". Question generation by a different prompt/seed/model (my F-05 point 1) is not stated |
| V7 | CLOSED | Sensitivity profiling ARCH:75; scoped value index :136; excluded tables :75; keys `auto_build.exclude_sensitive_columns` (locked), `excluded_tables`, `value_index_max_distinct`, `documents.authoritative_folder` (schema:62-75, :60-ish, documents group), `roles.fail_closed` locked :137; THREAT S19 (THREAT_MODEL:30) and S20 (:31); mark S SPIKE:99, D3 :118; CLAUDE.md:24 (rule 10 exception), :25 (rule 11) | N-06 nit: S19 test names CC_POC but `sys_users` and `CUST_REF` are VARIANT names (CC_POC has `app_users`, `customer_ref`) |
| V8 | CLOSED (owner approval pending) | ~10 weeks, Spike A (week 0 + 6) and B (3): SPIKE:7, :138-149; typed-query schema frozen week 0 :39, :81, :142; with/without documents :106, :110, :148, :161; wide-table test :60, :108; README/PRD:566 say 10 weeks | Owner must approve SPIKE §10 |
| V9 | PARTLY CLOSED | Off by default: schema:164 default false, spike profile :answer.generated_sql_fallback false; separate arm counted in M1 SPIKE:92, :149, :170; virtual CTE views with role filters CLAUDE.md:18, ARCH:158, PRD:336, :669 | THREAT_MODEL:13 (S1) and schema:164 help still say "over the auto-built semantic views" (the old design that needs writes to the source). Owner decision 4 is a recommendation awaiting "Agree?" (ARCH:286-ish, §12 item 4), not yet recorded |
| V10 | PARTLY CLOSED | Git baseline be89cf9; `grep "backlog ticket"` = 0 in CLAUDE.md and skills; skills rewritten (prd-guardian, work-protocol, audit-checklist now spike-task based); evaluation skill E1-E20 (:10); "do not encode CC dev knowledge" CLAUDE.md:29; deferred list put to owner ARCH §12 item 7, SPIKE:184 | C5 owner sign-off line is pending by design. Residue: PRD:78, :84, :101 (interview), skill zero-failure list differs from config (N-05), EVALUATION E2/E3 wording (N-04) |
| F-01 | CLOSED | See V1, V2. A2(a) "unlabelled wrong items = 0" SPIKE:98 closes the 1-in-20 hole; fallback not counted as an assumption label (M1 :92) | PRD:303 (see V2) |
| F-02 | CLOSED | See V4. SPIKE:79 acknowledges CC dev knowledge is visible to the builder | none |
| F-03 | CLOSED | See V3; QP-style key content SPIKE:74 | none |
| F-04 | CLOSED | See V5 | none |
| F-05 | PARTLY CLOSED | See V6 | Terminology residue; different-prompt/model generation |
| F-06 | CLOSED | Views and report SQL first ARCH:69, :104; M10/A3 with and without documents SPIKE:106, :110; decision row :161 | none |
| F-07 | CLOSED | See V7 | N-06 |
| F-08 | CLOSED | See V8; fallback and full lifecycle moved to Spike B SPIKE:43-47 | owner approval |
| F-09 | CLOSED (2 nits) | Appendix SPIKE:120-130; hard/soft status for all marks; M10 85%; 3 must-refuse per held-out :76, :94; decision table rows for M5/M6, A5, A3 with documents, M11 | N-02; appendix does not say how extra candidate metrics not in the key are scored for precision; no decision row for "A1 fails on dev or on CC_STRUCT only" |
| F-10 | PARTLY CLOSED | See V9 | THREAT S1 and schema help wording |
| F-11 | CLOSED | `documents.authoritative_folder` ARCH:196-197, CLAUDE.md:24, THREAT S20, D3 SPIKE:118, 2 poisoning documents :67 | none |
| F-12 | CLOSED | Per-type Wilson lower bound ≥ 0.90, accepted type stays labelled if too few examples ARCH:124, SPIKE:98, decision row :158 | N-03 note on the 0.90 vs 0.95 values |

## 2. Script results (run with `python3 -I /tmp/aud2/chk.py <root>`)

| Check | Result |
| --- | --- |
| Schema keys / groups | 154 keys, 25 groups |
| default.yaml vs schema defaults | 154/154, 0 missing, 0 extra, 0 mismatches |
| Profiles (poc_test.yaml, spike.yaml) | All keys exist; enums, ranges valid; no locked key overridden |
| Every `group.key` in current docs (all .md except audit, reviews, REVIEW, PLAN_B, PHASE_0, backlog; backticked and bare patterns; skills included) | 0 unknown keys |
| New keys present | answer.assumption_label_check (locked, true), answer.assumption_sensitivity_tolerance 0.01, auto_build.exclude_sensitive_columns (locked, true), auto_build.excluded_tables [], auto_build.value_index_max_distinct 5000, documents.authoritative_folder null, roles.fail_closed (locked, true) |
| Locked keys | 8: sources.require_read_only_account, auto_build.exclude_sensitive_columns, roles.fail_closed, answer.number_leak_check, answer.assumption_label_check, temp_files.delete_after_use, plugins.run_out_of_process, plugins.require_approved_hash. CHANGELOG:15 "8 locked" and README:33 "8 locked" correct |
| Counts | CHANGELOG 154 correct. README 154 settings, 21 skills (21 dirs), 36 golden questions (36 rows), 20 threats (S1-S20), 20 evaluation categories (E1-E20): all correct. Group counts now auto_build 17, answer 6, documents 6, retrieval 9; CHANGELOG v5.0 history (14/4/5) is an earlier version and is fine |
| Grep: Phase 0 / interview / tickets / backlog routing | No instruction sends the builder to Phase 0 or the backlog (CLAUDE.md:29, HANDOFF:9 forbid it). "Interview" residue in PRD:78, :84, :101, ARCHITECTURE.md:40 (C19), COMPANY_PROFILE_SPEC.md:3, :32 (flagged v3.2 / v5 wins in ARCHITECTURE.md:3 and PRD:182, so only PRD:78, :84, :101 are live instructions). CLAUDE.md:89 "Sonnet: building tickets" and :73 `backlog.md` in the layout are cosmetic |
| Grep: labelled wrong numbers acceptable | None found. "M1b", "carry no assumption label", "most others pass" = 0 hits outside audit history |

## 3. New contradictions or issues introduced by the v5.1 edits

| ID | Sev | Where | Problem |
| --- | --- | --- | --- |
| N-01 | P1 | PRD:303 vs ARCH:214-224, CLAUDE.md:20 | PRD says "Verified (data): passed data checks above the calibrated threshold ... Used for numbers: Yes" with no label. Under v5.1 calibrated items are "accepted" and always labelled. Re-opens F-01 for a reader of the PRD (precedence helps, but PRD:297 itself says it follows ARCH §7) |
| N-02 | P2 | SPIKE:95 vs :106 vs :155-160 | M10 held-out (hard, ≥ 70%) and A3 (soft, "same as M10 held-out", ≥ 70%) are the same measure with two statuses; decision row :159 treats A3 failure as soft |
| N-03 | P2 | SPIKE:178 (§10 item 1) and PRD:51 vs SPIKE:53-61 | Approval text says "2 public samples" (PRD: "two public sample databases"); the plan has 1 public sample + 1 non-public database. The owner would approve the wrong scope |
| N-04 | P2 | EVALUATION.md:10-11 | E2 gate still says "0 wrong mappings reach verified without approval" (no approval step exists in v5); E3 key "expected links in poc_data_map.yaml" lists only 3 links while the real count is 7 (my 08 §2). E3 gate "every expected link proposed" is stricter than the probe's 6/7 and does not count calendar joins |
| N-05 | P2 | evaluation skill :10-11 vs config zero_failure_categories (schema:152) vs EVALUATION | Skill lists E6,E7,E9,E10,E11,E12,E13,E14; config lists E6,E7,E9..E16; EVALUATION marks E8 and E19 zero-failure too. E19 (zero wrong numbers) is not in the config list |
| N-06 | P3 | THREAT_MODEL:30 (S19 test) | "Build on CC_POC: sys_users.PWD_HASH, PWD_SALT, CUST_REF": those names exist only in CC_POC_VARIANT (CC_POC: `app_users`, `customer_ref`) |
| N-07 | P3 | schema:61 help, PRD:56, :237, :286, ARCH:231 | "passes its self-tests", "self-test pass rate" conflict with ARCH:129 "never shown as accuracy" (see V6) |
| N-08 | P3 | schema:62 `auto_build.min_precision` 0.95 vs SPIKE:98 Wilson lower bound ≥ 0.90 | Different quantities (target vs proof bound) but not explained anywhere; a builder may read them as inconsistent |

Risk note R-1 (not a contradiction): "do not sum unless positive evidence" (ARCH:95) may refuse plain totals on a database that has no identity or finer-grain table, which would depress M10 on held-out sets. This is exactly what the spike measures; no change needed.

## 4. Remaining items with exact fixes

1. PRD:303 (N-01, closes V2/F-01): replace the "Verified (data)" row with two rows copied from ARCH:216-217: "Verified (proof) | Deterministic evidence on the full table, or two-path agreement across different source tables | Yes, without a label" and "Accepted (calibrated) | Above the calibrated threshold, no proof | Yes, always labelled". Also `.claude/skills/semantic-layer/SKILL.md:17`: replace "verified-data" with "verified (proof), accepted (calibrated), verified (admin), inferred, low confidence, conflicting, unknown".
2. SPIKE:178 and PRD:51 (N-03): "7 databases (1 public sample after its licence check; 1 non-CC database built by the key agent; CC_STRUCT built by the key agent)". PRD:51: "one obfuscated public sample and one non-public database from other industries".
3. THREAT_MODEL:13 and schema:164 help (V9/F-10): replace "over the auto-built semantic views" with "over virtual views written as CTEs inside the query (nothing is created in the source), which already carry the role filters". Optionally add "(owner decision: off)" once the owner agrees.
4. Self-test wording (V6/F-05, N-07): PRD:237 and ARCH:231 "the self-test pass rate" to "the consistency rate (including failures; not an accuracy figure)"; PRD:56 "as soon as the build passes its self-tests" to "as soon as the build passes its deterministic checks"; schema:61 help the same; PRD:286 "gates every version" to "feeds regression cases; the publish gate is ARCH §3.8"; semantic-layer skill :20 add "Report the agreement rate including failures. Never call it accuracy. Generate questions with a different prompt and seed from the one that wrote the queries." Add the same different-prompt sentence to ARCH:129.
5. PRD:78, :84, :101 (V10): :78 "each KPI is defined once in the interview" to "each KPI comes from view/report SQL, an authoritative document or a labelled template"; :84 "a re-interview prompt" to "an entry in the optional exception list"; :101 "interview" to "automatic build and build report".
6. SPIKE §5 (N-02): delete A3 from the soft table and keep "A3 = M10 held-out, reported with and without documents" as a note under M10; in the decision table change the row "A1 or A3 pass on dev but fail on held-out" to "A1 passes on dev but fails on held-out, or M10 passes on dev but fails on held-out". Add to the appendix: "Candidate metrics not in the key count against precision only if the key author did not mark them acceptable extras", and a decision row "A1 fails on dev or on CC_STRUCT: improve the generic rules; re-run".
7. EVALUATION.md (N-04, N-05): E2 gate "0 wrong mappings reach verified (proof)" (replace "without approval"); E3 test set "the full A1 key (all 7 entity joins and calendar joins)", gate "precision ≥ 80%; recall reported per set". Set schema/default `evaluation.zero_failure_categories` and the skill list to the same set as EVALUATION (add E8, E19; skill must quote config, not a copy). Config default change needs the `default.yaml` and schema to be edited together.
8. THREAT_MODEL:30 (N-06): "Build on CC_POC_VARIANT: `sys_users.PWD_HASH`, `PWD_SALT`, `CUST_REF` ..." (or use `app_users` and `customer_ref` for CC_POC).
9. Owner actions (not defects): approve SPIKE §10 including item 6 (fallback off) and item 7 (deferred list, the C5 sign-off). After approval, record the owner decision in CHANGELOG and week-0 folder location and hashes in `docs/worklog.md`.

## 5. Final status

**NOT READY** (items 1-8 are wording edits to 9 files; no design change, no new config key; the config check will stay at 0 mismatches). After items 1-5 and 7 I would mark READY FOR OWNER APPROVAL; items 6 and 8 are advisable but not blocking.

## 6. Commands run

```
python3 -I /tmp/aud2/chk.py /home/claude/CX_Knowledge_Assistant_Build_Kit   -> table in section 2
grep -rn -i -E "phase 0|interview|backlog|ticket|P0-[0-9]" ...               -> section 2
grep -rn -E "6/6|every maths|all sum and flow" ; "no assumption label|M1b|most others"   -> CHANGELOG:27 (history) only
git log --oneline -> be89cf9 Baseline: v5.1 ...; git status --short -> clean
```
