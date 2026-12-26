# G5 step 2: message wording proposals for the kit (engine uses reason codes now; kit NOT changed in this step)

Collected per PM decision 5 (2026-12-23). Each row: engine reason code -> where it appears -> proposed admin/user text.

| Engine reason code | Where (step) | Proposed id | Proposed text |
|---|---|---|---|
| `selected_table_missing` (blind spot, `discovery.SELECTED_TABLE_MISSING`; message field holds the code today) | 2a, scan | `MSG-DISC-BS-selected_table_missing` | "A table chosen on the Tables screen does not exist or cannot be read with this login, so the refresh is incomplete and nothing was replaced. Check the table name or ask whoever looks after the database for read access." |
| column `why` = `scan_incomplete` / `empty` / `hidden` / `not_readable` / `not_checked` / `too_few_values` (per-column result, tag `unchecked`) | 2a, classification | `MSG-PRV-COL-unchecked` | "This column has not been checked for sensitive content ({why}), so it is not used in answers." |
| views-only login (no readable table) | 2b | `MSG-REF-05` | "This database login can only see views, not tables. Views cannot be used as data sources yet, so nothing was built. Ask whoever looks after the database for read access to the tables." |
| structure changed since the last check (answer-time fingerprint) | 2c | `MSG-REF-06` | "The structure of this database changed since it was last checked, so this answer was blocked. Run Refresh now; answers work again after it succeeds." |
| refresh overdue (replaces the reason of MSG-REF-03 with live numbers) | 2b | `MSG-REF-03` (new wording) | "Structure and definitions of this source have not been checked for too long. Ask the admin to run Refresh now." |
| admin status after a refresh | 2b | `MSG-REF-STATUS-01` | "Structure checked at {time}. Numbers are always read live." |
| count not checked (count failed or timed out) | 2b | `MSG-REF-STATUS-02` | "The row count of this table could not be read this time; the structure was still checked." |
