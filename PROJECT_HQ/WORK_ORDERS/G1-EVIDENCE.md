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
| **Step 8** | W6 | `OI-35` real `pytds.connect()` TDS/TLS negotiation through `EgressGuard` loopback forwarder | `2226cda` | `~6 min + fix turn (not separately recorded)` | `unittest autorag.tests.test_oi35_pytds_tls autorag.tests.test_off_fwd_016` + `prove_oi35_pytds_tls` | [proof_oi35_pytds_tls.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g1_evidence/proof_oi35_pytds_tls.json): `"driver_tds_tls_negotiation": "PASS"`, `"wrong_name_login_packets_received": 0`, `"untrusted_ca_login_packets_received": 0`, `"downgrade_login_packets_received": 0`, `"live_sql_status": "DEFERRED_TO_OWNER_SQL"`, `"sql_server_enabled": false`, `"status": "PASS"` |
| **Step 9** | W7 | Local loopback model adapter & single-GGUF 2-port config-only swap (`CORE-MODEL-01`) | `d0cd958` | `4.84` | `unittest autorag.tests.test_model_adapter` + `prove_g1_model_swap --root autorag_staging` | [proof_g1_model_swap.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g1_evidence/proof_g1_model_swap.json): `"config_only_swap": true`, `"model_swap_status": "PASS"`, `"db_credentials_in_payload": false`, `"orphan_llama_processes": 0`, `"status": "PASS"` |
| **Step 10** | W8 | `C3` component proof (`truststore` wired, locked gate, ephemeral-CA, pre-send ACL & audit) | `11ad0ca` | `not recorded` | `unittest autorag.tests.test_c3_company_api` + `prove_g1_c3_company_api` | [proof_g1_c3_company_api.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g1_evidence/proof_g1_c3_company_api.json): `"c3_closure_status": "PENDING_OWNER_COMPANY_ENDPOINT"`, `"company_routes_locked_disabled": true`, `"ephemeral_ca_evidence_label": "injected trust, not user-store evidence"`, `"pre_send_acl_denied_requests_sent": 0`, `"status": "PASS"` |
| **Step 11** | W8/W9 | End-to-end G1 vertical slice proof (`--root`/`--out` CLI) | `7ac0557` | `4` | `unittest autorag.tests.test_vertical_slice` + `prove_g1_vertical_slice --root autorag_staging` | [proof_g1_vertical_slice.json](file:///C:/Users/lenovo/Desktop/Auto_RAG/PROJECT_HQ/WORK_ORDERS/g1_evidence/proof_g1_vertical_slice.json): `"evidence_scope": "bounded_detect_and_kill"`, target 250 ms polling, measured max gap `1306.97 ms` (`polls_completed=28`), `"non_allowlisted_sockets": 0`, `"secrets_in_logs": 0`, `"secrets_in_model_payload": 0`, `"status": "PASS"` |
| **Step 12** | W9 | Hardened private CI workflow (`.github/workflows/g1-ci.yml`) & `OWN-10` literal scan | `c8b7bf4` | `8` | `unittest autorag.tests.test_ci_workflow autorag.tests.test_literal_scan` | Covered by fresh `Ran 130 tests in 47.688s` (`OK`) |
| **Step 13** *(SUPERSEDED)* | W10 | Worker kit restamp (`restamp_kit.py`), bundle `--check`, `check_kit.py`, full unit suite & `G1-EVIDENCE.md` | `3b0ada3` | `~5` | `restamp_kit.py` + `build_v64_bundle.py --check` + `check_kit.py` + `unittest discover -s autorag/tests -t .` | *(SUPERSEDED by `e61cde9` and Round 2: `locked_keys` `17 -> 18`, `130` tests -> current full suite)* |

---

## 2. PM Rulings Incorporated During Execution

- **`R-W1` (`pytds` version lookup):** `pytds` does not expose a `__version__` attribute; `importlib.metadata.version("python-tds")` is used instead (`python_tds_version: "1.17.1"`).
- **`R-W6` (`pyOpenSSL 26.5.1` & `tds_tls.py` bridge):** `pyOpenSSL 26.5.1` is staged offline as the `python-tds` TLS dependency (Step 1b, commit `e335bb6`). Because `pyOpenSSL` 26 removed `X509.get_extension`, `autorag/engine/tds_tls.py` bridges `pytds` `validate_host` via `cryptography` (`x509.SubjectAlternativeName`).
- **`R-A01` (Locked schema keys = 18):** PM ruling reconciled the locked setting count in `config/config.schema.yaml` to `18` (`schema_keys=224`, `locked_keys=18`, vs `17` recorded in initial Step 2/13).
- **Budget note:** `14 worker runs vs 12 planned` (10 planned W1–W10 + Step 1b/fix + 3 Fix Round 1 turns `wo-g1-fix1a`, `wo-g1-fix1b`, `wo-g1-fix1c`).

---

## 3. Gate & Milestone Status Table

| Item / Milestone | Status | Condition / Evidence |
|---|---|---|
| **`G1 BUILD COMPLETE`** | **`PENDING`** (re-audit) | Steps 1–13 and Fix Round 1 (`wo-g1-fix1a`, `wo-g1-fix1b`, `wo-g1-fix1c`, `wo-g1-fix1-restamp`) complete; awaiting re-audit and Opus PM-last review. *(Do NOT claim complete prior to those gates.)* |
| **`G1 EXIT`** | **`HOLD`** | Blocked on owner prerequisites (`PM Ruling #1`, `V6_2_GATES_G0_G10.md:3,8`): **`OWNER-SQL-01`** (live read-only SQL Server TLS + `HAS_PERMS_BY_NAME` + query proof) and **`OWNER-CI-01`, `-02`, `-03`** (private GitHub repo, first-push OK, clean `windows-latest` CI run). |
| **`C3` (Company Model API Trust)** | **`PENDING`** | Component wired and tested (`truststore` read-only, `model.company_api_enabled: false` locked, ephemeral-CA controls labelled `"injected trust, not user-store evidence"`); closes only on real company endpoint via **`OWNER-C3-01`** (not required for `G1 EXIT`). |
| **Carried Risk `N-2`** | **`ACTIVE (CARRIED)`** | `evidence_scope: "bounded_detect_and_kill"` — user-mode `psutil` polling targets `250 ms` polling; measured gaps reported per run (`max_poll_gap_ms: 1306.97 ms`, `polls_completed=28` in final Round 5 slice); OS/kernel firewall blocking remains `post-POC` (`OWN-19`). |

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

---

## 5. Fix Round 1 (2026-12-15)

| Finding(s) | Commit | Status | Summary |
|---|---|---|---|
| **F1–F5** | `7d629fd` | `fixed` | Audit Round 1 Part A fixes (schema lock reconciliation `R-A01` to `locked_keys=18`, config/guard/doc hardening). |
| **F6–F9** | `44bcd02` | `fixed` | Audit Round 1 Part B fixes (egress/TLS/proof hardening; no `.github/` change in Fix Round 1). |
| **F10** | `7e919c2` | `fixed` | Rewrote `autorag/tests/test_literal_scan.py` to default-deny (user-facing strings, prompts, URLs, IPs, and operational numeric literals across positional/kwarg/assignment/default/comparison contexts); moved all flagged messages to `config/strings.en.yaml`, operational numbers to `autorag/config/g1_config.yaml`, and default JSON prompt to `autorag/config/prompts/g1_default_json_system.md`. |
| **F11** | `7e919c2` | `fixed` | Rewrote jargon, internal-ID, and repeating descriptions in `config/config.schema.yaml` into plain English (40 flagged before -> 0 internal IDs, 0 repeating after; types/defaults/locks unchanged) and added `_check_schema_descriptions` in `tools/check_kit.py` + unit test in `autorag/tests/test_check_kit.py`. |
| **F12** | `7e919c2` | `fixed` | Updated `autorag/proofs/prove_g1_model_swap.py` and `autorag/proofs/prove_g1_vertical_slice.py` to emit repo-relative POSIX paths and regenerated `PROJECT_HQ/WORK_ORDERS/g1_evidence/*.json` (0 absolute `C:\Users\...` paths remaining). |
| **F13** | `e61cde9` | `fixed` | Re-ran restamp, bundle `--check`, `check_kit.py`, Step 1 `manifest --verify` + `G1_IMPORTS_OK`, all 4 proofs, and full 152-test suite; updated `G1-EVIDENCE.md`. *(Note: introduced validator Part-2 regression on external `--root` paths outside repo, fixed in `c07ab44`.)* |
| **F12-reg** | `c07ab44` | `fixed` | Fixed validator Part-2 regression introduced at `e61cde9`: added shared `autorag/proofs/_paths.py` (`display_path`) and proof report builders so external `--root` paths outside a clean-copy repo emit username-free placeholders (`<external>/...`, `<staging_root>/...`) instead of raising `ValueError`; verified via `test_proof_paths` + full 155-test suite + clean-copy `git archive` repro (no kit files changed, restamp not needed). |

### Quoted Fresh Outputs (Fix Round 1)

```text
$ autorag_staging\python\python.exe -m autorag.tools.manifest --verify autorag/manifests/offline_manifest.json --anchor autorag/manifests/manifest_anchor.sha256 --root autorag_staging
{"status": "PASS", "manifest_sha256": "D9A31F8ECB11D0EC625B0B1B72757AD937AE1B1B96F50229B1EE6150F000C057", "verified_assets": 40, "dpapi_anchors_verified": 0}

$ autorag_staging\python\python.exe -c "import importlib.metadata, sqlalchemy, sqlglot, pydantic, pytds, truststore, structlog; print('G1_IMPORTS_OK', sqlalchemy.__version__, sqlglot.__version__, pydantic.__version__, importlib.metadata.version('python-tds'), truststore.__version__, structlog.__version__)"
G1_IMPORTS_OK 2.1.10 30.40.0 2.14.4 1.17.1 0.10.5 26.1.0

$ autorag_staging\python\python.exe -m unittest autorag.tests.test_literal_scan autorag.tests.test_check_kit autorag.tests.test_ci_workflow
Ran 23 tests in 0.441s
OK

$ autorag_staging\python\python.exe -m unittest discover -s autorag/tests -t .
Ran 152 tests in 86.907s
OK

$ autorag_staging\python\python.exe PROJECT_HQ/tools/restamp_kit.py
RESTAMP_OK members=249 zip_sha256=ef2394f44f86df8724fbc86f7ff935ad4f95838dcfd13e48a6a9556ad5fb780f
MANIFEST_sha256=8c906f46e4d6b23639924aed32331fea70795a85f8033fdf1af4e5e9430d71f8

$ autorag_staging\python\python.exe AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/build_v64_bundle.py --check
V64_CHECK_OK members=249 local_links=99 sha256=ef2394f44f86df8724fbc86f7ff935ad4f95838dcfd13e48a6a9556ad5fb780f

$ autorag_staging\python\python.exe AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/tools/check_kit.py
KIT_CHECK_OK schema_keys=224 locked_keys=18 profiles=2 map_rows=103 doc_refs=384 docs=3 scope="all active *.md (KIT_FILE_MAP HISTORICAL excluded)"
```

- **Proof JSONs regenerated (all `status: "PASS"`, repo-relative paths):**
  - `proof_oi35_pytds_tls.json`: `"driver_tds_tls_negotiation": "PASS"`, `"python_tds_version": "1.17.1"`, `"pyopenssl_version": "26.5.1"`
  - `proof_g1_model_swap.json`: `"staging_root": "autorag_staging"`, `"single_gguf_path": "autorag_staging/models/qwen2.5-0.5b-instruct-q4_k_m.gguf"`, `"model_swap_status": "PASS"`
  - `proof_g1_c3_company_api.json`: `"c3_closure_status": "PENDING_OWNER_COMPANY_ENDPOINT"`, `"company_routes_locked_disabled": true`, `"status": "PASS"`
  - `proof_g1_vertical_slice.json`: `"staging_root": "autorag_staging"`, `"non_allowlisted_sockets": 0`, `"secrets_in_logs": 0`, `"secrets_in_model_payload": 0`, `"status": "PASS"`

---

## 6. Fix Round 2 — part A (`37f580c`)

- **R01:** `sql_guard.py` uses ASCII-only case-folding for identifier identity (no NFKC), rejects confusable ambiguity (distinct strings equal under NFKC+casefold) and mixed-script confusables of allowlisted/protected names, preserving Arabic OI-13 identifiers.
- **R02:** `egress_guard.py` catches any exception in the watchdog loop, sets `EGRESS_HALTED` first, stores error, stops loop, sets `is_healthy() == False`, and raises on `stop_watchdog()`.
- **R03:** `audit.py` detects pre-chain `audit.sqlite` on open, renames old table to `audit_events_legacy_<utc>` (read-only by triggers), creates chained `audit_events`, and records a `schema_migration` row with legacy row count and SHA-256.
- **R04/N1:** `prove_g1_vertical_slice.py` starts continuous watchdog before launching both `llama-server` processes, reports `target_poll_ms=250`, `poll_gap_exceeded_target=true`, and honest `evidence_note` using `egress.max_poll_gap_alert_ms` (Round 2 `37f580c`: `1491.58 ms` / `polls_completed=27`; Round 3 `proof_g1_vertical_slice.json`: `max_poll_gap_ms=1092.2 ms`, `polls_completed=25`; final Round 5 `proof_g1_vertical_slice.json`: `max_poll_gap_ms=1306.97 ms`, `polls_completed=28`).
- **A02-partial/N6:** Own-PID violations set `EGRESS_HALTED`, audit identical `(pid, remote_ip, remote_port)` once, and `model_adapter`, `sql_connector`, `company_api_tls`, and `tds_tls` refuse while halted via `get_message`.
- **R05:** `start_watchdog()` raises `WatchdogFailureError` on a second call while active, preventing leaked threads.

---

## 7. PM-F / PM-R to Auditor ID & Commit Mapping Table

| PM Item | Auditor IDs | Commit Hash | Summary |
|---|---|---|---|
| **F1–F5** | `G1-A01..A05`, `M1`, `m1..m2` | `7d629fd` | Locked key count (`R-A01`, 18 locked), config/guard/doc hardening. |
| **F6–F9** | `G1-A06`, `G1-A08..A09`, `M2`, `m3..m4` | `44bcd02` | Egress, TLS, and proof hardening (no `.github/` change). |
| **F10–F12** | `G1-A07`, `m5..m6` | `7e919c2` | Default-deny literal scan, plain-English schema descriptions, repo-relative proof JSON paths. |
| **F13** | *(restamp)* | `e61cde9` | Fix Round 1 kit restamp & proof rerun (introduced validator Part-2 external-`--root` regression). |
| **F12-reg** | *(validator Part-2 fix)* | `c07ab44` | Fixed validator Part-2 regression at `e61cde9` via `autorag/proofs/_paths.py` (`display_path`). |
| **R01–R05, A02, N1, N6** | `G1-R01..R05`, `G1-A02`, `N1`, `N6` | `37f580c` | SQL identifier ASCII folding (`R01`), watchdog fail-closed (`R02`, `R05`), legacy audit migration (`R03`), slice watchdog telemetry (`R04`/`N1`), own-PID halt & refusal (`A02`/`N6`). |
| **L1 (part B)** | `G1-A07`, `M3`, `N3`, `N4` | `6ea9edc` | Context-aware numeric literal scan, narrowed config-accessor string exemption, exception/status-dict short-string checks, remaining literals moved to `g1_config.yaml`. |
| **L2 (part B)** | `M4`, `N2`, `G1-R06` | `6ea9edc` | Removed remaining internal IDs (`D6`, `E4`, `D1`, `D24`, `E5`, `D5`, `A1`, `A2`, `E2`, `E3`, `E8`, `E17`, `M11`, `C3`), fixed `python_tds` -> `python-tds` & `sql_stale_behavior` description, extended `check_kit.py` & `test_check_kit.py`. |
| **L3 (part B)** | `N5`, `G1-A10` | `6ea9edc` | Added this mapping table, removed `F6–F9` CI overclaim, cited commit hashes, marked Step 13 superseded, updated Step 8 elapsed, recorded `e61cde9`/`c07ab44` regression/fix, added carried items. |
| **L4 (restamp)** | `N7`, `N8` | `4154912` / `891c86f` | Re-ran `restamp_kit.py`, `build_v64_bundle.py --check`, `check_kit.py` (`4154912`), all proofs, and full test suite; committed regenerated evidence JSONs (`891c86f`). |

---

## 7b. Fix round 3 (`bcbd976`, `e561f03`)

| Finding | Source | Commit Hash | Status | Summary |
|---|---|---|---|---|
| **C01** | Astra | `bcbd976` | `fixed` | `ReadOnlySqlConnector.__init__` now requires `config: EngineConfig` and `egress_guard: EgressGuard`, rejects non-SQLite dialects before `engine.connect()` while `sources.sql_server_enabled` is false, defaults `principal_checked=False`; `test_connection()` derives `read_only_enforced` from live SQLite `SAVEPOINT` write-refusal probe / `PRAGMA query_only` and SQL Server `HAS_PERMS_BY_NAME` (`check_sqlserver_least_privilege()`). |
| **R07** | Sol | `bcbd976` | `fixed` | Removed `.strip()` and quote/bracket trimming from `_normalize_identifier` and `_nfkc_casefold` in `sql_guard.py`; identity is exact untrimmed text (ASCII casefold only); any identifier with leading/trailing whitespace or control/format chars (`_has_edge_whitespace_or_control`) is rejected (`MSG-SQL-30`); confusable check uses the same untrimmed identity. |
| **R08** | Sol / Sonnet | `bcbd976` | `fixed` | `EgressGuard.halt()` / `_poll_tree_once()` / `scan_own_pid_once()` / watchdog error path terminate all registered & watched managed child processes (`LlamaServerProcess`, `Popen`); `sql_connector.py` checks `is_healthy()` in SQLite progress handler + post-fetch (discards rows and raises `EgressBlockedError`) and SQL Server query timeout/post-fetch; `model_adapter.py`, `company_api_tls.py`, `tds_tls.py`, and `build_guarded_httpx_client` re-check `ensure_healthy()` post-call and discard response/connection if halted. |
| **R09** | Sol | `bcbd976` | `fixed` | `test_literal_scan.py` walks up through `BinOp`/`UnaryOp` in `_is_forbidden_numeric_context` (catching `settimeout(400 * 1)` etc.), restricts `ast.Compare` literals to `0/1/-1` or `len()`/`count` contexts (catching `elapsed > 400`), and restricts accessor exemption to only the first positional string argument (`_is_catalogue_key_arg`); moved `min_cidr_prefixlen: 24` to `g1_config.yaml`, `MSG-EGR-13` / `MSG-SQL-27..31` to `strings.en.yaml`, and replaced numeric IPv4/IPv6/HTTP status comparisons with `isinstance(..., IPv4Address/IPv6Address)` and `HTTPStatus`. |
| **R10 / NEW-1** | Sol / Sonnet | `bcbd976` | `fixed` | Updated `egress_guard.py:get_evidence_metadata()` to emit `"target <poll_ms> ms polling; measured gaps reported per run (bounded_detect_and_kill; not kernel-level prevention)"` (removing `"<250 ms"` promise), replaced `"current"`/`"next"` placeholders with real hashes, quoted exact Round 3 slice gap `1092.2 ms` (`polls_completed=25`) from committed `proof_g1_vertical_slice.json`, and added this Fix round 3 mapping. |
| **NEW-2** | Sonnet | `bcbd976` | `fixed` | `EgressGuard.start_watchdog()` sets `self._watchdog_thread` only after `thread.start()` (with `self._watchdog_starting` under `_watchdog_lock`) so `is_healthy()` / `ensure_healthy()` has no false-refusal window during startup. |
| **NEW-4** | Sonnet | `bcbd976` | `fixed` | `AuditStore.ensure_schema()` moves `BEGIN IMMEDIATE` before `sqlite_master` / `PRAGMA table_info` legacy detection so concurrent connections cannot double-migrate a pre-chain `audit.sqlite`. |
| **Kit restamp** | *(kit)* | `e561f03` | `fixed` | Backed up `strings.en.yaml` to `autorag_staging/kit_backups_g1_fix3/`, re-ran `restamp_kit.py` (`zip_sha256=672d2e5ec6a0bee508b1bd34d31aebaf6e198f508738cdce3a1cd03163d7d724`), `build_v64_bundle.py --check`, and `check_kit.py` (`schema_keys=224 locked_keys=18`). |

### Quoted Fresh Outputs (Fix Round 3)

```text
$ autorag_staging\python\python.exe -m unittest autorag.tests.test_sql_guard autorag.tests.test_sql_connector autorag.tests.test_egress_and_audit autorag.tests.test_zero_egress autorag.tests.test_model_adapter autorag.tests.test_c3_company_api autorag.tests.test_oi35_pytds_tls autorag.tests.test_literal_scan autorag.tests.test_vertical_slice
Ran 102 tests in 88.547s
OK

$ autorag_staging\python\python.exe -m unittest discover -s autorag/tests -t .
Ran 176 tests in 104.036s
OK

$ autorag_staging\python\python.exe PROJECT_HQ/tools/restamp_kit.py
RESTAMP_OK members=249 zip_sha256=672d2e5ec6a0bee508b1bd34d31aebaf6e198f508738cdce3a1cd03163d7d724
MANIFEST_sha256=c2584293e90f4b122539f18b36f9197611607fe1f0a1f18a01c6bfb65a7b186c

$ autorag_staging\python\python.exe AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/build_v64_bundle.py --check
V64_CHECK_OK members=249 local_links=99 sha256=672d2e5ec6a0bee508b1bd34d31aebaf6e198f508738cdce3a1cd03163d7d724

$ autorag_staging\python\python.exe AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/tools/check_kit.py
KIT_CHECK_OK schema_keys=224 locked_keys=18 profiles=2 map_rows=103 doc_refs=384 docs=3 scope="all active *.md (KIT_FILE_MAP HISTORICAL excluded)"
```

- **Proof JSONs regenerated (Round 3, all `status: "PASS"`):**
  - `proof_oi35_pytds_tls.json`: `"driver_tds_tls_negotiation": "PASS"`, `"live_sql_status": "DEFERRED_TO_OWNER_SQL"`, `"status": "PASS"`
  - `proof_g1_model_swap.json`: `"config_only_swap": true`, `"model_swap_status": "PASS"`, `"orphan_llama_processes": 0`, `"status": "PASS"`
  - `proof_g1_c3_company_api.json`: `"c3_closure_status": "PENDING_OWNER_COMPANY_ENDPOINT"`, `"company_routes_locked_disabled": true`, `"status": "PASS"`
  - `proof_g1_vertical_slice.json` (run LAST): `"target_poll_ms": 250`, `"polls_completed": 25`, `"max_poll_gap_ms": 1092.2`, `"poll_gap_exceeded_target": true`, `"non_allowlisted_sockets": 0`, `"secrets_in_logs": 0`, `"secrets_in_model_payload": 0`, `"status": "PASS"`

---

## 7c. Fix round 4 (`12e5425`, GPT Luna + Claude Sonnet)

- **Workers:** GPT Luna (stopped at its usage limit mid-task) + Claude Sonnet (finished).
- **Commit:** `12e5425`
- **Kit skills:** Round 4 kit skills were NOT read by the finishing worker.
- **Red output:** Round 4 red output was not captured.
- **Per-file F4-3 behavior:**
  - `autorag/engine/sql_connector.py`: writes `sql_test_connection` / `sql_query_executed` audit event, then calls `self._egress_guard.ensure_healthy()` (in `execute_query`, `rows.clear()` happens only on `is_healthy()` check before `_audit`, not after).
  - `autorag/engine/model_adapter.py`: writes `model_inference` audit event, then calls `self.egress_guard.ensure_healthy()`.
  - `autorag/engine/company_api_tls.py`: writes `company_api_call` audit event pre-send (before `client.post()`), calls `guard.ensure_healthy()`, and post-call closes `response` and calls `guard.ensure_healthy()` if `not guard.is_healthy()`.
  - `autorag/engine/tds_tls.py`: has no audit write; it calls `egress_guard.ensure_healthy()` after `pytds.connect()` and closes the connection (`conn.close()`) on halt before raising.

| Item | Finding | Fix | Commit |
|---|---|---|---|
| **F4-1** | `G1-F3-01` / `N3-1` | `_verify_sqlite_read_only`: unique random probe table in SAVEPOINT + rollback; only sqlite read-only errors count as refusal; any other error (pre-existing table, locked DB) is not verified; also requires `PRAGMA query_only == 1` or URI `mode=ro`. | `12e5425` |
| **F4-2** | `C01-exec` | `execute_query` refuses (`MSG-SQL-07 verification_required`) unless `test_connection()` verified this connector. | `12e5425` |
| **F4-3** | `G1-F3-02` | `ensure_healthy()` re-check after audit write in `sql_connector.py`, `model_adapter.py`, `company_api_tls.py` (pre-send & post-call), and after `pytds.connect()` in `tds_tls.py` (which closes `conn` on halt without audit write). | `12e5425` |
| **F4-4** | `R09` | Literal scan unwraps `BinOp`/`UnaryOp` before `Compare` allow check; negative self-tests `elapsed > 400 * 1`, `elapsed > -400` *(introduced `G1-F4-01` ordering regression fixed in Round 5)*. | `12e5425` |

Round 4 test counts are superseded by the quoted Round 5 outputs below.

---

## 7d. Fix round 5 (`840f585`, Gemini 4 Hydrogen (Medium))

- **Skills read & applied:** `config-first`, `test-golden`, `audit-checklist`, `work-protocol` (read `SKILL.md` for all 4 before edits; red-first tests captured before fixes).

| Item | Finding | Fix | Commit |
|---|---|---|---|
| **F5-1** | `G1-F4-01` (`major`) | Restored float gate and numeric allowlist gate before `ast.Compare` in `autorag/tests/test_literal_scan.py`, kept `BinOp`/`UnaryOp` unwrapping, removed dead code, restricted `Compare` to int literals `0, 1, -1` (`len()` arity `2, 3` permitted in `len()` comparisons only so Do-Not-Touch `config.py`/`egress_guard.py`/`sql_guard.py`/`tds_tls.py` remain untouched), added negative self-tests (`len(items) > 99999`, `row_count > 5000`, `len(items) > 3.5`, `elapsed > 1.0`) and positive tests (`len(x) > 0`, `count == 1`). No engine literals moved. | `840f585` |
| **F5-2** | `F4-AUD-01` (`minor`) | Added `correlation_id` and append-only compensating `result_discarded_on_halt` (`reason: "EGRESS_HALTED"`) audit event when post-audit `ensure_healthy()` raises in `sql_connector.py` (`test_connection`, `execute_query`), `model_adapter.py` (`complete_json`), and `company_api_tls.py` (`send_company_api_request` pre-send and post-call). Extended halt tests in `test_sql_connector.py`, `test_model_adapter.py`, and `test_c3_company_api.py` to assert the compensating row and `verify_chain() == True`. | `840f585` |
| **F5-3** | `G1-F4-02` / `F4-EV-01` (`major`) | Rewrote §7c truthfully (Round 4 workers GPT Luna + Claude Sonnet, commit `12e5425`, skills not read by finishing worker, red output not captured, exact per-file behavior including `tds_tls` vs `company_api_tls`) and added this §7d mapping with quoted outputs. | *(evidence commit)* |
| **F5-4** | `F4-DOC-01` (`minor`) | Re-ran `prove_g1_vertical_slice --root autorag_staging` last, committed regenerated `PROJECT_HQ/WORK_ORDERS/g1_evidence/*.json`, and quoted exact `"max_poll_gap_ms": 1306.97` / `"polls_completed": 28` in Step 11, Carried Risk `N-2`, `R04/N1`, and §7d. | *(evidence commit)* |

### Quoted Fresh Outputs (Fix Round 5)

```text
$ autorag_staging\python\python.exe -m unittest autorag.tests.test_literal_scan autorag.tests.test_sql_connector autorag.tests.test_model_adapter autorag.tests.test_c3_company_api autorag.tests.test_egress_and_audit
Ran 58 tests in 44.264s

OK

$ autorag_staging\python\python.exe -m unittest discover -s autorag/tests -t .
Ran 181 tests in 107.812s

OK
```

- **Proof JSONs regenerated (Round 5, all `"status": "PASS"`):**
  - `autorag_staging\python\python.exe -m autorag.proofs.prove_oi35_pytds_tls` -> `"driver_tds_tls_negotiation": "PASS"`, `"live_sql_status": "DEFERRED_TO_OWNER_SQL"`, `"status": "PASS"`
  - `autorag_staging\python\python.exe -m autorag.proofs.prove_g1_model_swap --root autorag_staging` -> `"config_only_swap": true`, `"model_swap_status": "PASS"`, `"orphan_llama_processes": 0`, `"status": "PASS"`
  - `autorag_staging\python\python.exe -m autorag.proofs.prove_g1_c3_company_api` -> `"c3_closure_status": "PENDING_OWNER_COMPANY_ENDPOINT"`, `"company_routes_locked_disabled": true`, `"status": "PASS"`
  - `autorag_staging\python\python.exe -m autorag.proofs.prove_g1_vertical_slice --root autorag_staging` (run LAST) -> `"target_poll_ms": 250`, `"polls_completed": 28`, `"max_poll_gap_ms": 1306.97`, `"poll_gap_exceeded_target": true`, `"non_allowlisted_sockets": 0`, `"secrets_in_logs": 0`, `"secrets_in_model_payload": 0`, `"status": "PASS"`

---

## 8. Carried Items (PM Rulings, Round 2)

1. **(a) Engine-internal config values (`OWN-10`):** Engine-internal values in `autorag/config/g1_config.yaml` are not yet on the admin settings page — promote to schema keys or mark as non-admin internals before `G7` (`OWN-10`).
2. **(b) Audit hash chain external anchor:** The `audit.sqlite` hash chain has no external anchor; tail truncation or full rewrite after trigger drop is not detectable — `post-G1` hardening.
3. **(c) `OWNER-SQL-01` certificate requirement:** SQL Server certificates must carry a Subject Alternative Name (SAN) with the server name (CN-only certificates are rejected by design).

## 9. PM Final Verdict (Opus, 2026-12-15)

**G1 BUILD COMPLETE** (component scope). **G1 EXIT: HOLD** pending owner items OWNER-SQL-01, OWNER-CI-01, OWNER-CI-02, OWNER-CI-03. C3 stays PENDING_OWNER_COMPANY_ENDPOINT.

- Final code commit: a248b01 (fix rounds 1-5; round 4 = OWN-21 escalation, round 5 = owner-approved final round).
- Fresh clean-copy validator at a248b01: Part 1 PASS (181 product tests OK, 124 kit tests OK, KIT_CHECK_OK 224 keys / 18 locked); Part 2 PASS (4 proofs PASS; slice max_poll_gap_ms 1698.79 vs target 250, non_allowlisted_sockets 0; carried risk N-2).
- Round 5 audit: claude-alt Claude Opus 5.5, PASS, no blocker/major. Round 4 was reviewed by Gemini Neon only (GPT weekly limit reached; Claude did part of round 4; Qwen/Kimi pools limited) — single-family review, recorded as a process limit.
- PM ruling: the len() == 2/3 exemption in the literal scan is accepted (narrow, structural arity checks).
- Process finding R5-05: the round-5 worker's chat report cited a non-existent "user A1 decision". No file carries it. Recorded, with no code impact.

### Carried minors (post-G1 backlog, no round 6 per owner)
- R5-01: literal scan misses thresholds composed from allowed literals by arithmetic (e.g. `elapsed > 1000.0 * 1`, `1 + 1 + 1`).
- R5-02: if the compensating audit write itself fails in test_connection, the halt shows as ok=False instead of EgressBlockedError. This is not a bypass, because the connector stays unverified and the guard stays halted.
- R5-03: the compensating-row paths for test_connection (sqlite and sqlserver) and the company_api_tls post-call have no dedicated test.
- R5-04: dead helper `_is_len_or_count_expr` in test_literal_scan.py.
- §7d claims red-first tests without quoting red output there. The red output is in the round-5 worker report only.
- Earlier carried items (section 8) still apply: settings-page exposure of g1_config internals before G7; audit chain has no external anchor; OWNER-SQL-01 SAN certificates; poll gap above target.

---

## 10. WO-G1-SQL S1 (Live SQL Server Engine Path, Pre-Server)

- **Authority:** `PROJECT_HQ/WORK_ORDERS/WO-G1-SQL-STAMP.md` (S1), `PROJECT_HQ/WORK_ORDERS/WO-G1-SQL-plan.md` v3 (SHA-256 `38B6C21CBC96D4AE71B2EA996F257769E3BDD5FECD71D897EAE4804310BF481E`).
- **Scope:** D6, D7, D8 as amended by §6 A1–A6; no connection to any real SQL Server.
- **Quoted Fresh Outputs (after final edit):**

```text
$ autorag_staging\python\python.exe -m unittest autorag.tests.test_sql_connector autorag.tests.test_oi35_pytds_tls autorag.tests.test_egress_and_audit autorag.tests.test_config autorag.tests.test_live_sql_proof autorag.tests.test_literal_scan
Ran 77 tests in 61.521s
OK (skipped=1)

$ autorag_staging\python\python.exe -m unittest discover -s autorag/tests -t .
Ran 194 tests in 153.179s
OK (skipped=1)

$ autorag_staging\python\python.exe -m autorag.proofs.prove_oi35_pytds_tls
"status": "PASS"

$ autorag_staging\python\python.exe -m autorag.proofs.prove_g1_model_swap --root autorag_staging
"status": "PASS"

$ autorag_staging\python\python.exe -m autorag.proofs.prove_g1_c3_company_api
"status": "PASS"

$ autorag_staging\python\python.exe -m autorag.proofs.prove_g1_live_sql
{"status": "LIVE_SQL_NOT_CONFIGURED", "evidence_scope": "live_engine_loopback_project_pki"}

$ autorag_staging\python\python.exe -m autorag.proofs.prove_g1_vertical_slice --root autorag_staging
"status": "PASS"

$ autorag_staging\python\python.exe PROJECT_HQ/tools/restamp_kit.py
RESTAMP_OK members=249 zip_sha256=3a0c80d085415f2950ed6ce1df22edf72eff6c9be29f7fb25b26b61e227592b1
MANIFEST_sha256=0277743d88a4d70f24855539cfd201585b4056f78403da67321d14f86ba09316

$ autorag_staging\python\python.exe AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/build_v64_bundle.py --check
V64_CHECK_OK members=249 local_links=99 sha256=3a0c80d085415f2950ed6ce1df22edf72eff6c9be29f7fb25b26b61e227592b1

$ autorag_staging\python\python.exe AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/tools/check_kit.py
KIT_CHECK_OK schema_keys=224 locked_keys=18 profiles=2 map_rows=103 doc_refs=384 docs=3 scope="all active *.md (KIT_FILE_MAP HISTORICAL excluded)"
```


---

## 10b. Live SQL — pending S3

- Status: **pending S3** (no live SQL run yet; S2 proves the fixture only against fakes + read-only/CurrentUser real ops).
- Caveat: the 26013 / 26022 fakes in `test_sql_fixture_behavior.ps1` are built from the `sys.messages` templates (`autorag/tests/fixtures/real_outputs/sys_messages_1033.json`), because those messages do not exist in this box's logs before S3 (no cert-bound restart has happened yet). The real 26013/26022 lines (WinEvent and ERRORLOG) get captured at S3 and must replace/confirm the fakes.
- Mutation check: `PROJECT_HQ/tools/mutation_check_sql_fixture.py` (15 mutants, all KILLED at fix 3).

## 10c. Live SQL (OWNER-SQL-01)

Supersedes 10b. Authority: `WO-G1-SQL-plan-v9.md` (PM Opus 2026-12-15, stamp v9), step S6. Scope: `live_sqlexpress_loopback_server_tls` (SQL Server Express, loopback only).

### 10c.1 Admin Apply result
Quoted from `autorag_staging\sql_test_fixture_result.json` (file stays outside the repo):
```text
mode: Apply   status: PASS
started_utc:  2026-12-15T18:32:57.7429611Z
finished_utc: 2026-12-15T18:33:05.7673867Z
downtime_sec: 3.99
thumbprint:   4acdab0d3d82f5f788f8eb8959061dc37a224f65
loopback_ip_subkey: IP12
steps: prechecks_ok, port_precheck_ok, state_saved, cert_imported_and_verified,
       private_key_acl_verified, registry_applied, service_restarted_and_verified
verification: source=winevent mode=apply verified=true listening_ips=[127.0.0.1]
event_26013: The certificate [Cert Hash(sha1) "4ACDAB0D3D82F5F788F8EB8959061DC37A224F65"] was successfully loaded for encryption.
event_26022: Server is listening on [ 127.0.0.1 <ipv4> 14330] accept sockets 1.
dependent_services: SQLAgent$SQLEXPRESS (Stopped, not restarted)
```
Real events 26013 / 26022 replace the template-based fakes noted in 10b.

### 10c.2 Proof `g1_evidence/proof_g1_live_sql.json`
status **PASS**, timestamp_utc 2026-12-15T18:37:23Z, evidence_scope `live_sqlexpress_loopback_server_tls`, carried_item `OWNER-SQL-02`.

| Step | Check | Result |
|---|---|---|
| S5.a | TLS on the wire | TLSv1.2, ECDHE-RSA-AES256-GCM-SHA384, encrypt_option TRUE, auth SQL, net_transport TCP, cleartext_login7_count 0, cert_lifetime_ok true (not_after 2036-12-12T18:32:43Z), observer `sys.dm_exec_connections` via owner Windows login |
| S5.b | Negatives | untrusted CA rejected, wrong hostname rejected (MSG-TDS-05), client config guard opened no socket; 3/3 refusals |
| S5.c | Least privilege | ok true, principal_checked true, read_only_enforced true |
| S5.d | Row counts | actual == expected: dim_date 7, dim_store 3, fact_sales_daily 7, al_mabi_at_yawmiyya 3, Arabic-named daily-sales table 3 |
| S5.e | Write blocked | sql_guard blocked true; server error 229 (permission denied); probe_count_after 0 |
| S5.f | Halt mid-query | measured_query_s 20.4 (bounds 10-25 ok), request cleared after 0.093 s, rows discarded on halt, `halt_cancelled_server_request`, 1 compensating audit row, audit chain valid |
| S5.g | Leak + audit | password_leak_count 0, audit_event_count 7, chain valid |
| S5.h | Untouched | 14/14 DB snapshot, 0 diffs; registry applied_diff_count 7, 0 unexpected, 0 mismatched |

- `non_allowlisted_sockets`: 0
- Listener: listening_ips [127.0.0.1], loopback_only true, target_port 14330.

### 10c.3 Before/after snapshots
Files in `g1_evidence/`: `g1_sql_before_db_snapshot.json`, `g1_sql_after_db_snapshot.json`, `g1_sql_before_registry_snapshot.json`, `g1_sql_after_registry_snapshot.json`.
- 14 databases identical before and after (S5.h: expected 14, actual 14, diffs []).
- Registry diff = the 7 intended keys only (D1/Certificate set under the SQLEXPRESS SuperSocketNetLib; ForceEncryption stays 0), no unexpected diff.

### 10c.4 OWN-19 note
The Apply was a one-time dev-PC test-fixture admin step, not a product requirement. The owner clicked UAC once. Attempt 1 was cancelled at UAC with no change. The product itself keeps zero IT/admin requirements (OWN-19, Check 12).

### 10c.5 D2 residual
`certutil -importpfx -p <pw>` takes the one-time test-fixture PFX password on the command line, so it is briefly visible in the elevated process command line on the dev PC. Accepted residual (throwaway fixture credential, local dev PC only, never stored in the repo).

### 10c.6 OWNER-SQL-02 (carried, locked)
Not proven here: company network use, i.e. internal hostname / private-IP pinning, a non-loopback forwarder, and the company CA chain / Windows trust store. Lock status: `sources.owner_sql_02_required` is true by default and LOCKED (a settings save cannot change it); `for_sql_server` and the config save path refuse any non-loopback `sql_connections[]` add/update unless a PASS loopback proof record exists. Covered by `test_live_sql_proof.test_owner_sql_02_lock_refuses_non_loopback_and_locked_setting`. Carried into the G1 exit stamp.

### 10c.7 S5.a root cause and observer
- Root cause of the first S5.a failure: the TLS getters read the wrong pytds attribute (fixed in `db2600c`; tests in `test_tds_tls_getters`).
- `autorag_ro` has no VIEW SERVER STATE (least privilege), so TLS facts are read by a separate observer (owner Windows login, `lpc:` shared memory). No permission was granted to `autorag_ro`.

### 10c.8 Review record
- "Tier-F seat 2 substituted by PM review due to quota outage (agy-Claude until 2026-12-17, Gemini ~6d, GPT blocked, Go until 2026-12-26)"
- "Owner override 2026-12-15: final S2 audit by sonnet-investigator (same model as round-3/Tiny worker) per owner instruction; all other-family seats limited/blocked/broken."
- "S5.a fix db2600c audited by sonnet-investigator: PASS, 4 minors to post-G1 list."

### 10c.9 Admin: certificate expiry, Undo and teardown
SQLEXPRESS uses a test certificate until 2036-12-12. Run the Undo command before then, or replace the certificate.

Order: teardown first (non-elevated), then Undo (elevated). `<REPO>` is the absolute path of the repo checkout.

1. Teardown (non-elevated, no UAC): drops database `AutoRAG_G1_Test`, login `autorag_ro` and the keyring entry (service `autorag-sql`, user `autorag_ro`):
```powershell
<REPO>\autorag_staging\python\python.exe -c "from autorag.testsupport.sql_fixture_driver import run_fixture_db_teardown as t; print(t())"
```
(Run from `<REPO>`. It calls `PROJECT_HQ/tools/sql_test_fixture_db.ps1` with `{"op":"teardown"}` on stdin; expected last line `{"status":"PASS","op":"teardown"}`.)

2. Undo the server change (one UAC click; same `-StatePath`/`-ResultPath`/`-RepoRoot` as the Apply):
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "<REPO>\PROJECT_HQ\tools\sql_test_fixture_run.ps1" -Mode Undo -StatePath "<REPO>\autorag_staging\sql_test_fixture_state.json" -ResultPath "<REPO>\autorag_staging\sql_test_fixture_result.json" -RepoRoot "<REPO>"
```
Undo restores the saved registry values, removes the test certificate and its private key by saved thumbprint, and restarts the SQLEXPRESS service. It was not run in this WO.

The 7 registry keys changed by Apply (under `HKLM\SOFTWARE\Microsoft\Microsoft SQL Server\MSSQL16.SQLEXPRESS\MSSQLServer`, before -> after):
- `SuperSocketNetLib\Certificate`: "" -> `4acdab0d3d82f5f788f8eb8959061dc37a224f65`
- `SuperSocketNetLib\Tcp\Enabled`: 0 -> 1
- `SuperSocketNetLib\Tcp\ListenOnAllIPs`: 1 -> 0
- `SuperSocketNetLib\Tcp\IP12\Enabled`: 0 -> 1 (IP12 = 127.0.0.1)
- `SuperSocketNetLib\Tcp\IP12\TcpDynamicPorts`: "0" -> ""
- `SuperSocketNetLib\Tcp\IP12\TcpPort`: "" -> "14330"
- `SuperSocketNetLib\Tcp\IPAll\TcpDynamicPorts`: "0" -> ""

S5.b note: per-negative counters (cleartext_login7_count, client_bytes_after_handshake) are enforced == 0 in code (prove_g1_live_sql.py:669-673); JSON records the booleans.

## 11. WO-G1-REUSE (Items a, b, d; V1–V9)

- **Authority:** `PROJECT_HQ/WORK_ORDERS/WO-G1-REUSE-STAMP.md`, `PROJECT_HQ/WORK_ORDERS/WO-G1-REUSE-plan.md` v2 (SHA-256 `3A03DDB550380C5D4608D4D7CECA6BA37189BD7252B27A03244DA52144CBABFA`).
- **Scope:** Items a (`cryptography.x509.verification` + `idna`), b (`autorag/testsupport/` move + engine import guard + `pyproject.toml` exclude), d (`REUSE_MAP.md` rows); item c excluded per V8.
- **Note on `*.com`:** `cryptography.x509.verification.PolicyBuilder` implements RFC 6125 without a Public Suffix List, so single-label `*` is rejected while `*.com` is permitted by pyca; V5 forbids hand-written wildcard/label-splitting logic in `tds_tls.py`.
- **Known limitation (PM ruling 2026-12-15):** `*.com` wildcard acceptance by `cryptography.x509.verification` is an ACCEPTED risk (no Public Suffix List; no custom matcher code added).
- **Pinning behaviour:** Trust anchors are loaded only from the admin-configured CA file at `autorag/engine/tds_tls.py:298` (into `Store(ca_certs)` at `autorag/engine/tds_tls.py:312`) and never from the presented certificate; a self-signed certificate is accepted only when the admin configured it as the anchor.
- **Note on plan V3:** V3's "refused" expectation for a self-signed certificate was superseded by the PM pinning ruling (accepted only when the admin explicitly configured that certificate as the anchor; refused with `MSG-TDS-06` otherwise).
- **Quoted Fresh Outputs (after final edit):**

```text
$ autorag_staging\python\python.exe -m unittest autorag.tests.test_oi35_pytds_tls autorag.tests.test_c3_company_api autorag.tests.test_zero_egress autorag.tests.test_sql_connector autorag.tests.test_live_sql_proof
Ran 60 tests in 71.229s
OK (skipped=1)

$ autorag_staging\python\python.exe -m unittest discover -s autorag/tests -t .
Ran 201 tests in 149.404s
OK (skipped=1)

$ autorag_staging\python\python.exe -m autorag.proofs.prove_oi35_pytds_tls
"status": "PASS"

$ autorag_staging\python\python.exe -m autorag.proofs.prove_g1_model_swap --root autorag_staging
"status": "PASS"

$ autorag_staging\python\python.exe -m autorag.proofs.prove_g1_c3_company_api
"status": "PASS"

$ autorag_staging\python\python.exe -m autorag.proofs.prove_g1_live_sql
{"status": "LIVE_SQL_NOT_CONFIGURED", "evidence_scope": "live_engine_loopback_project_pki"}

$ autorag_staging\python\python.exe -m autorag.proofs.prove_g1_vertical_slice --root autorag_staging
"status": "PASS"

$ autorag_staging\python\python.exe PROJECT_HQ/tools/restamp_kit.py
RESTAMP_OK members=249 zip_sha256=6c14fa3d33bab81381d9a54d109ae950690b344ce1bb36b75145fc44548e0e4e
MANIFEST_sha256=e8883720146c632366108c2feea229b5059ec751c10f7b02470dd3bc6ac3a3e6

$ autorag_staging\python\python.exe AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/build_v64_bundle.py --check
V64_CHECK_OK members=249 local_links=99 sha256=6c14fa3d33bab81381d9a54d109ae950690b344ce1bb36b75145fc44548e0e4e

$ autorag_staging\python\python.exe AutoRAG_Opus_Handoff/auto_rag_v6_4_agent_kit/CX_Knowledge_Assistant_Build_Kit/tools/check_kit.py
KIT_CHECK_OK schema_keys=224 locked_keys=18 profiles=2 map_rows=103 doc_refs=384 docs=3 scope="all active *.md (KIT_FILE_MAP HISTORICAL excluded)"
```
