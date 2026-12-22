# G9 Round 3 — Rows 1–4 Recovery & Ledger Key Design (Design Check Only)

**Status:** Design only — NO code written for rows 1–4. Pending independent check before implementation.
**Scope:** Rows 1 (ledger key), 2 (owner recovery action), 3 (recovery code rules), 4 (untrusted rights & empty store).
**Limits:** No new dependency (stdlib + existing `cryptography` / `keyring`). No web route (local CLI/desktop action under the Windows account owning the data folder only). No back door for a lost code. Nothing about the code (plaintext, hash, salt, length, prefix, or derived bytes) in audit or logs. Standard user only (OWN-19). Wrong or absent code changes nothing, including after a power loss.

---

## 1. Where the Ledger Key and Key ID Live

- **Session signing key** stays in the OS vault (`keyring`, service `autorag`) under its existing slot. Rotating it ("sign everyone out") changes **only** the session key; the ledger stays valid and pending redo seals remain decryptable.
- **Ledger key** is a separate 32-byte CSPRNG secret (`secrets.token_bytes(32)`) stored in the OS vault under its own slot: `ledger_hmac_key` (with a companion vault entry `ledger_key_id`, random 16-byte hex id).
- **Derivation:** `ledger-mac` (HMAC-SHA256 for record MACs) and `ledger-seal` (AES-256-GCM for redo password-hash seals) derive strictly from `ledger_hmac_key` via `HMAC-SHA256(ledger_hmac_key, label)` — never from the session signing key.
- **Ledger companion header** (`revocation_ledger.jsonl.header`) records `{"store_version": <int>, "ledger_key_id": "<hex>"}` (non-secret id only). Every ledger record also remains chained and MAC'd with the active key.

## 2. Handover Entry Fields and Signature

When rotating `ledger_hmac_key` intentionally (planned key change), the store writes a handover entry under the DB write lock (`BEGIN IMMEDIATE`) **before** switching the active key in the vault:

- **Fields:** `store_version`, `kind` (`"key_handover"`), `principal_id` (`""`), `account_id` (`""`), `action` (`"ledger_key_change"`), `before_epoch`, `before_gen_seq`, `acl_epoch`, `gen_seq`, `arg` (`{"old_key_id": "<hex>", "new_key_id": "<hex>"}`), `closes` (`""`), `timestamp` (UTC ISO-8601), `prev_sha256`, `sha256`, `mac`.
- **Hash & Signature:** `sha256` = SHA-256 of canonical JSON (`sort_keys=True`, `separators=(",", ":")`) over the fixed field set. `mac` = HMAC-SHA256(`derive(old_ledger_key, "ledger-mac")`, `sha256`).
- **Verification rule:** During ledger verification, encountering `kind == "key_handover"` switches the verifier's active key id from `old_key_id` to `new_key_id` **only** if `mac` verifies under the **old** key. Any key change without a valid handover signed by the old key refuses with `MSG-SEC-12`.

## 3. Recovery Step Order & Power-Loss State on Disk

One local action only (this PC, Windows account owning the data folder, never web). Preconditions verified **before any disk mutation**:

