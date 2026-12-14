# 07 - Final Verdict (audit v6)

**For the owner, in plain English (5 lines):**
1. Verdict: **APPROVED WITH CONDITIONS.** The goal and the design are sound and the safety thinking is strong. You may continue, but only after fixing 2 blockers and 14 high-priority items in the documents.
2. There is still no program. What exists (data, answers, maths, scripts) is trustworthy; what is promised (automatic build, any industry, speed on a Mac mini) is unproven.
3. The test plan could be passed for the wrong reasons; tighten it before running it, and test the test with three fake systems.
4. "Automatic" is true for the build step; setup still needs about eight inputs. Say so.
5. Your decisions are listed at the end; the most important are hardware (buy after testing), login method, and accepting a staged plan of about 16-20 weeks.

---

## 1. Verdict

**APPROVED WITH CONDITIONS: proceed to Phase 0 of the revised roadmap (06) only after conditions C1-C8 below are met. The full product build is not approved; it is re-planned from the spike gates.** This is not REJECTED because the fundamental architecture matches the owner's goal and no fundamental change is needed; it is not APPROVED because two defects (P0) and fourteen high items (P1) can make the central claims, "no wrong number" and "works on any industry", false or unprovable.

## 2. Conditions (all must be met before spike coding)

| # | Condition | Evidence required |
| --- | --- | --- |
| C1 | P0-1 applied: held-out firewall, 2-cycle cap, key cross-validation, harness self-test with 3 dummies, dev keys moved out of the builder workspace | Diff + owner sign-off line; hashes in `docs/worklog.md` |
| C2 | P0-2 applied: "Structurally verified" tier, semantic corroboration rule, sample => accepted only, new keys, planted-coincidence fixtures | Diff; config script 0 mismatches |
| C3 | P1-1, P1-12, P1-13: local users default; setup checklist; missing safety keys | Diff; script output |
| C4 | P1-2, P1-3, P1-4, P1-5, P1-6: spike scope and marks corrected | Diff of SPIKE §2, §3, §5, appendix |
| C5 | P1-7, P1-8: load/scale controls and bake-off with MoE and MLX; hardware purchase deferred | Diff; bake-off plan |
| C6 | P1-9, P1-14: claim wording; staged gates G0-G3 replace the single 10-week block | Revised §7 |
| C7 | P1-10, P1-11: threat entries S21, S22 and fixtures | THREAT_MODEL diff |
| C8 | P2-1..P2-5 stale-text fixes; consistency script added at each gate | Script output in worklog |

After C1-C8 a short re-check (grep and script, no new review) is enough to release Phase 0.

## 3. Evidence for the verdict

- No product code: `find` lists only 6 `.py` files, all under `poc/`; no `engine/`, `desktop/`, `tests/`, `pyproject`, CI. Worklog and UAT results have 0 rows. [PROVEN]
- Probe re-run identical (2.7 s). [PROVEN]
- Generators deterministic and reproduce committed outputs byte for byte in two temp copies. [PROVEN]
- 26 reference queries on both SQLite DBs match the golden values (3 apparent diffs are CSV truncation of ordered lists); W1 (IVR 18 Nov: 34.8%, 954 errors) reproduced from the mock intranet over HTTP. [PROVEN]
- Planner traps, Erlang C vectors and decomposition reproduced. [PROVEN]
- Config consistent (154/8 locked/profiles valid) but 3 doc-referenced keys missing from the schema (`diagnosis.checks`, `diagnosis.materiality`, `documents.folder_scopes`) and 12 design-required keys absent. [PROVEN]
- Doc drift: PRD:653 "117 settings", PRD:649 "16 categories"; ARCHITECTURE C4/C5; COMPANY_PROFILE_SPEC:32. [PROVEN]
- Local-model latency and Mac mini budget: external numbers plus arithmetic. [ASSUMED]

## 4. Is the Auto-Builder genuinely automatic? "Any industry"? Is the spike measurable?

