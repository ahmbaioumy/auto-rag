# WO-G1-SQL — Live Read-Only SQL Server TLS Proof on the Dev PC's SQLEXPRESS (OWNER-SQL-01 → G1 EXIT)

Status: v6 (PM Opus, 2026-12-15). This is a complete, self-contained plan that supersedes v3 (repo file, SHA 38b6c21c…) and the v4/v5 delta drafts. Tier-F: SQL/security, credentials, engine code, gate exit. It needs a different-family plan review and a PM stamp before any step runs (OWN-20).

## 0. Authority (verbatim)
- Owner, 2026-12-15:
  - "you may test on my PC server for check as u will test as well for the data creation sampled"
  - "Use it, gently (Recommended)"
  - "Yes, close G1; network test later (Recommended)"
  - "i need you to avoid me in any tech testing and u may run worker for this as i have no tech background"
  - "i need you to run the SQL test u missed and i can approve the admin so we clear G1"
- Parent PM ruling, 2026-12-15 (it reverses ruling A):
  - G1 exit returns to the original WO-G1-plan.md §8 and Risk 2: live read-only SQL Server TLS with server-side encryption on the real local SQLEXPRESS instance.
  - The LocalDB engine proof is not needed. It has not been built, so it is dropped.
  - OWNER-SQL-02 keeps only the company-network part.
  - The owner's ONLY action is clicking "Yes" on the Windows admin prompt(s): no reading, no typing, no passwords, and ONE prompt as the target.
  - Minimum change: no forced encryption, TCP on loopback only, settings backed up, automatic rollback, one-command undo, and before/after checks that the 14 databases are untouched.
- OWN-19 note (recorded in the evidence): the admin step is a one-time setup of a test fixture on the dev PC, standing in for the company's IT-managed SQL Server. It is not a product requirement; the product itself still needs zero admin.

## 1. Facts (read-only, PM + standard-user investigation)
- Instance `SQLEXPRESS` = `MSSQL16.SQLEXPRESS`, SQL Server 2022 RTM 16.0.1000.6. Service `MSSQL$SQLEXPRESS` runs as `NT Service\MSSQL$SQLEXPRESS`, state Running.
- 14 user databases, about 2.7 GB. The owner's Windows user is sysadmin (`IS_SRVROLEMEMBER('sysadmin')=1`, non-elevated).
- LoginMode = 2 (mixed) already, so it is not changed.
- `Tcp\Enabled=0`, `Np\Enabled=0`, `ListenOnAllIPs=1`. IP12 = 127.0.0.1 (disabled), IP8 = the LAN address 192.168.0.168. IPAll `TcpDynamicPorts="0"`. `Certificate` is empty, `ForceEncryption=0`.
- Engine (WO-G1-SQL S1 988434f/7a9cb0d + WO-G1-REUSE a443426):
  - `TdsReadOnlyExecutor` exists, with the TLS-aware forwarder counter, `LoopbackForwarder.stop()`, the proof-only unlock and `prove_g1_live_sql.py`.
  - TLS name and chain checks use pyca `cryptography.x509.verification` with the strict RFC 5280 profile, and message IDs MSG-TDS-04..08.
  - The test-certificate generator is in `autorag/testsupport/tds_fixtures.py`.

## 2. Design
- **D1 Network (admin script).**
  - Set `Tcp\Enabled=1` and `ListenOnAllIPs=0`.
  - IP12 (127.0.0.1): `Enabled=1`, `TcpPort=14330`, `TcpDynamicPorts=""`.
  - Every other IPn: `Enabled=0`. IPAll: `TcpPort=""`, `TcpDynamicPorts=""`.
  - Named Pipes is left unchanged (disabled).
  - Evidence via `psutil.net_connections` (standard user): 127.0.0.1:14330 is LISTEN; there is no listener on ::1, 192.168.0.168 or 0.0.0.0 for that port.
