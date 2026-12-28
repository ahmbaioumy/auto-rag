# G5 Refresh, Freshness, and Access Control — Manual & Glossary Draft (OWN-10)

## Admin Manual Entries

### Refresh & Freshness Settings (`refresh.*`)

- **`refresh.mode`** (`scheduled` | `manual` | `freshness_triggered`, default `scheduled`, recommended `scheduled`): Controls how data refreshes are triggered. Leave on `scheduled` so each source updates on its own timetable; missed runs show a truthful stale state.
- **`refresh.daily_time`** (24h `HH:MM`, default `02:00`, recommended `02:00`): Fallback daily start time used by any source without its own schedule.
- **`refresh.sql_schedule`** (cron expression or `daily_time`, default `daily_time`, recommended `daily_time`): Default timetable for updating SQL database sources.
- **`refresh.sql_max_age_hours`** (int `1..8760`, default `24`, recommended `24`): Maximum allowed age (in hours) for SQL source snapshots. Within this limit, historical snapshots are allowed and labelled with snapshot time and age; beyond this limit or when age is unknown, all answers from that source are blocked.
- **`refresh.sql_retries`** (int `0..10`, default `3`, recommended `3`): Retry attempts for a failed SQL source refresh.
- **`refresh.sql_retry_delay_min`** (int `1..240`, default `15`, recommended `15`): Minutes between SQL source refresh retries.
- **`refresh.sql_stale_behavior`** (`fail_closed`, locked default `fail_closed`): Locked safety policy ensuring expired or unknown-age SQL data is never served as current and `latest` requests fail closed without live confirmation.
- **`refresh.documents_schedule`**, **`refresh.documents_max_age_hours`**, **`refresh.documents_retries`**, **`refresh.documents_retry_delay_min`**, **`refresh.documents_stale_behavior`**: Equivalent refresh timetable, maximum age, retry, and locked `fail_closed` policy for document sources.
- **`refresh.per_source_overrides`** (`list[source_refresh]`, default `[]`): Optional per-source overrides of `schedule`, `max_age_hours`, `retries`, `retry_delay_min`, and `stale_behavior` (`fail_closed` only). Rejects empty `source_id`, duplicate `source_id`, out-of-range numbers, invalid schedules, and unknown keys.
- **`refresh.host_mode`** (`catch_up_on_wake` | `always_on_host`, default `catch_up_on_wake`, recommended `catch_up_on_wake`): `catch_up_on_wake` (default for `single_pc`) catches up missed runs at sign-in; `always_on_host` runs on schedule on an always-on host.
- **`refresh.lease_ttl_sec`** (int `60..3600`, default `300`), **`refresh.heartbeat_interval_sec`** (int `10..300`, default `30`): Worker lease timeout and heartbeat interval.
- **`refresh_capture.default_max_pages`** (int `1..10000`, default `100`, recommended `100`): Maximum number of paginated source pages fetched during a single refresh capture before failing closed as incomplete.
- **`refresh_capture.default_max_records`** (int `1..1000000`, default `50000`, recommended `50000`): Maximum number of records fetched during a single refresh capture before failing closed as incomplete.
- **`refresh_capture.default_sql_page_size`** (int `1..10000`, default `100`, recommended `100`): Default number of rows requested per keyset SQL page during refresh capture (clamped below `sources.max_rows_per_query` minus `refresh_capture.lookahead_rows` so completion is never decided on a capped query).
- **`refresh_capture.lookahead_rows`** (int `1..100`, default `1`, recommended `1`): Extra rows fetched per keyset SQL page beyond the page size to prove whether additional pages remain.

### Privacy & Language Guardrails

- **`privacy.mask_customer_data`** (bool, default `true`, recommended `true`): Masks customer contact references in answers and evidence.
- **`privacy.release_check_min_length`** (int `1..4`, highest allowed value 4, default `4`, recommended `4`, Settings > Privacy): Hidden fields are always removed from the text field by field. As a last check before release, the app also searches the answer for hidden values as whole words; values shorter than this many letters or digits are skipped, because small numbers and codes would block ordinary answers. Each skip is written to the admin record as "not release-checked: short/numeric" (source and field name, never the value). Lower it to check shorter values (more answers may be refused); raise it to skip longer ones (weaker last check).
  Values shorter than this are not checked. Limit: short customer ids are protected only by removing the hidden field.
- **Items about a hidden field:** If an item built from data (for example `sql`) is about a hidden field, its text and other values (except short fixed words `unit`, `grain`, `variant`, `direction`) are collected and removed, and the item is marked unusable (`MSG-PRV-01`). Items from a company definition or pack (`pack`, `admin_edit`) keep their text after replacing hidden field names with `(hidden field)`.
- **Table form:** If a knowledge object holds a list of names that includes a hidden field together with a list of lists (table rows), the app refuses the item with `MSG-PRV-01` rather than guessing columns by position.
- **Known limit:** If a hidden value stands ONLY in free text, and nowhere under a hidden field, name, or value key of that source, the app cannot know that it is one (this is true for every item, not a gap in the walk; it no longer applies to data-built items about a hidden field, which are removed and marked unusable with `MSG-PRV-01`).
- **Pack authoring rule:** No personal names in pack texts.
- **English-Only Questions (`MSG-SEM-05`)**: Non-English questions are refused with `MSG-SEM-05`.

## Glossary

- **Release Check**: The last look at an answer before it is shown; refuses it if a value from a hidden field appears as a whole word.
- **Completion Marker**: Explicit end-of-stream signal (`complete=True` with `next_cursor=None`) required before a paginated source capture can publish. Incomplete or over-limit captures never prune existing records or advance the source cursor.
- **Source Cursor (`source_cursors`)**: Durable per-source cursor and watermark persisted in the same atomic SQLite transaction as generation publication and `refresh_runs` status.
- **Freshness Decision Table**: Policy governing `latest` (always refused with `MSG-REF-01` in POC per OD-05) and `historical` (allowed and labelled with snapshot time and age when `age_hours <= max_age_hours`; blocked when unknown or expired).
- **Pre-Release ACL Re-Check**: Verification of the principal's current permissions and `acl_version` against the pinned request snapshot immediately before releasing an answer or writing to cache.
- **Cache Identity**: Composite key `(question, principal_id, effective_role_scope, knowledge_generation, acl_version, source_watermarks)` isolating cached answers across principals, roles, generations, ACL epochs, and source watermarks.
