# G3 "Knowledge layer" requirement map (factual, 2026-12-16)

Paths: `I/` = `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/`; `R/` = repo `autorag/`. Citations are `file:line`. Research only; no plan.
Not verified in this pass (limits): full ACCESS_CONTRACT §4 text, CHECKS.md, ENFORCEMENT.md, FIXTURES.md, PRD.md beyond greps, AutoRAG_Knowledge_Layer_Refresh_Research.md, OWNER_DECISIONS lines 3-40 (P2/P4/Q26/OWN-*), strings.en.yaml texts. Gaps are marked "not read".

## 0. G3 gate definition
- `I/docs/V6_2_GATES_G0_G10.md:10` G3 "Knowledge layer": outcome "Independently versioned company knowledge preserves source, scope, effective date, grain and authority."; tests = source/effective-date conflict test, metric grain/nonadditivity, atomic build/rollback, formula and pack provenance; CORE-METRIC-01 existing limited proof, CORE-METRIC-02 planned; hold: "Stale, conflicting or untraceable fact presented as current." (row text as given in the task brief; row not re-quoted verbatim here).
- `I/docs/V6_3_START_HERE.md:73` G3 "Separate versioned company knowledge layer | scope/date/authority/grain conflict; formula/nonadditive metrics; atomic publish/rollback | Owner can inspect and update business meaning without modifying source data."
- `I/docs/V6_3_START_HERE.md:13` "publish atomically, replay idempotently and roll back to the prior verified layer"; `:94` "Keep prior verified knowledge-layer versions".

## 1. Kit requirements touching G3

### 1a. Kit file status (never use HISTORICAL as a source)
Status source: `I/docs/KIT_FILE_MAP.md` (status = second-to-last column); precedence `I/docs/KIT_USAGE_POLICY.md:3-10`, `PROJECT_HQ/06_KIT_USAGE.md:5-12`.

