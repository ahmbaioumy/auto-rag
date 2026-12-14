# Work Order Plan — `WO-G0` (Environment Proof & Offline Package Inventory)

> **Status:** REVISED (REV 2) PER COMMITTEE RE-CHECKS (`run-G0-recheckA.md`, `run-G0-recheckB.md`) — READY FOR PM STAMP (`OWN-20`). **Do NOT execute any step until `PROJECT_HQ/WORK_ORDERS/WO-G0-STAMP.md` is issued.**

---

## PM RULINGS (2026-12-15)

1. **Product code root:** `R\autorag\` is **APPROVED**. The staging folder `R\autorag_staging\` is git-ignored.
2. **`OFF-FWD-016` & SQL gate:** No SQL Server is available without IT (`OWN-19`). SQL connectivity stays **DISABLED** in the product until the real `pymssql`/FreeTDS TDS path proves certificate-name validation before login. G0 evidence is an API/capability inspection + loopback TLS forwarder component test (valid-cert positive + mismatch negative + `TrustServerCertificate=yes` rejection), explicitly labelled **"component evidence only"**. The live SQL proof is deferred (`DEFERRED_LIVE_SQL_TO_G1`) until the owner provides read-only SQL access, tracked in `I\docs\OPEN_ITEMS.md`. **Fallback decision:** if `pymssql` cannot pin the hostname, evaluate pure-Python TDS (`python-tds`, MIT) at G1 (recorded as an `OPEN_ITEMS.md` candidate).
3. **Lean G0 wheelhouse & binary-only rule:** Use binary wheels only (`--only-binary=:all:`; zero sdist/MSVC compiles). The G0 wheelhouse is limited to what G0 proofs need (no `torch` in G0; `truststore` staged at G1, `smbprotocol` at G9), plus a separate full `REUSE_MAP` inventory (versions, licences, Windows wheel availability, sizes) in `staging_inventory.md`.
4. **Target PCs scope:** G0 (`WO-G0`) covers the **dev PC only**. Low-spec and high-spec target PCs are follow-up work order **`WO-G0b`** when the owner provides them.
5. **Tiny model:** `Qwen/Qwen2.5-0.5B-Instruct-GGUF` (`q4_k_m`, Apache-2.0) is **accepted**. Pin the exact HF commit + SHA-256 at Step 5.
6. **Step 8 (`PUB-FEAS-023`) split execution:** Worker runs `signed_in` automatically; `locked_screen`, `sleep_wake`, and `signed_out` are run by the **owner** via a ≤5-line runbook, recording state per run. Owner-assisted steps need zero IT/admin (`OWN-19`).
7. **Licence allow-list (replaces "0 copyleft"):** Allowed: permissive licences (`MIT`, `Apache-2.0`, `BSD-2-Clause`, `BSD-3-Clause`, `PSF-2.0`, `MIT-0`, `ISC`, `Public Domain`), `LGPL-2.1` for unmodified dynamically replaceable `pymssql` (`D22`), and `MPL-2.0` for `python-build-standalone` (retaining notices). Rejected: `GPL`, `AGPL`, `CC-BY-SA`, non-commercial weight licences, and source-available/enterprise licences.
8. **Shell & Validator:** All Proof Commands must be valid **Windows PowerShell 5.1**. Validator = **fresh agy Hydrogen session** (`GPT Luna` fallback only if agy is unavailable).

---

## 1. Plan Header — `WO-G0`

- **Tier:** `Tier-F` (dependencies, offline runtime, standard-user Windows proofs, G0 gate exit)
- **Kit Sources:**
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/V6_3_START_HERE.md` (`ALLOWED`)
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/V6_2_GATES_G0_G10.md` (`ALLOWED`)
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/OWNER_DECISIONS.md` (`ALLOWED`)
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/REUSE_MAP.md` (`ALLOWED`)
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/OPEN_ITEMS.md` (`ALLOWED`)
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/OFFLINE_RUNTIME_CONTRACT.md` (`ALLOWED`)
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/PUBLICATION_CONTRACT.md` (`ALLOWED`)
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/ACCESS_CONTRACT.md` (`ALLOWED`)
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/CHECKS.md` (`ALLOWED`)
  - `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/config/config.schema.yaml` (`RESTRICTED: PRODUCT-ASSET` — C1 fix only, authorized under `12_START_STAMP.md`)
  - `PROJECT_HQ/12_START_STAMP.md`, `PROJECT_HQ/14_AI_TEAM_ROSTER.md`, `PROJECT_HQ/15_BRIEF_TEMPLATES.md` (`ALLOWED`)
  - Zero `HISTORICAL` sources used.
- **Required Skills:** `desktop-cross-platform`, `local-llm-ops`, `security-baseline`, `core-reuse-benchmark`, `config-first`, `sqlserver-readonly`, `work-protocol`, `audit-checklist`, `python-testing-patterns*`, `differential-review*`
- **OWN-10 / OWN-19 Checks:** Zero hard-coded operational values in product code (`autorag/` reads from config/manifest); strictly standard-user `single_pc` mode during POC (`OWN-19`): zero admin rights, zero MSI/ODBC/SQL Express installs, zero Windows certificate-store changes, zero OS firewall edits, zero `pktmon`/elevated tools.
- **Rollback:** Each step creates one local commit (`wo-g0-step-N`). Roll back via `git revert <commit>` (or `git reset --hard <pre-WO-G0-commit>` before push). Downloaded staging artifacts live in git-ignored `autorag_staging/` and `.venv/` and can be deleted cleanly without affecting tracked files. Kit doc edits are reversible via `git revert` + `python PROJECT_HQ/tools/restamp_kit.py`.

---

## 2. TEAM CARD — `WO-G0`

