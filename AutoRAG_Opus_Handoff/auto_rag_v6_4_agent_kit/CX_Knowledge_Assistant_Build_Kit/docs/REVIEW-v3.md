# Review v3: challenge of the GPT architectural brief

**Date:** 2026-12-11 · **Input:** GPT brief "Independent architectural challenge & PRD review" · **Baseline:** project files v2.0 (projectfiles.zip)
**Outcome:** the kit is updated to v3.0. Baseline files are superseded, not deleted (see `CHANGELOG.md`).

## Verdict

**CONDITIONAL GO.** The project is feasible. The GPT brief's central idea is right and is now adopted: **a generic core, with Contact Center/WFM as the first domain pack**. The baseline did leak contact-center logic into the core. Four points of the brief are modified, and two are rejected for this round.

Conditions for GO:
1. Phase 1 proves the core is generic: the core-purity check passes, and the same core answers golden questions on an unseen schema variant (`CC_POC_VARIANT`).
2. Numbers and access control reach zero failures on the golden suite before any UI work.
3. The product owner approves the open decisions in `PRD.md`.

## Findings verified in the baseline files

| # | Finding | Evidence |
| --- | --- | --- |
| F1 | Contact-center concepts leak into the core | Diagnosis "effect_agents" formulas in the domain pack call `required(...)` (Erlang C), which a generic core cannot interpret; config roles use "queues" (`roles.scope_column: allowed_queues`) |
| F2 | Engine exposed on the whole network by default | `network.engine_host: 0.0.0.0`, one shared client token |
| F3 | Answer cache can leak across roles | `conversation.cache_answers_until_refresh` with no role or user key |
| F4 | One aggregate benchmark score | `benchmark.pass_score_pct: 90` hides failures in critical areas |
| F5 | No trust model for knowledge | Only "unconfirmed" yes/no; `interview.when_unsure: guess_and_mark` could let a guess reach answers |
| F6 | No prompt-injection defence | PRD has no rule for instructions hidden in documents or web pages |
| F7 | Weak default password hashing in POC | `auth.hashing: sha256_salt_prefix` (acceptable for test data only) |
| F8 | Roadmap builds screens before the core is proven | Interview screens in Phase 2 before question execution is validated |

## Point-by-point decisions on the GPT brief

| # | GPT point | Decision | Why | Where it lands |
| --- | --- | --- | --- | --- |
| 1 | Generic core + industry domain packs + configurable connectors | **ACCEPT** | Fixes F1 and makes the bank/retail move real, not a promise | PRD "Generic core and domain packs"; `ARCHITECTURE.md`; `DOMAIN_PACK_CONTRACT.md` |
| 2 | Domain logic needs executable, tested components, not only YAML | **ACCEPT** | Erlang C, driver decomposition and backlog flow are code; YAML cannot express them safely | Pack plugins with a typed interface and their own tests |
| 3 | Five knowledge states (verified, high-confidence inference, unverified, conflicting, unknown) | **ACCEPT** | Fixes F5. Only verified knowledge can produce a number | PRD "Knowledge trust levels"; config `trust.*` |
| 4 | Automatically discover databases and sources | **MODIFY** | Scanning the network for databases looks like an attack and breaks the read-only, local-only spirit. Discovery happens only inside connections and folders the admin adds | PRD discovery rules |
| 5 | Dedicated Knowledge Lifecycle Manager | **ACCEPT, MODIFY** | Right idea. Deleted rows can only be detected where tables have keys or timestamps; others get a scheduled full reconciliation | `ARCHITECTURE.md` component C14; PRD section |
| 6 | Separate evaluation categories; zero failure for numbers and security | **ACCEPT, MODIFY** | Zero failure is right for deterministic layers (numbers through the metric catalog, access control). For probabilistic layers (retrieval, mapping suggestions, wording) zero failure is unrealistic, so they get thresholds | `EVALUATION.md`; config `evaluation.*` |
| 7 | Prove core intelligence before desktop UI, Web Reader and packaging | **ACCEPT, MODIFY** | Correct order. Approvals are still needed early, so Phases 1-3 use a headless approval file (`poc_data_map.yaml`) and a test harness; screens follow once the core passes | New nine-phase roadmap (phases 0-8) in `backlog.md` |
| 8 | Challenge the tech stack, change nothing without evidence | **ACCEPT** | Stack kept; defaults fixed (F2, F7); grammar-constrained JSON for tool calls; realistic concurrency limits | `ADR-001` update; config |
| 9 | Adversarial security review, POC vs production | **ACCEPT** | Fixes F2, F3, F6, F7 | `THREAT_MODEL.md` |
| 10 | Compare RAG styles; no agents for the sake of agents | **ACCEPT** | Decision: deterministic execution plan, with the model only for intent, term resolution and wording. No multi-agent runtime | `ARCHITECTURE.md` "Question execution" |
| 11 | Twelve separate review documents | **MODIFY** | Twelve overlapping documents recreate the contradiction problem the brief warns about, and are hard for a non-technical owner to keep in sync. Consolidated into the PRD plus 5 focused documents; traceability lives in the backlog | This file, `ARCHITECTURE.md`, `DOMAIN_PACK_CONTRACT.md`, `EVALUATION.md`, `THREAT_MODEL.md`, `backlog.md` |
| 12 | Do not modify original files; stop after review and wait | **REJECT for this round** | The product owner asked for updated files. The baseline stays recoverable (previous zip + `CHANGELOG.md`); the build still waits for owner approval (`HANDOFF_PROMPT.md`) | `CHANGELOG.md` |
| 13 | Position as a generic Enterprise Knowledge Platform | **ACCEPT as architecture, LIMIT as scope** | The architecture is generic. Scope and success criteria for the POC stay Contact Center/WFM only, to avoid building a platform nobody has validated | PRD goal |
| 14 | Future packs (banking, retail, healthcare...) | **DEFER** | Not needed to prove the core. A contract-validation test with a minimal second pack (no data) proves a pack can load | `DOMAIN_PACK_CONTRACT.md` test D-07 |
| 15 | Test against unseen schema variations | **ACCEPT** | Strongest cheap proof of genericity. Added `CC_POC_VARIANT`: same data, different table and column names, same golden answers | `poc/database/CC_POC_VARIANT_create_and_load.sql` |

