# WO-G1-SQL — Live Read-Only SQL Server Proof on the Owner's PC (OWNER-SQL-01 → G1 EXIT)

Status: v3 (PM Opus, 2026-12-15) — v2 + §6 binding amendments from plan challenge round 2 (claude-alt Opus, all findings accepted). Tier-F. Stamp: WO-G1-SQL-STAMP.md.

## 0. Authority, owner decisions, scope
- Owner, 2026-12-15 (verbatim):
  - OWNER-SQL-01: "you may test on my PC server for check as u will test as well for the data creation sampled".
  - "Yes, plan it".
  - The owner's instance holds 14 user databases. Decision: **"Use it, gently (Recommended)"** — same server, local-only connection, no forced encryption for other apps; settings are saved first, auto-revert on failure, one-command undo, and only the new test database is touched.
  - Gate scope: **"Yes, close G1; network test later (Recommended)"** — G1 closes with the PC test. The company-network check is recorded as a must-do before the first company database.
- Parent plan: WO-G1-plan.md §5.1 item 1, §3 line 113, G1 EXIT line 514.
- Evidence scope label: `evidence_scope: live_engine_loopback_project_pki`. Carried residual item **OWNER-SQL-02** (must pass before the first company source is enabled) covers:
  - internal hostname → private IP check and pinning (`egress_guard.py:674-693`);
  - forwarder to a non-loopback target;
  - company CA chain and the Windows user trust store.
- Shipped product defaults stay unchanged: `sources.sql_server_enabled` and `sources.python_tds_enabled` remain `false` + `locked: true`.

## 1. Facts (PM read-only, plus challenger read-only)
- Instance `SQLEXPRESS` = `MSSQL16.SQLEXPRESS`, SQL Server 2022 RTM 16.0.1000.6. Service `MSSQL$SQLEXPRESS` runs as `NT Service\MSSQL$SQLEXPRESS`.
- 14 user databases (~2.7 GB). The owner's Windows user is already sysadmin (`IS_SRVROLEMEMBER('sysadmin')=1`).
- TCP Enabled=0; ListenOnAllIPs=1; IP12 = 127.0.0.1 (disabled); IP8 = the LAN address 192.168.0.168; IPAll TcpDynamicPorts="0". No certificate set; ForceEncryption=0.
- Engine gaps (from the challenge):
  - `ReadOnlySqlConnector.for_sql_server` raises MSG-SQL-05 (`sql_connector.py:214`).
  - The locked flags reject any overlay (`config.py:283-294`, `config.schema.yaml:397-411`).
  - There is no python-tds SQLAlchemy dialect, and `sqlalchemy_pytds` is neither staged nor allowed.
  - `login_packets_received` exists only in the synthetic server (`tds_tls.py:424`).
  - The schema has no `sources.host` / `sources.tls_cafile` keys (only `sql_connections` and `sources.port`).

## 2. Design decisions (PM)
- **D1 Network.** Bind IP12 only: `ListenOnAllIPs=0`; IP12 (127.0.0.1) `Enabled=1`, `TcpPort=14330`, `TcpDynamicPorts=""`; every other IPn `Enabled=0`; IPAll `TcpDynamicPorts=""`, `TcpPort=""`.
  - Evidence comes from `psutil.net_connections` (standard user): port 14330 is LISTEN on 127.0.0.1 only, and nothing listens on ::1 or 192.168.0.168.
- **D2 Encryption without ForceEncryption.** The owner chose "gently", so `ForceEncryption` stays 0 and other apps are not affected.
  - Our client always requires encryption: python-tds is called with `cafile` set, which makes it ask for encryption (ENCRYPT_ON) and refuse to continue otherwise.
  - The proof must show `sys.dm_exec_connections.encrypt_option = 'TRUE'` for its own session.
  - It must also show that an encryption-off client request is refused by **our client** before any login packet is sent.
  - The server-side downgrade test stays covered by the synthetic OI-35 proof; this is a stated limit.
- **D3 PKI (standard user, no admin; a worker does it with the staged `cryptography`).**
  - A private test CA (RSA 2048) and a server certificate: CN=localhost; SAN DNS:localhost, DNS:DESKTOP-BAIO, IP:127.0.0.1; EKU serverAuth; KeyUsage digitalSignature + keyEncipherment; 90 days.
  - Files go under `autorag_staging/sql_test_pki/`, which is gitignored and never committed.
  - The engine trusts the CA only through an injected CA PEM path. Nothing is written to any trust store.
