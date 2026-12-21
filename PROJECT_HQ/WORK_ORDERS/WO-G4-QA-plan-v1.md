# WO-G4-QA — QA answer routing and permitted evidence (plan v1)

Status: proposed plan; no implementation authorization implied. Gate: G4. Owner bar: lean gate exit, 2026-12-21. Base: current worktree after G3; builder records exact commit and dirty-tree state before edits. `R\` = `autorag\`; `K\` = `AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\CX_Knowledge_Assistant_Build_Kit\`.

## Plan Header

- **Tier:** Tier-F (gate exit, user-facing numbers, SQL, ACL/security and offline proof).
- **Kit sources (ALLOWED only):**
  - `K\docs\REUSE_MAP.md:1-20,45-50` — required reuse-first and must-write component decisions.
  - `K\docs\V6_2_GATES_G0_G10.md:11` — verbatim G4 exit criteria below.
  - `K\docs\SEMANTIC_QUERY_PLANNER.md:41,88` — planner and as-of routing requirements.
  - `K\docs\contracts\SEMANTIC_CONTRACT.md:81-108,147,259-277,419-433` — metric/additivity, authority resolution and existing G3 vectors.
  - `K\docs\contracts\ACCESS_CONTRACT.md:46-55,83,97,110` — authoritative ACL, pre-retrieval and cache boundary (worker confirms exact current lines before citing in implementation report).
  - `K\docs\contracts\TRACEABILITY.md` — permitted evidence and gate traceability; worker cites exact applicable lines in report.
  - `K\config\strings.en.yaml` (ALLOWED strings asset; worker records exact `MSG-SEM-05` line) — English-only refusal.
- **Skills:** none are authorized by this plan; implementation worker follows its separately approved build brief and reports only permitted process material. Do not read/invoke unlisted skills.
- **OWN-10 / OWN-19:** all operational knobs must use existing/new schema settings with full admin label, default, recommended, hover help and safe range; manual/glossary entries cover new user-visible features. Standard Windows user, `single_pc`, no IT/admin dependency.
- **P1/P2/OWN-16/17:** 100% offline runtime; generic core with WFM only as a pack; English questions only (`MSG-SEM-05`); `privacy.mask_customer_data` default ON and masked output evidence.
- **Rollback:** record a clean baseline and revert only the G4 commits in reverse order; restore any kit changes from the pre-edit backup. Never reset/overwrite unrelated working-tree work. No kit edit is expected; any approved kit edit first gets a complete `_backup_before_G4` copy.
- **Reviews:** exactly one gate-level independent audit and one result challenge, both from a family different from the builder. Findings tagged `GATE-BLOCKING` or `BACKLOG`. One fix round, then verify-only re-check. Maximum three review rounds per step. Gate review lane: independent family to `claude-alt Sonnet`; choose eligible `agy Hydrogen` for audit and a separate eligible family/model for challenge, with usage reading recorded before dispatch. PM judges; reviewer runs no commands.
- **Builder lane:** `claude-alt Sonnet` main; `agy Hydrogen` second. **GPT Luna is prohibited for oracle-checked metric implementation (A7).** One builder session may complete the whole vertical slice.
- **Reuse scout (OWN-23):** before each Big/risky step scout offline-capable open-source routing, SQL compilation, citation validation and ACL patterns. Suggestions only. Record project/version/commit, exact paths used, licence, transitive dependencies, offline vendoring and why reuse fits; PM approves before builder uses code. Prefer already pinned `sqlglot`, `pydantic`, stdlib and FTS5; no new dependency without full review, licence and offline-vendoring proof.

## Gate contract and boundary

Verbatim kit G4 row (`K\docs\V6_2_GATES_G0_G10.md:11`):

> G4 QA answers | Answers use the right path (metric/SQL, identifier, text, or mixed) and show permitted evidence. | **Owner:** `architecture-lead`. **Roles:** `business-domain-analyst`; `test-validator`; `independent-auditor`; `independent-challenger`; `client-proxy`; `area-manager` | Held-out positive and negative questions; exact numeric parity; citations/spans; abstention; ACL-before-ranking/cache. `CORE-LEX-01`, `CORE-VERIFY-01`; `CORE-MIX-01` planned. | Wrong grain, fabricated answer, permission leak, or no measurable task value.

**DONE means:** demonstrate the quoted routing and permitted-evidence behavior with synthetic held-out positive and negative questions; exact metric parity and correct identifiers/text/mixed answers; citations/spans; refusal/abstention; ACL enforced before retrieval/ranking/cache; no wrong numbers, privacy leaks or security holes; offline runtime; OWN-10 admin simplicity. Only these are gate-blocking. Everything else, including rare edge cases and polish, is logged in `PROJECT_HQ/BACKLOG.md` with owner and reason.

No real company data or SQL server use. No internet/runtime egress. No new user-facing experience beyond the tested local loopback vertical slice. Never run `build_golden.py`, `run_core_harness.py`, or `build_v64_bundle.py` except the latter with `--check`.

## Carried items disposition

- **Eight WFM KPIs and pack constants — IN G4.** Keep definitions/constants in the `contact_center_wfm` domain pack; prove each route, value and citation. Do not add WFM names/defaults to generic engine. Synthetic fixture and pack files only.
- **`SUM(int)` widening with typed columns — IN G4.** Compile with type-aware safe widening before aggregation and prove a total beyond 32-bit range against an independent hand/oracle expected value; refuse unsupported/unknown types. T-SQL compilation parity is required.
- **EXPLAIN parity (T-SQL) — IN G4.** Verify the generated parameterized T-SQL plan/EXPLAIN-equivalent representation and typed SQL against the equivalent SQLite synthetic case. No live SQL Server needed; literal/AST assertions include `N''`, cast types and parameter binding.
- **NL route (natural-language question → route) — IN G4.** Deterministic route selection from English questions to metric/SQL, identifier, text, mixed or refusal. Held-out lexical paraphrases must be authored before route implementation; no free-SQL fallback.
- **`month_key` — IN G4.** Treat it as a declared typed period key with half-open boundaries; prove month rollover, year rollover and requested period grouping in fixtures. Unknown/ambiguous period fails closed.

## Known failure classes (copy unchanged into each step brief)

Each S-step brief must reproduce this checklist verbatim and mark its owned property or sweep test in round 1:

- [ ] Unicode/encodings and names-as-data: hidden names must not leak via labels, filenames or HTML.
- [ ] T-SQL dialect: `N''` literals, `AVG` over `CAST DOUBLE`, `SUM(int)` overflow, CI collation, reserved words and dates.
- [ ] Fail-closed: refusal beats guess; unknown `latest` fails closed.
- [ ] Crash/rollback: use real killed processes.
- [ ] Non-vacuous tests: no empty lists; no expected value taken from the product under test; no caught-and-ignored exceptions.
- [ ] Offline: bind `127.0.0.1`, zero egress, per-process guard.
- [ ] OWN-10 zero hard-coded values: every setting appears on the admin settings page with default/recommended/hover; add manual/glossary entries.
- [ ] English-only questions: `MSG-SEM-05`.
- [ ] `privacy.mask_customer_data` default ON.
- [ ] ACL before retrieval.

## Vertical-slice build steps

### S0 — Freeze independent route oracle and reuse decision (Tier-F)

- **Files allowed:** `autorag/tests/fixtures/g4/**` (new synthetic corpus, route cases, expected answers/evidence, independent hand arithmetic); `autorag/testsupport/g4_oracle.py` (new oracle isolated from product); `PROJECT_HQ/WORK_ORDERS/G4-REUSE-SCOUT.md` (new notes). No product code edits.
- **Tests written first:** create held-out positive/negative case table and failing contract tests in `autorag/tests/test_g4_routes.py`, `test_g4_metrics.py`, `test_g4_evidence.py`, `test_g4_acl.py`; expected outputs authored independently and committed before route code. Nonempty category counts asserted. Include eight KPIs, typed overflow, T-SQL/EXPLAIN parity and month_key.
- **Known failure classes:** include the full checklist above. Round-1 property/sweep coverage: Unicode/name redaction + HTML/filename scan; dialect/type/date cases; refusal/unknown latest; killed-process scenario definition; non-vacuity meta assertions; guarded offline harness; OWN-10 inventory; MSG-SEM-05; mask default; ACL ordering.
- **Done-proof:** each held-out case has hand-derived expectation, input class, expected route/refusal and allowed citation shape; independent oracle does not import/call product route or metric modules; reuse scout records licence/dependency/offline disposition for every suggested Big/risky dependency; all fixture rows synthetic.
- **Builder lane:** `claude-alt Sonnet`; reuse scout by eligible lower agent, suggestion-only. **Review lane:** gate-level independent-family lane only at end; no per-step review.
- **Estimated sessions:** 1. Target: at most 3 review rounds per step.

### S1 — Build typed router, metric execution and permitted-evidence verifier (Tier-F)

- **Files allowed:** `autorag/engine/answer_router.py` (new); `autorag/engine/answer_verifier.py` (new); `autorag/engine/metric_guards.py` (only typed widening integration if required); `autorag/engine/knowledge_model.py` (read/use; edit only when necessary); `autorag/engine/sql_guard.py` and `sql_connector.py` (read/use, narrowly edit only if plan binding requires); `autorag/engine/config.py` plus kit config schema/strings only if OWN-10 settings/messages must be added (backup first); `autorag/tests/test_g4_*.py`, G4 fixtures and `test_literal_scan.py` (tests only); `autorag/docs/manual/**` (manual/glossary additions). No unrelated modules.
- **Tests written FIRST:** run the S0 contract tests red before production changes. Cover metric/SQL, identifier, text, mixed, ambiguous and unsupported routes; exact numeric parity with hand oracle; all eight WFM pack constants; integer widening with declared types; T-SQL compile/EXPLAIN parity; `month_key`; citation source/span and claim-to-evidence check; unsupported answer claim refusal; `MSG-SEM-05`; mask ON; no free SQL; parameterized SQL and reserved identifiers.
- **Known failure classes:** include the full checklist above. Round-1 property/sweep tests owned here: typed/Unicode labels and hidden-name sinks; complete T-SQL type/dialect/date sweep including overflow and collation; unknown/latest and conflict refusal; real subprocess kill/rollback exercising answer-store reads; non-vacuous oracle vectors; per-process no-egress/loopback guard; settings literal scan and manual/glossary presence; multilingual question refusal; default mask proof; every route reaches ACL gate before any source call.
- **Done-proof:** all S0 tests turn green with quoted red/green outputs; route is typed and deterministic; metric values originate only from verified SQL rows, never model prose; every returned claim has permitted source locator/span and ACL scope; no SQL built for refused metrics; no unsupported/hidden data in evidence/UI/HTML/filenames; no new runtime dependency; config/UI docs satisfy OWN-10.
- **Builder lane:** `claude-alt Sonnet` main; `agy Hydrogen` second. Never GPT Luna for oracle-checked metrics. **Review lane:** gate-level independent family at end only.
- **Estimated sessions:** 2. Target: at most 3 review rounds per step.

### S2 — Integrate end-to-end vertical slice and prove gate exit (Tier-F)

- **Files allowed:** new `autorag/proofs/prove_g4_qa.py`; `autorag/tests/test_g4_*.py`; G4 fixture/oracle files; only narrowly necessary integration edits to S1 files and existing engine entrypoint; `PROJECT_HQ/WORK_ORDERS/G4-EVIDENCE.md` (created by builder from the final proof). No edits to G3 historical evidence or unrelated gates.
- **Tests written FIRST:** add failing end-to-end tests that start the local app/engine on `127.0.0.1`, ask all five route classes under synthetic identities and verify response+evidence; prove denied ACL case never invokes retrieval/ranking/cache; verify restart/crash behavior with an actually terminated child process; exercise clean and masked customer-like synthetic text. Then implement integration.
- **Known failure classes:** include the full checklist above. Round-1 property/sweep tests owned here: recursive leak sweep across rendered labels/paths/HTML; dialect parity and randomized typed boundary sweep with fixed nonempty cases; unknown latest/refusal under failure; killed-process recovery and rollback; assertion that each proof test executes and exceptions fail the proof; bind/egress probe in every proof subprocess; OWN-10 settings/manual audit; `MSG-SEM-05`; mask-on leak scan; ACL-before-retrieval event-order trace.
- **Done-proof:** one final proof run produces `G4-EVIDENCE.md` with exact revision/file hashes, fixture and oracle identity, nonempty test counts by category, all correct expected answers, no wrong-number mismatches, permitted citations/spans, refusal results, ACL event ordering, masking/leak scan, per-process offline evidence and dependency inventory. Run only affected test modules locally; full suite is GitHub Actions CI on the private Windows runner after a normal work-branch push (no force). Never use real company data.
- **Builder lane:** same `claude-alt Sonnet` session; `agy Hydrogen` may take a step after handoff. **Review lane:** one other-family auditor + one result challenger, tagged `GATE-BLOCKING` / `BACKLOG`, one fix round then verify-only.
- **Estimated sessions:** 1–2. Target: at most 3 review rounds per step.

## End-of-gate proof and exit

One proof run at the end (not per review round), plus only the affected modules during build. The proof command is defined in S2 after implementation, recorded verbatim in evidence, and is expected to print a single unambiguous `G4_QA_PROOF_PASS` with category counts; every child process installs its offline guard before imports or network-capable work. CI runs the full suite on the private Windows runner. Push only a work branch, no force.

`G4-EVIDENCE.md` must include revision/hash binding; synthetic data statement; held-out route table counts and outcomes; independent expected-value/oracle provenance; exact numeric parity incl. eight KPIs and typed widening; T-SQL/EXPLAIN AST parity and month_key boundaries; citations/spans; abstentions; ACL-before-retrieval/ranking/cache trace; masking and hidden-name scan; offline per-process evidence; dependency/licence inventory; OWN-10 settings/manual/glossary evidence; affected test output and CI run link/result; all audit/challenge findings and dispositions.

Exit criteria match the verbatim gate row: (1) right path for metric/SQL, identifier, text and mixed held-out asks; (2) exact numeric parity and correct grain; (3) permitted citations/spans; (4) correct refusal/abstention for negative cases; (5) ACL before retrieval/ranking/cache; (6) zero wrong numbers, data/privacy leaks and security holes; (7) offline-only proof; (8) OWN-10 admin simplicity. No criterion may pass with empty/vacuous cases. Reviewer polish or rare-edge findings go to backlog unless they establish one of these failures.

## Risks, open questions and backlog

- **OWNER choice (target/definition change):** none required by this plan. Escalate only if an eight-KPI definition, permitted evidence scope, or gate target must change; do not silently redefine a KPI.
- **Technical choices (PM decides):** exact existing entrypoint for the route; representation of typed SQL parameters/EXPLAIN-equivalent; which pinned offline library patterns to reuse; exact proof command and test module names after S0. Builder proposes in the reuse scout/implementation record; PM decides.
- **Risks:** G3 metric guards are not yet a full answer route; SQL Server is unavailable to this offline proof so parity is AST/typed-fixture based; WFM definitions may contain unsupported formulas; ACL ordering must be observed, not inferred; user-facing evidence can leak hidden identifiers through non-answer surfaces. Any risk that breaks the gate is blocking; cosmetic/rare edge residuals go to backlog.
- **Backlog by default:** broad multilingual question support (v1 is English-only), fuzzy route discovery, broad SQL Server runtime integration beyond the G4 compilation/parity proof, advanced citation presentation, rare encoding/HTML edge hardening beyond required sweep, performance tuning and polish. Add each accepted item to `PROJECT_HQ/BACKLOG.md` with reason and owner.

## Authorization boundary

This file is a plan only. It does not authorize implementation, kit edits, branch push or CI submission. Build starts only after the applicable PM plan stamp/team card and separately recorded authorization. Work order execution must obey this plan’s file scopes, usage gate, family independence, and dangerous-script restrictions.
