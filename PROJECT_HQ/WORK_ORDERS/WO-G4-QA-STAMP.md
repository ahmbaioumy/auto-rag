# WO-G4-QA — PM Plan Stamp

- PM: Opus (G3-finish/G4/G5 PM session), 2026-12-21. Authority: owner agreed the full-project plan and the Lean bar (2026-12-21, via the top PM); owner standing approval for tech steps.
- Plan: `PROJECT_HQ/WORK_ORDERS/WO-G4-QA-plan-v2.md`, SHA-256 `98850e49f2c880a28d6a0b81ab163f32b1be4266a638468b8c485e8b59e8f370` (frozen; changes need a new version and a new stamp). v1 kept for history. Known typo: v2:11 "S2" means session `S-B` (no change in meaning).
- Tier: F (user-facing numbers, SQL, ACL/security, gate exit). Quality bar: Lean bar (`07_DECISIONS_LOG.md`, 2026-12-21).
- Review: plan author GPT Luna (`gpt-6-luna`). Plan challenge agy Neon (`gemini-4-neon-medium`, other family; agy Claude pool and claude-alt were limited): v1 BREAKS, 6 GATE-BLOCKING + 3 PLAN-IMPROVEMENT + 1 BACKLOG (`run-G4-planchal-b`). PM accepted findings 1–9 in full (`run-G4-plan-v2` brief). Verify-only re-check Neon (`run-G4-planverify`): HOLDS, F1–F10 CLOSED, 8 KPI IDs confirmed in the WFM pack with formula_variants, no new blocker.
- Scope highlights: live read-only T-SQL parity on the owner's local SQLEXPRESS dummy DB (AST floor kept); PolicyGate (default-deny, parent DENY, fail-safe row predicates, D26 column blocking, epoch-bound cache key, pre-query + pre-release ACL re-check); verifier bound to SEM-VER-005, SEM-LEAK-012, SEM-SWAP-021, SEM-VER-023, SEM-M8-018, SEM-LANG-024, CORE-MIX-01; kit strings MSG-SEM-01/02/03/05 added with `_backup_before_G4/` and `build_v64_bundle.py --check` only; 8 KPIs AHT, UTILISATION, CES, QA_SCORE, IVR_CONTAINMENT, ABSENTEEISM, ADHERENCE, RPC_RATE; sql_guard accepts N'' (exp.National) and needed CASTs (closes the G3 fail-closed refusal of non-ASCII metric filters); settings UI and loopback web app carried to G8.
- Rule A7: oracle-checked metric code is never built by GPT Luna (agy Hydrogen or claude-alt Sonnet). Never review own work. Result review = one other-family audit + one result challenge, tagged GATE-BLOCKING/BACKLOG, one fix round, verify-only re-check.
- Order with G5: G5 S0 freezes `G5-REFRESH-CONTRACT.md` + typed interface first; G4 S-A starts after that freeze; G4 reads/uses G5-owned modules only; strings/schema/config.py edits are sequenced.
- Gate rules: zero internet; bind 127.0.0.1; zero admin (`OWN-19`); test harness writes only to the local dummy SQLEXPRESS DBs, app connector read-only, never company data (`OWNER-SQL-02` stays carried); affected test modules locally, full suite on CI; never run build_golden.py, run_core_harness.py, build_v64_bundle.py (without --check).
- Approved to start: S-A after the G3 push and the G5 S0 contract freeze; then S-B.

## Oracle freeze (2026-12-22)

Sealed commit `0cc4780`, 51 questions. Hashes only; the files stay sealed.

| File | SHA-256 |
|---|---|
| questions.json | `15258f6a93a794a7ecdb0146ed1f841940b22a8186e78d70adfdaa92ba8a972f` |
| synthetic_rows.json | `6cef7be1abac7086a9859151b4e0e02ba4d3adc8aa6cc9497fe8f650ec250dd3` |
| oracle.json | `ebffcaff4962c848147372c85ff89a230a71f1f686a02d501d2adde8b11300c5` |
| traps.json | `f6a0f97831f013e4e7797843de2f43aa008238acad0195ab03c14752cf4c40ef` |
| oracle_manifest.json | `5480a98006a997c0653996a2455c06eb12e1a490eaf6bf46e1118ac42b526918` |
| COVERAGE.md | `a5dd37e19ec2541bc98aee1bd1ffbe452090013cf21e7702a09fca40e4385a66` |
| DERIVATION.md | `b93aaa4e5dd16ef5f8b44fac096e5cf689fefa785ece4e8b494eca5a9f072b13` |

