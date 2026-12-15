Running Step 6 (`prove_llm_loopback`) and Step 9 (`prove_off_fwd_016`) in `%TEMP%\g0val2` and waiting for completion.
Step 7 guard check passed; waiting for the 3-minute `offline_soak` spot check (`task-30`) to complete.
**VERDICT: fail**

Fresh validation of `HEAD` `5022653` in `%TEMP%\g0val2` (junctioned read-only to `autorag_staging`) completed within the 20-minute limit. The 3-minute guard spot check (`prove_zero_egress --mode offline_soak --duration-min 3`) **failed** its `health_probes_meet_expected` pass mark (`5 < 6`, exit code `1`), and [G0-EVIDENCE.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/G0-EVIDENCE.md) Section 2 contains stale Fix Round 1 hashes/counts.

### Step → Claimed vs Observed

| Step | Claimed ([G0-EVIDENCE.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/G0-EVIDENCE.md)) | Observed (Fresh Run in `%TEMP%\g0val2`) |
|---|---|---|
| **Step 6** (`prove_llm_loopback`) | `PASS`; `30` assets, `1` DPAPI anchor, `cors_header_absent: true`, `non_loopback_sockets: 0`, `json_schema_sample: {"confidence": ">=90%", "intent": "Total calls yesterday"}`, `clean_shutdown: true` | **PASS** (`STEP6_EXIT=0`): `30` assets, `1` DPAPI anchor, `sha256_verified: true`, `cors_header_absent: true`, `non_loopback_sockets: 0`, `cold_start_ms: 1865.89`, `warm_latency_ms: 2403.24`, `completion_tokens: 29`, `tokens_per_sec: 12.07`, `json_schema_sample: {"confidence": ">=90%", "intent": "Total calls yesterday"}`, `clean_shutdown: true` |
| **Step 7** (`--mode guard` + 3-min `offline_soak`) | Guard `PASS`; Soak `PASS` (`max_poll_gap_ms <= 500`, `health_probes_ok >= expected`, `unreadable_socket_errors == 0`, `non_allowlisted_sockets == 0`) | **Guard PASS** (`STEP7_GUARD_EXIT=0`, all 6 guard checks `true`); **3-min Soak FAIL** (`STEP7_SOAK3_EXIT=1`): `elapsed_sec=180.16`, `polls=820`, `max_poll_gap_ms=298.17` (`<=500` PASS), `unreadable_socket_errors=0` (PASS), `non_allowlisted_sockets=0` (PASS), **`health_probes_ok=5` vs `expected_health_probes=6`** (`health_probes_meet_expected: False`, `all_passed: False`) |
| **Step 8** (`PUB-FEAS-023` `signed_in` + `--collect`) | `signed_in` `PASS`, `WinVaultKeyring`, `forced_vault_unavailable_refusal: true`, `overall_status: PARTIAL_PENDING_OWNER`, loud `--cleanup` `PUB_FEAS_023_CLEANUP_OK` | **PASS** (`STEP8_SIGNEDIN_EXIT=0`, `STEP8_COLLECT_EXIT=0`, `STEP8_CLEANUP_EXIT=0`): `signed_in` `PASS` (`task_executed: true`, `vault_accessible: true`, `within_scheduled_window: true`), `WinVaultKeyring`, `forced_vault_unavailable_refusal: true`, `overall_status: PARTIAL_PENDING_OWNER`, `PUB_FEAS_023_CLEANUP_OK` |
| **Step 9** (`OFF-FWD-016` component test) | `DEFERRED_LIVE_SQL_TO_G1` with `component_checks_pass: true` (`valid_cert`, `mismatched_hostname`, `TrustServerCertificate=yes` rejected) | **PASS** (`STEP9_EXIT=0`): `status: DEFERRED_LIVE_SQL_TO_G1`, `sql_connectivity_enabled: false`, `component_checks_pass: true`, `pymssql_version: 2.4.8` (`pymssql_hostname_pin_supported: false`), all 3 forwarder component controls `true` |
| **Step 10a** (All unit tests) | `autorag/tests`: `Ran 26 tests` `OK`; Kit tests: `Ran 124 tests` `OK` | **PASS**: `autorag/tests` `Ran 30 tests in 2.684s` `OK` (`AUTORAG_TESTS_EXIT=0`); Kit `tests` `Ran 124 tests in 0.737s` `OK` (`KIT_TESTS_EXIT=0`, run from `CX_Knowledge_Assistant_Build_Kit` root) |
| **Step 10b** (`build_v64_bundle.py --check`) | `V64_CHECK_OK members=249 local_links=99 sha256=6865d510...7704`; `KIT_CHECK_OK ... doc_refs=195 docs=3` | **PASS** (`BUNDLE_CHECK_EXIT=0`): `V64_CHECK_OK members=249 local_links=99 sha256=fbded3c8381b2b74a2f5e556f9d180723d493572456239862b3e32bcd207b9c5`; `KIT_CHECK_OK schema_keys=198 locked_keys=12 profiles=2 map_rows=100 doc_refs=267 docs=3` (`CHECK_KIT_EXIT=0`) |
| **Step 10c** (Clean-copy runtime check) | `python_runtime_anchor`: `03804850...0F24`; `manifest_sha256`: `AF6032E0...5DC5` (`30` assets, `1` DPAPI anchor) | **PASS** (`MANIFEST_VERIFY_EXIT=0`): `PY_ANCHOR_MATCH=True` (`038048509F740557C452715B3868D887B33299E162F917C6EB0837C4777D0F24`); `verify_manifest --verify-dpapi`: `{"status": "PASS", "manifest_sha256": "AFBD2A1B4D0CDD8D633D9FC5CA3E7A46B3E3BCBD474367F8E941ED2BF48AF267", "verified_assets": 30, "dpapi_anchors_verified": 1}` |

