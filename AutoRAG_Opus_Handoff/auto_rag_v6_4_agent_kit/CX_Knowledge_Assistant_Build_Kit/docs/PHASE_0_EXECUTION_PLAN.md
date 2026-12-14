# Phase 0 execution plan: Foundations - ON HOLD

> **On hold since 2026-12-11** (Plan B). Superseded for now by `docs/SPIKE_v5_AUTO_BUILD.md`.

**Status:** plan only. Nothing here has been built. Start only after explicit product-owner approval. Do not start Phase 1. No desktop interface in Phase 0.

**Goal of Phase 0:** a tested foundation the generic core can be built on: configuration with production-safe defaults and an isolated test profile, secrets and keys, the network guard, the core-purity check, the domain-pack loader, the three test databases, and an evaluation harness that reports each category separately.

**Order:** backlog numbering is kept. Execution follows dependencies: P0-01 → P0-02 → P0-10 → P0-03 → P0-04 → P0-05 → P0-06 → P0-07 → P0-11 → P0-08 → P0-09 (gate report). Every ticket follows the work protocol (work, challenge, audit, validate) with entries in `docs/worklog.md`.

**Environment:** the developer machine may use the internet to install tools. The **product** never does. All Python dependencies are pinned with hashes (`requirements.lock`, installed with `--require-hashes`) and mirrored into `vendor/wheels/` so installation on the engine machine works offline.

---

## P0-01 Repository skeleton

| Item | Detail |
| --- | --- |
| Objective | A clean repository layout that matches `CLAUDE.md`, with one command that runs every check offline |
| Create | `pyproject.toml`, `requirements.lock`, `vendor/wheels/` (pinned wheels with hashes), `engine/__init__.py`, `engine/connectors/__init__.py`, `tests/{unit,integration,golden,uat}/`, `tools/check.py` (runs ruff, black --check, pytest, purity check once it exists), `.gitignore` (excludes secrets, temp folders, `*.sqlite` outputs not in `poc/`) |
| Dependencies | None |
| Acceptance tests | `python tools/check.py` passes on an empty test suite; dependency install works with networking disabled from `vendor/wheels/` |
| Evidence | Command output; `pip install --no-index --find-links vendor/wheels -r requirements.lock` log with the network off |
| Done when | Layout matches CLAUDE.md; offline install proven; worklog entry |
| Risks / rollback | Wheel unavailable for macOS arm64 or Windows: pin an alternative version and record it in ADR-001. Rollback: delete the branch; nothing else depends on it |

## P0-02 Config service

| Item | Detail |
| --- | --- |
| Objective | Load and validate all 117 settings from `config/config.schema.yaml` and `config/default.yaml`; every module gets settings only from here |
| Create | `engine/config/schema.py` (schema to validator), `engine/config/loader.py`, `engine/config/errors.py` (plain-English messages), `tests/unit/test_config_*.py` |
| Dependencies | P0-01 |
| Acceptance tests | Valid default loads; a wrong type, out-of-range value or unknown key is refused with a message naming the setting; locked keys (`sources.require_read_only_account`, `temp_files.delete_after_use`, `plugins.run_out_of_process`, `plugins.require_approved_hash`) cannot be set to false; reading a key not in the schema raises an error |
| Evidence | pytest report; list of the 117 keys loaded |
| Done when | No module reads `os.environ` or literals for settings (purity check later adds a rule for this); worklog |
| Risks / rollback | Schema format ambiguity (types such as `list[string]`): define a small type grammar in `schema.py` and test every type used. Rollback: revert the module |

## P0-10 Config profiles (runs right after P0-02)

