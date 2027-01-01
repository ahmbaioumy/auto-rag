# WO-G3-KNOW S1a — neutral fixture specification

Designed cases only. **No expected answer, answer key or oracle is stated here**; those come in S1o from a different author.
Builder: `autorag/testsupport/g3_fixture.py` (deterministic, literals only). Pack: `neutral_pack/`. Snapshot: `fixture_snapshot.json`
(`content_sha256` = `c1520a1284ece20bf546d7653787f104ed864ad576351bfed8f30a4eb8e10c8b`; checked by `test_g3_fixture.py`). The scan's field `few_only` (layer repair) marks `store_segments.valid_to` as hidden for too few values alone; the column stays closed as before.

Hidden by settings (`auto_build.excluded_tables` = `store_costs`, `auth.users_table` = `account_users`): both tables exist in the DB but must not
appear in the snapshot. Views `v_cost_rollup` (on `store_costs`) and `v_cost_rollup_top` (on the view `v_cost_rollup`) are withheld: only their names
appear (rule R11). Hidden-id order (case B8 for S2): the snapshot drops every foreign key to a hidden table, so the references live in `neutral_pack/dated_definitions.yaml`.
Import-order rule: hidden ids are assigned in order of first reference while reading items in file order, pack files in manifest order, then
`dated_definitions.yaml`. In that file item `ihid_a` (subject `hid_001`) names `store_costs` first and item `ihid_b` (subject `hid_002`) names
`account_users` second; alphabetical order of the two names is the reverse of that file order (checked by the test); a reference is the `hidden_ref` field and any hidden column named in the formula (a hidden column counts as its table: one hidden id per hidden table); the import stores each hidden object only as `hidden-<n>`. Known G2 effect: `store_segments.valid_to` is hidden in the snapshot (`too_few_values`, 2 of 8 rows filled, fill rate 0.25).

## Tables (row counts are checked by the test)

| Table | Rows | Role in the design |
|---|---|---|
| `stores` | 6 | `region` north/south/east, `channel` web/shop; unique `store_code`. Stores 5, 6 have no orders, sales or targets (empty groups) |
| `store_segments` | 8 | Slowly changing: store 2 changes on 2026-03-01, store 4 on 2026-02-15; `valid_to` NULL = open |
| `products` | 6 | Unique `sku`; `unit_price` non-additive |
| `calendar` | 120 | 2026-01-01..2026-04-30; `month_key`, `is_month_start` |
| `orders` | 12 | Header with `shipping_fee`, `buyer_code` B01..B06 repeated across orders and stores, `cost_ref` to hidden `store_costs`; boundary rows on 01-31/02-01, 02-28/03-01, 03-31/04-01 |
| `order_lines` | 21 | Detail grain under `orders` (fan-out when joined to header measures) |
| `accounts` | 6 | `owner_ref` to hidden `account_users` |
| `account_balances` | 22 | Balance snapshots by `snapshot_date` (mid-month and month-end dates only, no first-of-month dates); account 2 February rows stored out of date order; account 4 has no January row |
| `store_month_targets` | 16 | Targets per store (1..4) and month 2026-01..04 |
| `daily_sales` | 24 | Rows below |
| `daily_fulfilment` | 12 | Rows below |
| `core_metric_sales` | 50000 | Copy of the CORE-METRIC-01 harness generator rule (see `core_metric_sales_rows()` in `g3_fixture.py`), used for `CORE-METRIC-02-G3-09`; `core_day` is a day number (1..30), not a date |
| `store_costs` (hidden) | 6 | |
| `account_users` (hidden) | 3 | |

`daily_sales` rows `(sale_id, store_id, sale_date, status, sales_amount, returns_amount, transactions)`:
(1,1,2026-01-31,booked,110,0,4) (2,1,2026-02-01,booked,117,3,5) (3,1,2026-02-28,booked,124,6,6) (4,1,2026-03-01,booked,131,9,3)
(5,1,2026-03-31,cancelled,138,0,4) (6,1,2026-04-01,booked,145,3,5) (7,2,2026-01-31,booked,120,0,5) (8,2,2026-02-01,booked,127,6,6)
(9,2,2026-02-28,booked,134,0,3) (10,2,2026-03-01,cancelled,141,6,4) (11,2,2026-03-31,booked,148,0,5) (12,2,2026-04-01,booked,155,6,6)
(13,3,2026-01-31,booked,130,0,6) (14,3,2026-02-01,booked,137,9,3) (15,3,2026-02-28,cancelled,144,6,4) (16,3,2026-03-01,booked,151,3,5)
(17,3,2026-03-31,booked,158,0,6) (18,3,2026-04-01,booked,165,9,3) (19,4,2026-01-31,booked,140,0,3) (20,4,2026-02-01,cancelled,147,0,4)
(21,4,2026-02-28,booked,154,0,5) (22,4,2026-03-01,booked,161,0,6) (23,4,2026-03-31,booked,168,0,3) (24,4,2026-04-01,booked,175,0,4)

