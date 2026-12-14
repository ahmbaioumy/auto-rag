# WO-K2 — Frozen scope v2: core design contracts before G1 (Tier-F: data, ACL, security)

Kit I = C:\Users\lenovo\Desktop\Auto_RAG\AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\CX_Knowledge_Assistant_Build_Kit\
Binding inputs: docs/KIT_USAGE_POLICY.md (build only from ALLOWED/RESTRICTED-with-condition files), docs/REUSE_MAP.md (D-REUSE-01..05), docs/PRODUCT_GAPS_2026-12-14.md (B1–B3, M1–M11, N1), docs/OWNER_DECISIONS.md (P1–P4, Q01–Q28, OWN-01..09), docs/AI_TEAM_ROLE_SHEET.md.

## Value
The builder core cannot be built safely until three contracts exist (product review blockers B1–B3). This work order writes them as testable specifications that reuse the pinned open-source components. It writes no product code.
- Measurable target: every B1–B3 item and M1–M11 item has either (a) a contract section with acceptance tests (positive and negative, written as test IDs and expected results) or (b) an explicit deferral to a named later gate, with a reason. 100% coverage, verified by a traceability table.
- Baseline: 0 of 3 blockers have contracts.
- NO_BUILD: if a contract would need a component outside REUSE_MAP or contradict a binding decision, stop and report.

## Deliverables (docs only)
1. docs/contracts/SEMANTIC_CONTRACT.md (B1, M1, M2, M3, M4, M7, M8): typed metric/dimension/entity registry schema (extend dbt-semantic-interfaces + Pydantic, D-REUSE), typed query-plan IR and formula AST (operators, units, grain, additivity classes stock/flow/ratio/avg with precedence, temporal/null/zero rules), SQLGlot render + single-SELECT guard, inference statistics (inclusion dependency via datasketch + exact anti-join verification, chance-overlap test, calibrated confidence with missing-evidence behaviour), P2-safe join rules (surrogate keys and cycles = corroboration-needed, not excluded), generic "why" decomposition contract (generalise the WFM driver identity: multiplicative log-additive terms, baseline selection, materiality, L1/L2 caps), claim-binding verifier (claim → metric, value, unit, filters, period, rows, citation span; refuse on mismatch), DB free-text decision (default: exclude DB free-text from retrieval until an ACL-scoped corpus exception is approved).
2. docs/contracts/ACCESS_CONTRACT.md (B2, M6, M10): principal/role/group model, resource types (source, table, column, row predicate, document, folder), actions, policy evaluation with default deny and role composition, ACL epoch and authoritative version, revoke/delete revalidation per connector capability (fail closed when unavailable), local user/role lifecycle (create, disable, reset, sessions with itsdangerous, lockout, PBKDF2 600k), admin screens list, audit events. Cache keys bind principal + acl_epoch + source_watermark.
3. docs/contracts/PUBLICATION_CONTRACT.md (B3, M5, M11): staged generation directories, single commit pointer, reader pinning, crash recovery, migrations across registry/FTS5/LanceDB, revocation state outside rollback; refresh job lifecycle (APScheduler in-app + per-user Windows Task Scheduler, D-REUSE-05): job/run/checkpoint persistence, locking, retries, catch-up, sleep/logout/restart; backup/restore drill; P4 per-stage exit criteria template.
4. docs/contracts/ENFORCEMENT.md: how kit files and skills are enforced during the build — (a) every work-order brief has fields "kit sources used" (paths, ALLOWED only) and "skills required"; (b) worker report has "skills applied (steps + evidence)"; (c) auditor runs spec-to-code-compliance + differential-review and fails on unlisted sources, historical sources, skipped skills, or from-scratch code where REUSE_MAP had reuse; (d) planned automatic checks (requirement-tagged tests coverage report, dependency allow-list check vs REUSE_MAP, review-record fields skills_required/skills_applied/sources_used, Tier-S checker support per OWN-09); (e) runtime: app validates config schema + domain pack at start, fail closed.
5. docs/contracts/TRACEABILITY.md: table B1–B3, M1–M11, N1 → contract section → acceptance test IDs or deferral gate.
6. OPEN_ITEMS.md + both CONTEXT.md: pointers.

## Skills the worker must read and apply (report steps applied)
Kit: semantic-layer, semantic-query-planner, generic-core-boundary, knowledge-lifecycle, security-baseline, sqlserver-readonly, rag-pipeline, config-first, prd-guardian. Installed (C:\Users\lenovo\Desktop\Auto_RAG\.claude\skills): spec-to-code-compliance, property-based-testing, python-background-jobs, hybrid-search-implementation, llm-evaluation.

## Constraints
Docs only. No code, config, tests, DB, goldens, MANIFEST/ZIP/INDEX. Backup first to C:\Users\lenovo\Desktop\Auto_RAG\_backup_before_K2\. Never run build_golden.py, run_core_harness.py, build_v64_bundle.py. No network.

## Team (Tier-F)
Panel: A technical/reuse (Gemini Neon), B security/offline + value (GPT Sol). Worker: Gemini Hydrogen. Post: GPT Sol audit + Claude-family audit (agy Sonnet → claude-alt → main Sonnet last resort) → GPT Astra challenge → PM.


