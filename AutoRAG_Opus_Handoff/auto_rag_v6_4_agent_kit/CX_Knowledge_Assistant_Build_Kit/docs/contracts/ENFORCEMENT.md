# Kit, Skill & Runtime Enforcement Contract (`M9`, `N1`)

**Status:** Frozen pre-G1 design contract (WO-K2, Fix Round 2).
**Kit sources used:**
- `docs/KIT_USAGE_POLICY.md` (`ALLOWED` — precedence & ALLOWED/RESTRICTED/HISTORICAL rules)
- `docs/KIT_FILE_MAP.md` (`ALLOWED` — authoritative status map of every kit file)
- `docs/REUSE_MAP.md` (`ALLOWED` — §1 pinned libraries, §2 6 must-write components, §3 licence traps)
- `docs/OWNER_DECISIONS.md` (`ALLOWED` — P1 offline, P2 domain-agnostic, P3 scheduled refresh, OWN-09 Tier-S/Tier-F)
- `docs/DOMAIN_PACK_CONTRACT.md` (`ALLOWED` — D-01–D-10 pack load validation)
- `docs/PRODUCT_GAPS_2026-12-14.md` (`ALLOWED` — M9, N1)
- `docs/contracts/FIXTURES.md` (`ALLOWED` — canonical synthetic fixtures `F1`, `F2`, `F3`)
- `docs/AI_TEAM_ROLE_SHEET.md` (`RESTRICTED: BUILD-RULE` — session role, single-worker, and PM authorization rules)
- `docs/V6_SKILL_INVOCATION_MATRIX.md` (`RESTRICTED: BUILD-RULE` — workflow-to-skill matrix under PM authorization)
- `config/config.schema.yaml` (`RESTRICTED: PRODUCT-ASSET` — P1/P2 conforming startup validation keys)
- `tools/check_agent_skills.py` (`RESTRICTED: TEST-ASSET` — read-only frontmatter check)

---

## 0. Config Key Map (`OWN-10` Admin-UI Settings) — Normative

Per `OWNER_DECISIONS.md` `OWN-10`, zero operational values may be hard-coded; every key below is exposed on the in-app Settings page with current value, default, recommended value, plain hover help, and validated safe range (locked safety floors are shown read-only with explanation).

| Config Key | Status | Admin Label | Plain Description (Hover Help) | Type | Default | Recommended | Safe Range | Settings-Page Group |
|---|---|---|---|---|---|---|---|---|
| `network.allowed_hosts` | Existing (`config/config.schema.yaml:53`) | Allowed hostnames / IPs | Hosts the app may contact at startup (`127.0.0.1` plus explicitly approved SQL hosts). | `list[string]` | `["127.0.0.1"]` | `["127.0.0.1"]` | Loopback + approved internal SQL hosts only | Settings > Network |
| `refresh.mode` | Existing (`config/config.schema.yaml:143`) | Refresh trigger mode | Default per-source refresh mode validated at startup (`scheduled` per P3). | `enum` | `scheduled` | `scheduled` | `[scheduled, manual, freshness_triggered]` | Refresh |
| `refresh.sql_stale_behavior` | Existing (`config/config.schema.yaml:149`) | Stale SQL safety policy | Refuses `"latest"` answers whenever SQL freshness cannot be proven. | `enum` | `fail_closed` | `fail_closed` | Read-only (locked safety floor: P3) | Refresh > Sources |
| `plugins.run_out_of_process` | Existing (`config/config.schema.yaml:270`) | Isolate domain-pack plugins | Runs optional domain-pack calculation plugins in an isolated worker process. | `bool` | `true` | `true` | Read-only (locked safety floor: plugin isolation) | Knowledge > Domain pack |
| `plugins.require_approved_hash` | Existing (`config/config.schema.yaml:271`) | Verify plugin file checksums | Refuses to load any domain-pack plugin whose SHA-256 differs from `manifest.yaml`. | `bool` | `true` | `true` | Read-only (locked safety floor: integrity) | Knowledge > Domain pack |

---

## 1. Work-Order Brief Contract — Normative

Every engineering work-order brief issued for G0–G10 must include two mandatory structured fields:
1. **`kit sources used`:** Explicit list of kit file paths. Every path must exist in `docs/KIT_FILE_MAP.md` and carry status `ALLOWED`, or `RESTRICTED` with its stated condition explicitly satisfied in the brief. Any path with status `HISTORICAL` is **forbidden** as a build or requirement source.
2. **`skills required`:** Explicit list of kit skills (`CX_Knowledge_Assistant_Build_Kit/.claude/skills/<name>/SKILL.md`) and installed workspace skills (`.claude/skills/<name>/SKILL.md`, repo-relative) mapped from `docs/V6_SKILL_INVOCATION_MATRIX.md`. Domain-specific packs are forbidden in core work orders except inside labelled example blocks (`P2`).

---

## 2. Worker Report Contract — Normative