### Mismatches with Evidence

1. **Blocking Failure — Step 7 (3-minute `offline_soak` spot check):**
   - `prove_zero_egress --mode offline_soak --duration-min 3` exited `1` with `RuntimeError: Soak failed`:
     - `health_probes_ok: 5` vs `expected_health_probes: 6` (`health_probes_meet_expected: False`, `all_passed: False`).
     - In [prove_zero_egress.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/proofs/prove_zero_egress.py#L555-L640), `next_health_s` starts at `initial_health_delay_sec` (`3.0s`) without waiting for `llama-server` `/health` readiness; the `t=3s` probe did not return `200` (`SOAK_PROGRESS elapsed_s=1.3/180.0 ... health_ok=0`, `elapsed_s=61.4/180.0 ... health_ok=1`), leaving 5 probes (`t≈33, 63, 93, 123, 153`) against `expected_health = int((180.0 - 3.0) // 30.0) + 1 = 6`.
2. **Stale Quoted Outputs in [G0-EVIDENCE.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/G0-EVIDENCE.md) Section 2:**
   - **Manifest SHA-256:** Claimed `AF6032E0699BB7D8737E8DD6F0C3259E3111B3BFE867ABF1870B693FE6445DC5` (lines 33–34, 70); observed `AFBD2A1B4D0CDD8D633D9FC5CA3E7A46B3E3BCBD474367F8E941ED2BF48AF267` (passes against `manifest_anchor.sha256`).
   - **Bundle Zip SHA-256:** Claimed `6865d510a665968fbc6ec5c047262a9ebd78d85a3855bff1210e4802357c7704` (line 63); observed `fbded3c8381b2b74a2f5e556f9d180723d493572456239862b3e32bcd207b9c5` (`--check` exits `0`).
   - **`check_kit.py` & `autorag/tests` counts:** Claimed `doc_refs=195` (line 66) and `Ran 26 tests` (line 71); observed `doc_refs=267` and `Ran 30 tests`.

### Cleanup & Repo State

- `%TEMP%\g0val2` deleted (`Test-Path` → `False`); `autorag_staging\python\python.exe` intact (`True`).
- `git -C C:\Users\lenovo\Desktop\Auto_RAG status --short` unchanged (`?? PROJECT_HQ/WORK_ORDERS/G0-fix2-rebuttal.md`, present before validation).