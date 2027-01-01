from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path


def build_database(path: str | Path) -> Path:
    """Create the invented parcel fixture used by the independent figure cases."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(target)) as conn, conn:
        conn.executescript("""
            DROP TABLE IF EXISTS deliveries;
            DROP TABLE IF EXISTS daily_plan;
            CREATE TABLE deliveries (
                delivery_id INTEGER PRIMARY KEY,
                delivered_on TEXT NOT NULL,
                depot TEXT NOT NULL,
                vehicle_type TEXT NOT NULL,
                weight_kg REAL NOT NULL,
                late INTEGER NOT NULL CHECK (late IN (0, 1))
            );
            CREATE TABLE daily_plan (
                planned_on TEXT NOT NULL,
                depot TEXT NOT NULL,
                planned_kg REAL NOT NULL
            );
            DROP TABLE IF EXISTS daily_readings;
            CREATE TABLE daily_readings (
                read_on TEXT NOT NULL,
                depot TEXT NOT NULL,
                measured_kg REAL
            );
        """)
        # Uneven months, one absent calendar day, one depot with no late parcels,
        # and tied daily delivery counts are deliberate fixture properties.
        deliveries = [
            (1, "2024-01-30", "Harbor", "van", 10, 1),
            (2, "2024-01-30", "Harbor", "bike", 5, 0),
            (3, "2024-01-30", "Hill", "van", 20, 0),
            (4, "2024-01-31", "Harbor", "van", 12, 1),
            (5, "2024-01-31", "Hill", "bike", 8, 0),
            (6, "2024-03-01", "Harbor", "van", 15, 0),
            (7, "2024-03-01", "Hill", "van", 25, 0),
            (8, "2024-03-01", "Harbor", "bike", 4, 0),
            (9, "2024-03-02", "Harbor", "van", 9, 1),
            (10, "2024-03-02", "Hill", "bike", 11, 0),
            (11, "2024-03-03", "Harbor", "van", 7, 0),
            (12, "2024-03-03", "Hill", "van", 13, 0),
            (13, "2024-03-03", "Harbor", "bike", 6, 0),
            (14, "2024-03-04", "Hill", "van", 17, 0),
            (15, "2024-02-29", "Hill", "bike", 3, 0),
        ]
        conn.executemany("INSERT INTO deliveries VALUES (?, ?, ?, ?, ?, ?)", deliveries)
        plans = [
            ("2024-01-30", "Harbor", 20), ("2024-01-30", "Hill", 30), ("2024-01-30", "TOTAL", 50),
            ("2024-01-31", "Harbor", 22), ("2024-01-31", "Hill", 18), ("2024-01-31", "TOTAL", 40),
            ("2024-03-01", "Harbor", 25), ("2024-03-01", "Hill", 35), ("2024-03-01", "TOTAL", 60),
            ("2024-03-02", "Harbor", 15), ("2024-03-02", "Hill", 20), ("2024-03-02", "TOTAL", 35),
            ("2024-03-03", "Harbor", 18), ("2024-03-03", "Hill", 24), ("2024-03-03", "TOTAL", 42),
            ("2024-03-04", "Harbor", 12), ("2024-03-04", "Hill", 21), ("2024-03-04", "TOTAL", 33),
        ]
        conn.executemany("INSERT INTO daily_plan VALUES (?, ?, ?)", plans)
        readings = [
            ("2024-02-05", "Harbor", None), ("2024-02-10", "Hill", None),
            ("2024-03-01", "Harbor", 0), ("2024-03-03", "Hill", 5), ("2024-03-15", "Harbor", 3),
            ("2024-04-01", "Harbor", 0), ("2024-04-02", "Hill", 0),
        ]
        conn.executemany("INSERT INTO daily_readings VALUES (?, ?, ?)", readings)
    return target
