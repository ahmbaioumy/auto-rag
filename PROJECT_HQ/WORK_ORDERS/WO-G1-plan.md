# Work Order Plan — `WO-G1` (Local Model + Read-Only SQL Connector & Core Config) — Revision 2

> **Status:** REVISION 2 (ADDRESSES FINAL 4 COMMITTEE RE-CHECK ITEMS: `NEW-A1`, `B4`, `B6`, `NEW-B`) — READY FOR PM STAMP (`OWN-20`). **Do NOT execute any step until `PROJECT_HQ/WORK_ORDERS/WO-G1-STAMP.md` is issued.**
> **Core Rule (`P2`):** Domain-agnostic core first (`autorag/engine/`); WFM is only the first use case and must not be special-cased in core code.

---

## PM RULINGS INCORPORATED (2026-12-15)

1. **Two-Milestone Gate Discipline (`B1` accepted; `V6_2_GATES_G0_G10.md:3,8`):** Split into **`G1 BUILD COMPLETE`** (all components, tests, and proofs requiring zero owner resources) and **`G1 EXIT`**, which stays **`HOLD`** until **(a)** a live read-only SQL Server test runs against an owner-authorized source (`OWNER-SQL-01`) and **(b)** the first clean-PC GitHub Actions CI run completes green after owner push approval (`OWNER-CI-01..03`).
2. **Single-GGUF Model Swap (`A3`/`B7`, `OWN-12`):** Use two real loopback `llama-server` configs on **two different `127.0.0.1` ports** backed by the **ONE** staged GGUF (`Qwen2.5-0.5B-Instruct-GGUF` `q4_k_m`, SHA-256 `74A4DA8C9FDBCD15BD1F6D01D621410D31C6FC00986F5EB687824E7B93D7A9DB`), switched by **config only** (zero code change, zero stubs). **A second GGUF download is NOT allowed in G1.**
3. **`sources.sql_driver` & `OI-35` Gate (`A-m1`):** Keep `pymssql` as the schema default (`D-REUSE-01`); add `python-tds` to `allowed` (`[pymssql, pyodbc, python-tds]`) **only behind a disabled locked flag** (`sources.python_tds_enabled: false`, `locked: true`) until live SQL Server TDS TLS proof passes; keep live SQL Server disabled (`sources.sql_server_enabled: false`, `locked: true`).
4. **Hardened Private CI (`A5`/`B5`, `OWN-13`):** GitHub-hosted `windows-latest`; hash-pinned `autorag/requirements-ci.txt` (`--require-hashes --only-binary=:all:`); model-free synthetic tests only; all GitHub Actions pinned by 40-char commit SHA; `permissions: { contents: read }`; `actions/checkout` `persist-credentials: false`; triggers `push` and `pull_request` on the private repo only; zero secrets. No push without explicit `OWNER_OK`.
5. **Bounded Resumable Turns (`A1`/`B7`/`NEW-B`):** Split into **13 resumable steps** grouped into **10 bounded worker turns (`W1–W10`)**, each `<= ~20 min` of agent work with an explicit **STOP / checkpoint** (one local commit per step) and strict topological dependency order (`EgressGuard`/`audit` built in Step 5 before any consumer step); long proofs run detached with measured timings.
6. **`C3` Closure Status (`B4` Rev 2 Ruling):** `C3` trust closure stays **`PENDING`** in G1. G1 proves only the component (`truststore` wired, ephemeral-CA positive/negative controls clearly labelled `"injected trust, not user-store evidence"`); `company_model_api` and `local_first_with_company_fallback` routes stay locked/disabled; `C3` closes only when the owner supplies a real company endpoint (`OWNER-C3-01`, not required for `G1 EXIT` per `V6_2_GATES_G0_G10.md:8`, `V6_3_START_HERE.md:71`, `12_START_STAMP.md:24`).

---

## 1. Plan Header — `WO-G1`

- **Tier:** `Tier-F` (Reason: per `14_AI_TEAM_ROSTER.md:61` and `OWNER_DECISIONS.md:11` (`OWN-09`), G1 is a **gate exit** and modifies **data/SQL connectors, ACL/security guards, dependencies, offline runtime, and config schema** — all Tier-F triggers).
- **Kit Sources:**
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/V6_3_START_HERE.md` (`ALLOWED`)
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/V6_2_GATES_G0_G10.md` (`ALLOWED`)
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/OWNER_DECISIONS.md` (`ALLOWED` — `P1–P4`, `OWN-09..OWN-21`, `D13–D28`)
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/REUSE_MAP.md` (`ALLOWED` — `D-REUSE-01..06`, 6 must-write components)
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/OPEN_ITEMS.md` (`ALLOWED` — `OI-01`, `OI-03`, `OI-13`, `OI-14`, `OI-35`, `C2–C4`)
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/OFFLINE_RUNTIME_CONTRACT.md` (`ALLOWED`)
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/SEMANTIC_CONTRACT.md` (`ALLOWED`)
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/ACCESS_CONTRACT.md` (`ALLOWED`)
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/FIXTURES.md` (`ALLOWED` — `F1` Retail Sales, `F2`, `F3`)
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/CHECKS.md` (`ALLOWED`)
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/config/config.schema.yaml`, `config/default.yaml`, `config/strings.en.yaml` (`RESTRICTED: PRODUCT-ASSET` — authorized for `OI-01` G1 schema alignment & `config-first` strings)
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/tools/check_kit.py` (`RESTRICTED: BUILD-RULE` — authorized for `OI-01` `OWN-10` metadata enforcement)
  - `PROJECT_HQ/12_START_STAMP.md`, `PROJECT_HQ/14_AI_TEAM_ROSTER.md`, `PROJECT_HQ/15_BRIEF_TEMPLATES.md`, `PROJECT_HQ/02_STRUCTURE.md`, `PROJECT_HQ/WORK_ORDERS/G0-EXIT-STAMP.md`, `PROJECT_HQ/WORK_ORDERS/G0-EVIDENCE.md`, `PROJECT_HQ/WORK_ORDERS/g0_evidence/staging_inventory.md` (`ALLOWED`)
  - Zero `HISTORICAL` sources used.
- **Required Skills:** `generic-core-boundary`, `config-first`, `test-golden`, `security-baseline`, `work-protocol`, `prd-guardian`, `local-llm-ops`, `sqlserver-readonly`, `audit-checklist`, `python-testing-patterns*`, `property-based-testing*`, `differential-review*`, `spec-to-code-compliance*`
- **OWN-10 / OWN-19 Checks:**
  - `OWN-10`: All **224 canonical settings** (`17` locked) in `config/config.schema.yaml` carry `admin_label`, `description`, `type`, `default`, `recommended`, `range`/`allowed`, `group`, `tier` (verified by `check_kit.py`); `autorag/engine/` reads exclusively via `autorag/engine/config.py`; all user-facing messages (`MSG-OFF-*`, `MSG-ACC-*`) come from `config/strings.en.yaml`; `test_literal_scan.py` enforces zero operational literals outside `config/`.
  - `OWN-19`: Standard Windows user only (`app.deployment_mode` locked read-only to `single_pc` during POC). Zero admin rights, zero MSI/ODBC installs, zero OS cert-store writes (`truststore` reads live Windows store read-only), zero OS firewall edits, zero `git push` without explicit `OWNER_OK`.
- **Rollback:** One local commit per step (`wo-g1-step-1` .. `wo-g1-step-13`). Roll back via `git revert <commit>` (or `git reset --hard <pre-WO-G1-commit>` before any owner-approved push). Staged wheels in git-ignored `autorag_staging/wheelhouse/` restore cleanly from `offline_manifest.json` + `manifest_anchor.sha256`. Kit edits are reversible via `git revert` + `restamp_kit.py`.

---

## 2. TEAM CARD — `WO-G1`

- **Worker Brief Header:** Briefs use `PROJECT_HQ\15_BRIEF_TEMPLATES.md`
- **WO ID:** `WO-G1`
- **Tier:** `Tier-F`
- **Stamp / Approval Line:** *Pending PM stamp →* `PROJECT_HQ/WORK_ORDERS/WO-G1-STAMP.md @ <commit>` (Revision 2 authorized by Opus PM, 2026-12-15)
- **Active Members (Role → Model → Skills):**
  - **PM:** `Opus` → `autorag-team`, `prd-guardian`, `work-protocol`
  - **Committee (`technical_reuse`):** `Gemini Neon` → `generic-core-boundary`, `config-first`, `local-llm-ops`, `sqlserver-readonly`, `core-reuse-benchmark`, `work-protocol`
  - **Committee (`security_offline`):** `GPT Sol (gpt-6.1-sol)` → `security-baseline`, `sqlserver-readonly`, `local-llm-ops`, `desktop-cross-platform`, `test-golden`, `audit-checklist`, `differential-review*`
  - **Committee (`value`):** `Claude-family` → `prd-guardian`, `audit-checklist`
  - **Committee (`domain`):** `Qwen` / `Gemini Neon` → `generic-core-boundary`, `domain-pack-contract` (non-WFM genericity check)
  - **Worker:** `agy gemini-4-hydrogen-medium` (escalate per `OWN-21` after 3 failed fix rounds) → `work-protocol`, `config-first`, `generic-core-boundary`, `local-llm-ops`, `sqlserver-readonly`, `security-baseline`, `python-testing-patterns*`
  - **Validator / Runner:** `fresh agy Hydrogen session` (`GPT Luna` fallback only if agy unavailable) → `test-golden`, `evaluation`, `python-testing-patterns*`, `property-based-testing*`
  - **Auditors (2 families):** `GPT Sol (gpt-6.1-sol)` + `Claude-family` (`agy sonnet` → `claude-alt sonnet` → `main sonnet`) → `audit-checklist`, `security-baseline`, `differential-review*`, `spec-to-code-compliance*`
  - **Challenger:** `GPT gpt-6-astra` (→ `agy claude-opus`) → `audit-checklist`, `property-based-testing*`, `differential-review*`
  - **Client Proxy:** `Gemini Neon` → `prd-guardian`
  - **Area Manager:** `Claude-family` → `autorag-team`, `audit-checklist`