Every worker completion report must include:
1. **`skills applied (steps + evidence)`:** Every skill from `skills required`, naming the exact steps executed from its `SKILL.md` and the artifact/command evidence produced.
2. **`kit sources cited`:** Confirmation that only brief-listed `ALLOWED` or condition-satisfied `RESTRICTED` paths were used.

---

## 3. Independent Auditor Gate — Normative

Before any work order passes audit:
1. The independent auditor runs `spec-to-code-compliance` (comparing code/docs against the frozen contract) and `differential-review` (inspecting the actual diff for scope, security, and regressions).
2. The auditor **fails** the work order immediately if any of the following occur:
   - An unlisted kit source was used.
   - Any `HISTORICAL` file in `docs/KIT_FILE_MAP.md` was cited as a requirement or implemented from.
   - Any skill in `skills required` was skipped or lacks step + evidence in the worker report.
   - Custom from-scratch code was written where `REUSE_MAP.md` §1 provides a pinned reusable component (outside the 6 must-write components in `REUSE_MAP.md` §2 without an approved ADR).
   - **Zero Hard-Coded Values / Non-Editable Settings (`OWN-10`):** Any hard-coded operational parameter, threshold, schedule, path, or label — or any setting lacking an in-app settings-page control with current value, default, recommended value, plain hover help, and safe range (or read-only display with explanation for locked safety floors) — is an automatic audit **FAIL**.
   - **Built-In Manual & Glossary (`OWN-10`):** At UI gates (`G7`/`G8`), any build missing the in-app manual covering every feature and setting, with a searchable index and plain-English glossary, is an automatic audit **FAIL**.
   - **Zero IT / Zero PC-Admin POC Boundary (`OWN-19`):** Any POC feature, test, or proof (G0–G10 Stage 1 POC) that requires IT action or PC administrator rights — such as elevated capture, OS firewall changes, share/folder ACL setup, certificate installs, driver installers, or remote desktop provisioning — outside sections explicitly marked `post-POC` is an automatic audit **FAIL** (`OWN19_ADMIN_OR_IT_REQUIRED_IN_POC`). POC egress proofs must use standard-user methods (`psutil` connection table, app `audit.sqlite`, and socket-guard logs).

---

## 4. Planned Automatic CI & Review-Record Checks — Normative

The following automated checks are planned for the build harness (execution evidence gated at G1/G3):
1. **Requirement-tagged tests coverage report:** Every gap/requirement ID (`B1–B3`, `M1–M11`, `N1`) and contract test ID (`SEM-*`, `ACC-*`, `PUB-*`, `ENF-*`, `OFF-*`) maps to automated test markers with `0` uncovered requirements.
2. **Dependency allow-list check vs `REUSE_MAP.md` §1:** Scans `pyproject.toml` / `requirements.txt` / wheelhouse against pinned packages and licences; rejects copyleft/unapproved packages (`Desbordante`, `QueryWeaver`, `DataLine`, `Soda Core`, `MetricFlow <0.209`).
3. **Review-record completeness check:** Extends `tools/check_review_record.py` to require `skills_required`, `skills_applied`, and `sources_used` fields on every review record, and to support both Tier-F (`Q28`) and Tier-S (`OWN-09`) review sequences. Implemented in `tools/check_review_record.py` (setup batch 2026-12-14): optional `tier` (`S`/`F`, default `F`); Tier-S = exactly 2 reviewers (`technical_reuse` + `value`) and events `need_value, reuse_search, security_review, committee, authorization, worker, validator, auditor_challenger, pm_last`, with data/ACL/security/dependency/offline/permissions/packaging/UI/gate-exit risk rejected; `skills_required` all present in `skills_applied`; `sources_used` kit paths; `own10_check` (`no_hardcoded_values`, `all_settings_admin_editable`, `evidence`) with both flags true in a final record. Schema: `docs/V6_3_REVIEW_RECORD_SCHEMA.json`.

---

## 5. Runtime Startup Enforcement (`M9`, `N1`) — Normative

At application startup (before serving UI, API, or scheduled jobs), the engine executes a fail-closed startup gate:
1. **Config Schema & `P1`/`P3`/`N1` Validation:** Validates active config against `config/config.schema.yaml`. Rejects out-of-range values, wrong types, non-allowlisted public hosts in `network.allowed_hosts`, overrides of locked `refresh.sql_stale_behavior: fail_closed`, or any attempt to activate inert historical `config/v6-defaults.json` options (`private_lan`, `public_import`).
2. **Domain Pack Validation (`D-01..D-10`):** Validates `manifest.yaml` hashes (`plugins.require_approved_hash: true`), `core_contract` semver range, formula allowlists, `active_variant`, and plugin I/O isolation (`plugins.run_out_of_process: true`, `docs/DOMAIN_PACK_CONTRACT.md` §6). Invalid packs are refused; invalid KPIs/plugins are disabled with a plain explanation.
3. **Core-Purity Word Check (`D-08`):** Automated test check scans `engine/` identifiers and string literals for pack-declared/domain-specific terms (`RETAIL_MIN` end-to-end execution proves `P2` at `E15`).

