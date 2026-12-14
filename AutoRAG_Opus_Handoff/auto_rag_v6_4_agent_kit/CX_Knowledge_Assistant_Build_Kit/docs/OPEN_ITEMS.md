# Open items

Known open items, each with a severity, the gate by which it must be decided and an owner. **Read this before you start any task** (CLAUDE.md, HANDOFF). Add what you find; never delete a row, move it to the closed table with the decision that closed it.

- **Precedence:** ranks as "other specs". A decision recorded in `docs/OWNER_DECISIONS.md` wins over a row here.
- **Severity:** P1 = could stop a gate or produce a wrong number; P2 = must be fixed before the stated gate; P3 = tidy-up, any time.
- **Owner:** lead = the lead architect (D10); builder = the building agent; key agent = the separate key agent (`docs/KEY_AGENT_BRIEF.md`); owner = the product owner; IT = the company's IT.
- **Sources:** the stamp audit of kit v5.5 (git 2f2b870, 12 Dec 2026; sections S3, S4, S7 and findings N1-N14) and the earlier audits in `docs/audit/` (history, cited as evidence only: K-xx and P-xx ids).

## Open

| ID | Item | Source | Severity | Decide by | Owner |
| --- | --- | --- | --- | --- | --- |
| OI-01 | **Settings tiers (Basic / Advanced).** 198 settings (recounted in B1; was 185) and no tier marking beyond the screen path; a non-technical admin cannot tell which few matter. Assign a tier to every key and show only Basic by default **G1 schema work order (final challenge #2 + stamp-fix):** add `admin_label`, `description`, `default`, `recommended`, `range`, `group` and `tier` to ALL keys of `config/config.schema.yaml`: 198 existing keys (68 are in the K2 Config Key Maps, 130 are not) plus 25 new G1 keys from the K2 maps (incl. `OWN-14..18`, `B2`, `B6`, DBA caps, `app.deployment_mode`) = 223 keys (aligning `sources.max_rows` / `sources.max_concurrent_queries` with `max_rows_per_query` / `max_parallel_queries`); fix typing gaps reported by the challenge (`auto_build.random_seed` and `model.seed` need ranges; `run_window_start`/`run_window_end` should be `time`), verified by `tools/check_kit.py` (`OI-02`). | Audit v6 K-20, P2-11; stamp S4; start-audit-A #5 | P1 | G1 (schema work order before any screen is built) | lead |
| OI-02 | **Kit consistency script** `tools/check_kit.py`: schema vs `default.yaml`, profiles, every `group.key` named in docs, counts in README/PRD/CHANGELOG, links. Run at every gate. About 14 drift instances were found by hand | Audit K-23; stamp S4 | P1 | G0 (a G0 builder item in SPIKE §7) | builder |
| OI-03 | **Generic contract validator** for packs (rules D-01 to D-10). `domain/packs/contact_center_wfm/tools/validate_pack.py` is CC-specific (it demands `channels`, `wfm_methods`, `activity_groups`) and gives 25 errors on `contract_test_minimal`. Write a generic validator and keep the CC one under a CC name | Stamp N12 | P2 | G1 (first G1 test of "core works with no pack") | builder |
| OI-04 | **Generic "why" algorithm spec.** Architecture §4 has one paragraph; `DIAGNOSTIC_VALIDATION.md` is CC maths. Mark W needs a generic algorithm on a non-CC held-out database | Stamp design judgement; S7 | P1 | G3 (spec before G4 starts) | lead |
| OI-05 | **Free-text retrieval over database columns (notes).** **Policy resolved by `OD-01` (2026-12-14):** per-source admin setting `sources.index_db_free_text` (default `false`; ON for synthetic dev tests; turning on requires privacy warning, ACL scope, and retention/deletion rules). Remaining engineering item: implement the retention/deletion UI and pipeline before enabling on company data (`SEMANTIC_CONTRACT.md` §7). | Stamp N3; `OD-01` | P2 | G4 (pipeline before company enablement) | lead |
| OI-06 | **Context budget.** `retrieval.full_context_max_tokens` 8,000 + `retrieval.context_tokens` 6,000 = 14,000 of the 16,384-token window leaves about 2,400 for prompt, question, examples and answer. Confirm the numbers, or change them, in the G2 bake-off | Stamp N13 | P2 | G2 (bake-off) | builder, lead |
| OI-07 | **Offline dependency check.** The in-process network guard does not cover native child processes (llama-server, ODBC drivers, a future browser). Add a script that runs all tests with networking blocked (network namespace or firewall rule) and a per-dependency telemetry review. Docling/OCR/tokenizer model files must be bundled and listed in ADR-003 | Stamp S3 note 2 | P2 | G2 | builder |
| OI-08 | **`active_domain_pack: none`** is a new value (D23) used by the no-pack arms. Confirm at G2 that it is enough for mark K arms and E15, or replace it | Kit v5.6 (architect) | P3 | G2 | lead |
| OI-09 | **Answer cache test.** The wording is fixed (cleared at every refresh, never used for a period that includes today). Add the test: such a question is never served from the cache, and a scope change never shares an entry | Stamp N2; THREAT S5 | P2 | G2 | builder |
| OI-10 | **`knowledge.summary_grains`** has no defined use: "speed aid, never a source of numbers". Define a use (for example, pre-aggregation for retrieval ranking only) or remove the key | Stamp N4; audit P2-9 | P3 | G3 | lead |
| OI-11 | **Terminology residue** in lower-precedence files: `COMPANY_PROFILE_SPEC.md` import row ("high-confidence inference" is not a v5 level) and its sample YAML (`trust: verified` with `approval: A-0007`); `SEMANTIC_QUERY_PLANNER.md` §1 "Declared by: Pack" for additivity, grain and metric (v5 learns these). Fixed already: ARCHITECTURE C16, ADR-001 | Stamp N10 | P3 | Any time | lead |
| OI-12 | **Circular diagnosis validation.** Planted data and plugins share formulas, so a pass proves consistency, not truth (`DIAGNOSTIC_VALIDATION.md` §8). The key agent's non-CC planted problem (mark W) gives the independent test; the CC chat is also circular | Audit K-10; stamp S7 | P2 | G4 | key agent, lead |
| OI-13 | **Arabic or transliterated table and column names.** CC_POC_DIRTY has Arabic text values, not names. Include such names in one dev or held-out database | Audit K-26; stamp S7 | P2 | G1 | key agent |
| OI-14 | **Weak genericity test data.** RETAIL_MIN has 3 tables and 2 measures. The held-out databases are the real genericity test; do not claim "any industry" from RETAIL_MIN | Stamp S7 | P3 | G1 | lead |
| OI-15 | **Load on the source system.** Run window, parallel-query limit and statistics push-down exist; a measured test on a live OLTP source does not. Measure the query load of a full build and a refresh | Audit K-18; stamp S7 | P2 | G3 | builder, IT |
| OI-16 | **Mock intranet injection page.** `poc/mock_website/mock_intranet.py` has no page with injection text, which threat S7 needs. Add it when the Web Reader is built | Audit K-15; stamp S4, S7 | P2 | Before the Web Reader (after G4, D17) | builder |
| OI-17 | **Faithfulness judge runtime cost** (architecture stage 14): one more model call per answer sentence. Measure at G4 and decide whether it runs live or only at test time | Stamp S7 | P3 | G4 | builder |
| OI-18 | **Backups.** **Policy resolved by `OD-06` (2026-12-14) & `B3` (2026-12-15):** off-box company network folder (`backup.folder` on LAN allow-list) with app-level AEAD encryption, separate-custody offline recovery key, and clean-host restore drill (`PUBLICATION_CONTRACT.md` §4, `PUB-DR-015`). Remaining item: implement and run the G9/G10 restore drill. | Audit K-25; stamp S7; `OD-06`; start-audit-B B3 | P2 | G9 (before company data) | lead |
| OI-19 | **`schema_version` and migration** for config files and the engine's local store, so an upgrade never breaks a stored knowledge version or user list | Stamp S7 | P2 | G3 (versioning) | builder |
| OI-20 | **Per-user sessions.** `network.client_token` is superseded by per-user signed `itsdangerous` sessions (`ACCESS_CONTRACT.md` §5.5). Per `OWN-15`, the engine binds strictly to `127.0.0.1` only (NO LAN web hosting). | Stamp S7; THREAT S8; `OWN-15` | P2 | G4 / G8 | lead |
| OI-21 | **Arabic glossary native review.** The 166-term CC glossary has Arabic names marked by confidence but no native-speaker review | CHANGELOG v5.4; stamp S7 | P2 | Product phase (Arabic questions are deferred, D5 / `OWN-16`) | owner |
| OI-22 | **Data-protection note.** A short note for the company: what personal data the build reads, what is stored, retention, who can see it (`privacy.mask_customer_data` is ON by default per `OWN-17`, with a privacy warning on disabling) | Stamp S7; `OWN-17` | P2 | Before company data | owner, IT |
| OI-23 | **IT facts for the company move:** shared PC host & `OD-08` access mode (`OWN-15`), optional approved company model API LAN host (`OWN-14`, if enabled), real table list, and users-table hashing if `sql_table` is used (local app accounts always, no AD per `OWN-18`). Not needed before G4 (PRD "Open points") | Stamp S2; `OWN-14`, `OWN-15`, `OWN-18` | P3 | Product phase (before Stage 2) | IT, owner |
| OI-24 | **Mockup redraw.** The v5 screens (Business profile, Connect, Choose, Build progress, Build report, "What I know about your business", Exception list, Users) are redrawn in the mockup style at the product phase; the old interview screens are not built | CLAUDE.md; stamp S7 | P3 | Product phase | owner, builder |
| OI-25 | **Pack coverage gap.** The CC pack covers about 75% of the field against the 80% target in `KNOWLEDGE_LAYER_SPEC.md` §0b and D12. The gap list is in `CX_WFM_RESEARCH_NOTES.md`. Accepted by the architect under D10 (recorded here, N9); no gate depends on the last 5% | Stamp N9; CHANGELOG v5.4 | P3 | Any time | lead |
| OI-29 | **Business profile delivery (F4).** Say where the fixed business-profile file lives for the builder's dev runs and that the harness injects it for held-out runs (one sentence in SPIKE section 4 output contract or the key-agent brief). Not needed for G1 (no model) | Stamp re-audit F4 | P2 | Before G2 | lead |
| OI-30 | **`none` and the model-knowledge probe (F5).** With `active_domain_pack: none` and `model_knowledge_probe: true`, does step 3 still draft a model file for a CC database? State it for the main arm and for mark K(a); extend OI-08 | Stamp re-audit F5 | P2 | Before G2 | lead |
| OI-32 | **Cosmetic tidy (F7).** KLS:218 "A1-A3" (A3 no longer exists); EVALUATION E11 note names CP-02 but the list names CP-04, 05, 08, 09; G0 row lists "spike profile" as a builder item though `config/profiles/spike.yaml` exists (the item is to confirm its keys); add the C-01 follow-up test (contact data in results at G2) as an open row | Stamp re-audit F7 | P3 | Any time | lead |
| OI-33 | **In-chat file uploads deferred past G8 (PM ruling 2026-12-15).** The Attach button in chat (`PRD.md:233,450`, `uploads.*`) is hidden and in-chat attachments are out of scope through G8. Any future release must add a file-parsing, size-cap, temp-file cleanup, and prompt-injection isolation (`S22`) contract before enabling. | `PROJECT_HQ/13_USER_DISCOVERY.md` §C(b)#2, §D#4 | P2 | Post-G8 (if requested) | lead |

## Closed in kit v5.6 (kept for the record)

| ID | Item | Source | Severity | Closed by | Owner |
| --- | --- | --- | --- | --- | --- |
| C-01 | N1: locked "never shown" rule for phone, email, ID versus masking off (D6) | Stamp N1 | P1 | D26: secrets never indexed, sent or shown; contact data never indexed or sent to the model, but may appear in results; schema help, architecture §3.2, KLS, THREAT S19, CLAUDE.md rule 5, spike mark S. Builder adds a test with contact data in results at G2 | lead |
| C-02 | N2: "today's numbers are always live" versus answer cache | Stamp N2 | P2 | Wording in schema, PRD and THREAT S5 (open follow-up: OI-09) | lead |
| C-03 | N5: which machine runs the G2 bake-off, M8 and A5 | Stamp N5 | P2 | SPIKE §6 and marks A5, M8: an existing machine, results indicative until hardware is bought (D4); PRD POC plan | lead |
| C-04 | N6: human-step wording in four places | Stamp N6 | P2 | PRD Lifecycle Manager text, ARCHITECTURE C14, DOMAIN_PACK_CONTRACT upgrade rule, PLUGIN_SECURITY_MODEL code approval: admin-owned items are never overwritten; everything else re-proves automatically | lead |
| C-05 | N7: PRD "other packs out of scope" versus D12 | Stamp N7 | P3 | PRD Out-of-scope list | lead |
| C-06 | N8: PRD "Decisions awaiting your approval (v3.1)" not marked resolved | Stamp N8 | P3 | Marked resolved with the place of the answer | lead |
| C-07 | N10 (part): ARCHITECTURE C16 "S1-S18"; ADR-001 "Phase 1 bake-off" | Stamp N10 | P3 | Fixed (rest: OI-11) | lead |
| C-08 | N11 and v6 P1-13: no key for the model seed or the consistency check's second seed; no build time cap | Stamp N11, S4 | P2 | D28: `model.seed`, `auto_build.max_build_hours`; second seed = `model.seed` plus 1 | lead |
| C-09 | N12 (part): `name_ar` required in pack KPIs | Stamp N12 | P3 | DOMAIN_PACK_CONTRACT: a name per data language is optional (rest: OI-03) | lead |
| C-10 | N14: "A3" has no row; "R" collisions | Stamp N14 | P3 | A3 removed from SPIKE and PRD UAT-02 (M10 held-out); the refresh mark is always written "mark R" | lead |
| C-11 | v6 P1-12: no table of the required setup inputs; over-broad architecture sentence about admin answers | Stamp S4 | P1 | D27: PRD "Setup checklist (configuration only)"; architecture §0 | lead |
| C-12 | S3 note 1: in-house LAN model option not recorded | Stamp S3 | P2 | D22 | lead |
| C-13 | S3 note 3: pymssql (LGPL) allowed while ADR-003 needs owner approval | Stamp S3 | P3 | D22; ADR-003 | lead |
| C-14 | S2: no record of the §10 and architecture §12 sign-off | Stamp S2 | P1 | D22 | lead |
| C-15 | B4: industry-first step (D12) in no gate | Stamp B4 | P1 | D23: first G2 stage; SPIKE §2, §3, §5 (K), §7, §8; KLS §0b; schema help | lead |
| C-16 | B5: recall mark 85 versus 90; calibration help per type versus pooled | Stamp B5 | P1 | D24 | lead |
| C-17 | B6, B7: E7 with a deferred test; E11 with deferred features; promotion rule at a customer | Stamp B6, B7 | P1 | EVALUATION E7, E11, rules; D29 | lead |
| C-18 | B8, B9, B10: approval sequence; who writes harness and keys; G1 item types | Stamp B8-B10 | P1 | D22, D25 (`KEY_AGENT_BRIEF.md`, SPIKE §4 output contract, G0 row), SPIKE G1 row and scoring appendix | lead |
| C-19 | B1, B2, B3: stale week-by-week plan reference; audit in the reading list; no open-items file | Stamp B1-B3 | P1 | CLAUDE.md, HANDOFF, this file | lead |
| OI-26 | F1: PRD risk row 6 repeated the pre-D29 rule "every evaluation gate" | Stamp re-audit F1 | P3 | PRD.md risk row 6 now reads "goes live only if the publish gate passes (architecture §3.8); gate runs use the full evaluation" | lead |
| OI-27 | F2: number of held-out databases with a planted problem stated two ways | Stamp re-audit F2 | P2 | **Decided by the lead architect (D10): EVERY held-out database gets one planted problem for mark W.** SPIKE section 3 (non-CC row and the all-databases line), section 4 and mark W, and KEY_AGENT_BRIEF item 1 aligned | lead |
| OI-28 | F3: CLAUDE.md rule 12 "the one required admin step" | Stamp re-audit F3 | P3 | Reworded to "the one setup step that blocks chat" | lead |
| OI-31 | F6: who confirms the builder's plan (lead versus owner) | Stamp re-audit F6 | P3 | SPIKE status line now says "the owner or the lead confirms it" | lead |
# v6 review overlay (new top-priority open items)

See `V6_REQUIREMENTS_TRACEABILITY.md` for binding owner Q26a/Q26b and Q09/Q13/Q18/Q19/Q22-Q25. **Q26a/Q26b: RESOLVED 2026-12-14 - binding per `00_OPUS_HANDOFF.md:38,40` and ADR-004:3** (the older wording is superseded for the connector boundary and "latest" semantics; proof items stay open): ~~Proposed architecture is not yet owner-approved as governing implementation.~~ These are unresolved proof items; do not convert them to assumptions:

| ID | Open item | Required evidence / owner decision |
| --- | --- | --- |
| V6-01 | Windows standard-user launch and SQL Server driver/SSO support under no-install/no-admin constraints | Clean PC pilot; confirm whether company auth needs pre-existing driver or managed client library; no policy workaround |
| V6-02 | User identity/permissions for any multi-assistant or enterprise shared mode | Approved identity provider and ACL source; per-row/document/column tests before any LAN exposure |
| V6-03 | Live “latest” SQL/cache behavior across multiple sources | Source watermark and ACL epoch capabilities; Q26b harness currently demonstrates only synthetic SQLite protocol, not product connector |
| V6-04 | Local model and embedding candidates/resources | Named hardware, pinned model/license, local-only cold/warm evaluations in English and Arabic-mixed source data |
| V6-05 | Pack/global/company source-authority model and business-owner no-code approval | Owner-approved authority precedence, version/conflict UI and rollback semantics |
| V6-06 | Formula engine typed AST implementation and migration | Formal units/grains/timezones/additivity/null/zero/cycle contract plus independent vectors; current formula library is inert |
| V6-07 | Full CC/WFM plugin code and manifest integrity | Missing plugin entry files must be supplied or an ADR must approve a replacement; no plugin code is in this archive |
| V6-08 | Optional website import with offline default | Admin one-shot network gate, URL/domain restrictions, source snapshot, no silent outbound calls |
| V6-09 | Enterprise 3–4k staff / 300–700 concurrency target | Separate authorized server/deployment design, load generator, hardware/topology and measured SLO; no current claim |
| V6-10 | Required independent auditor | Run `.claude/agents/independent-auditor.md` (supersedes deprecated `.claude/agents/senior-rag-auditor.md`) on the complete updated kit and attach its independently produced report; manager verdict is not the sub-agent report |
| V6-11 | Security/packaging/license approval | Windows signing/App Control, dependency/model SBOM, local secret store, backup/restore, incident response, all exact-version notices |
| V6-12 | Controlled ChatGPT benchmark | Non-confidential approved data only, outside runtime; define prompts, sample, scoring, leakage controls and attribution before comparison |

---


## Batch B1 status notes (2026-12-14)

Fixed in B1 (no product code; docs, pack metadata and POC harness checks only):
- Plugin contract: `DOMAIN_PACK_CONTRACT.md` section 5, `plugins/SPEC.md` and the `definitions.yaml` diagnosis `effect_field` names now use one signature set (SPEC is the reference). Plugin code still does not exist (V6-07 stays open).
- `manifest.yaml`: the three plugin entries are marked `status: planned_not_implemented`; sha256 stays empty until each plugin is built under the gate process (V6-07).
- Formula library: README and coverage-and-limitations carry a HISTORICAL / NON-AUTHORITATIVE notice; `cc-wfm-crosswalk.json` flags WFM-013. The annex content itself is untouched and still stale (V6-06 stays open).
- Harness honesty: CORE-FRESH-01 now asserts a stale-epoch cache entry is not served and is evicted, against a harness-local reference cache (not a product cache; V6-03 stays open). Q26b "failed stage" now stages a real failing transaction and asserts the active snapshot is unchanged (still in-memory SQLite, not a product connector). Check-count mismatch (7 vs 6) fixed. POC sqlite files are opened read-only in `mock_intranet.py` and `build_golden.py`. `test_upstream_regressions.py` is collectable by unittest, no nested transaction, and covers both the failed-poll and the complete-poll branch.
- PRD: settings count corrected from 185 (8 locked) to 198 (11 locked), recounted from `config/config.schema.yaml`.

Still open after B1 (outside B1 scope): the old 185 count remains only in historical records (`CHANGELOG.md`, `docs/audit/` notes), left unchanged on purpose; `MANIFEST.sha256`, the ZIP and `INDEX.md` are stale until regenerated; the formula annex is not corrected, only quarantined; validate_pack.py is still WFM-specific.


## Batch B2a status notes (2026-12-14)

Added in WO-B2a (3 `contact_center_wfm` plugins + unit tests + `plugins/SPEC.md` addendum + `manifest.yaml` hashes):
- **Runtime plugin isolation not built (`docs/PLUGIN_SECURITY_MODEL.md:7-13`):** The out-of-process worker (`python -I -S -B`), PEP 578 audit hook, and timeout/memory job limits are NOT built in WO-B2a and MUST gate any future engine plugin loader.
- **`docs/DIAGNOSTIC_VALIDATION.md:74` timing-residual wording defect & signal limitation (v5 A1):** The literal wording "sum of interval terms minus the window terms" scales with interval count because ln-ratios are not additive across intervals, and a signed mean lets opposite misallocations cancel. Per WO-B2a v5 amendment A1, `wfm.driver_decomposition` implements the weighted mean absolute deviation `timing_residual = sum_i(w_i * |total_i - window_total|)` with `w_i = (offered_i * aht_i) / sum(offered * aht)`. Limitation: `timing_residual` is an intraday dispersion **signal** (`claim_level <= L2`), not proof of misallocated staff — intraday demand shifts under flat staffing also trigger `"intraday mismatch"`.
- **Backlog upstream date completeness (v5 A2/A3):** `wfm.backlog_flow` uses `weekday` (`0..6`, Monday=0) and checks per-row identity plus chain continuity (`closing_backlog[i] == opening_backlog[i+1]`), with no calendar date field in the plugin schema. Upstream callers must still enforce contiguous date completeness and chronological ordering (chain continuity catches value gaps or misordered days with changing backlogs, but cannot detect missing zero-net-flow calendar dates or swapped identical-backlog days).
- **End-to-end integration & genericity unproven (v5 A5):** WO-B2a delivers pack-local calculation primitives only; end-to-end RC1–RC5 diagnosis integration in the runtime engine and non-WFM reuse remain unproven until the engine and non-CC pack exist.
- **Minor (`backlog_flow.py:81`):** Absolute tolerance `1e-9` used for float identity/continuity checks is currently undocumented in `plugins/SPEC.md` (tidy-up, P3).

## Phase-2 review pointers (2026-12-14, Kit Fix K1)

- **Product contract gaps (`docs/PRODUCT_GAPS_2026-12-14.md`):** Ranked findings `B1–B3`, `M1–M11`, `N1` with `file:line` evidence and fix proposals — **to resolve in design work order WO-K2 before G1**.
- **Reuse map & PM decisions (`docs/REUSE_MAP.md`):** Pinned library/model choices, 6 must-be-written components, licence/offline traps, and binding `D-REUSE-01..05` decisions.
- **AI team & 2-tier process (`docs/AI_TEAM_ROLE_SHEET.md`):** Role sheet (with 8 installed skills), active Tier-S (`OWN-09`) vs Tier-F review path, and human-only G8/G10 gates.
- **Checker follow-up (`OWN-09`, P2):** Update `tools/check_review_record.py` to accept the `OWN-09` Tier-S sequence (DONE in setup batch 2026-12-14: the checker validates `tier: S`).

## Core Design Contracts (WO-K2, pre-G1)

Frozen pre-G1 design contracts resolving `B1–B3`, `M1–M11`, and `N1` (docs-only; execution evidence remains gated at the later gates recorded in `docs/contracts/TRACEABILITY.md`):
- `docs/contracts/SEMANTIC_CONTRACT.md` (`B1`, `M1`, `M2`, `M3`, `M4`, `M7`, `M8`)
- `docs/contracts/ACCESS_CONTRACT.md` (`B2`, `M6`, `M10`)
- `docs/contracts/PUBLICATION_CONTRACT.md` (`B3`, `M5`, `M11`)
- `docs/contracts/ENFORCEMENT.md` (kit/skill enforcement + `M9`, `N1` runtime hooks)
- `docs/contracts/OFFLINE_RUNTIME_CONTRACT.md` (`M9`, `N1`)
- `docs/contracts/TRACEABILITY.md` (`B1–B3`, `M1–M11`, `N1` → contract sections & test IDs)
- `docs/contracts/FIXTURES.md` (canonical synthetic test fixtures `F1`, `F2`, `F3`)
- `docs/contracts/CHECKS.md` (read-only docs acceptance checks)

## OWNER DECISIONS REQUIRED

> **Status (2026-12-15):** `OD-01..OD-07` are **RESOLVED**. One new decision **`OD-08`** (shared-PC access mode: Remote Desktop vs Run-from-share, owner + IT, per `OWN-15`) is open and due **before P4 Stage 2** (does not block G0–G8).

| ID | Question | Resolution (Owner Decision + PM Ruling) | User Impact | Decide Before Gate |
|---|---|---|---|---|
| `OD-01` (`M8`) | ~~Should database free-text columns (e.g., ticket notes, order comments) be indexed for retrieval under an ACL-scoped corpus exception with retention/deletion rules, or remain excluded?~~ **RESOLVED 2026-12-14 (owner decision + PM ruling):** DB note/comment fields are searchable as a **per-source admin setting** (`sources.index_db_free_text`), **default OFF (`false`)**. Turning it on shows a privacy warning and requires ACL scope plus retention/deletion rules first. It is **ON for synthetic dev tests**. See `SEMANTIC_CONTRACT.md` §7 and Config Key Map. | Default `false` (OFF); ON for synthetic dev tests | Admin can enable per-source after privacy warning + ACL scope + retention/deletion rules. | Resolved |
| `OD-02` (`M11` / `P4`) | ~~Who are the named pilot users, and what are the exact measurable exit criteria for each P4 rollout stage (Stage 1: WFM team pilot; Stage 2: contact center; Stage 3: whole company)?~~ **RESOLVED 2026-12-14 (owner decision + PM ruling):** pilot users and exit criteria are **decided at G10**. The PM proposes measurable criteria (answer accuracy, correct refusals, admin tasks done without help) for owner sign-off. | Decided at G10 with PM-proposed measurable criteria | Pilot users and sign-off thresholds are finalized at G10 before each P4 stage. | Resolved |
| `OD-03` (`M11` / `P4`) | ~~Which always-on host and service account will run scheduled refreshes?~~ **RESOLVED 2026-12-14 by owner decision `OWN-11` (refined 2026-12-15 by `OWN-15`):** both modes exist as the admin setting `refresh.host_mode`; default `catch_up_on_wake` for `single_pc`, recommended `always_on_host` for shared PC. | `catch_up_on_wake` (`single_pc`) / `always_on_host` (shared PC) (`PUBLICATION_CONTRACT.md` §3) | Resolved; shared-PC installs recommend `always_on_host`. | Resolved |
| `OD-04` (`M6` / `M9`) | ~~Does enterprise SQL Server authentication require IT-preinstalled MS ODBC Driver 17/18 (`pyodbc` SSO/Kerberos), or is `pymssql 2.4.8` SQL auth sufficient?~~ **RESOLVED 2026-12-14 (owner decision + PM ruling):** **`pymssql` SQL user/password, no IT install.** | `pymssql 2.4.8` SQL user/password, zero IT install (`OFFLINE_RUNTIME_CONTRACT.md` §1) | Standard-user PCs connect with zero admin/IT driver install. | Resolved |
| `OD-05` (`M6`) | ~~For a source connector that does not support live ACL/deletion revalidation (`supports_live_revalidation = false`), should snapshot-bounded access be allowed up to `max_age_hours` (labelled `"snapshot-bounded"`) or refused altogether?~~ **RESOLVED 2026-12-14 (owner decision + PM ruling):** **snapshot-bounded access up to `max_age_hours`, then blocked; `"latest"` is always refused** (`fail_closed`). | Snapshot-bounded up to `max_age_hours`, then blocked; `"latest"` always refused (`ACCESS_CONTRACT.md` §4) | Users can read snapshot-labelled historical answers until `max_age_hours` expires, after which access is blocked until refresh. | Resolved |
| `OD-06` (`M11`) | ~~Where should off-box backups and the separate `revocation_ledger.jsonl` be stored, and what at-rest encryption mechanism (e.g., BitLocker/EFS vs application-level AEAD key in OS vault) is required?~~ **RESOLVED 2026-12-14 (owner decision + PM ruling; extended 2026-12-15 for `B3`):** backups and `revocation_ledger.jsonl` go to a **company network folder with app-level encryption (AEAD, key in Windows vault/DPAPI + separate-custody offline recovery key for replacement-host restore)**. The share host goes on the **LAN egress allow-list**. If the share is unreachable, **queue the backup and warn the admin; NEVER fall back to an unencrypted local copy**. See `PUBLICATION_CONTRACT.md` §4 and `OFFLINE_RUNTIME_CONTRACT.md`. | Company network folder + app-level AEAD (DPAPI + offline recovery key); share host on LAN allow-list; queue + warn if unreachable, never unencrypted local fallback | Backups and revocation ledger are encrypted off-box and recoverable on a clean replacement PC. | Resolved |
| `OD-07` (`M9` / `P1`) | ~~Should IT deploy optional administrator-managed Windows Firewall outbound block rules on top of the standard-user egress guard (`EgressGuard` + IP literal pass-through + `psutil` child watchdog)?~~ **RESOLVED 2026-12-14 (owner decision + PM ruling):** **OS firewall rules are optional, decided at company rollout (Stage 2+). The app's own egress guard is always on.** | Optional OS firewall at Stage 2+; app `EgressGuard` always on (`OFFLINE_RUNTIME_CONTRACT.md` §3) | Zero IT/admin firewall changes needed for POC; optional defense-in-depth at company rollout. | Resolved |
| `OD-08` (`M11` / `OWN-15`) | **Decide with IT before the shared-PC pilot:** for the ONE shared PC (no LAN web hosting, `127.0.0.1` only), will IT approve **(A) Remote Desktop** (`shared_pc_remote_desktop`, preferred & most secure) or **(B) Run-from-share** (`shared_pc_run_from_share`, requiring IT-set per-role Windows NTFS folders on immutable published generations, zero SQL creds on user PCs)? | **OPEN (Owner + IT)** — build supports both via `app.deployment_mode` (`OWN-15`); IT selects mode before shared-PC pilot | Determines whether multi-user access uses Remote Desktop on the shared PC or read-only Run-from-share with IT NTFS role folders. | Before P4 Stage 2 |