## Challenges the GPT brief missed

1. **Generic is not free.** A generic semantic core adds work to Phases 1 and 2. The control is a core-purity check (no domain words in core code) plus the variant schema test, not more abstraction.
2. **"Unknown" must stop answers.** If a needed mapping is unknown or conflicting, the system must refuse the number and say what to confirm. This is stricter than "flag it".
3. **Arabic identifiers.** Real company tables may have Arabic or transliterated names. The variant database includes cryptic abbreviations to test this; real Arabic identifiers stay an open test for company data.
4. **One small machine.** The Mac mini serves 1-2 model requests at a time. Concurrency targets in the PRD now match this, with queueing for the rest.
5. **Approval fatigue.** Five trust levels on hundreds of columns could bury a non-technical admin in questions. The interview groups decisions and asks only about what blocks golden or benchmark questions first.

## What stays unchanged

- 100% local, config first, read-only sources, non-technical admin (final gate), numbers from data.
- Technology stack (Python, FastAPI, llama.cpp, BGE-M3, SQLite + LanceDB, Playwright, PySide6, APScheduler).
- POC database, planted problems, the 36 golden questions and their reference SQL.
- Web Reader design (local allow-list only), now in a later phase.

---

# Review v3.1: second GPT architectural review

**Date:** 2026-12-11 · **Input:** "Second architectural review (v3.0)" · **Outcome:** kit updated to v3.1. Specifications only; nothing implemented or tested in software.

| # | Issue raised | Decision | What changed |
| --- | --- | --- | --- |
| 1 | "interval" banned in core but listed as a generic time grain | **ACCEPT** | Four vocabulary layers (core, pack, company, connector). Core knows calendar units and abstract time grains; "half_hour" interval is a pack grain. Purity check now scans identifiers and literals via AST, minus the core vocabulary, with a reviewed allow-list (`DOMAIN_PACK_CONTRACT.md` §1) |
| 2 | No formal semantic query planner | **ACCEPT (most important item)** | `SEMANTIC_QUERY_PLANNER.md`: grain, additivity, cardinality, join paths, drill-across, 12 rules, plan certificates, 10 tests built on measured traps (17,880 vs 1,192 offered; 76.1% vs 64.4% SL; 13,702 vs 2,884 backlog). New component C21, category E16 |
| 3 | Pure-function rule is not enforcement | **ACCEPT** | `PLUGIN_SECURITY_MODEL.md`: out-of-process worker, approval, hash pinning, static check, timeouts, memory limits, failure isolation, audit. States plainly that this is not a sandbox against malicious code; third-party packs need OS isolation (production) |
| 4 | Validate diagnostic maths | **ACCEPT; found a real error** | Erlang C independently verified for voice (exact rational check, difference below 1e-15). **Chat via AHT ÷ concurrency was invalid and circular** (the generator used the same shortcut): removed. Driver analysis now model-free (ln-ratio decomposition) with Shapley for voice; same rankings on P1-P4. Claim levels L1-L3; never "root cause". `DIAGNOSTIC_VALIDATION.md` |
| 5 | Loading a minimal pack does not prove genericity | **ACCEPT** | `poc/retail_minimal/` (3 stores, 14 days, data map, 4 golden questions). E15 now requires all 7 steps end to end with no core change. Retail R2 also tests the planner (151.13, never 148.15) |
| 6 | Company profile undefined | **ACCEPT** | `COMPANY_PROFILE_SPEC.md`: sections, exclusions (no credentials or data), create, export, import, upgrade, rollback, 7 tests. Component C23 |
| 7 | Security defaults | **ACCEPT, one owner decision** | `default.yaml` production-safe (PBKDF2, weak hashing refused, masking on, https only, DNS and redirect checks, temp files encrypted and deleted, read-only enforcement locked, narrow allow-list). Test exceptions isolated in `profiles/poc_test.yaml` with TEST MODE. **Masking:** you said masking is not needed for internal use, so the POC profile turns it off, but production stays on until you decide |
| 8 | Documentation inconsistencies | **ACCEPT** | This file said "8-phase" (fixed: nine phases, 0-8). Version, phase count, components (23), categories (16), threats (17) and skills (21) aligned across PRD, README, CLAUDE.md, ADR, backlog |

## Still unresolved

- Real-data validity of diagnoses: POC data is synthetic and partly generated with the model being tested. Needs comparison with incidents your team already explained, on company data.
- Chat and messaging staffing requirement: not calculated (no validated model in scope); the system uses the WFM plan's figure.
- Arabic and transliterated source identifiers: not covered by the variant database.
- Production deployment topology (TLS, per-user sessions, OS isolation for third-party plugins): specified, deferred.

## Decisions needing product-owner approval

1. Customer-data masking default in production (recommended: on).
2. Materiality threshold for drivers (proposed 10%).
3. Accept that chat/WhatsApp diagnosis gives contributions only, without Erlang staffing figures.
4. Evaluation gate thresholds in `config/default.yaml` (`evaluation.*`).
5. Retail test pack as a permanent CI test (not a product).

## Verdict

**Ready for Phase 0 after your approval**, not for full implementation sign-off: the specs now close the eight issues, but none of it exists as software yet. Phase 0 gates then prove the foundations before anything else is built.
