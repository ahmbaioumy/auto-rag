# G8 early slice proposals (UNTESTED)

Nothing in this list has been added to the kit or configuration. These strings and settings require owner review before product integration.

## Proposed UI text

| Location | Proposed text |
|---|---|
| Application name | Example Assistant (test fixture only; replace with approved product name) |
| Navigation landmark | Main navigation |
| Settings page heading | Settings |
| Group heading | Basic |
| Example setting label | Hide customer details |
| Example setting description | Hide customer details in answers. |
| Example setting help | Keep this on for normal use. |
| Metadata labels | Default; Recommended; Allowed values; Level |
| Locked value treatment | Hidden |

The renderer currently displays labels, descriptions, help and metadata supplied by its input. The static template contains the listed structural labels; these remain proposals pending approval and a later localization/catalogue integration.

## Proposed dependencies

See `G8-DEPENDENCY-LIST.md`. Candidate packages and required version, licence, size and hash evidence are listed there. No package is approved or downloaded.
## Early slice 2 text catalogue proposals

| ID | Proposed English text |
|---|---|
| UI-USERNAME | Username |
| UI-PASSWORD | Password |
| UI-SIGN-IN | Sign in |
| UI-NEW-PASSWORD | New password |
| UI-CONFIRM-PASSWORD | Confirm password |
| UI-CHANGE-PASSWORD | Change password |
| UI-QUESTION | Question |
| UI-ASK | Ask |
| UI-WHY | Why this answer |
| UI-CANCEL | Cancel |
| UI-THUMB-UP | Helpful |
| UI-THUMB-DOWN | Not helpful |
| UI-REFRESH-HEALTH | Refresh health |
| UI-ENGINE-STATE | Engine state |
| UI-MODEL-STATE | Model state |
| UI-ROLE | Role |
| UI-STATUS | Status |
| UI-DEFAULT | Default |
| UI-RECOMMENDED | Recommended |
| UI-ALLOWED | Allowed values |
| UI-LEVEL | Level |
| UI-LOCKED | Locked |
| UI-HIDDEN | Hidden |
| UI-CSV-SIZE | CSV file is too large. |
| UI-CSV-MALFORMED | CSV file is not valid. |
| UI-CSV-HEADER | Use username, role, and temporary_password columns. |
| UI-CSV-ROWS | CSV file has too many rows. |
| UI-CSV-COLUMNS | Enter three values. |
| UI-CSV-FORMULA | Formula-like username or role is not allowed. |
| UI-CSV-USER-ROLE | Username or role is not allowed. |
| UI-CSV-DUPLICATE | Username is already used. |
| UI-CSV-PASSWORD | Temporary password is too short. |

| UI-ANSWER | Answer |
| UI-SOURCES | Sources |

| UI-ON | On |
| UI-OFF | Off |
| UI-EMPTY | Empty |
| UI-NONE | Not set |
| UI-NONE-SELECTED | None selected |
| UI-CHANGED-ON-PAGE | Changed on its own page |
| UI-NOT-DECIDED | Not decided yet |
| UI-SAVE | Save |
| UI-SETTINGS-INDEX | Settings index |
| UI-BASIC | Basic |
| UI-ADVANCED | Advanced |

## Schema wording to clean up before display

These phrases appear in schema labels, descriptions, or help. Remove the internal reference while keeping the user-facing meaning.

