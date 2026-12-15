# AutoRAG Owner Check — Scheduled Refresh, Vault & Offline Airplane Mode (No Admin Needed)

This check tests (A) whether Windows can run a background AutoRAG refresh and read a temporary test key while your PC is locked, asleep, or signed out, and (B) a 5-minute offline soak with Airplane mode turned on. No administrator rights are needed.

## Before You Start (Open PowerShell Once)
1. Press the **Windows key**, type **PowerShell**, and click **Windows PowerShell** (do **not** choose "Run as administrator").
2. Copy-paste this line and press **Enter**:
   ```powershell
   cd C:\Users\lenovo\Desktop\Auto_RAG
   ```

---

## Step 1 — Locked Screen Test (~5 minutes)
1. Copy-paste and press **Enter** (schedules a test 3 minutes ahead and exits right away):
   ```powershell
   autorag_staging\python\python.exe -m autorag.proofs.prove_pub_feas_023 --state locked_screen --out PROJECT_HQ\WORK_ORDERS\g0_evidence\proof_pub_feas_023.json
   ```
2. **You should see:** `"status": "SCHEDULED"` with a clock time (for example `"scheduled_local_hhmm": "09:05"`).
3. Lock your PC right away (**Win + L**). Stay locked until **2 full minutes AFTER** that clock time (for example `09:07`), then unlock. *(Why 2 full minutes? The collector only accepts tasks that ran within 45 seconds of the scheduled time, so waiting 2 full minutes proves the task ran while locked, not after you unlocked.)*

## Step 2 — Sleep & Wake Test (~5 minutes)
1. Copy-paste and press **Enter**:
   ```powershell
   autorag_staging\python\python.exe -m autorag.proofs.prove_pub_feas_023 --state sleep_wake --out PROJECT_HQ\WORK_ORDERS\g0_evidence\proof_pub_feas_023.json
   ```
2. **You should see:** `"status": "SCHEDULED"` with a clock time.
3. Put your PC to **Sleep** (Start → Power → Sleep). Keep it asleep until **2 full minutes AFTER** that clock time, then wake and sign in.

## Step 3 — Signed Out Test (~5 minutes)
1. Copy-paste and press **Enter**:
   ```powershell
   autorag_staging\python\python.exe -m autorag.proofs.prove_pub_feas_023 --state signed_out --out PROJECT_HQ\WORK_ORDERS\g0_evidence\proof_pub_feas_023.json
   ```
2. **You should see:** `"status": "SCHEDULED"` with a clock time. Because the command already exited, signing out will **not** cancel the test.
3. **Sign out** of Windows (Start → your name → Sign out). Stay signed out until **2 full minutes AFTER** that clock time, then sign back in and reopen PowerShell (`cd C:\Users\lenovo\Desktop\Auto_RAG`).

## Step 4 — Collect & Save All Scheduled-Refresh Results
1. Copy-paste and press **Enter**:
   ```powershell
   autorag_staging\python\python.exe -m autorag.proofs.prove_pub_feas_023 --collect --out PROJECT_HQ\WORK_ORDERS\g0_evidence\proof_pub_feas_023.json
   ```
2. **Pass looks like:** All 4 states (`signed_in`, `locked_screen`, `sleep_wake`, `signed_out`) show either `"status": "PASS"` or `"status": "FAIL_FALLBACK_REQUIRED"` with `"fallback_action": "catch_up_on_wake (PUB-WAKE-004)"` (which is a valid recorded outcome telling AutoRAG to catch up on wake). None should say `"PENDING_OWNER"`.

## Step 5 — Clean Up Temporary Test Tasks & Key
1. Copy-paste and press **Enter**:
   ```powershell
   autorag_staging\python\python.exe -m autorag.proofs.prove_pub_feas_023 --cleanup
   ```
2. **Pass looks like:** Output ends with `PUB_FEAS_023_CLEANUP_OK` and `"cleanup_ok": true`.

---

## Step 6 — Disconnected Airplane Mode Offline Soak (~5 minutes)
1. Turn **ON** Windows **Airplane mode** (click the Wi-Fi/Network icon in the bottom-right taskbar → click **Airplane mode**). No admin rights needed.
2. Copy-paste and press **Enter**:
   ```powershell
   autorag_staging\python\python.exe -m autorag.proofs.prove_zero_egress --mode offline_soak --duration-min 5 --require-disconnected --out PROJECT_HQ\WORK_ORDERS\g0_evidence\proof_offline_5min_airplane.json
   ```
3. Wait about 5 minutes until the command finishes.
4. **Pass looks like:** Output JSON shows `"observation_mode": "guard-active, disconnected"`, `"nic_disconnected": true`, `"non_allowlisted_sockets": 0`, and `"status": "PASS"`.
5. Turn **OFF** Airplane mode when done.

---

## If Something Fails
- **"Access is denied" or `"cleanup_ok": false`:** Do not run as administrator. Copy the exact error text and share it with the PM/engineer.
- **A state still shows `"PENDING_OWNER"` after Step 4:** Wait 1 more minute past the scheduled time and run Step 4 (`--collect`) again — earlier results are never erased.
- **Step 6 fails with `"network_disconnected_required": false`:** Make sure Airplane mode is turned ON (and any Ethernet cable is unplugged), then re-run Step 6.