`daily_fulfilment` rows `(fulfil_id = position, store_id, fulfil_date, requested, fulfilled)`:
(1,1,2026-01-05,10,8) (2,1,2026-01-06,5,5) (3,1,2026-02-02,3,1) (4,2,2026-01-05,10,9) (5,2,2026-01-06,2,0) (6,2,2026-02-03,4,3)
(7,2,2026-02-04,20,10) (8,3,2026-01-05,6,3) (9,3,2026-03-02,8,8) (10,3,2026-03-03,0,0) (11,4,2026-03-02,0,0) (12,4,2026-03-03,0,0)

Other tables are the literal lists in `g3_fixture.py` (`STORES`, `STORE_SEGMENTS`, `PRODUCTS`, `ORDERS`, `ORDER_LINES`, `ACCOUNTS`,
`ACCOUNT_BALANCE_ROWS`, `STORE_COSTS`, `ACCOUNT_USERS`, `FULFILMENT_ROWS`; `daily_sales` and `store_month_targets` come from the documented rules in
`daily_sales_rows()` and `target_rows()`).

## Data cases

Item rows named `iNNN*` are in `neutral_pack/dated_definitions.yaml`. That file is a fixture file, not a pack file (the pack format has no effective-date, scope,
authority or source field). Its items use source kind `fixture` with locator `fixture:dated_definitions.yaml#<item_id>`; items whose source is a real pack file use
kind `pack`. Asks are in its `asks:` block.
`field_map.yaml` maps every pack field to `table.column` and lists the declared dimensions and tables; every name used in a formula of the three pack/fixture
files is declared there (checked by the test).
The KPI ids are in `neutral_pack/definitions.yaml`; CASE / DISTINCT forms are in `neutral_pack/extra_formulas.yaml`.

