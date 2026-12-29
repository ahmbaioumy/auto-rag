# G9 S-A reuse scout and file ownership

| Need | Reused (unchanged contract) | New thin glue | File |
|---|---|---|---|
| Config values / messages | `ConfigService` (`auth.*`, `conversation.max_answer_sec`, `model.*`), `get_message`, `engine_setting` | block `g9_security` in `g1_config.yaml`; block "G9 security" in `strings.en.yaml` | config files |
| Audit chain, append-only triggers | `AuditStore` (hash chain, triggers) | `add_sensitive_values`, `scrub`, `scrub_text`, PII floor patterns, numeric-ID masking | `engine/audit.py` |
| Masking patterns | `sensitive_floor` patterns, `SensitivePolicy` | `build_floor_policy` (floor only) | `engine/sensitive.py` |
| Model admission | `LocalModelAdapter` slot, queue, MSG-OFF-05/06 | deadline + `CancelToken` in the existing wait; no second limiter | `engine/model_adapter.py` |
| Egress | `SocketGuard`, `build_offline_env` | UDP `sendto`/`sendmsg` interception | `engine/egress_guard.py` |
| Sessions, hashing | stdlib `hmac`, `hashlib.pbkdf2_hmac`, `secrets`, `base64`, `json`, `sqlite3` (no new dependency) | `auth_session.py`, `auth_store.py` | `engine/` |

Ownership: G9 owns `auth_session.py`, `auth_store.py`, `tests/test_g9_*.py`, `testsupport/g9_oracle.py`, `tests/fixtures/g9/**`. Shared edits (merge as units): `g1_config.yaml` block `g9_security`; `strings.en.yaml` block "G9 security"; small additions in `audit.py`, `sensitive.py`, `model_adapter.py`, `egress_guard.py`.
