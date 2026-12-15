# AutoRAG Owner Check — Scheduled Refresh & Password Vault (No Admin Needed)

This check tests whether Windows can run a background AutoRAG refresh and read a temporary test key from Windows Credential Manager while your PC is locked, asleep, or signed out. No administrator rights are needed.

## Before You Start (Open PowerShell Once)
1. Press the **Windows key**, type **PowerShell**, and click **Windows PowerShell** (do **not** choose "Run as administrator").
2. Copy-paste this line and press **Enter**:
   ```powershell
   cd C:\Users\lenovo\Desktop\Auto_RAG
   ```

---

## Step 1 — Locked Screen Test (~3 minutes)
1. Copy-paste and press **Enter** (this schedules a test 3 minutes from now and finishes right away):
   ```powershell
   autorag_staging\python\python.exe -m autorag.proofs.prove_pub_feas_023 --state locked_screen --out PROJECT_HQ\WORK_ORDERS\g0_evidence\proof_pub_feas_023.json
   ```
2. **You should see:** `"status": "SCHEDULED"` with a time (for example `"scheduled_local_hhmm": "09:05"`).
3. Lock your PC right away (**Win + L**). Wait until **1 minute after** that time, then unlock your PC.

## Step 2 — Sleep & Wake Test (~3 minutes)
1. Copy-paste and press **Enter**:
   ```powershell
   autorag_staging\python\python.exe -m autorag.proofs.prove_pub_feas_023 --state sleep_wake --out PROJECT_HQ\WORK_ORDERS\g0_evidence\proof_pub_feas_023.json
   ```
2. **You should see:** `"status": "SCHEDULED"` with a time.
3. Put your PC to **Sleep** (Start → Power → Sleep). Wait until **1 minute after** that time, then wake your PC and sign in.

## Step 3 — Signed Out Test (~3 minutes)
1. Copy-paste and press **Enter**:
   ```powershell
   autorag_staging\python\python.exe -m autorag.proofs.prove_pub_feas_023 --state signed_out --out PROJECT_HQ\WORK_ORDERS\g0_evidence\proof_pub_feas_023.json
   ```
2. **You should see:** `"status": "SCHEDULED"` with a time. Because the command already exited, signing out will **not** cancel the test.
3. **Sign out** of Windows (Start → your name → Sign out). Wait until **1 minute after** that time, then sign back in and reopen PowerShell (`cd C:\Users\lenovo\Desktop\Auto_RAG`).

## Step 4 — Collect & Save All Results
1. Copy-paste and press **Enter**:
   ```powershell
   autorag_staging\python\python.exe -m autorag.proofs.prove_pub_feas_023 --collect --out PROJECT_HQ\WORK_ORDERS\g0_evidence\proof_pub_feas_023.json
   ```
2. **Pass looks like:** Each of the 4 states (`signed_in`, `locked_screen`, `sleep_wake`, `signed_out`) shows `"status": "PASS"` (or `"FAIL_FALLBACK_REQUIRED"` with `"fallback_action": "catch_up_on_wake (PUB-WAKE-004)"`, which is also a valid recorded result — it tells AutoRAG to refresh automatically when you wake/sign in). None of the 4 states should say `"PENDING_OWNER"`.

## Step 5 — Clean Up Temporary Test Files & Key
1. Copy-paste and press **Enter**:
   ```powershell
   autorag_staging\python\python.exe -m autorag.proofs.prove_pub_feas_023 --cleanup
   ```
2. **Pass looks like:** The last line prints `PUB_FEAS_023_CLEANUP_OK` and `"cleanup_ok": true`.

---

## If Something Fails
- **"Access is denied" or `"cleanup_ok": false`:** Do not run as administrator. Copy the exact error text and share it with the PM/engineer.
- **A state still shows `"PENDING_OWNER"` after Step 4:** Wait 1 more minute past the scheduled time and run Step 4 (`--collect`) again — earlier results are never erased.
- **You missed the window (didn't lock/sleep/sign out in time):** Re-run only that single step (Step 1, 2, or 3), perform the action, and run Step 4 (`--collect`) again.