| ID | Realised by |
|---|---|
| `KNW-CONF-001` | subject `s1`: items `i001a`, `i001b` (same rank, scope `{}`, overlapping dates, different formula) |
| `KNW-CONF-002` | subject `conf_002`: `i002a` verified_admin (owner system), `i002b` installed_pack |
| `KNW-CONF-003` | subject `conf_003`: `i003a` scope `{}`, `i003b` scope `{region: north}`; `stores.region` has `north` |
| `KNW-CONF-004` | subject `conf_004`: `i004a` verified_admin `{}`, `i004b` installed_pack `{region: north}` |
| `KNW-CONF-005` | subject `conf_005`: `i005a` `{region: north}`, `i005b` `{channel: web}`; `stores` has both `region` and `channel` |
| `KNW-CONF-006` | subject `conf_006`: `i006a` `[2026-01-01, 2026-03-01)`; calendar has 2026-03-01 |
| `KNW-CONF-007` | subject `conf_007`: `i007a` `[2026-03-01, null)`; calendar has 2026-02-28 |
| `KNW-CONF-008` | subject `s9`: no item at all |
| `KNW-CONF-009` | subject `conf_009`: `i009a` verified_admin (owner system) untraceable, `i009b` installed_pack traceable |
| `KNW-CONF-010` | subject `conf_010`: `i010a` data_evidence untraceable, `i010b` installed_pack traceable |
| `KNW-CONF-011` | subject `conf_011`: `i011a` model_draft only |
| `KNW-CONF-012` | subject `conf_012`: `i012a`, `i012b` same formula, different sources |
| `KNW-CONF-013` | subject `conf_013`: `i013a` empty interval, `i013b` end before start |
| `KNW-CONF-014` | subject `conf_014`: `i014a` `{region: south}`, `i014b` `{region: north}` expired; ask `{region: east}` (`stores.region` has `east`) |
| `KNW-CONF-015` | subject `conf_015`: `i015a` `{region: north}` expired at as_of |
| `KNW-ADM-001` | subject `adm_001`: `iadm_a` owner admin; `rebuild_items.iadm_sys` system item, overlapping, different content |
| `KNW-PROV-001` | item `iprov_a`, subject `NET_SALES` (its formula is `NET_SALES = ...`), source kind `pack`, file `definitions.yaml`, locator `kpis/NET_SALES` |
| `KNW-DIV-001` | integer columns `daily_fulfilment.requested` / `fulfilled`; KPI `FULFIL_RATE` (variants SUM_OVER_SUM, SUM_OVER_PEAK), rows (1,1,..,3,1) and others |
| `KNW-DIV-002` | `daily_fulfilment` rows with `requested = 0` (fulfil_id 10, 11, 12), and store 4 whose total requested is 0 |
| `KNW-DIV-003` | KPI `FULFIL_RATE` and extra formula `EX_NULLIF_RATIO` (compile only, no SQL run) |
| `CORE-METRIC-02-G3-01` | `orders.buyer_code` repeated across orders and stores; `BUYER_COUNT`, `EX_COUNT_DISTINCT` |
| `CORE-METRIC-02-G3-02` | `store_month_targets` is stored per store and month; `TARGET_TOTAL`; a daily request is finer than the stored grain |
| `CORE-METRIC-02-G3-03` | `orders` header (`shipping_fee`) joined to `order_lines`; KPIs `SHIPPING_TOTAL`, `LINES_TOTAL`; view `v_order_summary` |
| `CORE-METRIC-02-G3-04` | subject `cm02_04`: items `icm04_old` / `icm04_new` change on 2026-03-01; `daily_sales.returns_amount` rows around that date; `NET_SALES` |
| `CORE-METRIC-02-G3-05` | boundary rows on 01-31/02-01, 02-28/03-01, 03-31/04-01 in `daily_sales` and `orders` (`account_balances` has month-end dates 01-31, 02-28, 03-31 only); `orders.placed_at` carries end-of-day times (23:59:59 and 00:00:00), all in UTC |
| `CORE-METRIC-02-G3-06` | `account_balances` with `balance` (semi_additive:last); account 2 February rows out of date order; account 4 has no January row; `TOTAL_BALANCE` |
| `CORE-METRIC-02-G3-07` | `daily_fulfilment` with a row-ratio mismatch and `requested = 0` groups; `FULFIL_RATE` (two variants), `AVG_ROW_FULFIL` |
| `CORE-METRIC-02-G3-08` | subject `cm02_08`: `icm08_a`, `icm08_b` overlapping from 2026-05-01 |
| `CORE-METRIC-02-G3-09` | table `core_metric_sales` (50000 rows from the harness generator rule), field `core_amount`, KPI `CORE_AMOUNT_SUM`, filtered-sum item `icm09_a` (subject `cm02_09`) and extra formula `EX_CM01_FILTERED_SUM`; fixed-sum KPIs `SALES_SUM`, `SALES_TOTAL` also exist over `daily_sales`. See `answer_key.yaml#CORE-METRIC-02-G3-09` |

## Design cases outside the SC vectors

| ID | Realised by |
|---|---|
| B8 | items `ihid_a` (names `store_costs`) then `ihid_b` (names `account_users`) in `dated_definitions.yaml`; subjects `hid_001`, `hid_002` |

## Cases that need no fixture data

These vectors exercise the knowledge store or configuration only; the neutral fixture is not used.

| ID | Reason |
|---|---|
| `KNW-AUTH-001` | Config validation; its swap step reuses the `KNW-CONF-002` items |
| `KNW-ATOM-001` | Store commit and kill test |
| `KNW-RB-001` | Store rollback |
| `KNW-ROLLFWD-001` | Store version numbers |
| `KNW-GC-001` | Store cleanup |
| `KNW-GC-002` | Store cleanup with a pin |
| `KNW-PIN-002` | Store stale pin and lock |
| `KNW-PIN-003` | Store stale pin and lock |
| `KNW-PIN-004` | Store stale pin and lock |
| `KNW-PIN-005` | Store stale pin and lock |
| `KNW-LOCK-002` | Store lock takeover |
| `KNW-ORPH-001` | Store orphan folder |
| `KNW-WM-001` | Store watermark |
| `KNW-VER-001` | Store schema version |