- **D2 Encryption without ForceEncryption.** ForceEncryption stays 0, so other apps are unaffected.
  - The server certificate is set, so the server encrypts any session that asks for it. Our client always asks: `connect_tds_tls` pins `cafile` and `enc_login_only=False`.
  - Evidence: `CONNECTIONPROPERTY('encrypt_option') = 'TRUE'` on the same connection that runs the read-only checks, plus the client TLS version (pytds pins TLSv1.2).
  - Stated plainly as a residual: because ForceEncryption=0, a non-product client that does not request encryption can still connect in clear. Only our client is proven.
- **D3 PKI (worker, standard user).**
  - Reuse `autorag/testsupport/tds_fixtures._generate_ephemeral_ca_and_server_cert`, extended with an optional IP SAN and a validity setting.
  - CA: RSA 2048; BasicConstraints ca=True critical; KeyUsage keyCertSign + cRLSign critical; SKI.
  - Leaf: CN=localhost; SAN DNS:localhost, IP:127.0.0.1; AKI; SKI; KeyUsage digitalSignature + keyEncipherment critical; EKU serverAuth; 90 days.
  - A second, unrelated CA is generated for the wrong-CA negative.
  - Files go under the gitignored `autorag_staging/sql_test_pki/`. The PFX for import is password-protected with a random password (in memory only) and is deleted after import.
- **D4 Admin script `PROJECT_HQ/tools/sql_test_fixture_admin.ps1`** — test-fixture setup on the dev PC; it stands in for company IT and is not a product step.
  - Written by a worker. The PM reviews it line by line.
  - A worker launches it elevated with `Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File',<script>,'-Mode','Apply','-ResultPath',<json>` and then waits for the result JSON. ONE UAC prompt.
  - It runs unattended. It takes no password and no typing, and never touches logins or databases.
  - Steps, all inside one try/catch → rollback:
    1. **Pre-checks.** Elevated? The target instance exists and is Running? The state file must NOT already exist (write-once; refuse otherwise unless `-Mode Undo`).
    2. **Save state** to `autorag_staging/sql_test_fixture_state.json`:
       - every SuperSocketNetLib Tcp/IPn/IPAll/Np value;
       - Certificate, ForceEncryption, LoginMode;
       - the thumbprints in LocalMachine\My;
       - service state;
       - the list of the 14 user databases with state and file sizes, read via `sqlcmd -E -S lpc:.\SQLEXPRESS -Q` (Windows auth, shared memory).
    3. **Import the certificate.** `Import-PfxCertificate -CertStoreLocation Cert:\LocalMachine\My -Password <SecureString from a file the worker wrote, ACL'd to the user, deleted after>`. Then grant `NT Service\MSSQL$SQLEXPRESS` Read on the private key, handling both CNG and CSP key locations, and verify the ACL.
    4. **Apply D1** and set `Certificate=<thumbprint lowercase>`.
    5. **Restart.** `Restart-Service MSSQL$SQLEXPRESS`, then wait up to 90 s for Running, then check:
       - 127.0.0.1:14330 is LISTEN;
       - the error log since the restart has no certificate or port-bind error;
       - a Windows-auth `SELECT 1` over TCP 127.0.0.1,14330 with `-N -C` is off-limits (it trusts any certificate), so the TCP check is the listener plus the error log only.
       - On any failure → restore the saved state, restart, verify, write the result `ROLLED_BACK`, and print plain manual recovery text if the restore itself fails.
    6. **Write the result JSON**: status, steps, timings, downtime seconds.
  - `-Mode Undo`, also one elevated run:
    - restore every saved value exactly;
    - remove the certificate from LocalMachine\My;
    - restart and verify;
    - delete the state file after a successful restore.
    - Test DB and login cleanup is done non-elevated by the fixture teardown (D5); the Undo result reminds the worker to run it first.
