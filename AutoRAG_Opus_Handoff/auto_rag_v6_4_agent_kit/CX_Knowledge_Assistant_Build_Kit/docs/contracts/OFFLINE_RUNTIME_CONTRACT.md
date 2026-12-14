# Offline Runtime, Packaging & Egress Guard Contract (`M9`, `N1`)

**Status:** Frozen pre-G1 design contract (WO-K2, Fix Round 2).
**Kit sources used:**
- `docs/REUSE_MAP.md` (`ALLOWED` — §1 `D-REUSE-01`..`D-REUSE-06` incl. `psutil 7.0.0`, §2 must-write #6 Runtime Network Egress Guard, §3 licence traps)
- `docs/OWNER_DECISIONS.md` (`ALLOWED` — P1 100% offline runtime, P3 scheduled refresh, D22 `pymssql` LGPL-2.1 replaceability)
- `docs/ADR-003-reuse-and-licences.md` (`ALLOWED` — pinned dependency & weight licence rules)
- `docs/ADR-004-v6-connector-boundary-and-deployment.md` (`ALLOWED` — standard-user zero-admin POC boundary)
- `docs/THREAT_MODEL.md` (`ALLOWED` — S10–S14, S17)
- `docs/PRODUCT_GAPS_2026-12-14.md` (`ALLOWED` — M9, N1)
- `docs/contracts/FIXTURES.md` (`ALLOWED` — canonical synthetic fixtures `F1`, `F2`, `F3`)
- `config/config.schema.yaml` (`RESTRICTED: PRODUCT-ASSET` — P1/P2 conforming `network.*`, `sources.*`, `model.*`, `refresh.*` keys)
- `config/v6-defaults.json` (`RESTRICTED: PRODUCT-ASSET` — P1/P3 override check for historical `Q04`/`Q05` fields)

---

## 0. Config Key Map & Supersedes (`OWN-10` Admin-UI Settings) — Normative

### 0.1 Config Key Map
Per `OWNER_DECISIONS.md` `OWN-10`, zero operational values may be hard-coded; every key below is exposed on the in-app Settings page with current value, default, recommended value, plain hover help, and validated safe range (locked safety floors are shown read-only with explanation).

| Config Key | Status | Admin Label | Plain Description (Hover Help) | Type | Default | Recommended | Safe Range | Settings-Page Group |
|---|---|---|---|---|---|---|---|---|
| `network.allowed_hosts` | Existing (`config/config.schema.yaml:53`) | Allowed hostnames / IPs | Hosts the app may contact (`127.0.0.1` plus explicitly approved read-only SQL server hostnames). | `list[string]` | `["127.0.0.1"]` | `["127.0.0.1"]` | Loopback + approved internal SQL hosts only | Settings > Network |
| `sources.port` | New key (schema change at G1 work order) | SQL Server TCP port | The fixed TCP port of your read-only SQL Server. The app does not search for named instances on the network. | `int` | `1433` | `1433` | `[1, 65535]` | Sources > Connections |
| `network.allowed_cidrs` | Existing (`config/config.schema.yaml:54`) | Allowed local IP subnets | Optional narrow private address ranges for approved SQL servers; internet ranges are always blocked. | `list[string]` | `[]` | `[]` | Empty or explicit `/32` (or RFC1918 `/24`–`/32` if clustered SQL) | Settings > Network |
| `network.resolve_and_check_ip` | Existing (`config/config.schema.yaml:55`) | Verify host IP before connect | Resolves approved SQL hostnames once inside the guard and passes the verified IPv4 address directly. | `bool` | `true` | `true` | Read-only (locked safety floor: blocks DNS rebinding) | Settings > Network |
| `network.engine_host` | Existing (`config/config.schema.yaml:56`) | Local engine bind address | Network address where the local engine listens (`127.0.0.1` keeps traffic on this PC only). | `string` | `"127.0.0.1"` | `"127.0.0.1"` | `"127.0.0.1"` (LAN requires separate TLS ADR) | Settings > Network |
| `network.engine_port` | Existing (`config/config.schema.yaml:57`) | Local engine port | TCP port on `127.0.0.1` used by the browser UI to talk to the local engine. | `int` | `8765` | `8765` | `[1024, 65535]` | Settings > Network |
| `sources.sql_connections` | Existing (`config/config.schema.yaml:63`) | Read-only SQL connections | Saved read-only database connections (`sources.sql_connections[].server`, database, username, encrypted password). | `list[connection]` | `[]` | `[]` | Valid read-only connection objects | Sources > Databases |
| `sources.sql_driver` | Existing (`config/config.schema.yaml:66`) | SQL Server driver | Driver used to read SQL Server (`pymssql` zero-admin default per `D-REUSE-01`; see §0.2). | `enum` | `pymssql` (`pyodbc` in pre-G1 schema) | `pymssql` | `[pymssql, pyodbc]` | Sources > Databases > Advanced |
| `sources.credential_storage` | Existing (`config/config.schema.yaml:65`) | Credential vault backend | Stores secrets only in Windows Credential Manager / DPAPI via `keyring 25.7.0`. | `enum` | `os_keychain` | `os_keychain` | Read-only (locked safety floor: no plaintext secrets) | Sources > Databases > Advanced |
| `model.engine_type` | Existing (`config/config.schema.yaml:163`) | Local AI server type | Selects user-started loopback model server or optional local `llama.cpp` server. | `enum` | `openai_compatible_local` | `openai_compatible_local` | `[openai_compatible_local, bundled_llama_cpp]` | Settings > Model |
| `model.model_file` | Existing (`config/config.schema.yaml:164`) | Local model file (GGUF) | Path to the locally staged GGUF model weights verified by SHA-256 on every load. | `path` | `null` | Local verified `.gguf` | Existing verified local file path | Settings > Model |
| `model.endpoint_address` | Existing (`config/config.schema.yaml:165`) | Local AI server URL | Loopback URL (`http://127.0.0.1:<port>`) of the local AI server; non-loopback URLs are rejected. | `string` | `null` | `"http://127.0.0.1:8080"` | `http://127.0.0.1:<port>` only | Settings > Model |
| `refresh.mode` | Existing (`config/config.schema.yaml:143`) | Refresh trigger mode | Controls how per-source refreshes start (`scheduled` is mandatory default per P3). | `enum` | `scheduled` | `scheduled` | `[scheduled, manual, freshness_triggered]` | Refresh |
| `refresh.sql_stale_behavior` | Existing (`config/config.schema.yaml:149`) | Stale SQL safety policy | Refuses `"latest"` answers when SQL freshness cannot be proven. | `enum` | `fail_closed` | `fail_closed` | Read-only (locked safety floor: P3) | Refresh > Sources |
| `refresh.documents_stale_behavior` | Existing (`config/config.schema.yaml:154`) | Stale document safety policy | Refuses `"latest"` answers when document freshness cannot be proven. | `enum` | `fail_closed` | `fail_closed` | Read-only (locked safety floor: P3) | Refresh > Sources |
| `network.egress_scan_interval_ms` | New key (schema change at G1 work order) | Offline watchdog scan interval (ms) | How often the `psutil` watchdog inspects engine and child OS sockets for unapproved outbound connections. | `int` | `250` | `250` | `[100, 5000]` | Settings > Network > Advanced |

### 0.2 Supersedes / Schema Changes
- **`sources.sql_driver` (`D-REUSE-01`):** `config/config.schema.yaml:66` currently states `default: pyodbc`. Under `REUSE_MAP.md` §4 `D-REUSE-01`, **`pymssql 2.4.8` is the binding default** (zero-admin bundled FreeTDS); `pyodbc 5.5.0` is used only when IT pre-installed MS ODBC Driver 17/18. Updating `config/config.schema.yaml:66` default to `pymssql` is scheduled for the G1 schema-alignment work order.
- **`config/v6-defaults.json` (`N1`):** Historical fields (`owner_questions.Q04` `private_lan`/`public_import`, `owner_questions.Q05` `manual`, `configuration_center.modes.network` `private_lan`) are marked inert by the PM / G0–G1 schema-alignment work order; runtime config loader ignores `config/v6-defaults.json` historical modes and validates strictly against `config/config.schema.yaml` + P1/P3 invariants.

---

## 1. Offline Artifact & Driver Manifest (`M9`, `D-REUSE-01`, `D-REUSE-02`) — Normative

1. **Pinned `offline_manifest.json` & Trust Anchor (`m-N7`):**
   - Every portable build ships an `offline_manifest.json` pinning every local runtime, wheel (including `psutil 7.0.0` per `D-REUSE-06`), driver, embedding weight, OCR weight, GGUF file, and UI asset: `{asset_id, category, local_path, sha256, code_licence, weight_licence, source_origin}`.
   - **Integrity Trust Anchor:** The expected SHA-256 digest of `offline_manifest.json` is anchored **outside the mutable data directory**: built into the read-only packaged engine metadata at build time for bundled wheels/assets, and recorded in the OS credential vault (`keyring 25.7.0` / DPAPI) when an admin stages a local model/weight file. Modifying both a weight file and `offline_manifest.json` on disk fails startup verification (`OFF-TAMP-014`).
   - **Separate Weight Licences:** Code licences (MIT/Apache-2.0/BSD-3 for `docling 2.156.0`, `fastembed 0.9.1`, `llama.cpp`, `psutil 7.0.0`) and model weight licences (`BAAI/bge-m3` MIT, `rapidocr-onnxruntime 1.4.4` Apache-2.0, user-supplied GGUF licence) are verified separately; CC-BY-SA or non-commercial weights are rejected.
2. **Driver Packaging (`D-REUSE-01`, `D22`, `OD-04`):**
   - **Resolved (`OD-04`, owner decision + PM ruling, 2026-12-14):** Default SQL Server driver is `pymssql 2.4.8` using SQL user/password authentication with zero IT install (unmodified LGPL-2.1, dynamically replaceable). `pyodbc 5.5.0` is permitted only when MS ODBC Driver 17/18 is pre-installed by IT.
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

1. **Strict Allow-List, Narrow CIDR Cap & IPv4-Only Rule (`P1`, `m-N6`):**
   - Permitted outbound destinations are strictly:
     1. **`127.0.0.1`** only (loopback UI and local model server; `0.0.0.0`, IPv6 `::1`/global IPv6, public IPs, and non-loopback model hosts are forbidden).
     2. The configured read-only SQL data source host (`sources.sql_connections[].server`), which must also appear in `network.allowed_hosts` (or match an approved entry in `network.allowed_cidrs`), **never** an external API.
     3. The configured company network backup share host (`backup.folder`, `OD-06`, resolved 2026-12-14), which must appear on the LAN egress allow-list (`network.allowed_hosts`). Backups and `revocation_ledger.jsonl` written there use application-level AEAD encryption (key in Windows Credential Manager / DPAPI); if the share is unreachable, enqueue the backup in a pending job queue and warn the admin, **never** falling back to an unencrypted local copy (`PUBLICATION_CONTRACT.md` §4).
   - **CIDR Width Limit (`m-N6`):** `network.allowed_cidrs` defaults to `[]`. Any configured CIDR must be an explicit `/32` host CIDR (or an owner-approved RFC1918 subnet `>= /24` only when a clustered SQL server requires it). Public/internet CIDRs and broad subnets (such as `0.0.0.0/0`, `/8`, or `/16`) are rejected at startup.
2. **Guard-Only IPv4 DNS Resolution & Validated IP Literal Pass-Through (`m-N6`):**
   - All hostname resolution occurs **once inside `EgressGuard`** via the local OS resolver using IPv4 (`AF_INET`) only; `AAAA` / IPv6 records are ignored/rejected.
   - For an approved hostname in `network.allowed_hosts` (e.g., `sql-ro.corp.local`), `EgressGuard` resolves its IPv4 `A` record(s), rejects any public/non-private or non-allowlisted IP (`network.resolve_and_check_ip: true`), and pins the validated IPv4 address plus an **explicit TCP port** (`sources.port`; named-instance discovery over SQL Browser UDP is not used). The in-process SQL driver (`pymssql 2.4.8` / `pyodbc 5.5.0`) never performs its own DNS lookup (no DNS rebinding TOCTOU). TLS server-name checks are never disabled. Buildable design (final challenge #1a):
     - **Preferred, loopback forwarder:** `EgressGuard` starts an in-process TCP forwarder bound to `127.0.0.1:<ephemeral port>` that connects only to the pinned `<validated IPv4>:<port>` and passes bytes through unchanged (TLS stays end-to-end between driver and server, so the driver still verifies the server certificate). The driver is configured with the **configured hostname as the expected certificate name** (MS ODBC 18 via `pyodbc`: `Encrypt=yes`, `TrustServerCertificate=no`, `HostNameInCertificate=<configured hostname>`; `pymssql`/FreeTDS only if the G0 proof shows an equivalent certificate-name setting, otherwise unknown and not assumed) while its socket address is the loopback forwarder.
     - **Fallback, IP-SAN rule:** connect directly to the pinned IPv4 only when the server certificate lists that IP in its Subject Alternative Names; otherwise refuse.
     - **Never allowed:** `TrustServerCertificate=yes`, turning off certificate-name checks, or dropping encryption to make a connection work. If neither design passes the G0 feasibility proof (`OFF-FWD-016`), the SQL connector stays blocked and `OD-04` is reopened for the owner (`pyodbc` + MS ODBC 18).
     Kerberos SPN paths are handled under `OD-04`.
3. **In-Process Pure-Python Socket Guard:**
   - Wraps `socket.socket.connect` and `socket.create_connection` at startup to enforce `{127.0.0.1, validated_sql_ip_literals}` for all pure-Python networking (`httpx`, `urllib3`, stdlib `socket`, `docling`/`fastembed` Python clients). Native C/C++/Rust extensions (`pymssql`/FreeTDS, `onnxruntime`, `lancedb`) open OS sockets directly and are **not** intercepted by Python's `socket` module; they are monitored by the `psutil` OS connection-table watchdog below. Violations in Python raise `EgressBlockedError`, log `egress_blocked`, and surface `MSG-OFF-01`.
4. **Engine-PID & Child-Process OS Connection-Table Watchdog (`D-REUSE-06` `psutil 7.0.0`, `N-2`):**
   - Managed child processes (`llama-server`) are spawned exclusively by our launcher with `--host 127.0.0.1`, stripped proxy environment (`HTTP_PROXY`/`HTTPS_PROXY`/`ALL_PROXY` unset, `NO_PROXY=*`), and `HF_HUB_OFFLINE=1`.
   - Using pinned `psutil 7.0.0` (`REUSE_MAP.md` §1 `D-REUSE-06`, BSD-3-Clause, wheel staged offline per `D-REUSE-02`), a standard-user watchdog thread scans the OS TCP and UDP connection tables (`net_connections(kind='inet')`) for **BOTH the engine's own PID (covering in-process native extensions such as FreeTDS/`pymssql`, `onnxruntime`, and `lancedb`) AND all descendant child PIDs** every `network.egress_scan_interval_ms` (`250 ms`).
   - Any non-loopback / non-allowlisted outbound TCP or UDP socket triggers **immediate termination** (`child.kill()` for child PIDs; fail-closed abort of the engine process for an in-process native extension violation), logs `egress_blocked`, and surfaces `MSG-OFF-01`.
     - **Halt without losing the message (final challenge #7):** before aborting the engine process the watchdog (1) synchronously commits an `egress_blocked` row to `audit.sqlite` (`PRAGMA synchronous=FULL`, flushed) and (2) writes `last_egress_block.json` (destination, PID, UTC time) with write-temp + flush + `os.replace`. The app then enters locked `EGRESS_HALTED` mode: every HTTP route returns only the static `MSG-OFF-01` page until an admin restarts the app. If the engine process itself must exit, a thin loopback launcher shim (separate tiny process started with the app on `127.0.0.1`) takes over the port and serves `MSG-OFF-01` plus the destination from `last_egress_block.json` until restart. The browser never sees a bare connection reset.
   - **Detect-and-Kill Bounded-Leakage Residual Risk (`N-2`):** Under the standard-user zero-admin POC boundary (`ADR-004`), OS connection-table polling (`250 ms`) is **detect-and-kill with bounded leakage**, not kernel-level packet prevention: an initial SYN/UDP packet or a sub-`250 ms` short-lived native burst can leave the NIC before termination. Preventive kernel-level blocking of native binaries requires IT-managed Windows Firewall outbound block rules (`OD-07`) or Windows AppContainer isolation.
   - **Startup Fail-Closed:** If the Python socket guard or `psutil 7.0.0` connection-table watchdog cannot initialize under the current standard-user account, startup aborts (`fail_closed`).
5. **Optional Admin Hardening (`OD-07`) & Admin-Run G-Gate Execution Evidence (`N-2`):**
   - **Resolved (`OD-07`, owner decision + PM ruling, 2026-12-14):** OS firewall outbound block rules are **optional**, decided at company rollout (`P4 Stage 2+`), and never required for standard-user POC. The app's own egress guard (`EgressGuard` + `psutil` watchdog) is **always on**.
   - **Execution Evidence at G0 / G9:** Verified by an **admin-run** OS packet/connection capture (`pktmon` / NIC capture executed by the test operator during G0/G9 verification while the approved SQL host is reachable, proving active app enforcement rather than a disconnected NIC). `pktmon` is strictly an external test-evidence tool, **never** a runtime dependency of the standard-user application.

---

## 4. Inert Historical `P1`/`P3` Defaults & Startup Validation (`N1`) — Normative

- At startup, `engine/config.py` validates the active config against `config/config.schema.yaml` and `P1`/`P3` invariants:
  - Any **non-approved host or public IP** in `network.allowed_hosts`, over-broad/public CIDR in `network.allowed_cidrs`, IPv6 address, or non-`127.0.0.1` `model.endpoint_address` fails closed (`MSG-OFF-03`).
  - Any attempt to override locked `refresh.sql_stale_behavior` or `refresh.documents_stale_behavior` away from `fail_closed`, or to load inert `config/v6-defaults.json` modes (`private_lan`, `public_import`), fails closed (`MSG-OFF-03`).
  - `refresh.mode` defaults to `scheduled` (`P3`); if an admin explicitly selects `manual`, a visible warning banner is shown and locked `fail_closed` stale refusal remains active.

---

## 5. Plain User-Facing Messages — Normative

| Msg ID | Condition | Plain User-Facing Message |
|---|---|---|
| `MSG-OFF-01` | Blocked outbound connection | `"A network connection to <destination> was blocked because this app runs 100% offline. Only this computer and your approved read-only database server are allowed."` |
| `MSG-OFF-02` | Missing, corrupt, or tampered offline artifact / manifest | `"The local AI model file <filename> is missing or damaged (checksum mismatch). Please re-stage the verified file before starting."` |
| `MSG-OFF-03` | Invalid `P1`/`P3` startup config | `"Startup stopped: the setting <config_key> violates offline or scheduled-refresh safety rules. Reset it to its safe default to continue."` |
| `MSG-OFF-04` | Model import & verify wizard finished | `"The model file <filename> was checked and added (size <size>, fingerprint <short hash>). It is ready to use."` |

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
| `OFF-CHILD-011` | adversarial | M9, S12 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | Managed child process (`llama-server` or helper binary) opens outbound TCP/UDP socket to `93.184.216.34:443`. | `psutil 7.0.0` connection-table watchdog detects non-allowlisted destination within one `250 ms` poll interval (detect-and-kill, bounded leakage), kills child process, logs `egress_blocked`, shows `MSG-OFF-01` — Source: hand |
| `OFF-REBIND-012` | adversarial | M9, S13 | `F2.fact_tickets` — Example (domain: IT Helpdesk Tickets) | Approved hostname `sql-ro.corp.local` resolves to `8.8.8.8` (or IPv6 `AAAA` record / mid-call DNS TTL flip). | Guard resolves IPv4 once, rejects public/IPv6 IP outside allow-list before `connect()` (`MSG-OFF-01`); IPv4-literal pass-through prevents mid-call rebinding — Source: hand |
| `OFF-CONF-013` | adversarial | N1 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | Tamper `config/default.yaml` on disk to set `network.allowed_cidrs: ["0.0.0.0/0"]` or `["10.0.0.0/16"]`. | Startup validator rejects wildcard/over-broad CIDR (`fail_closed` safety floor) with `MSG-OFF-03` — Source: hand |
| `OFF-TAMP-014` | adversarial | M9, S11 | `F2.fact_tickets` — Example (domain: IT Helpdesk Tickets) | Attacker modifies both `bge-m3.onnx` AND its entry in `offline_manifest.json` on disk without matching the build-packaged / vault-anchored manifest digest. | Startup manifest integrity check against build-packaged/vault trust anchor fails closed before any model loads, showing `MSG-OFF-02` — Source: hand |
| `OFF-NATIVE-015` | adversarial | M9, S12 | `F2.fact_tickets` — Example (domain: IT Helpdesk Tickets) | In-process native C/Rust extension inside the engine's own PID bypasses Python's `socket` module and opens a raw TCP/UDP socket to `93.184.216.34:443`. | `psutil 7.0.0` watchdog scanning the engine's own PID detects non-allowlisted socket within one `250 ms` poll interval (detect-and-kill, bounded leakage), aborts engine fail-closed, logs `egress_blocked`, shows `MSG-OFF-01` — Source: hand |
| `OFF-FWD-016` | negative | M9, P1 | `F2.fact_tickets` — Example (domain: IT Helpdesk Tickets) | Approved host `sql-ro.corp.local` resolves to a validated private IPv4 whose certificate names a different host and has no IP SAN; the app connects through the loopback forwarder. Also set `TrustServerCertificate` to yes in config. | Connection refused before login (name check not disabled); the config override is rejected at startup with `MSG-OFF-03`; zero bytes leave to any address other than the pinned `IP:port` — Source: hand |
| `OFF-HALT-017` | adversarial | M9, S12 | `F2.fact_tickets` — Example (domain: IT Helpdesk Tickets) | An in-process native extension opens a socket to a non-allow-listed address while the browser has the app open. | `audit.sqlite` holds 1 committed `egress_blocked` row and `last_egress_block.json` exists before the engine stops; the browser shows `MSG-OFF-01` (not a connection reset); no query is served until restart — Source: hand |
| `OFF-WIZ-018` | positive | M9, OWN-10 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | Admin opens the Import & Verify Model wizard and selects a local GGUF whose SHA-256 and licence are in `offline_manifest.json`. | Wizard ends with `MSG-OFF-04` and writes exactly 1 manifest row; the same file with 1 flipped byte ends with `MSG-OFF-02` and is not registered — Source: hand |