- **Run Order:** `PM stamp (WO-G1-STAMP.md) → worker Turns W1–W10 (Steps 1–13; STOP at every step/turn boundary; zero push without OWNER_OK) → read-only clean-copy validator (Part 1 + Part 2, each <= 12 min) → dual-family auditors (parallel) + challenger → client_proxy → area_manager → PM-last (G1 BUILD COMPLETE; G1 EXIT stays HOLD pending OWNER-SQL-01 & OWNER-CI-01..03)`
- **Stop / Escalation Points:** Missing stamp/approval; any `OWN-19` admin/IT requirement; `git push` attempted without `OWNER_OK`; `python-tds` or `truststore` missing permissive binary wheel; `sqlglot` AST bypass; credential leakage to model/logs; >3 fix loop rounds (`OWN-21` escalation); turn approaching 20 min (commit completed step and STOP); quota `<40%` on GPT windows; target/end-state change → owner.
- **Consumption Budget (Bounded Turns — B7):**
  - **Max runs per role:**
    - `PM`: 2 (stamp + `G1 BUILD COMPLETE` verdict; +1 later for `G1 EXIT` after owner items)
    - `Committee`: 4 (completed; targeted re-check only if requested by PM)
    - `Worker`: **10 bounded build turns (`W1–W10`, each `<= ~20 min`, covering Steps 1–13)** + up to 2 targeted fix turns (same session per `11_TOKEN_FLOW.md`) = **max 12 agy Hydrogen runs** (expected 10 on clean build)
    - `Validator`: 2 cycles × 2 split parts (Part 1 + Part 2 `<= 12 min` each) = **max 4 fresh agy Hydrogen runs** (expected 2 on clean pass)
    - `Auditors`: 2 families × up to 2 rounds (initial + targeted re-audit) = **max 4 runs**
    - `Challenger`: 1, `Client Proxy`: 1, `Area Manager`: 1.
    - **Total max = 29 runs** (expected ~21 runs on clean pass; heavily weighted to low-cost `agy Hydrogen` for build/validation).
  - **Effort:** `medium` (`high` only in round 3).
  - **Expected GPT / agy usage:** GPT 4–5 runs (committee security, auditor A + targeted re-audit, challenger; **zero** GPT Validator usage); agy 12–16 runs (10 build turns + 2 validator parts + up to 2 fix turns).
  - **GPT usage-gate reading:** Run `node scripts/launcher/quota.mjs` before dispatch (require `>= 40%` remaining in both 5h and weekly windows).

---

## 3. G1 Scope, Exit Criteria & Two-Milestone Gate Model (Kit-Quoted)

### 3.1 Exact Kit Scope & Exit Criteria
1. **`V6_3_START_HERE.md:71`:**
   > `G1 | One local model API plus one synthetic SQL read-only connector | query allowlist; permission identity; no-write; model swap; credentials absent from model | User can test one approved local model and source connection and see a trustworthy status.`
2. **`V6_2_GATES_G0_G10.md:3,8`:**
   > Line 3: `A gate advances only on its named evidence and client outcome. A failed or partial check means HOLD; missing evidence is never a pass.`
   > Line 8: `G1 Local model + DB connectors | User selects an existing local model and connects a read-only source; no model DB credentials. | Required checks and evidence to exit: Synthetic connector contract; least-privilege account; loopback model API; query allowlist; secrets excluded from logs; model swap test. CORE-DB-01/02, CORE-MODEL-01 (future unless present). | Hold/fail conditions: Source write path, remote model route, leakage, unsupported driver, or live-source test absent.`
3. **`V6_3_START_HERE.md:31`:**
   > `The first G1 connector work order must include an unconditional SQL safety design. Never rely on a request flag to turn read-only policy on; require an AST allowlist, a database principal that cannot write, row/time limits, and tests against model/view expansion, multi-statement and unauthorized physical-table queries.`
4. **Explicitly Out of Scope (G2+):** Schema discovery/profiling (`datasketch`/`rapidfuzz`, G2), persistent versioned knowledge layer (`dbt-semantic-interfaces`, G3), QA answer synthesis/citations (G4), scheduled refresh execution (`APScheduler`, G5), document parsing/OCR/`docling`/`lancedb` (G6), full UI/wizards (G7/G8).

### 3.2 Two-Milestone Verdict Split (`PM Ruling #1`, `B1`)
- **Milestone 1 — `G1 BUILD COMPLETE` (No Owner Resources Required):** Reached when Steps 1–13 pass, Clean-Copy Validator Part 1 & Part 2 pass fresh, and Dual-Family Auditors + Challenger + Client Proxy + Area Manager + Opus PM-last approve all local/synthetic/component deliverables. Does **NOT** advance to G2.
- **Milestone 2 — `G1 EXIT` (`HOLD` Until Both Owner Prerequisites Pass):** Per `V6_2_GATES_G0_G10.md:3,8` and `OWN-13`, **`G1 EXIT` remains strictly `HOLD`** until:
  1. **`OWNER-SQL-01` (Live Read-Only SQL Server Proof):** Passes against an owner-authorized read-only SQL Server (closing `OI-35` live proof & `V6_2_GATES_G0_G10.md:8` "live-source test absent" hold condition). SQL Server stays **DISABLED** (`sources.sql_server_enabled: false`) until proven.
  2. **`OWNER-CI-01..03` (First Clean-PC CI Run on Private GitHub Repo):** Owner approves private repo + runner + first `git push`, and `.github/workflows/g1-ci.yml` executes green on clean `windows-latest` (`OWN-13`).
- *(Note on `OWNER-C3-01`: `C3` trust closure stays `PENDING` until the owner provides a real company model API endpoint; it is **not** required for `G1 EXIT` because `V6_2_GATES_G0_G10.md:8` and `V6_3_START_HERE.md:71` require only a local loopback model API in G1, and `12_START_STAMP.md:24` / `OPEN_ITEMS.md:45` gate `C3` strictly `Before model.source = company_model_api enabled`.)*

### 3.3 Criterion-to-Proof Mapping