| Schema key and field | Current phrase |
|---|---|
| app.test_mode.help | Set only by the POC test profile. Shows a red TEST MODE banner on every screen and in every export. |
| app.deployment_mode.help | POC runs in single_pc mode only (OWN-19, zero IT/admin). Shared-PC modes unlock post-POC after IT approval. |
| network.allowed_hosts.help | Computer names the app may connect to. Default is this computer only (P1 / OWN-14: NO internet ever; admin-approved company LAN services such as read-only SQL servers, backup share, or company model API are allowed). Internet addresses are always blocked. |
| network.engine_host.help | Where the engine listens. Locked to 127.0.0.1 only (OWN-15: NO LAN web hosting; shared PC uses Remote Desktop or Run-from-share with IT NTFS folders). |
| sources.query_timeout_sec.description | Longest time one query may run (PM DBA load cap default: 30s). |
| sources.query_timeout_sec.help | Longest time one query may run (PM DBA load cap default: 30s). |
| sources.python_tds_enabled.help | Locked disabled (false) until live SQL Server TDS TLS proof passes (OI-35, PM Ruling #3). |
| auto_build.exclude_sensitive_columns.help | Always on. Two classes of columns are found by their values. Secrets (password hashes, salts, national or government ID numbers, card-like numbers) are never indexed, sent to the model or shown. Contact data (phone numbers, email addresses, customer references) is never put in the search index or sent to the model as context; it may still appear in query results shown to users who are allowed to see that data while customer-data masking is off (privacy.mask_customer_data, D6). |
| knowledge.summary_grains.description | Optional speed aid: pre-built summaries made at each refresh. Not used before the question-answering phase (G4); the value is kept for later. A summary is never the source of an answer's number; numbers always come from a live read-only query (knowledge layer K4, no data copy). |
| knowledge.summary_grains.help | Optional speed aid: pre-built summaries made at each refresh. Not used before the question-answering phase (G4); the value is kept for later. A summary is never the source of an answer's number; numbers always come from a live read-only query (knowledge layer K4, no data copy). |
| refresh.mode.help | How refresh starts. Default is scheduled per source (owner principle P3, 2026-12-14: scheduled per-source refresh is critical). A closed app cannot run a schedule by itself; any OS task or always-on host must be explicit, and missed runs show a truthful stale state. |
| model.engine_type.help | Default is a user-supplied local model server reached on the loopback address (v6.1 core defaults, Q26a). The bundled runtime is optional. An in-house model on a private LAN is superseded at runtime by owner principle P1 (2026-12-14). |
| model.source.help | Where AI answers are generated (OWN-14): local (default), company_model_api, or local_first_with_company_fallback. |
| model.company_api_url.help | Approved HTTPS URL of an internal company model service on the LAN (OWN-14); host must be in network.allowed_hosts. |
| conversation.cache_answers_until_refresh.help | Reuse answers to identical questions until the next refresh. Answers are cached per data-access scope, never shared across scopes. The cache key includes source watermark and ACL epoch (Q26b). The cache is cleared at every refresh and is never used for a question whose period includes today, which is always read live. |
| conversation.latest_bypasses_cache.help | Always on (Q26b). Questions that need the latest or current data bypass the answer cache unless the source watermark and ACL epoch are revalidated live. |
| uploads.user_upload_types.help | Deferred past G8 (OI-33): Attach button is hidden until an upload & prompt-injection contract is added. |
| auth.method.help | Where usernames and passwords are kept. Locked to local = app-managed accounts always (OWN-18; includes CSV bulk import, forced password change on first login, and admin reset; no Active Directory). auth.method=sql_table is rejected at startup/save. |
| auth.hashing.help | How passwords are stored. Local users are always stored with pbkdf2_sha256 (strong, salted, slow). For the sql_table method this names the method your users table already uses. sha256_salt_prefix is for POC test data only. |
| auth.allow_weak_hashing.description | Legacy test-only switch that is blocked for normal app accounts. Leave off so all user passwords use strong protection. |
| auth.allow_weak_hashing.help | Legacy fixture-only switch (OWN-18; sql_table is rejected at startup/save). Local users can never use a weak method. |
| auth.users_connection.description | Legacy test-only setting naming a saved database connection for old user tables. Leave blank for normal local accounts. |
| auth.users_connection.help | Legacy fixture-only (OWN-18). Saved database connection name for legacy sql_table fixtures. |
| auth.users_table.description | Legacy test-only setting naming an old database user table. The app never reads this table; leave blank for normal use. |
| auth.users_table.help | Legacy fixture-only (OWN-18). Table with usernames and passwords. The build never reads this table. |
| auth.column_username.description | Legacy test-only setting for the username column in an old user table. Not used with local accounts. |
| auth.column_username.help | Legacy fixture-only (OWN-18). Username column. |
| auth.column_password_hash.description | Legacy test-only setting for the hashed password column in an old user table. Not used with local accounts. |
| auth.column_password_hash.help | Legacy fixture-only (OWN-18). Password column (hashed). |
| auth.column_salt.description | Legacy test-only setting for the password salt column in an old user table. Not used with local accounts. |
| auth.column_salt.help | Legacy fixture-only (OWN-18). Salt column, if used. |
| auth.column_role.description | Legacy test-only setting for the role column in an old user table. Not used with local accounts. |
| auth.column_role.help | Legacy fixture-only (OWN-18). Role column. |
| auth.column_active.description | Legacy test-only setting for the active-status column in an old user table. Not used with local accounts. |
| auth.column_active.help | Legacy fixture-only (OWN-18). Active flag column. |
| auth.force_password_change_on_first_login.help | Requires newly imported or admin-reset local users to set a new password at first sign-in (OWN-18). |
| roles.scope_column.description | Legacy test-only setting for the data-scope column in an old user table. With local accounts, set each user's access scope on the Users screen. |
| roles.scope_column.help | Legacy fixture-only (OWN-18). With local users the admin sets each user's values on the Users screen. |
| evaluation.structure_f1_min_dev.description | Lowest F1 score of the automatically built semantic model against the answer key on the development databases, per item type (joins, grains, additivity, identities, metric formulas, sample tables, sensitive columns). |
| evaluation.structure_f1_min_dev.help | Spike mark A1 (also gates E2, E3 and E17): lowest F1 score of the automatically built semantic model against the answer key on the development databases, per item type (joins, grains, additivity, identities, metric formulas, sample tables, sensitive columns). |
| evaluation.structure_f1_min_heldout.help | Spike mark A1 (also gates E2, E3 and E17): same, on each held-out database the builder never saw. Wrong additivity on held-out databases must be zero regardless (A1-add). |
| evaluation.retrieval_recall_at5_min_pct.help | E4 and spike mark D1: share of test questions whose supporting document passage is in the top 5 results (85 by decision D24). |
| evaluation.arabic_recall_at5_min_pct.help | E5 (Arabic questions). DEFERRED by owner decision D5: v1 accepts English questions only, so this is not a gate. The key stays so the gate can be switched on when Arabic questions are built. |
| evaluation.calibration_min_lower_bound.help | Spike mark A2(b): the 95% lower bound of precision that automatically accepted knowledge, pooled across item types, must reach on the unseen (held-out) test databases. Per-type bounds are reported only. If the pooled bound is missed, accepted items keep their labels and the label rate (M11) is re-checked. |
| evaluation.root_cause_first_required.help | E8: planted causes that must be ranked first (out of 5). |
| answer.generated_sql_fallback.help | Decided off by the lead architect (D19). When a question cannot be expressed as a typed query, the model may write SQL over virtual views written as CTEs inside the query (nothing is created in the source) that carry the role filters; checked and labelled. Off = refuse those questions. Only the separate measured fallback arm of the proof gate (G4) turns it on. |
| retrieval.rerank_enabled.help | Re-score the best candidates with a local reranking model. Off by default (Q22): enable only after a held-out quality gain and latency budget are proven. |
| privacy.mask_customer_data.help | Hide customer names, phone numbers, emails and IDs in answers, exports and evidence panels. ON by default (OWN-17, 2026-12-15); disabling shows a privacy warning that the admin must confirm. |

| UI-SECRET-SAVED | Saved; leave empty to keep it |
| UI-SECRET-NOT-SET | Not set |
| UI-CHOICE-UNAVAILABLE | Saved value is not one of the current choices. |\n