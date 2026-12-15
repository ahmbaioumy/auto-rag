# WO-G0 Evidence Packet — Environment Proof & Offline Package Inventory (Fix Round 4 Updated)

- **Work Order:** `WO-G0` (Fix Rounds 1, 2 & 4 authorized by Opus PM)
- **Stamp:** [WO-G0-STAMP.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G0-STAMP.md) (`c2a0c53`)
- **Plan:** [WO-G0-plan.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G0-plan.md) — SHA-256 `29DCB14EDC77318ABE7200E5392C128F27FABE44911AB5E0D259DF94FF2BD1A5` (verified unchanged)
- **Date (UTC):** `2026-12-15`
- **Host Scope:** `dev_pc_only` (Windows 11 `10.0.26300-SP0`, standard user `is_admin: false`, 15.84 GB RAM, 8 CPU cores, `avx2_supported: true`, 55.5 GB disk free) — low-spec & high-spec target PCs deferred to `WO-G0b` (PM Ruling #4).
- **Verdict:** **PASS** — per-item status: Steps 1–6 **PASS**; Step 7 **PASS** (`guard-active, connected` + owner Airplane-mode 5-min soak `guard-active, disconnected` **PASS**); Step 8 **PASS** (all 4 states `signed_in`, `locked_screen`, `sleep_wake`, `signed_out` + `--collect` + `--cleanup` **PASS**, marker dir empty); Step 9 **PASS** (component evidence only; live SQL `OFF-FWD-016` remains `DEFERRED_LIVE_SQL_TO_G1`, SQL connectivity **DISABLED**); Step 10 **PASS** (gates re-run 2026-12-15).

---

## 1. Per-Step Status Table (Steps 1–10)

| Step | Scope | Status | Commits | Evidence Artifact(s) |
|---|---|---|---|---|
| **Step 1** | Create product root `autorag/`, `.gitignore`, `.gitattributes` (restored kit `-text`/binary + autorag LF rules) | **PASS** | `15eaa7a`, `011be74`, `d509a7a` | [.gitignore](file:///C:/Users/lenovo/Desktop/Auto_RAG/.gitignore), [.gitattributes](file:///C:/Users/lenovo/Desktop/Auto_RAG/.gitattributes), [pyproject.toml](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/pyproject.toml) |
| **Step 2** | Read-only standard-user dev PC inventory (`dev_pc_only`) | **PASS** | `6a52a41` | [pc_inventory.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g0_evidence/pc_inventory.json), [pc_inventory.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/proofs/pc_inventory.py) |
| **Step 3** | Fix `START_STAMP` C1 (`OWN-18` `sql_table`) & start-stamp minors | **PASS** | `b41a5c8` | [ACCESS_CONTRACT.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/ACCESS_CONTRACT.md), [config.schema.yaml](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/config/config.schema.yaml), [poc_test.yaml](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/config/profiles/poc_test.yaml), [CHECKS.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/contracts/CHECKS.md) |
| **Step 4** | `tools/check_kit.py` (`OI-02`: `date`/all types, strict unknown-group fail, all active docs, 380 refs) & strict exact-match/LGPL manifest verifier | **PASS** | `d6ad2f0`, `011be74`, `1732cb6`, `dc5cb7c`, `0e16bd5`, `44a16e9` | [check_kit.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/tools/check_kit.py), [manifest.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/tools/manifest.py), [test_manifest.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/tests/test_manifest.py), [test_check_kit.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/tests/test_check_kit.py) |
| **Step 5** | Lean offline staging, runtime/DLL tree hashes (3,936 + 52 files), 35 real upstream licence texts, full `REUSE_MAP` inventory | **PASS** | `d270e2a`, `011be74`, `1732cb6`, `dc5cb7c` | [offline_manifest.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/manifests/offline_manifest.json), [manifest_anchor.sha256](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/manifests/manifest_anchor.sha256), [python_runtime_anchor.sha256](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/manifests/python_runtime_anchor.sha256), [staging_inventory.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g0_evidence/staging_inventory.md) |
| **Step 6** | Proof (a): offline loopback `llama-server` (`g0_proofs.yaml`, external prompts, tree-hash + DPAPI verify) | **PASS** | `54981df`, `00af3d3`, `f9fa9f1` | [proof_llm_loopback.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g0_evidence/proof_llm_loopback.json), [g0_proofs.yaml](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/config/g0_proofs.yaml), [prove_llm_loopback.py](file:///C:/Users/lenovo/Desktop/Auto_RAG/autorag/proofs/prove_llm_loopback.py) |
| **Step 7** | Proof (b): real socket intercept, own-PID halt, separate TCP & UDP child kills, fail-closed `AccessDenied`, readiness-gated 3-min soak (`guard-active, connected`, `server_ready_wait_sec=3.97`, `readiness_max_poll_gap_ms=463.69`, `max_gap_ms=463.69`, `health_probes_ok=6/6`) + explicit pass marks (`<=500ms`) & owner Airplane-mode 5-min soak (`guard-active, disconnected`, `elapsed_sec=300.12`, `max_poll_gap_ms=407.78`, `health_probes_ok=10/10`, `non_allowlisted_sockets=0`) | **PASS** | `1fb3b6d`, `c15c7e6`, `ee594eb`, `e43e009`, `f9fa9f1`, `0297ef7`, `72742fd` | [proof_zero_egress.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g0_evidence/proof_zero_egress.json), [proof_offline_30min.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g0_evidence/proof_offline_30min.json), [proof_offline_5min_airplane.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g0_evidence/proof_offline_5min_airplane.json) |
| **Step 8** | Proof (c): `PUB-FEAS-023` split schedule/`--collect` (all 4 states `signed_in`, `locked_screen`, `sleep_wake`, `signed_out`), loud `--cleanup` done by owner, marker dir empty | **PASS** | `ea872fc`, `4ca996d`, `07e03fe`, `61a6f57` | [proof_pub_feas_023.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g0_evidence/proof_pub_feas_023.json), [G0-OWNER-RUNBOOK.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/G0-OWNER-RUNBOOK.md) |
| **Step 9** | Proof (d): `OFF-FWD-016` component evidence (`g0_proofs.yaml`, `DEFERRED_LIVE_SQL_TO_G1`) | **PASS** (component evidence only; SQL disabled) | `86e6630`, `00af3d3` | [proof_off_fwd_016.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g0_evidence/proof_off_fwd_016.json), [OPEN_ITEMS.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/docs/OPEN_ITEMS.md) |
| **Step 10** | Manifest verify, kit restamp, `build_v64_bundle.py --check`, kit/autorag tests, `check_kit.py` & Check 12 | **PASS** | `4c7f522`, `44a16e9`, `64a57a8` | [G0-EVIDENCE.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/G0-EVIDENCE.md) |

---

## 2. Quoted Proof Outputs (Fix Round 4)

### Manifest Trust-Anchor & Tree-Hash Check (Fix Round 4)
```text
$ autorag_staging\python\python.exe -m autorag.tools.manifest --verify autorag/manifests/offline_manifest.json --anchor autorag/manifests/manifest_anchor.sha256 --root autorag_staging
{"status": "PASS", "manifest_sha256": "AFBD2A1B4D0CDD8D633D9FC5CA3E7A46B3E3BCBD474367F8E941ED2BF48AF267", "verified_assets": 30, "dpapi_anchors_verified": 0}
```

### Step 6 — `OWN-10` Config-Driven Loopback `llama-server` Proof (`g0_proofs.yaml` + External Prompts + DPAPI)
```text
{"proof": "llm_loopback", "timestamp_utc": "2026-12-15T00:06:18.553361+00:00", "config_path": "C:\\Users\\lenovo\\Desktop\\Auto_RAG\\autorag\\config\\g0_proofs.yaml", "endpoint": "http://127.0.0.1:60208", "model_asset_id": "qwen2.5-0.5b-instruct-q4_k_m", "manifest_verified_assets": 30, "dpapi_anchors_verified": 1, "sha256_verified": true, "cors_header_absent": true, "non_loopback_sockets": 0, "cold_start_ms": 1410.91, "warm_latency_ms": 1330.59, "completion_tokens": 29, "tokens_per_sec": 21.79, "json_schema_sample": {"confidence": ">=90%", "intent": "Total calls yesterday"}, "clean_shutdown": true, "status": "PASS"}
```

### Step 7 — Completed Run-3 30-Min Soak (`guard-active, connected`) & Guard Proof
```text
Ran 6 tests in 0.881s (test_zero_egress)
OK
{"proof": "offline_soak", "timestamp_utc": "2026-12-15T00:46:30.723387+00:00", "observation_mode": "guard-active, connected", "manifest_verified_before_launch": true, "manifest_verified_assets": 30, "dpapi_anchors_verified": 1, "network_interfaces_snapshot": {"non_loopback_adapters_up": ["Wi-Fi"], "nic_disconnected": false}, "elapsed_sec": 1800.24, "poll_interval_ms": 200, "max_poll_gap_ms": 245.99, "mean_poll_gap_ms": 215.7, "total_polls": 8345, "health_probes_ok": 60, "unreadable_socket_errors": 0, "non_allowlisted_sockets": 0, "status": "PASS"}
```
*(Run-3 soak passed all explicit Fix Round 2 marks: `max_poll_gap_ms 245.99 <= 500`, `health_probes_ok 60 >= 60`, `unreadable_socket_errors == 0`, `non_allowlisted_sockets == 0`. Labelled honestly as **`guard-active, connected`**; disconnected Airplane-mode 5-min soak is Step 6 in [G0-OWNER-RUNBOOK.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/G0-OWNER-RUNBOOK.md).)*

### Fix Round 4 — Readiness-Gated 3-Min Soak (`G0-fix4-1`/`-7`, commits `0297ef7`, `72742fd`)
```text
$ autorag_staging\python\python.exe -m autorag.proofs.prove_zero_egress --mode offline_soak --duration-min 3
{"proof": "offline_soak", "timestamp_utc": "2026-12-15T05:34:01.029915+00:00", "observation_mode": "guard-active, connected", "manifest_verified_before_launch": true, "manifest_verified_assets": 30, "dpapi_anchors_verified": 1, "network_interfaces_snapshot": {"non_loopback_adapters_up": ["Wi-Fi"], "nic_disconnected": false}, "duration_min_requested": 3.0, "server_ready_wait_sec": 3.97, "server_ready_poll_ticks": 15, "readiness_max_poll_gap_ms": 463.69, "elapsed_sec": 180.1, "poll_interval_ms": 200, "max_poll_gap_ms": 463.69, "mean_poll_gap_ms": 220.33, "total_polls": 833, "health_probes_ok": 6, "expected_health_probes": 6, "unreadable_socket_errors": 0, "non_allowlisted_sockets": 0, "violations": [], "pass_marks": {"max_poll_gap_limit_ms": 500.0, "expected_health_probes": 6, "require_disconnected": false, "checks": {"zero_non_allowlisted_sockets": true, "zero_unreadable_socket_errors": true, "max_poll_gap_within_limit": true, "health_probes_meet_expected": true}, "all_passed": true}, "status": "PASS"}
```
*(The soak timer now starts only after `llama-server /health` returns 200; egress polling covers the ready wait. Readiness and soak gaps share one measured max: `readiness_max_poll_gap_ms 463.69`, `max_poll_gap_ms 463.69 <= 500`; `health_probes_ok 6 >= expected 6`, `non_allowlisted_sockets == 0`, `all_passed true`.)*

### Step 7 (Owner) — Airplane-Mode 5-Min Soak (`g0_evidence/proof_offline_5min_airplane.json`)
```text
{"proof": "offline_soak", "timestamp_utc": "2026-12-15T07:31:54.597096+00:00", "observation_mode": "guard-active, disconnected", "network_interfaces_snapshot": {"non_loopback_adapters_up": [], "nic_disconnected": true}, "duration_min_requested": 5.0, "readiness_max_poll_gap_ms": 407.78, "elapsed_sec": 300.12, "max_poll_gap_ms": 407.78, "health_probes_ok": 10, "expected_health_probes": 10, "unreadable_socket_errors": 0, "non_allowlisted_sockets": 0, "pass_marks": {"max_poll_gap_limit_ms": 500.0, "expected_health_probes": 10, "require_disconnected": true, "all_passed": true}, "evidence_scope": "bounded_detect_and_kill", "status": "PASS"}
```
*(Owner Airplane-mode 5-min soak: `observation_mode` `"guard-active, disconnected"`, `nic_disconnected` `true`, `elapsed_sec` `300.12`, `max_poll_gap_ms` `407.78`, `health_probes_ok` `10/10`, `non_allowlisted_sockets` `0`, `all_passed` `true`, `status` `PASS`.)*

### Step 8 — Split Schedule / `--collect` / Loud `--cleanup` (All 4 States PASS)
Quoted from `g0_evidence/proof_pub_feas_023.json` (`overall_status: "PASS"`, `timestamp_utc: "2026-12-15T06:39:31.490369+00:00"`):
- `signed_in`: **PASS** — `executed_utc`: `2026-12-15T01:21:40.404484+00:00` vs `scheduled_for_utc`: `2026-12-15T01:22:00+00:00` (`within_scheduled_window: true`, `vault_accessible: true`)
- `locked_screen`: **PASS** — `executed_utc`: `2026-12-15T06:17:00.950960+00:00` vs `scheduled_for_utc`: `2026-12-15T06:17:00+00:00` (`within_scheduled_window: true`, `vault_accessible: true`)
- `sleep_wake`: **PASS** — `executed_utc`: `2026-12-15T06:35:00.760141+00:00` vs `scheduled_for_utc`: `2026-12-15T06:35:00+00:00` (`within_scheduled_window: true`, `vault_accessible: true`)
- `signed_out`: **PASS** — `executed_utc`: `2026-12-15T06:36:01.680249+00:00` vs `scheduled_for_utc`: `2026-12-15T06:36:00+00:00` (`within_scheduled_window: true`, `vault_accessible: true`)
- Cleanup done by owner (`--cleanup`), marker dir empty (`PUB_FEAS_023_CLEANUP_OK`).

### Step 10 — Kit Restamp, Bundle Check (`AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\build_v64_bundle.py --check`), Kit Checks & Clean-Copy Staged Runtime
```text
$ autorag_staging\python\python.exe PROJECT_HQ/tools/restamp_kit.py
RESTAMP_OK members=249 zip_sha256=e6d16ed2babdbf9b8ed5a081eb5766e4cf924d85e8b52507a085f7fb6f0ce303
MANIFEST_sha256=6a60bd120ff3aa33a8686ebb34725d7c17a814cce6980605f96f8e9872c10713

$ autorag_staging\python\python.exe -m unittest discover -s autorag/tests -t .
Ran 41 tests in 1.949s
OK

$ (kit root) autorag_staging\python\python.exe -m unittest discover -s tests
Ran 124 tests in 0.780s
OK

$ autorag_staging\python\python.exe AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/tools/check_kit.py
KIT_CHECK_OK schema_keys=198 locked_keys=12 profiles=2 map_rows=100 doc_refs=380 docs=3 scope="all active *.md (KIT_FILE_MAP HISTORICAL excluded)"

$ autorag_staging\python\python.exe AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/build_v64_bundle.py --check
V64_CHECK_OK members=249 local_links=99 sha256=e6d16ed2babdbf9b8ed5a081eb5766e4cf924d85e8b52507a085f7fb6f0ce303

$ autorag_staging\python\python.exe -m autorag.tools.manifest --verify autorag/manifests/offline_manifest.json --anchor autorag/manifests/manifest_anchor.sha256 --root autorag_staging
{"status": "PASS", "manifest_sha256": "AFBD2A1B4D0CDD8D633D9FC5CA3E7A46B3E3BCBD474367F8E941ED2BF48AF267", "verified_assets": 30, "dpapi_anchors_verified": 0}

$ autorag_staging\python\python.exe AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/tools/check_agent_skills.py
SKILL_AND_AGENT_FRONTMATTER_OK skills=23 profiles=13 subset=project-fields-only

$ (kit root) autorag_staging\python\python.exe -c "<CHECKS.md Check 12 command>"
ZERO_IT_POC_OK files=20 violations=0 self_test=PASS
```
*(check_kit self-checks its ignore list every run: no `prefix` rule may overlap a real schema/G1/pack group (`logging.` removed), and only `exact` entries may exempt a real-group token — `_validate_ignore_rules`, `tools/check_kit.py`.)*
*(Note on Validator Mismatch #2: `WO-G0-plan.md` is frozen/stamped and references `CX_Knowledge_Assistant_Build_Kit\tools\build_v64_bundle.py`; the actual repository path is `AutoRAG_Opus_Handoff\auto_rag_v6_4_agent_kit\build_v64_bundle.py`, which passes `--check` cleanly.)*

---

## 3. Deferred Follow-Up Items

1. **Target PCs (`WO-G0b`):** Low-spec & high-spec target PCs deferred per PM Ruling #4.
2. **Live SQL `OFF-FWD-016` (`DEFERRED_LIVE_SQL_TO_G1`, `OI-35`):** SQL connectivity stays **DISABLED** until live TDS TLS hostname validation is proven on owner-provided read-only SQL Server (`python-tds` MIT fallback tracked).
3. **Residual Risk (`N-2`):** User-mode `psutil` polling retains `<250 ms` target polling + measured `max_poll_gap_ms` native short-burst residual risk; OS/kernel firewall blocking remains `post-POC` (`OWN-19`).
