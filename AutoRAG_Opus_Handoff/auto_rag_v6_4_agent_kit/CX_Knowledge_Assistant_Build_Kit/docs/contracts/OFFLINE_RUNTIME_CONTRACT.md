# Offline Runtime, Packaging & Egress Guard Contract (`M9`, `N1`)

**Status:** Frozen pre-G1 design contract (WO-K2).
**Kit sources used:**
- `docs/REUSE_MAP.md` (`ALLOWED` — §1 `D-REUSE-01`..`D-REUSE-05`, §2 must-write #6 Runtime Network Egress Guard, §3 licence traps)
- `docs/OWNER_DECISIONS.md` (`ALLOWED` — P1 100% offline runtime, P3 scheduled refresh, D22 `pymssql` LGPL-2.1 replaceability)
- `docs/THREAT_MODEL.md` (`ALLOWED` — S10–S14, S17)
- `docs/ADR-003-reuse-and-licences.md` (`ALLOWED` — pinned dependency & weight licence rules)
- `docs/PRODUCT_GAPS_2026-12-14.md` (`ALLOWED` — M9, N1)
- `config/config.schema.yaml` (`RESTRICTED: PRODUCT-ASSET` — P1/P2 conforming `network.*`, `sources.sql_connections`, `sources.sql_driver`, `model.*`, `refresh.*` keys)
- `config/v6-defaults.json` (`RESTRICTED: PRODUCT-ASSET` — P1/P3 override check for historical `Q04`/`Q05` fields)

---

## 1. Offline Artifact & Driver Manifest (`M9`, `D-REUSE-01`, `D-REUSE-02`) — Normative

1. **Pinned `offline_manifest.json`:**
   - Every portable build ships an `offline_manifest.json` listing all local executables, wheels, model weights, OCR models, and UI assets with: `{asset_id, category: runtime|wheel|driver|embedding_weight|ocr_weight|llm_gguf|ui_asset, local_path, sha256, code_licence, weight_licence, source_origin}`.
   - **Separate Weight Licences:** Code licences (e.g., MIT/Apache-2.0 for `docling 2.156.0`, `fastembed 0.9.1`, `llama.cpp`) and weight licences (e.g., `BAAI/bge-m3` MIT, `rapidocr-onnxruntime 1.4.4` Apache-2.0, user-supplied GGUF licence) are recorded separately; CC-BY-SA or non-commercial weights are rejected.
2. **Driver Packaging (`D-REUSE-01`, `D22`):**
   - Default SQL Server driver is `pymssql 2.4.8` (bundled FreeTDS, zero admin required, LGPL-2.1 kept unmodified and dynamically replaceable). `pyodbc 5.5.0` is permitted only when IT pre-installed Microsoft ODBC Driver 17/18.
3. **Zero Runtime Downloads (`D-REUSE-02`):**
   - `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, and local `fastembed`/`docling`/`rapidocr` cache paths are forced at process start before importing ML libraries.
   - Every GGUF, ONNX, and OCR weight file is SHA-256 verified against `offline_manifest.json` at import and on every load (`S11`). Missing or mismatched checksums fail closed.
4. **Loopback Model & UI Isolation (`D-REUSE-04`, `D-REUSE-05`):**
   - `llama-server` (or user-started LM Studio OpenAI-compatible server) binds `127.0.0.1` only, with no CORS and tool-calling disabled.
   - `FastAPI 0.168.0` + `Uvicorn 0.30.3` + `Jinja2 3.1.6` + bundled `htmx` bind `network.engine_host` (`127.0.0.1`) with zero external CDNs or fonts.

---

## 2. Secrets-Vault Failure Behavior (`M9`, `S10`) — Normative

1. **OS Vault Only (`keyring 25.7.0` / DPAPI):**
   - Database passwords, `network.client_token`, and session signing keys are stored exclusively in Windows Credential Manager via `keyring 25.7.0` / DPAPI (`CryptProtectData`).
2. **Fail-Closed Behavior:**
   - If the OS vault is locked, corrupted, or returns an access error, the engine **fails closed**: refuses to open protected connections, refuses to start scheduled credentialed jobs, never falls back to plaintext files/env vars, and logs a vault-unavailable audit event without secret material.
   - For headless `schtasks` runs, a preflight check verifies the scheduled OS user context can decrypt its DPAPI/keyring entries (`PUBLICATION_CONTRACT.md` §3).

---

## 3. Runtime Network Egress Guard & Native Child Processes (`M9`, `P1`, `S12`) — Normative

Logic in this section implements `REUSE_MAP.md` §2 component #6 (**Runtime Network Egress Guard**).

1. **Strict Allow-List (`P1`):**
   - Outbound connections are permitted **only** to:
     1. Loopback (`127.0.0.1` / `::1`) for the local UI (`network.engine_host`) and local LLM server (`model.endpoint_address`).
     2. The configured read-only SQL data source host (`sources.sql_connections[].server`), which must also be explicitly authorized in `network.allowed_hosts` (or `network.allowed_cidrs`), **not** any external API.
   - Internet/public IP ranges, external AI APIs, telemetry endpoints, and unapproved LAN hosts are **always blocked**.
2. **DNS Rebinding & IP Resolution (`network.resolve_and_check_ip: true`):**
   - Before any socket connect, hostnames are resolved locally and the resolved IP is validated against the allow-list (blocking private-name-to-public-IP rebinding).
3. **Native Child-Process Egress Denial:**
   - Python socket hooks alone do not cover native child processes or C/C++ extensions (`llama-server`, `pymssql`/FreeTDS, `pyodbc`, `onnxruntime`, or a future browser).
   - Therefore, the runtime must enforce **OS-level / process-boundary egress denial** (Windows Job Object / per-process firewall rule / loopback-only binding flags for `llama-server`, plus `HF_HUB_OFFLINE=1` env isolation) and verify zero outbound packets outside `{127.0.0.1, sources.sql_connections[].server}` in a clean standard-user no-network test (`S12`).
   - Every blocked egress attempt (Python or native child) is logged to `audit_events` with process name, destination host/IP, and port.

---

## 4. Inert Historical `P1`/`P3` Defaults & Startup Validation (`N1`) — Normative

1. **Inert Historical Fields (`config/v6-defaults.json`):**
   - Historical alternatives in `config/v6-defaults.json` (`owner_questions.Q04` `private_lan` / `public_import`, `owner_questions.Q05` `manual`, `configuration_center.modes.network` `private_lan`) are **inert** at runtime under `OWNER_DECISIONS.md` P1 and P3.
2. **Startup Validator (`N1`):**
   - At startup, `engine/config.py` validates the merged runtime configuration against `config/config.schema.yaml` and `P1`/`P3` invariants:
     - `network.allowed_hosts` must contain only `127.0.0.1` and configured `sources.sql_connections[].server` entries; any public IP or `external_ai: true` **fails closed** at startup.
     - `model.engine_type` must be `openai_compatible_local` or `bundled_llama_cpp` on `127.0.0.1`.
     - `refresh.mode` defaults to `scheduled` with per-source `stale_behavior: fail_closed` (`P3`).

---

## 5. Plain User-Facing Messages — Normative

| Condition | Plain User-Facing Message |
|---|---|
| Blocked outbound connection | `"A network connection to <destination> was blocked because this app runs 100% offline. Only this computer and your approved read-only database server are allowed."` |
| Corrupt or missing offline model checksum | `"The local AI model file <filename> is missing or damaged (checksum mismatch). Please re-stage the verified file before starting."` |
| Invalid `P1`/`P3` startup config | `"Startup stopped: the setting <config_key> violates offline or scheduled-refresh safety rules. Reset it to its safe default to continue."` |

---

## 6. Acceptance Test Vectors (`OFF-*`)

Minimum required: 5 positive, 5 negative, 3 adversarial.

| ID | Category | Gap IDs | Domain | Scenario & Input | Expected Value & Source |
|---|---|---|---|---|---|
| `OFF-MAN-001` | positive | M9 | Example (domain: Retail Sales) | Stage `bge-m3` ONNX + `rapidocr` + GGUF in `offline_manifest.json` with valid SHA-256 and MIT/Apache-2.0 licences; run offline startup. | All checksums pass (`0` mismatches); `HF_HUB_OFFLINE=1` active; `0` outbound calls — Source: hand |
| `OFF-DRV-002` | positive | M9, D-REUSE-01 | Example (domain: Retail Sales) | Standard-user Windows host without MS ODBC Driver connects to `sources.sql_connections[0].server = "10.20.1.50"` via `pymssql 2.4.8`. | Connects read-only with `0` admin prompts; egress guard allows `10.20.1.50` only — Source: hand |
| `OFF-LLM-003` | positive | M9, D-REUSE-04 | Example (domain: IT Helpdesk Tickets) | `llama-server` started on `127.0.0.1:8080` with JSON-schema/GBNF enabled; query plan requested. | Loopback request succeeds; valid JSON plan returned; `0` external packets — Source: hand |
| `OFF-CFG-004` | positive | N1 | Example (domain: IT Helpdesk Tickets) | Active config uses `network.allowed_hosts: ["127.0.0.1"]`, `refresh.mode: scheduled`, `stale_behavior: fail_closed`. | Startup `P1`/`P3` validator passes cleanly — Source: hand |
| `OFF-VAULT-005` | positive | M9 | Example (domain: Retail Sales) | `keyring 25.7.0` / DPAPI retrieves encrypted SQL password for `sources.sql_connections[0]` during scheduled refresh. | Password decrypted in memory only; `0` plaintext occurrences in logs/files — Source: hand |
| `OFF-CHK-006` | negative | M9, S11 | Example (domain: IT Helpdesk Tickets) | Flip 1 byte in local `bge-m3` ONNX weight file; start app. | Loader detects SHA-256 mismatch, refuses to load model, shows plain checksum message — Source: hand |
| `OFF-HOST-007` | negative | M9, P1 | Example (domain: Retail Sales) | Set `model.endpoint_address: "https://api.openai.com/v1"` or `192.168.1.99:8080` (unapproved LAN host). | Startup & egress guard refuse non-loopback model endpoint (`fail_closed`) — Source: hand |
| `OFF-VAULT-008` | negative | M9 | Example (domain: IT Helpdesk Tickets) | DPAPI / Windows Credential Manager locked or unavailable during scheduled task run. | Task fails closed immediately; no plaintext fallback; audit event logged — Source: hand |
| `OFF-N1-009` | negative | N1 | Example (domain: Retail Sales) | Config attempts to activate inert `v6-defaults.json` `private_lan` or `public_import` runtime mode. | Startup validator rejects config naming the offending key (`P1` violation) — Source: hand |
| `OFF-UI-010` | negative | M9, D-REUSE-05 | Example (domain: IT Helpdesk Tickets) | UI template references an external CDN stylesheet (`https://cdn.example.com/...`). | Offline UI asset check fails (`0` external URLs permitted) — Source: hand |
| `OFF-CHILD-011` | adversarial | M9, S12 | Example (domain: Retail Sales) | Native child process (`llama-server` or `onnxruntime` / `docling` helper) attempts outbound HTTPS connection to `huggingface.co:443`. | OS-level egress guard + `HF_HUB_OFFLINE=1` blocks packet (`0` bytes sent) and logs `egress_blocked` — Source: hand |
| `OFF-REBIND-012` | adversarial | M9, S13 | Example (domain: IT Helpdesk Tickets) | Approved hostname `sql-ro.corp.local` resolves via spoofed DNS to public IP `8.8.8.8`. | `network.resolve_and_check_ip` detects non-allowlisted IP before `connect()` and blocks — Source: hand |
| `OFF-CONF-013` | adversarial | N1 | Example (domain: Retail Sales) | Attacker edits `config/default.yaml` on disk to set `network.allowed_hosts: ["0.0.0.0/0"]` and restarts app. | Startup validator rejects wildcard/internet CIDR (`fail_closed` safety floor) — Source: hand |