| Step | Action | On disk if PC loses power right after this step | Next-start behaviour |
|---|---|---|---|
| **0** | Verify caller is the Windows owner SID of the data folder, check backoff timer (`now >= next_allowed_at`), read `recovery_code.json`, verify code with `hmac.compare_digest` on slow hash. | Nothing touched. (On **wrong code**: only `attempts` and `next_allowed_at` in `recovery_code.json` are atomically updated and fsynced; DB, ledger, vault, and sessions are untouched.) | DB, ledger, and vault unchanged. Wrong code never mutates store state. |
| **1** | Acquire `BEGIN IMMEDIATE` on `auth_acl.sqlite` (refuse if busy). | DB locked/clean; no writes yet. | Normal state; retry recovery. |
| **2** | Increment `acl_epoch`, bump `session_generation` for all users (ends all sessions), set `must_change = 1` for all users, mark all `user_roles` / rights `untrusted = 1` (disabled until an admin confirms). Update DB `meta` recovery timestamp (`last_recovery_at`). | DB committed/uncommitted: if uncommitted, SQLite rolls back to step 0 (safe). | If rolled back: unchanged. If committed before ledger reset (impossible—commit happens at step 5): still consistent. |
| **3** | Write new random `ledger_hmac_key` + `new_key_id` to a staging vault slot (or keep old id recorded). | Old vault key intact; DB uncommitted. | Old store intact; retry recovery. |
| **4** | Write fresh ledger file + companion header to temp files (`*.tmp`), `fsync` both. | Live `revocation_ledger.jsonl` and header untouched; orphan `.tmp` ignored. | Old store intact; retry recovery. |
| **5** | Write recovery audit row (fields: UTC time, action, admin account name, old key id, new key id, sessions ended, rights disabled, result — **never** the code or anything derived from it). Commit DB transaction. | DB now has ended sessions, `must_change=1`, disabled rights, and `last_recovery_at`; temp ledger exists. | Recovery pending marker in DB lets owner re-run recovery cleanly (never silently opens half-recovered store). |
| **6** | Atomically replace `revocation_ledger.jsonl` and `.header` (`os.replace`), promote new vault ledger key + id, `fsync` directory where supported. | Live DB and fresh ledger match; new key active. | Store opens cleanly; next admin sign-in shows `last_recovery_at` and prompts rights re-confirmation. |
| **7** | Generate a fresh random recovery code, hash it with a fresh random salt, atomically replace `recovery_code.json` (`*.tmp` → `fsync` → `os.replace`), reset `attempts = 0`, `next_allowed_at = 0`. Show new code **once** to caller. | If power dies after step 6 before step 7: old code still valid (not deleted yet), recovery finished, DB safe. Caller can re-run code rotation. | Store opens cleanly; recovery is complete. |

**Key invariant for wrong code:** Step 0 never touches the DB, ledger, vault, or sessions. Even a power loss mid-write of the backoff counter uses temp+fsync+`os.replace`, so `recovery_code.json` is never truncated or corrupted.

## 4. Recovery Code File: Format and Place

- **Location:** `<data_dir>/recovery_code.json` (beside `auth_acl.sqlite`, **outside** the OS vault so recovery works even if the vault entry is lost/corrupted). Protected by the existing owner-only Windows DACL (`win_owner.restrict_to_owner`).
- **Generation:** Created once at first set-up using `secrets.token_urlsafe(32)` (≥256 bits entropy), shown **once** to the owner, never stored in plaintext.
- **Format:**
  ```json
  {
    "version": 1,
    "kdf": "scrypt",
    "salt_b64": "<32 random bytes base64>",
    "n": 16384, "r": 8, "p": 1, "dklen": 32,
    "hash_b64": "<scrypt dklen bytes base64>",
    "attempts": 0,
    "next_allowed_at": 0.0
  }
  ```
  Uses Python stdlib `hashlib.scrypt` (fallback constant config `pbkdf2_hmac` only if platform lacks `scrypt`, parameters stored in config `g9_security` — no hard-coded values, no new dependency).
- **Backoff:** Every wrong try increments `attempts` and sets `next_allowed_at = now + min(base_wait * 2^(attempts - 1), max_wait)` (doubling wait, capped so it **never locks forever**). Wrong tries are audited with action/account/time/result only — **zero** code bytes, hash, salt, or prefix.
- **Rotation & lost code:** After every successful recovery a brand-new code replaces the old file atomically. A lost code has **no back door**; the only alternative is "start again" (empty store).

## 5. New Data Identity ("Start Again" / Row 4)

- Every encrypted/protected data store binds its rows to a random 32-byte `data_identity_id` stored in DB `meta` and a corresponding OS-vault data key `data_key:<data_identity_id>` (AES-256-GCM AAD includes `data_identity_id`).
- **"Start again"** (explicit owner-confirmed action stating **exactly what is lost**: all prior accounts, roles, sessions, ledger history, and previously stored protected rows):
  1. Generates a brand-new `data_identity_id` and fresh vault key `data_key:<new_id>`.
  2. Never copies, imports, or references the previous `data_key:<old_id>` or old rows.
  3. Initializes a fresh empty `auth_acl.sqlite`, fresh ledger, fresh ledger key, and fresh recovery code.
- Because the new admin and store only ever load `data_key:<new_id>`, any old rows/backups encrypted under `data_key:<old_id>` fail AEAD decryption (`InvalidTag`) and remain permanently unreadable under the new admin.
- **Rights disabled on recovery (row 4):** Recovery sets every existing right to untrusted/disabled until an active admin explicitly confirms each right after forced password change; the next admin sign-in displays `last_recovery_at`.