- **D5 Test database + read-only login** (worker, NON-elevated, Windows auth over shared memory `lpc:.\SQLEXPRESS`; the exact SQL file and command are PM-approved).
  - Creates `AutoRAG_G1_Test` (default file location) with the F1 synthetic tables from `autorag/fixtures/f1_retail.py` and an empty `ro_write_probe`.
  - Login `autorag_ro` with `CHECK_POLICY=ON` and default database AutoRAG_G1_Test. User mapped with db_datareader; DENY INSERT/UPDATE/DELETE/ALTER/EXECUTE at database scope.
  - The password is generated by the worker's fixture code with `secrets`: 32+ chars, 3 of 4 character classes, regenerated until met, length ≤ 128. It is passed as a pytds/SqlClient parameter into dynamic T-SQL via `QUOTENAME(@p,'''')`, never in arguments or files. The fixture then asserts the login exists.
  - The password is stored with `keyring` (service `autorag-sql`, user `autorag_ro`) in the user's Credential Manager. If keyring fails, STOP; there is no fallback.
  - Every SQL statement is scoped to `AutoRAG_G1_Test` or to server-level DDL for this one login only. A grep test checks that the SQL file contains no other database name and no `ALTER SERVER CONFIGURATION`, `sp_configure` or `xp_` calls.
  - Teardown (non-elevated): drop the database, drop the login, remove the keyring entry.
- **D6 Engine.** S1 is in place: one gate path, `TdsReadOnlyExecutor`, pytds `timeout=`, a connection per operation, forwarder stop registered with halt, `for_sql_server` requiring `sql_driver == python-tds` + `python_tds_enabled` + `sql_server_enabled`, and the proof-only unlock (exactly 2 keys, coded constants, allowed loaders prove_g1_live_sql.py and test_live_sql_proof.py, one ConfigService passed through).
  - Settings: the `sql_connections[]` entry is server=localhost, port=14330, database=AutoRAG_G1_Test, tls_cafile=the test CA, expected_hostname=localhost, all in `g1_config.yaml` `live_sql_proof`.
- **D7 OWNER-SQL-02 lock** (company network only).
  - `for_sql_server` and any config save that adds or enables a `sql_connections[]` entry whose server is NOT loopback must refuse (a new MSG-SQL id, plain English) unless `PROJECT_HQ/WORK_ORDERS/g1_evidence/proof_owner_sql_02.json` exists with status PASS and its SHA-256 is anchored in the manifest.
  - Loopback targets loaded through the proof-only override are allowed.
  - Tests: refused without the record; refused with a FAIL record; loopback proof path allowed; the lock key is locked in settings.
  - If this is too large for this WO, the worker stops and reports, and the exit stamp lists it as a blocking pre-G2 item.
- **D8 Leak and logging.** The python-tds logger runs at WARNING during the proof. The leak count is taken in-process over stdout/stderr, logs, the audit DB and the evidence JSON. It covers the plain password and the TDS-obfuscated form (nibble swap XOR 0xA5) and must be 0; only the count is recorded.

## 3. Steps
- **S2 (worker):** D3 + D4 script + D5 fixture/SQL file + D7 lock + the proof changes in §4. Add tests: fixture SQL grep; lock tests; admin-script static checks (no password parameter, write-once state, try/catch rollback present, Undo restores every saved key — checked with PowerShell AST/grep, NOT by running it).
  - Commit `wo-g1-sql-s2`.
  - Review: Tier-F, 2 auditors from families other than the worker's, plus one rebuttal round. The PM reviews the admin script line by line.
- **S3 (worker launches, owner clicks Yes once):**
  - Before: the worker records the 14-DB snapshot non-elevated.
  - The worker launches D4 Apply elevated and waits for the result JSON. The PM gives the parent PM one line in advance: when it runs and what the prompt says.
  - After: the worker records the 14-DB snapshot again; names, states and file sizes must match.
- **S4 (worker, non-elevated):** run D5 (database, login, password into keyring). Verify `HAS_PERMS_BY_NAME(DB_NAME(),'DATABASE','SELECT')=1` for autorag_ro via `EXECUTE AS LOGIN`; fallback `GRANT SELECT ON DATABASE::AutoRAG_G1_Test`.
- **S5 (worker):** run `prove_g1_live_sql` → `PROJECT_HQ/WORK_ORDERS/g1_evidence/proof_g1_live_sql.json`. Required, all through the EgressGuard with `non_allowlisted_sockets == 0`:
  - a. TLS to 127.0.0.1:14330 with hostname localhost + the test CA succeeds against SQL Server's own certificate. The client TLS version is recorded. `CONNECTIONPROPERTY('encrypt_option')='TRUE'` and `net_transport='TCP'` on the query connection.
  - b. Negatives, each with `cleartext_login7_count == 0` and `client_bytes_after_handshake == 0`, and each refused with its message ID:
    - wrong expected hostname (MSG-TDS-05);
    - the second CA as trust (OpenSSL chain failure / MSG-TDS-06);
    - client config guard: no socket opened.
  - c. Least privilege: SELECT=1; INSERT/UPDATE/DELETE/ALTER/CONTROL/EXECUTE=0; the connector reports verified.
  - d. AST-guarded SELECT counts equal the counts computed from `f1_retail.py`.
  - e. Write blocked by sql_guard before sending, AND at the server: a raw INSERT into `ro_write_probe` inside BEGIN TRAN gives a permission error, then ROLLBACK, and the probe count stays 0.
  - f. Halt during a live query: a slow SELECT, then `guard.halt()` after 1 s. Rows are discarded, the `result_discarded_on_halt` audit row is written, the forwarder socket is closed, `verify_chain()` is True, and the keeper session shows no autorag_ro request left in `sys.dm_exec_requests`.
  - g. Leak count == 0 (D8). Listener evidence (D1). Audit rows for each step.
  - h. Untouched: the 14-DB snapshot matches before and after. The registry diff contains only the D1/Certificate keys.
- **S6 (worker):** G1-EVIDENCE.md §10 "Live SQL (OWNER-SQL-01)" with quoted outputs, the OWN-19 note, the D2 residual, and OWNER-SQL-02 (company network: internal hostname/private-IP pinning, non-loopback forwarder, company CA chain/Windows trust store) with lock status.
  - Commit and push to the private repo; CI green with the live test skipped (explicit marker `AUTORAG_LIVE_SQL=1` not set).
  - Add the bridge-free new tests, test_live_sql_proof and test_engine_import_guard to g1-ci.yml and update test_ci_workflow.
- **S7:** Tier-F result review (2 auditors from other families + rebuttal + result challenge), then the PM judges. PASS → a worker writes the stamp "G1 EXIT PASS (OWNER-SQL-02 carried: company network)". The fixture stays; `-Mode Undo` plus teardown are documented as one command each.

## 4. Proof-file changes (prove_g1_live_sql.py, from the S1 version)
- `_EVIDENCE_SCOPE = "live_sqlexpress_loopback_server_tls"`.
- encrypt_option is read on the query connection, and its pass rule is TRUE.
- Add net_transport and the S5.h check.

## 5. Risks
- R1: SQL Server rejects the certificate, so the service fails to start and the 14 DBs are offline. Mitigation: the RFC 5280 profile with the private key ACL verified, automatic rollback within 90 s, and manual recovery text.
- R2: downtime. One restart, 30–90 s. The parent PM tells the owner in advance; a rollback or Undo adds one more restart.
- R3: python-tds 1.17.1 vs SQL 2022 RTM TLS quirks (original Risk 2). Any difference is reported and never hidden; if TLS fails, G1 EXIT stays HOLD.
- R4: UAC prompt not answered, or answered No. The worker reports `NO_ELEVATION`, nothing changes, and the PM informs the parent.
- R5: Check 12. Keep banned phrases out of WO-*.md and autorag/proofs. The admin script sits in PROJECT_HQ/tools; its admin nature is NOT hidden and is declared in §0 and in the evidence as a dev-PC fixture step (OWN-19 note).
- R6: credential vault. An elevated process is never used for keyring; all keyring access is non-elevated.

## 6. Done
- proof_g1_live_sql.json PASS for a–h.
- 14 DBs untouched.
- CI green.
- Tier-F PASS.
- Stamp written.
- OWNER-SQL-02 lock (or the blocking pre-G2 item) recorded.

# WO-G1-SQL plan v7 amendments (binding on top of v6; PM Opus 2026-12-15)
Source: v6 review (agy Neon), scratchpad SQL-V6REV.md. All 7 majors + minors accepted. Where v7 and v6 conflict, v7 wins.

- **E1 Certificate & key (D3/D4.3).**
  - Leaf SAN adds `DNS:<computername>` (read at run time via `$env:COMPUTERNAME`/`socket.gethostname()`, today DESKTOP-BAIO) next to DNS:localhost and IP:127.0.0.1. The client still pins `localhost`.
  - Import with `certutil -f -p <pw> -csp "Microsoft Enhanced RSA and AES Cryptographic Provider" -importpfx My <pfx>` (legacy CSP key; SQL 2022 RTM-safe). The private-key ACL is granted on the CSP key file under `C:\ProgramData\Microsoft\Crypto\RSA\MachineKeys\<UniqueKeyContainerName>`. Read it back and assert the service SID has Read.
  - PFX password: the worker (non-elevated) generates it with `secrets`, and writes it DPAPI-protected with CurrentUser scope (`[Security.Cryptography.ProtectedData]::Protect`, the same user as the elevated split token) to `autorag_staging/sql_test_pki/pfx.pw.dpapi`. The elevated script unprotects it in memory.
  - The `.pfx` and the `.dpapi` files are deleted in `finally` (success, rollback or crash). The worker verifies they are gone afterwards. The CA private key is deleted after the leaf is issued; the CA cert (public) stays for the client.
- **E2 Launch (D4).**
  - The script takes explicit absolute parameters `-Mode`, `-PfxPath`, `-PfxPasswordPath`, `-StatePath`, `-ResultPath`, `-RepoRoot`, built by the worker with every path in embedded double quotes. Inside, the script uses only absolute paths (no reliance on the CWD, which becomes System32 when elevated).
  - The worker uses `Start-Process ... -Verb RunAs -PassThru` and waits on the process with a bounded timeout of 10 min. Then:
    - catch `Win32Exception` 1223 → `NO_ELEVATION` (nothing changed);
    - process exited and no result JSON → `CRASHED`: the worker re-reads the state file and reports, and the PM decides (an Undo prompt may then be needed: a 2nd click, only on failure).
- **E3 Post-restart verification (D4.5).** Poll for up to 120 s after `$restartStart` via `Get-WinEvent -FilterHashtable @{LogName='Application'; ProviderName='MSSQL$SQLEXPRESS'; StartTime=$restartStart}` (elevated). Also read ERRORLOG (path from `MSSQLServer\Parameters` `-e`) with FileShare.ReadWrite, as UTF-16LE.
  - PASS requires positive markers: 26013/26018-style certificate-loaded message ("successfully loaded for encryption"), plus "Server is listening on [ 127.0.0.1 <ipv4> 14330]", plus the service Running, plus `psutil`/`Get-NetTCPConnection` LISTEN on 127.0.0.1:14330 only.
  - Fail fast on certificate-load or bind errors (e.g. 26014, 17182, 17120, 26024) or on a timeout → rollback.
  - The exact event IDs and texts are confirmed from the actual log by the worker in S2 dry reading (read-only, no change). The script matches the message text, not only IDs.
- **E4 Rollback / Undo.**
  - The state JSON stores each registry value with its kind (`REG_DWORD`/`REG_SZ`) and exact data, including `""`. Restore uses the same kind.
  - Rollback deletes the imported certificate and its key (`certutil -delstore My <thumb>`; verify the MachineKeys file is gone).
  - Restart only if registry changes were already written; if the failure was before them, there is no restart.
  - State file: kept after Apply (needed for Undo); after a verified rollback it is renamed to `.rolled_back.json`; after a failed rollback it is kept and `MANUAL_RECOVERY` is printed in plain words.
- **E5 14-DB safety.** Before and after snapshots use non-elevated `sqlcmd -E -S lpc:.\SQLEXPRESS` (read-only SELECTs on `sys.databases`/`sys.master_files`). After the restart, wait up to 300 s until all 14 user DBs are `ONLINE` before comparing. Names, states, recovery models and file sizes must match.
- **E6 D5 tooling.**
  - The worker's Python (non-elevated) generates the login password with `secrets` and writes it to `keyring`.
  - A non-elevated PowerShell helper `PROJECT_HQ/tools/sql_test_fixture_db.ps1` reads the password from **stdin**, opens `System.Data.SqlClient` with `Server=lpc:.\SQLEXPRESS;Integrated Security=SSPI`, and runs the fixture SQL. The password goes in only as a `SqlParameter` `@p` into `DECLARE @s nvarchar(max) = N'CREATE LOGIN ' + QUOTENAME(N'autorag_ro') + N' WITH PASSWORD = ' + QUOTENAME(@p, '''') + ...; EXEC sp_executesql @s`. It asserts the login exists.
  - Data load: the F1 rows are passed from Python as JSON on stdin (no file), inserted via parameterized INSERTs.
  - Teardown: `ALTER DATABASE [AutoRAG_G1_Test] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; DROP DATABASE; DROP LOGIN [autorag_ro]`, then remove the keyring entry.
  - The path is `autorag/tests/fixtures/f1_retail.py` (v6 typo fixed).