- Automatic: the build pipeline yes (planned); the product no (eight setup inputs, definitions as labelled assumptions, links the data cannot show).
- Any industry: supportable, not provable by 3 held-out DBs. Use "validated on N databases from M industries".
- Spike: measurable in design (hard marks are crisp), but not yet ungameable (P0-1, P1-4, P1-5) and not yet realistic for one non-technical owner in 10 weeks (P1-14).

## 5. Commands I ran (key results)

| Command | Result |
| --- | --- |
| `git log --oneline`; `git status --short` (before and after) | 2 commits (`be89cf9`, `a5488c3`); working tree clean after all runs |
| `find . -name "*.py"` etc. | 6 scripts under `poc/`; no engine/desktop/tests |
| `python3 -I poc/feasibility/auto_discovery_probe.py poc/database/cc_poc_variant_reference.sqlite poc/retail_minimal/retail_minimal.sqlite` (2.7 s) vs `probe_output.txt` | Identical except timing line; 6 joins, identities, backlog stock level as claimed; level measures and samples missed |
| 4 generators run twice in two temp copies (`/tmp/aud1`, `/tmp/aud2`); `make_variant.py` needs plain `python3` (fails with `-I`, import of sibling module) | SHA-256 of all 11 outputs: run1 == run2 == committed |
| `/tmp/runref.py` (reference SQL vs `golden_questions.csv` `reference_result`) on `cc_poc_reference.sqlite` and `cc_poc_variant_reference.sqlite` | 26 blocks, 23 exact, 3 prefix-only (G09, G19, G22: CSV shows first 5 rows); 0 numeric mismatches |
| SQL checks | SL variants 61.2/64.4/73.1/68.0 and abandon 16.2/11.9 reproduced; backlog 19-26 Nov: summed 13,702, last 2,884; REQ_FTE Prestige 26 Nov: sum 420, avg 8.75; fan-out data present; agent-day identity within +-1 s on 2,467 present rows (1,708 exact); retail R1 183.77, R2 151.13, mean-of-store-ratios 148.15 |
| Erlang C implementation and decomposition recompute | 21/60/8 agents; SL 82.63/92.27/89.52; P1-P3 within 0.001 of SPEC |
| `/tmp/cfgcheck.py` | 154 keys, 8 locked, default == schema, profiles valid, 52 doc-referenced keys, 3 missing, group counts as README |
| Wilson arithmetic | n=35 flawless for 0.90; n=53 with one error |
| mock intranet started on 127.0.0.1:8080 in a temp copy; curl login + CSV | 302 on login; CSV row 2026-11-18: 34.8, 954 |
| Web search/fetch | hardware-corner.net Mac mini M4 Pro numbers and price |

## 6. Decisions the owner must make

| # | Decision | My recommendation |
| --- | --- | --- |
| D1 | Accept the reworded claim: "zero-step build; setup checklist; validated on N databases" | Yes |
| D2 | Login: app-owned users by default (users table and AD optional) | Yes |
| D3 | Staged plan G0-G3 with kill tests instead of one 10-week block; accept 16-20 weeks | Yes |
| D4 | Buy hardware after the bake-off; budget Windows host for SQL Server; verify Apple UAE price | Yes |
| D5 | Add a messy/wide held-out database and a later shadow build on the real schema | Yes |
| D6 | Who may write to `documents.authoritative_folder` (IT-controlled) | IT-controlled, 2 named people |
| D7 | Ratings: signal only, no automatic promotion to examples | Yes |
| D8 | Arabic questions in scope for v1 or Arabic data only | Decide; I suggest data + document search first |
| D9 | Customer-data masking in production | On |
| D10 | Deferred list in ARCH §12 item 7 (web path recording, signing, plugin sandbox, uploads, Shapley) | Accept; also defer HMAC/Ed25519 and purity-AST scanner |
| D11 | Fallback generated-SQL stays off | Yes |
| D12 | Dedicated read-only service accounts for DB and web | Yes |

## 7. Gatekeeper commitment

I will review: the C1-C8 diff before Phase 0; the harness self-test result; the G1 kill-test report; the G2 and G3 reports; any change to the typed-query schema, trust tiers, planner rules or marks. I will approve only on executed evidence.