## Builder input rule (Dr.RAG audit 12)

1. Product code receives only what the real app gets: question text, principal, pack, data rows, retrieved text, model draft. It never reads a question or fixture id, category, row id, or any verdict-like field from the builder pack (a field that states an outcome).
2. The engine itself computes grounded, authorized, accepted join and actual count from grants, the SQL plan, rows and sources.
3. A case that lacks the raw material to compute its outcome is reported as "NOT PROVEN END TO END" with the reason; its flag is not used.
4. No branch in product code for a fixture case (no id, category or name matching).
5. Tests may use the pack's question text and rows as inputs. They must not feed category or verdict fields into product code.

## After G5 merge (deferred from G4 FIX 1; needs g5-build merged first)

- Finding 3: route every answer through the G5 release path (`knowledge_refresh._release` + `item_gate.gate_out`) and remove `pg.release` / the local `pg.AnswerCache` from `answer_engine.AnswerEngine._answer`, so there is one release check and one cache.
- Finding 4: key the answer cache on the full G5 `CacheIdentity` (mode, approved_sources, mask_enabled, hidden_names_key) and make `_refusal` compare identities by equality, replacing the G4 stop-gap key (mask flag + hidden-names hash) in `_answer`.
- gate_in / MSG-PRV-01 wiring: run retrieved items through G5 `item_gate.gate_in`; items it empties (MSG-PRV-01) are left out and only counted in the audit row (`left_out`, BL-G5-14); drop the G4 `_unusable` stand-in once the real gate marks items.
- 2026-12-23 CLOSING CONDITION (top PM): G4 holds work by claude-alt Opus (fix1b), claude-alt Sonnet (fix2, first part of fix3 = run-G4-fix3/partial.patch) and GPT Luna (rest of fix3). Besides Sol, one reviewer from a family that built nothing (OpenCode Go qwen4-max or agy Gemini) must review before G4 closes. MSG-SEM-17 strict xfail is never counted as green; G4 cannot close with it.
- MERGE ENTRY CONDITION (G4+G6): the verifier exempts exactly the configured doc_retrieval.hidden_gap_marker text from the citation check (answer_verifier.py citation parsing), nothing else; otherwise every table answer is refused.
MERGE ENTRY CONDITION 2 (G4+G6, Dr.RAG audit 39): text_route.py:23 masks a whole passage as one string, so line breaks still match and "...120350\n2026..." would merge two table rows. At the merge G4 uses G6's row-by-row rule (_gate_section_text/_gate_table_line) as ONE shared function, also in answer_verifier.py:457 for table lines. End-to-end test: 120350/2026 and the list 120/350/4200 keep rows and cells with 0 hidden; a phone number in one cell and one wrapped in prose stay hidden.

## Top PM notes 2026-12-22 (stamp notes only, no plan edit)
- Oracle separation: separate sealed clone with its own `.git` (never fetched into the main repo until the final merge, hash checked there); the builder gets rows + questions + oracle hash only; the hidden oracle is run by a different model reporting pass/fail per question ID + failing category only; the oracle joins `g4-build` only at the end and the hash must equal the frozen one; no other job uses `g4` or `g4-oracle` as `--cd`; Neon blind recalc in a folder with rows/questions/definitions only. Forbidden places for the builder brief + post-build log grep (any hit = "not blind" -> top PM); blind-order check as in `07_DECISIONS_LOG.md`.
- Rule A7 note: agy Hydrogen handled the oracle files (seal chore), so it can no longer be G4's backup builder; the backup builder is agy Helium, which stays away from the oracle. Main Sonnet = A7 claude-alt Sonnet.
- Value-masking gate item: ONE shared masking function also used by G5 (hidden value in an answer -> MSG-PRV-01).
- FREEZE accepted (sealed commit `0cc4780`, 51 questions, hashes in `07_DECISIONS_LOG.md`); freeze rule, Dr.RAG audit 12 stamp items A-D + EXIT (three counts), all S-A gaps = EXIT items, new MSG ids MSG-SEM-07/08 (public texts): see `07_DECISIONS_LOG.md`. Persistent ACL store: one named owner (G4 or G9) to be written into this stamp before S-B. G4 kit step: approved by the owner on 22/12, including the 4 extra kit files (`default.yaml`, `PRD.md`, `OWNER_DECISIONS.md`, `02_STRUCTURE.md`); done as `07d8ca7` in the g4 branch. Kit step 2 (MSG-SEM-09 to 13, `language.en.yaml`) approved by the top PM on 22/12.