## v2 amendments (2026-12-14) — ALL required changes from panel A (Gemini Neon, approve_with_changes) and panel B (GPT Sol, reject) on v1 (6eabc851…) are now IN SCOPE, verbatim below. They supersede v1 where they conflict.
PM rulings: (1) Tier-F team = 3-reviewer committee (technical_reuse Gemini Neon, security_offline GPT Sol, value = DeepSeek-free or GPT Astra if limited) → one worker (Gemini Hydrogen) → validator (GPT Luna, isolated re-run of all acceptance checks) → auditors GPT Sol + Claude-family → challenger GPT Astra (or agy Opus) → client_proxy (Gemini Neon, simulated) → end_user_advocate N/A except ACCESS_CONTRACT admin screens (Gemini Neon) → area_manager → PM last. (2) Sources rule = ALLOWED, or RESTRICTED with its condition satisfied; HISTORICAL never. (3) Add deliverable 7: docs/contracts/OFFLINE_RUNTIME_CONTRACT.md for M9 + N1. (4) Pre-G1 closure is mandatory for B1–B3 and every design gap; later gates may only hold EXECUTION evidence, never a missing contract.

### Panel A required changes
REQUIRED CHANGES (must be in scope before build)
1. **Fix Tier-F Q28 team & review chain (`WO-K2-scope.md:1,26-27`):** Expand pre-work committee from 2 to **3 independent reviewers** (`technical_reuse`, `security_offline`, `value`) per Tier-F rules, and include **`validator`**, **`client_proxy`**, **`area_manager`** (plus `end_user_advocate` or explicit non-UI N/A) in the post-work chain so `tools/check_review_record.py` `FINAL_STEPS` can pass.
2. **Fix `ENFORCEMENT.md` source rule (`WO-K2-scope.md:16`):** Change `(paths, ALLOWED only)` to **`ALLOWED` or `RESTRICTED` with stated condition satisfied** (forbidding `HISTORICAL/SUPERSEDED` as requirements) to match `KIT_USAGE_POLICY.md:16-18` and `WO-K2-scope.md:4`.
3. **Assign `M9` and `N1` explicitly (`WO-K2-scope.md:8,13-17`):** Add **`M9`** (offline artifact/driver manifest per D-REUSE-01/02 + Runtime Network Egress Guard / native-child-process egress denial) and **`N1`** (inert historical P1/P3 defaults + startup P1/P3 validation) to `ENFORCEMENT.md` (or a dedicated runtime-boundary section) with acceptance test IDs, and include `N1` in the line-8 measurable target.
4. **Add missing required kit skills (`WO-K2-scope.md:21`):** Add `diagnosis-engine`, `work-protocol`, `domain-pack-contract`, `core-reuse-benchmark`, and (for M9) `desktop-cross-platform`.
5. **Close technical contract omissions in Deliverables 1–3 (`WO-K2-scope.md:13-15`):**
   - `SEMANTIC_CONTRACT.md`: add M1 graph-optimization objective & D24 calibration artifacts; broaden M4 generic "why" beyond multiplicative log-additive to cover additive + ratio/mix + zero/negative guards (respecting D18 Shapley deferral) with non-WFM diagnosis & M2 role-playing-dimension test vectors; specify dimension-specific M3 additivity; add M7 verifier timeout/fail-closed refusal, number-leak guard + D26 contact-data exclusion, expanded CTE/view SQLGlot check, and Mixed-Source Router / deterministic metric resolution.
   - `ACCESS_CONTRACT.md`: add M10 bootstrap flow, user delete, role edit/delete dependencies, last-admin protection, D13 min-length 12 & `sql_table` exclusion, policy preview; add pre-retrieval ACL enforcement before FTS5/LanceDB/RRF/cache/LLM/export, D26 sensitive-column classes, `keyring 25.7.0`/DPAPI fail-closed & non-interactive task access, and `structlog 26.1.0` + append-only SQLite audit table.
   - `PUBLICATION_CONTRACT.md`: include versioned semantic files in atomic generations, `Alembic` migrations, D-REUSE-03 FTS5-first / G6-gated LanceDB phasing, M5/G5 cancellation, complete-snapshot delete reconciliation, no-prune-on-partial-read, watermark-after-commit invariant, and M11/P4 template fields (users, topology/always-on deferral, capacity, support, owner-TBD exit criteria).
6. **Pin exact paths/citations (`WO-K2-scope.md:13,18`):** Replace unnumbered `D-REUSE` with `REUSE_MAP.md §1`, and specify `docs/OPEN_ITEMS.md`, `CONTEXT.md`, and `../CONTEXT.md`.

### Panel B required changes
REQUIRED CHANGES (must be in scope before build)

1. Assign M9 to an offline/security contract deliverable. Require the artifact/driver manifest, hashes, separate model licences, local asset paths, secrets-vault failure behavior, network enforcement boundary, and native-child-process egress acceptance cases. Specify design outputs now and runtime proof gates later.
2. Expand ACCESS_CONTRACT to require enforcement before SQL, FTS5/vector retrieval, fusion, cache, LLM context, and export. Require adversarial tests for cross-principal isolation, role changes, in-flight revocation, deletion, unavailable authority, and rollback.
3. Enumerate the complete M10 lifecycle: secure bootstrap, reset/unlock, disable/delete, role edit/delete dependencies, last-admin protection, session expiry/invalidation, password policy, and local storage constraints.
4. Make pre-G1 contract closure mandatory for B1–B3 and the specified design gaps. Permit later execution evidence, but do not allow the traceability table to substitute unrestricted deferrals for missing contracts.
5. Complete publication/refresh acceptance: cancellation, per-source maximum age and stale refusal, logged-out credential access, restore without resurrecting revoked permissions, and P4 users/topology/capacity/support/owner acceptance requirements.
6. Correct the Tier-F review sequence and role-specific skills. Add the missing contract-design requirements for M1/M4/M7/N1 described below.
