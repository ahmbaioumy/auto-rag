# G9 Round 3 — Rows 1–4 Recovery & Ledger Key Design (v2, Design Check Only)

**Status:** Design v2 only — NO code written for rows 1–4. Addresses all 8 Neon findings against v1 (`fee92ff`).
**Limits:** No new dependency (stdlib + existing `cryptography`/`keyring`). No web route (local action under the Windows owner SID of the data folder only). No back door for a lost code. Nothing about the code (plaintext, hash, salt, length, prefix, derived bytes) in audit or logs. Standard user only (OWN-19). Wrong code changes no store/vault/session state, even after a crash.

---

## 1. Ledger Key, Key ID & Companion Header (Row 1)

- **Vault layout (`keyring`, service `autorag`):** Session signing key keeps its own slot (rotating it ends all sessions without touching ledger validity or redo seals). Ledger keys are stored **per key id** under `ledger_key:<key_id>` (32-byte CSPRNG), with `ledger_key_id` holding the active pointer.
- **Derivation:** `ledger-mac` (HMAC-SHA256) and `ledger-seal` (AES-256-GCM) derive only from `ledger_key:<id>` via `HMAC-SHA256(key, label)` — never from the session signing key.
- **Header (`revocation_ledger.jsonl.header`):** Stores `{"store_version": <int>, "initial_key_id": "<hex>"}` (immutable genesis key id; non-secret).
- **Handover entry (planned key change):** Write `ledger_key:<new_id>` to vault **before** appending the record under `BEGIN IMMEDIATE`; update vault `ledger_key_id` to `<new_id>` **only after** `fsync`.
  - Fields: `store_version`, `kind` (`"key_handover"`), `principal_id` (`""`), `account_id` (`""`), `action` (`"ledger_key_change"`), `before_epoch == acl_epoch`, `before_gen_seq == gen_seq` (pinned so `_reconcile()` never misclassifies it), `arg` (`{"old_key_id": "<hex>", "new_key_id": "<hex>"}`), `closes` (`""`), `timestamp`, `prev_sha256`, `sha256` (canonical `sort_keys=True` JSON), `mac` (HMAC-SHA256 under `derive(ledger_key:<old_id>, "ledger-mac")`).
- **Verification:** Walk from `header.initial_key_id`; on each `key_handover`, switch active key id **only** if `mac` verifies under `old_key_id`. Require final active key id == vault `ledger_key_id`; else refuse `MSG-SEC-12`.

## 2. Recovery Steps & Power-Loss Matrix (Rows 2 & 4)

Every `*.tmp` file mirrors `BootstrapManager.issue()`: create empty → `restrict_to_owner(tmp)` **before writing any bytes** → write + `fsync` → `os.replace`. On **Step 0**, an exclusive lockfile (`recovery_code.lock`, owner-only) serializes attempts.

