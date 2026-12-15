# WO-G1 Evidence Packet — Local Model + Read-Only SQL Connector & Core Config

- **Work Order:** `WO-G1` (Steps 1–13, Turns W1–W10)
- **Stamp:** [WO-G1-STAMP.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G1-STAMP.md) (`db9b559`, APPROVED by Opus PM)
- **Plan:** [WO-G1-plan.md](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/WO-G1-plan.md) — SHA-256 `9B7D5835D5E039BAA6FF540CC7843430EAB2FB530F690BCBDF961D3DFA671A9E` (verified unchanged)
- **Date (UTC):** `2026-12-15`
- **Worker Model:** `Gemini 4 Hydrogen (Medium)` (`agy gemini-4-hydrogen-medium`)
- **Skills Applied:** `work-protocol`, `audit-checklist`, `prd-guardian`

---

## 1. Per-Step Status Table (Steps 1, 1b, 2–13)

| Step | Turn | Scope | Commit | Elapsed (min) | Proof Command | Quoted Fresh / Archived Result |
|---|---|---|---|---|---|---|
| **Step 1** | W1 | Stage G1 offline wheels, update manifest, pin `requirements-ci.txt` | `7acda2e` | `8` | `manifest --verify` + `unittest autorag.tests.test_manifest` + `G1_IMPORTS_OK` | Covered by fresh `Ran 130 tests in 47.688s` (`OK`) |
| **Step 1b** | W6 | Stage `pyOpenSSL 26.5.1` for `python-tds` TLS (PM ruling `R-W6`) | `e335bb6` | *(included in 1b+8)* | Covered by Step 8 `prove_oi35_pytds_tls` & `test_oi35_pytds_tls` | `"pyopenssl_version": "26.5.1"` ([proof_oi35_pytds_tls.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g1_evidence/proof_oi35_pytds_tls.json)) |
| **Step 2** | W2 | Kit `OI-01` schema alignment (224 keys, 17 locked), `OWN-10` metadata, `strings.en.yaml`, `check_kit.py` | `e48ac6f` | `10` | `check_kit.py` + `unittest autorag.tests.test_check_kit` | Fresh: `KIT_CHECK_OK schema_keys=224 locked_keys=17 profiles=2 map_rows=103 doc_refs=384 docs=3 scope="all active *.md (KIT_FILE_MAP HISTORICAL excluded)"` |
| **Step 3** | W3 | Single config service (`autorag/engine/config.py`), Pydantic validation & string loader | `bd43bb3` | `4.4` | `unittest autorag.tests.test_config` | Covered by fresh `Ran 130 tests in 47.688s` (`OK`) |
| **Step 4** | W3 | Generic domain pack contract validator & core purity AST scanner (`OI-03`, `P2`) | `71bf028` | `7.6` | `unittest autorag.tests.test_pack_validator autorag.tests.test_core_purity` | Covered by fresh `Ran 130 tests in 47.688s` (`OK`) |
| **Step 5** | W4 | Production `EgressGuard`, `audit.py` (`structlog` + `audit.sqlite`) & `OFF-*` regression suite | `52d2348` | `7` | `unittest autorag.tests.test_egress_and_audit autorag.tests.test_zero_egress` | Covered by fresh `Ran 130 tests in 47.688s` (`OK`); `"evidence_scope": "bounded_detect_and_kill"` |
| **Step 6** | W5 | Unconditional SQL safety guard (`sqlglot==30.40.0` AST allowlist) | `fb730f5` | `2` | `unittest autorag.tests.test_sql_guard` | Covered by fresh `Ran 130 tests in 47.688s` (`OK`) |
| **Step 7** | W5 | Synthetic read-only SQL connector (`F1` + `OI-13`) & least-privilege identity | `289b12c` | `3` | `unittest autorag.tests.test_sql_connector` | Covered by fresh `Ran 130 tests in 47.688s` (`OK`) |
| **Step 8** | W6 | `OI-35` real `pytds.connect()` TDS/TLS negotiation through `EgressGuard` loopback forwarder | `2226cda` | `1b+8 ≈ 6+fix` | `unittest autorag.tests.test_oi35_pytds_tls autorag.tests.test_off_fwd_016` + `prove_oi35_pytds_tls` | [proof_oi35_pytds_tls.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g1_evidence/proof_oi35_pytds_tls.json): `"driver_tds_tls_negotiation": "PASS"`, `"wrong_name_login_packets_received": 0`, `"untrusted_ca_login_packets_received": 0`, `"downgrade_login_packets_received": 0`, `"live_sql_status": "DEFERRED_TO_OWNER_SQL"`, `"sql_server_enabled": false`, `"status": "PASS"` |
| **Step 9** | W7 | Local loopback model adapter & single-GGUF 2-port config-only swap (`CORE-MODEL-01`) | `d0cd958` | `4.84` | `unittest autorag.tests.test_model_adapter` + `prove_g1_model_swap --root autorag_staging` | [proof_g1_model_swap.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g1_evidence/proof_g1_model_swap.json): `"config_only_swap": true`, `"model_swap_status": "PASS"`, `"db_credentials_in_payload": false`, `"orphan_llama_processes": 0`, `"status": "PASS"` |
| **Step 10** | W8 | `C3` component proof (`truststore` wired, locked gate, ephemeral-CA, pre-send ACL & audit) | `11ad0ca` | `n/a` | `unittest autorag.tests.test_c3_company_api` + `prove_g1_c3_company_api` | [proof_g1_c3_company_api.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g1_evidence/proof_g1_c3_company_api.json): `"c3_closure_status": "PENDING_OWNER_COMPANY_ENDPOINT"`, `"company_routes_locked_disabled": true`, `"ephemeral_ca_evidence_label": "injected trust, not user-store evidence"`, `"pre_send_acl_denied_requests_sent": 0`, `"status": "PASS"` |
| **Step 11** | W8/W9 | End-to-end G1 vertical slice proof (`--root`/`--out` CLI) | `7ac0557` | `4` | `unittest autorag.tests.test_vertical_slice` + `prove_g1_vertical_slice --root autorag_staging` | [proof_g1_vertical_slice.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g1_evidence/proof_g1_vertical_slice.json): `"evidence_scope": "bounded_detect_and_kill"`, `"non_allowlisted_sockets": 0`, `"secrets_in_logs": 0`, `"secrets_in_model_payload": 0`, `"status": "PASS"` |
| **Step 12** | W9 | Hardened private CI workflow (`.github/workflows/g1-ci.yml`) & `OWN-10` literal scan | `c8b7bf4` | `8` | `unittest autorag.tests.test_ci_workflow autorag.tests.test_literal_scan` | Covered by fresh `Ran 130 tests in 47.688s` (`OK`) |
| **Step 13** | W10 | Worker kit restamp (`restamp_kit.py`), bundle `--check`, `check_kit.py`, full unit suite & `G1-EVIDENCE.md` | `wo-g1-step-13` | `~5` | `restamp_kit.py` + `build_v64_bundle.py --check` + `check_kit.py` + `unittest discover -s autorag/tests -t .` | Fresh: `RESTAMP_OK`, `V64_CHECK_OK`, `KIT_CHECK_OK schema_keys=224 locked_keys=17`, `Ran 130 tests in 47.688s` (`OK`) |

