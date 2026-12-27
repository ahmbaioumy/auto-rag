# IVR practice database

`make.py` uses Python's standard library and SQLite to recreate `ivr.sqlite`. The fixed seed makes generated data reproducible. All caller phones use the invented `+00` prefix and customer numbers use the `SYN-` prefix. No company or customer records are used.

## Tables

| Table | Primary key | Main columns and meaning |
|---|---|---|
| `applications` | `application_id` | `application_name`, operating `region_id`, and `default_language_code` identify an IVR application. |
| `menus` | `menu_id` | `application_id`, `language_code`, and `menu_name` identify a spoken menu. |
| `menu_options` | `option_id` | `menu_id`, `option_number`, `option_label`, and optional `target_menu_id` describe a caller choice and its next menu. |
| `calls` | `call_id` | Application, opening menu, language, region, start/end timestamps, seconds of duration, outcome, synthetic caller phone, and synthetic customer number. |
| `call_steps` | `call_step_id` | A call's ordered menu/option path, timestamp, and optional `error_id`. Each call has three or four rows. |
| `transfers` | `transfer_id` | One row per transferred call, with destination `queue_id`, `transfer_reason`, and queue `wait_seconds`. |
| `queues` | `queue_id` | Named service queue for an application and region. |
| `errors` | `error_id` | Call and menu where an `error_type` occurred, its timestamp, and `occurrence_location`. |
| `self_service_transactions` | `transaction_id` | One row for each self-served call, with `transaction_type` and `succeeded` (1 or 0). |
| `languages` | `language_code` | Language code and display name. |
| `regions` | `region_id` | Synthetic operating-region name. |

## Relationships

- `applications.region_id` → `regions.region_id`; `applications.default_language_code` → `languages.language_code`.
- `menus.application_id` → `applications.application_id`; `menus.language_code` → `languages.language_code`.
- `menu_options.menu_id` and `menu_options.target_menu_id` → `menus.menu_id`.
- `queues.application_id` → `applications.application_id`; `queues.region_id` → `regions.region_id`.
- `calls.application_id`, `calls.menu_id`, `calls.language_code`, and `calls.region_id` link each call to its application, opening menu, language, and region.
- `call_steps.call_id`, `call_steps.menu_id`, `call_steps.option_id`, and optional `call_steps.error_id` link path events to calls, menus, choices, and errors.
- `errors.call_id` and `errors.menu_id` link an error to its call and menu.
- `transfers.call_id` → `calls.call_id`; `transfers.queue_id` → `queues.queue_id`.
- `self_service_transactions.call_id` → `calls.call_id`; `self_service_transactions.menu_id` → `menus.menu_id`.

## What the figures represent

The generator creates 40,000 calls dated from 2025-01-01 through 2026-12-27 and exactly 150,000 menu-path steps. Monday traffic and noon starts are more common. 2026 has a higher call rate than 2025. Account Services, Payments and Billing, Order Support, and Card Services are synthetic IVR applications; Card Services has a clearly higher drop and error rate. The week beginning 2026-10-05 has a deliberate error spike. The menu with the most drops is the opening menu of Card Services, reflecting its higher application drop rate.

Every call has at least three steps. Calls end as `self-served`, `transferred`, or `dropped`; these mutually exclusive outcomes cover all calls. A transferred call has exactly one `transfers` row; self-served calls have one `self_service_transactions` row. `wait_seconds` applies to the transfer queue only. Error rows describe events during a call and can be attached to the first step through `call_steps.error_id`.

## Rebuild and checks

Run `python make.py` from this folder to recreate the database. `test_make.py` checks the schema, foreign-key integrity, date range, step coverage and total, outcome/transfer reconciliation, synthetic contact markers, and the generated profile. Run the test file in the repository's GitHub CI workflow.
