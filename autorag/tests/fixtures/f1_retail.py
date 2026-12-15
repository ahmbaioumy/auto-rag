"""Synthetic F1 Retail Sales + OI-13 Arabic/transliterated SQLite fixture (FIXTURES.md)."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

F1_ALLOWED_TABLES: tuple[str, ...] = (
    "dim_store",
    "dim_date",
    "fact_sales_daily",
    "مبيعات_يومية",
    "al_mabi_at_yawmiyya",
)


def build_f1_retail_sqlite(db_path: Path) -> Path:
    """Create a synthetic SQLite database with F1 tables and OI-13 Arabic/transliterated tables."""
    target = Path(db_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()

    with closing(sqlite3.connect(target)) as conn:
        conn.execute(
            "CREATE TABLE dim_store ("
            "store_id INTEGER PRIMARY KEY, "
            "store_name TEXT NOT NULL, "
            "region TEXT NOT NULL)"
        )
        conn.executemany(
            "INSERT INTO dim_store (store_id, store_name, region) VALUES (?, ?, ?)",
            [
                (1, "North Flagship", "North"),
                (2, "North Mall", "North"),
                (3, "South Plaza", "South"),
            ],
        )

        conn.execute(
            "CREATE TABLE dim_date ("
            "date_id INTEGER PRIMARY KEY, "
            "cal_date TEXT NOT NULL, "
            "month_id TEXT NOT NULL)"
        )
        conn.executemany(
            "INSERT INTO dim_date (date_id, cal_date, month_id) VALUES (?, ?, ?)",
            [
                (20261201, "2026-12-01", "2026-12"),
                (20261202, "2026-12-02", "2026-12"),
                (20261203, "2026-12-03", "2026-12"),
                (20261204, "2026-12-04", "2026-12"),
                (20261205, "2026-12-05", "2026-12"),
                (20261206, "2026-12-06", "2026-12"),
                (20261207, "2026-12-07", "2026-12"),
            ],
        )

        conn.execute(
            "CREATE TABLE fact_sales_daily ("
            "store_id INTEGER NOT NULL, "
            "date_id INTEGER NOT NULL, "
            "revenue REAL NOT NULL, "
            "gross_margin REAL NOT NULL, "
            "units INTEGER NOT NULL, "
            "avg_price REAL NOT NULL, "
            "opening_inventory INTEGER NOT NULL, "
            "receipts INTEGER NOT NULL, "
            "sales_qty INTEGER NOT NULL, "
            "closing_inventory INTEGER NOT NULL, "
            "PRIMARY KEY (store_id, date_id))"
        )
        conn.executemany(
            "INSERT INTO fact_sales_daily VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (1, 20261201, 5000.00, 1000.00, 500, 10.00, 100, 70, 50, 120),
                (1, 20261202, 4000.00, 800.00, 400, 10.00, 120, 55, 40, 135),
                (1, 20261203, 3400.00, 680.00, 340, 10.00, 135, 9, 34, 110),
                (2, 20261201, 2000.00, 600.00, 200, 10.00, 80, 30, 20, 90),
                (3, 20261201, 10000.00, 6000.00, 500, 20.00, 180, 70, 50, 200),
                (3, 20261202, 10000.00, 6000.00, 500, 20.00, 200, 60, 50, 210),
                (3, 20261203, 10600.00, 6360.00, 530, 20.00, 210, 38, 53, 195),
            ],
        )

        # OI-13: Arabic and transliterated table & column names.
        conn.execute(
            'CREATE TABLE "مبيعات_يومية" ('
            '"معرف_المتجر" INTEGER NOT NULL, '
            '"al_iyradat" REAL NOT NULL, '
            '"al_mintaqa" TEXT NOT NULL)'
        )
        conn.executemany(
            'INSERT INTO "مبيعات_يومية" ("معرف_المتجر", "al_iyradat", "al_mintaqa") VALUES (?, ?, ?)',
            [
                (1, 12400.00, "الشمال"),
                (2, 2000.00, "الشمال"),
                (3, 30600.00, "الجنوب"),
            ],
        )

        conn.execute(
            "CREATE TABLE al_mabi_at_yawmiyya ("
            "muarrif_al_matjar INTEGER NOT NULL, "
            "al_iyradat REAL NOT NULL)"
        )
        conn.executemany(
            "INSERT INTO al_mabi_at_yawmiyya (muarrif_al_matjar, al_iyradat) VALUES (?, ?)",
            [(1, 12400.00), (2, 2000.00), (3, 30600.00)],
        )

        conn.commit()
    return target
