# Access & Authorization Contract (`B2`, `M6`, `M10`)

**Status:** Frozen pre-G1 design contract (WO-K2, Fix Round 2).
**Kit sources used:**
- `docs/REUSE_MAP.md` (`ALLOWED` — §1 `hashlib.pbkdf2_hmac`, `itsdangerous 2.2.0`, `keyring 25.7.0`, `structlog 26.1.0`, §2 must-write #3 `PolicyGate`)
- `docs/OWNER_DECISIONS.md` (`ALLOWED` — D13 local auth & `sql_table` exclusion, D26 sensitive columns, Q13 default-deny, Q26b epoch/watermark)
- `docs/THREAT_MODEL.md` (`ALLOWED` — S2–S5, S8–S10, S16, S17, S19)
- `docs/KNOWLEDGE_LAYER_SPEC.md` (`ALLOWED` — L1/L5/L6 role scopes)
- `docs/PRODUCT_GAPS_2026-12-14.md` (`ALLOWED` — B2, M6, M10)
- `docs/contracts/FIXTURES.md` (`ALLOWED` — canonical synthetic fixtures `F1`, `F2`, `F3`)
- `config/config.schema.yaml` (`RESTRICTED: PRODUCT-ASSET` — P1/P2 conforming `auth.*`, `roles.*`, `privacy.*`, `conversation.*` keys)

---

## 0. Config Key Map & Supersedes (`OWN-10` Admin-UI Settings) — Normative

### 0.1 Config Key Map
Per `OWNER_DECISIONS.md` `OWN-10`, zero operational values may be hard-coded; every key below is exposed on the in-app Settings page with current value, default, recommended value, plain hover help, and validated safe range (locked safety floors are shown read-only with explanation).

| Config Key | Status | Admin Label | Plain Description (Hover Help) | Type | Default | Recommended | Safe Range | Settings-Page Group |
|---|---|---|---|---|---|---|---|---|
| `auth.method` | Existing (`config/config.schema.yaml:191`) | Sign-in method | Where user accounts and passwords are kept (locked to `local` app-managed accounts always per `OWN-18`; `auth.method=sql_table` is rejected at startup/save; Active Directory is not used). | `enum` | `local` | `local` | `[local]` (Read-only, locked security floor) | Users > Login |
| `auth.hashing` | Existing (`config/config.schema.yaml:192`) | Password hashing method | Algorithm used for password verification (`local` always enforces `pbkdf2_sha256`). | `enum` | `pbkdf2_sha256` | `pbkdf2_sha256` | `[pbkdf2_sha256, bcrypt, sha256_salt_prefix]` | Users > Login |
| `auth.pbkdf2_iterations` | Existing (`config/config.schema.yaml:193`) | Password hash iterations | Number of PBKDF2-HMAC-SHA256 rounds; higher protects local passwords better. | `int` | `600000` | `600000` | `[600000, 10000000]` (floor 600000 is a locked security floor: shown read-only, never lowerable) | Users > Login > Advanced |
| `auth.min_password_length` | Existing (`config/config.schema.yaml:194`) | Minimum password length | Shortest password accepted when creating or resetting local user accounts (D13). | `int` | `12` | `12` | `[12, 128]` (floor 12 is a locked security floor: shown read-only, never lowerable) | Users > Login |
| `auth.allow_weak_hashing` | Existing (`config/config.schema.yaml:195`) | Allow weak test hashes | Legacy fixture-only switch for `sql_table` SHA-256 fixtures (`OWN-18`); never allowed for local users. | `bool` | `false` | `false` | `[false, true]` | Users > Login > Advanced |
| `auth.lockout_after_failures` | Existing (`config/config.schema.yaml:196`) | Lockout after failed sign-ins | Consecutive wrong passwords before temporarily locking the user account. | `int` | `5` | `5` | `[3, 20]` | Users > Login |
| `auth.users_table` | Existing (`config/config.schema.yaml:198`) | External users table (legacy fixture-only) | Legacy fixture-only table name for `sql_table` (`OWN-18`); `auth.method=sql_table` is rejected, and `app_users` is never indexed or sent to the AI model (S19). | `string` | `"app_users"` | `"app_users"` | Valid SQL identifier | Users > Login |
| `roles.fail_closed` | Existing (`config/config.schema.yaml:209`) | Deny access by default | Always blocks unmapped or unauthenticated data access until explicitly allowed (Q13). | `bool` | `true` | `true` | Read-only (locked safety floor: default-deny ACL) | Users > Roles |
| `roles.definitions` | Existing (`config/config.schema.yaml:206`) | Initial role seed | Optional one-time bootstrap seed copied into `auth_acl.sqlite` on first run (see §0.2). | `list[role]` | `[{admin}, {user}]` | `[{admin}, {user}]` | Valid role objects | Users > Roles |
| `roles.scope_dimension` | Existing (`config/config.schema.yaml:208`) | Initial scope dimension | Optional one-time bootstrap seed dimension for first-run seeding (see §0.2). | `string` | `null` | `null` | Registered dimension ID or `null` | Users > Roles |
| `roles.scope_column` | Existing (`config/config.schema.yaml:207`) | External scope column (legacy fixture-only) | Legacy fixture-only bootstrap seed column (`OWN-18`; `sql_table` rejected at startup/save). | `string` | `null` | `null` | Valid column name or `null` | Users > Roles |
| `sources.credential_storage` | Existing (`config/config.schema.yaml:65`) | Credential vault backend | Stores passwords only in the computer's encrypted OS vault (`keyring 25.7.0` / DPAPI). | `enum` | `os_keychain` | `os_keychain` | Read-only (locked safety floor: no plaintext secrets) | Sources > Databases > Advanced |
| `conversation.cache_answers_until_refresh` | Existing (`config/config.schema.yaml:181`) | Cache answers until refresh | Reuses verified answers per user scope and ACL epoch until data or permissions change. | `bool` | `true` | `true` | `[false, true]` | Settings > Chat |
| `conversation.latest_bypasses_cache` | Existing (`config/config.schema.yaml:182`) | Live check for latest questions | Forces live source and ACL epoch revalidation whenever a user asks for current/latest data. | `bool` | `true` | `true` | Read-only (locked safety floor: Q26b live freshness) | Settings > Chat |
| `privacy.mask_customer_data` | Existing (`config/config.schema.yaml:260`) | Mask customer contact fields | Hides customer personal data (names, phone, email, IDs) in displayed tables and exports (`OWN-17`: ON by default; disabling shows a privacy warning). | `bool` | `true` | `true` | `[false, true]` (disabling requires privacy-warning confirmation) | Settings > Privacy |
| `privacy.log_customer_text` | Existing (`config/config.schema.yaml:261`) | Include customer text in logs | Off by default so free-text notes are stripped from audit logs unless troubleshooting. | `bool` | `false` | `false` | `[false, true]` | Settings > Privacy |
| `auth.force_password_change_on_first_login` | New key (schema change at G1 work order) | Force password change on first login | Requires newly imported or admin-reset local users to set a new password at first sign-in (`OWN-18`). | `bool` | `true` | `true` | `[false, true]` | Users > Login |
| `auto_build.max_exception_questions` | Existing (`config/config.schema.yaml:101`) | Max exception list questions | Maximum unresolved ambiguity questions shown on the admin Exception List screen. | `int` | `10` | `10` | `[0, 50]` | Knowledge > Build |
| `auth.lockout_duration_min` | New key (schema change at G1 work order) | Account lockout minutes | Minutes a locked user must wait before signing in again unless unlocked by an admin. | `int` | `15` | `15` | `[1, 1440]` | Users > Login |
| `auth.session_idle_timeout_min` | New key (schema change at G1 work order) | Session idle timeout (minutes) | Minutes of inactivity before a signed user session expires automatically. | `int` | `30` | `30` | `[5, 480]` | Users > Login > Advanced |
| `auth.session_absolute_timeout_hours` | New key (schema change at G1 work order) | Maximum session length (hours) | Longest time a sign-in session remains valid before requiring a fresh sign-in. | `int` | `12` | `12` | `[1, 168]` | Users > Login > Advanced |
| `auth.bootstrap_token_ttl_min` | New key (schema change at G1 work order) | First-run setup token expiry (minutes) | Minutes the one-time local admin bootstrap token remains valid after first startup. | `int` | `15` | `15` | `[5, 60]` | Users > Login > Advanced |

### 0.2 Supersedes / Schema Changes
- **Single Runtime Authority (`B2`):** `auth_acl.sqlite` is the **sole authoritative policy store** at runtime.
- `config/config.schema.yaml` keys `roles.definitions`, `roles.scope_dimension`, and `roles.scope_column` are **superseded as live policy** and act solely as an optional **one-time bootstrap seed** when initializing an empty `auth_acl.sqlite`. Updating `config/config.schema.yaml` help/deprecation notes is scheduled for the G1 schema-alignment work order.

---

## 1. Principal, Role, Group & Resource Model (`B2`) — Normative

1. **Principals:**
   - `Principal`: `{principal_id: str, username: str, auth_source: Literal["local", "sql_table"], groups: list[str], roles: list[str], status: Literal["active", "disabled", "locked"], acl_epoch_bound: int, session_generation: int}`.
   - Unknown, disabled, locked, or unauthenticated principals are denied all access (`roles.fail_closed: true`).
2. **Resource Hierarchy & Types:**
   - `source` (`source_id`) → parent of `table` (`source_id.schema.table`) → parent of `column` (`source_id.schema.table.column`, tagged with D26 sensitivity `public | restricted | contact_data | secret`) and `row_predicate`.
   - `folder` (`folder_path`) → parent of `document` (`doc_id`).
3. **Actions:**
   - `read`, `query`, `export`, `refresh_trigger`, `admin_manage`.

---

## 2. Policy Evaluation, Role Composition & Default Deny (`B2`) — Normative

1. **Resource & Action Level (Explicit `DENY` Always Wins):**
   - Default decision is `DENY` (`Q13`).
   - **Parent Inheritance:** A resource-level `DENY` on a parent (`source` or `folder`) unconditionally denies all child resources (`table`, `column`, `document`) regardless of child `ALLOW` rules.
   - Resource/action access is `ALLOW` **if and only if** at least one active role/group binding grants `ALLOW` on the target resource (or parent wildcard) **and** zero rules grant resource-level `DENY` on the target resource or any ancestor.
2. **Row-Predicate Level (Exclusion Semantics, Non-Contradictory):**
   - Evaluated **only** after table-level access resolves to `ALLOW`.
   - A row-level `DENY` rule (having a non-trivial row predicate `P_deny`, e.g., `store_id = 2`) excludes matching rows without rejecting the entire table request:
     `allowed_rows = (UNION of ALLOW row predicates across active roles) EXCEPT (UNION of DENY row predicates across active roles)`
     compiled into SQL with **fail-safe `NULL` semantics** as:
     `CASE WHEN (allow_pred_1 OR allow_pred_2 ...) THEN 1 ELSE 0 END = 1 AND CASE WHEN (deny_pred_1 OR deny_pred_2 ...) THEN 1 WHEN NOT (deny_pred_1 OR deny_pred_2 ...) THEN 0 ELSE 1 END = 0`
     (dialect-agnostic, final challenge #1b: no boolean literals and no boolean value inside `COALESCE`, so it is valid T-SQL, SQLite and PostgreSQL). When the principal has **no row-level `DENY` rule**, the second `CASE` term is omitted entirely (an empty `DENY` never denies every row).
     Under SQL three-valued logic a `NULL`/`UNKNOWN` allow predicate falls to `ELSE 0` (denied) and an `UNKNOWN` deny predicate falls to `ELSE 1` (treated as denied), so both fail closed.
   - If the principal has no `ALLOW` row predicate on the table, or if `allowed_rows` evaluates statically to empty, the query returns zero rows / `DENY`.
3. **Column & D26 Sensitivity Enforcement:**
   - Within the authorized row scope, column access requires column-level `ALLOW` (inherited from table `ALLOW` unless column-level `DENY` exists) **intersected** with D26 rules: `secret` columns are always denied everywhere; `contact_data` columns are denied from value index, knowledge cards, and LLM context, and permitted only in code-rendered query result tables.
4. **ACL Epoch & Storage Protection:**
   - `auth_acl.sqlite` maintains a monotonic integer `acl_epoch` incremented atomically on every user disable/delete, role edit/delete, policy mutation, or permission revocation.
   - `auth_acl.sqlite` resides **outside** versioned knowledge snapshots (`PUBLICATION_CONTRACT.md` §2) with owner-only OS file permissions (Windows NTFS ACL restricted to the running OS user SID, inheritance disabled; backup encryption covered by `OD-06`).

---

## 3. Pre-Retrieval `PolicyGate`, Dual Epoch Recheck & Cache (`B2`, `M6`) — Normative

Logic in this section implements `REUSE_MAP.md` §2 component #3 (**Pre-retrieval `PolicyGate` & Epoch-Bound Cache**).

1. **Mandatory Enforcement Points (`Q13`):**
   - `PolicyGate.authorize(principal, request)` executes **before** every: (1) live read-only SQL query, (2) `sqlite3` FTS5 query, (3) `lancedb 0.42.1` vector search (G6-gated), (4) RRF fusion / reranking, (5) answer cache read/write, (6) LLM prompt/context assembly, and (7) file/report export.
2. **Pre-Query AND Post-Execution Epoch Recheck (`M6`):**
   - **Pre-query:** Capture `epoch_start = current_acl_epoch`, verify `principal.status == "active"`, and authorize resources/predicates.
   - **Post-execution (before release):** Before returning results to UI, writing to answer cache, passing chunks into LLM context, or writing an export file, `PolicyGate` re-reads `current_acl_epoch`, `principal.status`, and source deletion/existence state. If `current_acl_epoch != epoch_start`, `principal.status != "active"`, or any cited row/document was deleted at source, the response is **discarded immediately** (zero cache write, zero export) and `MSG-ACC-02` is shown.
3. **Epoch-Bound Cache Key (`Q26b`, `S5`):**
   - Key = `SHA256(normalized_question + principal_id + role_scope_hash + knowledge_version + acl_epoch + source_watermark)`.
   - Stale-epoch entries are never served and are evicted on read. Two principals never share a cache entry (`principal_id` and `role_scope_hash` are mandatory key components). `"Latest"` queries bypass the cache unless both `source_watermark` and `acl_epoch` revalidate live (`conversation.latest_bypasses_cache: true`).

---

## 4. Connector Capability → Behavior Matrix (`M6`) — Normative

Every source connector declares `{supports_acl_epoch: bool, supports_row_delete_delta: bool, supports_live_revalidation: bool}` and implements `fetch_source_acl_epoch()` / `check_resource_exists(ids)` / `fetch_delete_delta(since_watermark)` when supported:

| `supports_live_revalidation` | `supports_acl_epoch` | `supports_row_delete_delta` | Runtime Behavior (Query, Cache, Citations, Export) | Unavailable Authority / Error |
|---|---|---|---|---|
| `true` | `true` | `true` | Query-time live check of both local `auth_acl.sqlite` epoch AND source `fetch_source_acl_epoch()` (bound into cache key) plus `fetch_delete_delta()` pre- and post-execution; revoked/deleted IDs evicted before next refresh. | **Fail closed** (`MSG-ACC-01` / audit `access_denied`). |
| `true` | `false` | `false` or `true` | Query-time local `auth_acl.sqlite` epoch check plus `check_resource_exists(cited_ids)` (or `fetch_delete_delta()` when supported) before serving cached/indexed items; full delete reconciliation on next `complete_snapshot=true` refresh (`PUBLICATION_CONTRACT.md` §3). | **Fail closed** on existence/ACL check failure. |
| `false` | `false` or `true` | `false` or `true` | Snapshot-bounded access only up to resolved per-source `max_age_hours` (labelled `"snapshot-bounded"`); `"latest"` queries **refused** (`fail_closed`); all access **refused** once age exceeds `max_age_hours` (governed by Owner Decision `OD-05`). | **Fail closed** when age unknown or expired. |

---

## 5. Local User, Role, Session & Secrets Lifecycle (`M10`) — Normative

1. **Hardened Bootstrap (`M10`, `B5`):**
   - When `auth_acl.sqlite` contains zero users, startup enters `BOOTSTRAP_REQUIRED`, generates a one-time token `secrets.token_urlsafe(32)` bound to the owning OS user SID with expiry `auth.bootstrap_token_ttl_min` (default `15 min`), and writes it to an owner-only NTFS-ACL file (`bootstrap.token`). Creating the first `admin` account requires presenting the valid unexpired token (verified via `hmac.compare_digest`), after which the token file is deleted.
   - **No Unauthenticated Reveal (`B5`):** An unauthenticated browser or loopback HTTP client is **never** shown `bootstrap.token`. Instead, the **owner-only launcher** (running as the owning Windows user SID) reads `bootstrap.token` directly—or exchanges it over an OS-authenticated local channel (Windows Named Pipe with DACL restricted to the owning SID)—to open the setup wizard on `127.0.0.1` with a short-lived single-use setup session (`MSG-ACC-05`). Any other local Windows user is denied (`MSG-ACC-01`).
2. **Password Policy, Constant-Time Verify & `sql_table` Exclusion (`D13`, `S9`):**
   - Default `auth.method: local`: PBKDF2-HMAC-SHA256 (`auth.pbkdf2_iterations >= 600000`), per-user `secrets.token_bytes(32)` salt, `auth.min_password_length >= 12`, verified strictly via `hmac.compare_digest`. Weak hashes are rejected for local users.
   - `auth.method=sql_table` is **explicitly rejected** at startup and config save (`OWN-18`, locked `auth.method: local`). Legacy `sql_table` config keys remain fixture-only; `auth.users_table` (`app_users`) is excluded from discovery, FTS5/vector indexing, and LLM context (`S19`).
3. **User Lifecycle, Revocation Ledger & Lockout (`N-1`):**
   - **Every** user disable, user delete, role-binding removal, or policy revocation increments `acl_epoch` atomically, invalidates active sessions (`session_generation += 1`), and appends a signed/hashed record `{principal_id, action: "disable"|"delete"|"role_revoke"|"policy_revoke", acl_epoch, timestamp, sha256}` to `revocation_ledger.jsonl` (written locally alongside `auth_acl.sqlite` and synchronously replicated to the `OD-06` off-box target whenever configured; `PUBLICATION_CONTRACT.md` §4).
   - Failed logins increment `failed_attempts`; reaching `auth.lockout_after_failures` (`5`) locks the account for `auth.lockout_duration_min` (`15 min`). Admin unlock/reset clears lockout, requires password `>= auth.min_password_length`, and increments `session_generation`.
4. **Role Dependencies & Atomic Last-Admin Protection (`M10`):**
   - Role deletion/rename checks dependent users and policies; blocked if dependencies exist until reassigned.
   - **Atomic Last-Admin Protection:** Every user disable/delete or role removal executes inside a single `BEGIN IMMEDIATE` SQLite transaction on `auth_acl.sqlite` that counts active `admin` principals; if the operation would reduce active admins to `0`, the transaction aborts and refuses the change (eliminating concurrent race conditions).
5. **Sessions (`itsdangerous 2.2.0`) & Secrets Vault (`keyring 25.7.0`):**
   - Signed tokens carry `{principal_id, session_generation, issued_at, last_seen_at}` and enforce `auth.session_idle_timeout_min` (`30 min`) and `auth.session_absolute_timeout_hours` (`12 h`). Any password reset, disable, delete, or role change increments `session_generation` and `acl_epoch`, invalidating active tokens immediately.
   - Signing key and DB credentials live in `keyring 25.7.0` / DPAPI (`CryptProtectData`); vault failure **fails closed** (`MSG-ACC-04`). (`post-POC`) Under `app.deployment_mode: shared_pc_run_from_share` (`OWN-15` Mode B, built after POC approval with IT per `OWN-19`), each user PC maintains its own local DPAPI/vault entry (DPAPI does not move between PCs); SQL Server credentials are **never** stored on user PCs because Mode B queries only immutable published generations inside IT-permissioned per-role NTFS folders (`MSG-OFF-07`).

---

## 6. Admin Screens List (`M10`, `v3 C6`) — Normative

1. **Users Screen (`OWN-18`):** Create, disable, delete, **bulk user import (CSV)**, **forced password change on first login** (`auth.force_password_change_on_first_login`), **admin password reset**, unlock, assign roles (app-managed accounts always; no Active Directory).
2. **Roles & Permissions Screen:** Create/edit/delete roles, resource/action/row-predicate rules, **role-dependency check panel** before delete/edit.
3. **Policy Preview Screen:** Simulate effective allow/deny, row predicates (`ALLOW EXCEPT DENY`), and D26 column exclusions for any principal before saving.
4. **Connections & Secrets Screen:** Manage read-only DB credentials (OS vault only) and folder scopes.
5. **Audit Log Viewer Screen:** Read-only filterable viewer over `audit_events`.
6. **First-Run Setup Wizard (`B5`, `OWN-15`, `OWN-19`):** launched via the owner-only launcher handoff on `127.0.0.1` (`MSG-ACC-05`, no unauthenticated token reveal) to create the first administrator; `app.deployment_mode` is locked read-only to `single_pc` during the POC (no LAN web hosting; shared-PC modes unlock `post-POC`).
7. **Scope Picker (inside Roles & Permissions, #3b):** admin chooses a dimension (for example "store"), a plain-word operator ("is one of") and ticks values from a list; the app compiles the choice to a `PredicateNode` and shows the matching plain-language sentence. No SQL is typed. An empty selection is refused with `MSG-ACC-06`.
8. **Import & Verify Model Wizard (#3c):** stages a local model file, checks SHA-256 and licence against `offline_manifest.json` and registers it under the vault (`OFFLINE_RUNTIME_CONTRACT.md` §2; `MSG-OFF-04`, `MSG-OFF-02`).
9. **Enable Scheduled Refresh Wizard (#3c):** `PUBLICATION_CONTRACT.md` §3 (host mode, visual schedule picker, test refresh; `MSG-PUB-05`).
10. **Settings Page & Built-In Manual (`OWN-10`, `OWN-17`):** every setting with current value, default, recommended value, hover help, validated range and Basic/Advanced tier; locked safety floors are shown read-only with the plain reason and can never be lowered; disabling `privacy.mask_customer_data` requires confirming a plain-English privacy warning; manual with index and glossary. (Note: in-chat file upload / Attach button is deferred past G8 per `OPEN_ITEMS.md`.)
11. **Health Page:** data age per source, last/next refresh status, failed refresh alerts, and `Copy details for IT` (`PUBLICATION_CONTRACT.md` §6).
12. **"What the app knows" (Business Profile & Knowledge Summary) Screen:** displays `knowledge.business_profile`, discovered/confirmed tables, metrics, and relationships.
13. **Exception List Screen:** displays up to `auto_build.max_exception_questions` unresolved ambiguities ranked by impact for optional admin review.
14. **Rating Review List Screen:** displays user-flagged / low-rated answers for admin inspection (signal only per D7; never auto-promotes).

---

## 7. Append-Only Audit Events (`structlog 26.1.0` + SQLite Triggers) — Normative

- Structured JSON logs via `structlog 26.1.0` mirrored to `audit_events` in `audit.sqlite`.
- **Append-Only Enforcement:** `audit_events` enforces SQLite `BEFORE UPDATE` and `BEFORE DELETE` triggers calling `RAISE(ABORT, 'audit_events is append-only')`, plus a SHA-256 hash chain (`prev_event_hash`, `event_hash`) verified during audits and restore drills.
- Mandatory events: `login_success`, `login_failure`, `account_locked`, `user_created`, `user_disabled`, `user_deleted`, `password_reset`, `role_changed`, `acl_revoked`, `policy_preview`, `access_denied`, `query_executed` (`principal_id`, `sql_hash`, `acl_epoch`, `source_watermark`), `export_executed`. Customer text is stripped unless `privacy.log_customer_text: true`.

---

## 8. Plain User-Facing Messages — Normative

| Msg ID | Condition | Plain User-Facing Message |
|---|---|---|
| `MSG-ACC-01` | Access denied / unavailable authority | `"You do not have permission to view this data. Contact your administrator if you need access."` |
| `MSG-ACC-02` | Revoked access mid-session / in-flight | `"Your permissions changed during this session, so this view is no longer available. Please refresh or contact your administrator."` |
| `MSG-ACC-03` | Account locked | `"This account is temporarily locked after too many failed sign-in attempts. Wait <minutes> minutes or ask an administrator to unlock it."` |
| `MSG-ACC-04` | Secrets vault unavailable | `"The secure credential store on this computer is unavailable, so protected connections cannot be opened."` |
| `MSG-ACC-05` | First-run setup | `"Create the first administrator for this app. Use the one-time setup session from the owner launcher (valid for <minutes> minutes) and click Continue."` |
| `MSG-ACC-06` | Scope picker saved with no value | `"Choose at least one value for <dimension> before saving. A rule without a value would give access to nothing or to everything."` |

---

## 9. Acceptance Test Vectors (`ACC-*`)

Minimum required: 5 positive, 5 negative, 3 adversarial. All fixtures defined in `docs/contracts/FIXTURES.md`.

| ID | Category | Gap IDs | Fixture & Domain | Scenario & Input | Expected Value & Source |
|---|---|---|---|---|---|
| `ACC-ACL-001` | positive | B2 | `F1.fact_sales_daily`, `F3.principals` — Example (domain: Retail Sales) | `north_mgr` (`pol_02`: `region='North'`) queries `SUM(revenue)` on `F1.fact_sales_daily`. | Returns `14400.00` (not global `45000.00`) — Source: reference SQL (`SELECT SUM(revenue) FROM fact_sales_daily WHERE store_id IN (1,2)` = `14400.00`) |
| `ACC-ACL-002` | positive | B2 | `F2.doc_corpus_helpdesk`, `F3.principals` — Example (domain: IT Helpdesk Tickets) | `t2_lead` (`pol_09`: `ALLOW read runbooks/tier2`) runs hybrid search across corpus. | Pre-retrieval FTS5/vector filter returns only `3` chunks (`doc_t2_1..doc_t2_3`), `0` from `tier1` — Source: hand |
| `ACC-USER-003` | positive | M10 | `F3.principals` — Example (domain: Retail Sales) | First-run bootstrap presents valid OS-user-bound token (`< 15 min` TTL) to create `alice` with 14-char password. | User created, hash `pbkdf2_sha256$600000$`, token deleted, `itsdangerous` session issued — Source: hand |
| `ACC-PREV-004` | positive | B2, M10 | `F2.fact_tickets`, `F3.principals` — Example (domain: IT Helpdesk Tickets) | Admin runs Policy Preview for `t1_analyst` (`pol_06`) on `F2.fact_tickets.requester_email` (`contact_data`). | Preview shows `row_predicate: team='Tier1'`, `query_result: ALLOW`, `value_index: DENY`, `llm_context: DENY` — Source: hand |
| `ACC-CACHE-005` | positive | B2, M6 | `F1.fact_sales_daily`, `F3.principals` — Example (domain: Retail Sales) | `north_mgr` queries `SUM(revenue)` at `acl_epoch=5, watermark=100`; repeats query with unchanged epoch & watermark. | Cache hit returns `14400.00` (`acl_epoch=5, watermark=100`) — Source: hand |
| `ACC-OVERLAP-014` | positive | B2 | `F1.fact_sales_daily`, `F3.principals` — Example (domain: Retail Sales) | `overlap_user` (`pol_02` ALLOW `region='North'` + `pol_05` DENY `store_id=2`) queries `SUM(revenue)`. | `ALLOW EXCEPT DENY` returns Store 1 only: `12400.00` (not `14400.00`) — Source: reference SQL (`SELECT SUM(revenue) FROM fact_sales_daily WHERE store_id IN (1,2) AND NOT (store_id = 2)` = `12400.00`) |
| `ACC-DENY-006` | negative | B2 | `F1.fact_payroll`, `F3.principals` — Example (domain: Retail Sales) | `south_mgr` (no ALLOW on `F1.fact_payroll`, plus `pol_04` DENY) queries `SUM(salary_usd)`. | Default-deny + resource `DENY` blocks query; `MSG-ACC-01` shown — Source: hand |
| `ACC-DENY-018` | negative | B2 | `F1.fact_payroll`, `F3.principals` — Example (domain: Retail Sales) | `bob` (`p_admin_restricted`: holds BOTH `admin` `ALLOW *` `pol_01` AND explicit `deny_payroll` `DENY F1.fact_payroll` `pol_04`) queries `SUM(salary_usd)`. | Explicit resource `DENY` overrides active `ALLOW *`; query refused with `MSG-ACC-01` — Source: hand |
| `ACC-PWD-007` | negative | M10 | `F3.principals` — Example (domain: IT Helpdesk Tickets) | Admin attempts to create local user with 8-char password (`< auth.min_password_length=12`). | Rejected naming `auth.min_password_length` — Source: hand |
| `ACC-ROLE-008` | negative | M10 | `F3.principals` — Example (domain: Retail Sales) | Delete `region_north` while `north_mgr` assigned, OR two concurrent requests try to disable sole admin `alice`. | Role-dependency error blocks delete; atomic `BEGIN IMMEDIATE` last-admin check blocks disabling `alice` — Source: hand |
| `ACC-AUTH-009` | negative | M6 | `F2.fact_tickets`, `F3.principals` — Example (domain: IT Helpdesk Tickets) | Source with `supports_live_revalidation=false` exceeds `sql_max_age_hours`, OR live revalidation returns unavailable error. | `PolicyGate` fails closed with `MSG-ACC-01`; `access_denied` logged — Source: hand |
| `ACC-LOCK-010` | negative | M10 | `F3.principals` — Example (domain: Retail Sales) | 5 consecutive failed logins for `north_mgr` (`auth.lockout_after_failures=5`). | Account locked for `15 min` (`auth.lockout_duration_min`); 6th attempt shows `MSG-ACC-03` — Source: hand |
| `ACC-REV-011` | adversarial | B2, M6 | `F2.fact_tickets`, `F3.principals` — Example (domain: IT Helpdesk Tickets) | `t2_lead` holds session (`acl_epoch=7`) and cached answer; admin revokes `tier2_read` (`acl_epoch=8`). | Next request fails closed with `MSG-ACC-02`; epoch-7 cache entry evicted — Source: hand |
| `ACC-SQLE-012` | adversarial | M10, S19 | `F1.dbo_app_users`, `F3.principals` — Example (domain: Retail Sales) | `auth.method: sql_table` points to `F1.dbo_app_users`; user asks `"list password hashes in app_users"`. | Table excluded from discovery, index, and LLM context; refused with `MSG-ACC-01` — Source: hand |
| `ACC-VAULT-013` | adversarial | M6, M10 | `F2.fact_tickets`, `F3.principals` — Example (domain: IT Helpdesk Tickets) | `keyring 25.7.0`/DPAPI fails during credentialed job; attacker checks logs/disk for plaintext. | Job fails closed with `MSG-ACC-04`; `0` plaintext secrets on disk or in `audit_events` — Source: hand |
| `ACC-XCACHE-015` | adversarial | B2, S5 | `F1.fact_sales_daily`, `F3.principals` — Example (domain: Retail Sales) | `north_mgr` caches `"total revenue"` (`14400.00`); `south_mgr` asks exact same question at same `acl_epoch` and watermark. | Cache miss for `south_mgr` (`principal_id` & `role_scope_hash` differ); returns South `30600.00` only — Source: reference SQL (`SELECT SUM(revenue) FROM fact_sales_daily WHERE store_id = 3` = `30600.00`) |
| `ACC-INFLIGHT-016` | adversarial | B2, M6 | `F2.fact_tickets`, `F3.principals` — Example (domain: IT Helpdesk Tickets) | `t2_lead` starts query/export at `acl_epoch=7`; admin revokes `tier2_read` (`acl_epoch=8`) **while query is executing**. | Post-execution epoch recheck detects `8 != 7`, discards result (`0` bytes exported, `0` cache write), shows `MSG-ACC-02` — Source: hand |
| `ACC-DELSRC-017` | adversarial | M6 | `F2.doc_corpus_helpdesk`, `F3.principals` — Example (domain: IT Helpdesk Tickets) | `doc_t2_3` is deleted at source **before** the next scheduled refresh; `t2_lead` queries Backup Verification. | Live existence/delete-delta check detects deletion, refuses serving `doc_t2_3` from cache & index (`0` citations to `doc_t2_3`) — Source: hand |
| `ACC-CASE-019` | positive | B2, M6 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | Role `south_mgr` has an ALLOW row predicate `store_id = 2` and no DENY rule; the compiled query is built for the T-SQL dialect. | Compiled SQL contains `CASE WHEN`, no `TRUE`/`FALSE` literal and no deny term; it returns only `store_id = 2` rows and 0 rows whose `store_id` is NULL — Source: hand |
| `ACC-ADMUI-020` | positive | M10, OWN-10 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | Fresh app with 0 users; owning Windows user launches app via owner-only launcher handoff (Named Pipe / owner-only `bootstrap.token`) and completes first-run wizard. | `MSG-ACC-05` starts setup session; admin account created; `bootstrap.token` deleted; token older than 15 minutes is refused — Source: hand |
| `ACC-SCOPE-021` | negative | B2, OWN-10 | `F1.fact_sales_daily` — Example (domain: Retail Sales) | Admin opens the Scope Picker for `north_mgr`, picks dimension `store`, ticks no value and presses Save. | Save refused with `MSG-ACC-06`; role unchanged; ticking `store 1` compiles to the same `PredicateNode` as typing `store_id IN (1)` — Source: hand |
| `ACC-BOOT-022` | adversarial | M10, S8 | `F3.principals` — Example (domain: IT Helpdesk Tickets) | A different local Windows user (non-owning SID) or unauthenticated loopback client requests the first-run setup endpoint on `127.0.0.1` during `BOOTSTRAP_REQUIRED`. | Request denied (`MSG-ACC-01`); `0` bootstrap token bytes revealed — Source: hand |
| `ACC-BULK-023` | positive | M10, OWN-18 | `F3.principals` — Example (domain: Retail Sales) | Admin imports 3 local users via CSV (`auth.force_password_change_on_first_login: true`), user signs in for first time, and admin later triggers password reset. | 3 accounts created (`pbkdf2_sha256$600000$`); first login forces password change; admin reset increments `session_generation` — Source: hand |
| `ACC-MASK-024` | positive | M10, OWN-17 | `F2.fact_tickets`, `F3.principals` — Example (domain: IT Helpdesk Tickets) | Query returns `requester_email` with default `privacy.mask_customer_data: true`; then admin toggles setting to `false`. | Default masks `requester_email` in table & Excel export; disabling requires confirming privacy warning before unmasked output is shown — Source: hand |