| G1 Criterion / Hold Condition (Kit) | Milestone | Step(s) | Exact Proof Artifact / Test |
|---|---|---|---|
| `EgressGuard` G0 reuse + full `OFF-*` regression + audit redaction (`B3`, `NEW-B`) | `G1 BUILD COMPLETE` | Step 5 | `test_egress_and_audit.py` + G0 `test_zero_egress.py` (public-IP, CIDR, DNS rebind, IPv6, proxy/redirect, own-PID native, child TCP/UDP, `AccessDenied`; preserves `N-2` residual risk) |
| Unconditional SQL AST allowlist, row/time bounds, view/CTE expansion, multi-statement, unauthorized physical tables (`V6_3_START_HERE.md:31`) | `G1 BUILD COMPLETE` | Step 6 | `test_sql_guard.py` (`sqlglot==30.40.0` allowlist, zero opt-out flag, rejects DML/DDL/`EXEC`/`INTO`/multi-stmt/unauthorized tables, enforces `sources.max_rows_per_query` & `sources.query_timeout_sec`) |
| Synthetic connector contract + least-privilege identity + no-write (`CORE-DB-01/02`, `OI-13`) | `G1 BUILD COMPLETE` | Step 7 | `test_sql_connector.py` (SQLite `mode=ro` on `F1` + Arabic/transliterated `OI-13` fixture; DB write rejected; `HAS_PERMS_BY_NAME` contract; vault fail-closed) |
| `OI-35` `python-tds` real TDS PRELOGIN/TLS negotiation through loopback forwarder before login (`OFF-FWD-016`, `B2`) | `G1 BUILD COMPLETE` | Step 8 | `test_oi35_pytds_tls.py` + `prove_oi35_pytds_tls.py` (`pytds.connect()` through Step 5 `EgressGuard` forwarder; wrong-name, untrusted-CA, & downgrade rejected with `login_packets_received == 0`; `sources.sql_server_enabled: false`) |
| Loopback local model API + SHA-256 check + **single-GGUF 2-port config-only model swap** (`CORE-MODEL-01`, `OWN-12`, PM Ruling #2) | `G1 BUILD COMPLETE` | Step 9 | `test_model_adapter.py` + `prove_g1_model_swap.py --root` (two real `llama-server` instances on two `127.0.0.1` ports from ONE staged `qwen2.5-0.5b-instruct-q4_k_m.gguf`, switched by config only) |
| `C3` component proof (`truststore` wired, ephemeral-CA controls clearly labelled `"injected trust, not user-store evidence"`, locked company routes, pre-send ACL & audit — `C3` stays `PENDING`, `B4`) | `G1 BUILD COMPLETE` | Step 10 | `test_c3_company_api.py` + `prove_g1_c3_company_api.py` (`model.company_api_enabled: false` locked; `truststore` wired; ephemeral-CA tests explicitly labelled `"injected trust, not user-store evidence"`; pre-send ACL denial; `audit_events` row) |
| End-to-end G1 vertical slice (trustworthy model + source status, zero secret leaks, bounded egress) | `G1 BUILD COMPLETE` | Step 11 | `test_vertical_slice.py` + `prove_g1_vertical_slice.py --root` |
| Domain-agnostic core (`P2`, `OI-03`, `OI-14`) | `G1 BUILD COMPLETE` | Step 4 | `test_pack_validator.py` (`contract_test_minimal` 0 errors) + `test_core_purity.py` (AST/token identifier+string scan minus Layer-1 vocab) |
| Config-first (`OWN-10`, `OI-01`, `strings.en.yaml`) | `G1 BUILD COMPLETE` | Step 2, 3, 12 | `check_kit.py` (224 keys, 17 locked, `OWN-10` metadata asserted) + `test_config.py` + `test_literal_scan.py` |
| Private CI workflow hardened & locally validated (`OWN-13`, `A5`, `B5`) | `G1 BUILD COMPLETE` | Step 12 | `.github/workflows/g1-ci.yml` + `autorag/requirements-ci.txt` + `test_ci_workflow.py` (SHA pins, `contents: read`, `persist-credentials: false`, zero secrets, synthetic-only) |
| **Live read-only SQL Server test (`V6_2_GATES_G0_G10.md:8`, `OI-35`)** | **`G1 EXIT` (`HOLD`)** | Post-`OWNER-SQL-01` | Live `python-tds` (or IP-SAN `pymssql`) hostname-pinned TLS + `HAS_PERMS_BY_NAME` + read-only query proof on owner SQL Server |
| **First clean-PC GitHub Actions CI run (`OWN-13`)** | **`G1 EXIT` (`HOLD`)** | Post-`OWNER-CI-01..03` | Green GitHub Actions run URL & log on private repo `windows-latest` after owner push OK |

---

## 4. Start-Stamp Conditions (`C2–C4`) & `OI-35` Disposition

| ID | Kit Reference | Status at G1 | Exact Action & Proof Boundary |
|---|---|---|---|
| **C1** | `12_START_STAMP.md:22` | **CLOSED in G0** (`b41a5c8`) | Verified intact by `check_kit.py` in Step 2. |
| **C2** | `12_START_STAMP.md:23`; `OPEN_ITEMS.md:44` | **DUE LATER (G9)** — before network-share backups enabled | Not enabled in G1. `backup.folder` stays local/non-SMB; `EgressGuard` allow-list-only. |
| **C3** | `12_START_STAMP.md:24`; `OPEN_ITEMS.md:45`; `run-start-recheck-A.md:46-48` | **`PENDING` IN G1** (component wired & tested; closes only on real company endpoint via `OWNER-C3-01` before `company_model_api` is ever enabled) | Step 1 stages `truststore` (MIT); Step 2 locks `model.company_api_enabled: false` (disabling both `company_model_api` and `local_first_with_company_fallback`); Step 10 proves component wiring (`truststore` initialized read-only with zero OS cert-store writes; ephemeral-CA positive/negative controls explicitly labelled `"injected trust, not user-store evidence"`; pre-send ACL denial; `audit_events` logging). `C3` remains `PENDING` until `OWNER-C3-01` passes against a real company endpoint (not required for `G1 EXIT`). |
| **C4** | `12_START_STAMP.md:25`; `OPEN_ITEMS.md:46` | **DUE LATER (`post-POC`)** — before Mode B enabled | `app.deployment_mode` locked read-only to `single_pc` in Step 2 (`OWN-19`); Mode B stays disabled. |
| **OI-35** | `G0-EXIT-STAMP.md:5`; `OPEN_ITEMS.md:48`; `OFFLINE_RUNTIME_CONTRACT.md:93,169` | **COMPONENT TDS/TLS PROVEN IN G1; LIVE SQL `HOLD` FOR `G1 EXIT`** | Step 8 exercises actual `pytds.connect()` TDS PRELOGIN + TLS-in-TDS negotiation through Step 5 `EgressGuard` loopback forwarder preserving expected hostname (proving wrong-name, untrusted-CA, and encryption-downgrade rejection with `login_packets_received == 0`). **SKIP/DEFER rule:** while no owner SQL Server is configured, live SQL check records `DEFERRED_TO_OWNER_SQL`, `sources.sql_server_enabled` & `sources.python_tds_enabled` stay `false` (`locked: true`), and **`G1 EXIT` remains `HOLD`**. |

---

## 5. Explicit Owner-Decision Items

Nothing in Steps 1–13 requires owner resources or performs a `git push`.

### 5.1 Required Before `G1 EXIT` (`HOLD` Gate)
1. **`OWNER-SQL-01` — Authorized Read-Only SQL Server for Live G1 Proof (`V6_2_GATES_G0_G10.md:8`, `OI-35`):**
   - *Owner provides:* (a) approved internal SQL Server hostname (added to `network.allowed_hosts`) and fixed TCP port (`sources.port`, default `1433`), (b) target test/read-only database name, (c) dedicated read-only SQL login credentials (entered by owner directly into local Windows Credential Manager via `keyring`, never placed in repo/chat), and (d) confirmation of whether the server TLS certificate is signed by a CA already in the Windows user trust store (or provide the public root CA PEM file path on the local PC).
2. **`OWNER-CI-01` — Private GitHub Repository (`OWN-13`):**
   - *Owner provides:* Private GitHub repository URL/slug and confirmation that repository visibility is strictly `private`.
3. **`OWNER-CI-02` — First Push Authorization (`OWN-13`):**
   - *Owner provides:* Explicit written OK before the first `git push` from local workspace to the private GitHub repository (confirming zero company data, zero secrets, and zero `autorag_staging/` binaries are tracked).
4. **`OWNER-CI-03` — Clean-PC Runner Confirmation (`OWN-13`, `OWN-19`, PM Ruling #4):**
   - *Owner confirms:* **GitHub-hosted `windows-latest`** (PM-selected default: zero IT/admin on local PCs, true clean-PC environment, synthetic model-free tests only, zero secrets) OR requests a standard-user self-hosted runner alternative.

### 5.2 Required Before Enabling Company Model API (`C3` Closure — NOT Required for `G1 EXIT`)
5. **`OWNER-C3-01` — Real Company Model API Endpoint for `C3` Closure (`12_START_STAMP.md:24`, `OPEN_ITEMS.md:45`, `OWN-14`):**
   - *Why NOT required for `G1 EXIT`:* `V6_2_GATES_G0_G10.md:8` and `V6_3_START_HERE.md:71` define G1 as one local loopback model API plus read-only SQL connector, and `12_START_STAMP.md:24` / `OPEN_ITEMS.md:45` explicitly gate `C3` **`Before model.source = company_model_api enabled`**.
   - *Owner provides (when/if enabling `company_model_api` later):* Approved internal HTTPS endpoint URL (`model.company_api_url` on `network.allowed_hosts`), API key entered directly into Windows `keyring`, and confirmation that the corporate root CA is present in the standard user's Windows certificate store (zero admin install per `OWN-19`). Until proven, `C3` stays `PENDING` and `model.company_api_enabled` remains `false` (`locked: true`).

---

## 6. Bounded Resumable Execution Steps (`Steps 1–13`, Turns `W1–W10`)

> **Turn & Stop Rule (PM Ruling #5):** Every turn is scoped to `<= ~20 min` with strict dependency order (no step depends on a later step). After each step, run the exact Proof Command fresh, verify `$LASTEXITCODE -eq 0`, create one local commit (`wo-g1-step-N`), and record elapsed wall-clock minutes. **STOP** at every turn boundary (`W1`..`W10`).

### Turn W1 (~15 min) — Offline Dependencies & Hash-Pinned CI Requirements

#### Step 1 — Stage G1 Offline Wheels, Update Manifest & Generate `requirements-ci.txt` (`A2`, `A5`, `B5`)
- **Pinned G1 Packages (binary-only `--only-binary=:all:`, zero sdist/MSVC, permissive licences only):**
  - Already pinned in `staging_inventory.md:33-42`: `SQLAlchemy==2.1.10` (`MIT`, `cp312-win_amd64`), `sqlglot==30.40.0` (`MIT`, `py3-none-any`), `pydantic==2.14.4` (`MIT`, `py3-none-any` + `pydantic-core` `cp312-win_amd64`), `structlog==26.1.0` (`MIT/Apache-2.0`, `py3-none-any`).
  - Newly staged & exact-version pinned in Step 1 (fail-closed if non-MIT or no pure-Python/binary wheel): `python-tds` (`MIT`, pure-Python `py3-none-any.whl`) and `truststore` (`MIT`, pure-Python `py3-none-any.whl`). Step 1 resolves and locks exact `==<version>` + wheel SHA-256 into `docs/REUSE_MAP.md`, `autorag/manifests/offline_manifest.json`, and `autorag/requirements-ci.txt`.
- **Files:** `autorag/manifests/offline_manifest.json`, `autorag/manifests/manifest_anchor.sha256`, `autorag/manifests/python_runtime_anchor.sha256`, `autorag/manifests/LICENCES/*`, `autorag/requirements-ci.txt`, `autorag/pyproject.toml`, `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/REUSE_MAP.md`, `autorag/tests/test_manifest.py`
- **Test First:** `autorag/tests/test_manifest.py` — assert all 6 G1 packages (`SQLAlchemy==2.1.10`, `sqlglot==30.40.0`, `pydantic==2.14.4`, `structlog==26.1.0`, pinned `python-tds`, pinned `truststore`) exist in `offline_manifest.json` with permissive licences, matching `LICENCES/` texts, and exact `--hash=sha256:...` parity in `autorag/requirements-ci.txt` (red before staging).
- **Proof Command:**
  ```powershell
  autorag_staging\python\python.exe -m autorag.tools.manifest --verify autorag/manifests/offline_manifest.json --anchor autorag/manifests/manifest_anchor.sha256 --root autorag_staging; if ($LASTEXITCODE -ne 0) { throw "manifest verify failed" }
  autorag_staging\python\python.exe -m unittest autorag.tests.test_manifest; if ($LASTEXITCODE -ne 0) { throw "test_manifest failed" }
  autorag_staging\python\python.exe -c "import sqlalchemy, sqlglot, pydantic, pytds, truststore, structlog; print('G1_IMPORTS_OK', sqlalchemy.__version__, sqlglot.__version__, pydantic.__version__, pytds.__version__, truststore.__version__, structlog.__version__)"; if ($LASTEXITCODE -ne 0) { throw "imports failed" }
  ```
- **Expected Output:** `"status": "PASS"`, `test_manifest` `OK`, and `G1_IMPORTS_OK 2.1.10 30.40.0 2.14.4 <pytds_ver> <truststore_ver> 26.1.0`.
- **Pass/Fail Mark:** **PASS** if all 6 packages + transitive deps install offline (`PIP_NO_INDEX=1`), verify SHA-256 + tree hashes, have permissive licences, and match `requirements-ci.txt` hashes; **FAIL** on any sdist compile, rejected licence, or hash mismatch.
- **Done Criterion:** Offline runtime imports all 6 pinned G1 libraries cleanly; `requirements-ci.txt` hash-locked.
- **Commit:** `wo-g1-step-1` — **STOP (Turn W1 complete).**

---

### Turn W2 (~20 min) — Kit `OI-01` Schema Alignment & `check_kit.py` Enforcement

#### Step 2 — Kit `OI-01` Schema Alignment (224 Canonical Keys, `OWN-10` Metadata, `strings.en.yaml`, `check_kit.py`) (`A1`, `A-m1`, `A-m2`, PM Ruling #3)
- **Exact Schema Changes:**
  1. Align duplicate DBA cap keys in `docs/contracts/SEMANTIC_CONTRACT.md` (`sources.max_rows` → `sources.max_rows_per_query`, `sources.max_concurrent_queries` → `sources.max_parallel_queries`) so `198` existing + `23` net new `OI-01` keys = `221`.
  2. Add 3 explicit locked disabled safety-gate keys (`total = 224`, `locked = 17` after also adding `locked: true` to `network.engine_host` and `app.deployment_mode`):
     - `sources.sql_server_enabled` (`bool`, `default: false`, `locked: true`, `tier: Advanced`)
     - `sources.python_tds_enabled` (`bool`, `default: false`, `locked: true`, `tier: Advanced`)
     - `model.company_api_enabled` (`bool`, `default: false`, `locked: true`, `tier: Advanced`)
  3. Set `sources.sql_driver` (`default: pymssql`, `allowed: [pymssql, pyodbc, python-tds]`; `python-tds` gated by `sources.python_tds_enabled` per PM Ruling #3).
  4. Add `admin_label`, `description`, `default`, `recommended`, `range`/`allowed`, `group`, and `tier` (`Basic`|`Advanced`) to **all 224 keys** in `config/config.schema.yaml`; fix typing gaps (`auto_build.random_seed` & `model.seed` ranges; `run_window_start`/`end` type `time`); sync `config/default.yaml`.
  5. Add all G1 user-facing message templates (`MSG-OFF-01..07`, `MSG-ACC-04`) to `config/strings.en.yaml` (`A-m2`).
  6. Update `tools/check_kit.py`: clear `G1_PENDING_KEYS_OI_01` (empty set), add mandatory `OWN-10` metadata assertions (`admin_label`, `description`, `recommended`, `group`, `tier`) on every schema key, and update `224 settings (17 locked)` counts in `docs/PRD.md`, `docs/OWNER_DECISIONS.md`, and `PROJECT_HQ/02_STRUCTURE.md`; update `docs/contracts/OFFLINE_RUNTIME_CONTRACT.md` for `truststore` (`C3`) and the 3 disabled flags.
- **Files:**
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/config/config.schema.yaml`
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/config/default.yaml`
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/config/strings.en.yaml`
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/tools/check_kit.py`
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/PRD.md`
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/OWNER_DECISIONS.md`
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/SEMANTIC_CONTRACT.md`
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/OFFLINE_RUNTIME_CONTRACT.md`
  - `PROJECT_HQ/02_STRUCTURE.md`
  - `autorag/tests/test_check_kit.py`
- **Test First:** `autorag/tests/test_check_kit.py` — add negative test proving `check_kit.py` rejects a schema key missing any `OWN-10` metadata field (`admin_label`, `description`, `recommended`, `group`, `tier`) and asserts `G1_PENDING_KEYS_OI_01` is empty (red before `check_kit.py` update).
- **Proof Command:**
  ```powershell
  autorag_staging\python\python.exe AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/tools/check_kit.py; if ($LASTEXITCODE -ne 0) { throw "check_kit failed" }
  autorag_staging\python\python.exe -m unittest autorag.tests.test_check_kit; if ($LASTEXITCODE -ne 0) { throw "test_check_kit failed" }
  ```
- **Expected Output:** `KIT_CHECK_OK schema_keys=224 locked_keys=17 ...` and `test_check_kit` `OK`.
- **Pass/Fail Mark:** **PASS** if `check_kit.py` enforces `OWN-10` metadata across all 224 keys and passes with 0 pending `OI-01` keys; **FAIL** on any missing metadata or count drift.
- **Done Criterion:** Kit schema, default config, strings, contracts, and `check_kit.py` aligned at 224 canonical keys (17 locked).
- **Commit:** `wo-g1-step-2` — **STOP (Turn W2 complete).**

---

### Turn W3 (~18 min) — Single Config Service & Generic Core Boundary

#### Step 3 — Single Config Service & String Loader (`autorag/engine/config.py`) (`A1`, `A-m1`, `A-m2`, `OWN-10`)
- **Files:** `autorag/engine/__init__.py`, `autorag/engine/config.py`, `autorag/config/g1_config.yaml`, `autorag/tests/test_config.py`
- **Test First:** `autorag/tests/test_config.py` — tests schema-backed config loading via `pydantic==2.14.4`, `get_message()` loading `MSG-OFF-*`/`MSG-ACC-*` from `config/strings.en.yaml`, rejecting out-of-range/wrong-type saves, rejecting `app.deployment_mode != "single_pc"` (`OWN-19`), rejecting `network.engine_host != "127.0.0.1"` (`OWN-15`), rejecting `sources.sql_driver == "python-tds"` while `sources.python_tds_enabled == false`, rejecting `model.source` in `[company_model_api, local_first_with_company_fallback]` while `model.company_api_enabled == false`, rejecting `TrustServerCertificate=yes`, and ignoring inert `config/v6-defaults.json` modes (`OFF-N1-009`) (red before `config.py`).
- **Proof Command:**
  ```powershell
  autorag_staging\python\python.exe -m unittest autorag.tests.test_config; if ($LASTEXITCODE -ne 0) { throw "test_config failed" }
  ```
- **Expected Output:** `Ran ... tests ... OK`.
- **Pass/Fail Mark:** **PASS** if all positive + negative invalid-save and locked-floor tests pass; **FAIL** if any floor or disabled flag can be bypassed.
- **Done Criterion:** Single config + message service enforces every `OWN-10`/`OWN-15`/`OWN-19` invariant.
- **Commit:** `wo-g1-step-3`

#### Step 4 — Generic Pack Contract Validator & Core Purity Scanner (`OI-03`, `P2`, `A-m2`)
- **Files:** `autorag/engine/pack_validator.py`, `autorag/tests/test_pack_validator.py`, `autorag/tests/test_core_purity.py`
- **Test First:**
  - `autorag/tests/test_pack_validator.py`: validates `domain/packs/contract_test_minimal` with 0 errors (`OI-03`), validates `domain/packs/contact_center_wfm`, and rejects packs violating D-01..D-10.
  - `autorag/tests/test_core_purity.py`: AST/token scan over **identifiers and string literals only** (excluding comments and docstrings, per `generic-core-boundary` `SKILL.md:18`) in `autorag/engine/**/*.py` against pack-declared terms + fixed WFM domain list (`agent`, `queue`, `aht`, `service_level`, `erlang`, `abandon`, `occupancy`, `shrinkage`, `wfm`, `asa`, `adherence`, `half_hour`, `interval`) minus Layer-1 core vocabulary (`DOMAIN_PACK_CONTRACT.md`).
- **Proof Command:**
  ```powershell
  autorag_staging\python\python.exe -m unittest autorag.tests.test_pack_validator autorag.tests.test_core_purity; if ($LASTEXITCODE -ne 0) { throw "pack/purity tests failed" }
  ```
- **Expected Output:** `Ran ... tests ... OK` (`contract_test_minimal` valid; `purity_violations=0`).
- **Pass/Fail Mark:** **PASS** if `contract_test_minimal` passes with 0 errors and purity scan reports 0 violations; **FAIL** on any WFM literal/identifier in `autorag/engine/`.
- **Done Criterion:** Core validated domain-agnostic with `active_domain_pack: none` and `contract_test_minimal`.
- **Commit:** `wo-g1-step-4` — **STOP (Turn W3 complete).**

---

### Turn W4 (~18 min) — Production `EgressGuard` & `audit.py` (Built Before All Network/Connector Consumers)

#### Step 5 — Production `EgressGuard`, `audit.py` & Full `OFF-*` Regression Suite (`A2`, `B3`, `NEW-B`, `OFFLINE_RUNTIME_CONTRACT.md:90,98,164,168`)
- **Dependency Order (`NEW-B`):** Built here (before `sql_connector`, `tds_tls`, `model_adapter`, and `company_api_tls`) so every downstream step imports real production `EgressGuard` (loopback forwarder, IPv4 DNS pin, `SocketGuard`, `psutil` watchdog) and `audit.py` with zero forward dependencies.
- **G0 Reuse (`A2`, `B3`):** Refactor `SocketGuard`, `EgressBlockedError`, `WatchdogFailureError`, `psutil` connection-table watchdog, and synchronous `_record_egress_block` (`audit.sqlite` + atomic `last_egress_block.json`) from `autorag/proofs/prove_zero_egress.py` into `autorag/engine/egress_guard.py` and `autorag/engine/audit.py` (keeping `prove_zero_egress.py` importing from `autorag.engine.*` so G0 tests continue passing).
- **Mandatory `OFF-*` Regression Coverage (`B3`):**
  1. Public-IP allowlist & wildcard/over-broad CIDR rejection (`0.0.0.0/0`, `/8`, `/16` → `OFF-CONF-013`, `MSG-OFF-03`).
  2. Guard-only IPv4 DNS resolution & DNS rebinding rejection (`OFF-REBIND-012`: hostname resolving to `8.8.8.8` or mid-call TTL flip blocked).
  3. IPv6 rejection (`::1` / `AAAA` / global IPv6 refused).
  4. Proxy env stripping & HTTP redirect blocking (`follow_redirects=False` / redirect to non-allowlisted host blocked).
  5. Own-PID in-process native socket detection (`OFF-NATIVE-015` / `OFF-HALT-017`: `audit.sqlite` row committed + atomic `last_egress_block.json` + `EGRESS_HALTED`).
  6. Managed child TCP and UDP non-allowlisted socket kills (`OFF-CHILD-011`).
  7. Unreadable-monitor `psutil.AccessDenied` fail-closed (`WatchdogFailureError`).
  8. Audit redaction (`structlog==26.1.0` + append-only `audit.sqlite` stripping passwords, API keys, connection strings, and customer text).
  9. **Honest `N-2` Residual Risk Label:** Guard reports `"evidence_scope": "bounded_detect_and_kill"` and preserves the documented `<250 ms` native short-burst polling residual risk (`OFFLINE_RUNTIME_CONTRACT.md:104`).
- **Files:** `autorag/engine/egress_guard.py`, `autorag/engine/audit.py`, `autorag/proofs/prove_zero_egress.py` (thin import refactor), `autorag/tests/test_egress_and_audit.py`
- **Test First:** `autorag/tests/test_egress_and_audit.py` covering all 9 items above (red before refactor).
- **Proof Command:**
  ```powershell
  autorag_staging\python\python.exe -m unittest autorag.tests.test_egress_and_audit autorag.tests.test_zero_egress; if ($LASTEXITCODE -ne 0) { throw "egress tests failed" }
  ```
- **Expected Output:** `Ran ... tests ... OK` (all 9 regression checks + G0 `test_zero_egress` pass; `"evidence_scope": "bounded_detect_and_kill"`).
- **Pass/Fail Mark:** **PASS** if all 9 regression checks + G0 `test_zero_egress` pass; **FAIL** on any unredacted secret, bypassed socket vector, or exaggerated zero-leak claim.
- **Done Criterion:** Production `EgressGuard` + `audit.py` live and regression-tested for all downstream steps.
- **Commit:** `wo-g1-step-5` — **STOP (Turn W4 complete).**

---

### Turn W5 (~18 min) — Unconditional SQL Safety Guard & Synthetic Read-Only Connector

#### Step 6 — Unconditional SQL Safety Guard (`sqlglot==30.40.0` AST Allowlist) (`V6_3_START_HERE.md:31`)
- **Files:** `autorag/engine/sql_guard.py`, `autorag/tests/test_sql_guard.py`
- **Test First:** `autorag/tests/test_sql_guard.py` — positive single-`SELECT` + CTE + parameterized query on `F1.fact_sales_daily` and Arabic/transliterated identifiers (`OI-13`); negative tests rejecting DML (`INSERT`/`UPDATE`/`DELETE`/`MERGE`), DDL (`CREATE`/`ALTER`/`DROP`/`TRUNCATE`), `EXEC`/`xp_cmdshell`, `SELECT ... INTO`, multi-statement (`; DROP TABLE`), view/CTE-expanded writes or unauthorized physical tables (including `auth.users_table`), and verifying automatic enforcement of `sources.max_rows_per_query` & `sources.query_timeout_sec` from `config.py` with **no `read_only` opt-out parameter** (red before `sql_guard.py`).
- **Proof Command:**
  ```powershell
  autorag_staging\python\python.exe -m unittest autorag.tests.test_sql_guard; if ($LASTEXITCODE -ne 0) { throw "test_sql_guard failed" }
  ```
- **Expected Output:** `Ran ... tests ... OK`.
- **Pass/Fail Mark:** **PASS** if 100% of unsafe ASTs (including nested CTEs/subqueries/view expansions) raise `SqlSafetyError` unconditionally; **FAIL** if any mutation or unauthorized table passes.
- **Done Criterion:** `validate_and_bound_sql()` enforces unconditional single-`SELECT` allowlist, physical-table allowlist, and config-driven bounds.
- **Commit:** `wo-g1-step-6`

#### Step 7 — Synthetic Read-Only SQL Connector & Least-Privilege Identity (`CORE-DB-01/02`, `OI-13`)
- **Files:** `autorag/engine/sql_connector.py`, `autorag/tests/fixtures/f1_retail.py`, `autorag/tests/test_sql_connector.py`
- **Test First:** `autorag/tests/test_sql_connector.py` — builds synthetic SQLite `F1` (`FIXTURES.md`: `dim_store`, `dim_date`, `fact_sales_daily`) + Arabic/transliterated table & column names (`OI-13`), connects via `SQLAlchemy==2.1.10` / SQLite `mode=ro`, asserts `test_connection()` returns trustworthy structured status, asserts `F1` `SUM(revenue) == 45000.00`, asserts write attempt fails at both Step 6 guard and DB layer, tests `HAS_PERMS_BY_NAME` least-privilege SQL Server principal-check contract (rejecting any principal with `INSERT`/`UPDATE`/`DELETE`/`ALTER`/`CONTROL`), verifies `keyring` fail-closed (`MSG-ACC-04`) when vault is locked, verifies Step 5 `audit.py` logs zero credentials, and verifies live SQL Server connect is blocked while `sources.sql_server_enabled == false` (red before `sql_connector.py`).
- **Proof Command:**
  ```powershell
  autorag_staging\python\python.exe -m unittest autorag.tests.test_sql_connector; if ($LASTEXITCODE -ne 0) { throw "test_sql_connector failed" }
  ```
- **Expected Output:** `Ran ... tests ... OK`.
- **Pass/Fail Mark:** **PASS** if `F1` + `OI-13` read-only queries pass, writes & privileged principals fail closed, vault failure fails closed, and live SQL Server stays disabled; **FAIL** on any write path or secret exposure.
- **Done Criterion:** Read-only connector passes `CORE-DB-01/02` synthetic contract with zero plaintext secrets.
- **Commit:** `wo-g1-step-7` — **STOP (Turn W5 complete).**

---

### Turn W6 (~18 min) — `OI-35` Real `python-tds` TDS/TLS Negotiation Through Step 5 `EgressGuard` Forwarder

#### Step 8 — `OI-35` Real `pytds.connect()` TDS PRELOGIN + TLS-in-TDS Proof Through Loopback Forwarder (`A2`, `B2`, `NEW-B`, `OFF-FWD-016`)
- **G0 & Step 5 Reuse (`A2`, `NEW-B`):** Refactor `validate_forwarder_bind`, `reject_trust_server_certificate`, and `_generate_ephemeral_ca_and_server_cert` from `autorag/proofs/prove_off_fwd_016.py` into `autorag/engine/tds_tls.py` (keeping `prove_off_fwd_016.py` importing from `autorag.engine.tds_tls`), and route traffic through Step 5's production `autorag.engine.egress_guard` loopback forwarder.
- **Real Driver Negotiation Harness (`B2`):** Build a minimal standard-user Python **TDS 7.x PRELOGIN + TLS-in-TDS loopback server** (`127.0.0.1:<upstream_port>`) behind Step 5 `EgressGuard`'s loopback forwarder (`127.0.0.1:<fwd_port>`). Execute **actual `pytds.connect()`** targeting the forwarder while preserving `server_hostname=<configured_hostname>` (`sql-ro.corp.local`), exercising real TDS PRELOGIN (`ENCRYPT_REQ` `0x01`) + TLS negotiation inside TDS packets:
  1. **Positive:** Valid ephemeral CA + matching SAN (`sql-ro.corp.local`) completes `pytds` TDS PRELOGIN + TLS handshake cleanly through the pinned loopback forwarder (`bytes_to_other_dest == 0`).
  2. **Negative (wrong hostname before credentials):** Server cert naming `other-host.corp.local` causes `pytds` TLS verification failure **before any TDS7 LOGIN (`0x10`) packet / credential bytes are sent** (`login_packets_received == 0`).
  3. **Negative (untrusted CA before credentials):** Server cert signed by an untrusted CA fails `pytds` TLS verification **before any TDS7 LOGIN (`0x10`) packet is sent** (`login_packets_received == 0`).
  4. **Negative (no encryption downgrade & config guards):** Server replying `ENCRYPT_NOT_SUP` (`0x02`) or `ENCRYPT_OFF` (`0x00`) is refused before login (`login_packets_received == 0`); `TrustServerCertificate=yes`, `validate_host=False`, or `cafile=None` fails startup with `MSG-OFF-03`.
  5. **SKIP/DEFER Rule:** Live SQL Server check records `"live_sql_status": "DEFERRED_TO_OWNER_SQL"`, `"sql_server_enabled": false`, `"python_tds_enabled": false` until `OWNER-SQL-01` is provided and passes.
- **Files:** `autorag/engine/tds_tls.py`, `autorag/proofs/prove_off_fwd_016.py` (thin import refactor), `autorag/proofs/prove_oi35_pytds_tls.py`, `autorag/tests/test_oi35_pytds_tls.py`, `PROJECT_HQ/WORK_ORDERS/g1_evidence/proof_oi35_pytds_tls.json`
- **Test First:** `autorag/tests/test_oi35_pytds_tls.py` covering all 5 cases above (red before `tds_tls.py`).
- **Proof Command:**
  ```powershell
  autorag_staging\python\python.exe -m unittest autorag.tests.test_oi35_pytds_tls autorag.tests.test_off_fwd_016; if ($LASTEXITCODE -ne 0) { throw "tds_tls tests failed" }
  autorag_staging\python\python.exe -m autorag.proofs.prove_oi35_pytds_tls; if ($LASTEXITCODE -ne 0) { throw "prove_oi35 failed" }
  ```
- **Expected Output:** `Ran ... tests ... OK` and JSON `"driver_tds_tls_negotiation": "PASS"`, `"wrong_name_login_packets_received": 0`, `"untrusted_ca_login_packets_received": 0`, `"downgrade_login_packets_received": 0`, `"live_sql_status": "DEFERRED_TO_OWNER_SQL"`, `"sql_server_enabled": false`.
- **Pass/Fail Mark:** **PASS** if actual `pytds` TDS/TLS negotiation passes positive + all 3 pre-login negatives through Step 5 forwarder and live SQL stays disabled; **FAIL** if any credential byte traverses the wire on failure or downgrade succeeds.
- **Done Criterion:** `OI-35` real-driver TDS/TLS component proof verified; live SQL stays `HOLD` for `G1 EXIT`.
- **Commit:** `wo-g1-step-8` — **STOP (Turn W6 complete).**

---

### Turn W7 (~18 min) — Local Model Adapter & Single-GGUF 2-Port Config-Only Swap

#### Step 9 — Local Loopback Model Adapter & Single-GGUF 2-Port Swap (`CORE-MODEL-01`, `A2`, `A3`, `B7`, `NEW-A1`, PM Ruling #2)
- **G0 & Step 5 Reuse (`A2`):** Refactor `validate_loopback_endpoint`, `build_offline_env`, `verify_gguf_sha256`, `parse_json_schema_content`, and `_pick_ephemeral_port` from `autorag/proofs/prove_llm_loopback.py` into `autorag/engine/model_adapter.py` (keeping `prove_llm_loopback.py` importing from `autorag.engine.model_adapter`), wrapped under Step 5 `EgressGuard` + `audit.py`.
- **Exact Staged Artifacts, `--root` CLI & Swap Design (PM Ruling #2, `OWN-12`, `NEW-A1` — zero new download, zero stubs):**
  - Single staged binary: `llama-server` (`b13269`, `MIT`, SHA-256 `51C54D87C7DAA1A74FB5A4704FF1CE0B8F11F964F49E41B8DF97E7C8E337E68C`).
  - Single staged GGUF: `Qwen/Qwen2.5-0.5B-Instruct-GGUF` (`qwen2.5-0.5b-instruct-q4_k_m.gguf`, commit `9217f5db79a29953eb74d5343926648285ec7e67`, `Apache-2.0`, SHA-256 `74A4DA8C9FDBCD15BD1F6D01D621410D31C6FC00986F5EB687824E7B93D7A9DB`). **No second GGUF allowed in G1.**
  - **CLI Requirement (`NEW-A1`):** `prove_g1_model_swap.py` MUST accept `--root <staging_root>` (defaulting to config `paths.staging_root`) and `--out <json_path>` so clean-copy validation can point to read-only `$STAGE`.
  - **Config-Only Swap Proof:** Launch two real loopback `llama-server` instances on two different `127.0.0.1` ports from that ONE staged GGUF:
    - **Slot A (`bundled_llama_cpp`):** `http://127.0.0.1:<port_A>` (`ctx_size=1024`, external prompt `autorag/config/prompts/g1_intent_system.md`).
    - **Slot B (`openai_compatible_local`):** `http://127.0.0.1:<port_B>` (`ctx_size=512`, distinct loopback endpoint).
  - Switch active model adapter from Slot A → Slot B via **config change only**, verify SHA-256 before load, enforce `model.malformed_output_retries` (`MSG-OFF-05`), `model.pending_queue_max` (`MSG-OFF-06`), `model.request_timeout_sec`, reject non-`127.0.0.1` (`OFF-HOST-007`), and assert `db_credentials_in_payload == false` across both slots.
- **Files:** `autorag/engine/model_adapter.py`, `autorag/proofs/prove_llm_loopback.py` (thin import refactor), `autorag/config/prompts/g1_intent_system.md`, `autorag/proofs/prove_g1_model_swap.py`, `autorag/tests/test_model_adapter.py`, `PROJECT_HQ/WORK_ORDERS/g1_evidence/proof_g1_model_swap.json`
- **Test First:** `autorag/tests/test_model_adapter.py` (non-loopback rejection, flipped-byte GGUF SHA-256 rejection `MSG-OFF-02`, malformed JSON retry/refusal `MSG-OFF-05`, bounded queue overflow `MSG-OFF-06`, timeout handling, `--root` CLI parsing, config-only slot swap) (red before `model_adapter.py`).
- **Proof Command:**
  ```powershell
  autorag_staging\python\python.exe -m unittest autorag.tests.test_model_adapter autorag.tests.test_llm_loopback; if ($LASTEXITCODE -ne 0) { throw "model_adapter tests failed" }
  autorag_staging\python\python.exe -m autorag.proofs.prove_g1_model_swap --root autorag_staging; if ($LASTEXITCODE -ne 0) { throw "model_swap proof failed" }
  ```
- **Expected Output:** `Ran ... tests ... OK` and JSON `"slot_a_port" != "slot_b_port"`, `"gguf_sha256_verified": true`, `"config_only_swap": true`, `"model_swap_status": "PASS"`, `"db_credentials_in_payload": false`.
- **Pass/Fail Mark:** **PASS** if both real `llama-server` loopback configs answer via config-only swap with zero stubs, zero new GGUF downloads, and zero DB credentials; **FAIL** on any stub, non-loopback route, or checksum skip.
- **Done Criterion:** `CORE-MODEL-01` loopback adapter + single-GGUF 2-port config-only swap proven.
- **Commit:** `wo-g1-step-9` — **STOP (Turn W7 complete).**

---

### Turn W8 (~18 min) — `C3` Component Wiring (`PENDING` Closure), Disabled Gate, Pre-Send ACL & Audit

#### Step 10 — `C3` Component Proof Only (`truststore` Wired, Locked Disabled Gate, Pre-Send ACL & Audit — `C3` Stays `PENDING`) (`B4`, `NEW-B`, PM Ruling #6)
- **Explicit Scope & Status (`B4`, PM Ruling #6 — `C3` stays `PENDING` in G1):**
  1. **Disabled-by-Default Locked Gate:** Verify `model.company_api_enabled == false` (`locked: true`) blocks both `model.source = company_model_api` AND `model.source = local_first_with_company_fallback` with `MSG-OFF-03`.
  2. **`truststore` Component Wiring (Zero OS Cert-Store Writes per `OWN-19`):** Verify `truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)` initializes cleanly as a standard user (`is_admin == false`, `os_cert_store_writes == 0`) and rejects an untrusted self-signed loopback cert (`SSLCertVerificationError`). **Do NOT claim `C3` user-store trust closure from this test** — record `"c3_closure_status": "PENDING_OWNER_COMPANY_ENDPOINT"` (`OWNER-C3-01`).
  3. **Ephemeral-CA Positive/Negative Controls (`evidence_label: "injected trust, not user-store evidence"`):** Using Step 5 `EgressGuard` IPv4-pinned + `sni_hostname` custom `httpx` transport, verify matching SAN passes, mismatched hostname fails (`SSLCertVerificationError`), and `http://` or unallowlisted hosts fail (`MSG-OFF-03`, `OFF-API-021`). Every ephemeral-CA assertion is explicitly tagged **`"injected trust, not user-store evidence"`**.
  4. **Pre-Send ACL Denial & Audit Assertions (`OWN-14`, `OFF-API-021`):**
     - Unauthorized principal/role is **denied before any HTTP request is constructed or sent** (`http_requests_sent == 0`).
     - Authorized test-mode call (test-harness-only flag override + mocked vault key + loopback HTTPS server) writes an `audit_events` row via Step 5 `audit.py` containing `destination_host`, `model_id`, `principal`, `context_sha256`, `context_bytes`, and **zero API key / zero raw customer text**.
- **Files:** `autorag/engine/company_api_tls.py`, `autorag/proofs/prove_g1_c3_company_api.py`, `autorag/tests/test_c3_company_api.py`, `PROJECT_HQ/WORK_ORDERS/g1_evidence/proof_g1_c3_company_api.json`
- **Test First:** `autorag/tests/test_c3_company_api.py` covering all 4 requirements above (red before `company_api_tls.py`).
- **Proof Command:**
  ```powershell
  autorag_staging\python\python.exe -m unittest autorag.tests.test_c3_company_api; if ($LASTEXITCODE -ne 0) { throw "test_c3 failed" }
  autorag_staging\python\python.exe -m autorag.proofs.prove_g1_c3_company_api; if ($LASTEXITCODE -ne 0) { throw "prove_c3 failed" }
  ```
- **Expected Output:** `Ran ... tests ... OK` and JSON `"c3_closure_status": "PENDING_OWNER_COMPANY_ENDPOINT"`, `"company_routes_locked_disabled": true`, `"truststore_wired": true`, `"os_cert_store_writes": 0`, `"ephemeral_ca_evidence_label": "injected trust, not user-store evidence"`, `"ephemeral_ca_controls_status": "PASS"`, `"pre_send_acl_denied_requests_sent": 0`, `"audit_row_verified_zero_secrets": true`.
- **Pass/Fail Mark:** **PASS** if all 4 component invariants pass, company routes stay locked disabled, ephemeral-CA controls are labelled `"injected trust, not user-store evidence"`, and `c3_closure_status` stays `PENDING_OWNER_COMPANY_ENDPOINT`; **FAIL** on any OS cert-store write, enabled company route, or overclaimed C3 closure.
- **Done Criterion:** `C3` component wired and verified; `C3` trust closure stays `PENDING` until `OWNER-C3-01`.
- **Commit:** `wo-g1-step-10` — **STOP (Turn W8 complete).**

---

### Turn W9 (~18 min) — G1 End-to-End Vertical Slice & Hardened CI Workflow / Literal Scan

#### Step 11 — G1 End-to-End Vertical Slice Proof (`--root` CLI) (`NEW-A1`, `NEW-B`)
- **CLI Requirement (`NEW-A1`):** `prove_g1_vertical_slice.py` MUST accept `--root <staging_root>` (defaulting to config `paths.staging_root`) and `--out <json_path>` so clean-copy validation can point to read-only `$STAGE`.
- **Scope:** Exercises the complete assembled G1 pipeline using Steps 3–9 (config load → Step 5 `EgressGuard` + `audit.py` active → Step 9 real loopback `llama-server` health & swap → Step 6 `sql_guard` + Step 7 `F1` read-only SQL query → trustworthy structured status) and verifies zero non-allowlisted sockets (`bounded_detect_and_kill`), zero secrets in logs, and zero DB credentials in model payloads.
- **Files:** `autorag/proofs/prove_g1_vertical_slice.py`, `autorag/tests/test_vertical_slice.py`, `PROJECT_HQ/WORK_ORDERS/g1_evidence/proof_g1_vertical_slice.json`
- **Test First:** `autorag/tests/test_vertical_slice.py` — tests `--root` CLI parsing, structured status schema, secret/credential absence assertions, and `bounded_detect_and_kill` label (red before `prove_g1_vertical_slice.py`).
- **Proof Command:**
  ```powershell
  autorag_staging\python\python.exe -m unittest autorag.tests.test_vertical_slice; if ($LASTEXITCODE -ne 0) { throw "test_vertical_slice failed" }
  autorag_staging\python\python.exe -m autorag.proofs.prove_g1_vertical_slice --root autorag_staging; if ($LASTEXITCODE -ne 0) { throw "vertical slice failed" }
  ```
- **Expected Output:** `Ran ... tests ... OK` and JSON `"evidence_scope": "bounded_detect_and_kill"`, `"non_allowlisted_sockets": 0`, `"secrets_in_logs": 0`, `"secrets_in_model_payload": 0`, `"status": "PASS"`.
- **Pass/Fail Mark:** **PASS** if vertical slice passes with `--root` and zero secret leaks / socket violations; **FAIL** on any secret leak or missing `--root` support.
- **Done Criterion:** End-to-end G1 vertical slice proven using only previously built production components.
- **Commit:** `wo-g1-step-11`

#### Step 12 — Hardened Private GitHub Actions Workflow & `OWN-10` Literal Scan (`A5`, `B5`, PM Ruling #4)
- **Workflow Security Requirements (`.github/workflows/g1-ci.yml`):**
  - `runs-on: windows-latest`
  - `permissions: { contents: read }` (strict minimal permissions)
  - Triggers: `push` and `pull_request` only (private repo only; zero `pull_request_target`, zero `secrets.*`)
  - Every `uses:` action (`actions/checkout`, `actions/setup-python`) pinned to a **40-hex commit SHA**; `actions/checkout` explicitly sets `persist-credentials: false`.
  - **Online-Setup vs Offline-Runtime Boundary (`B5`):** CI setup step installs dependencies via `pip install --require-hashes --only-binary=:all: -r autorag/requirements-ci.txt` (online CI provisioning only); the test step sets `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, `PIP_NO_INDEX=1`, `NO_PROXY=*` and executes **model-free synthetic tests only** (`test_config`, `test_pack_validator`, `test_core_purity`, `test_egress_and_audit`, `test_sql_guard`, `test_sql_connector`, `test_oi35_pytds_tls`, `test_c3_company_api`, `test_literal_scan`, `test_ci_workflow`, plus kit `tests`, `check_kit.py`, `check_agent_skills.py`, `CHECKS.md` Check 12) — zero GGUF downloads, zero `autorag_staging/` dependency, zero company data.
  - **No `git push`** in this work order (held at `OWNER-CI-01..03`).
- **Files:** `.github/workflows/g1-ci.yml`, `autorag/tests/test_ci_workflow.py`, `autorag/tests/test_literal_scan.py`
- **Test First:**
  - `autorag/tests/test_ci_workflow.py`: parses `.github/workflows/g1-ci.yml` and asserts all 9 security/hygiene invariants (40-char SHA pins, `contents: read`, `persist-credentials: false`, `windows-latest`, safe triggers, zero `secrets.*`, `--require-hashes --only-binary=:all:`, `requirements-ci.txt` hash parity with `offline_manifest.json`, synthetic/model-free test scope).
  - `autorag/tests/test_literal_scan.py`: AST scan over all `autorag/engine/**/*.py` asserting zero hard-coded operational literals (URLs, IPs, ports, timeouts, row caps, thresholds, prompts, user messages) outside `config/`.
- **Proof Command:**
  ```powershell
  autorag_staging\python\python.exe -m unittest autorag.tests.test_ci_workflow autorag.tests.test_literal_scan; if ($LASTEXITCODE -ne 0) { throw "ci/literal tests failed" }
  ```
- **Expected Output:** `Ran ... tests ... OK` (`ci_security_checks=9/9`, `literal_violations=0`).
- **Pass/Fail Mark:** **PASS** if both test suites pass and zero `git push` occurs; **FAIL** on any mutable action tag, missing hash pin, secret reference, or operational literal.
- **Done Criterion:** CI workflow hardened and validated locally; clean-PC CI execution explicitly marked `HOLD` until `OWNER-CI-01..03`.
- **Commit:** `wo-g1-step-12` — **STOP (Turn W9 complete).**

---

### Turn W10 (~10 min) — Worker Kit Restamp & `G1-EVIDENCE.md` Assembly

#### Step 13 — Worker Kit Restamp & `G1-EVIDENCE.md` Assembly (`A4`, `B6`)
- **Worker-Only Write Action (`A4`):** Worker runs `PROJECT_HQ/tools/restamp_kit.py` (writes `INDEX.md`, `MANIFEST.sha256`, bundle ZIP) and compiles `PROJECT_HQ/WORK_ORDERS/G1-EVIDENCE.md` (with per-step commits, elapsed turn timings, quoted fresh outputs, `C3: PENDING`, and explicit `G1 BUILD COMPLETE` vs `G1 EXIT: HOLD` table) **before** commit `wo-g1-step-13`. Read-only Validator NEVER runs `restamp_kit.py`.
- **Files:** `PROJECT_HQ/WORK_ORDERS/G1-EVIDENCE.md`, `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/INDEX.md`, `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/MANIFEST.sha256`
- **Test First:** N/A (final restamp & evidence aggregation; all code tests written in Steps 1–12).
- **Proof Command (Worker Final Check — individual exit codes checked):**
  ```powershell
  autorag_staging\python\python.exe PROJECT_HQ/tools/restamp_kit.py; if ($LASTEXITCODE -ne 0) { throw "restamp failed" }
  autorag_staging\python\python.exe AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/build_v64_bundle.py --check; if ($LASTEXITCODE -ne 0) { throw "bundle check failed" }
  autorag_staging\python\python.exe -m unittest discover -s autorag/tests -t .; if ($LASTEXITCODE -ne 0) { throw "autorag tests failed" }
  ```
- **Expected Output:** `RESTAMP_OK ...`, `V64_CHECK_OK ...`, and `Ran ... tests ... OK`.
- **Pass/Fail Mark:** **PASS** if restamp, bundle check, and full unit suite pass fresh and `G1-EVIDENCE.md` quotes every output; **FAIL** on any unquoted or stale claim.
- **Done Criterion:** Repository clean, restamped, and frozen at commit `wo-g1-step-13` for independent clean-copy validation.
- **Commit:** `wo-g1-step-13` — **STOP (Turn W10 complete; handoff to Read-Only Validator).**

---

## 7. Independent Read-Only Validator Procedure (Executable Clean Copy, Split `<= 12 min` Each) (`A4`, `B6`, `NEW-A1`)

> **Clean-Copy Rule (`V6_3_START_HERE.md:52`, `B6`):** Validator runs strictly read-only on a disposable clean copy exported from the frozen `wo-g1-step-13` commit into `$env:TEMP\g1_val_clean`, referencing `$STAGE = "C:\Users\lenovo\Desktop\Auto_RAG\autorag_staging"` read-only. **Never run `restamp_kit.py` in the validator.** Every command checks `$LASTEXITCODE` immediately so no later command can conceal an earlier failure.

### Validator Part 1 (`<= 12 min` — Clean-Copy Setup, Manifest, Unit Suites, Kit Checks & Exact Check 12)
```powershell
$ErrorActionPreference = "Stop"
$REPO  = "C:\Users\lenovo\Desktop\Auto_RAG"
$STAGE = "C:\Users\lenovo\Desktop\Auto_RAG\autorag_staging"
$PY    = "$STAGE\python\python.exe"
$ZIP   = "$env:TEMP\g1_val.zip"
$CLEAN = "$env:TEMP\g1_val_clean"
$KIT   = "AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\CX_Knowledge_Assistant_Build_Kit"

if (Test-Path $ZIP)   { Remove-Item $ZIP -Force }
if (Test-Path $CLEAN) { Remove-Item $CLEAN -Recurse -Force }
Push-Location $REPO
git archive --format=zip -o $ZIP HEAD; if ($LASTEXITCODE -ne 0) { Pop-Location; throw "FAIL: git archive exit=$LASTEXITCODE" }
Pop-Location
Expand-Archive -Path $ZIP -DestinationPath $CLEAN -Force

Push-Location $CLEAN
try {
  & $PY -m autorag.tools.manifest --verify autorag/manifests/offline_manifest.json --anchor autorag/manifests/manifest_anchor.sha256 --root $STAGE; if ($LASTEXITCODE -ne 0) { throw "FAIL: manifest verify exit=$LASTEXITCODE" }
  & $PY -m unittest discover -s autorag/tests -t .; if ($LASTEXITCODE -ne 0) { throw "FAIL: autorag tests exit=$LASTEXITCODE" }
  Push-Location $KIT
  & $PY -m unittest discover -s tests; $rc = $LASTEXITCODE
  Pop-Location
  if ($rc -ne 0) { throw "FAIL: kit tests exit=$rc" }
  & $PY "$KIT\tools\check_kit.py"; if ($LASTEXITCODE -ne 0) { throw "FAIL: check_kit exit=$LASTEXITCODE" }
  & $PY "$KIT\tools\check_agent_skills.py"; if ($LASTEXITCODE -ne 0) { throw "FAIL: check_agent_skills exit=$LASTEXITCODE" }
  & $PY "AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\build_v64_bundle.py" --check; if ($LASTEXITCODE -ne 0) { throw "FAIL: build_v64_bundle exit=$LASTEXITCODE" }
  # Exact Check 12 command from docs/contracts/CHECKS.md:118-124
  Push-Location $KIT
  & $PY -c "import re, pathlib; pat=re.compile(r'\b(pktmon|run as administrator|firewall rules?|ntfs permissions?|certificate installs?|msi)\b', re.I); neg=re.compile(r'(post-poc|enf-noit-|zero\s|without\s|excluded|reject|never\s)', re.I); targets=[p for p in sorted(pathlib.Path('docs/contracts').glob('*.md')) if p.name!='CHECKS.md'] + sorted(pathlib.Path('../../../PROJECT_HQ/WORK_ORDERS').glob('WO-*.md')) + sorted(pathlib.Path('../../../autorag/proofs').rglob('*.py')); bad=[]; [bad.append(f'{p.name}: {m.group(0)} -> {line.strip()[:100]}') for p in targets for sec in re.split(r'^##\s+', p.read_text(encoding='utf-8'), flags=re.M) if 'post-poc' not in sec.splitlines()[0].lower() for line in sec.splitlines() if not neg.search(line) for m in pat.finditer(line)]; assert not bad, f'Admin/IT POC violations: {bad}'; sample='Use pktmon to capture traffic.'; assert pat.search(sample) and not neg.search(sample), 'negative self-test failed'; print(f'ZERO_IT_POC_OK files={len(targets)} violations=0 self_test=PASS')"; $rc = $LASTEXITCODE
  Pop-Location
  if ($rc -ne 0) { throw "FAIL: Check 12 exit=$rc" }
  Write-Output "VALIDATOR_PART_1_ALL_PASS"
} finally {
  Pop-Location
  if (Test-Path $CLEAN) { Remove-Item $CLEAN -Recurse -Force -ErrorAction SilentlyContinue }
  if (Test-Path $ZIP)   { Remove-Item $ZIP -Force -ErrorAction SilentlyContinue }
}
```
- **Expected Output:** `"status": "PASS"` (manifest), `autorag/tests` `OK`, kit `tests` `OK`, `KIT_CHECK_OK schema_keys=224 locked_keys=17`, `SKILL_AND_AGENT_FRONTMATTER_OK`, `V64_CHECK_OK`, `ZERO_IT_POC_OK ... self_test=PASS`, `VALIDATOR_PART_1_ALL_PASS`.

### Validator Part 2 (`<= 12 min` — Clean-Copy Detached/Bounded G1 Runtime Proofs with `--root $STAGE`) (`NEW-A1`, `B6`)
```powershell
$ErrorActionPreference = "Stop"
$REPO  = "C:\Users\lenovo\Desktop\Auto_RAG"
$STAGE = "C:\Users\lenovo\Desktop\Auto_RAG\autorag_staging"
$PY    = "$STAGE\python\python.exe"
$ZIP   = "$env:TEMP\g1_val_p2.zip"
$CLEAN = "$env:TEMP\g1_val_clean_p2"

if (Test-Path $ZIP)   { Remove-Item $ZIP -Force }
if (Test-Path $CLEAN) { Remove-Item $CLEAN -Recurse -Force }
Push-Location $REPO
git archive --format=zip -o $ZIP HEAD; if ($LASTEXITCODE -ne 0) { Pop-Location; throw "FAIL: git archive exit=$LASTEXITCODE" }
Pop-Location
Expand-Archive -Path $ZIP -DestinationPath $CLEAN -Force

Push-Location $CLEAN
try {
  & $PY -m autorag.proofs.prove_oi35_pytds_tls --out "$env:TEMP\g1_val_oi35.json"; if ($LASTEXITCODE -ne 0) { throw "FAIL: prove_oi35 exit=$LASTEXITCODE" }
  & $PY -m autorag.proofs.prove_g1_model_swap --root $STAGE --out "$env:TEMP\g1_val_swap.json"; if ($LASTEXITCODE -ne 0) { throw "FAIL: prove_model_swap exit=$LASTEXITCODE" }
  & $PY -m autorag.proofs.prove_g1_c3_company_api --out "$env:TEMP\g1_val_c3.json"; if ($LASTEXITCODE -ne 0) { throw "FAIL: prove_c3 exit=$LASTEXITCODE" }
  & $PY -m autorag.proofs.prove_g1_vertical_slice --root $STAGE --out "$env:TEMP\g1_val_slice.json"; if ($LASTEXITCODE -ne 0) { throw "FAIL: prove_vertical_slice exit=$LASTEXITCODE" }
  Write-Output "VALIDATOR_PART_2_ALL_PASS"
} finally {
  Pop-Location
  if (Test-Path $CLEAN) { Remove-Item $CLEAN -Recurse -Force -ErrorAction SilentlyContinue }
  if (Test-Path $ZIP)   { Remove-Item $ZIP -Force -ErrorAction SilentlyContinue }
}
```
- **Expected Output:** All 4 proof JSONs report `"status": "PASS"` (with `"live_sql_status": "DEFERRED_TO_OWNER_SQL"`, `"sql_server_enabled": false`, `"c3_closure_status": "PENDING_OWNER_COMPANY_ENDPOINT"`, `"ephemeral_ca_evidence_label": "injected trust, not user-store evidence"`, `"evidence_scope": "bounded_detect_and_kill"`) and `VALIDATOR_PART_2_ALL_PASS`. *(If any proof risks >5 min, launch detached with `Start-Process` and bounded timeout polling, recording elapsed seconds.)*

---

## 8. Overall Gate Exit, Risks & Rollback Summary

- **`G1 BUILD COMPLETE` Criteria:** Steps 1–13 `PASS` → Clean-Copy Validator Part 1 & Part 2 `PASS` → Dual-Family Auditors + Challenger + Client Proxy + Area Manager + Opus PM-last `APPROVED`.
- **`G1 EXIT` Criteria (`HOLD` Until Satisfied):** `G1 BUILD COMPLETE` **PLUS** (1) `OWNER-SQL-01` live read-only SQL Server TLS + `HAS_PERMS_BY_NAME` + AST-guarded query proof `PASS`, AND (2) `OWNER-CI-01..03` owner push OK + first green `windows-latest` private GitHub Actions CI run. (`OWNER-C3-01` is NOT required for `G1 EXIT`; `C3` stays `PENDING` until enabled.)
- **Key Risks & Mitigations:**
  1. *`python-tds` or `truststore` wheel/licence surprise:* Step 1 checks `--only-binary=:all:` and MIT licence before Step 2+; fail-closed STOP & escalate to PM.
  2. *`pytds` real SQL Server TLS quirk beyond synthetic PRELOGIN harness:* Live SQL Server remains locked disabled (`sources.sql_server_enabled: false`) and `G1 EXIT` remains `HOLD` until `OWNER-SQL-01` passes on real SQL Server.
  3. *`N-2` polling residual risk:* Explicitly preserved in Step 5 `egress_guard.py` and proof JSONs (`bounded_detect_and_kill`); kernel firewall remains `post-POC` (`OWN-19`).
  4. *`agy` 30-min turn limit:* Enforced via 10 bounded turns (`W1–W10`, `<= ~20 min` each) with per-step commits, strict topological dependency order, and STOP checkpoints.

---

## 9. Committee Response Table (Revisions 1 & 2)

| Finding ID | Source & Severity | Summary | Disposition & Exact Plan Section |
|---|---|---|---|
| **A1** | Seat A Rev 1 (blocker) | Step 2 too large, omits `check_kit.py` doc targets (`PRD.md`, `OWNER_DECISIONS.md`, `02_STRUCTURE.md`), omits `OWN-10` metadata checks & `221` vs `223` alias resolution. | **FIXED** — Split into **Step 2 (Turn W2)** (`224` canonical keys / `17` locked, all doc targets listed, `G1_PENDING_KEYS_OI_01` cleared, `OWN-10` metadata asserted in `check_kit.py`) and **Step 3 (Turn W3)** (`autorag/engine/config.py`). |
| **A2** | Seat A Rev 1 (major) | Unpinned G1 package versions (`python-tds`, `truststore`, 4 others) and unstated G0 code reuse. | **FIXED** — **Step 1** pins `SQLAlchemy==2.1.10`, `sqlglot==30.40.0`, `pydantic==2.14.4`, `structlog==26.1.0` and locks exact versions/SHA-256/MIT wheels for `python-tds` & `truststore`. **Steps 5, 8, 9** explicitly refactor/reuse G0 `prove_zero_egress.py`, `prove_off_fwd_016.py`, and `prove_llm_loopback.py` primitives. |
| **A3** | Seat A Rev 1 (major) | Model swap under-specified against single staged GGUF (`OWN-12`). | **FIXED (PM Ruling #2)** — **Step 9** specifies two real loopback `llama-server` configs on two distinct `127.0.0.1` ports from the ONE staged `Qwen2.5-0.5B-Instruct-GGUF` (`q4_k_m`), switched by config only; no second GGUF allowed. |
| **A4** | Seat A Rev 1 (major) | Mixed write (`restamp_kit.py`) and read-only validator roles; Expected Output cited unrun checks. | **FIXED** — Moved `restamp_kit.py` to **Step 13 (Worker)** before commit `wo-g1-step-13`. **§7 (Read-Only Validator Part 1 & Part 2)** runs every advertised read-only check. |
| **A5** | Seat A Rev 1 (major) | CI workflow could not install deps on clean `windows-latest`. | **FIXED (PM Ruling #4)** — **Step 1** generates hash-pinned `autorag/requirements-ci.txt`; **Step 12** installs via `pip install --require-hashes --only-binary=:all:` and runs model-free synthetic tests only. |
| **A-m1** | Seat A Rev 1 (minor) | Clarify `sources.sql_driver` enum alignment with `python-tds` (`OI-35`). | **FIXED (PM Ruling #3)** — **Steps 2–3**: `sources.sql_driver` keeps default `pymssql`; `python-tds` added to `allowed` behind locked disabled flag `sources.python_tds_enabled: false`. |
| **A-m2** | Seat A Rev 1 (minor) | Route `MSG-OFF-*`/`MSG-ACC-*` through `config/strings.en.yaml`; clarify `test_core_purity.py` scope. | **FIXED** — **Steps 2–3** populate/load `config/strings.en.yaml`; **Step 4** scopes `test_core_purity.py` to identifiers & string literals only (excluding comments/docstrings) minus Layer-1 core vocabulary. |
| **B1** | Seat B Rev 1 (blocker) | Plan allowed PASS despite deferred live SQL & local-only CI (`V6_2_GATES_G0_G10.md:3,8`, `OWN-13`). | **FIXED (PM Ruling #1)** — **§3.2, §5.1, §8** split verdict into **`G1 BUILD COMPLETE`** vs **`G1 EXIT`** (strictly **`HOLD`** until `OWNER-SQL-01` and `OWNER-CI-01..03` pass). |
| **B2** | Seat B Rev 1 (major) | Step did not require actual `pytds` TDS/TLS negotiation through forwarder before credentials. | **FIXED** — **Step 8** executes actual `pytds.connect()` TDS 7.x PRELOGIN + TLS-in-TDS negotiation through Step 5 `EgressGuard` forwarder preserving expected hostname (`login_packets_received == 0` on wrong-name, untrusted-CA, and downgrade). |
| **B3** | Seat B Rev 1 (major) | Underspecified G0 egress/watchdog regression coverage and `N-2` residual risk. | **FIXED** — **Step 5** refactors G0 `prove_zero_egress.py` and tests all 9 `OFFLINE_RUNTIME_CONTRACT.md:90,98,164,168` vectors while explicitly preserving `"evidence_scope": "bounded_detect_and_kill"` (`N-2`). |
| **B4** | Seat B Rev 1 (major) | C3 overclaimed closure; needed disabled routes, pre-send ACL denial, and audit assertions. | **FIXED (Rev 2 PM Ruling #6)** — See **B4-rev2** below. |
| **B5** | Seat B Rev 1 (major) | Weak CI check and missing CI security/boundary controls. | **FIXED (PM Ruling #4)** — **Step 12** adds `test_ci_workflow.py` enforcing 40-char SHA pins, `contents: read`, `persist-credentials: false`, safe triggers, zero secrets, `--require-hashes` parity, and online-setup vs offline-runtime boundary. |
| **B6** | Seat B Rev 1 (major) | Omitted commands, clean-copy procedure, and per-command exit-code checks. | **FIXED (Rev 2)** — See **B6-rev2** below. |
| **B7** | Seat B Rev 1 (major) | Unrealistic turn budget and unnamed swap artifacts. | **FIXED (PM Ruling #2 & #5)** — **§2 & §6** use 13 resumable steps across **10 bounded turns (`W1–W10`, `<= ~20 min` each)** with explicit STOP points, `Worker max = 12`, and exact staged artifacts named in Step 9. |
| **NEW-A1** | Seat A Rev 2 (required) | Validator Part 2 ran `prove_g1_model_swap` and `prove_g1_vertical_slice` inside clean copy without `--root $STAGE`, where `autorag_staging/` does not exist. | **FIXED (Rev 2)** — **§7 Validator Part 2** declares `$STAGE = "C:\Users\lenovo\Desktop\Auto_RAG\autorag_staging"` and passes `--root $STAGE` to both `prove_g1_model_swap` and `prove_g1_vertical_slice`; **Steps 9 & 11** explicitly require both proof CLIs to accept `--root <staging_root>` and `--out <json_path>`. |
| **B4-rev2** | Seat B Rev 2 (required; PM Ruling #6) | C3 trust closure must stay `PENDING` in G1; ephemeral-CA tests must be labelled `"injected trust, not user-store evidence"`; add `OWNER-C3-01` and cite why not needed for `G1 EXIT`. | **FIXED (Rev 2)** — **§3.2, §4, §5.2, Step 10, §8**: `C3` stays `PENDING` (`c3_closure_status: "PENDING_OWNER_COMPANY_ENDPOINT"`); Step 10 proves component wiring (`truststore` wired, company routes locked disabled, ephemeral-CA controls explicitly labelled `"injected trust, not user-store evidence"`, pre-send ACL denial, `audit_events` logging); added **`OWNER-C3-01`** in §5.2 citing `V6_2_GATES_G0_G10.md:8`, `V6_3_START_HERE.md:71`, `12_START_STAMP.md:24`, `OPEN_ITEMS.md:45`. |
| **B6-rev2** | Seat B Rev 2 (required) | Replace Check 12 placeholder with exact `CHECKS.md` command (`file:line`) and give executable clean-copy setup/cleanup commands with individual exit-code capture. | **FIXED (Rev 2)** — **§7 Validator Part 1 & Part 2** include executable `git archive` + `Expand-Archive` + `Push-Location "$env:TEMP\g1_val_clean"` + `finally` cleanup blocks, capture `$LASTEXITCODE` on every individual command, and embed the exact Check 12 command verbatim from `docs/contracts/CHECKS.md:118-124`. |
| **NEW-B** | Seat B Rev 2 (required) | Dependency order: production `EgressGuard`/`audit` were built in Step 10 after Steps 7 & 9 already depended on them. | **FIXED (Rev 2)** — Moved production `EgressGuard` + `audit.py` + full `OFF-*` regression suite to **Step 5 (Turn W4)** before `sql_guard` (Step 6), `sql_connector` (Step 7), `tds_tls` (Step 8), `model_adapter` (Step 9), `company_api_tls` (Step 10), and `prove_g1_vertical_slice` (Step 11); renumbered Steps 1–13 and updated **Turns `W1–W10`**, TEAM CARD, §3.3, §4, and §8 consistently. |
