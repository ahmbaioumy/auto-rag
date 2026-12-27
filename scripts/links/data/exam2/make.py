"""Build the deterministic factory maintenance practice database."""

from __future__ import annotations

import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path


ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "exam2.sqlite"
SEED = 24712026
WORK_ORDER_COUNT = 25_000


def build_database(path: Path = DB_PATH) -> None:
    rng = random.Random(SEED)
    if path.exists():
        path.unlink()
    db = sqlite3.connect(path)
    try:
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript(
            """
            CREATE TABLE sites(site_id INTEGER PRIMARY KEY, site_nm TEXT NOT NULL, region TEXT NOT NULL);
            CREATE TABLE machine_types(type_cd TEXT PRIMARY KEY, type_nm TEXT NOT NULL);
            CREATE TABLE machines(machine_id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL, type_cd TEXT NOT NULL, machine_nm TEXT NOT NULL, install_yr INTEGER);
            CREATE TABLE technicians(tech_id INTEGER PRIMARY KEY, tech_nm TEXT NOT NULL, skill_cd TEXT NOT NULL, active INTEGER NOT NULL);
            CREATE TABLE shifts(shift_cd TEXT PRIMARY KEY, shift_nm TEXT NOT NULL, start_hr INTEGER NOT NULL);
            CREATE TABLE suppliers(supp_id INTEGER PRIMARY KEY, supp_nm TEXT NOT NULL, region TEXT NOT NULL);
            CREATE TABLE parts(part_id INTEGER PRIMARY KEY, part_nm TEXT NOT NULL, supp_id INTEGER NOT NULL, unit_cost REAL NOT NULL);
            CREATE TABLE status_codes(code TEXT PRIMARY KEY, meaning TEXT NOT NULL);
            CREATE TABLE work_orders(wo_no INTEGER PRIMARY KEY, machine_id INTEGER NOT NULL, tech_id INTEGER NOT NULL, shift_cd TEXT NOT NULL REFERENCES shifts(shift_cd), status_cd TEXT NOT NULL REFERENCES status_codes(code), opened_on TEXT NOT NULL, closed_on TEXT, labor_min INTEGER NOT NULL, labor_cost REAL NOT NULL, parts_cost REAL NOT NULL);
            CREATE TABLE work_order_parts(wo_no INTEGER NOT NULL, line_no INTEGER NOT NULL, part_id INTEGER NOT NULL, qty_used INTEGER NOT NULL, unit_cost REAL NOT NULL, ext_cost REAL NOT NULL, PRIMARY KEY(wo_no,line_no));
            CREATE TABLE downtimes(dt_id INTEGER PRIMARY KEY, wo_no INTEGER NOT NULL, dt_min INTEGER NOT NULL, cause_cd TEXT NOT NULL);
            CREATE TABLE inspections(insp_id INTEGER PRIMARY KEY, machine_id INTEGER NOT NULL, tech_id INTEGER NOT NULL, insp_dt TEXT NOT NULL, result_cd TEXT NOT NULL, note TEXT);
            """
        )
        db.executemany("INSERT INTO sites VALUES(?,?,?)", [(i, f"Plant {i:02d}", ("North", "Central", "South")[i % 3]) for i in range(1, 13)])
        type_rows = [("PMP", "Pump"), ("CNV", "Conveyor"), ("PRS", "Press"), ("CMP", "Compressor"), ("ROB", "Robot")]
        db.executemany("INSERT INTO machine_types VALUES(?,?)", type_rows)
        db.executemany("INSERT INTO shifts VALUES(?,?,?)", [("A", "Day", 6), ("B", "Evening", 14), ("C", "Night", 22)])
        db.executemany("INSERT INTO status_codes VALUES(?,?)", [("CL", "Closed"), ("OP", "Open"), ("IP", "In progress")])
        db.executemany("INSERT INTO technicians VALUES(?,?,?,?)", [(i, f"Tech {i:03d}", type_rows[i % len(type_rows)][0], 0 if i % 23 == 0 else 1) for i in range(1, 121)])
        db.executemany("INSERT INTO suppliers VALUES(?,?,?)", [(i, f"Supplier {i:03d}", ("Local", "Regional", "Global")[i % 3]) for i in range(1, 41)])
        db.executemany("INSERT INTO machines VALUES(?,?,?,?,?)", [(i, ((i - 1) % 12) + 1, type_rows[(i - 1) % len(type_rows)][0], f"Asset {i:04d}", None if i % 19 == 0 else 1998 + i % 27) for i in range(1, 601)])
        part_rows = [(i, f"Part {i:04d}", ((i - 1) % 40) + 1, round(3.5 + (i % 37) * 2.15, 2)) for i in range(1, 501)]
        db.executemany("INSERT INTO parts VALUES(?,?,?,?)", part_rows)

        wo_rows = []
        part_lines = []
        downtime_rows = []
        for wo_no in range(1, WORK_ORDER_COUNT + 1):
            opened = (date(2024, 1, 1) + timedelta(days=rng.randrange(1092))).strftime("%Y%m%d")
            status = "CL" if wo_no % 20 else ("OP" if wo_no % 2 else "IP")
            machine_id = rng.randrange(1, 601)
            tech_id = rng.randrange(1, 121)
            labor_min = rng.randrange(15, 481)
            labor_cost = round(labor_min * (0.62 + (tech_id % 9) * 0.025), 2)
            line_count = rng.randrange(0, 4)
            wo_part_cost = 0.0
            for line_no in range(1, line_count + 1):
                part_id = rng.randrange(1, 501)
                qty = rng.randrange(1, 6)
                unit_cost = part_rows[part_id - 1][3]
                ext_cost = round(qty * unit_cost, 2)
                wo_part_cost = round(wo_part_cost + ext_cost, 2)
                part_lines.append((wo_no, line_no, part_id, qty, unit_cost, ext_cost))
            closed = None if status != "CL" else opened
            wo_rows.append((wo_no, machine_id, tech_id, ("A", "B", "C")[wo_no % 3], status, opened, closed, labor_min, labor_cost, wo_part_cost))
            if wo_no % 7 != 0:
                downtime_rows.append((len(downtime_rows) + 1, wo_no, rng.randrange(0, 361), ("BRK", "SET", "MAT", "ELEC")[wo_no % 4]))
        db.executemany("INSERT INTO work_orders VALUES(?,?,?,?,?,?,?,?,?,?)", wo_rows)
        db.executemany("INSERT INTO work_order_parts VALUES(?,?,?,?,?,?)", part_lines)
        db.executemany("INSERT INTO downtimes VALUES(?,?,?,?)", downtime_rows)

        inspection_rows = []
        for insp_id in range(1, 12_001):
            insp_dt = (date(2024, 1, 1) + timedelta(days=rng.randrange(1092))).strftime("%Y%m%d")
            inspection_rows.append((insp_id, rng.randrange(1, 601), rng.randrange(1, 121), insp_dt, ("OK", "FIX", "MON")[insp_id % 3], None if insp_id % 8 == 0 else ("Routine check", "Guard wear", "Oil level low")[insp_id % 3]))
        db.executemany("INSERT INTO inspections VALUES(?,?,?,?,?,?)", inspection_rows)
        db.execute("CREATE INDEX ix_work_orders_machine ON work_orders(machine_id)")
        db.execute("CREATE INDEX ix_work_orders_opened ON work_orders(opened_on)")
        db.execute("CREATE INDEX ix_downtimes_wo ON downtimes(wo_no)")
        db.commit()
    finally:
        db.close()


if __name__ == "__main__":
    build_database()
    print(DB_PATH)