- **Worker Brief Header:** Briefs use `PROJECT_HQ\15_BRIEF_TEMPLATES.md`
- **WO ID:** `WO-G0`
- **Tier:** `Tier-F`
- **Stamp / Approval Line:** *Pending PM stamp →* `PROJECT_HQ/WORK_ORDERS/WO-G0-STAMP.md @ <commit>` (Planning & revision authorized by Opus PM, 2026-12-15)
- **Active Members (Role → Model → Skills):**
  - **PM:** `Opus` → `autorag-team`, `prd-guardian`, `work-protocol`
  - **Committee (`technical_reuse`):** `Gemini Neon` → `desktop-cross-platform`, `local-llm-ops`, `core-reuse-benchmark`, `config-first`, `generic-core-boundary`, `plugin-security`, `work-protocol`
  - **Committee (`security_offline`):** `GPT Sol (gpt-6.1-sol)` → `security-baseline`, `sqlserver-readonly`, `local-llm-ops`, `desktop-cross-platform`, `test-golden`, `plugin-security`, `audit-checklist`, `differential-review*`
  - **Committee (`value`):** `Claude-family` → `prd-guardian`, `audit-checklist`
  - **Worker:** `agy gemini-4-hydrogen-medium` → `work-protocol`, `config-first`, `desktop-cross-platform`, `local-llm-ops`, `security-baseline`, `sqlserver-readonly`, `python-testing-patterns*`
  - **Validator / Runner:** `fresh agy Hydrogen session` (`GPT Luna` fallback **only** if agy is unavailable; PM Ruling #8) → `test-golden`, `evaluation`, `python-testing-patterns*`
  - **Auditors (2 families):** `GPT Sol` + `Claude-family` (`agy sonnet` → `claude-alt sonnet` → `main sonnet`) → `audit-checklist`, `security-baseline`, `differential-review*`, `spec-to-code-compliance*`
  - **Challenger:** `GPT gpt-6-astra` (→ `agy claude-opus`) → `audit-checklist`, `property-based-testing*`, `differential-review*`
  - **Client Proxy:** `Gemini Neon` → `prd-guardian`
  - **Area Manager:** `Claude-family` → `autorag-team`, `audit-checklist`
- **Run Order:** `committee (completed; re-check if requested by PM) → PM stamp (WO-G0-STAMP.md) → worker (Steps 1–10; owner runs Step 8 non-signed-in states) → validator (fresh agy Hydrogen) → auditors (2 families parallel) + challenger → client_proxy → area_manager → PM-last`
- **Stop / Escalation Points:** Missing stamp/approval; any admin/IT requirement (`OWN-19` fail); missing binary Windows wheel or rejected licence; manifest trust-anchor mismatch (`OFF-TAMP-014`); >3 loop rounds; quota <40% on GPT windows; target/end-state change → owner.
- **Consumption Budget:**
  - **Max runs per role:** PM=2 (stamp + final), Committee=3 (1 per seat), Worker=3 (1 initial + max 2 fix rounds), Validator=2 (initial + post-fix), Auditors=4 (2 families × up to 2 rounds: initial + targeted re-audit), Challenger=1, Client Proxy=1, Area Manager=1. **Total max = 17 runs** (expected ~12 runs on clean pass).
  - **Effort:** `medium` (`high` only in round 3 if reached).
  - **Expected GPT / agy usage:** GPT 3–4 expected (max 5: committee security, auditor A + targeted re-audit, challenger; zero GPT Validator usage to protect 48% weekly margin above 40% floor); agy 3–5 expected (max 6: worker + fresh agy Hydrogen validator).
  - **GPT usage-gate reading:** Run `node scripts/launcher/quota.mjs` before dispatch (require ≥ 40% remaining in 5h and weekly windows).

---

## 3. Product Code Root & `.gitignore` Design (Step 1 Target)

- **Product code root (APPROVED — PM Ruling #1):** `R\autorag\` (keeps product code cleanly separated from `AutoRAG_Opus_Handoff\` kit specs and `PROJECT_HQ\` governance); staging folder `R\autorag_staging\` is git-ignored.
- **Layout:**
  ```text
  C:\Users\lenovo\Desktop\Auto_RAG\
  ├── autorag\                          # Product runtime & G0 proof scripts (tracked)
  │   ├── pyproject.toml
  │   ├── manifests\
  │   │   ├── offline_manifest.json     # Full transitive SHA-256, licence, size, source_origin (tracked)
  │   │   ├── manifest_anchor.sha256    # External trust anchor outside mutable staging (OFF-TAMP-014)
  │   │   ├── python_runtime_anchor.sha256 # Pre-invocation archive + python.exe SHA-256 anchor (Get-FileHash)
  │   │   └── LICENCES\                 # Retained licence & notice files (incl. LGPL-2.1, PSF/MPL-2.0)
  │   ├── engine\                       # Product engine modules (G1+; SQL disabled until live OFF-FWD-016)
  │   ├── proofs\                       # G0 standard-user proof scripts (inventory, egress, pub_feas, off_fwd, llm_loopback)
  │   ├── tools\                        # Manifest builder, trust-anchor verifier & licence allow-list checker
  │   └── tests\                        # Unit tests (no network, no model required)
  ├── autorag_staging\                  # One-time offline downloads (GIT-IGNORED)
  │   ├── python\                       # python-build-standalone extracted runtime
  │   ├── wheelhouse\                   # Lean G0 binary .whl files (--only-binary=:all:)
  │   ├── models\                       # Accepted Qwen2.5-0.5B-Instruct GGUF q4_k_m
  │   └── llama_cpp\                    # llama-server.exe + DLLs (CPU build)
  └── .gitignore                        # Ignores autorag_staging/, *.gguf, *.whl, *.onnx, *.exe, .venv/, autorag/data/
  ```
- **`.gitignore` additions:** `autorag_staging/`, `*.gguf`, `*.whl`, `*.onnx`, `autorag/data/`, `*.sqlite` (outside `poc/`). Tracked artefacts (`autorag/manifests/offline_manifest.json`, `manifest_anchor.sha256`, `LICENCES/`, and `PROJECT_HQ/WORK_ORDERS/g0_evidence/*.json`) stay under Git while multi-hundred-MB binaries remain ignored.

---

## 4. Offline Package, Runtime, Model & Binary Inventory (`REUSE_MAP` + `D-REUSE-02` + `OWN-12`)

Downloads happen **ONCE** into `R\autorag_staging\` during Step 5 using `--only-binary=:all:` (zero sdist/MSVC compiles). Per PM Ruling #3, G0 **installs only the lean G0 proof packages** into `autorag_staging\python\` (no `torch`; `truststore` deferred to G1, `smbprotocol` deferred to G9) and **inventories** the full `REUSE_MAP` (including G6-deferred heavy packages, wheel availability, sizes, and licences) separately in `staging_inventory.md`. Every staged file plus its **complete transitive wheel closure** is pinned in `offline_manifest.json` (`asset_id`, `category`, `version`, `local_path`, `sha256`, `size_bytes`, `code_licence`, `weight_licence`, `source_origin`) and anchored outside mutable staging in `autorag/manifests/manifest_anchor.sha256` (plus DPAPI `keyring` anchor for staged weights) per `OFF-TAMP-014`.

### 4.1 Licence Allow-List Policy (PM Ruling #7)
- **Allowed:** Permissive (`MIT`, `Apache-2.0`, `BSD-2-Clause`, `BSD-3-Clause`, `PSF-2.0`, `MIT-0`, `ISC`, `Public Domain`), `LGPL-2.1` (**only** for unmodified dynamically replaceable `pymssql`, `D22`), `MPL-2.0` (`python-build-standalone`, notice retained).
- **Rejected:** `GPL`, `AGPL`, `CC-BY-SA`, non-commercial weight licences, source-available/enterprise licences.

### 4.2 G0 Staged Runtime & Proof Wheelhouse (Installed in Step 5)

| Category | Artifact / Package | Version Pinning | Licence (Allow-List) | Notes |
|---|---|---|---|---|
| **Python Runtime** | `python-build-standalone` (`cpython-3.12.x-x86_64-pc-windows-msvc-install_only.tar.gz`) | Exact `3.12.x` release tag + SHA-256 at Step 5 | PSF-2.0 / MPL-2.0 | Zero admin; notices saved in `LICENCES/` (`D-REUSE-05`). |
| **Local LLM Binary** | `ggml-org/llama.cpp` `llama-server` Windows CPU (`win-avx2-x64` or `win-noavx-x64` per Step 2) | Exact release tag + SHA-256 at Step 5 | MIT | Binds `127.0.0.1` only; `--no-webui`; no CORS; no tools (`D-REUSE-04`). |
| **Tiny GGUF Model** | `Qwen/Qwen2.5-0.5B-Instruct-GGUF` (`q4_k_m`, ~400 MB) — **Accepted (PM Ruling #5)** | Exact HF commit + filename + SHA-256 at Step 5 | Apache-2.0 | `OWN-12`; SHA-256 verified before exec and on every load. |
| **G0 Proof Wheels** | `psutil==7.0.0`, `keyring==25.7.0`, `pymssql==2.4.8`, `httpx` (exact `0.28.x`), `pytest` (exact `8.x`), `PyYAML` (exact `6.x`), `cryptography` (exact `44.x`, local test TLS cert gen for Step 9) + full transitive binary wheel closure | Exact versions + SHA-256 of every `.whl` recorded in `offline_manifest.json` | BSD-3, MIT/PSF, LGPL-2.1 (dynamic, `D22`), BSD-3, MIT, MIT, Apache-2.0/BSD-3 | `--only-binary=:all:`; zero `torch`; zero runtime repair downloads (`PIP_NO_INDEX=1`). |

### 4.3 Full `REUSE_MAP` Inventory Recorded Separately in `staging_inventory.md` (Not Installed in G0)
Recorded with Windows `cp312` binary-wheel availability, pinned version, estimated size, transitive risk (e.g., `torch` pull check), and licence verification:
- **G1–G5 Core:** `SQLAlchemy 2.1.10` (MIT), `sqlglot 30.40.0` (MIT), `datasketch 2.0.0` (MIT), `rapidfuzz 3.14.7` (MIT), `dbt-semantic-interfaces 0.10.5` (Apache-2.0), `pydantic` (pin exact `2.x`, MIT), `APScheduler 3.11.3` (MIT), `Alembic` (pin exact `1.x`, MIT), `itsdangerous 2.2.0` (BSD-3), `structlog 26.1.0` (MIT/Apache-2.0), `FastAPI 0.168.0` (MIT), `Uvicorn 0.30.3` (BSD-3), `Jinja2 3.1.6` (BSD-3), `openpyxl 3.1.5` (MIT), `ranx 0.3.21` (MIT), local `htmx` (pin exact `2.x`, BSD-2), local `Chart.js 4.4.7` (MIT).
- **G6-Deferred Heavy ML (`D-REUSE-03`, no `torch` in G0):** `docling 2.156.0` (MIT), `docling-core 2.51.1` (MIT), `markitdown 0.1.10` (MIT), `rapidocr-onnxruntime 1.4.4` (Apache-2.0), `fastembed 0.9.1` (Apache-2.0), `lancedb 0.42.1` (Apache-2.0 — Windows wheel availability & licence verified at G0, disabled until G6 entry).
- **Explicitly Excluded from G0 (PM Ruling #3):** `pyodbc 5.5.0` (needs admin MS ODBC MSI), `truststore` (stage at G1), `smbprotocol` (stage at G9).

---

## 5. Step-by-Step Execution Plan

> All Proof Commands below are valid **Windows PowerShell 5.1** (run from `R = C:\Users\lenovo\Desktop\Auto_RAG`).

### Step 1 — Create Product Code Root `autorag/` and Update `.gitignore`
- **Files:** `R\.gitignore`, `R\autorag\pyproject.toml`, `R\autorag\__init__.py`, `R\autorag\proofs\__init__.py`, `R\autorag\tools\__init__.py`, `R\autorag\tests\__init__.py`, `R\autorag\manifests\LICENCES\.gitkeep`
- **Test First:** N/A (directory/gitignore scaffold; verified by `git status` and `git check-ignore`).
- **Proof Command:** `git check-ignore -v autorag_staging/test.gguf autorag_staging/wheelhouse/x.whl`
- **Expected Output:** Both paths match `.gitignore` rules (`autorag_staging/`).
- **Done Criterion:** `R\autorag\` layout exists, `pyproject.toml` declares project metadata with zero hard-coded paths/URLs, and `autorag_staging/` is git-ignored.
- **Commit:** `wo-g0-step-1`

### Step 2 — Write & Run Read-Only Standard-User Dev PC Inventory Script (Dev PC Only; `WO-G0b` Later)
- **Files:** `R\autorag\proofs\pc_inventory.py`, `R\autorag\tests\test_pc_inventory.py`, output report `R\PROJECT_HQ\WORK_ORDERS\g0_evidence\pc_inventory.json`
- **Test First:** `R\autorag\tests\test_pc_inventory.py` — unit test with mocked `platform`/`ctypes`/`shutil` verifying JSON schema keys (`os_version`, `is_admin`, `python_version`, `ram_total_gb`, `cpu_cores`, `disk_free_gb`, `avx2_supported`, `timestamp_utc`, `host_scope`) and read-only execution.
- **Proof Command:** `python -m unittest autorag.tests.test_pc_inventory -v; if ($LASTEXITCODE -ne 0) { throw "test failed" }; python -m autorag.proofs.pc_inventory --out PROJECT_HQ/WORK_ORDERS/g0_evidence/pc_inventory.json`
- **Expected Output:** Unit tests `OK`; `pc_inventory.json` written with `is_admin: false` (standard user), `host_scope: "dev_pc_only"`, real Windows build, RAM, CPU, disk free space, and `avx2_supported` boolean (target PCs deferred to `WO-G0b` per PM Ruling #4).
- **Done Criterion:** Dev PC inventory JSON generated as standard user with zero elevated calls.
- **Commit:** `wo-g0-step-2`

### Step 3 — Fix `START_STAMP` C1 (`OWN-18` `sql_table`) and Start-Stamp Minors
- **Files:**
  - `I\docs\contracts\ACCESS_CONTRACT.md` (`:22, :121` — lock `auth.method` to `local`; explicitly reject `auth.method=sql_table` at startup/save; mark related `sql_table` keys legacy fixture-only per `OWN-18`)
  - `I\config\config.schema.yaml` (`:191` — lock `auth.method` `allowed: [local]`, `default: local`, `locked: true`; mark `users_connection`/`users_table`/column keys legacy fixture-only)
  - `I\config\profiles\poc_test.yaml` (isolate legacy `auth.method: sql_table` fixture with explicit legacy-fixture marker or align to `local` so schema validation stays clean)
  - Locked-count docs (`I\docs\PRD.md`, `I\docs\OWNER_DECISIONS.md`, `R\PROJECT_HQ\02_STRUCTURE.md` — update locked setting count `11 -> 12` to match `config.schema.yaml` after locking `auth.method`)
  - `I\docs\contracts\CHECKS.md` (`:123` — harden Check 12 to scan `PROJECT_HQ/WORK_ORDERS/*.md` + `autorag/proofs/` for admin/IT terms outside `post-POC` sections, with a negative self-test)
  - `I\docs\KIT_FILE_MAP.md` (`:343-351` — update `OWN-09..18` → `OWN-09..19`)
  - `R\PROJECT_HQ\09_BACKGROUND.md` (`:14` — update `OWN-14..OWN-18` → `OWN-14..OWN-19`)
- **Test First:** Run kit unittest suite and Check 12 before/after edits; verify negative Check 12 test fails when an unapproved admin term is injected outside `docs/contracts/` and `auth.method=sql_table` is rejected.
- **Proof Command:** `Push-Location AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\CX_Knowledge_Assistant_Build_Kit; try { python -B -m unittest discover -s tests; if ($LASTEXITCODE -ne 0) { throw "unittest failed" }; python tools\check_agent_skills.py; if ($LASTEXITCODE -ne 0) { throw "skills check failed" } } finally { Pop-Location }` + Check 12 command from `CHECKS.md`.
- **Expected Output:** `124`+ unit tests `OK`, `check_agent_skills.py` `OK`, `ZERO_IT_POC_OK violations=0`, locked count reconciled (`12`), `auth.method=sql_table` rejected and `poc_test.yaml` isolated.
- **Done Criterion:** C1 (including `poc_test.yaml` isolation + locked-count update) and all 3 start-stamp minors closed and verified.
- **Commit:** `wo-g0-step-3`

### Step 4 — Implement `tools/check_kit.py` (`OI-02`) and Trust-Anchored Manifest Verifier
- **Files:** `I\tools\check_kit.py`, `R\autorag\tools\manifest.py`, `R\autorag\tests\test_manifest.py`
- **Test First:** `R\autorag\tests\test_manifest.py` — (1) positive manifest + external trust-anchor verification; (2) single-file 1-byte tamper (`OFF-CHK-006` / `MSG-OFF-02`); (3) **simultaneous artifact + manifest tampering** rejected against external trust anchor (`OFF-TAMP-014`); (4) licence allow-list tests: `MIT`/`Apache-2.0`/`MPL-2.0` and `LGPL-2.1` (for `pymssql` only) **pass**, while `GPL-3.0`, `AGPL-3.0`, `CC-BY-SA`, and non-commercial weight licences are **rejected**.
- **Proof Command:** `Push-Location AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\CX_Knowledge_Assistant_Build_Kit; try { python tools\check_kit.py; if ($LASTEXITCODE -ne 0) { throw "check_kit failed" } } finally { Pop-Location }; python -m unittest autorag.tests.test_manifest -v`
- **Expected Output:** `check_kit.py` exits `0` validating schema vs `default.yaml`, `config/profiles/*.yaml`, `group.key` references, locked count (`12`), and doc counts; `test_manifest` passes all positive, `OFF-CHK-006`, `OFF-TAMP-014`, and licence allow-list cases.
- **Done Criterion:** `OI-02` closed (with `config/profiles/*.yaml` checks) and trust-anchored manifest + licence verifier passing.
- **Commit:** `wo-g0-step-4`

### Step 5 — One-Time Lean Offline Staging (`python-build-standalone`, Binary Wheelhouse, `llama-server`, Accepted Tiny GGUF) + Trust-Anchored `offline_manifest.json`
- **Files:** `R\autorag_staging\*` (git-ignored), `R\autorag\manifests\offline_manifest.json`, `R\autorag\manifests\manifest_anchor.sha256`, `R\autorag\manifests\python_runtime_anchor.sha256`, `R\autorag\manifests\LICENCES\*`, `R\PROJECT_HQ\WORK_ORDERS\g0_evidence\staging_inventory.md`
- **Test First:** Pre-invocation verification of `python-build-standalone` archive + extracted `python.exe` via Windows built-in `Get-FileHash -Algorithm SHA256` against pinned SHA-256 and `python_runtime_anchor.sha256` **before** running staged Python; then `autorag\tools\manifest.py --verify` against `manifest_anchor.sha256` before installing wheels or launching `llama-server`.
- **Proof Command:**
  1. Download `python-build-standalone` `3.12.x` archive into `autorag_staging\downloads\` and verify its SHA-256 with Windows built-in `Get-FileHash` (standard user, already-trusted OS tool) **before extracting**:
     `if ((Get-FileHash autorag_staging\downloads\<archive> -Algorithm SHA256).Hash -ne '<pinned_upstream_sha256>') { throw "python archive hash mismatch" }`
  2. Extract into `autorag_staging\python\`, pin + verify the extracted `python.exe` SHA-256 with `Get-FileHash` against external `autorag\manifests\python_runtime_anchor.sha256` **before its first invocation**:
     `$pyHash = (Get-FileHash autorag_staging\python\python.exe -Algorithm SHA256).Hash; if ($pyHash -ne (Get-Content autorag\manifests\python_runtime_anchor.sha256).Trim()) { throw "python.exe hash mismatch" }`
  3. **Only after `Get-FileHash` passes**, download remaining staged artefacts once into `autorag_staging\`: `llama-server` Windows CPU zip matching Step 2 AVX2 result; accepted `Qwen/Qwen2.5-0.5B-Instruct-GGUF` (`q4_k_m`, Apache-2.0, pinning exact HF commit + SHA-256); and lean G0 proof wheels via `autorag_staging\python\python.exe -m pip download --only-binary=:all: --dest autorag_staging\wheelhouse psutil==7.0.0 keyring==25.7.0 pymssql==2.4.8 httpx pytest PyYAML cryptography` (zero `torch`, zero `truststore`/`smbprotocol`).
  4. Write `offline_manifest.json` (complete transitive wheel closure + runtime + binary + model), retain licence notices in `autorag\manifests\LICENCES\`, and write external trust anchor `autorag\manifests\manifest_anchor.sha256` (plus DPAPI `keyring` anchor for staged weights).
  5. **Verify manifest anchor via `Get-FileHash`, then run staged Python manifest verifier before wheel installation/execution:**
     `if ((Get-FileHash autorag\manifests\offline_manifest.json -Algorithm SHA256).Hash -ne (Get-Content autorag\manifests\manifest_anchor.sha256).Trim()) { throw "manifest anchor mismatch" }; autorag_staging\python\python.exe -m autorag.tools.manifest --verify autorag\manifests\offline_manifest.json --anchor autorag\manifests\manifest_anchor.sha256 --root autorag_staging; if ($LASTEXITCODE -ne 0) { throw "manifest verify failed" }`
  6. Install strictly offline with zero repair downloads: `$env:PIP_NO_INDEX='1'; $env:HF_HUB_OFFLINE='1'; autorag_staging\python\python.exe -m pip install --no-index --only-binary=:all: --find-links autorag_staging\wheelhouse psutil==7.0.0 keyring==25.7.0 pymssql==2.4.8 httpx pytest PyYAML cryptography`
  7. Record full `REUSE_MAP` inventory (all G1–G6 packages incl. `lancedb 0.42.1`, `docling`, `fastembed`, sizes, licences, Windows `cp312` binary-wheel status, exact pinned versions for `pydantic`/`Alembic`/`httpx`/`htmx`/`pytest`) in `staging_inventory.md`.
- **Expected Output:** `Get-FileHash` passes for archive, `python.exe`, and `offline_manifest.json` before first staged Python invocation; `0` sdist builds, `0` excluded packages (`torch`/`truststore`/`smbprotocol` absent from G0 wheelhouse), exact HF commit + SHA-256 pinned for `Qwen/Qwen2.5-0.5B-Instruct-GGUF` `q4_k_m`, `0` SHA-256 mismatches, `0` trust-anchor mismatches, `0` licence-allow-list violations, `LICENCES/` populated.
- **Done Criterion:** Staged Python verified by built-in `Get-FileHash` before first invocation; lean offline runtime + binary wheelhouse + model + `llama-server` staged once, pre-install verified against external trust anchors, and full `REUSE_MAP` inventoried.
- **Commit:** `wo-g0-step-5`

### Step 6 — Proof (a): Offline `llama-server` on `127.0.0.1` with JSON-Schema Output & Latency
- **Files:** `R\autorag\proofs\prove_llm_loopback.py`, `R\autorag\tests\test_llm_loopback.py`, `R\PROJECT_HQ\WORK_ORDERS\g0_evidence\proof_llm_loopback.json`
- **Test First:** `R\autorag\tests\test_llm_loopback.py` — validates JSON-schema parsing, non-`127.0.0.1` endpoint rejection (`OFF-HOST-007`), `HF_HUB_OFFLINE=1` + stripped proxy env, and pre-load GGUF SHA-256 check (`OFF-CHK-006`).
- **Proof Command:** `$env:HF_HUB_OFFLINE='1'; $env:TRANSFORMERS_OFFLINE='1'; $env:PIP_NO_INDEX='1'; $env:NO_PROXY='*'; Remove-Item Env:HTTP_PROXY,Env:HTTPS_PROXY,Env:ALL_PROXY -ErrorAction SilentlyContinue; autorag_staging\python\python.exe -m autorag.proofs.prove_llm_loopback --manifest autorag\manifests\offline_manifest.json --anchor autorag\manifests\manifest_anchor.sha256 --out PROJECT_HQ\WORK_ORDERS\g0_evidence\proof_llm_loopback.json`
- **Expected Output:** `llama-server` launched with `--host 127.0.0.1 --port <ephemeral> --no-webui` (no CORS flag, no tools/jinja tool-calling), verifies GGUF SHA-256 on load (`sha256_verified: true`), serves constrained `response_format` `json_schema` output offline, and records `cors_header_absent: true`, `non_loopback_sockets: 0` (via `psutil`), `cold_start_ms > 0`, `warm_latency_ms > 0`, `tokens_per_sec > 0`, `clean_shutdown: true`, `status: "PASS"`.
- **Done Criterion:** All assertions pass and `proof_llm_loopback.json` records verified latency, no CORS, 0 non-loopback sockets, and clean child shutdown.
- **Commit:** `wo-g0-step-6`

### Step 7 — Proof (b): Standard-User Bounded Egress Detection Proof (`psutil` Watchdog + Socket Guard + 30-Min Offline Observation)
- **Files:** `R\autorag\proofs\prove_zero_egress.py`, `R\autorag\tests\test_zero_egress.py`, `R\PROJECT_HQ\WORK_ORDERS\g0_evidence\proof_zero_egress.json`, `R\PROJECT_HQ\WORK_ORDERS\g0_evidence\proof_offline_30min.json`
- **Scope Honesty (`N-2`, `OWN-19`):** Framed explicitly as **bounded detect-and-kill evidence** (retaining the documented `<250 ms` native short-burst residual risk; neither disconnected operation nor user-mode polling claims "zero packets ever"). Separates two sub-proofs:
  1. **Sub-proof 7a — Disconnected 30-Minute Offline Observation:** With network disconnected, run staged Python runtime + `llama-server` for 30 minutes while `psutil 7.0.0` scans **engine PID AND all descendant child PIDs** across **TCP and UDP** (`net_connections(kind='inet')`, `poll_interval_ms <= 250`); assert `non_allowlisted_sockets == 0` and zero runtime repair downloads.
  2. **Sub-proof 7b — Guard & Watchdog Validation (Zero Internet Traffic):** Using a deterministic non-allowlisted local trap port on `127.0.0.1` (excluded from test allow-list; never sending packets to public IPs like `93.184.216.34`), prove: (i) pure-Python `socket` guard raises `EgressBlockedError`; (ii) **engine-own-PID** raw/native socket violation detected & halted (`OFF-NATIVE-015`); (iii) **descendant child-PID** non-allowlisted TCP & UDP sockets detected & killed (`OFF-CHILD-011`); (iv) synchronous `egress_blocked` row in `audit.sqlite` + atomic `last_egress_block.json` before halt (`OFF-HALT-017`); and (v) **fail-closed abort** when `psutil` watchdog initialization/polling fails.
- **Test First:** `R\autorag\tests\test_zero_egress.py` — unit tests for Python socket guard, engine-own-PID detection, child TCP/UDP detection against local trap listener, `last_egress_block.json`/`audit.sqlite` flush, and fail-closed watchdog failure.
- **Proof Command:** `autorag_staging\python\python.exe -m unittest autorag.tests.test_zero_egress -v; if ($LASTEXITCODE -ne 0) { throw "egress tests failed" }; autorag_staging\python\python.exe -m autorag.proofs.prove_zero_egress --mode guard --out PROJECT_HQ\WORK_ORDERS\g0_evidence\proof_zero_egress.json; autorag_staging\python\python.exe -m autorag.proofs.prove_zero_egress --mode offline_soak --duration-min 30 --out PROJECT_HQ\WORK_ORDERS\g0_evidence\proof_offline_30min.json`
- **Expected Output:** `poll_interval_ms <= 250`, `non_allowlisted_sockets == 0` over 30-min disconnected observation; all 5 guard/watchdog/fail-closed checks `PASS`; residual `<250 ms` native short-burst risk explicitly recorded.
- **Done Criterion:** Both sub-proofs pass as standard user without `pktmon` or admin tools (`OWN-19`).
- **Commit:** `wo-g0-step-7`

### Step 8 — Proof (c): `PUB-FEAS-023` (Stateful 4-State `schtasks` + Windows Vault `keyring` Proof)
- **Files:** `R\autorag\proofs\prove_pub_feas_023.py`, `R\autorag\tests\test_pub_feas_023.py`, `R\PROJECT_HQ\WORK_ORDERS\g0_evidence\proof_pub_feas_023.json`
- **Test First:** `R\autorag\tests\test_pub_feas_023.py` — tests (1) active `keyring` backend is Windows Credential Manager (`WinVaultKeyring`, rejecting plaintext/fallback backends); (2) **forced vault-unavailable negative test** (`OFF-VAULT-008`: fails closed with `MSG-ACC-04`, zero plaintext file/env/log fallback); (3) synthetic credential (`autorag_g0_synthetic_test_key`) write/read/delete cleanup; (4) `schtasks` standard-user `/RL LIMITED` command builder and JSON state merger.
- **Stateful Multi-Run CLI & Owner Runbook (≤5 lines, PM Ruling #6):**
  - Worker executes `signed_in` automatically and verifies vault backend + forced vault-unavailable refusal + cleanup.
  - **Owner Runbook (4 lines — zero IT/admin, `OWN-19`):**
    1. Run `autorag_staging\python\python.exe -m autorag.proofs.prove_pub_feas_023 --state locked_screen --out PROJECT_HQ\WORK_ORDERS\g0_evidence\proof_pub_feas_023.json`, lock Windows (`Win+L`) for 2 min, then unlock.
    2. Run `... --state sleep_wake --out PROJECT_HQ\WORK_ORDERS\g0_evidence\proof_pub_feas_023.json`, put PC to sleep for 2 min, then wake and sign in.
    3. Run `... --state signed_out --out PROJECT_HQ\WORK_ORDERS\g0_evidence\proof_pub_feas_023.json`, sign out for 2 min, then sign back in.
    4. Run `... --cleanup --out PROJECT_HQ\WORK_ORDERS\g0_evidence\proof_pub_feas_023.json` to remove the synthetic credential and scheduled task.
- **Proof Command (Worker automated slice):** `autorag_staging\python\python.exe -m unittest autorag.tests.test_pub_feas_023 -v; if ($LASTEXITCODE -ne 0) { throw "pub_feas tests failed" }; autorag_staging\python\python.exe -m autorag.proofs.prove_pub_feas_023 --state signed_in --out PROJECT_HQ\WORK_ORDERS\g0_evidence\proof_pub_feas_023.json`
- **Expected Output:** `WinVaultKeyring` confirmed; forced vault-unavailable negative test fails closed with `0` plaintext leakage; 4-row table records **`task_executed`** and **`vault_accessible`** **separately** per state (never inferring vault failure merely from `signed_out`), maps failing states to `catch_up_on_wake` (`PUB-WAKE-004`), and confirms `--cleanup` deletes both synthetic credential and scheduled task.
- **Done Criterion:** Unit tests + `signed_in` pass automatically; owner-assisted 3 states + cleanup complete the 4-row evidence table before G0 exit.
- **Commit:** `wo-g0-step-8`

### Step 9 — Proof (d): `OFF-FWD-016` Component Evidence Only (`DEFERRED_LIVE_SQL_TO_G1`)
- **Files:** `R\autorag\proofs\prove_off_fwd_016.py`, `R\autorag\tests\test_off_fwd_016.py`, `R\PROJECT_HQ\WORK_ORDERS\g0_evidence\proof_off_fwd_016.json`, `I\docs\OPEN_ITEMS.md` (track deferred live SQL proof + `python-tds` fallback candidate)
- **Binding Product Gate (PM Ruling #2):** SQL connectivity stays **DISABLED** in the product until the real `pymssql`/FreeTDS TDS path proves certificate-name validation before login. Zero IT installs, zero SQL Server Express, zero Windows certificate-store changes (`OWN-19`). All local TLS forwarder results are explicitly labelled **`"component_evidence_only"`** (the byte-passthrough forwarder does not perform TLS validation itself).
- **Required Checks:**
  1. **API & FreeTDS capability inspection:** Inspect `pymssql 2.4.8` / `_mssql` connect signature and bundled FreeTDS TLS hostname-validation parameters; output explicit `pymssql_hostname_pin_supported: true|false`. If `false`, flag `OD-04` and record **`python-tds` (MIT, pure-Python TDS)** as the G1 fallback candidate in `I\docs\OPEN_ITEMS.md`.
  2. **Loopback forwarder component test (positive + negative controls):** Against a local self-signed TLS test endpoint (using `cryptography` in-memory ephemeral CA/cert, zero OS cert-store writes), pass traffic through the IPv4-pinned `127.0.0.1:<ephemeral>` forwarder and verify: (a) **valid-certificate positive control** (matching hostname + ephemeral test CA succeeds), (b) **mismatched-hostname negative control** (refused without `TrustServerCertificate=yes`), and (c) **config negative control** (`TrustServerCertificate=yes` rejected at startup with `MSG-OFF-03`).
  3. **Deferral tracking:** Record `evidence_scope: "component_evidence_only"`, `sql_connectivity_enabled: false`, `status: "DEFERRED_LIVE_SQL_TO_G1"` in `proof_off_fwd_016.json` and log the open item + `python-tds` fallback candidate in `I\docs\OPEN_ITEMS.md`.
- **Test First:** `R\autorag\tests\test_off_fwd_016.py` — tests IPv4-only pinning, valid-cert positive control, mismatched-hostname negative control, and `TrustServerCertificate=yes` rejection (`MSG-OFF-03`).
- **Proof Command:** `autorag_staging\python\python.exe -m unittest autorag.tests.test_off_fwd_016 -v; if ($LASTEXITCODE -ne 0) { throw "off_fwd tests failed" }; autorag_staging\python\python.exe -m autorag.proofs.prove_off_fwd_016 --out PROJECT_HQ\WORK_ORDERS\g0_evidence\proof_off_fwd_016.json`
- **Expected Output:** `pymssql 2.4.8` imports cleanly without admin/ODBC; `pymssql_hostname_pin_supported` explicitly recorded; positive + negative TLS component tests and `MSG-OFF-03` rejection pass; `evidence_scope: "component_evidence_only"`, `sql_connectivity_enabled: false`, `status: "DEFERRED_LIVE_SQL_TO_G1"`; `I\docs\OPEN_ITEMS.md` updated.
- **Done Criterion:** Component evidence + API inspection complete, SQL remains disabled, and deferral + `python-tds` candidate tracked in `OPEN_ITEMS.md`.
- **Commit:** `wo-g0-step-9`

### Step 10 — Re-Stamp Kit, Clean-Copy Staged Runtime Validation & G0 Evidence Packet
- **Files:** `R\PROJECT_HQ\WORK_ORDERS\WO-G0-evidence.md` (linking all JSON reports, `offline_manifest.json`, `manifest_anchor.sha256`, `staging_inventory.md`, bounded dev-PC-only claims, and outstanding `WO-G0b` / live SQL items), plus kit restamp outputs from `restamp_kit.py`.
- **Test First:** N/A (kit restamp + isolated clean-copy execution of staged runtime).
- **Proof Command:**
  ```powershell
  # 1. Re-stamp kit after Steps 3/4/9 kit edits and verify bundle
  python PROJECT_HQ\tools\restamp_kit.py
  if ($LASTEXITCODE -ne 0) { throw "restamp failed" }
  Push-Location AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit
  try {
    python CX_Knowledge_Assistant_Build_Kit\tools\build_v64_bundle.py --check
    if ($LASTEXITCODE -ne 0) { throw "bundle check failed" }
  } finally { Pop-Location }
  Push-Location AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\CX_Knowledge_Assistant_Build_Kit
  try {
    python -B -m unittest discover -s tests
    if ($LASTEXITCODE -ne 0) { throw "kit unittest failed" }
    python tools\check_kit.py
    if ($LASTEXITCODE -ne 0) { throw "check_kit failed" }
    python tools\check_agent_skills.py
    if ($LASTEXITCODE -ne 0) { throw "skills check failed" }
  } finally { Pop-Location }
  # 2. Clean-copy staged runtime proof (zero dev venv/cache dependencies; explicit controlled PYTHONPATH=$clean avoids needing build-backend wheels in lean G0 wheelhouse)
  $clean = Join-Path $env:TEMP "autorag_g0_clean_copy"
  if (Test-Path $clean) { Remove-Item -Recurse -Force $clean }
  New-Item -ItemType Directory -Path $clean | Out-Null
  Copy-Item -Recurse autorag, autorag_staging $clean
  Push-Location $clean
  try {
    if ((Get-FileHash .\autorag_staging\python\python.exe -Algorithm SHA256).Hash -ne (Get-Content .\autorag\manifests\python_runtime_anchor.sha256).Trim()) { throw "clean-copy python.exe hash mismatch" }
    $env:PYTHONNOUSERSITE='1'; $env:PYTHONSAFEPATH='1'; $env:HF_HUB_OFFLINE='1'; $env:PIP_NO_INDEX='1'
    Remove-Item Env:VIRTUAL_ENV -ErrorAction SilentlyContinue
    $env:PYTHONPATH = $clean
    .\autorag_staging\python\python.exe -m autorag.tools.manifest --verify autorag\manifests\offline_manifest.json --anchor autorag\manifests\manifest_anchor.sha256 --root autorag_staging
    if ($LASTEXITCODE -ne 0) { throw "clean-copy manifest failed" }
    .\autorag_staging\python\python.exe -m unittest discover -s autorag\tests -v
    if ($LASTEXITCODE -ne 0) { throw "clean-copy tests failed" }
  } finally { Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue; Pop-Location; Remove-Item -Recurse -Force $clean -ErrorAction SilentlyContinue }
  ```
- **Expected Output:** `restamp_kit.py` + `build_v64_bundle.py --check` pass; `124`+ kit tests, `check_kit.py`, `check_agent_skills.py`, and Check 12 (`ZERO_IT_POC_OK`) pass; clean-copy staged runtime verifies manifest against external trust anchor and passes all `autorag\tests` with zero dev-environment dependencies.
- **Done Criterion:** Complete G0 evidence packet (`WO-G0-evidence.md`) preserves dev-PC-only bounded claims, lists `WO-G0b` (target PCs) and live SQL `OFF-FWD-016` as outstanding, and is ready for Validator (`fresh agy Hydrogen`) → 2 Auditors → Challenger → Client Proxy → Area Manager → Opus PM Gate Decision.
- **Commit:** `wo-g0-step-10`

---

## 6. Overall G0 Exit Criteria (Owner Go / No-Go Bar)

1. **Zero-Admin / Zero-IT & Dev-PC-Only Scope (`OWN-19`, PM Ruling #4):** All steps and proofs executed on this dev PC as a standard Windows user (`is_admin: false`); `ZERO_IT_POC_OK` passes. Low-spec and high-spec target PCs are explicitly listed as outstanding in follow-up work order `WO-G0b`.
2. **Lean Offline Inventory, Trust Anchor & Licence Allow-List (`D-REUSE-02`, `OWN-12`, `OFF-TAMP-014`, PM Rulings #1, #3, #5, #7):** `R\autorag\` created, `R\autorag_staging\` git-ignored; `python-build-standalone`, lean binary-only (`--only-binary=:all:`) G0 wheelhouse (no `torch`/`truststore`/`smbprotocol`), `llama-server` CPU binary, and accepted `Qwen/Qwen2.5-0.5B-Instruct-GGUF` `q4_k_m` (Apache-2.0, exact HF commit + SHA-256) staged once with complete transitive closure verified before install/exec against external `manifest_anchor.sha256` (`0` mismatches, all artefacts within the licence allow-list, notices retained in `LICENCES/`), plus full `REUSE_MAP` (incl. `lancedb 0.42.1`) inventoried in `staging_inventory.md`.
3. **Runtime Proofs (Bounded & Honest):**
   - `OWN-12` / `OFF-LLM-003` (Step 6): `llama-server` on `127.0.0.1` (`--no-webui`, no CORS, no tools) verifies GGUF SHA-256 on load, serves JSON-schema output offline with measured latency/tok/s, `0` non-loopback sockets, and clean shutdown.
   - Bounded Egress Detection (Step 7): 30-min disconnected observation (`0` non-loopback TCP/UDP sockets across engine + descendant PIDs) AND local-trap guard/watchdog/fail-closed checks (`OFF-NATIVE-015`, `OFF-CHILD-011`, `OFF-HALT-017`) pass as standard user, retaining documented `<250 ms` native short-burst residual risk.
   - `PUB-FEAS-023` (Step 8): `WinVaultKeyring` verified, forced vault-unavailable refusal passes (`OFF-VAULT-008`, `0` plaintext fallback), 4-state table (worker `signed_in` + owner-assisted `locked_screen`, `sleep_wake`, `signed_out`) records `task_executed` and `vault_accessible` separately, and cleanup passes.
   - `OFF-FWD-016` (Step 9, PM Ruling #2): `pymssql 2.4.8` / FreeTDS capability inspected + positive/negative local TLS forwarder component tests + `TrustServerCertificate=yes` rejection (`MSG-OFF-03`) pass as **"component evidence only"**; SQL remains **DISABLED**; live SQL proof (`DEFERRED_LIVE_SQL_TO_G1`) and `python-tds` (MIT) fallback candidate tracked in `OPEN_ITEMS.md`.
4. **Fix List & Clean-Copy Validation Closed:** `C1` (`sql_table` rejected/locked, `poc_test.yaml` isolated, locked count `12`), start-stamp minors (Check 12 hardened, `OWN-19` summaries), `OI-02` (`tools/check_kit.py` incl. profiles), `restamp_kit.py` + `build_v64_bundle.py --check`, and clean-copy staged runtime proof all pass.

---

## 7. Risks & Mitigations

| Risk | Likelihood | Impact | Mitigation / Fallback |
|---|---|---|---|
| `pymssql 2.4.8` FreeTDS lacks equivalent `HostNameInCertificate` setting for `OFF-FWD-016` | Medium | High (blocks SQL TLS via forwarder) | Inspected explicitly in Step 9 (`pymssql_hostname_pin_supported`); SQL stays **DISABLED** until proven; fallback evaluates pure-Python `python-tds` (MIT) at G1 (or reopens `OD-04` for `pyodbc` + IT ODBC 18). |
| `lancedb 0.42.1` or G6 ML packages lack Windows `cp312` binary wheel or pull `torch` | Medium | Medium | G6 packages inventoried only (not installed) in G0 (`D-REUSE-03`, PM Ruling #3); exact wheel/size/licence gap recorded in `staging_inventory.md` without blocking G0 FTS5 path. |
| User-mode `psutil` watchdog (`<=250 ms`) allows sub-250 ms native short-burst leakage (`N-2`) | Medium | Medium | Explicitly retained as bounded detect-and-kill residual risk in Step 7 & `WO-G0-evidence.md`; kernel/firewall blocking stays `post-POC` (`OD-07`, `OWN-19`). |
| Dev PC lacks AVX2 or has <8 GB RAM | Low | Medium | Step 2 detects AVX2; Step 5 selects `win-noavx-x64` `llama-server` build if needed; slow latency acceptable per `OWN-12`. |
| `schtasks` blocked by corporate Group Policy even for per-user `/RL LIMITED` | Low | Low | `PUB-FEAS-023` records `task_executed: false` separately from `vault_accessible` and falls back to in-app `APScheduler` + `catch_up_on_wake` (`MSG-PUB-05`). |

---

## 8. Committee Changes Applied (`run-G0-panelA.md` & `run-G0-panelB.md`)

| Change ID | Source | Summary of Revision Applied | Plan Section / Lines |
|---|---|---|---|
| **A1** | Panel A #1 (blocker) | Split Step 8 into stateful multi-run CLI (`--state`, `--cleanup`), worker auto-runs `signed_in`, ≤5-line owner runbook for 3 OS states, added `test_pub_feas_023.py` to `Files:` | PM Ruling #6 (`L14`); Step 8 (`L202-215`) |
| **A2** | Panel A #2 (blocker) | Enforced `--only-binary=:all:`, lean G0 wheelhouse (no `torch`), separate full `REUSE_MAP`/G6 inventory in `staging_inventory.md`, pinned `Qwen/Qwen2.5-0.5B-Instruct-GGUF` + exact versions for all unpinned deps | PM Rulings #3, #5 (`L11, L13`); §4 (`L97-118`); Step 5 (`L165-181`) |
| **A3** | Panel A #3 (major) | Added `pymssql`/FreeTDS API capability inspection (`pymssql_hostname_pin_supported`), `TrustServerCertificate=yes` → `MSG-OFF-03` negative test, and `python-tds` (MIT) fallback candidate in `OPEN_ITEMS.md` | PM Ruling #2 (`L10`); Step 9 (`L217-228`); §7 (`L292`) |
| **A4** | Panel A #4 (major) | Replaced `93.184.216.34:443` with deterministic local non-allowlisted trap port, added engine-own-PID (`OFF-NATIVE-015`), `last_egress_block.json` + `audit.sqlite` (`OFF-HALT-017`), and `poll_interval_ms <= 250` pass marks | Step 7 (`L191-200`) |
| **A5** | Panel A #5 (major) | Isolated `poc_test.yaml`, updated locked setting count (`11 -> 12`), added `config/profiles/*.yaml` checks to `check_kit.py`, added `restamp_kit.py` + `build_v64_bundle.py --check` to Step 10 | Step 3 (`L142-155`); Step 4 (`L157-163`); Step 10 (`L230-271`) |
| **A6** | Panel A #6 (major) | Replaced all POSIX subshells with valid Windows PowerShell 5.1 (`Push-Location` / `try` / `finally` / `Pop-Location` + `$LASTEXITCODE`) | PM Ruling #8 (`L16`); Steps 2–10 (`L134-271`) |
| **A7** | Panel A #7 (minor) | Added `OFF-TAMP-014` + non-commercial weight-licence rejection to Step 4; pinned `llama-server` CLI flags (`--host 127.0.0.1 --no-webui`, no CORS/tools, `json_schema`) + CORS/socket/shutdown assertions in Step 6 | Step 4 (`L157-163`); Step 6 (`L183-189`) |
| **A8** | Panel A #8 (minor) | Pinned Validator to `fresh agy Hydrogen` (`GPT Luna` only if agy unavailable), reconciled max budget (`17` total runs; GPT 3–4 expected / max 5), aligned `technical_reuse` skills | PM Ruling #8 (`L16`); §2 TEAM CARD (`L42-65`) |
| **B1** | Panel B #1 (major) | Reframed Step 7 as bounded detect-and-kill evidence retaining `<250 ms` native short-burst risk; separated 30-min disconnected TCP/UDP soak (engine + descendant PIDs) from guard/watchdog + fail-closed failure tests | Step 7 (`L191-200`); §6 (`L281`); §7 (`L294`) |
| **B2** | Panel B #2 (major) | Added external manifest trust anchor (`manifest_anchor.sha256` + `OFF-TAMP-014` simultaneous tamper test), pre-install & every-load SHA-256 verification, full transitive closure, retained `LICENCES/`, licence allow-list (LGPL-2.1/MPL-2.0 allowed, GPL/AGPL/CC-BY-SA/NC rejected), no runtime repair downloads | PM Ruling #7 (`L15`); §3 (`L69-93`); §4 (`L97-113`); Steps 4–6 (`L157-189`) |
| **B3** | Panel B #3 (major) | Kept SQL connectivity **DISABLED** until live `pymssql`/FreeTDS TLS proof; labelled Step 9 `"component_evidence_only"`; required valid-cert positive + mismatch negative controls with zero OS cert-store/IT changes | PM Ruling #2 (`L10`); Step 9 (`L217-228`); §6 (`L283`) |
| **B4** | Panel B #4 (major) | Verified `WinVaultKeyring` backend, added forced vault-unavailable refusal (`OFF-VAULT-008`, `0` plaintext fallback), synthetic credentials + full cleanup, separated `task_executed` vs `vault_accessible` per state | Step 8 (`L202-215`); §6 (`L282`) |
| **B5** | Panel B #5 (major) | Made Step 10 execute staged runtime from isolated clean copy (`%TEMP%\autorag_g0_clean_copy`, `PYTHONNOUSERSITE=1`, stripped dev env); preserved dev-PC-only claims & listed `WO-G0b`/live SQL as outstanding | Step 10 (`L230-271`); §6 (`L277, L284`) |
| **B-min** | Panel B minor | Added explicit startup/save rejection of `auth.method=sql_table` while keeping legacy `sql_table` settings fixture-only | Step 3 (`L142-155`) |
| **R1** | Re-check A & B (major) | Fixed Step 10 clean-copy `ModuleNotFoundError` by explicitly setting `$env:PYTHONPATH = $clean` (option (b), keeping lean G0 wheelhouse without extra build-backend wheels, `PYTHONSAFEPATH=1`, `PYTHONNOUSERSITE=1`, and PowerShell 5.1 cleanup in `finally`) | Step 10 (`L252-267`) |
| **R2** | Re-check B (major) | Verified `python-build-standalone` archive and extracted `python.exe` SHA-256 via Windows built-in PowerShell 5.1 `Get-FileHash` against pinned SHA-256 and `python_runtime_anchor.sha256` **before** first staged Python invocation (also verified in Step 10 clean copy) | §3 (`L80`); Step 5 (`L165-181`); Step 10 (`L259`) |
