# WO-G2-DISC — PM Start Stamp

- PM: Opus (G2 manager), 2026-12-15. Top-PM approval under the owner delegation (verbatim): "i will not be available for the next 8hrs u must push and approve till i resume tomrrow i am delegating you instead of me till morning don't stop the work or delay it keep moving". Top PM: "v3 is the last plan-review round. If the challenger finds no BLOCKER, stamp v3 and start building."
- Plan: `PROJECT_HQ/WORK_ORDERS/WO-G2-DISC-plan-v3.md`, SHA-256 `bb6d10b02aa79c101ceeb6caa76c916918fa4bbdae8d14848ae1c0fc30f9dac0` (frozen; changes need a new version and a new stamp).
- Owner authority (verbatim): "yes plan G2"; "keep in your mind no real company data or server data those are dump if data requested u must creat a dump sample data and u can use my PC server as u want it doesn't contains anything all are dummy this is my personal PC".
- Tier: F (SQL/data, privacy masking, gate exit).
- Review: plan challenge round 1 FAIL (15 findings, all accepted → v2), round 2 FAIL (items 1, 2, 9 partly + N1 → v3), round 3 PASS (no blocker, no major). Challenger: main-account Claude Sonnet, read-only, under the emergency same-family rule. Every other-family seat was limited, blocked or broken per `quota.mjs` at 2026-12-15T20:07Z: agy Gemini until 12-21, agy Claude until 12-17, GPT weekly at 39%, OpenCode Go until 12-26, OpenCode free crashing with "no such column: project_id", claude-alt until 20:30Z. The plan author (Opus) is a different model. RUN REQUESTS RR1/RR2 were run by a Sonnet worker and passed.
- Must-fix in the build (round 3 minors, binding):
  - M1 (B1): the opaque-id exemption for PK/FK/join candidates is evaluated after the sensitivity pass, and the masker still covers such values whenever `privacy.mask_customer_data` is on.
  - M2 (B4): Tier-F auditors read the `SqliteCatalogReader` guard bypass as a focus item, and a test covers a table name containing a quote (PRAGMA argument quoting).
  - M3 (A10/B5): the key count is 8 new keys everywhere: docs ("N settings (M locked)"), check_kit and test_config.
