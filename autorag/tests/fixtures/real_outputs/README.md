# Captured Real Outputs for WO-G1-SQL Behavior Tests (S2 fix2)

All files in this directory were captured directly from real Windows 10/11 + SQL Server 2022 Express (`MSSQL16.SQLEXPRESS`) read-only commands on 2026-12-15 so fake ops in `PROJECT_HQ/tools/test_sql_fixture_behavior.ps1` match real OS output formats verbatim:

1. `certutil_v_store_csp.txt` — captured from `certutil.exe -user -v -store My <thumb>` on a throwaway RSA-2048 leaf-only PFX imported with `-csp "Microsoft Enhanced RSA and AES Cryptographic Provider" NoRoot` into `Cert:\CurrentUser\My` (immediately deleted with `Remove-Item -DeleteKey` afterwards). Confirms `Provider = Microsoft Enhanced RSA and AES Cryptographic Provider` and `KeySpec = 1 -- AT_KEYEXCHANGE` appear only with `-v`.
2. `icacls_readback.txt` — captured from `icacls.exe <scratch_temp_file> /grant "NT Service\MSSQL$SQLEXPRESS:R"` followed by `icacls.exe <scratch_temp_file>` (user profile path replaced by `<TEMP>`; user names by `<USER>` and SIDs by `<SID>` where present; temp file deleted; `test_fixtures_have_no_user_identifiers` greps this directory for user-profile paths, domain SIDs and the current user name). Confirms uppercase `NT SERVICE\MSSQL$SQLEXPRESS:(R)` formatting.
3. `netsh_excludedportrange.txt` — captured verbatim from `netsh.exe int ipv4 show excludedportrange protocol=tcp`.
4. `sys_messages_1033.json` — captured read-only from `sqlcmd -E -S lpc:.\SQLEXPRESS` querying `sys.messages` (`language_id = 1033`) for IDs `17120, 17182, 26013, 26014, 26018, 26022, 26023, 26024`.
5. `winevent_26018_sample.txt` — captured read-only from `Get-WinEvent -FilterHashtable @{ LogName='Application'; ProviderName='MSSQL$SQLEXPRESS'; Id=26018 } -MaxEvents 1`.
