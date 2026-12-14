# WO-G0 Evidence Packet — Environment Proof & Offline Package Inventory

- **Work Order:** `WO-G0`
- **Stamp:** [WO-G0-STAMP.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G0-STAMP.md) (`c2a0c53`)
- **Plan:** [WO-G0-plan.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G0-plan.md) — SHA-256 `29DCB14EDC77318ABE7200E5392C128F27FABE44911AB5E0D259DF94FF2BD1A5` (verified unchanged)
- **Date (UTC):** `2026-12-14` / `2026-12-15`
- **Host Scope:** `dev_pc_only` (Windows 11 `10.0.26300-SP0`, standard user `is_admin: false`, 15.84 GB RAM, 8 CPU cores, `avx2_supported: true`, 55.5 GB disk free) — low-spec & high-spec target PCs deferred to `WO-G0b` (PM Ruling #4).
- **Verdict:** **PASS_WITH_PENDING_OWNER** (All automated Steps 1–7, 9, 10 **PASS**; Step 8 `signed_in` **PASS** while `locked_screen`, `sleep_wake`, and `signed_out` remain `PENDING_OWNER` via [G0-OWNER-RUNBOOK.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/G0-OWNER-RUNBOOK.md); live SQL `OFF-FWD-016` remains `DEFERRED_LIVE_SQL_TO_G1` with SQL connectivity **DISABLED**).

---

## 1. Per-Step Status Table (Steps 1–10)

| Step | Scope | Status | Commit | Evidence Artifact(s) |
|---|---|---|---|---|
| **Step 1** | Create product root `autorag/` and update `.gitignore` | **PASS** | `15eaa7a` | [.gitignore](file:///C:/Users/lenovo/Desktop/Auto_RAG/.gitignore), [pyproject.toml](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/pyproject.toml) |
| **Step 2** | Read-only standard-user dev PC inventory (`dev_pc_only`) | **PASS** | `6a52a41` | [pc_inventory.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g0_evidence/pc_inventory.json), [pc_inventory.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/proofs/pc_inventory.py) |
| **Step 3** | Fix `START_STAMP` C1 (`OWN-18` `sql_table`) & start-stamp minors | **PASS** | `b41a5c8` | [ACCESS_CONTRACT.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/ACCESS_CONTRACT.md), [config.schema.yaml](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/config/config.schema.yaml), [poc_test.yaml](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/config/profiles/poc_test.yaml), [CHECKS.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/CHECKS.md) |
| **Step 4** | Implement `tools/check_kit.py` (`OI-02`) & trust-anchored manifest verifier | **PASS** | `d6ad2f0` | [check_kit.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/tools/check_kit.py), [manifest.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/tools/manifest.py), [test_manifest.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/tests/test_manifest.py) |
| **Step 5** | One-time lean offline staging + trust-anchored `offline_manifest.json` | **PASS** | `d270e2a` | [offline_manifest.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/manifests/offline_manifest.json), [manifest_anchor.sha256](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/manifests/manifest_anchor.sha256), [python_runtime_anchor.sha256](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/manifests/python_runtime_anchor.sha256), [staging_inventory.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g0_evidence/staging_inventory.md) |
| **Step 6** | Proof (a): offline loopback `llama-server` JSON-schema & latency | **PASS** | `54981df` | [proof_llm_loopback.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g0_evidence/proof_llm_loopback.json), [prove_llm_loopback.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/proofs/prove_llm_loopback.py) |
| **Step 7** | Proof (b): bounded egress guard + 30-min offline soak | **PASS** | `1fb3b6d`, `c15c7e6` | [proof_zero_egress.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g0_evidence/proof_zero_egress.json), [proof_offline_30min.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g0_evidence/proof_offline_30min.json) |
| **Step 8** | Proof (c): `PUB-FEAS-023` (`signed_in` auto; 3 OS states owner runbook) | **PENDING_OWNER** (`signed_in` **PASS**) | `ea872fc` | [proof_pub_feas_023.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g0_evidence/proof_pub_feas_023.json), [G0-OWNER-RUNBOOK.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/G0-OWNER-RUNBOOK.md) |
| **Step 9** | Proof (d): `OFF-FWD-016` component evidence (`DEFERRED_LIVE_SQL_TO_G1`) | **PASS** (component evidence only; SQL disabled) | `86e6630` | [proof_off_fwd_016.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g0_evidence/proof_off_fwd_016.json), [OPEN_ITEMS.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/OPEN_ITEMS.md) |
| **Step 10** | Kit restamp, `build_v64_bundle.py --check`, clean-copy runtime validation, evidence packet | **PASS** | *(this commit)* | [G0-EVIDENCE.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/G0-EVIDENCE.md) |

---

## 2. Quoted Fresh Proof Outputs

### Step 1 — Product Root & `.gitignore`
```text
.gitignore:8:autorag_staging/	autorag_staging/test.gguf
.gitignore:8:autorag_staging/	autorag_staging/wheelhouse/x.whl
```

### Step 2 — Dev PC Inventory (`dev_pc_only`, Standard User)
```text
Ran 2 tests in 0.091s
OK
Wrote dev PC inventory to PROJECT_HQ\WORK_ORDERS\g0_evidence\pc_inventory.json
{
  "os_version": "Windows-11-10.0.26300-SP0",
  "is_admin": false,
  "python_version": "3.13.14",
  "ram_total_gb": 15.84,
  "cpu_cores": 8,
  "disk_free_gb": 55.5,
  "avx2_supported": true,
  "timestamp_utc": "2026-12-14T22:20:36.937630+00:00",
  "host_scope": "dev_pc_only"
}
```

### Step 3 — `START_STAMP` C1 (`OWN-18`) & Start-Stamp Minors
```text
Ran 124 tests in 0.456s
OK
SKILL_AND_AGENT_FRONTMATTER_OK skills=23 profiles=13 subset=project-fields-only
ZERO_IT_POC_OK files=16 violations=0 self_test=PASS
```
*(Backup taken beforehand to `_backup_before_G0`.)*

### Step 4 — `tools/check_kit.py` (`OI-02`) & Manifest Verifier
```text
KIT_CHECK_OK schema_keys=198 locked_keys=12 profiles=2 docs=3
Ran 4 tests in 0.113s
OK
```

### Step 5 — One-Time Lean Offline Staging & Trust Anchors
```text
PBS_ARCHIVE_SHA256_OK=F9DAD5BBD14035202BF9598E2032AC15D3036B6AB3E1ACAAA13D3F9986168B82
PYTHON_EXE_ANCHOR_OK=038048509F740557C452715B3868D887B33299E162F917C6EB0837C4777D0F24
LLAMA_CPP_OK=A3E2427A5B3AD338328836E5A1567B3B93A0AC03A80551A3DC129255C45E5A8A
GGUF_OK=74A4DA8C9FDBCD15BD1F6D01D621410D31C6FC00986F5EB687824E7B93D7A9DB
MANIFEST_BUILT assets=28 anchor=3AF7A41290F4696B8D2CDF5F02653C7CACE84C9FC33BE1EC26EDFD97B57D6C40
{"status": "PASS", "manifest_sha256": "3AF7A41290F4696B8D2CDF5F02653C7CACE84C9FC33BE1EC26EDFD97B57D6C40", "verified_assets": 28}
DPAPI_KEYRING_ANCHOR_OK
ALL_G0_IMPORTS_OK
```
- **Pinned GGUF:** `Qwen/Qwen2.5-0.5B-Instruct-GGUF` commit `9217f5db79a29953eb74d5343926648285ec7e67`, `qwen2.5-0.5b-instruct-q4_k_m.gguf` (Apache-2.0, 491,400,032 bytes).
- **Zero excluded packages:** `torch`, `truststore`, `smbprotocol`, `pyodbc` absent from G0 wheelhouse; 25 binary wheels (`--only-binary=:all:`); full `REUSE_MAP` inventoried in [staging_inventory.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g0_evidence/staging_inventory.md).

### Step 6 — Proof (a): Offline Loopback `llama-server` JSON-Schema
```text
Ran 4 tests in 0.012s
OK
{"proof": "llm_loopback", "timestamp_utc": "2026-12-14T22:30:44.229299+00:00", "endpoint": "http://127.0.0.1:60365", "model_asset_id": "qwen2.5-0.5b-instruct-q4_k_m", "sha256_verified": true, "cors_header_absent": true, "non_loopback_sockets": 0, "cold_start_ms": 1348.19, "warm_latency_ms": 949.16, "completion_tokens": 16, "tokens_per_sec": 16.86, "json_schema_sample": {"intent": "ask", "confidence": ">0.9"}, "clean_shutdown": true, "status": "PASS"}
```
*(Launched with `--host 127.0.0.1 --port <ephemeral> --no-webui --no-agent --cors-origins localhost --no-cors-credentials`; untrusted `Origin` returned HTTP 403 with no `Access-Control-Allow-Origin` header.)*

### Step 7 — Proof (b): Bounded Egress Guard & 30-Min Offline Soak
```text
Ran 4 tests in 0.198s
OK
{"proof": "zero_egress_guard", "timestamp_utc": "2026-12-14T23:17:05.904666+00:00", "evidence_scope": "bounded_detect_and_kill", "residual_risk": "<250 ms native short-burst residual risk retained (user-mode psutil polling)", "poll_interval_ms": 50, "checks": {"python_socket_guard": true, "engine_own_pid_off_native_015": true, "child_pid_tcp_udp_off_child_011": true, "synchronous_halt_log_off_halt_017": true, "fail_closed_watchdog_abort": true}, "status": "PASS"}
[2026-12-14T23:48:01.469488+00:00] SOAK_DONE status=PASS elapsed_s=1800.24 polls=8365 non_allowlisted=0
```
- **Scope Honesty (`N-2`, `OWN-19`):** Bounded detect-and-kill evidence (`poll_interval_ms=200` during 30-min soak, `50` in guard mode); `<250 ms` native short-burst residual risk is explicitly retained; zero admin tools or `pktmon` used.

### Step 8 — Proof (c): `PUB-FEAS-023` (`signed_in` Auto + Owner Runbook)
```text
Ran 4 tests in 0.016s
OK
{"proof": "pub_feas_023", "keyring_backend": "WinVaultKeyring", "forced_vault_unavailable_refusal": true, "states": {"signed_in": {"task_executed": true, "vault_accessible": true, "fallback_action": null, "status": "PASS", "recorded_utc": "2026-12-14T23:17:30.836157+00:00"}, "locked_screen": {"task_executed": null, "vault_accessible": null, "fallback_action": null, "status": "PENDING_OWNER"}, "sleep_wake": {"task_executed": null, "vault_accessible": null, "fallback_action": null, "status": "PENDING_OWNER"}, "signed_out": {"task_executed": null, "vault_accessible": null, "fallback_action": null, "status": "PENDING_OWNER"}}, "timestamp_utc": "2026-12-14T23:17:30.836157+00:00", "overall_status": "PARTIAL_PENDING_OWNER"}
```

### Step 9 — Proof (d): `OFF-FWD-016` Component Evidence Only (`DEFERRED_LIVE_SQL_TO_G1`)
```text
Ran 4 tests in 0.269s
OK
{"proof": "off_fwd_016", "timestamp_utc": "2026-12-14T23:17:33.122374+00:00", "evidence_scope": "component_evidence_only", "sql_connectivity_enabled": false, "status": "DEFERRED_LIVE_SQL_TO_G1", "component_checks_pass": true, "capability_inspection": {"pymssql_version": "2.4.8", "connect_params": ["server", "user", "password", "database", "timeout", "login_timeout", "charset", "as_dict", "host", "appname", "port", "encryption", "read_only", "conn_properties", "autocommit", "tds_version", "use_datetime2", "arraysize"], "pymssql_hostname_pin_supported": false, "od_04_flagged": true, "g1_fallback_candidate": "python-tds (MIT, pure-Python TDS)"}, "forwarder_component_tests": {"forwarder_bind": "127.0.0.1:<ephemeral>", "valid_cert_positive_control": true, "mismatched_hostname_negative_control": true, "trust_server_cert_rejected_msg_off_03": true}, "notes": "Zero OS cert-store writes; zero IT/admin installs; live SQL proof deferred to G1."}
```
- **Binding Product Gate (PM Ruling #2):** SQL connectivity stays **DISABLED** (`sql_connectivity_enabled: false`). `pymssql 2.4.8` lacks an explicit `HostNameInCertificate` / CA-pin parameter (`pymssql_hostname_pin_supported: false`); `OD-04` flagged and `python-tds` (MIT) fallback candidate tracked as `OI-35` in [OPEN_ITEMS.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/OPEN_ITEMS.md).

### Step 10 — Kit Restamp, Bundle Check & Clean-Copy Staged Runtime Validation
```text
RESTAMP_OK members=249 zip_sha256=126ecf26b23ae66441fe126462df7514761bb3f274b078a0a9d8cf539b9878c3
MANIFEST_sha256=85aaaedacbef6448a2ff4e8767e2d1f55f8783bc2c71b7694f3146cc1caed1b7
V64_CHECK_OK members=249 local_links=99 sha256=126ecf26b23ae66441fe126462df7514761bb3f274b078a0a9d8cf539b9878c3
Ran 124 tests in 0.585s
OK
KIT_CHECK_OK schema_keys=198 locked_keys=12 profiles=2 docs=3
SKILL_AND_AGENT_FRONTMATTER_OK skills=23 profiles=13 subset=project-fields-only
ZERO_IT_POC_OK files=20 violations=0 self_test=PASS
CLEAN_COPY_PYTHON_ANCHOR_OK=038048509F740557C452715B3868D887B33299E162F917C6EB0837C4777D0F24
{"status": "PASS", "manifest_sha256": "3AF7A41290F4696B8D2CDF5F02653C7CACE84C9FC33BE1EC26EDFD97B57D6C40", "verified_assets": 28}
Ran 22 tests in 1.115s
OK
```

---

## 3. Pending Owner & Deferred Follow-Up Items

1. **Owner-Assisted `PUB-FEAS-023` States (`PENDING_OWNER`):** Execute `locked_screen`, `sleep_wake`, `signed_out`, and `--cleanup` per [G0-OWNER-RUNBOOK.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/G0-OWNER-RUNBOOK.md) (standard user, zero IT/admin).
2. **Target PCs (`WO-G0b`):** Low-spec and high-spec target PCs remain out of scope for `WO-G0` (dev PC only per PM Ruling #4) and require `WO-G0b` when hardware is provided.
3. **Live SQL `OFF-FWD-016` (`DEFERRED_LIVE_SQL_TO_G1`, `OI-35`):** SQL connectivity remains **DISABLED** until live TDS TLS hostname validation is proven on owner-provided read-only SQL Server (evaluating `python-tds` MIT fallback at G1 because `pymssql 2.4.8` lacks hostname-pinning parameters).
4. **Residual Risk (`N-2`):** User-mode `psutil` watchdog polling (`<=250 ms`) retains the documented `<250 ms` native short-burst residual risk; OS/kernel firewall blocking remains `post-POC` (`OWN-19`).