| Step | What happens | What is on disk if PC loses power right after | What the next start does |
|---|---|---|---|
| **0** | Check folder-owner SID (`OWNER_SECURITY_INFORMATION`, new `win_owner` helper); acquire `recovery_code.lock`; enforce clamped backoff (`min(next_allowed_at - now, max_wait)`); verify KDF floors from `g9_security`; verify code via `hmac.compare_digest`. *(Wrong code: atomically update `attempts`/`next_allowed_at` in `recovery_code.json` + write zero-secret wrong-try audit row in `AuditStore`.)* | DB, ledger, header, vault, and sessions untouched. If wrong code: only `recovery_code.json` backoff updated via owner-only `.tmp` → `fsync` → `os.replace`. | Store opens unchanged (or refuses as before recovery). Wrong code changed zero store/vault/session state. |
| **1** | Stage `ledger_key:<new_id>` and fresh `session_key_pending` in vault (old `ledger_key:<old_id>`, `ledger_key_id`, and active session key untouched). | New vault slots staged; DB, ledger, header, active pointers unchanged. | Old store intact; retry recovery cleanly (overwrites/reuses staging). |
| **2** | Write fresh empty ledger + `.header` (`initial_key_id = new_key_id`) to `revocation_ledger.jsonl.tmp` and `.header.tmp` (owner-only before bytes, `fsync` both). | Live ledger/header untouched; orphan `.tmp` ignored. | Old store intact; retry recovery. |
| **3** | `BEGIN IMMEDIATE` on `auth_acl.sqlite`: advance `meta.acl_epoch`; advance `meta.gen_seq` past `max(db.gen_seq, ledger_max_gen_seq)` and bump every user via `_next_generation()`; set `must_change = 1` for all users; mark **all** `user_roles`/rights `untrusted = 1` except the single owner-designated **recovering admin** (whose admin role activates after forced password change); set `meta.last_recovery_at` and `meta.recovery_pending = <new_key_id>`. Commit DB. | DB committed with `recovery_pending` set; live ledger/header and active vault pointers still old. No success audit row written yet. | `_consistent_read_only()` and `_reconcile()` fail closed with `MSG-SEC-12` while `recovery_pending` is set. Owner resumes Step 4 (idempotent). |
| **4** | Idempotent finalize: `os.replace` ledger `.tmp` and `.header.tmp`; set vault active `ledger_key_id = <new_id>` and swap in the new **session signing key** (invalidating all prior tokens unconditionally, including backup-restore tokens). | Live ledger/header and/or vault pointers may be new; `recovery_pending` is still set. | Fails closed (`MSG-SEC-12`); re-running recovery completes Steps 4–6 idempotently. |
| **5** | Generate fresh recovery code, display once (flushed), write `recovery_code.json.tmp` (owner-only before bytes, fresh salt, `attempts=0`, `next_allowed_at=0`, `fsync`), `os.replace` `recovery_code.json`. | Fresh code active (old/used code is gone); `recovery_pending` still set. | Fails closed (`MSG-SEC-12`) until Step 6 clears marker; used code can never open the store. |
| **6** | Clear `meta.recovery_pending` in DB (`BEGIN IMMEDIATE` + commit); **only now** write success audit row to `AuditStore` (UTC time, action, recovering admin account name, `old_key_id`, `new_key_id`, sessions ended, rights disabled, result — zero code material). | Clean DB (`recovery_pending` cleared), fresh ledger/header, active `new_key_id`, rotated session key, fresh recovery code. *(If power dies right before audit write, store is safe and recovery completion is recorded on resume/next check.)* | Store opens cleanly. Recovering admin signs in, changes password, sees `last_recovery_at`, and confirms/re-enables other admins & rights. |

**Backup-restore recovery:** Uses the exact same Step 0–6 flow; requires the recovery code, rotates the session key, and jumps `gen_seq` past `max(db, ledger)` so pre-backup revoked tokens can never match.

## 3. Recovery Code File & Rules (Row 3)

- **Place & ACL:** `<data_dir>/recovery_code.json` (outside OS vault; owner-only DACL enforced on every write/replace before bytes).
- **Generation & format:** `secrets.token_urlsafe(32)` shown **once** at first set-up. JSON: `version`, `kdf` (`scrypt`, config fallback `pbkdf2_hmac`), `salt_b64` (32 random bytes), `n`, `r`, `p`, `dklen`, `hash_b64`, `attempts`, `next_allowed_at`. All cost/wait bounds and minimum KDF floors come from `g9_security` config (OWN-10).
- **Backoff & lock:** Doubling wait `min(base_wait * 2^(attempts-1), max_wait)` under `recovery_code.lock`; clamped on read so clock rollback never locks forever. Wrong tries are audited with zero code material.
- **Rotation & replacement:** Auto-rotated atomically in Step 5 before `recovery_pending` clears. Also replaceable locally after valid password entry (`07_DECISIONS_LOG.md:99`). Lost code has **no back door** (only "start again").

## 4. Untrusted Rights & "Start Again" Empty Store (Row 4)

- **No deadlock / no rogue admin:** Recovery designates **one recovering admin** (enabled after forced password change). Every other role and right — including all other admin accounts — stays `untrusted = 1` until explicitly confirmed by that recovering admin.
- **Data identity:** Protected rows carry AES-256-GCM AAD binding to `data_identity_id` (32-byte random id in DB `meta`, vault key `data_key:<data_identity_id>`).
- **"Start again" (crash-safe, owner-confirmed, states exact loss):** Lists all lost items (accounts, roles, sessions, ledger history, old protected rows). Generates new `data_identity_id` + `data_key:<new_id>`, new `ledger_key:<new_id>`, new session key, and stages fresh empty DB, ledger/header, and `recovery_code.json` (owner-only before bytes, `fsync`, `os.replace`). Explicitly deletes `data_key:<old_id>` and old `ledger_key:<old_id>` from vault so copied-back old rows fail AEAD decryption (`InvalidTag`) and remain permanently unreadable.

---

Departures from the plan rows: none