- **E7 Proof and engine fixes (§4 additions).**
  - S5.b: each negative asserts its specific message ID (MSG-TDS-05 wrong host; MSG-TDS-06 wrong CA at the pyca layer, `OpenSSL.SSL.Error` at connect) — no bare `except Exception`.
  - D8 leak: also count the TDS-obfuscated password (nibble swap then XOR 0xA5, UTF-16LE), and capture all `logging` output via a root handler during the proof.
  - S5.f: fix `sql_connector.py` so that when `guard.halt()` fires during `_execute` (`EgressBlockedError`), `execute_query` still writes `result_discarded_on_halt`. Add a unit test. The proof asserts `len(discarded_rows) >= 1`.
  - Slow query: `WAITFOR DELAY '00:00:05'; SELECT ...` cannot pass sql_guard (it is not a SELECT), so use a SELECT-only slow query that the AST guard accepts and that takes ≥ 3 s. Examples: a cross join on `sys.all_objects` limited by TOP, or a recursive CTE with a high count. The worker measures it (≥ 3 s) before use.
  - The "keeper session" is replaced by a non-elevated `lpc:` Windows-auth check query on `sys.dm_exec_requests` (no autorag_ro request remains after the halt).
- **E8 D7 lock specification.**
  - Lock point: `sql_connector.py` `for_sql_server` (≈:575) and the `config.py` save/validate path for `sql_connections[]` (≈:346-376). The rule is "adds or updates" (there is no `enabled` field).
  - The evidence anchor is a new top-level `evidence_anchors` map in `offline_manifest.json`, covered by `manifest_anchor.sha256` — NOT `assets[]`.
  - Paths live in `autorag/config/g1_config.yaml` (literal-scan safe).
  - New key `sql.owner_sql_02_required` (bool, default true, LOCKED) in config.schema.yaml + default.yaml + MSG-SQL-xx in strings.en.yaml, followed by a kit restamp (`restamp_kit.py`, `build_v64_bundle.py --check`, `check_kit.py`).
  - Tests: no record → refused; FAIL record → refused; loopback proof path via the override → allowed; the locked key cannot be changed by a settings save.