---

## 2. PM Rulings Incorporated During Execution

- **`R-W1` (`pytds` version lookup):** `pytds` does not expose a `__version__` attribute; `importlib.metadata.version("python-tds")` is used instead (`python_tds_version: "1.17.1"`).
- **`R-W6` (`pyOpenSSL 26.5.1` & `tds_tls.py` bridge):** `pyOpenSSL 26.5.1` is staged offline as the `python-tds` TLS dependency (Step 1b, commit `e335bb6`). Because `pyOpenSSL` 26 removed `X509.get_extension`, `autorag/engine/tds_tls.py` bridges `pytds` `validate_host` via `cryptography` (`x509.SubjectAlternativeName`).

---

## 3. Gate & Milestone Status Table

| Item / Milestone | Status | Condition / Evidence |
|---|---|---|
| **`G1 BUILD COMPLETE`** | **`PENDING`** | Steps 1–13 complete; awaiting Read-Only Clean-Copy Validator (Part 1 + Part 2), Dual-Family Auditors, Challenger, Client Proxy, Area Manager, and Opus PM-last review. *(Do NOT claim complete prior to those gates.)* |
| **`G1 EXIT`** | **`HOLD`** | Blocked on owner prerequisites (`PM Ruling #1`, `V6_2_GATES_G0_G10.md:3,8`): **`OWNER-SQL-01`** (live read-only SQL Server TLS + `HAS_PERMS_BY_NAME` + query proof) and **`OWNER-CI-01`, `-02`, `-03`** (private GitHub repo, first-push OK, clean `windows-latest` CI run). |
| **`C3` (Company Model API Trust)** | **`PENDING`** | Component wired and tested (`truststore` read-only, `model.company_api_enabled: false` locked, ephemeral-CA controls labelled `"injected trust, not user-store evidence"`); closes only on real company endpoint via **`OWNER-C3-01`** (not required for `G1 EXIT`). |
| **Carried Risk `N-2`** | **`ACTIVE (CARRIED)`** | `evidence_scope: "bounded_detect_and_kill"` — user-mode `psutil` polling retains the documented `<250 ms` native short-burst residual risk (`OFFLINE_RUNTIME_CONTRACT.md:104`); OS/kernel firewall blocking remains `post-POC` (`OWN-19`). |

---

## 4. Quoted Fresh Outputs of Step 13 Proof Commands (2026-12-15)

```text
$ autorag_staging\python\python.exe PROJECT_HQ/tools/restamp_kit.py
RESTAMP_OK members=249 zip_sha256=6ee5946d348f396d1eeca4bb2ddce41952c127187cb576e74acb12906a1881cb
MANIFEST_sha256=213c531bfdf64401f203f36395a0fd7b3a93fb5c48ef1fd5093a9408efd8931c

$ autorag_staging\python\python.exe AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/build_v64_bundle.py --check
V64_CHECK_OK members=249 local_links=99 sha256=6ee5946d348f396d1eeca4bb2ddce41952c127187cb576e74acb12906a1881cb

$ autorag_staging\python\python.exe AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/tools/check_kit.py
KIT_CHECK_OK schema_keys=224 locked_keys=17 profiles=2 map_rows=103 doc_refs=384 docs=3 scope="all active *.md (KIT_FILE_MAP HISTORICAL excluded)"

$ autorag_staging\python\python.exe -m unittest discover -s autorag/tests -t .
Ran 130 tests in 47.688s

OK
```

### Files Written by `restamp_kit.py`
- `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/INDEX.md` (regenerated; unchanged content)
- `AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/MANIFEST.sha256` (`213c531bfdf64401f203f36395a0fd7b3a93fb5c48ef1fd5093a9408efd8931c`)
- `AutoRAG_Opus_Handoff/AutoRAG_v6.4_Agent_Kit.zip` (`6ee5946d348f396d1eeca4bb2ddce41952c127187cb576e74acb12906a1881cb`)
- `AutoRAG_Opus_Handoff/AutoRAG_v6.4_Agent_Kit.zip.sha256`
