WORKER RULES: no skills, no ~/.claude, no relays or other models.
Do not run commands; list RUN REQUESTS. Do not edit any file. Read-only.

# Role: independent plan challenger for WO-G3-KNOW (Auto-RAG gate G3 "Knowledge layer"), round 1

Repo: C:\Users\lenovo\Desktop\Auto_RAG. The full plan is appended below this header. Research digest it cites: `PROJECT_HQ/WORK_ORDERS/run-G3-map/G3-REQ-MAP.md`. Project rules: `CLAUDE.md` (repo root), `PROJECT_HQ/01_GOAL_AND_RULES.md`. Gate row: `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/V6_2_GATES_G0_G10.md:10`. G2 precedent and lessons: `PROJECT_HQ/WORK_ORDERS/WO-G2-DISC-STAMP.md`.

Find the assumptions that would make this plan fail the G3 gate ("Stale, conflicting or untraceable fact presented as current"), break a binding rule (OWN-10 zero hard-coded values, P1 offline, P2 domain-agnostic core, OWN-19 zero admin, reuse-first, kit policy ALLOWED/RESTRICTED/HISTORICAL, no new dependency), or produce wrong user-facing numbers. Check the plan's citations against the real files (spot-check at least 10 file:line cites in the kit and in `autorag/`). Specifically attack: D1 gate split vs the kit; D3/D4 conflict rule (order of steps, scope vs authority, ties, admin items, untraceable handling); D5 formula AST via sqlglot (is the allow-list enough, dialect setting, canonical hash stability); D6 fanout/semi-additive/ratio guards; D7 atomic publish on Windows (os.replace, fsync, lock, crash points, rollback target, GC); D8 import of G2 snapshot (privacy, hidden names); the answer key independence; whether each gate criterion in §6 has a real, objective proof; scope creep vs what G3 needs; missing steps; wrong step order; the S0 kit edits (restricted files, restamp, key count).

Output (final message), in this exact shape:
- VERDICT: PASS (no BLOCKER, no MAJOR) or FAIL.
- Findings, numbered, each: severity BLOCKER | MAJOR | MINOR; plan section; the problem; evidence (file:line quote, or "plan text: ..."); the fix you propose. Findings without evidence will be dropped.
- RUN REQUESTS (only if a claim needs a command run): exact command, working folder, read-only yes, expected result, pass/fail rule.
Keep it dense; no praise.

---- PLAN (v1) ----
# WO-G3-KNOW — Knowledge layer (plan v1)