- **E9 Wording.** S6: drop "bridge-free". It is now "add the new tests (lock, fixture SQL grep, admin-script static checks), test_live_sql_proof and test_engine_import_guard to g1-ci.yml".
- **E10 Undo is documented, not run in this WO.** One elevated command is documented: `Start-Process powershell -Verb RunAs ... -Mode Undo`. It is only run if the owner or PM later asks, or on failure.

# WO-G1-SQL plan v8 amendments (binding on top of v6 + v7; PM Opus 2026-12-15; plan review round 3)
Sources: SQL-V7REV.md (agy Neon), SQL-V7CHAL.md (claude-alt Opus). All accepted. v8 wins over v7, and v7 over v6.

- **F1 Certificate lifetime (blocker).** The CA and the leaf are valid for 10 years. The expiry date is recorded in G1-EVIDENCE §10 and in the exit stamp.
  - The admin manual note (G1-EVIDENCE §10) says: "SQLEXPRESS uses a test certificate until <date>. Run the Undo command before then, or replace the certificate."
  - The proof also adds a check: the leaf `notAfter` is at least 9 years ahead.
  - After S7 PASS, the PM offers the parent an optional same-day Undo (a 2nd click, the parent's choice). The plan does not require it.
- **F2 Key deletion (blocker).**
  - Before any removal, capture `UniqueKeyContainerName` (from `$cert.PrivateKey.CspKeyContainerInfo`) and the thumbprint.
  - Delete with `Remove-Item "Cert:\LocalMachine\My\$thumb" -DeleteKey`. If the MachineKeys file still exists, run `certutil -delkey -csp "Microsoft Enhanced RSA and AES Cryptographic Provider" <KeyContainerName>`. Then verify both the certificate and the key file are gone.
  - Always delete by the saved thumbprint, never by subject (an unrelated CN=localhost certificate 55F6182C…F4 exists). A static test checks this.
- **F3 PFX.**
  - Leaf-only PFX (`pkcs12.serialize_key_and_certificates(..., cas=None)`), imported with `certutil -f -p <pw> -csp "Microsoft Enhanced RSA and AES Cryptographic Provider" -importpfx My <pfx> NoRoot`.
  - The password is `secrets.token_hex(24)` (alphanumeric). It is DPAPI CurrentUser-protected by the worker via PowerShell `Add-Type -AssemblyName System.Security` + `ProtectedData::Protect` (stdin in, file out), since Python has no pywin32.
  - Residual m1: the PFX password appears briefly on the certutil command line. This is documented as accepted (one-time throwaway; the key ends in MachineKeys anyway; D8 does not scan for it).
  - After import, assert provider = "Microsoft Enhanced RSA and AES Cryptographic Provider" and KeySpec = 1 (`certutil -store My <thumb>`) BEFORE any registry write; a failure here means rollback without a restart.
  - Grant the ACL with `icacls <MachineKeys file> /grant "NT Service\MSSQL`$SQLEXPRESS:R"`, then read it back.
- **F4 Positive start markers (E3 replaced).** PASS needs all four since `$restartStart`:
  - event 26013 whose message contains our thumbprint (case-insensitive);
  - NO event 26018 (self-generated certificate);
  - event 26022 for exactly `127.0.0.1` port 14330, and no other "listening on" line for TCP;
  - the service is Running and the listener is on 127.0.0.1:14330 only.
  - Fail fast on 26014/17182/17120/26024 or the 120 s timeout.
- **F5 Slow query (blocker).**
  - D5 creates a proof-only table `ro_slow_probe` (n INT, 2,000 rows) in AutoRAG_G1_Test.
  - The proof allowlist = F1_ALLOWED_TABLES + `ro_slow_probe` (proof only; no engine default change).
  - The query is `SELECT SUM(CAST(a.n AS BIGINT) + b.n + c.n) AS s FROM ro_slow_probe a CROSS JOIN ro_slow_probe b CROSS JOIN ro_slow_probe c`.
  - It must pass `validate_and_bound_sql(..., dialect="tsql")` (unit test) and is measured ≥ 3 s in S4 before the proof. If it is under 3 s, raise the row count (config) and re-measure.
  - The sys.dm_exec_requests check polls every 1 s for up to (measured query time + 15 s). It records the time until there is no `autorag_ro` request; PASS when it is reached within the bound.
  - Remove the sys.all_objects and recursive-CTE examples.
- **F6 Admin script pre-checks and static tests.**
  - Service names always in single quotes (`'MSSQL$SQLEXPRESS'`, `'NT Service\MSSQL$SQLEXPRESS'`, or a backtick-escaped `$`); a static test checks this.
  - Find the 127.0.0.1 IPn by its `IpAddress` value, not by the name IP12.
  - Re-check right before writing that port 14330 is free and not in `netsh int ipv4 show excludedportrange protocol=tcp`; if either fails, stop with no change.
  - E2 timeout: never kill the elevated process. Report `TIMEOUT_RUNNING` and keep waiting for the result file up to 30 min, then the PM decides.
  - On `NO_ELEVATION`, the worker deletes the .pfx and .dpapi files.
- **F7 Proof gating.** S5 passes only when `proof_g1_live_sql.json` has `status == "PASS"` (exit 0 alone is not enough, since LIVE_SQL_NOT_CONFIGURED also exits 0).
- **F8 Names and protocol.**
  - The locked key is `sources.owner_sql_02_required` (the SQL keys live under `sources`).
  - `sql_test_fixture_db.ps1` reads ONE JSON object from stdin: `{"op":"setup"|"teardown","password":...,"rows":{...}}`, and never echoes it.

# WO-G1-SQL plan v9 amendments (binding on top of v6+v7+v8; PM Opus 2026-12-15)
Sources: SQL-V8REV.md (Neon high: PASS + 4 minors), SQL-V8CHAL.md (claude-alt Opus high: FAIL, 3 majors + 5 minors). All accepted. Later delta wins.

- **G1 PKI key hygiene (major 1).**
  - The PFX is built from the key held in memory. No server or CA private key is ever written to disk in plaintext; if a helper writes `srv.key`, it is deleted in the same `finally`.
  - Post-check: no file containing "PRIVATE KEY" exists under `sql_test_pki/`, and the worker reports the grep output.
  - Only `ca.pem` (public) remains. F3's wording "the key ends in MachineKeys anyway" is corrected: the only copy of the private key is the ACL'd MachineKeys key.
- **G2 Proof honesty (major 2).**
  - `non_allowlisted_sockets` is counted for real from the egress-refusal audit rows (`SocketGuard._audit_refusal`), as in prove_zero_egress.py; the hard-coded 0 is removed.
  - Expected refusals from the S5.b negatives are counted separately and labelled.
  - `listener.loopback_only` and the S5.h checks (registry diff, 14-DB snapshot) are part of `all_ok`.
  - Tests: a non-loopback listener, an unexpected refusal, or an h-mismatch each makes status FAIL.
- **G3 Slow query bounds (major 3).**
  - Size `ro_slow_probe` so the engine-measured time is between 10 and 25 s, below `query_timeout_sec` = 30. Start at 400 rows, then tune up or down; the row count is a proof config value.
  - Record `request_cleared_after_s` next to `measured_query_s`.
  - Claim "halt cancelled the server request" only if the request cleared at least 5 s before natural completion. Otherwise record `server_request_ran_to_natural_end` and do NOT fail. The required S5.f claims stay client-side: rows discarded, `result_discarded_on_halt`, socket closed, chain verified.
- **G4 Event texts.** S2 reads the message texts of 26013/26014/26018/26022/26023/26024/17120/17182 non-elevated from `sys.messages` (language_id 1033) over `lpc:`, not from the log. F4 matches the templates, filled in.
- **G5 Admin launch and order.**
  - Start the elevated script with `-WindowStyle Hidden`.
  - Write the state file to `<state>.tmp`, then rename it (atomic).
  - Order for rollback and Undo: restore the registry → read it back and compare → restart and verify (F4 markers inverted: a 26018 or no-cert start is allowed after restore) → only then delete the certificate and key.
  - Capture both `KeyContainerName` (for `certutil -delkey`) and `UniqueKeyContainerName` (for the file check).
- **G6 S5.e.** Assert server error number 229 (permission denied). The write probe uses a column list matching `ro_write_probe` (no NOT NULL trap).
- **G7 Minors (Neon).**
  - `sql_test_fixture_db.ps1` sets `[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)`, and Python sends `json.dumps(..., ensure_ascii=True)` (so the Arabic F1 data survives).
  - When the new locked key is added, update the counts in PRD.md, OWNER_DECISIONS.md and PROJECT_HQ/02_STRUCTURE.md (225 settings, 19 locked) before the restamp.

# Round-4 closure (2026-12-15): agy Neon PASS + claude-alt Opus PASS, no new blockers. Build must-fix list (binding for S2):
- State file rename uses `Move-Item -LiteralPath <state>.tmp -Destination <state> -Force`.
- `all_ok` explicitly includes `non_allowlisted_sockets == 0`, `listener.loopback_only` and the S5.h checks.
- G3: if a tuning run hits the 30 s timeout, wait until dm_exec_requests is clear before the next run. "Natural completion" = the S4 measured_query_s at the same row count, and the evidence states it.
- G5: hidden elevated window. The worker shows a non-elevated status line while it waits for the result. If the restart after a restore fails, KEEP the certificate and key and report CRASHED.
- G1: the leftover check greps for "PRIVATE KEY" and for *.key / *.pfx files, and reports the exit codes.