| Item | Detail |
| --- | --- |
| Objective | Production-safe defaults with an explicit, isolated test profile |
| Create | `engine/config/profiles.py`, `tests/unit/test_profiles.py` |
| Dependencies | P0-02 |
| Acceptance tests | With no profile, `app.test_mode` is false and `privacy.mask_customer_data` is true, `auth.hashing` is pbkdf2_sha256, allow-list is 127.0.0.1 only; with `poc_test.yaml`, exactly the listed keys change and `app.test_mode` is true; a profile cannot change locked keys; a profile key not in the schema is refused |
| Evidence | pytest report; a printed diff of default vs test-profile values |
| Done when | Test exceptions exist only in `config/profiles/poc_test.yaml`; worklog |
| Risks / rollback | Someone loads the test profile in production: TEST MODE banner (later phases) and a start-up log warning; refusal to load the test profile when a non-test database host is configured |

## P0-03 Secrets and keys

| Item | Detail |
| --- | --- |
| Objective | Store connection passwords and create the installation keys used for HMAC (local stores) and Ed25519 (exports) |
| Create | `engine/security/secrets.py` (OS key store via `keyring`: macOS Keychain, Windows Credential Manager), `engine/security/keys.py` (Ed25519 key pair, HMAC key, fingerprint), `tests/unit/test_secrets.py`, `tests/unit/test_keys.py` |
| Dependencies | P0-02 |
| Acceptance tests | Save and read a test secret; secret never appears in logs or files (scan); keys created once and reused; HMAC detects a one-byte change; Ed25519 signature fails after editing and recomputing SHA-256 (CP-04 basis); fingerprint is stable |
| Evidence | pytest report; disk and log scan output showing no secret strings |
| Done when | S10 and S18 foundations in place; worklog |
| Risks / rollback | `keyring` back-end missing in a headless session: fail with a plain message, never fall back to a plain file. Rollback: remove stored test entries with a cleanup script |

## P0-04 Network guard

| Item | Detail |
| --- | --- |
| Objective | No connection outside the allow-list, ever |
| Create | `engine/security/netguard.py` (wraps socket connect and name resolution; resolves names and checks resolved addresses; logs refusals), `tests/unit/test_netguard.py` |
| Dependencies | P0-02 |
| Acceptance tests | Connect to 127.0.0.1 allowed; a public address refused; an allowed name that resolves to a public address refused (DNS-rebinding fixture with a fake resolver); refusal logged; guard active before any other engine module is imported |
| Evidence | pytest report; log excerpt of refusals |
| Done when | S8 and S12 foundations in place; worklog |
| Risks / rollback | Libraries opening sockets through paths the wrapper misses: add a test that imports every dependency and checks no connection attempt happens; real enforcement proof comes with traffic capture in Phase 8 (UAT-23). Rollback: revert module |

## P0-05 Core-purity check

