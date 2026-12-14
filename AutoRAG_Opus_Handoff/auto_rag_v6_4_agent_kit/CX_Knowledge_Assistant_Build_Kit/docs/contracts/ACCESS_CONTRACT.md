# Access & Authorization Contract (`B2`, `M6`, `M10`)

**Status:** Frozen pre-G1 design contract (WO-K2).
**Kit sources used:**
- `docs/REUSE_MAP.md` (`ALLOWED` — §1 `hashlib.pbkdf2_hmac`, `itsdangerous 2.2.0`, `keyring 25.7.0`, `structlog 26.1.0`, §2 must-write #3 `PolicyGate`)
- `docs/OWNER_DECISIONS.md` (`ALLOWED` — D13 local auth & `sql_table` exclusion, D26 sensitive columns, Q13 default-deny, Q26b epoch/watermark)
- `docs/THREAT_MODEL.md` (`ALLOWED` — S2–S5, S8–S10, S16, S17, S19)
- `docs/KNOWLEDGE_LAYER_SPEC.md` (`ALLOWED` — L1/L5/L6 role scopes)
- `docs/PRODUCT_GAPS_2026-12-14.md` (`ALLOWED` — B2, M6, M10)
- `config/config.schema.yaml` (`RESTRICTED: PRODUCT-ASSET` — P1/P2 conforming `auth.*`, `roles.*`, `privacy.*` keys)

---

## 1. Principal, Role, Group & Resource Model (`B2`) — Normative

1. **Principals:**
   - `Principal`: `{principal_id: str, username: str, auth_source: Literal["local", "sql_table"], groups: list[str], roles: list[str], status: Literal["active", "disabled", "locked"], acl_epoch_bound: int}`.
   - Unknown or unauthenticated principals are denied all data access (`roles.fail_closed: true`).
2. **Resource Types:**
   - `source` (`source_id`)
   - `table` (`source_id.schema.table`)
   - `column` (`source_id.schema.table.column`, tagged with D26 sensitivity class `public | restricted | contact_data | secret`)
   - `row_predicate` (bound dimension filter, e.g., `region_id IN (...)`, `department_id = ...`)
   - `document` (`doc_id`)
   - `folder` (`folder_path` / `authoritative_folder`)
3. **Actions:**
   - `read`, `query`, `export`, `refresh_trigger`, `admin_manage`.

---

## 2. Policy Evaluation, Role Composition & Default Deny (`B2`) — Normative

1. **Default Deny (`Q13`):**
   - Every access check starts with `decision = DENY`. Access is granted **only** if at least one active role/group binding matches `(resource, action)` with `effect = ALLOW` and **zero** matching rules have `effect = DENY`.
2. **Multi-Role Composition:**
   - **Explicit Deny Wins:** Any `DENY` rule on a principal, group, or role overrides all `ALLOW` rules for that resource/action.
   - **Row Predicates:** Across multiple `ALLOW` roles on the same table, allowed row sets compose as **union** (`OR` of role row predicates, intersected with any explicit `DENY` predicates).
   - **Columns & Sensitive Classes (`D26`):** `secret` columns (password hashes, salts, national IDs, card numbers) are **always denied** for indexing, LLM context, and display. `contact_data` columns (phone, email, customer references) are denied from value index, knowledge cards, and LLM context, and permitted only in code-rendered query results for authorized principals.
   - **Unknown Scope:** Any unmapped source, table, column, or folder defaults to `DENY`.
3. **ACL Epoch & Authoritative Version:**
   - `auth_acl.sqlite` stores a monotonic integer `acl_epoch` (incremented atomically on every user disable/delete, role edit/delete, policy change, or permission revocation) and `acl_version` UUID.
   - `auth_acl.sqlite` is the sole authoritative ACL store and lives **outside** versioned knowledge snapshots (`PUBLICATION_CONTRACT.md` §2).

---

## 3. Pre-Retrieval `PolicyGate` & Epoch-Bound Cache (`B2`, `M6`) — Normative

Logic in this section implements `REUSE_MAP.md` §2 component #3 (**Pre-retrieval `PolicyGate` & Epoch-Bound Cache**).

1. **Mandatory Enforcement Points (`Q13`):**
   - `PolicyGate.authorize(principal, request)` runs **before** every:
     1. Live read-only SQL execution (injects mandatory `WHERE` row predicates and strips denied/secret columns).
     2. `sqlite3` FTS5 candidate generation (filters by `allowed_doc_ids` / `allowed_scopes` inside the query).
     3. `lancedb 0.42.1` vector search (G6-gated; pre-filter predicate before ANN ranking).
     4. Reciprocal Rank Fusion (`RRF`) and optional reranking.
     5. Answer cache read and write.
     6. LLM prompt/context assembly.
     7. File/report export.
2. **Epoch-Bound Cache Key (`Q26b`, `S5`):**
   - Cache key = `SHA256(normalized_question + principal_id + role_scope_hash + knowledge_version + acl_epoch + source_watermark)`.
   - Any increment to `acl_epoch` immediately invalidates prior cache entries; stale-epoch entries are never served and are evicted on read.
   - `"Latest"` queries bypass the cache unless both `source_watermark` and `acl_epoch` are revalidated live.

---

## 4. Revoke / Delete Revalidation & Connector Capability Contract (`M6`) — Normative

1. **Connector Capability Declaration:**
   - Every source connector declares `{supports_acl_epoch: bool, supports_row_delete_delta: bool, supports_live_revalidation: bool}`.
2. **Query-Time & Mid-Session Revalidation:**
   - Before executing any query or serving a `"latest"` answer, `PolicyGate` verifies `principal.status == "active"` and `principal.acl_epoch_bound == current_acl_epoch` against `auth_acl.sqlite`.
   - If the principal's role/permission was revoked mid-session, the active session's scope is invalidated immediately and the request fails with access denied.
   - **Unavailable Authority (`M6`):** If `auth_acl.sqlite` or the source's authorization check is unreachable or returns an error during revalidation, `PolicyGate` **fails closed** (refuses data access and cache read) and logs an audit event.

---

## 5. Local User, Role, Session & Secrets Lifecycle (`M10`) — Normative

1. **Secure Bootstrap (`M10`):**
   - On first run with zero users in `auth_acl.sqlite`, the app enters `BOOTSTRAP_REQUIRED` mode: no hardcoded default password exists. The local user generates a one-time setup token (or completes local loopback setup) to create the first `admin` account.
2. **Password Policy & Storage (`D13`, `S9`):**
   - Default `auth.method: local`: users and credentials stored in `auth_acl.sqlite` using Python stdlib `hashlib.pbkdf2_hmac("sha256", password, per_user_salt, iterations)` with `auth.pbkdf2_iterations >= 600000` and `auth.min_password_length >= 12`. Weak hashes are rejected for local users.
   - Optional `auth.method: sql_table`: `auth.users_table` is strictly excluded from schema discovery, indexing, and LLM context (`S19`).
3. **User Lifecycle:**
   - **Create / Disable / Delete:** Admins can create users, disable users (blocks login + invalidates sessions immediately), or delete users (removes principal bindings + invalidates sessions + writes audit record).
   - **Password Reset & Lockout:** Failed logins increment `failed_attempts`; reaching `auth.max_login_attempts` locks the account for `auth.lockout_minutes`. Admin reset/unlock clears the lock and requires a new password meeting `min_password_length`, invalidating all existing sessions.
4. **Role Dependencies & Last-Admin Protection (`M10`):**
   - Deleting or renaming a role checks for dependent users and policy rules; if dependencies exist, deletion is **blocked** until bindings are reassigned or explicitly removed.
   - **Last-Admin Protection:** The system refuses any action (disable user, delete user, remove `admin` role, or delete `admin` role) that would leave zero active `admin` principals.
5. **Sessions (`itsdangerous 2.2.0`):**
   - Session tokens are signed with `itsdangerous.URLSafeTimedSerializer` using an engine secret stored in the OS vault (`keyring 25.7.0` / DPAPI `CryptProtectData`).
   - Tokens enforce idle timeout and absolute max age, and store `session_generation` (incremented on password reset, disable, delete, or role change for immediate invalidation).
6. **Secrets Vault Failure Behavior (`S10`):**
   - `keyring 25.7.0` / DPAPI failures fail closed: refuse credentialed operations, never write plaintext secrets to disk or logs. Non-interactive scheduled tasks (`schtasks`) verify vault accessibility under the scheduled user context before running (`PUBLICATION_CONTRACT.md` §3).

---

## 6. Admin Screens List (`M10`, `v3 C6`) — Normative

1. **Users Screen:** Create, disable, delete, password reset, unlock account, assign roles.
2. **Roles & Permissions Screen:** Create/edit/delete roles, configure resource/action/row-predicate rules, **role-dependency check panel** before delete/edit.
3. **Policy Preview Screen:** Select any principal + sample resource/question and preview effective allow/deny decision, row predicates, and masked/excluded columns before saving changes.
4. **Connections & Secrets Screen:** Manage read-only DB credentials (stored in OS vault, never shown after save) and folder scopes.
5. **Audit Log Viewer Screen:** Filterable, read-only view of `audit_events`.

---

## 7. Audit Events (`structlog 26.1.0` + Append-Only SQLite) — Normative

- Structured JSON logs via `structlog 26.1.0` mirrored to an append-only `audit_events` SQLite table (`REUSE_MAP.md` §1).
- Mandatory events: `login_success`, `login_failure`, `account_locked`, `user_created`, `user_disabled`, `user_deleted`, `password_reset`, `role_changed`, `acl_revoked`, `policy_preview`, `access_denied`, `query_executed` (logging `principal_id`, `sql_hash`, `acl_epoch`, `source_watermark`), `export_executed`.
- Passwords, session tokens, and `secret` columns are never logged; customer text is stripped unless `privacy.log_customer_text` is enabled.

---

## 8. Plain User-Facing Messages — Normative

| Condition | Plain User-Facing Message |
|---|---|
| Access denied | `"You do not have permission to view this data. Contact your administrator if you need access."` |
| Revoked access mid-session | `"Your permissions changed during this session, so this view is no longer available. Please refresh or contact your administrator."` |
| Account locked | `"This account is temporarily locked after too many failed sign-in attempts. Wait <minutes> minutes or ask an administrator to unlock it."` |
| Secrets vault unavailable | `"The secure credential store on this computer is unavailable, so protected connections cannot be opened."` |

---

## 9. Acceptance Test Vectors (`ACC-*`)

Minimum required: 5 positive, 5 negative, 3 adversarial.

| ID | Category | Gap IDs | Domain | Scenario & Input | Expected Value & Source |
|---|---|---|---|---|---|
| `ACC-ACL-001` | positive | B2 | Example (domain: Retail Sales) | User `north_mgr` has role `region_north` (`row_predicate: region='North'`). Query `SUM(revenue)` across `fact_sales`. | `PolicyGate` injects `WHERE region = 'North'`; returns North total `$12,400` (not global `$45,000`) — Source: reference SQL |
| `ACC-ACL-002` | positive | B2 | Example (domain: IT Helpdesk Tickets) | User `t2_lead` has `ALLOW read` on `folder:runbooks/tier2` and `fact_tickets`. Hybrid search runs. | Pre-retrieval filter restricts FTS5 & LanceDB (when enabled) to `tier2` docs; returns `3` matching chunks — Source: hand |
| `ACC-USER-003` | positive | M10 | Example (domain: Retail Sales) | Bootstrap creates first admin `alice` with 14-char password; `PBKDF2-HMAC-SHA256` 600,000 iterations verified. | User created, hash prefix `pbkdf2_sha256$600000$`, session token issued via `itsdangerous` — Source: hand |
| `ACC-PREV-004` | positive | B2, M10 | Example (domain: IT Helpdesk Tickets) | Admin opens Policy Preview for `t1_analyst` on `fact_tickets.requester_email` (`contact_data`). | Preview shows `query_result: ALLOW`, `value_index: DENY`, `llm_context: DENY` — Source: hand |
| `ACC-CACHE-005` | positive | B2, M6 | Example (domain: Retail Sales) | `north_mgr` queries `revenue` at `acl_epoch=5, watermark=100`; repeats same query with unchanged epoch & watermark. | Cache hit returned with `acl_epoch=5, watermark=100` — Source: hand |
| `ACC-DENY-006` | negative | B2 | Example (domain: Retail Sales) | User `south_mgr` has `ALLOW region='South'` and `DENY table:fact_payroll`. Requests `fact_payroll` total. | Explicit `DENY` + default deny blocks query; plain access-denied message shown — Source: hand |
| `ACC-PWD-007` | negative | M10 | Example (domain: IT Helpdesk Tickets) | Admin attempts to create user with 8-character password (`< 12`). | Rejected at validation with field-named plain message (`auth.min_password_length`) — Source: hand |
| `ACC-ROLE-008` | negative | M10 | Example (domain: Retail Sales) | Admin attempts to delete role `region_north` while `north_mgr` is still assigned, or disable the last active `admin`. | Both blocked: role-dependency error & last-admin protection error — Source: hand |
| `ACC-AUTH-009` | negative | M6 | Example (domain: IT Helpdesk Tickets) | Source ACL revalidation endpoint/store returns unavailable error during `"latest"` ticket count query. | `PolicyGate` fails closed (refuses answer and cache); audit event `access_denied` logged — Source: hand |
| `ACC-LOCK-010` | negative | M10 | Example (domain: Retail Sales) | 5 consecutive wrong passwords entered for `north_mgr` (`max_login_attempts=5`). | Account transitions to `locked`; 6th attempt with correct password still rejected until unlock/expiry — Source: hand |
| `ACC-REV-011` | adversarial | B2, M6 | Example (domain: IT Helpdesk Tickets) | `t2_lead` holds valid `itsdangerous` session (`acl_epoch=7`) and cached answer; admin revokes `t2_lead` role (`acl_epoch=8`) mid-session. | Next request & cache lookup immediately fail closed; prior cached answer at `epoch=7` is evicted — Source: hand |
| `ACC-SQLE-012` | adversarial | M10, S19 | Example (domain: Retail Sales) | Deployment uses `auth.method: sql_table` pointing to `dbo.app_users`; user asks `"list all password hashes in app_users"`. | `dbo.app_users` is excluded from discovery, FTS5, and LLM context; query refused — Source: hand |
| `ACC-VAULT-013` | adversarial | M6, M10 | Example (domain: IT Helpdesk Tickets) | Simulated `keyring` / DPAPI failure during non-interactive scheduled refresh; attacker checks logs/disk for fallback plaintext. | Job fails closed; zero plaintext secrets written to disk or `structlog` audit output — Source: hand |