- **D4 Owner one-time server setup** (test-fixture server setup: it stands in for the company's IT-managed SQL Server and is never a product or POC-PC requirement). It is one script, `PROJECT_HQ/tools/sql_test_fixture_setup.ps1`, which the owner reads and runs once in an elevated PowerShell. The worker writes it; the PM reviews it line by line before the owner runs it.
  1. **Pre-check:** confirm the elevated session is the same Windows user as the owner's normal session (`whoami` match); stop if not.
  2. **Save the current state** to `autorag_staging/sql_test_fixture_state.json`: all SuperSocketNetLib Tcp/IPn/IPAll values, Certificate, ForceEncryption and LoginMode, plus the cert thumbprints present in LocalMachine\My.
  3. **Apply D1.** Import the server PFX into LocalMachine\My with the legacy CSP (`certutil -importpfx -csp "Microsoft Enhanced RSA and AES Cryptographic Provider"`). Grant the service account read access on the private key, handling both CSP (MachineKeys) and CNG (Crypto\Keys) locations. Set the Certificate thumbprint. Set LoginMode=2 (mixed) only if it is not already mixed.
  4. **Create login `autorag_ro`** at server level only: `CHECK_POLICY=ON`, no server roles, default database master for now.
     - The password comes from `Read-Host -AsSecureString` and is passed as a SqlParameter through System.Data.SqlClient into dynamic T-SQL (`QUOTENAME(@p,'''')`).
     - Never `sqlcmd -P`, never `Invoke-Sqlcmd` with the password in arguments.
     - The script then writes the same password into Windows Credential Manager through the staged Python `keyring` (service `autorag-sql`, user `autorag_ro`), passed on stdin and never as an argument. The owner types the password once.
  5. **Restart `MSSQL$SQLEXPRESS`** and wait up to 60 s for Running plus a successful local `SELECT 1` (Windows auth). On failure, restore the saved state automatically, restart, and report.
  6. **`-Undo` switch:** restore the saved state exactly (registry, cert removal, login drop, LoginMode), restart, and verify.
- **D5 Test database and data** (worker, owner's Windows auth over shared memory; only after the PM reviews the exact SQL file).
  - Creates `AutoRAG_G1_Test` and the F1 retail synthetic tables from `autorag/fixtures/f1_retail.py`, plus one empty probe table `ro_write_probe`.
  - Maps `autorag_ro` as a user with `db_datareader` only, DENY INSERT/UPDATE/DELETE/ALTER/EXECUTE at database scope, and default database `AutoRAG_G1_Test`.
  - All worker SQL is limited to `AutoRAG_G1_Test`: the SQL file has no `USE` of any other database, and the PM checks this.
- **D6 Engine work item E1 (new product code, Tier-F).**
  - Add a real SQL Server execution path in `sql_connector.py`: a `TdsReadOnlyExecutor` (no SQLAlchemy dialect; python-tds DBAPI cursor through `connect_tds_tls` + EgressGuard LoopbackForwarder). The same AST guard, verification gate (F4-2), post-audit halt re-check, and compensating audit row apply.
  - `for_sql_server` uses it when `sources.sql_server_enabled` is true; otherwise it raises MSG-SQL-05 as today.
  - Least-privilege check: HAS_PERMS_BY_NAME for SELECT/INSERT/UPDATE/DELETE/ALTER/CONTROL plus a separate EXECUTE check. The proof claims only what is checked.
  - Settings-first (OWN-10): new schema keys go under `sql_connections` entries (host, port, database, tls_cafile, expected_hostname), each with its default/recommended/description metadata. Proof values (14330, localhost, AutoRAG_G1_Test, CA path) live in `autorag/config/g1_config.yaml` under a `live_sql_proof` block, never as literals.
  - Kit schema change → restamp.
  - Forwarder: add a TDS packet-type counter (PRELOGIN / LOGIN7 / other) so "no LOGIN7 sent" can be measured on a real server.
- **D7 Unlocking for the proof only.** `ConfigService` accepts a proof-only schema override file `autorag/proofs/live_sql_proof_overrides.yaml`. It unlocks exactly `sources.sql_server_enabled` and `sources.python_tds_enabled` and is loaded only by `prove_g1_live_sql.py` through an explicit argument.
  - Tests prove the shipped config still refuses (MSG-CFG-02), that the override file cannot unlock any other key, and that the override is never read by the app entry points.
- **D8 Logging.** python-tds logger is forced to WARNING during the proof. The password is read from keyring inside the Python process only. The leak check counts occurrences in the proof's stdout/stderr, the audit DB and the evidence JSON inside the same process, and records only the count (must be 0).

## 3. Steps
- **S1 (worker): engine E1 + D7 + tests.**
  - Code in `sql_connector.py`, `tds_tls.py` (forwarder counter), `config.py` (override loader), the kit schema/strings plus restamp, and `g1_config.yaml`.
  - Tests in `test_sql_connector.py`, `test_oi35_pytds_tls.py`, `test_config.py`, plus a new `test_live_sql_proof.py`, which SKIPS with `LIVE_SQL_NOT_CONFIGURED` when keyring/fixture state are absent, so CI stays green.
  - Proof `autorag/proofs/prove_g1_live_sql.py`. Run the full suite and the existing 4 proofs.
  - Commit `wo-g1-sql-s1`. Review: Tier-F audits of S1 before S2.
- **S2 (worker): PKI (D3) + fixture setup script (D4) + SQL file (D5).** Commit `wo-g1-sql-s2`. The PM reviews the script and the SQL file line by line.
- **S3 (OWNER, once):** read and run `sql_test_fixture_setup.ps1` in an elevated PowerShell and type the password once. I give the exact steps in plain words.
- **S4 (worker):** run the D5 SQL file (Windows auth) and verify the permissions as sysadmin with `EXECUTE AS LOGIN='autorag_ro'` + `fn_my_permissions`.
- **S5 (worker): run `prove_g1_live_sql`** → `PROJECT_HQ/WORK_ORDERS/g1_evidence/proof_g1_live_sql.json`. Required, all through the EgressGuard with `non_allowlisted_sockets == 0`:
  - a. TLS to 127.0.0.1:14330 with hostname localhost + the injected CA succeeds; TLS version ≥1.2 recorded; `encrypt_option='TRUE'` for our session.
  - b. Negatives, each with LOGIN7 count == 0 from the forwarder counter:
    - wrong expected hostname rejected;
    - CA file of a different CA rejected;
    - client encryption-off request refused by our client.
  - c. Login as autorag_ro; the least-privilege check gives SELECT=1, INSERT/UPDATE/DELETE/ALTER/CONTROL/EXECUTE=0, and the connector reports verified.
  - d. The AST-guarded SELECT row counts equal the fixture counts.
  - e. Write blocked twice: by sql_guard before sending, and at the server — a raw INSERT into `ro_write_probe` inside BEGIN TRAN gets a permission error (then ROLLBACK), and the probe row count is still 0.
  - f. A halt during a live query discards rows, writes the compensating audit row, and `verify_chain()` stays True.
  - g. Password leak count == 0 (D8). The listener evidence (D1) is recorded. Each step has its audit rows.
- **S6 (worker):** G1-EVIDENCE.md §10 "Live SQL (OWNER-SQL-01, loopback scope)" with quoted outputs, the evidence_scope label, the OWNER-SQL-02 carried item and its contents. Commit `wo-g1-sql-s6`, push to the private repo, CI green with the live test skipped.
- **S7 review:** Tier-F on S5/S6 — 2 auditors from families other than the worker's, a rebuttal round, a result challenge, then the PM judges.
  - PASS → a worker writes the PM stamp "G1 EXIT PASS (live_engine_loopback_project_pki; OWNER-SQL-02 carried)".
  - The fixture stays in place for later gates; the owner can run `-Undo` at any time.

## 4. Risks
- R1: SQL Server rejects the certificate and the service fails to start. Mitigation: legacy CSP, CN+SAN profile, and auto-revert within 60 s.
- R2: impact on the owner's other apps. Mitigation: no ForceEncryption, no LAN listener, one restart (~1 min), and an exact-state undo. Other apps that use shared memory or named pipes are unaffected by the TCP change.
- R3: python-tds 1.17.1 behaviour with SQL 2022 RTM. Mitigation: any difference is reported, never hidden.
- R4: certificate lifetime of 90 days. It is documented, and `-Undo` removes it.
- R5: Check 12. Keep banned admin phrases out of WO-*.md and of `autorag/proofs/*.py`; the setup script lives in PROJECT_HQ/tools (not scanned) and is labelled as test-fixture server setup.

## 5. Done
- `proof_g1_live_sql.json` is PASS with a–g all true.
- CI green, the Tier-F review PASS, and the PM stamp written.
- OWNER-SQL-02 recorded as carried.

## 6. Binding amendments from plan challenge round 2 (these override §1–§5 where they conflict)
- **A1 (N1) TLS-aware forwarder counter.** The counter parses TDS packet framing only until the first non-TDS byte (TLS content type 0x14–0x17); after that it counts opaque bytes per direction. It records `cleartext_login7_count` (type 0x10 seen in clear) and `client_bytes_after_handshake`. Pass rules:
  - every case: `cleartext_login7_count == 0`;
  - negatives: `client_bytes_after_handshake == 0`;
  - positive: `client_bytes_after_handshake > 0`.
  - The parser must never break the pipe, and a unit test with captured bytes covers it.
- **A2 (N2) Encryption evidence.** Use `SELECT CONNECTIONPROPERTY('encrypt_option')` on the same connection that runs S5.c–e. Record the TLS version client-side (`get_protocol_version_name()`, expected TLSv1.2). No server-state permission is granted to autorag_ro.
- **A3 (N3) Client config guard.** Rename the encryption-off negative to "client config guard: no socket opened" and assert forwarder accepted == 0. Add a test pinning that `connect_tds_tls` always passes `cafile` and `enc_login_only=False` and exposes no parameter for either.
  - Server OFF/NOT_SUP refusal stays covered by synthetic OI-35, with the python-tds code paths cited (tds_session.py:1289-1314).
  - Residual stated plainly: with ForceEncryption=0, a non-product client that does not request encryption can still connect in clear; only our client is proven.
- **A4 (N4, N8) Executor design.**
  - Define one internal executor interface (`_execute(sql, params, timeout)` → rows; `_probe()` for test_connection) that both the SQLite/SQLAlchemy path and the new `TdsReadOnlyExecutor` implement. `test_connection`/`execute_query` keep ONE gate path: AST guard, verification gate, post-audit halt re-check, compensating row.
  - The TDS path passes pytds `timeout=<query timeout>` and opens one connection per operation, never reused beyond one operation.
  - `LoopbackForwarder.stop()` shuts down active sockets and is registered with `EgressGuard.halt`.
  - S5.f trigger: a test-only slow query (`WAITFOR DELAY '00:00:05'` inside a SELECT allowed only in the proof's own query list, passed through sql_guard) plus `guard.halt()` from another thread after 1 s. Proven: rows discarded, the `result_discarded_on_halt` row written, the forwarder socket closed, and `verify_chain()` True.
  - If sql_guard rejects WAITFOR, use a long cross-join SELECT on the fixture instead and state which one was used.
- **A5 (N5) Settings.**
  - Reuse `sql_connections[].server`; do NOT add `host`. Port is per-connection `sql_connections[].port`, falling back to `sources.port` when absent (one rule, documented).
  - Add a typed validator for connection items (server, port, database, tls_cafile, expected_hostname, required types/ranges), with metadata in the schema type block plus strings.en.yaml, then restamp.
  - `for_sql_server` uses the TDS path only when `sources.sql_driver == "python-tds"` AND `python_tds_enabled` AND `sql_server_enabled`, and refuses otherwise. The proof overlay sets `sql_driver: python-tds`.
- **A6 (N7) Override safety.**
  - The allowlist of exactly 2 keys (`sources.sql_server_enabled`, `sources.python_tds_enabled`) and the only allowed value `true` are coded constants. A file holding any other key, or any non-boolean value, is refused.
  - Every other locked/safety-floor check stays. There is no environment-variable or user_config route.
  - Allowed loaders are exactly `autorag/proofs/prove_g1_live_sql.py` and `autorag/tests/test_live_sql_proof.py`, enforced by a grep test over the app entry points.
  - One ConfigService instance is passed through every connector/forwarder/guard/sql_guard call in the proof, with a test asserting no fresh `ConfigService()` is built on that path.
- **A7 (N6, N9, N12, N14) Setup script hardening.**
  - Whole-script try/catch, restoring from the state file on ANY failure.
  - The state file is write-once: refuse to run if it already exists, unless `-Undo` is given.
  - Health check: service Running, 127.0.0.1:14330 LISTEN, and the SQL error log since the restart has no certificate or port-bind error. If the revert fails, print plain manual recovery steps.
  - Pre-check LoginMode and `sa.is_disabled`, and record them. If `sa` is enabled, stop and tell the owner; it is never changed silently.
  - PFX is password-protected with a random password, imported via `Import-PfxCertificate -Password <SecureString>` (no password on a command line), and the PFX is deleted after import.
  - `-Undo` also drops `AutoRAG_G1_Test` and the `autorag_ro` user/login, and deletes the cert from LocalMachine\My.
  - The PM approves the exact run commands (setup and D5 SQL: `sqlcmd -E -S lpc:.\SQLEXPRESS -b -i <file>` or equivalent) as well as the files.
- **A8 (N10, N11, N13) Permissions & data.**
  - S4 checks the exact query `HAS_PERMS_BY_NAME(DB_NAME(),'DATABASE','SELECT')` = 1 for autorag_ro; the fallback is `GRANT SELECT ON DATABASE::AutoRAG_G1_Test TO autorag_ro`.
  - Residual recorded: autorag_ro can see other database names and the guest-enabled system DBs (`public` role); the proof scope is AutoRAG_G1_Test only.
  - Expected row counts are computed from `f1_retail.py` at proof time, never constants. The SQL file states the counts it inserts.
