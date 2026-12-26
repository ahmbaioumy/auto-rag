# G9 manual draft (security and limits) - for the in-app manual

## What the admin sees
- **Sign-in**: local accounts only. Passwords need at least the length set in "Minimum password length" (12 or more). Stored with a slow, salted scramble.
- **Locked account**: after the number of wrong passwords set in "Failed logins before lockout", the account is locked for "Account lockout minutes". An administrator can unlock it or reset the password.
- **Sessions**: end after "Session idle timeout" of no use or "Maximum session length", and immediately when the account is disabled, deleted, reset, or loses a role.
- **Last administrator**: the app refuses to disable, delete or demote the only active administrator.
- **First run**: the owner launcher shows a one-time setup session (valid for "First-run setup token expiry" minutes). Nobody else on the PC can read it.
- **Slow or stuck answers**: "Max wait time per answer" ends a question with a clear message; no partial answer is shown. A busy app shows the "waiting list full" message.

## Settings used (all editable on the Settings page, defaults shown there)
`auth.*` (sign-in, lockout, sessions, bootstrap), `conversation.max_answer_sec`, `model.request_timeout_sec`, `model.max_concurrent_requests`, `model.pending_queue_max`, `sources.query_timeout_sec`, `sources.max_parallel_queries`, `sources.max_rows_per_query`, `network.egress_scan_interval_ms`, `privacy.mask_customer_data`, `privacy.log_customer_text`.

## Glossary
- **Lockout**: temporary block after repeated wrong passwords.
- **Session**: the signed-in period of one user.
- **Revocation**: taking access away; takes effect at once.
- **Epoch**: a counter that goes up whenever permissions change.
- **Deadline**: the longest time one question may take from start to answer.

## Index
Sign-in - Lockout - Sessions - Last administrator - First run - Answer time limit - Privacy masking.
