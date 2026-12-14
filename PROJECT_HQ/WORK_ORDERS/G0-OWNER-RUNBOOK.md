# WO-G0 Owner Runbook — `PUB-FEAS-023` (Remaining 3 Windows Power/Auth States)

Run from `C:\Users\lenovo\Desktop\Auto_RAG` in PowerShell as a standard user (no admin needed).

## 1. `locked_screen`
1. Paste and run: `autorag_staging\python\python.exe -m autorag.proofs.prove_pub_feas_023 --state locked_screen --out PROJECT_HQ\WORK_ORDERS\g0_evidence\proof_pub_feas_023.json`
2. Press `Win+L` immediately to lock the screen, wait 2 minutes, then unlock.
3. **Pass looks like:** JSON output shows `"locked_screen": {"task_executed": true, "vault_accessible": true, "status": "PASS"}` (or `catch_up_on_wake` fallback recorded if blocked).

## 2. `sleep_wake`
1. Paste and run: `autorag_staging\python\python.exe -m autorag.proofs.prove_pub_feas_023 --state sleep_wake --out PROJECT_HQ\WORK_ORDERS\g0_evidence\proof_pub_feas_023.json`
2. Put the PC to Sleep immediately, wait 2 minutes, then wake and sign back in.
3. **Pass looks like:** JSON output shows `"sleep_wake": {"task_executed": true, "vault_accessible": true, "status": "PASS"}` (or `catch_up_on_wake` fallback recorded).

## 3. `signed_out`
1. Paste and run: `autorag_staging\python\python.exe -m autorag.proofs.prove_pub_feas_023 --state signed_out --out PROJECT_HQ\WORK_ORDERS\g0_evidence\proof_pub_feas_023.json`
2. Sign out of Windows immediately, wait 2 minutes, then sign back in.
3. **Pass looks like:** JSON output records `task_executed` and `vault_accessible` separately (if `false`, `fallback_action` is `"catch_up_on_wake (PUB-WAKE-004)"`).

## 4. Cleanup (Run After All 3 States)
1. Paste and run: `autorag_staging\python\python.exe -m autorag.proofs.prove_pub_feas_023 --cleanup --out PROJECT_HQ\WORK_ORDERS\g0_evidence\proof_pub_feas_023.json`
2. **Pass looks like:** Output prints `PUB_FEAS_023_CLEANUP_OK` and removes the synthetic test credential and scheduled tasks.
