# G9 S-A frozen contract (stdlib session + admission)

## Session token (replaces itsdangerous; PM-approved substitution, ACCESS_CONTRACT 5.5)
- Format: `base64url(JSON payload) "." base64url(HMAC-SHA256(key, base64url payload))`; separator and key size from `g9_security`.
- Payload keys exactly: `principal_id` (non-empty str), `session_generation`, `issued_at`, `last_seen_at` (ints, not bool); any other shape is refused.
- Order of checks: MAC compared with `hmac.compare_digest` first, then shape, then time (`issued_at`/`last_seen_at` not in the future), then `auth.session_absolute_timeout_hours` and `auth.session_idle_timeout_min`, then the authoritative `session_generation` from `auth_acl.sqlite`.
- Refusals: bad signature/shape -> `MSG-ACC-01`; expired, revoked, disabled, deleted -> `MSG-ACC-02`.
- Signing key lives only in the OS vault (`load_signing_key(getter)`); vault failure or short key -> `MSG-ACC-04`; no plaintext fallback.

## Passwords (5.2)
- `pbkdf2_sha256$<iterations>$<salt hex>$<hash hex>`; iterations from `auth.pbkdf2_iterations` (schema floor 600000), 32-byte random salt per user, `hmac.compare_digest`.
- Refused: `auth.hashing != pbkdf2_sha256`, `auth.allow_weak_hashing=true` (`MSG-SEC-02`); shorter than `auth.min_password_length` (`MSG-SEC-01`, names the key); stored hash below the schema floor never verifies. `auth.method` is schema-locked to `local`, so `sql_table` is rejected at config load.

## Lifecycle (5.1, 5.3, 5.4)
- Lockout: `auth.lockout_after_failures` wrong passwords lock for `auth.lockout_duration_min`; next attempt `MSG-ACC-03`. Unknown/disabled users get `MSG-ACC-01` (dummy hash to keep timing alike).
- Revocation (disable, delete, role removal, policy revoke): one `BEGIN IMMEDIATE` transaction does change + `acl_epoch+1` + `session_generation+1` + hash-chained append to `revocation_ledger.jsonl` (fsync) before commit. Ledger write failure rolls back and fails closed (`MSG-ACC-01`). A database whose epoch is lower than the ledger refuses all sign-in/validation (restore/rollback cannot resurrect access).
- Last admin: any change that would leave 0 active admins aborts with `MSG-SEC-04`. Role delete/rename with users attached -> `MSG-SEC-03`.
- Reset: password floor enforced, lockout cleared, generation and epoch advance, first-login change flag from `auth.force_password_change_on_first_login`.
- Bootstrap: `secrets.token_urlsafe`, bound to an owner id, TTL `auth.bootstrap_token_ttl_min`, file mode owner-only (user bits), compare via `hmac.compare_digest`, single use, deleted after the first admin is created. Non-owner/unauthenticated -> `MSG-ACC-01` with zero token bytes.
- Audit events written: `login_success`, `login_failure`, `account_locked`, `user_created`, `user_disabled`, `user_deleted`, `password_reset`, `role_changed`, `acl_revoked` (fields: `principal_id`, `acl_epoch`).

## Model admission (plan S1 items 5-8)
- `request_deadline(cfg)` = monotonic now + `conversation.max_answer_sec`, taken once at admission and passed to `complete_json(deadline=, cancel=)`.
- Queue wait uses `Condition.wait(timeout=remaining)`; expiry/cancel are checked before admission, after every wake, before each attempt and before returning. `_waiting` is decremented exactly once on every exit; release uses `notify_all`.
- Each HTTP attempt timeout = `min(model.request_timeout_sec, remaining)`; retries share the one budget.
- Outcomes: deadline -> `ModelDeadlineError` (`MSG-OFF-05`); cancel -> `ModelCancelledError` (`MSG-SEC-05`, not a completed answer). `MSG-OFF-06` busy semantics unchanged. Neither returns an answer.
- Limit: an in-flight HTTP read is not interrupted by `cancel` (it ends at the response or the per-call timeout); the answer is discarded.

## Egress
- `SocketGuard.intercept_sockets` now also guards `sendto` and `sendmsg` (UDP); IPv6 tuples and non-allowlisted IPv4 are refused. psutil polling remains corroboration only.

## Audit/log privacy
- Floor PII patterns (`g9_security.audit_pii_pattern_ids`), long digit-run numbers, and registered known values (`AuditStore.add_sensitive_values`) are masked in audit details, structlog output and model exception strings.