| File | Status | KIT_FILE_MAP line |
|---|---|---|
| docs/contracts/*.md (PUBLICATION, SEMANTIC, ACCESS, TRACEABILITY, FIXTURES, ...) | ALLOWED | 293-300 |
| docs/KNOWLEDGE_LAYER_SPEC.md | ALLOWED | 322 |
| docs/OWNER_DECISIONS.md | ALLOWED | 324 |
| docs/OPEN_ITEMS.md | ALLOWED | 323 |
| docs/PRD.md | ALLOWED | 328 |
| docs/PRODUCT_GAPS_2026-12-14.md | ALLOWED | 329 |
| docs/REUSE_MAP.md | ALLOWED | 330 |
| docs/DOMAIN_PACK_CONTRACT.md | ALLOWED | 315 |
| docs/SEMANTIC_QUERY_PLANNER.md | ALLOWED | 332 |
| docs/V6_2_GATES_G0_G10.md; docs/V6_3_START_HERE.md | ALLOWED | 343; 353 |
| docs/ADR-002..008 | ALLOWED | 302-308 |
| docs/research/PROVEN_KNOWLEDGE_LAYER_PATTERNS.md | ALLOWED | 433 |
| config/config.schema.yaml, default.yaml, strings.en.yaml, v6-defaults.json, v6_1-core-defaults.json, profiles | RESTRICTED | 274-286 |
| business_formula_library/* | RESTRICTED | 48-57 |
| skills knowledge-lifecycle / semantic-layer / domain-pack-contract / test-golden | RESTRICTED | 169 / 218 / 148 / 239 |
| domain/packs/* | RESTRICTED | 448-476 |
| poc/golden/*, poc/v6_1_core_validation/* (holds CORE-METRIC-01 harness) | RESTRICTED | 524-554 |
| V6_REQUIREMENTS_TRACEABILITY.md; V6_CONTRADICTION_AND_GAP_REGISTER.md; V6_ROADMAP_AND_OPEN_GAPS.md; V6_SKILL_INVOCATION_MATRIX.md; RESEARCH_KNOWLEDGE_BASE.md | RESTRICTED | 359; 355; 361; 362; 434 |
| AUTO_RAG_ARCHITECTURE_v5.md; V6_1_CORE_ARCHITECTURE_AND_RESEARCH.md; V6_1_REUSE_AND_BENCHMARK_MATRIX.md; docs/audit/*; docs/history/*; provenance/*; source_v6/* | HISTORICAL | 311; 337; 340; (dirs); 591-602 |

Not mapped in this pass (verify before citing): FIXTURES.md row (contracts glob = ALLOWED), V6_1_PHASE_BENCHMARK_PROTOCOLS.md, V6_1_BENCHMARK_RESULTS.md, V6_PROOF_RESULTS.md, AutoRAG_Knowledge_Layer_Refresh_Research.md. They are cited below only as pointers for CORE-METRIC-02; status unconfirmed.
RESTRICTED files need their condition met before use (repo CLAUDE.md "Kit policy"); the condition text is not restated in this map.

### 1b. Requirement IDs

| ID | One-line requirement | file:line | G3 or later |
|---|---|---|---|
| CORE-METRIC-01 | Deterministic bounded SQL metric vs independently computed expected value | I/poc/v6_1_core_validation/run_core_harness.py:82-86 | existing limited proof (G3 row :10) |
| CORE-METRIC-02 | Held-out semantic challenge (distinct counts, grain, fanout, SCD, date intervals, balances, authority/date conflicts) | I/docs/V6_1_PHASE_BENCHMARK_PROTOCOLS.md:17-19; V6_2_MODULE_STAFFING.md:10 | planned, G3 (G2/G3/G4 per staffing) |
| B1 | Typed semantic registry (facts/measures/metrics/relationships) | I/docs/contracts/TRACEABILITY.md:15 | G1 schema/planner + G3 end-to-end |
| B3 | Atomic refresh/rollback | TRACEABILITY.md:17 | execution evidence at G5 (contradiction, see 10) |
| M5 | (atomic-refresh related) | TRACEABILITY.md:22 | G5 |
| M7 | (knowledge related) | TRACEABILITY.md:24 | G3/G4 |
| M3 | additivity/grain related | TRACEABILITY.md:20 | G1 |
| M11 | - | TRACEABILITY.md:28 | G9/G10 |
| SEM-ADD-001 | additivity vector | SEMANTIC_CONTRACT.md:259 | G3 test (additivity) |
| SEM-RAT-002 | ratio metric vector | SEMANTIC_CONTRACT.md:260 | G3 |
| SEM-GRAIN-006 | grain vector | SEMANTIC_CONTRACT.md:267 | G3 |
| SEM-ID-007 | id/exact metric resolution vector | SEMANTIC_CONTRACT.md:268 | G3/G1 |
| SEM-R7-022 | R7 vector | SEMANTIC_CONTRACT.md:273 | planner (G1/G4) |
| SEM-M3-016 | M3 vector | SEMANTIC_CONTRACT.md:277 | G1 |
| MSG-SEM-01..06 | semantic refusal/ambiguity messages | SEMANTIC_CONTRACT.md:244-249 | texts not read; G1/G4 |
| PUB-ATOM-001 | atomic generation publish vector | PUBLICATION_CONTRACT.md:171 | G3 test (atomic build); G5 refresh |
| PUB-CRASH-011 | crash recovery vector | :184 | G3/G5 |
| PUB-REV-012 | revoke state survives rollback | :185 | G5 (ACL) |
| PUB-STALE-007 / -024 / -025 | stale / max_age vectors | :178, :179, :180 | G5 (refresh) |
| PUB-PART-006 | partial failure keeps active generation | :177; V6_3_START_HERE.md:33 (first G5 refresh WO needs partial-failure test) | G5 |
| PUB-CONC-016 | concurrent commit | :176 | G5 |
| PUB-MIG-009 | migration | :182 | G3 (OI-19 schema_version) |
| PUB-DUR-022 | durability | :194 | G3/G5 |
| PUB-FEAS-023 | feasibility (repo has proof `R/proofs/prove_pub_feas_023.py`, test `R/tests/test_pub_feas_023.py`) | :195 | G1 |
| MSG-PUB-01 | "latest" refused within max_age | PUBLICATION_CONTRACT.md:150-161 | G5 |
| MSG-PUB-02 | refresh failed or partial | :150-161 | G5 |
| MSG-PUB-03 | cancelled | :150-161 | G5 |
| MSG-PUB-04 | data age | :150-161 | G5 |
| MSG-PUB-05 | schedule not registered | :150-161 | G5 |
| MSG-PUB-06 | past max_age, all answers from source blocked | :150-161; precedence :161 | G5 (OD-05) |
| OD-05 | past max_age or age unknown: block all; "latest" refused | I/docs/OPEN_ITEMS.md:149; ACCESS_CONTRACT.md:110 | G5 (refresh); G3 stores generation/watermark it needs |
| K8 | refresh never overwrites admin edit; conflict raised if data contradicts | KNOWLEDGE_LAYER_SPEC.md:169 | G3 (owner field) / G5 refresh |
| OI-10 | `knowledge.summary_grains` undefined | OPEN_ITEMS.md:23 | G3 |
| OI-19 | `schema_version` + migration | OPEN_ITEMS.md:32 | G3 |
| OI-15 | load on source | OPEN_ITEMS.md:28 | G3 |
| V6-05 | pack/global/company source-authority model + no-code approval; exit "Owner-approved authority precedence, version/conflict UI and rollback semantics" | OPEN_ITEMS.md:87 | G3 (open) |
| V6-06 | typed formula AST; "current formula library is inert" | OPEN_ITEMS.md:88 | G3 (open) |
| D15 | synonyms from evidence only | OWNER_DECISIONS.md:77 region (D15); SEMANTIC_CONTRACT.md:72 | G3 |
| D28 | `auto_build.max_build_hours`; previous version stays live | OWNER_DECISIONS.md:99 | G3 (build) |
| QP-14 / R16 | dimension history: as-of join on fact date when effective dates exist | SEMANTIC_QUERY_PLANNER.md:41, :88 | G4 planner (G3 must store the dates) |
| D-01..D-10 | domain pack contract checks (manifest keys, core_contract, formula tokens, active_variant, additivity declared, plugin sha256) | DOMAIN_PACK_CONTRACT.md:110-119 | G3 pack provenance (implemented in `R/engine/pack_validator.py`) |
| Skill rule | "a document outside the authoritative folder never changes a definition"; "Every build or refresh creates a new knowledge version; nothing is edited in place" | .claude/skills/knowledge-lifecycle/SKILL.md:8,12 (RESTRICTED) | G3 |
| Skill rule | publish gate: checks pass, closed-period regression unchanged, golden questions not regressed; "Rollback is one call and restores answers exactly (E13)" | SKILL.md:13-14 | G3 |

Gate-split facts: V6_3_START_HERE.md:75 puts update/insert/delete/schema/ACL, live query, CT expiry, snapshot fallback, cache invalidation and rollback at G5.

## 2. Data model the kit expects

### 2a. Typed registry (SEMANTIC_CONTRACT.md §1, lines 55-72)
- Dimension (:60): `entity_id`, `source_table`, `primary_key`, `attributes`, `role_playing_aliases`, optional `effective_date_columns: tuple[str,str]` (valid_from, valid_to).
- Fact (:64): `fact_id`, `grain_keys`, `time_column`, `time_grain`, `completeness` (complete/sample), `version_column`, `default_version_filter`.
- Measure (:66): `measure_id`, `home_fact`, `column_ref`, `unit`, `additivity_by_dimension`.
- Metric (:68): `metric_id`, `name`, `unit`, `direction`, `formula_ast`, `formula_variants`, `active_variant`, `where_predicate`, `combinable`, `trust_level`, `evidence_refs`.
- Relationship (:70): `rel_id`, `from_table`, `from_cols`, `to_table`, `to_cols`, `cardinality`, `trust_level`, `corroboration_flags`.
- Synonyms: evidence only (:72). Formula/predicate validation (:81-102): no raw SQL, no nested aggregates, DAG check, unit propagation. Additivity precedence (:104-108): non_additive > semi_additive > additive. Metric resolution order (:147): exact id or verified-admin, installed pack, authoritative document, evidence synonym, ambiguity (R9). Grain/additivity inference (:168-170).

### 2b. Knowledge item layers (KNOWLEDGE_LAYER_SPEC.md)
- L1 grain statement (:103); L2 additivity (:119); L4 verified query `verified_by`, `verified_at` (:132); trust levels "Verified (proof) / accepted (calibrated) / inferred / low / conflicting / unknown" (:134); per-item `owner: system | admin` (:169); manifest holds "versions, hashes of every file, source fingerprints, config hash" (:152-170 layout); definition source order (:59-65).
- Version/publish fields: generation record `manifest_sha256`, `committed_at`; tables `generations`, `active_generation`, `generation_watermarks`, `refresh_checkpoints`, `refresh_runs` in `meta.sqlite` (PUBLICATION_CONTRACT.md:66); generation files (:54): semantic_model.yaml, ext/*.yaml, verified_queries.yaml, rules.md, glossary.yaml, registry.sqlite, index/fts5_<source_id>.sqlite, build_report.json, manifest.json (SHA-256 of every file); `knowledge.format_version` default `ossie-0.3+cx1` (config.schema.yaml:1205).
- Pack (manifest keys required, `R/engine/pack_validator.py:23-31`): `id`, `version`, `core_contract`, `languages`, `files`, `plugins`, `golden_tests`; plugin entry has `sha256` (kit manifest `domain/packs/contact_center_wfm/manifest.yaml`, plugins lines); pack definitions required sections (`pack_validator.py:32-43`): pack, standard_fields, time_grains, entities, relationships, validation_rules, kpis, glossary, calendar, answer_rules; additivity grammar `additive | semi_additive:(avg|first|last) | non_additive[:...]` (`pack_validator.py:47-49`).
- Fields named in the G3 row with NO field definition found in any ALLOWED/RESTRICTED file read: `effective_from`/`effective_to` for a knowledge fact or definition (only dimension `effective_date_columns` :60 and fact `version_column` :64 exist), `scope` on a definition, `authority` rank, `source` on a definition (only `evidence_refs`, `trust_level`, `owner`), formula/provenance hash on a metric (only per-file manifest SHA-256 and plugin `sha256`). grep for `effective_from|effective_to|supersed|authority precedence` over docs/, contracts/, config.schema.yaml and domain/packs returned only the unrelated lines listed in section 10.

### 2c. Conflicts between kit files
- Registry fields vs pack fields: SEMANTIC_CONTRACT Metric `formula_ast` (typed AST, :68) vs pack KPI formula as token string checked by `_check_formula_tokens` (pack_validator.py:71, allowed funcs :45); REUSE_MAP.md:38 says pack formula logic is custom tokenizer.
- Direction enum: SEMANTIC_CONTRACT `higher_better|lower_better|neutral` (:68) vs `pack_validator.py:46` `higher_better|lower_better|target_band|none`.
- Trust-level names: KNOWLEDGE_LAYER_SPEC:134 (Verified/accepted/inferred/low/conflicting/unknown) vs join labels in code `verified-proof|inferred|corroboration_needed|rejected|ambiguous` (`R/engine/join_evidence.py:31-35`).
- KNOWLEDGE_LAYER_SPEC.md:3 is v5.3 and :223-225 says "Preserve this v5.3 specification as historical context", yet KIT_FILE_MAP.md:322 labels it ALLOWED.

## 3. Conflict and precedence rules
- What the kit states: documents outside the authoritative folder "only corroborate or flag conflicts" (KNOWLEDGE_LAYER_SPEC.md:139; SKILL.md:12 "Conflicts block dependent answers"); a verified (admin) definition changes only by an admin (SKILL.md:12); refresh changes only system-owned items, conflict raised if data contradicts an admin edit (KNOWLEDGE_LAYER_SPEC.md:169); definition source order (:59-65) = view/report/query-history SQL, authoritative documents, installed industry file, model-drafted knowledge confirmed by data, generic templates; metric resolution order (SEMANTIC_CONTRACT.md:147) = exact id/verified-admin, pack, authoritative document, evidence synonym, ambiguity; planner `planner.default_version_rule` default `latest_approved` (config.schema.yaml:2311); fact `default_version_filter` (SEMANTIC_CONTRACT.md:64).
- Two facts, same subject+scope, overlapping effective dates, or different authority: NO kit rule, message ID or test vector found in the files read. V6-05 is open (OPEN_ITEMS.md:87). CG02 in V6_CONTRADICTION_AND_GAP_REGISTER.md:6 names authority rules vs model-drafted content as a gap. Only partial rule: R16 as-of dimension history (SEMANTIC_QUERY_PLANNER.md:41).
- Message IDs shown to users found: MSG-PUB-01..06 (stale/latest, PUBLICATION_CONTRACT.md:150-161), MSG-SEM-01..06 (SEMANTIC_CONTRACT.md:244-249), MSG-ACC-01..06 (ACCESS_CONTRACT.md:165-170). No `MSG-*` ID for source/effective-date/authority conflict found (grep MSG-KNW/KNOW/CONF in docs returned nothing). Message texts in `config/strings.en.yaml` not read for these IDs.
- Repo pack messages used by `validate_pack`: MSG-PAK-07..44 (`R/engine/pack_validator.py` throughout, e.g. MSG-PAK-16 bad additivity, MSG-PAK-25/26 variants).
- Precedence of freshness messages: past max_age -> MSG-PUB-06; otherwise "latest" within max_age -> MSG-PUB-01 (PUBLICATION_CONTRACT.md:161).

## 4. Atomic build, rollback, publication
- Staging `staging/<run_id>/` then committed `v<NNN>/` (PUBLICATION_CONTRACT.md:48-69); global commit mutex `meta.commit.lock` + `BEGIN IMMEDIATE` (:58); rebase merge rule (:60); Windows durability order write temp, flush, `os.fsync`, `os.replace`, manifest last, orphan sweep at startup (:65); one durable `meta.sqlite` transaction records generation, `active_generation`, watermarks, checkpoints, runs (:66); reader pins and GC (:67-69); crash recovery (:73-85); revocation state kept outside rollback (:83-85); `auth_acl.sqlite` outside versioned snapshots (ACCESS_CONTRACT.md:83).
- Per-source lease/lock (:100-104); policy precedence (:94-99); complete-snapshot delete reconciliation, no-prune, fail_closed (:105-107); backup/restore (:115-130); P4 rollout (:134-146).
- max_age / OD-05: ACCESS_CONTRACT.md:110 (`supports_live_revalidation` false: snapshot-bounded up to `max_age_hours`, "latest" refused, all refused past max_age); table rows :106-110; epoch-bound cache key :97 = `SHA256(normalized_question + principal_id + role_scope_hash + knowledge_version + acl_epoch + source_watermark)`.
- Rollback: SKILL.md:14 one call; V6_3_START_HERE.md:13; revoked access never restored (SKILL.md:16).
- Publish gate for new version: SKILL.md:13.
- Config keys: PUBLICATION_CONTRACT.md:16-44 (see section 7).

## 5. Existing proof
- CORE-METRIC-01: `I/poc/v6_1_core_validation/run_core_harness.py:82-86` — SQL `SELECT COALESCE(SUM(amount),0) FROM sales WHERE region=? AND status=? AND day=?` (:83), `assert q0 == expected_east and q0 > 0` (:85), `checks.append("CORE-METRIC-01")` (:86). In-memory SQLite, 50k synthetic rows (poc README:5). Listed in `results.json:24`, `V6_PROOF_RESULTS.md:45`, `README.md:54`, `V6_1_BENCHMARK_RESULTS.md:26`. It proves one fixed aggregate equals independently generated expected value. It has no pack, version, effective-date, authority, additivity, grain or provenance test.
- CORE-METRIC-02 must add (V6_1_PHASE_BENCHMARK_PROTOCOLS.md:17-19, "future semantic challenge"): held-out metrics covering distinct counts, grain, 1-to-many fanout, slowly changing definitions, date intervals, balances/stock, authority/date conflicts; exact output parity with reference SQL and EXPLAIN; "zero false joins, zero invalid non-additive aggregation, zero LLM calls on approved metric route".
- Repo `autorag/`: grep for `CORE-METRIC` in `R/` returned no hits. Repo rule ids seen: `CORE-DISC-01` (`R/config/g1_config.yaml:244` area, `audit_rule_id`).
- Repo tests partially related: `R/tests/test_pack_validator.py` (pack provenance D-01..D-10), `test_g2_join_evidence.py`, `test_g2_discovery.py`, `test_g2_catalog_golden.py`, `test_pub_feas_023.py`. No knowledge-layer, versioning, publish, rollback or conflict test exists in `R/tests/` (grep `knowledge|refresh|max_age|MSG-PUB` in `R/engine` and `R/tests` found only `test_check_kit.py:239` `refresh.sql_stale_behavior`).

## 6. Reusable repo code
- `R/engine/pack_validator.py` (453 lines): `PackValidationResult` (:54, fields valid, pack_id, version, errors, warnings, disabled_kpis, disabled_plugins, declared_terms), `_check_formula_tokens` (:71), `_validate_plugin_entry` (:114; plugin `sha256` check via `hashlib.sha256` :139-141), `validate_pack(pack_dir, core_version)` (:172); `CORE_CONTRACT_VERSION = "1.1.0"` (:19); uses `packaging` Version/SpecifierSet and `get_message`. Gives G3: pack manifest/definition validation, additivity grammar, formula token check, variant checks, plugin hash check (pack provenance).
- `R/engine/config.py` (~620 lines): `EngineConfig` (:83), `ConfigService` (:274) with `get` (:88 on EngineConfig), `load` (:539), `save` (:554), `get_message` (:580, module :609), `get_engine_setting` (:614), `get_prompt` (:619), `safety_floor` (:344), `engine_setting` (:360), `_build_field_spec` (:119) builds pydantic fields from schema, `_validate_and_build` (:434). Gives G3: schema-driven settings validation and messages.
- `R/engine/audit.py` (482 lines): `AuditStore` (:218), `ensure_schema` (:256), `record_event` (:360), `verify_chain` (:419); hash chain via `_compute_event_hash` (:188, SHA-256 canonical JSON, `prev_event_hash`), append-only triggers; `redact_*` (:74-114). Gives G3: pattern for append-only hash-chained SQLite table; audit of publish events (event schema is fixed to egress-style columns: kind, rule_id, pid, protocol, remote_ip, remote_port, details_json).
- `R/engine/discovery.py` (984 lines): `Snapshot` model (:103) fields `dialect`, `tables`, `views`, `procedures`, `foreign_keys`, `blind_spots`, `queries_used`; `TableInfo` (:67): `schema_name`, `name`, `columns`, `primary_key`, `unique_keys`, `indexes`, `row_count`, `comment`, `samples`; `ColumnInfo` (:46): `name`, `type_name`, `nullable`, `ordinal`, `sensitive`, `sensitive_reason`, `unreadable`, `checked`, `key_few_values`, `not_comparable`, `fill_rate`, `distinct_count`, `min_value`, `max_value`, `comment`; `ViewInfo` (:79) `definition`; `ForeignKeyInfo` (:92) incl. `disabled`, `not_trusted`; `BlindSpot` (:36) `reason_id`, `message`, ... `scan()` (:972), written as JSON by `_write` (:963, `model_dump_json(indent=2)`), name template `discovery_snapshot_v{version}.json` (`R/config/g1_config.yaml:245`, `first_version: 1` :247). Snapshot has NO schema_version field and no content hash.
- `R/engine/join_evidence.py` (~900 lines): `JoinEdge` (:55) fields `rel_id`, `from_schema/table/cols`, `to_schema/table/cols`, `alias`, `cardinality`, `bridge_allocation_rule`, `trust_level`, `accepted`, `status_text`, `sources`, `role_playing`, `competing_group`, `corroboration_flags`, `inclusion`, `orphan_rows`, `checked_rows`, `key_domain`, `child_distinct`, `overlap`, `chance_p`, `evidence` (`Evidence` :46 `kind, ok, value, count, total, detail`); `JoinEvidence` (:88) `edges`, `blind_spots`, counters; `propose_joins` (:876); `hypergeometric_right_tail` (:149); labels `verified-proof`, `inferred`, `corroboration_needed`, `rejected`, `ambiguous` (:31-35); label set at :678-692, `accepted = label == VERIFIED` (:721). Field names match Relationship in SEMANTIC_CONTRACT.md:70 (`rel_id`, `from_cols`, `to_cols`, `cardinality`, `trust_level`, `corroboration_flags`).
- How G2 feeds G3 (fields only): `TableInfo.primary_key`/`unique_keys` -> Fact `grain_keys` candidate; `ColumnInfo.type_name`/`min_value`/`max_value`/`distinct_count` -> time column and effective-date column candidates; `ForeignKeyInfo` + `JoinEdge` -> Relationship rows; `JoinEdge.trust_level` -> registry `trust_level`; `JoinEdge.evidence`/`inclusion` -> `evidence_refs`; `ViewInfo.definition` -> definition source order item 1 (KNOWLEDGE_LAYER_SPEC.md:59). Discovery does not output additivity, grain statement, or authority (REUSE_MAP.md:46 lists grain/additivity inference as a "must be written" component).
- No code in `R/engine` for: versioned store, generations, manifest hash, rollback, effective-date/authority conflicts, formula AST (grep above).
- Other modules present: `sensitive.py`, `sql_guard.py`, `sql_connector.py`, `egress_guard.py`, `model_adapter.py`, `discovery_report.py`, `discovery_cli.py`, `company_api_tls.py`, `tds_tls.py`; `R/tools/manifest.py` (SHA-256 + licence verifier, REUSE_MAP.md:39), `R/tools/config_loader.py`.

## 7. Settings (key, default, config.schema.yaml line of `default:`)
Kit schema is nested by section (`knowledge:` header :1122, `refresh:` :1258, `planner:` :2292, `backup:` :2716, `auto_build:` :662, `verifier:` :2805, `answer:` :2319).

| Key | Default | Line |
|---|---|---|
| knowledge.domain_packs_folder | domain/packs | 1125 |
| knowledge.active_domain_pack | '' | 1135 |
| knowledge.deleted_rows_full_check | weekly | 1149 |
| knowledge.versions_to_keep | 10 (range [2,60] per PUBLICATION_CONTRACT.md:16-44) | 1159 |
| knowledge.business_profile | null | 1172 |
| knowledge.model_knowledge_probe | true | 1182 |
| knowledge.model_draft_max_kpis | 60 | 1192 |
| knowledge.format_version | ossie-0.3+cx1 | 1205 |
| knowledge.subject_area_max_tables | 10 | 1215 |
| knowledge.embedding_model_path | models/bge-m3 | 1228 |
| knowledge.arabic_normalisation | true | 1238 |
| knowledge.summary_grains | list (anchor `&id012`; OI-10 says undefined) | 1248 |
| refresh.semantic_drift_threshold | 0.2 | 1261 |
| refresh.mode | scheduled | 1278 |
| refresh.daily_time | 02:00 | 1288 |
| refresh.sql_schedule | daily_time | 1298 |
| refresh.sql_max_age_hours | 24 | 1308 |
| refresh.sql_retries / sql_retry_delay_min | 3 / 15 | 1321 / 1334 |
| refresh.sql_stale_behavior | fail_closed (locked per PUBLICATION_CONTRACT.md) | 1349 |
| refresh.documents_schedule / _max_age_hours / _retries / _retry_delay_min / _stale_behavior | daily_time / 24 / 3 / 15 / fail_closed | 1360 / 1370 / 1383 / 1396 / 1411 |
| refresh.per_source_overrides | [] | 1422 |
| refresh.retry_count / retry_wait_min / incremental | 3 / 15 / true | 1432 / 1445 / 1458 |
| refresh.require_benchmark_pass / schema_change_check | true / true | 1468 / 1478 |
| refresh.lease_ttl_sec / heartbeat_interval_sec / host_mode | 300 / 30 / catch_up_on_wake | 1488 / 1501 / 1517 |
| planner.min_coverage_pct / default_version_rule | 100 / latest_approved | 2295 / 2311 |
| backup.folder / daily_time / keep_count | backups / 03:30 / 14 | 2719 / 2729 / 2739 |
| auto_build.max_build_hours | 6 | 845 |
| verifier.timeout_ms / decimal_abs_tol / percent_abs_tol | 5000 / 0.005 / 0.0005 | 2808 / 2821 / 2834 |

- Repo `R/config/*.yaml` (g1_config.yaml, g0_proofs.yaml): the grep for knowledge/refresh/max_age/stale/generation/publish/effective found only path defaults to the kit schema/defaults/strings/packs folder (g1_config.yaml:5-17) and `discovery_report` snapshot naming (:245-247). Repo config loads the kit schema as its settings source (g1_config.yaml:5), so knowledge/refresh keys come from the kit schema.
- Line-number conflict: PUBLICATION_CONTRACT.md:16-44 cites `config.schema.yaml:131` (versions_to_keep), `:135` (format_version), `:143-158` (refresh.*), `:231-232` (planner), `:280-282` (backup); the actual file has them at 1159, 1205, 1278-1458, 2295/2311, 2719-2739 (contract numbers are stale/for a flat layout).
- New keys G3 would need: none are named in the kit files read for effective-date/authority/scope/version-comparison behaviour (no key found for conflict policy, authority ranking, overlap tolerance, provenance-hash algorithm, or conflict-message toggles). OWN-10 requires admin-editable settings for every such value (repo CLAUDE.md). Keys already named in contracts but missing from the schema: PUBLICATION_CONTRACT.md:16-44 lists `refresh.lease_ttl_sec`, `heartbeat_interval_sec`, `host_mode` (present :1488-1517, so present). OI-10 `knowledge.summary_grains` and OI-19 `schema_version` remain undefined (OPEN_ITEMS.md:23, :32). `knowledge.format_version` exists (:1205).

## 8. Reuse map and installed dependencies
REUSE_MAP rows (`I/docs/REUSE_MAP.md`, row line numbers):
- :15 Semantic layer/metrics: `dbt-semantic-interfaces 0.10.5` (Apache-2.0) + `pydantic 2.14.4` (MIT); design refs WrenAI, Cube, Malloy, Boring Semantic Layer, Apache Ossie `0.1.1`; risk "Ossie is pre-1.0 incubating". dbt-semantic-interfaces is not in the repo pins.
- :12 SQL safety: `sqlglot 30.40.0` (MIT); :16 Query planner: `sqlglot 30.40.0`, "Deterministic typed-query compilation and grain/fanout guards must be written".
- :13 Discovery/profiling: SQLAlchemy 2.1.10 + datasketch 2.0.0 + rapidfuzz 3.14.7 planned; :14 G2 row "no new dependency", datasketch/rapidfuzz NOT used in G2.
- :36 Config parsing and version checks: `pyyaml 6.0.4` + `packaging 26.4` (PEP 440).
- :21 Keyword/FTS: stdlib `sqlite3` FTS5 (public domain). :26 Scheduler: APScheduler 3.11.3 + Alembic (MIT). :33 Audit: `structlog 26.1.0` + append-only SQLite table.
- :38 Pack formula logic: custom tokenizer (`pack_validator.py`); :39 SHA-256 + licence verifier custom (`R/tools/manifest.py`); :46-50 "must be written" components include #4 "Transactional Staged Refresh & Atomic Generation Promotion" and #2 planner with "authority/effective-date/grain conflict rules".
- No REUSE_MAP row for: dedicated JSON-schema library, date/interval library, formula-evaluation library, or general versioning library. Alembic (:26) is the only migration tool named. Hashing = stdlib `hashlib` (used at REUSE_MAP.md:32 and `pack_validator.py:139`).
- Status words: all rows are "pinned choice"; rejected rows exist only for dbatools (:30). Licence/offline flags per row as quoted above.

Installed in repo (`R/pyproject.toml`, 5-16): `SQLAlchemy==2.1.10`, `sqlglot==30.40.0`, `pydantic==2.14.4`, `structlog==26.1.0`, `python-tds==1.17.1`, `pyOpenSSL==26.5.1`, `truststore==0.10.5`; Python >=3.12. `R/requirements-ci.txt` (hash-pinned) additionally lists `pyyaml==6.0.4`, `packaging==26.4`, `pytest==9.2.0`, `psutil==7.0.0`, `keyring==25.7.0`, `cryptography==51.0.1`, `pymssql==2.4.8`, `httpx==0.29.0`, `idna==3.22`, `pydantic-core==2.50.5`. Stdlib covers `sqlite3`, `hashlib`, `json`, `datetime`, `os.replace`. `R/manifests/offline_manifest.json` top keys: `schema_version`, `generated_utc`, `evidence_anchors`, `assets`; licence file `R/manifests/LICENCES` exists (contents not read here). Not installed: dbt-semantic-interfaces, Alembic, APScheduler, datasketch, rapidfuzz, docling, fastembed, lancedb. Note `pyyaml`/`packaging` are imported by the engine (`pack_validator.py:10-12`) but absent from `pyproject.toml` dependencies (only in requirements-ci.txt).

## 9. Carried G2 items (WO-G2-DISC-STAMP.md:66-87) — needed by G3?
- Settings page (G7): no — UI belongs to G7; G3 only supplies keys.
- Product unlock of SQL Server loopback: no — G3 reads the snapshot, not the live connection.
- MinHash/fuzzy scoring and calibration: no — affects join detection quality only; G3 consumes existing labels.
- Interactive review/accept UI: no — owner-facing UI is later; G3 stores accepted state as data.
- R19 candidate noise reduction: no — G2 candidate quality, not G3 storage.
- R15 config-cache same-size/same-mtime limit: yes — G3 adds config/schema files read with the same cache; a stale cache would hide changed knowledge settings.
- OWNER-SQL-02: no — SQL Server access gate, not G3.
- `g1_config.yaml` engine internals: yes — OWN-10: any G3 constants must be settings, not engine-internal literals; `test_literal_scan.py` scans `autorag/engine`.
- Challenger m1 (GUID/numeric/date key types): yes — date keys feed effective-date/time-column candidates and grain keys.
- m2 (declared FK with all-NULL child): no — relationship edge case in G2; G3 receives the label.
- m3 (unique indexes): yes — unique keys define grain candidates (`TableInfo.unique_keys`).
- m4 (other object types): no — G3 uses tables/views only.
- m5 (view on view of hidden table): yes — view definition is source-order item 1 and provenance must not leak hidden tables.
- m6 (engine constants become admin settings): yes — OWN-10 applies to every G3 constant.
- m8 (CLI accepts any SQLite path): no — discovery CLI input guard, not G3.
- S5 audit N1 and N4: not determined — the N1/N4 text is not in the lines read; mark "unknown, read WO-G2-DISC-STAMP.md before deciding".
- S8 limit: 8-digit mobiles: no — sensitivity pattern limit, not G3.
- S8 audit minors 2, 3, 4: not determined — text not read; "unknown".
(Item list per task summary of lines 66-87; line 87 is the G2 EXIT STAMP heading, 2026-12-16. Items marked "unknown" were not read in full.)

## 10. Open questions and contradictions
1. No kit rule for two facts with same subject+scope and overlapping effective dates or different authority; no message ID; V6-05 open (OPEN_ITEMS.md:87); G3 gate test "source/effective-date conflict test" has no vector (PUBLICATION_CONTRACT vectors :165-195 and SEMANTIC vectors :259-277 contain none).
2. No `effective_from/to`, `scope`, `authority`, `provenance hash` field in any registry/knowledge schema read (section 2b).
3. Gate split: G3 row requires atomic build/rollback (V6_2_GATES:10; V6_3_START_HERE.md:73) but TRACEABILITY.md:17,22 assigns B3/M5 execution evidence to G5; V6_3_START_HERE.md:75 places rollback at G5.
4. Kit file counts: KIT_FILE_MAP.md:5-9 says ALLOWED 54 / HISTORICAL 42 / RESTRICTED 152; PROJECT_HQ/06_KIT_USAGE.md:20-22 says ALLOWED 48 / RESTRICTED 150 / HISTORICAL 50 (248 files).
5. KNOWLEDGE_LAYER_SPEC.md ALLOWED in file map (:322) but self-labelled v5.3 "historical context" (:223-225); its gate wording at :207 ("No admin edit is overwritten in G3 refresh scenarios") uses older gate numbering (refresh is G5 now).
6. Definition order differs: KNOWLEDGE_LAYER_SPEC.md:59-65 (SQL, authoritative docs, pack, model, templates) vs SEMANTIC_CONTRACT.md:147 (verified-admin, pack, authoritative doc, synonym).
7. Config line cites in PUBLICATION_CONTRACT.md:16-44 do not match config.schema.yaml (section 7).
8. PRODUCT_GAPS_2026-12-14.md:55 records "OPEN_ITEMS.md:18 vs KNOWLEDGE_LAYER_SPEC.md:78" conflict (not expanded here).
9. Direction enum and trust-level vocab differ between SEMANTIC_CONTRACT, pack_validator and join_evidence (section 2c).
10. CORE-METRIC-02 acceptance: protocol file status (ALLOWED/RESTRICTED/HISTORICAL) unverified (section 1a); numeric thresholds beyond "zero ..." not stated.
11. OI-10 (`knowledge.summary_grains` undefined) and OI-19 (`schema_version`, migration) target G3 and are open; discovery snapshot JSON has no `schema_version` (discovery.py:103-110).
12. Repo `autorag/` has no knowledge-layer code, no CORE-METRIC id, no versioned store; `pyyaml`/`packaging` imported but not in `pyproject.toml` dependencies.
13. V6-06: formula AST open; kit formula library "inert" (OPEN_ITEMS.md:88); repo pack formulas are token strings (`pack_validator.py:71`) not AST.
14. REUSE_MAP.md:15 lists `dbt-semantic-interfaces` and Ossie (pre-1.0) as pinned choice; neither is installed or in manifests, and use vs custom registry (SEMANTIC_CONTRACT §1) is not decided in the files read.