| Item | Detail |
| --- | --- |
| Objective | Fail the build if domain words appear in core code |
| Create | `tools/purity_check.py` (AST scan of identifiers and string literals in `engine/`; word list from the active pack's declared names plus the fixed domain list, minus the core vocabulary in `DOMAIN_PACK_CONTRACT.md` §1), `tools/purity_allowlist.yaml` (justified exceptions), `tests/unit/test_purity.py` with fixture modules |
| Dependencies | P0-01, pack files (read only) |
| Acceptance tests | Fixture with an identifier `queue_sla` fails; fixture with `interval_seconds`, `timedelta`, `conversation` passes; a word in a comment or docstring is ignored; allow-list entry without a reason is refused |
| Evidence | pytest report; check output on the real `engine/` folder (clean) |
| Done when | Wired into `tools/check.py`; worklog |
| Risks / rollback | False positives on common words: tune the core vocabulary list, never the pack list; every allow-list entry reviewed at the gate |

## P0-06 Pack loader and contract validation

| Item | Detail |
| --- | --- |
| Objective | Load and validate domain packs without any domain code in the core |
| Create | `engine/packs/loader.py`, `engine/packs/contract.py` (manifest and definitions models), `engine/packs/validators.py` (D-01 to D-06, D-09, D-10), `tests/unit/test_pack_loader.py`, `tests/fixtures/packs/` (broken packs: missing key, bad version range, formula using an undeclared field, missing additivity, unknown active variant) |
| Dependencies | P0-02 |
| Acceptance tests | `contact_center_wfm` 1.3.0 and `contract_test_minimal` both load; each broken fixture is refused with the expected D-code; plugin entries are read but **not executed** (execution is Phase 1) |
| Evidence | pytest report listing each D-code test |
| Done when | Both packs load through the same code path; worklog |
| Risks / rollback | Formula grammar too narrow for real KPIs: keep the grammar small and documented; complex logic goes to plugins |

## P0-07 Contact-center demo databases

| Item | Detail |
| --- | --- |
| Objective | CC_POC and CC_POC_VARIANT running on SQL Server, readable only by `poc_reader` |
| Create | `docs/runbooks/sqlserver_poc.md` (one page: Docker on the Mac mini, or a Windows PC fallback), `tools/db/verify_load.py` |
| Dependencies | P0-01, SQL Server available |
| Acceptance tests | Final SELECT of each script shows the expected row counts (fact_queue_interval 7,488; fact_agent_daily 2,583; fact_interaction 1,680); `poc_reader` has no INSERT, UPDATE, DELETE or ALTER rights (permission query); Arabic text reads back correctly |
| Evidence | Script output; permission query output; screenshot or text of an Arabic note read back |
| Done when | Both databases verified; worklog |
| Risks / rollback | SQL Server under Docker emulation on Apple silicon is slow or fails: use the Windows fallback and record it. Rollback: drop the databases |

## P0-11 Retail test database

| Item | Detail |
| --- | --- |
| Objective | RETAIL_MIN available for the genericity suite |
| Create | Uses `poc/retail_minimal/RETAIL_MIN_create_and_load.sql`; extend `tools/db/verify_load.py` |
| Dependencies | P0-07 |
| Acceptance tests | Tables `store` (3), `sales_daily` (42), `store_target_monthly` (3); reference SQL for R1, R2, R3 and R5 returns the golden values on SQL Server |
| Evidence | Script output |
| Done when | Verified; worklog |
| Risks / rollback | None significant; drop the database to roll back |

## P0-08 Evaluation harness

| Item | Detail |
| --- | --- |
| Objective | Run evaluation categories as separate gates and report honestly what was and was not run |
| Create | `engine/evaluation/categories.py` (E1-E16 definitions and gates from config), `engine/evaluation/harness.py`, `engine/evaluation/report.py`, `tests/golden/test_reference_sql.py` (runs `reference_sql.sql`, `reference_sql_variant.sql` and retail reference SQL against SQL Server and compares with the golden CSVs) |
| Dependencies | P0-02, P0-06, P0-07, P0-11 |
| Acceptance tests | All reference SQL results equal golden answers on CC_POC, CC_POC_VARIANT and RETAIL_MIN; categories with no implementation yet are reported as **not run**, never pass; a deliberately wrong golden value makes the harness fail (self-test) |
| Evidence | Category report (markdown) with run date, database, `engine/` hash |
| Done when | Report saved to `docs/uat-results.md` style table; worklog |
| Risks / rollback | Floating-point differences between SQLite and SQL Server: compare with each question's stated tolerance |

## P0-09 Gate 0 report

| Item | Detail |
| --- | --- |
| Objective | One page the product owner can approve |
| Create | `docs/gates/gate0_report.md`: what was built, every acceptance test with result and evidence link, open risks, ADR-001 confirmation (including licences of `cryptography`, `keyring`, `pymssql`, `pydantic`, `fastapi`) |
| Dependencies | All other P0 tickets |
| Acceptance tests | Independent auditor (not the author) signs the audit checklist; every P0 acceptance test listed with evidence |
| Evidence | Signed checklist in the report |
| Done when | Product owner approves Gate 0 |
| Risks / rollback | Gate fails: fix the failing tickets only; no Phase 1 work starts |

---

## Gate 0 criteria (from `backlog.md`)

Config, profile, guard, purity and pack-contract tests pass; CC_POC, CC_POC_VARIANT and RETAIL_MIN load; reference SQL matches all golden answers; ADR-001 confirmed; product-owner approval recorded.

## Explicitly out of Phase 0

Model runtime, plugin execution, discovery, planner, chat, Web Reader, desktop or admin screens, installers.
