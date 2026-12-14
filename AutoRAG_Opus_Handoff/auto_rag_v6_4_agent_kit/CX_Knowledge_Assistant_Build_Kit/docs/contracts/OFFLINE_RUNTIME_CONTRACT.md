# Offline Runtime, Packaging & Egress Guard Contract (`M9`, `N1`)

**Status:** Frozen pre-G1 design contract (WO-K2, Fix Round 1).
**Kit sources used:**
- `docs/REUSE_MAP.md` (`ALLOWED` — §1 `D-REUSE-01`..`D-REUSE-05`, §2 must-write #6 Runtime Network Egress Guard, §3 licence traps)
- `docs/OWNER_DECISIONS.md` (`ALLOWED` — P1 100% offline runtime, P3 scheduled refresh, D22 `pymssql` LGPL-2.1 replaceability)
- `docs/ADR-003-reuse-and-licences.md` (`ALLOWED` — pinned dependency & weight licence rules)
- `docs/ADR-004-v6-connector-boundary-and-deployment.md` (`ALLOWED` — standard-user zero-admin POC boundary)
- `docs/THREAT_MODEL.md` (`ALLOWED` — S10–S14, S17)
- `docs/PRODUCT_GAPS_2026-12-14.md` (`ALLOWED` — M9, N1)
- `docs/contracts/FIXTURES.md` (`ALLOWED` — canonical synthetic fixtures `F1`, `F2`, `F3`)
- `config/config.schema.yaml` (`RESTRICTED: PRODUCT-ASSET` — P1/P2 conforming `network.*`, `sources.*`, `model.*`, `refresh.*` keys)
- `config/v6-defaults.json` (`RESTRICTED: PRODUCT-ASSET` — P1/P3 override check for historical `Q04`/`Q05` fields)

---

## 0. Config Key Map & Supersedes — Normative

### 0.1 Config Key Map
| Config Key | Status | Type / Range / Default | Purpose |
|---|---|---|---|
| `network.allowed_hosts` | Existing (`config/config.schema.yaml:53`) | `list[string]`, default `["127.0.0.1"]` | Explicit host allow-list (`127.0.0.1` + approved read-only SQL servers) |
| `network.allowed_cidrs` | Existing (`config/config.schema.yaml:54`) | `list[string]`, default `[]` | Optional private CIDR allow-list (capped at RFC1918 `/16`–`/32`; public CIDRs rejected) |
| `network.resolve_and_check_ip` | Existing (`config/config.schema.yaml:55`) | `bool`, default `true` | Forces DNS resolution inside `EgressGuard` + IP literal pass-through |
| `network.engine_host` | Existing (`config/config.schema.yaml:56`) | `string`, default `"127.0.0.1"` | Local loopback listener address |
| `network.engine_port` | Existing (`config/config.schema.yaml:57`) | `int`, `[1024, 65535]`, default `8765` | Local loopback listener port |
| `sources.sql_connections` | Existing (`config/config.schema.yaml:63`) | `list[connection]`, default `[]` | Configured read-only data sources (`sources.sql_connections[].server`) |
| `sources.sql_driver` | Existing (`config/config.schema.yaml:66`) | `enum`, `[pyodbc, pymssql]`, schema default `pyodbc` (superseded; see §0.2) | Read-only SQL Server driver |
| `sources.credential_storage` | Existing (`config/config.schema.yaml:65`) | `enum`, `[os_keychain]`, default `os_keychain` | Windows Credential Manager / DPAPI via `keyring 25.7.0` |
| `model.engine_type` | Existing (`config/config.schema.yaml:163`) | `enum`, `[bundled_llama_cpp, openai_compatible_local]`, default `openai_compatible_local` | Loopback-only local model server |
| `model.model_file` | Existing (`config/config.schema.yaml:164`) | `path`, default `null` | Local GGUF model path verified by SHA-256 |
| `model.endpoint_address` | Existing (`config/config.schema.yaml:165`) | `string`, default `null` | Must resolve strictly to `127.0.0.1` |
| `refresh.mode` | Existing (`config/config.schema.yaml:143`) | `enum`, `[scheduled, manual, freshness_triggered]`, default `scheduled` | P3 mandatory default is `scheduled` |
| `refresh.sql_stale_behavior` | Existing (`config/config.schema.yaml:149`) | `enum`, `[fail_closed]`, locked `fail_closed` | Locked P3 safety floor |
| `refresh.documents_stale_behavior` | Existing (`config/config.schema.yaml:154`) | `enum`, `[fail_closed]`, locked `fail_closed` | Locked P3 safety floor |
| `network.egress_scan_interval_ms` | New key (schema change at G1 work order) | `int`, `[100, 5000]`, default `250` | Polling interval for `psutil` child-process OS connection-table watchdog |

### 0.2 Supersedes / Schema Changes
- **`sources.sql_driver` (`D-REUSE-01`):** `config/config.schema.yaml:66` currently states `default: pyodbc`. Under `REUSE_MAP.md` §4 `D-REUSE-01`, **`pymssql 2.4.8` is the binding default** (zero-admin bundled FreeTDS); `pyodbc 5.5.0` is used only when IT pre-installed MS ODBC Driver 17/18. Updating `config/config.schema.yaml:66` default to `pymssql` is scheduled for the G1 schema-alignment work order.
- **`config/v6-defaults.json` (`N1`):** Historical fields (`owner_questions.Q04` `private_lan`/`public_import`, `owner_questions.Q05` `manual`, `configuration_center.modes.network` `private_lan`) are marked inert by the PM / G0–G1 schema-alignment work order; runtime config loader ignores `config/v6-defaults.json` historical modes and validates strictly against `config/config.schema.yaml` + P1/P3 invariants.

---

## 1. Offline Artifact & Driver Manifest (`M9`, `D-REUSE-01`, `D-REUSE-02`) — Normative

1. **Pinned `offline_manifest.json`:**
   - Every portable build ships an `offline_manifest.json` (with its own SHA-256 integrity check verified on startup) pinning every local runtime, wheel, driver, embedding weight, OCR weight, GGUF file, and UI asset: `{asset_id, category, local_path, sha256, code_licence, weight_licence, source_origin}`.
   - **Separate Weight Licences:** Code licences (MIT/Apache-2.0 for `docling 2.156.0`, `fastembed 0.9.1`, `llama.cpp`) and model weight licences (`BAAI/bge-m3` MIT, `rapidocr-onnxruntime 1.4.4` Apache-2.0, user-supplied GGUF licence) are verified separately; CC-BY-SA or non-commercial weights are rejected.
2. **Driver Packaging (`D-REUSE-01`, `D22`):**
   - Default SQL Server driver is `pymssql 2.4.8` (unmodified LGPL-2.1, dynamically replaceable, zero admin install). `pyodbc 5.5.0` is permitted only when MS ODBC Driver 17/18 is pre-installed by IT (`OD-04`).
3. **Zero Runtime Downloads (`D-REUSE-02`, `S11`):**
   - `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, `NO_PROXY=*`, `HTTP_PROXY=""`, `HTTPS_PROXY=""`, and local model cache directories are set before importing ML/OCR libraries.
   - Every GGUF, ONNX, and OCR weight file is SHA-256 verified against `offline_manifest.json` at import and on every load; tampering or mismatch fails closed (`MSG-OFF-02`).
4. **Loopback Model & UI Isolation (`D-REUSE-04`, `D-REUSE-05`):**
   - `llama-server` (or user-started LM Studio OpenAI-compatible server) binds strictly to `127.0.0.1` (no CORS, tools disabled).
   - `FastAPI 0.168.0` + `Uvicorn 0.30.3` + `Jinja2 3.1.6` + bundled local `htmx` bind `127.0.0.1` (`network.engine_host`) with zero external CDNs or external fonts.

---

## 2. Secrets-Vault Failure Behavior (`M9`, `S10`) — Normative

- Credentials and session signing keys live exclusively in Windows Credential Manager via `keyring 25.7.0` / DPAPI (`CryptProtectData`).
- If the OS vault is locked, corrupted, or inaccessible (including under non-interactive Windows Task Scheduler context), the engine **fails closed**: refuses credentialed connections/jobs, never writes plaintext fallback files or env vars, and logs a vault-unavailable audit event (`MSG-ACC-04`).

---

## 3. Standard-User Runtime Network Egress Guard (`M9`, `P1`, `S12`) — Normative

Logic in this section implements `REUSE_MAP.md` §2 component #6 (**Runtime Network Egress Guard**) without requiring local administrator privileges (`ADR-004`).

1. **Strict Allow-List & CIDR Cap (`P1`):**
   - Permitted outbound destinations are strictly:
     1. **`127.0.0.1`** only (loopback UI and local model server; `0.0.0.0`, public IPs, and non-loopback model hosts are forbidden).
     2. The configured read-only SQL data source host (`sources.sql_connections[].server`), which must also appear in `network.allowed_hosts` (or match an entry in `network.allowed_cidrs`), **never** an external API.
   - **CIDR Width Limit:** `network.allowed_cidrs` rejects any public/internet range and any prefix wider than `/16` on RFC1918 private blocks (e.g., `0.0.0.0/0` or `10.0.0.0/8` fails validation; `/16`–`/32` private ranges or explicit approved `/32` host CIDRs are allowed).
2. **Guard-Only DNS Resolution & Validated IP Literal Pass-Through (No Rebinding Race):**
   - All hostname resolution occurs **once inside `EgressGuard`** via the local OS resolver (no external DoH/DoT). The guard validates the resolved IPv4 address against the allow-list (`network.resolve_and_check_ip: true`) and passes the **validated IP literal** directly to in-process drivers (`pymssql 2.4.8` / `pyodbc 5.5.0`) so drivers perform **zero** secondary DNS lookups (eliminating DNS rebinding TOCTOU races).
3. **In-Process Python Socket Guard:**
   - Wraps `socket.socket.connect` and `socket.create_connection` at startup to enforce `{127.0.0.1, validated_sql_ip_literals}` for all in-process Python code (`httpx`, `urllib3`, `fastembed`, `docling`, `onnxruntime`). Violations raise `EgressBlockedError`, log `egress_blocked`, and surface `MSG-OFF-01`.
4. **Managed Child-Process Launcher & Periodic OS Connection-Table Watchdog (`psutil`):**
   - Managed child processes (`llama-server`) are spawned exclusively by our launcher with `--host 127.0.0.1`, stripped proxy environment (`HTTP_PROXY`/`HTTPS_PROXY`/`ALL_PROXY` unset, `NO_PROXY=*`), and `HF_HUB_OFFLINE=1`.
   - A standard-user watchdog thread polls the OS connection table via `psutil.Process(pid).net_connections(kind='inet')` (including all child descendants) every `network.egress_scan_interval_ms` (`250 ms`). Any non-loopback or non-allowlisted outbound socket triggers **immediate `process.kill()`**, fail-closed request refusal, and `egress_blocked` audit logging.
   - **Startup Fail-Closed:** If the socket guard or `psutil` connection-table scanner cannot initialize under the current standard-user account, startup aborts (`fail_closed`).
5. **Optional Admin Hardening (`OD-07`) & G-Gate Execution Evidence:**
   - OS firewall outbound block rules require administrator privileges and are **optional enterprise hardening** governed by Owner Decision `OD-07` (not required for standard-user POC).
   - **Execution Evidence at G0 / G9:** Verified by an OS packet/connection capture log (`pktmon` / active-NIC connection capture while the approved SQL host is live, proving active application enforcement rather than a disconnected NIC).

---

## 4. Inert Historical `P1`/`P3` Defaults & Startup Validation (`N1`) — Normative

- At startup, `engine/config.py` validates the active config against `config/config.schema.yaml` and `P1`/`P3` invariants:
  - Any public IP/hostname in `network.allowed_hosts`, wildcard CIDR in `network.allowed_cidrs`, or non-`127.0.0.1` `model.endpoint_address` fails closed (`MSG-OFF-03`).
  - Any attempt to override locked `refresh.sql_stale_behavior` or `refresh.documents_stale_behavior` away from `fail_closed`, or to load inert `config/v6-defaults.json` modes (`private_lan`, `public_import`), fails closed (`MSG-OFF-03`).
  - `refresh.mode` defaults to `scheduled` (`P3`); if an admin explicitly selects `manual`, a visible warning banner is shown and locked `fail_closed` stale refusal remains active.

---

## 5. Plain User-Facing Messages — Normative

| Msg ID | Condition | Plain User-Facing Message |
|---|---|---|
| `MSG-OFF-01` | Blocked outbound connection | `"A network connection to <destination> was blocked because this app runs 100% offline. Only this computer and your approved read-only database server are allowed."` |
| `MSG-OFF-02` | Missing, corrupt, or tampered offline artifact / manifest | `"The local AI model file <filename> is missing or damaged (checksum mismatch). Please re-stage the verified file before starting."` |
| `MSG-OFF-03` | Invalid `P1`/`P3` startup config | `"Startup stopped: the setting <config_key> violates offline or scheduled-refresh safety rules. Reset it to its safe default to continue."` |

---

## 6. Acceptance Test Vectors (`OFF-*`)

Minimum required: 5 positive, 5 negative, 3 adversarial. All fixtures defined in `docs/contracts/FIXTURES.md`.

| ID | Category | Gap IDs | Fixture & Domain | Scenario & Input | Expected Value & Source |
|---|---|---|---|---|---|
| `OFF-MAN-001` | positive | M9 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | Stage `bge-m3` ONNX + `rapidocr` + GGUF in `offline_manifest.json` with valid SHA-256 and MIT/Apache-2.0 licences; run offline startup. | `0` checksum mismatches; `HF_HUB_OFFLINE=1` active; `0` non-allowlisted packets in capture log — Source: hand |
| `OFF-DRV-002` | positive | M9 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | Standard-user Windows PC without MS ODBC Driver connects to `sources.sql_connections[0].server = "10.20.1.50"` via `pymssql 2.4.8` using guard-passed IP literal. | Read-only connect succeeds (`0` admin prompts, `0` driver DNS re-lookups); egress allows `10.20.1.50` only — Source: hand |
| `OFF-LLM-003` | positive | M9 | `F2.fact_tickets` — Example (domain: IT Helpdesk Tickets) | Launcher starts `llama-server --host 127.0.0.1` with stripped proxy vars & `psutil` watchdog active (`250 ms`). | Loopback JSON-schema plan succeeds; `0` non-loopback sockets observed — Source: hand |
| `OFF-CFG-004` | positive | N1 | `F2.fact_tickets` — Example (domain: IT Helpdesk Tickets) | Active config sets `network.allowed_hosts: ["127.0.0.1"]`, `refresh.mode: scheduled`, `refresh.sql_stale_behavior: fail_closed`. | Startup `P1`/`P3` validator passes cleanly — Source: hand |
| `OFF-VAULT-005` | positive | M9 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | `keyring 25.7.0` / DPAPI retrieves encrypted SQL password for `sources.sql_connections[0]`. | Decrypted in memory only; `0` plaintext occurrences on disk or in `audit_events` — Source: hand |
| `OFF-CHK-006` | negative | M9, S11 | `F2.fact_tickets` — Example (domain: IT Helpdesk Tickets) | Flip 1 byte in local `bge-m3` ONNX weight file; start app. | Loader detects SHA-256 mismatch, refuses load, shows `MSG-OFF-02` — Source: hand |
| `OFF-HOST-007` | negative | M9, P1 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | Set `model.endpoint_address: "https://api.openai.com/v1"` or `"http://192.168.1.99:8080"`. | Startup & egress guard refuse non-`127.0.0.1` model endpoint with `MSG-OFF-03` — Source: hand |
| `OFF-VAULT-008` | negative | M9 | `F2.fact_tickets` — Example (domain: IT Helpdesk Tickets) | DPAPI / Windows Credential Manager locked during headless `schtasks` run. | Fails closed immediately (`0` plaintext fallback); `MSG-ACC-04` / audit event logged — Source: hand |
| `OFF-N1-009` | negative | N1 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | Startup config sets `network.allowed_hosts: ["api.openai.com"]` or tries to activate inert `config/v6-defaults.json` `owner_questions.Q04: private_lan` or `refresh.sql_stale_behavior: allow_stale`. | Startup validator rejects config naming the offending key with `MSG-OFF-03` — Source: hand |
| `OFF-UI-010` | negative | M9 | `F2.fact_tickets` — Example (domain: IT Helpdesk Tickets) | UI template includes external CDN link `https://cdn.example.com/htmx.min.js`. | Offline UI asset check fails (`0` external URLs allowed) — Source: hand |
| `OFF-CHILD-011` | adversarial | M9, S12 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | Managed child process (`llama-server` or helper binary) opens outbound TCP socket to `93.184.216.34:443`. | `psutil` connection-table watchdog detects non-allowlisted destination, kills process immediately, logs `egress_blocked`, shows `MSG-OFF-01` — Source: hand |
| `OFF-REBIND-012` | adversarial | M9, S13 | `F2.fact_tickets` — Example (domain: IT Helpdesk Tickets) | Approved hostname `sql-ro.corp.local` resolves to `8.8.8.8` (or flips DNS TTL mid-connection). | Guard resolves once, detects public IP `8.8.8.8` outside allow-list, blocks before `connect()` (`MSG-OFF-01`); IP-literal pass-through prevents mid-call rebinding — Source: hand |
| `OFF-CONF-013` | adversarial | N1 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | Tamper `config/default.yaml` on disk to set `network.allowed_cidrs: ["0.0.0.0/0"]` or `["10.0.0.0/8"]`. | Startup validator rejects wildcard/over-broad CIDR (`fail_closed` safety floor) with `MSG-OFF-03` — Source: hand |
| `OFF-TAMP-014` | adversarial | M9, S11 | `F2.fact_tickets` — Example (domain: IT Helpdesk Tickets) | Attacker modifies both `bge-m3.onnx` AND its entry in `offline_manifest.json` without updating the pinned manifest integrity hash. | Startup manifest integrity verification fails closed before any model loads, showing `MSG-OFF-02` — Source: hand |