---

## 6. Acceptance Test Vectors (`ENF-*`)

Minimum required: 3 positive, 3 negative, 2 adversarial. All fixtures defined in `docs/contracts/FIXTURES.md`.

| ID | Category | Gap IDs | Fixture & Domain | Scenario & Input | Expected Value & Source |
|---|---|---|---|---|---|
| `ENF-WO-001` | positive | M9 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | Work-order brief lists `docs/REUSE_MAP.md` (`ALLOWED`), `config/config.schema.yaml` (`RESTRICTED` with P1/P2 condition), and repo-relative `skills required`; worker report logs steps + evidence. | Brief & worker report pass pre-audit completeness check — Source: hand |
| `ENF-DEP-002` | positive | M9 | `F2.fact_tickets` — Example (domain: IT Helpdesk Tickets) | Wheelhouse manifest contains only pinned `REUSE_MAP.md` §1 dependencies (`SQLAlchemy 2.1.10`, `sqlglot 30.40.0`, `pymssql 2.4.8`, `FastAPI 0.168.0`, `psutil 7.0.0` per `D-REUSE-06`). | Dependency allow-list check passes (`0` unapproved/copyleft packages) — Source: hand |
| `ENF-START-003` | positive | N1 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | App starts with `network.allowed_hosts: ["127.0.0.1"]`, `refresh.mode: scheduled`, `refresh.sql_stale_behavior: fail_closed`, and valid pack (`D-01..D-10`). | Startup validator passes; engine binds `127.0.0.1` — Source: hand |
| `ENF-HIST-004` | negative | M9 | `F2.fact_tickets` — Example (domain: IT Helpdesk Tickets) | Work-order brief or contract cites `docs/AUTO_RAG_ARCHITECTURE_v5.md` (`HISTORICAL` in `KIT_FILE_MAP.md`). | Auditor & `CHECKS.md` gate fail immediately with `HISTORICAL_SOURCE_FORBIDDEN` — Source: hand |
| `ENF-SKILL-005` | negative | M9 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | Worker report omits `property-based-testing` from `skills applied` even though it was in `skills required`. | Auditor gate rejects submission (`MISSING_REQUIRED_SKILL`) — Source: hand |
| `ENF-CFG-006` | negative | N1 | `F2.fact_tickets` — Example (domain: IT Helpdesk Tickets) | Startup config sets `network.allowed_hosts: ["api.openai.com"]` or overrides locked `refresh.sql_stale_behavior: allow_stale`. | Startup validator fails closed with `MSG-OFF-03` naming the invalid field — Source: hand |
| `ENF-REUSE-007` | adversarial | M9 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | Worker introduces `Desbordante` (AGPL-3) or writes a custom SQL parser instead of `sqlglot 30.40.0` without an ADR. | Dependency allow-list + `differential-review` reject PR (`UNAPPROVED_DEPENDENCY` / `REUSE_VIOLATION`) — Source: hand |
| `ENF-PACK-008` | adversarial | N1 | `F2.fact_tickets` — Example (domain: IT Helpdesk Tickets) | Tampered domain pack modifies `plugins/calc.py` hash without updating `manifest.yaml` SHA-256, or imports `socket` inside a plugin. | Startup `D-01/D-05` check (`plugins.require_approved_hash`) refuses pack/plugin and logs security event — Source: hand |
| `ENF-OWN10-009` | negative | N1 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | A PR introduces a hard-coded threshold in `engine/` (not editable on Settings page) OR omits a setting/feature from the built-in manual and glossary at UI gate `G7`/`G8`. | Auditor gate fails submission immediately (`OWN10_HARDCODED_OR_UNDOCUMENTED_SETTING`) — Source: hand |
| `ENF-OWN10-010` | positive | OWN-10 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | Settings page lists every key of `config/config.schema.yaml` with admin label, description, default, recommended value, range, group and tier, and the built-in manual index and glossary contain an entry for each feature and setting. | Gate G7/G8 `OWN-10` check passes: 0 keys missing metadata, 0 operational literals found by the `engine/` scan, locked floors shown read-only — Source: hand |
| `ENF-OWN10-011` | adversarial | OWN-10 | `F2.fact_tickets` — Example (domain: IT Helpdesk Tickets) | A threshold hides behind a default argument (for example `timeout=30`) in `engine/` and one glossary page is deleted; the settings page still looks complete. | Auditor gate fails with `OWN10_HARDCODED_OR_UNDOCUMENTED_SETTING` — Source: hand |
| `ENF-NOIT-012` | negative | M9, OWN-19 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | A POC work order, test, or proof requires IT action or PC-admin rights (for example elevated capture, OS firewall rule, driver installer, or role-folder setup) outside a section marked `post-POC`. | Auditor gate and `CHECKS.md` Check 12 fail immediately (`OWN19_ADMIN_OR_IT_REQUIRED_IN_POC`); standard-user `psutil`, audit log, and socket-guard proof passes — Source: hand |
