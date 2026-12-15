Running Step 10 validation (kit restamp, bundle check, kit tests, and clean-copy staged runtime proof) in `%TEMP%\g0val`; waiting for completion.
Running the 3-minute egress spot check (`prove_zero_egress --mode offline_soak --duration-min 3`) in `%TEMP%\g0val`; waiting for it to complete (~3 minutes) before cleaning up `%TEMP%\g0val` and reporting the verdict.
### VERDICT: **fail**

Fresh-clone validation in `%TEMP%\g0val` (using existing `autorag_staging` read-only via junction, then deleted) reproduces unit tests and runtime proofs, **but fails trust-anchor manifest verification (`OFF-TAMP-014`) in Steps 5, 6, and 10** because `git clone` with `core.autocrlf=true` checks out [offline_manifest.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/manifests/offline_manifest.json) with CRLF line endings instead of LF. Additionally, `WO-G0-plan.md` Step 10 references a non-existent path for `build_v64_bundle.py`, and `git status` in [C:\Users\lenovo\Desktop\Auto_RAG](file:///C:/Users/lenovo/Desktop/Auto_RAG) has untracked [G0-worker-report.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/G0-worker-report.md).

---

### Staged Binary `Get-FileHash` vs `offline_manifest.json`

| Artifact | Staged Path | `Get-FileHash` (SHA-256) | Manifest SHA-256 | Match |
|---|---|---|---|---|
| `python-build-standalone` | `autorag_staging\python\python.exe` | `038048509F740557C452715B3868D887B33299E162F917C6EB0837C4777D0F24` | `038048509F740557C452715B3868D887B33299E162F917C6EB0837C4777D0F24` | **MATCH** (also matches [python_runtime_anchor.sha256](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/manifests/python_runtime_anchor.sha256)) |
| `llama-server` | `autorag_staging\llama_cpp\llama-server.exe` | `51C54D87C7DAA1A74FB5A4704FF1CE0B8F11F964F49E41B8DF97E7C8E337E68C` | `51C54D87C7DAA1A74FB5A4704FF1CE0B8F11F964F49E41B8DF97E7C8E337E68C` | **MATCH** |
| `qwen2.5-0.5b-instruct-q4_k_m` | `autorag_staging\models\qwen2.5-0.5b-instruct-q4_k_m.gguf` | `74A4DA8C9FDBCD15BD1F6D01D621410D31C6FC00986F5EB687824E7B93D7A9DB` | `74A4DA8C9FDBCD15BD1F6D01D621410D31C6FC00986F5EB687824E7B93D7A9DB` | **MATCH** |

---

### Step-by-Step Comparison (`G0-EVIDENCE.md` & `G0-worker-report.md` vs Fresh Clone)

| Step | Claimed (`G0-EVIDENCE.md` / `G0-worker-report.md`) | Observed (Fresh Clone `%TEMP%\g0val`) | Status |
|---|---|---|---|
| **1** | `git check-ignore` matches `.gitignore:8:autorag_staging/` for both paths | Exact match: `.gitignore:8:autorag_staging/` for both paths (`exit 0`) | **PASS** |
| **2** | `Ran 2 tests ... OK`; `pc_inventory.json` (`is_admin: false`, `avx2_supported: true`, `ram_total_gb: 15.84`, `cpu_cores: 8`, `disk_free_gb: 55.5`) | `Ran 2 tests in 0.153s OK`; `is_admin: false`, `avx2_supported: true`, `ram_total_gb: 15.84`, `cpu_cores: 8`, `disk_free_gb: 54.41` (`exit 0`) | **PASS** |
| **3** | `Ran 124 tests ... OK`; `SKILL_AND_AGENT_FRONTMATTER_OK skills=23 profiles=13`; `ZERO_IT_POC_OK files=16 violations=0 self_test=PASS` | `Ran 124 tests in 2.037s OK`; `SKILL_AND_AGENT_FRONTMATTER_OK skills=23 profiles=13 subset=project-fields-only`; `ZERO_IT_POC_OK files=20 violations=0 self_test=PASS` (`exit 0`) | **PASS** |
| **4** | `KIT_CHECK_OK schema_keys=198 locked_keys=12 profiles=2 docs=3`; `Ran 4 tests ... OK` | `KIT_CHECK_OK schema_keys=198 locked_keys=12 profiles=2 docs=3`; `Ran 4 tests in 0.737s OK` (`exit 0`) | **PASS** |
| **5** | `PYTHON_EXE_ANCHOR_OK`, `verified_assets: 28`, `manifest_sha256: 3AF7A412...` (downloads skipped in validation) | `PYTHON_EXE_ANCHOR_OK=03804850...`, **FAIL** on manifest anchor: `Get-FileHash` threw `manifest anchor mismatch` (`7E26A775... != 3AF7A412...`); `manifest --verify` exited `1` (`OFF-TAMP-014`) | **FAIL** |
| **6** | `Ran 4 tests ... OK`; `prove_llm_loopback` `PASS` (`sha256_verified: true`, `cors_header_absent: true`, `non_loopback_sockets: 0`, `clean_shutdown: true`) | `Ran 4 tests in 0.015s OK`; `prove_llm_loopback` **FAIL** (`exit 1`, `OFF-TAMP-014`) on cloned manifest. With original LF manifest: `PASS` (`cold_start_ms: 1354.87`, `warm_latency_ms: 1492.1`, `tokens_per_sec: 10.72`, `non_loopback_sockets: 0`, `cors_header_absent: true`, `clean_shutdown: true`) | **FAIL** |
| **7** | `Ran 4 tests ... OK`; guard `PASS` (5/5 checks, `poll_interval_ms: 50`); 30-min soak `PASS` | `Ran 4 tests in 0.252s OK`; guard `PASS` (5/5 checks, `poll_interval_ms: 50`); **3-min spot check** `SOAK_DONE status=PASS elapsed_s=180.15 polls=832 non_allowlisted=0` (`exit 0`) | **PASS** (3-min spot check) |
| **8** | `Ran 4 tests ... OK`; `WinVaultKeyring`, `forced_vault_unavailable_refusal: true`, `signed_in: PASS`; 3 states `PENDING_OWNER` | `Ran 4 tests in 0.015s OK`; `signed_in: PASS` (`task_executed: true`, `vault_accessible: true`), `overall_status: PARTIAL_PENDING_OWNER`; `--cleanup` `PUB_FEAS_023_CLEANUP_OK` (`exit 0`) | **PASS** (automated slice) |
| **9** | `Ran 4 tests ... OK`; `component_checks_pass: true`, `sql_connectivity_enabled: false`, `pymssql_hostname_pin_supported: false`, `status: DEFERRED_LIVE_SQL_TO_G1` | `Ran 4 tests in 0.235s OK`; `component_checks_pass: true`, `sql_connectivity_enabled: false`, `pymssql_hostname_pin_supported: false`, `od_04_flagged: true`, `status: DEFERRED_LIVE_SQL_TO_G1` (`exit 0`) | **PASS** |
| **10** | `RESTAMP_OK` (`zip_sha256=126ecf26...`); `V64_CHECK_OK`; 124 kit tests, `check_kit`, `check_agent_skills` OK; clean-copy `manifest --verify` `PASS`; `Ran 22 tests ... OK` | `RESTAMP_OK members=249 zip_sha256=dc4638f1... MANIFEST_sha256=85aaaeda...`; **plan path** `CX_Knowledge_Assistant_Build_Kit\tools\build_v64_bundle.py` **FAIL** (`Errno 2`, actual path `AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\build_v64_bundle.py` passes `V64_CHECK_OK members=249 local_links=99 sha256=dc4638f1...`); 124 kit tests, `check_kit`, `check_agent_skills` OK; clean-copy `manifest --verify` **FAIL** (`exit 1`, `OFF-TAMP-014`); `Ran 22 tests in 1.110s OK` | **FAIL** |

---

### Mismatches & Evidence

1. **Fresh-clone manifest verification failure (`OFF-TAMP-014`, blocking — Steps 5, 6, 10):**
   - `git config core.autocrlf` is `true`. In the original working tree, `autorag\manifests\offline_manifest.json` is `11,452` bytes (LF, `contains CR: False`, SHA-256 `3AF7A41290F4696B8D2CDF5F02653C7CACE84C9FC33BE1EC26EDFD97B57D6C40`).
   - In the fresh `git clone` (`%TEMP%\g0val`), `offline_manifest.json` is `11,766` bytes (CRLF, `contains CR: True`, SHA-256 `7E26A775EE2CBE2BBDF60CB18898F38E6558DCE36B4A3A96CD1B08AC04755D22`).
   - Because `manifest_anchor.sha256` pins `3AF7A412...` and no `.gitattributes` preserves LF/`-text`, any fresh clone on Windows fails `autorag.tools.manifest --verify` (`MANIFEST_VERIFY_FAILED: OFF-TAMP-014`) and `prove_llm_loopback`.
2. **Wrong script path in `WO-G0-plan.md` Step 10 (`build_v64_bundle.py`):**
   - Plan Step 10 runs `python CX_Knowledge_Assistant_Build_Kit\tools\build_v64_bundle.py --check`, which fails with `[Errno 2] No such file or directory`. The actual file is at `AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\build_v64_bundle.py`.
3. **`restamp_kit.py` zip SHA-256 differs in fresh clone (`dc4638f1...` vs `126ecf26...`):**
   - `MANIFEST_sha256=85aaaedacbef6448a2ff4e8767e2d1f55f8783bc2c71b7694f3146cc1caed1b7` matched, while `zip_sha256` differed (`dc4638f1b4240609fa6d8609e7f95a74f39b14bcea1e1b1ce578fd9303452281` vs `126ecf26b23ae66441fe126462df7514761bb3f274b078a0a9d8cf539b9878c3` in `G0-EVIDENCE.md`).
4. **Working tree `git status` not clean:**
   - `git status` on [C:\Users\lenovo\Desktop\Auto_RAG](file:///C:/Users/lenovo/Desktop/Auto_RAG) reports untracked `PROJECT_HQ/WORK_ORDERS/G0-worker-report.md` (present before validation; `%TEMP%\g0val` was deleted cleanly at the end: `g0val_exists=False`, `staging_exists=True`).