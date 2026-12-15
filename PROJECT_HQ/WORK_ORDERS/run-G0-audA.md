**Skills Activated:** `[audit-checklist, local-llm-ops, desktop-cross-platform, config-first, non-tech-ux]`

# TIER-F RESULT AUDIT — `WO-G0` (Auditor A)

- **Diff Audited:** `git diff c2a0c53 4c7f522` (11 commits, 51 files)
- **Plan Hash Check:** [WO-G0-plan.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G0-plan.md) SHA-256 `29DCB14EDC77318ABE7200E5392C128F27FABE44911AB5E0D259DF94FF2BD1A5` matches [WO-G0-STAMP.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G0-STAMP.md#L4).
- **Manifest Anchor Check:** [offline_manifest.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/manifests/offline_manifest.json) SHA-256 `3AF7A41290F4696B8D2CDF5F02653C7CACE84C9FC33BE1EC26EDFD97B57D6C40` matches [manifest_anchor.sha256](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/manifests/manifest_anchor.sha256#L1).

## VERDICT: `fail`

Automated Steps 1–6, 9, and 10 have real quoted evidence, `OWN-19` (zero admin/IT) is respected (`is_admin: false`, `/RL LIMITED`, ephemeral TLS CA, no `pktmon`), no secrets are committed, and `autorag_staging/` is git-ignored with no large binaries added (only the tracked kit zip was restamped). However, **G0 cannot pass** due to 1 blocker (broken `signed_out` workflow + incomplete owner states) and 4 major findings (incomplete DLL SHA-256 pinning, unproven UDP & offline-NIC soak checks, hardcoded operational values under `OWN-10`, and non-technical runbook gaps).

---

## FINDINGS

### Blocker

1. **[blocker] `PUB-FEAS-023` `signed_out` workflow is broken by design, and 3 of 4 OS states remain `PENDING_OWNER`**
   - **Evidence:** [prove_pub_feas_023.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/proofs/prove_pub_feas_023.py#L216-L239), [proof_pub_feas_023.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g0_evidence/proof_pub_feas_023.json#L13-L33), [G0-OWNER-RUNBOOK.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/G0-OWNER-RUNBOOK.md#L15-L18).
   - **Detail:** `locked_screen`, `sleep_wake`, and `signed_out` are `PENDING_OWNER` (G0 exit criterion [WO-G0-plan.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G0-plan.md#L282) requires all 4 states + cleanup). Worse, in `execute_state()` (`prove_pub_feas_023.py:217-222`), the script sleeps in a 180-second `while` loop waiting for `marker_path` before calling `merge_state_result()`. When the owner signs out of Windows for `signed_out`, Windows terminates the PowerShell/Python process, so `merge_state_result()` never runs and there is no post-sign-in `--collect` command to ingest the marker file into `proof_pub_feas_023.json`. Also, `run_at` (`prove_pub_feas_023.py:193`) truncates to `HH:MM`, giving as little as 61 seconds instead of 2 minutes.

### Major

2. **[major] Incomplete SHA-256 pinning in `offline_manifest.json` (`OFF-TAMP-014` / `OFF-CHK-006` / `local-llm-ops`)**
   - **Evidence:** [offline_manifest.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/manifests/offline_manifest.json#L6-L26), [manifest.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/tools/manifest.py#L76-L130), [prove_zero_egress.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/proofs/prove_zero_egress.py#L274-L314).
   - **Detail:** `offline_manifest.json` pins only the 10 KB launcher stub `llama_cpp/llama-server.exe` (`10,240` bytes) and `python/python.exe` (`91,648` bytes). None of the 50+ actual implementation DLLs in `autorag_staging/llama_cpp/` (e.g., `llama-server-impl.dll` 10.3 MB, `llama.dll` 4.4 MB, `llama-common.dll` 8.8 MB, `ggml*.dll`, `libomp.dll`) or `python312.dll` are pinned. Replacing `llama-server-impl.dll` would completely bypass `verify_manifest`. In addition:
     - `G0-EVIDENCE.md:79` claims `DPAPI_KEYRING_ANCHOR_OK`, but neither `manifest.py` nor `prove_llm_loopback.py` ever reads or verifies a DPAPI `keyring` anchor.
     - `prove_zero_egress.py` (`run_offline_soak_mode`) launches `llama-server` without verifying the manifest or GGUF SHA-256 on load (violates `local-llm-ops` #3).

3. **[major] Step 7 (`prove_zero_egress.py`) does not actually prove UDP detection or disconnected/active offline soak (`P1`)**
   - **Evidence:** [prove_zero_egress.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/proofs/prove_zero_egress.py#L112-L132), [prove_zero_egress.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/proofs/prove_zero_egress.py#L200-L225), [test_zero_egress.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/tests/test_zero_egress.py#L58-L92), [proof_offline_30min.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g0_evidence/proof_offline_30min.json#L1-L15).
   - **Detail:**
     - **UDP unproven:** In Sub-proof 7b and `test_descendant_child_tcp_and_udp_detected_and_killed`, the child opens TCP first and UDP second, but `scan_pid_tree_once()` returns on the **first** matching socket and immediately kills the child. UDP detection is never independently asserted, and `proof_zero_egress.json` does not even log which protocol was detected.
     - **Offline soak evidence gap:** Sub-proof 7a ([WO-G0-plan.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G0-plan.md#L194)) requires running *"With network disconnected"*, but neither `prove_zero_egress.py` nor `proof_offline_30min.json` checks or records network-adapter disconnection, and `llama-server` sits completely idle for 30 minutes with zero health/inference requests.

4. **[major] Hardcoded operational values & inline prompts in `autorag/proofs/` (`OWN-10` / `config-first` / `local-llm-ops`)**
   - **Evidence:** [prove_llm_loopback.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/proofs/prove_llm_loopback.py#L75), [prove_llm_loopback.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/proofs/prove_llm_loopback.py#L105-L108), [prove_llm_loopback.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/proofs/prove_llm_loopback.py#L146-L150), [prove_zero_egress.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/proofs/prove_zero_egress.py#L274-L276), [prove_zero_egress.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/proofs/prove_zero_egress.py#L303-L315).
   - **Detail:** `prove_llm_loopback.py` hardcodes `Path("autorag_staging")`, `--ctx-size 1024`, `--threads 4`, `temperature: 0.0`, `max_tokens: 64`, `timeout=30.0`, and inline system/user prompts. `prove_zero_egress.py` hardcodes `Path("autorag_staging")`, `llama-server.exe`, `qwen2.5-0.5b-instruct-q4_k_m.gguf`, `--ctx-size 512`, `--threads 2`, and `poll_interval_ms = 200` instead of reading paths/parameters from `offline_manifest.json` or config/CLI arguments.

5. **[major] Owner runbook is not clear for a non-technical user (`non-tech-ux`)**
   - **Evidence:** [G0-OWNER-RUNBOOK.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/G0-OWNER-RUNBOOK.md#L1-L22).
   - **Detail:** Does not explain how to open PowerShell or switch to `C:\Users\lenovo\Desktop\Auto_RAG`; uses unexplained technical terms (`PUB-FEAS-023`, `JSON`, `task_executed`, `vault_accessible`, `catch_up_on_wake (PUB-WAKE-004)`, `synthetic test credential`, CLI flags) without plain-English one-line explanations (`non-tech-ux` #3); omits plain-English error/recovery next steps (`non-tech-ux` #5); and Step 3 (`signed_out`) instructs a command that gets killed on sign-out.

### Minor

6. **[minor] Licence allow-list policy & validator edge cases (`PM Ruling #7`)**
   - **Evidence:** [manifest.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/tools/manifest.py#L12-L24), [manifest.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/tools/manifest.py#L67-L69), [offline_manifest.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/manifests/offline_manifest.json#L50-L59), [LICENCES/](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/manifests/LICENCES/WHEEL_LICENCES.md).
   - **Detail:** `manifest.py` places `MPL-2.0` (plus unlisted `Unlicense`, `Zlib`) unconditionally in `PERMISSIVE_LICENCES` rather than restricting `MPL-2.0` to `python-build-standalone` per PM Ruling #7, so `certifi==2026.11.20` (`MPL-2.0`) passed without a retained MPL-2.0 notice file in `LICENCES/` (and `libomp.dll`'s `LICENSE-LLVM-OpenMP` is also omitted from `LICENCES/`). Also, `validate_licence()` returns `True` for punctuation-only strings like `"/"` because `all([])` is `True`.

7. **[minor] Minor doc, filename, and version discrepancies**
   - Evidence packet is named [G0-EVIDENCE.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/G0-EVIDENCE.md) instead of `WO-G0-evidence.md` ([WO-G0-plan.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G0-plan.md#L231)).
   - [staging_inventory.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g0_evidence/staging_inventory.md#L13) lists `python.exe` as `105,472` bytes vs actual `91,648` bytes in [offline_manifest.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/manifests/offline_manifest.json#L11) and on disk.
   - Staged `httpx==0.29.0`, `pytest==9.2.0`, `cryptography==51.0.1` exceed §4.2 planned ranges (`0.28.x`, `8.x`, `44.x`); all are permissive binary wheels pinned in `offline_manifest.json`.
   - [prove_llm_loopback.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/proofs/prove_llm_loopback.py#L100-L102) passes `--cors-origins localhost --no-cors-credentials` rather than "no CORS flag" ([WO-G0-plan.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G0-plan.md#L187)), though untrusted `Origin` was verified rejected (`403`, no `Access-Control-Allow-Origin`).

---

## PASS-MARK SUMMARY (Checked Directly Against Diff & Evidence)

| Area | Status | Notes |
|---|---|---|
| `OWN-19` (no admin/IT) | **PASS** | `is_admin: false`, `/RL LIMITED`, ephemeral TLS CA, Check 12 hardened (`ZERO_IT_POC_OK`). |
| `P1` (offline / loopback) | **PARTIAL** | Loopback/no-proxy/offline env enforced in Step 6 & 9; Step 7a soak lacks NIC-disconnected proof & activity. |
| `OWN-10` (config-first) | **FAIL** | Operational paths/params/prompts hardcoded in `prove_llm_loopback.py` & `prove_zero_egress.py`. |
| SHA-256 pinning (`OFF-TAMP-014`) | **FAIL** | Only 10 KB `llama-server.exe` & 91 KB `python.exe` stubs pinned; implementation DLLs unpinned; DPAPI anchor not verified in code. |
| Licences (`PM Ruling #7`) | **PARTIAL** | No GPL/AGPL/non-commercial found; `certifi` (`MPL-2.0`) & `libomp.dll` notices missing; `validate_licence` empty-parts bug. |
| Secrets & large files | **PASS** | Zero secrets committed; `autorag_staging/` git-ignored; only tracked kit zip updated by `restamp_kit.py`. |
| Owner runbook (`non-tech-ux`) | **FAIL** | Unexplained jargon, missing PowerShell setup/error steps, and Step 3 (`signed_out`) is broken by sign-out process kill. |
| Step 3 (`C1` / `sql_table`) & Step 4 (`OI-02`) | **PASS** | `auth.method` locked to `local`, `poc_test.yaml` aligned, locked count `12` reconciled, `check_kit.py` validates schema/default/profiles/docs. |
| Step 9 (`OFF-FWD-016` component evidence) | **PASS** | Properly labelled `component_evidence_only`, `sql_connectivity_enabled: false`, `pymssql_hostname_pin_supported: false`, `OI-35` (`python-tds` fallback) tracked. |

---

## SKILLS APPLIED
- `audit-checklist` (evidence-first independent audit against plan pass marks, unsupported claims, negative tests)
- `local-llm-ops` (loopback `127.0.0.1`, no CORS/tools, checksum on every load, config/prompts outside code)
- `desktop-cross-platform` (standard-user `OWN-19`, clean-copy portability, bounded `dev_pc_only` claims, binary/DLL provenance)
- `config-first` (`OWN-10` literal scan for hardcoded paths/thresholds/prompts outside config/manifest)
- `non-tech-ux` (plain-English evaluation of [G0-OWNER-RUNBOOK.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/G0-OWNER-RUNBOOK.md) and error/next-step clarity)