- Approved to start: S1 (fixture: SQLite builder + answer key; SQL Server `AutoRAG_G2_Discovery` setup/teardown scripts and the setup run as the owner's normal Windows login, never elevated), then S2, S3 and S4 in order, each after its own audit PASS.
- Reserved (PM review first): S5 live proof run, S6 push (top-PM approval line), S7 docs, exit.
- Gate rules:
  - Product stays read-only toward sources.
  - Writes go only to the new dummy DB `AutoRAG_G2_Discovery` and only through the S1 setup script.
  - No company or non-synthetic source (OWNER-SQL-02 lock stays).
  - No password in chat, the repo, logs or briefs.
  - No new dependency.
  - No push before S6.
  - Any step that needs elevation is parked.

## PM rulings (S1 audit r1)
- R1 (M1): plan A8/D9(d) "two paths -> ambiguous" means competing paths over the same FK column set, per SEMANTIC_CONTRACT.md:185 and FIXTURES.md:124. Role-playing FKs on distinct column sets are verified-proof with a role_playing flag. The kit contract wins over the plan wording.
- R2 (M2): candidate_rules in both answer keys: the parent side is a declared PK/unique constraint OR a data-inferred unique column set (contract section 4:169); view columns are NOT candidate sources, view SQL joins are evidence only; label limits combine by taking the minimum. Every pair these rules generate is listed with its one exact label (item_link pairs included), so nothing a correct S3 produces is unlisted.
- R3 (m7): the second SQLite schema is test-only; there is no admin key. S2's reader enumerates schemas from PRAGMA database_list and test code does the ATTACH.

## PM rulings (S1 audit r2)
- R4 (replaces the "unlisted_pairs: none" part of R2): the answer key gives an exact label ONLY for the designed pairs (every named case in the plan/brief, the item_link pairs, the zone/hub text pair). For every other generated candidate the requirement is a property: its label must NOT be verified-proof and it must never be accepted; every designed decoy (chance-overlap, small domain, name-identical, code/code) stays at corroboration_needed or below. The full pair list and the copy-of-generator recheck are removed; designed pairs get hand-computed tests (inclusion, K, p written out in the test, no generator helpers).
- R5 (N1): text keys use the contract formula (SEMANTIC_CONTRACT.md:176): N = min(|alphabet|^L, 10^9) floored at K; alphabet = distinct characters observed across both columns; L = maximum value length. The zone/hub pair gets the label this produces (inferred).
- R6 (N2), written into candidate_rules (S3 implements exactly these): same-table pairs are not generated; a parent is a declared PK/unique or a data-unique column over its non-NULL values, type integer/bigint/text/char only (float/decimal/real/money are measures, never parents); type-incompatible pairs are not generated (overrides plan A8 "rejected" for that case); if child distinct > parent distinct then p = 1 and inclusion is computed as usual; competing paths are evaluated over declared FKs only, inferred edges never create ambiguous in G2.
- R7 (N5): ambiguous goes only on the edges that start from the shared source column set (route_fact.hub_id -> dim_hub and route_fact.hub_id -> hub_map); hub_map -> dim_hub keeps its own label (verified-proof when declared with 0 orphans).
- R8 (N3): defaults auto_build.max_candidate_pairs = 2000 and auto_build.max_discovery_queries = 5000, both in config_for_tests; the designed-pair checks assume no cut.
- N6/N7/N8: absent-name checks match whole identifiers only; the live INSERT includes every NOT NULL column and the test asserts errors 229 (insert/update) and 230 (denied column); renamed-variant mobile_num is detected by value.

## PM rulings (S2 audit r1)
- R10 (D4): tables without a primary key get no sample rows (the safer behaviour is kept, not the plan's "order by first columns"); only the message wording is corrected to say no samples are shown and why.
- R11 (B3): a view (or procedure) whose text names a hidden (users/excluded) table is listed by name only; its columns and text are withheld and the blind spot `built_on_hidden_table` is recorded (the hidden table is never named).
- R12 (config_loader.py): the g1/g0 config cache is accepted as an approved scope addition; its key is (resolved path, mtime_ns, size).

## PM rulings (S1 closure r3)
- R9 (X1): p = 1 when child distinct n > parent distinct K (SEMANTIC_CONTRACT.md:172, Stage 1 screens only pairs with n <= K). Rule text, generator code and tests all follow K (not N). Effect in the fixture: three undesigned generated pairs changed from `inferred` to `corroboration_needed` (hub_name -> zone_name, the reverse of the view pair, the reverse of hub_map -> dim_hub); no designed label changed.

## PM rulings (S3 audit r1)
- R13 (MAJOR-3): declared foreign keys come from catalog metadata, so they are always listed. A column hidden ONLY for `too_few_values` that sits in a declared PK/unique/FK constraint and is of integer type may be used in counts-only declared-FK checks (COUNT, COUNT DISTINCT, orphan counts). It is never used for MIN/MAX, N/p, distinct-value fetches or undeclared candidates. The name-pattern check is re-run first: a name match keeps the column fully hidden. The column stays hidden in the snapshot, with the flag `key_few_values`. SEM-JOIN-003 passes under default settings.
- R14 (m2): plan A8 "checks pass" wins: the domain-size and chance checks also apply to a view-SQL lift to verified-proof (contract :178 is read through A8). A lift also requires 0 orphans (m1).
- R15 (m4): known limit of the R12 config cache: an edit that keeps the file size and the timestamp unchanged can be missed. Accepted; no change.

## PM rulings (S4 audit r1)
- R17 (M1, m1, m4): "Questions for you" holds only what needs an owner answer: `question_labels = [ambiguous, inferred]`, ambiguous first. The list shows at most the admin setting `auto_build.max_exception_questions` (never a number in code); the rest sit in an expandable list titled with its count ("N more questions"). The audit question count, the blind-spot note and the summary use the same rule (`question_edges`). "Needs more evidence" and "not a match" are not repeated in Questions; both are closed expandable lists in Relationships, each with its own title and count (`MSG-REP-FOLD-<label>`). Every relationship appears exactly once in Relationships. The summary is one plain sentence about what needs an answer and what stays folded.
- R18 (m2 note): `pin`, `otp` and `cvv` join the locked floor of name tokens as WHOLE words only (`sensitive_floor.whole_name_tokens`), so `shipping` stays unflagged. This edit to the S2 detection code is allowed for this item only.
- m2 tests: per-cell checks for hidden columns (empty distinct/range cells, no sample column, no min/max/distinct/sample in the JSON); leak scan lowered to `mask_known_value_min_length`, whole-token match, skipping values that also occur in readable columns.
- m3: JSON is written compact. In the S3 code the per-relationship `relationship_label_items` blind spots are replaced by ONE blind spot per label with a count (allowed for this item only).
- m5: both texts are built before either file is written. m6: hidden-column notes say there is nothing to confirm; the duplicate no-primary-key note is merged; "cannot read" columns are counted apart from "private" ones. m7: the CLI failure message names a next step. m9: the escaping test covers views, procedures, relationship lines, status text and blind-spot locations.
- m8 (carried): plain table names and per-table confidence (PRD:210) go to the review screen (A12). R19 (carried): candidate noise from integer measure columns paired with IDs goes to the post-G2 list.

## PM rulings (S5-S8)
- R16 (note): R13 lets the S3 connector reach an all-hidden key table for counts only; record in stamp with S5 commit.
- R20: hidden fixture table names (app_users, ops_scratch) in proof evidence snapshots/teardown text are acceptable - synthetic fixture names, counts/checksums only, private repo evidence, not product output; product HTML/JSON verified clean.
- R21: fix, don't narrow - snapshot every sys.databases DB except tempdb (owner said all local DBs are dummy, read OK via owner SSPI login). Minors m1-m9,m11 fixed in same round; m10 (cite acab979) handled in exit stamp.
- R22: owner-DB names/table names + counts/checksums in g2_evidence all-DB snapshots are acceptable (owner: all local DBs dummy; private repo; no values).
- R23: fix M1 (JSON min/max leak), M2 (privacy floor gaps: tel/telephone/msisdn/contact_no tokens, float/Decimal numerics, 8-digit mobiles), M3 (non-comparable types kill table profile), M4 (route-cap silent + hidden-column FK conflicts) in one hardening step S8 before the exit stamp - each first confirmed by lower-model RR, then fixed with a regression test. Rationale: privacy and silent-promotion are gate criteria; cheap; avoids carrying a known product leak. Challenger minors m1-m6, m8 carried; m7 fixed in S8 docs.
- S8 outcome (worker note): M1-M4 confirmed by RR1-RR4 and fixed (see G2-S8 worker report). 8-digit mobile numbers: no value pattern was added, because it would also hide ordinary 8-digit ids; such columns are caught by name only (tel, telephone, msisdn, mobile, contact_no ...). Recorded limit.
- R24: links flagged route_search_stopped keep their declared label but must NOT be auto-accepted (accepted=False + listed in Questions under the R17 cap rules) — gate: ambiguity never silently promoted. Small add-on to S8 by same worker before audit.

## Carried after G2 (open)
- Settings page (G7).
- Product unlock of SQL Server loopback.
- MinHash/fuzzy scoring + calibration.
- Interactive review/accept UI, incl. plain table names + per-table confidence (PRD:210, m8).
- R19: candidate noise reduction (integer measure columns paired with IDs).
- R15: config-cache same-size/same-mtime limit.
- OWNER-SQL-02 (company-network TLS).
- `g1_config.yaml` engine internals: promote to settings or mark as internal before G7.
- Challenger m1: GUID / numeric / date key types are not checked for unlisted relationships; make the type families an admin setting (OWN-10).
- Challenger m2: a declared foreign key whose child column is all NULL, or whose column is missing from the scan, disappears from Relationships without a blind spot (R13 says declared links are always listed).
- Challenger m3: unique indexes that are not unique constraints are not treated as keys.
- Challenger m4: functions, synonyms and other object types beyond tables, views and procedures are not listed.
- Challenger m5: a view built on a view of a hidden table is not withheld, so the hidden table's column names can show (no values).
- Challenger m6: engine constants `value_check_rows`, `value_match_min_share` and the key types become admin settings.
- Challenger m8: the command-line tool accepts any SQLite path, including one on a network share, with no socket guard.
- S5 audit N1: a non-required database or table that is unreadable both before and after still passes the D9(f) check (it is only listed).
- S5 audit N4: views, procedures and other definitions in non-fixture databases are not checksummed.
- S8 limit: 8-digit mobile numbers have no value pattern (they look like ordinary ids); only the name words catch them.
- S8 audit minor 2: the route-stop warning is missing when every link in the group has a hidden column.
- S8 audit minor 3: hierarchyid and sql_variant are needlessly marked not comparable; xml-based user types are not caught.
- S8 audit minor 4: negative whole numbers and mob/mob_no are not caught.

## G2 EXIT STAMP (2026-12-16)
- **Decision: G2 CLOSED.** Approved by Opus PM ("Approved — Opus PM: G2 exit stamp; all steps accepted (S1–S8 audits PASS, result challenge EXIT OK + R23/R24 fixed), CI run 49752751433 green on ad9fd96."). Push approved by the owner via the top PM ("Once CI is green, push one more commit: the exit-stamp commit only, no force.").
- **Gate criteria (plan §6), all Met:**
  - D9 (a)–(g) PASS with quoted output: Met. Evidence: G2-EVIDENCE.md §4 (live proof, timestamp 2026-12-16T06:57:21Z), §6 (snapshots), §10b (S8 re-run PASS).
  - G2-EVIDENCE.md complete: Met. §1–§11.
  - Owner-readable report HTML in evidence: Met. G2-EVIDENCE.md §9.
  - No new dependency; kit check green: Met. §10b (556 tests OK, KIT_CHECK_OK per S7/S8 worker runs).
  - CI green on the pushed head: Met. run 49752751433 status=completed conclusion=success headSha=ad9fd9696d6c637038cf505e996ca579b5bd0ac0 url=https://github.com/ahmbaioumy/auto-rag/actions/runs/49752751433
  - Carried items listed: Met. See "Carried after G2 (open)" above.
- **Head:** ad9fd96. The live proof was last run on 753adb2; R24 (ad9fd96) only lowers acceptance of route-stopped links, which never fired in the evidence (S8 audit).
- **Reviews:** S1 audit PASS (r3), S2 PASS (r3), S3 PASS (r2), S4 PASS (r2), S5 PASS (r2), S7 PASS (r1), S8 PASS (r1). Result challenge: EXIT OK with conditions; conditions met (R23 fixed M1–M4 in S8, R24 added before the S8 audit).
- **Seats used:** claude-alt Opus as emergency same-family auditor and challenger; every other family was limited or blocked per quota.mjs.
- **Carried list:** see "Carried after G2 (open)" above (includes S8 audit minors 2–4).
- **OWNER-SQL-02 stays locked.**
