# Factory maintenance practice database

Run `python make.py` with Python's standard library to recreate `exam2.sqlite` using a fixed seed. Run `python check.py` to validate referential links, SQLite integrity, the requested work-order count, and part-cost reconciliation. The generated database is intentionally local to this folder.

## Tables and columns

| Table | Columns | Meaning |
|---|---|---|
| `sites` | `site_id`, `site_nm`, `region` | Factory locations. |
| `machine_types` | `type_cd`, `type_nm` | Machine type code lookup. |
| `machines` | `machine_id`, `site_id`, `type_cd`, `machine_nm`, `install_yr` | Factory assets; `install_yr` can be empty. `site_id` and `type_cd` links are deliberately not declared as foreign keys. |
| `technicians` | `tech_id`, `tech_nm`, `skill_cd`, `active` | Maintenance staff and skill code. Some technicians are inactive. |
| `shifts` | `shift_cd`, `shift_nm`, `start_hr` | Work shift code lookup. |
| `suppliers` | `supp_id`, `supp_nm`, `region` | Parts vendors. |
| `parts` | `part_id`, `part_nm`, `supp_id`, `unit_cost` | Spare parts and current unit cost. `supp_id` is not declared as a foreign key. |
| `status_codes` | `code`, `meaning` | Work-order status lookup: closed, open, or in progress. |
| `work_orders` | `wo_no`, `machine_id`, `tech_id`, `shift_cd`, `status_cd`, `opened_on`, `closed_on`, `labor_min`, `labor_cost`, `parts_cost` | Maintenance jobs. Dates use `YYYYMMDD` text; `closed_on` is empty while a job is open or in progress. `shift_cd` and `status_cd` have declared foreign keys; `machine_id` and `tech_id` are logical links without declared foreign keys. |
| `work_order_parts` | `wo_no`, `line_no`, `part_id`, `qty_used`, `unit_cost`, `ext_cost` | Parts used on each work order. The primary key is the pair (`wo_no`, `line_no`); links are not declared as foreign keys. Extended cost is quantity times unit cost, rounded to cents. The sum of line costs equals `work_orders.parts_cost`. |
| `downtimes` | `dt_id`, `wo_no`, `dt_min`, `cause_cd` | Downtime minutes associated with a work order. `wo_no` is a logical link without a declared foreign key. Cause codes are `BRK` (breakdown), `SET` (setup), `MAT` (materials), and `ELEC` (electrical). |
| `inspections` | `insp_id`, `machine_id`, `tech_id`, `insp_dt`, `result_cd`, `note` | Periodic inspection records. `insp_dt` uses `YYYYMMDD` text; `note` can be empty. Result codes are `OK` (pass), `FIX` (repair), and `MON` (monitor). Machine and technician links are not declared as foreign keys. |

## Relationships

Each machine belongs to one site and machine type. Parts are sourced from suppliers. Each work order concerns one machine, is assigned to one technician and shift, and has one status code. A work order can have zero or more part lines and downtime records. Machines can have many inspections, each performed by a technician. Shift and status links on work orders use SQLite foreign keys; several other relationships are intentionally represented by matching identifiers rather than foreign-key declarations, as in older operational databases.

## Figures and date coverage

The generator creates 25,000 work orders dated within 2024-01-01 through 2026-12-27, 600 machines, 120 technicians, 500 parts, 40 suppliers, and 12,000 inspections. Work-order dates are compact text strings. Work-order labour cost is derived from labor minutes and a technician-specific hourly rate; the database stores the resulting amount rounded to cents. Part-line totals reconcile exactly to each work order's parts cost. `dt_min` stores downtime duration in minutes; a work order may have no downtime record.