Status: v1 · Tier-F / Big-risky (user-facing numbers, data, gate exit) · PM: Opus (G3 manager) · 2026-12-16
Research digest: `PROJECT_HQ/WORK_ORDERS/run-G3-map/G3-REQ-MAP.md` (cited as MAP §n). Paths: `K\` = `AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\CX_Knowledge_Assistant_Build_Kit\`, `R\` = `autorag\`.

## Plan Header
- WO-ID: WO-G3-KNOW. Tier: F (Big/risky). Base commit: `64c964a` (origin/master, CI run 49788037492 green).
- Kit sources:
  - ALLOWED: `K\docs\V6_2_GATES_G0_G10.md:10` (G3 row); `K\docs\V6_3_START_HERE.md:13,73,75,94`; `K\docs\contracts\SEMANTIC_CONTRACT.md` §1 (:55-72 registry, :81-108 formula/additivity, :147 resolution order, :168-170 grain inference, :259-277 vectors); `K\docs\contracts\PUBLICATION_CONTRACT.md` (:48-85 staging/generations/durability/crash, :150-161 MSG-PUB, :165-195 vectors); `K\docs\contracts\ACCESS_CONTRACT.md:83,97,110`; `K\docs\contracts\TRACEABILITY.md:15-28`; `K\docs\KNOWLEDGE_LAYER_SPEC.md:59-65,103-170` (reference; self-labelled v5.3 — contracts win on conflict, MAP §10.5); `K\docs\OPEN_ITEMS.md:23,28,32,87,88,149` (OI-10, OI-15, OI-19, V6-05, V6-06, OD-05); `K\docs\DOMAIN_PACK_CONTRACT.md:110-119`; `K\docs\SEMANTIC_QUERY_PLANNER.md:41,88` (R16 as-of, reference for G4); `K\docs\OWNER_DECISIONS.md` D15, D28; `K\docs\REUSE_MAP.md:12,15,16,26,36,38,39,46-50`; `K\docs\research\PROVEN_KNOWLEDGE_LAYER_PATTERNS.md`.
  - RESTRICTED (condition: applicability checked; edited only in S0 with backup): `K\config\config.schema.yaml` (`knowledge.*` :1122-1248, `refresh.*`, `planner.default_version_rule` :2311, `verifier.*` :2805-2834), `K\config\strings.en.yaml`, `K\config\v6-defaults.json`, `K\config\v6_1-core-defaults.json`, `K\.claude\skills\knowledge-lifecycle\SKILL.md:8-16`, `K\domain\packs\contact_center_wfm\*` (read-only input), `K\poc\v6_1_core_validation\run_core_harness.py:82-86` (read only; NEVER run).
  - Status to confirm in S0 before citing (MAP §1a): `V6_1_PHASE_BENCHMARK_PROTOCOLS.md` (CORE-METRIC-02 text :17-19). If HISTORICAL, CORE-METRIC-02 is defined only by this plan + the S0 contract vectors.
  - HISTORICAL: none used.
- Required skills (worker opens each SKILL.md, lists steps applied; auditors verify): kit `knowledge-lifecycle`, `semantic-layer`, `domain-pack-contract`, `config-first`, `generic-core-boundary`, `security-baseline`, `test-golden`, `non-tech-ux` (report), `work-protocol`; installed `property-based-testing` (interval/precedence properties written as plain pytest loops — no new library), `python-testing-patterns`, `spec-to-code-compliance` (auditors).
- OWN-10: every operational value is a setting with label/help/default/recommended/range/tier in the kit schema (S0); engine reads it via `ConfigService`; `test_literal_scan.py` extended to the new modules; safety floors are locked keys, not code literals.
- P1 offline: no network code; every new test runs under the existing socket guard (`R\engine\egress_guard.py`); no new dependency.
- P2 domain-agnostic: core modules contain no domain words (generic-core-boundary scan extended); the proof uses a neutral synthetic pack AND the existing WFM pack read-only to show the same core handles both.
- OWN-19 zero admin: all writes go to a user-writable folder under the app data root from settings; no elevation, no service, no firewall, no SQL writes at all in G3.
- Rollback: `git revert` of the `wo-g3-know-step-N` commits; kit edits restored from `_backup_before_G3\`; the knowledge store folder is test/proof output only (deleted by the test teardown).

## 0. Authority
- Owner: "Yes, plan G3" (2026-12-16, via the top PM). Scope of this session: plan to stamp only; build waits for the top PM.
- Owner data rule (verbatim, 2026-12-15): "keep in your mind no real company data or server data those are dump if data requested u must creat a dump sample data and u can use my PC server as u want it doesn't contains anything all are dummy this is my personal PC". OWNER-SQL-02 stays locked.
- Owner decisions 2026-12-16: answers come from the scheduled verified local copy + knowledge layer; past max_age answers are blocked (OD-05, MSG-PUB-06).

## 1. Facts (MAP)
- Repo has no knowledge-layer code, no versioned store, no CORE-METRIC id, no publish/rollback/conflict test (MAP §5, §6, §10.12).
- Kit gaps (MAP §2b, §3, §10.1-2): no field for `effective_from/to`, `scope`, `authority`, `source` or provenance hash on a definition; no rule, message ID or test vector for two facts with the same subject+scope and overlapping dates or different authority (V6-05 open). The gate test "source/effective-date conflict test" therefore has no kit vector → S0 defines it.
- Gate split conflict (MAP §10.3): G3 row asks for atomic build/rollback; TRACEABILITY B3/M5 and V6_3_START_HERE:75 put refresh rollback at G5. Ruling D1 below.
- CORE-METRIC-01 = one fixed SUM on in-memory SQLite (`run_core_harness.py:82-86`); no grain, additivity, version, date or provenance check (MAP §5).
- Reusable: `pack_validator.py` (pack manifest, additivity grammar, formula tokens, plugin sha256), `config.py` (`ConfigService`, schema-driven pydantic), `audit.py` (append-only hash-chain pattern), `discovery.py` `Snapshot` and `join_evidence.py` `JoinEdge` (fields match SEMANTIC_CONTRACT Relationship :70) (MAP §6).
- G2 snapshot JSON has no `schema_version` and no content hash (MAP §6, discovery.py:103-110).
- Vocabulary conflicts (MAP §2c): direction enum and trust-level names differ between SEMANTIC_CONTRACT, pack_validator and join_evidence.
- `pyyaml`/`packaging` are imported by the engine but missing from `pyproject.toml` (MAP §8).

## 2. Design decisions (PM)
- D1 Gate split: G3 proves BUILD-time atomic generation publish, crash recovery and one-call rollback to the prior verified generation (PUB-ATOM-001, PUB-CRASH-011, PUB-MIG-009, PUB-DUR-022 build part; SKILL.md:14). Refresh from live sources, partial failure, concurrency, ACL revocation, max_age/MSG-PUB-* blocking stay G5 (PUB-PART-006, PUB-CONC-016, PUB-REV-012, PUB-STALE-*). G3 stores the generation, `committed_at` and per-source watermark fields G5 needs, so G5 adds behaviour, not schema. S0 writes this split into TRACEABILITY.md.
- D2 Knowledge item (kit contract addition in S0, implemented as pydantic models in S2): every fact/definition/metric/measure/relationship item carries
  - `item_id`, `kind`, `subject` (what it defines), `scope` (normalised dimension filter, e.g. `{}` = all; canonical sorted JSON),
  - `effective_from` (inclusive date), `effective_to` (exclusive date or null = open), half-open intervals,
  - `grain` (grain keys + time grain) for facts/measures/metrics, `additivity` per SEMANTIC_CONTRACT :104-108 grammar (non_additive > semi_additive(avg|first|last) > additive),
  - `authority` (one of the ranked sources below), `owner` (`system|admin`, KNOWLEDGE_LAYER_SPEC:169), `trust_level`,
  - `source` (source_id + locator: snapshot file + table/column, pack id+version+file, or admin edit id),
  - `provenance` = SHA-256 of the canonical item content + the SHA-256 of each input it came from (snapshot file hash, pack file hash, formula canonical hash), and `version` (generation number).
  An item without a complete `source` + `provenance` is "untraceable" and is never resolvable as current.
- D3 Authority precedence (closes the G3 part of V6-05 with a default the owner can change): default order = kit SEMANTIC_CONTRACT.md:147: `verified_admin` > `installed_pack` > `authoritative_document` > `data_evidence` (G2 discovery / evidence synonym) > `model_draft`. It is the admin setting `knowledge.authority_order` (list, editable, recommended = kit order). Locked floor: `model_draft` can never outrank `verified_admin` or an installed pack, and is never "current verified" on its own (D15 evidence-only).
- D4 Conflict rule (defines the missing kit vector; fail-safe per SKILL.md:12 "Conflicts block dependent answers"): for one `subject`, resolution `resolve(subject, scope, as_of)`:
  1. candidates = items whose scope covers the asked scope and whose `[effective_from, effective_to)` contains `as_of`; only from the ACTIVE generation.
  2. none → refusal `expired_or_not_yet_effective` (when an item exists for the subject outside `as_of`) or `unknown`.
  3. any untraceable candidate is dropped and recorded; if nothing traceable remains → refusal `untraceable`.
  4. keep the highest authority rank present; if more than one remains with DIFFERENT content hash → refusal `conflict` (lists both sources, both dates, both authorities). Same content hash → one answer, both sources listed.
  5. a more specific scope beats a broader scope only at the same authority rank; a higher authority with broader scope still wins (scope never outranks authority). Ties after this → `conflict`.
  6. `owner=admin` items are never changed by a build; a new build whose data contradicts an admin item records `admin_conflict` (KNOWLEDGE_LAYER_SPEC:169) and keeps the admin item.
  The result always carries the item, its source, scope, dates, grain, authority, generation and provenance. "Current" means: active generation + `as_of` inside the interval + traceable + no conflict. Refusals get new message IDs `MSG-KNW-01..06` (S0, strings.en.yaml) in plain English. Policy on conflict is a LOCKED key `knowledge.conflict_policy = block` (safety floor; no "pick newest").
- D5 Formula provenance (V6-06 G3 part): pack/registry formulas are parsed into an AST with the pinned `sqlglot 30.40.0` expression parser (`sqlglot.parse_one(..., read=<dialect setting>)`), walked against an allow-list (column refs to declared measures, + − × ÷, SUM/COUNT/COUNT DISTINCT/AVG/MIN/MAX, CASE on declared dimensions, numeric literals); anything else is rejected with a message. Canonical form = `sqlglot` normalised SQL text; formula hash = SHA-256 of it. The existing token check in `pack_validator.py:71` stays as the first gate; the AST check is added after it (no rewrite of pack_validator in G3).
- D6 Grain/additivity guards (SEM-ADD-001, SEM-RAT-002, SEM-GRAIN-006, SEM-ID-007): a metric request names group-by dimensions; the evaluator refuses SUM of a non_additive measure across any dimension, SUM of a semi_additive measure across its time dimension (uses its declared first/last/avg), ratio metrics are computed as aggregate(numerator)/aggregate(denominator) never AVG of row ratios, and any join that multiplies rows of the measure's home fact (1-to-many fanout detected from `JoinEdge.cardinality`) is refused unless pre-aggregated to the fact grain. Evaluator compiles to SQL with sqlglot builder API (no string concatenation) and runs only on the SQLite fixture in G3 (SQL Server execution stays locked; product unlock is a carried G2 item). Only `accepted=True` relationships may be used.
- D7 Versioned store (must-write component #4, REUSE_MAP:46-50; stdlib only): layout per PUBLICATION_CONTRACT.md:48-69 — `staging/<run_id>/` → `v<NNN>/` with `semantic_model.yaml` (format = `knowledge.format_version`), `registry.sqlite`, `build_report.json`, `manifest.json` (SHA-256 of every file, written last); `meta.sqlite` tables `generations`, `active_generation`, `generation_watermarks`, `refresh_runs` (`refresh_checkpoints` created empty for G5). Commit = write temp → flush → `os.fsync` → `os.replace` → manifest last, then one `BEGIN IMMEDIATE` transaction flips `active_generation`; `meta.commit.lock` mutex. Startup sweep removes orphan staging dirs and refuses a generation whose manifest hash does not verify. Rollback = one call, one transaction, to the previous generation whose manifest verifies; answers after rollback equal the earlier answers exactly. `schema_version` in meta.sqlite (`PRAGMA user_version` + table row) with a forward migration function and a refusal for an unknown newer version (OI-19, PUB-MIG-009). GC keeps `knowledge.versions_to_keep` generations and never deletes the active or the rollback target. Publish/rollback/refusal events recorded in an append-only hash-chained table in `meta.sqlite` following the `audit.py` pattern (`_compute_event_hash`), not by changing the egress audit schema.
- D8 Build input: a G2 discovery snapshot JSON (+ its SHA-256) and installed pack folders. Import maps (MAP §6): `primary_key`/`unique_keys` → fact grain candidates (authority `data_evidence`, trust `inferred` until pack/admin confirms); `JoinEdge` → relationship items keeping `trust_level`/`accepted`; non-accepted edges are stored but never usable by the evaluator; hidden/sensitive columns are never copied as values (names of hidden tables never appear, R11 rule). Snapshot gets `schema_version` + `content_sha256` fields added in S1b (back-compatible reader: absent = version 1). Build has a time limit `auto_build.max_build_hours` (D28) and the previous generation stays live on failure.
- D9 Owner inspection: an owner-readable static HTML "Knowledge report" (same safe-HTML approach as `discovery_report.py`) lists every item in plain words: what it is, where it came from, for which scope, valid from/to, grain, how it adds up, who decided (authority), status (current / expired / conflict / needs confirmation). Updating business meaning is an admin edit API (`owner=admin`, new generation, source data untouched); the interactive edit screen is G7 (carried).
- D10 Vocabulary: trust levels map one way, written in S0 contract: `verified-proof`→`verified`, `inferred`→`inferred`, `corroboration_needed`→`low`, `ambiguous`→`conflicting`, `rejected`→ not imported as usable. Direction enum: the pack enum (`higher_better|lower_better|target_band|none`) is the stored value; SEMANTIC_CONTRACT `neutral` ≡ `none` (S0 aligns the contract text).
- D11 Reuse decision: `dbt-semantic-interfaces 0.10.5` (REUSE_MAP:15) evaluated, NOT adopted for G3: it has no effective-date, scope or authority model (the G3 core need), and would add a new runtime dependency tree to the offline bundle; its metric types (simple/ratio/derived) are used as the design reference for D6. Ossie (pre-1.0) not adopted; `knowledge.format_version` string kept. Alembic (REUSE_MAP:26) not adopted for G3 (single SQLite file, `user_version` migration is enough; Alembic can come with G5 scheduler). S0 adds these rows to REUSE_MAP as "evaluated, not adopted (G3)".

## 3. Reuse list (no new dependency; all already pinned with hashes in `R\requirements-ci.txt`; dev-time and runtime same pins)
| Package | Version | SHA-256 (requirements-ci.txt line) | Licence | G3 use |
|---|---|---|---|---|
| pydantic | 2.14.4 | 653a2ad9f6d8858529c77c72717d0ea991d6c6837fe683246b2f4b2bbfc3fadc (:46-47) | MIT | knowledge item models, validation |
| pydantic-core | 2.50.5 | baa107902f8e38011a5f79836d905eb6bfaac1d4b0bd09fc86509b711d0b09c8 (:44-45) | MIT | (pydantic) |
| sqlglot | 30.40.0 | 508b8a662e360206b1c5559fba2576f081603a54248db888b623f4d8f89b5617 (:64-65) | MIT | formula AST, canonical form, SQL builder |
| pyyaml | 6.0.4 | 131d11bd9b60d705a6388366d77ed67850995a4d2be85fe149785a257c17e531 (:60-61) | MIT | semantic_model.yaml, packs |
| packaging | 26.4 | 81383611a09c1bc0b08b76e0fd5829d7c6824c65b27a6aee339da133f4233ea2 (:36-37) | Apache-2.0 OR BSD-2-Clause | pack/core version checks |
| pytest (dev only) | 9.2.0 | 07acdcf88ec174f907dc01af70bf52d49b014bbab03faeeade31c96b18c2e588 (:54-55) | MIT | tests |
| stdlib sqlite3, hashlib, json, datetime, os | Python 3.12 | runtime anchor `R\manifests\python_runtime_anchor.sha256` | PSF | store, hashes, intervals |
S0 worker confirms each licence against `R\manifests\LICENCES\` and quotes the line; any mismatch stops S0.
Evaluated, not adopted: dbt-semantic-interfaces 0.10.5, Apache Ossie 0.1.1, Alembic (D11). `hypothesis` NOT added (would be a new dependency); property checks are explicit pytest loops over generated synthetic intervals.

## 4. Carried G2 items folded into G3 (others stay on the G2 carried list)
- R15 config cache: key gains a content SHA-256 (cheap; G3 adds settings read through that cache) → S2.
- Challenger m3: unique indexes (not only unique constraints) count as keys → grain candidates → S1b.
- Challenger m5: a view built on a view of a hidden table is withheld (privacy; G3 copies view definitions as sources) → S1b.
- `g1_config.yaml` engine internals: every NEW G3 constant is a schema setting (no new internals); existing internals stay carried to G7.
- pyproject declares `pyyaml` and `packaging` (already pinned, used) → S1b.
- Kit carried: TRACEABILITY.md missing PUB-STALE-019..025 rows → S0 (S0 edits TRACEABILITY anyway).
Not folded (stay carried): settings page (G7), SQL Server loopback unlock, MinHash/fuzzy, review UI, R19, OWNER-SQL-02, m1, m2, m4, m6, m8, S5 N1/N4, S8 limits/minors 2-4.

## 5. Steps (one local commit per step `wo-g3-know-step-N`; each step's audit PASS before the next)
### S0 — Kit contract for the knowledge layer (Tier-F; kit edit)
- Files: backup `_backup_before_G3\` of every kit file touched; `K\docs\contracts\SEMANTIC_CONTRACT.md` (new §"Knowledge item" fields D2, conflict rule D4, vocabulary D10, formula AST D5); `K\docs\contracts\PUBLICATION_CONTRACT.md` (G3/G5 split note D1; schema_version/migration vector text; fix stale config line cites :16-44 → current schema lines); `K\docs\contracts\TRACEABILITY.md` (G3 rows; PUB-STALE-019..025 rows); new vectors `KNW-CONF-001..` (same rank overlap → conflict; higher rank wins; scope-specific at same rank; expired; not-yet-effective; untraceable; admin_conflict; same content two sources), `KNW-ATOM-001`, `KNW-RB-001`, `KNW-MIG-001`, `KNW-PROV-001`, CORE-METRIC-02 G3 case list; `K\config\config.schema.yaml` new keys (below) with label/help/default/recommended/range/tier; `K\config\strings.en.yaml` MSG-KNW-01..06; `K\config\v6-defaults.json` / `v6_1-core-defaults.json` if the schema check needs them; `K\docs\REUSE_MAP.md` D11 rows; `K\docs\OPEN_ITEMS.md` V6-05/V6-06/OI-10/OI-19 status "G3 part closed by WO-G3-KNOW" (OI-10 `knowledge.summary_grains`: defined as "not used before G4", value kept).
- New keys (exact count recorded everywhere, G2 M3 lesson): `knowledge.store_folder` (default relative to app data root), `knowledge.authority_order` (list, kit order), `knowledge.conflict_policy` (locked `block`), `knowledge.effective_date_interval` (locked `half_open`), `knowledge.provenance_hash` (locked `sha256`), `knowledge.formula_dialect` (default `sqlite` for the fixture; recommended set per source), `knowledge.formula_allowed_functions` (list, default from D5), `knowledge.report_file_name`. Final list and count frozen in S0; docs say "N settings (M locked)"; `check_kit.py` and `test_config` updated to the same N.
- Proof: `python -m autorag.tools.check_kit` → `KIT_CHECK_OK`; `python AutoRAG_Opus_Handoff\...\build_v64_bundle.py --check` after the restamp → `V64_CHECK_OK` (restamp step exactly as in `3c3beef kit-restamp-od05`); `pytest R\tests\test_check_kit.py R\tests\test_config*.py` green.
- Done: every new contract line cited by file:line in the worker report; no HISTORICAL source; backup listing quoted.

### S1 — Synthetic fixture + answer key (Tier-F; data)
- Files: `R\testsupport\g3_fixture.py` (builds a neutral SQLite DB: e.g. orders/items/accounts/balances/calendar with a 1-to-many fanout pair, a semi-additive balance, a ratio, a distinct-count case, an SCD dimension with `valid_from/valid_to`, a definition that changes on a date); `R\tests\fixtures\g3\neutral_pack\` (manifest + definitions, two KPI variants, effective-dated definition change); `R\tests\fixtures\g3\answer_key.yaml` (hand-computed expected numbers and expected resolve() outcomes for every KNW-CONF vector, written out with the arithmetic, no generator helpers — G2 R4 lesson); a G2 snapshot of the fixture produced by the existing `discovery.scan()`.
- Test first: `R\tests\test_g3_fixture.py` asserts fixture row counts/checksums and that the answer key covers every S0 vector ID.
- Done: answer key lists each vector → expected result; independent recomputation by the auditor via RUN REQUEST (a second, separate SQL written by the auditor-side runner) matches.

### S1b — G2 carry fixes (Tier-F; privacy/data)
- Files: `R\engine\discovery.py` (m3 unique indexes as keys; m5 view-on-view of hidden table withheld; `schema_version` + `content_sha256` on Snapshot, reader accepts missing = 1); `R\pyproject.toml` (declare pyyaml, packaging — same pins); tests `R\tests\test_g2_*.py` regression cases for m3/m5.
- Done: full existing suite green (556+ tests), new regressions green, no snapshot field removed.

### S2 — Typed registry + validation (Tier-F)
- Files: `R\engine\knowledge_model.py` (pydantic models D2, D10 mapping, canonical JSON + SHA-256 provenance), `R\engine\formula_ast.py` (D5), `R\engine\knowledge_import.py` (D8 from snapshot + pack, using `pack_validator.validate_pack` first), `R\tools\config_loader.py` (R15 content hash).
- Test first: `R\tests\test_g3_model.py`, `test_g3_formula.py` (allowed/denied AST nodes, canonical hash stable across whitespace/case, nested aggregate refused, raw SQL refused), `test_g3_import.py` (hidden columns/tables never copied; non-accepted edges unusable; untraceable item flagged), literal-scan + generic-core-boundary scan over new modules.
- Done: tests green; WFM pack and neutral pack both import with the same code path.

### S3 — Versioned store: atomic publish, crash recovery, rollback, migration (Tier-F)
- Files: `R\engine\knowledge_store.py` (D7), `R\tests\test_g3_store.py`.
- Test first: KNW-ATOM-001 (reader sees old or new generation, never mixed: kill points injected between every write step via a test hook, then startup sweep → previous generation active and manifest verifies); KNW-RB-001 (rollback one call; resolve() answers byte-equal to the earlier generation's); KNW-MIG-001 (old schema_version migrates; newer refused with message); manifest tamper → generation refused; GC never deletes active/rollback target; audit chain verifies; build timeout leaves previous generation live.
- Done: tests green on Windows (CI runner) — `os.replace` + fsync path exercised on NTFS.

### S4 — Resolver + conflict rules + knowledge report (Tier-F; user-facing)
- Files: `R\engine\knowledge_resolve.py` (D3, D4), `R\engine\knowledge_report.py` (D9), `R\tests\test_g3_resolve.py`, `test_g3_report.py`.
- Test first: every KNW-CONF vector from the answer key; property loops: for random synthetic interval sets, result is never a fact whose interval excludes as_of, never an untraceable item, never one side of a same-rank different-content pair; changing `knowledge.authority_order` changes the winner as expected; admin item survives a contradicting rebuild with `admin_conflict`. Report: escaping test, no hidden names, every item shows source/scope/dates/grain/authority/status in plain words.
- Done: zero "stale, conflicting or untraceable fact presented as current" over all vectors and loops.

### S5 — Metric evaluator + CORE-METRIC-02 (G3 part) (Tier-F; numbers)
- Files: `R\engine\metric_eval.py` (D6), `R\proofs\prove_g3_knowledge.py`, `R\tests\test_g3_metrics.py`.
- Test first: CORE-METRIC-02 G3 cases on the fixture — distinct count, grain mismatch refused, fanout refused / pre-aggregated correct, slowly changing definition (answer as_of before and after the change), date interval (half-open month boundary), semi-additive balance (last per period, not summed over time), ratio (sum/sum), authority/date conflict refused; each result equals the answer key exactly (decimal tolerance = `verifier.decimal_abs_tol`); zero LLM calls (model adapter not imported — asserted). CORE-METRIC-01 re-expressed through the registry gives the same number as the kit harness's independent expected value (computed by the test, harness NOT run).
- Done: all cases pass; proof JSON written to evidence.

### S6 — Live proof run + evidence (PM review first; reserved)
- Run `prove_g3_knowledge.py` end-to-end: build gen 1 from fixture snapshot + both packs, build gen 2 with a changed definition and an injected conflict, resolve/evaluate, crash-inject, rollback, re-verify; also import the committed live G2 snapshot `PROJECT_HQ\WORK_ORDERS\g2_evidence\g2_live_discovery_snapshot.json` (no new SQL access) and show it builds with labels preserved. Evidence `PROJECT_HQ\WORK_ORDERS\G3-EVIDENCE.md` + `g3_evidence\` (proof JSON, manifests, knowledge report HTML).

### S7 — Docs (light path)
- Manual draft section + glossary terms (knowledge version, effective date, grain, additivity, authority, conflict) in plain words; `PROJECT_HQ\03_PHASES_AND_STATUS.md` G3 row; WORK_ORDERS\INDEX.md.

### S8 — Push + CI + exit stamp (owner OK via top PM)
- Push needs the owner's OK through the top PM; CI green on the pushed head; result challenge; G3 exit stamp.

## 6. Gate criteria (each: proof)
| # | Criterion | Proof |
|---|---|---|
| G3-a | Items keep source, scope, effective date, grain, authority, provenance | S2 model tests + S6 report HTML shows all fields for every item; schema test refuses an item missing any |
| G3-b | Source/effective-date conflict test | S4 KNW-CONF-001..n all pass + property loops; quoted pytest output |
| G3-c | Metric grain / non-additivity | S5 SEM-ADD-001, SEM-RAT-002, SEM-GRAIN-006, fanout, semi-additive cases equal answer key; quoted output |
| G3-d | Atomic build and rollback | S3 KNW-ATOM-001 crash-inject at every step + KNW-RB-001 byte-equal answers after rollback + manifest tamper refusal |
| G3-e | Formula and pack provenance | S2 formula hash stable/changes on edit; pack file SHA-256 and plugin sha256 in item provenance; KNW-PROV-001 traces any answer to snapshot/pack file hashes |
| G3-f | CORE-METRIC-01 kept, CORE-METRIC-02 G3 part | S5 tests; evidence lists which CORE-METRIC-02 cases remain for G4 (EXPLAIN parity, NL route) |
| G3-g | Fail condition never met | S4/S5/S6: zero stale/conflicting/untraceable facts returned as current across vectors, loops and live proof |
| G3-h | OWN-10 / P1 / P2 / OWN-19 | literal scan + core-boundary scan green; socket guard on all tests; no elevation; no new dependency (pip freeze diff empty) |
| G3-i | Kit + repo checks | KIT_CHECK_OK, V64_CHECK_OK, full pytest green, CI green on pushed head |

## 7. Review plan
- Plan challenge (now): max 3 rounds, claude-alt Opus under the emergency same-family rule unless another family frees up (agy Claude after 2026-12-17T11:46Z).
- Per step: worker (claude-alt Sonnet or first free ladder entry) → 2 auditors of different families when available, else the emergency rule, recorded → 1 rebuttal → PM judge. Result challenge before exit.
- Auditor focus items: D4 rule order, crash-inject coverage, hidden-name leaks in report/provenance, literal scan, answer key independence.
