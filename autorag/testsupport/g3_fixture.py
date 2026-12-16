"""WO-G3-KNOW S1a: neutral synthetic SQLite fixture for the G3 knowledge layer (test support only).

Every row is a literal below (or a plain arithmetic rule written next to it); there is no randomness, no clock and no
environment input, so two builds give the same file bytes. The designed cases are listed in
autorag/tests/fixtures/g3/FIXTURE_SPEC.md. This module states NO expected answer (the answer key and the reference oracle are
a later step by a different author).
"""

from __future__ import annotations

import datetime as _dt
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, event
from sqlalchemy.pool import NullPool

from autorag.engine import discovery
from autorag.engine.config import ConfigService, EngineConfig
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.sql_connector import ReadOnlySqlConnector

G3_USERS_TABLE = "account_users"
G3_EXCLUDED_TABLES = ["store_costs"]
G3_HIDDEN_TABLES = (G3_USERS_TABLE, *G3_EXCLUDED_TABLES)
G3_CALENDAR_FIRST = _dt.date(2026, 1, 1)
G3_CALENDAR_LAST = _dt.date(2026, 4, 30)

_SCHEMA = [
    "CREATE TABLE store_costs (cost_id INTEGER PRIMARY KEY, store_id INTEGER NOT NULL, cost_amount INTEGER NOT NULL)",
    "CREATE TABLE account_users (user_id INTEGER PRIMARY KEY, login_name TEXT NOT NULL, role_name TEXT NOT NULL)",
    "CREATE TABLE stores (store_id INTEGER PRIMARY KEY, store_code TEXT NOT NULL, region TEXT NOT NULL, channel TEXT NOT NULL)",
    "CREATE UNIQUE INDEX ux_stores_store_code ON stores (store_code)",
    "CREATE TABLE store_segments (seg_id INTEGER PRIMARY KEY, store_id INTEGER NOT NULL REFERENCES stores (store_id),"
    " segment TEXT NOT NULL, valid_from TEXT NOT NULL, valid_to TEXT)",
    "CREATE TABLE products (product_id INTEGER PRIMARY KEY, sku TEXT NOT NULL, category TEXT NOT NULL, unit_price INTEGER NOT NULL)",
    "CREATE UNIQUE INDEX ux_products_sku ON products (sku)",
    "CREATE TABLE calendar (cal_date TEXT PRIMARY KEY, month_key TEXT NOT NULL, is_month_start INTEGER NOT NULL)",
    "CREATE TABLE orders (order_id INTEGER PRIMARY KEY, store_id INTEGER NOT NULL REFERENCES stores (store_id),"
    " order_date TEXT NOT NULL, placed_at TEXT NOT NULL, buyer_code TEXT NOT NULL, shipping_fee INTEGER NOT NULL,"
    " cost_ref INTEGER NOT NULL REFERENCES store_costs (cost_id))",
    "CREATE TABLE order_lines (line_id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders (order_id),"
    " product_id INTEGER NOT NULL REFERENCES products (product_id), qty INTEGER NOT NULL, line_amount INTEGER NOT NULL)",
    "CREATE TABLE accounts (account_id INTEGER PRIMARY KEY, store_id INTEGER NOT NULL REFERENCES stores (store_id),"
    " owner_ref INTEGER NOT NULL REFERENCES account_users (user_id), opened_on TEXT NOT NULL)",
    "CREATE TABLE account_balances (balance_id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts (account_id),"
    " snapshot_date TEXT NOT NULL, period_key TEXT NOT NULL, balance INTEGER NOT NULL)",
    "CREATE TABLE store_month_targets (target_id INTEGER PRIMARY KEY, store_id INTEGER NOT NULL REFERENCES stores (store_id),"
    " month_key TEXT NOT NULL, target_amount INTEGER NOT NULL)",
    "CREATE TABLE daily_sales (sale_id INTEGER PRIMARY KEY, store_id INTEGER NOT NULL REFERENCES stores (store_id),"
    " sale_date TEXT NOT NULL, status TEXT NOT NULL, sales_amount INTEGER NOT NULL, returns_amount INTEGER NOT NULL,"
    " transactions INTEGER NOT NULL)",
    "CREATE TABLE daily_fulfilment (fulfil_id INTEGER PRIMARY KEY, store_id INTEGER NOT NULL REFERENCES stores (store_id),"
    " fulfil_date TEXT NOT NULL, requested INTEGER NOT NULL, fulfilled INTEGER NOT NULL)",
    "CREATE TABLE core_metric_sales (core_id INTEGER PRIMARY KEY, core_day INTEGER NOT NULL, core_region TEXT NOT NULL,"
    " core_amount INTEGER NOT NULL, core_status TEXT NOT NULL)",
    "CREATE VIEW v_order_summary AS SELECT o.order_id AS order_id, o.store_id AS store_id, COUNT(l.line_id) AS line_count,"
    " SUM(l.line_amount) AS lines_total FROM orders o JOIN order_lines l ON l.order_id = o.order_id GROUP BY o.order_id, o.store_id",
    "CREATE VIEW v_cost_rollup AS SELECT store_id AS store_id, SUM(cost_amount) AS total_cost FROM store_costs GROUP BY store_id",
    "CREATE VIEW v_cost_rollup_top AS SELECT store_id AS store_id, total_cost AS total_cost FROM v_cost_rollup WHERE total_cost > 60",
]

STORES = [
    (1, "ST01", "north", "web"),
    (2, "ST02", "north", "shop"),
    (3, "ST03", "south", "web"),
    (4, "ST04", "south", "shop"),
    (5, "ST05", "east", "web"),
    (6, "ST06", "east", "shop"),
]
STORE_SEGMENTS = [
    (1, 1, "standard", "2026-01-01", None),
    (2, 2, "standard", "2026-01-01", "2026-03-01"),
    (3, 2, "premium", "2026-03-01", None),
    (4, 3, "standard", "2026-01-01", None),
    (5, 4, "standard", "2026-01-01", "2026-02-15"),
    (6, 4, "premium", "2026-02-15", None),
    (7, 5, "standard", "2026-01-01", None),
    (8, 6, "standard", "2026-01-01", None),
]
PRODUCTS = [
    (1, "P01", "tools", 10),
    (2, "P02", "tools", 25),
    (3, "P03", "garden", 40),
    (4, "P04", "garden", 5),
    (5, "P05", "garden", 15),
    (6, "P06", "tools", 20),
]
ORDERS = [
    # (order_id, store_id, order_date, placed_at, buyer_code, shipping_fee, cost_ref)
    (1, 1, "2026-01-05", "2026-01-05 10:00:00", "B01", 5, 1),
    (2, 1, "2026-01-20", "2026-01-20 12:30:00", "B02", 5, 1),
    (3, 2, "2026-01-31", "2026-01-31 23:59:59", "B01", 7, 2),
    (4, 2, "2026-02-01", "2026-02-01 00:00:00", "B03", 7, 2),
    (5, 3, "2026-02-10", "2026-02-10 09:15:00", "B02", 6, 3),
    (6, 3, "2026-02-28", "2026-02-28 23:59:59", "B04", 6, 3),
    (7, 3, "2026-03-01", "2026-03-01 00:00:00", "B01", 6, 3),
    (8, 4, "2026-03-01", "2026-03-01 08:00:00", "B05", 4, 4),
    (9, 4, "2026-03-15", "2026-03-15 14:00:00", "B03", 4, 4),
    (10, 1, "2026-03-31", "2026-03-31 23:59:59", "B02", 5, 1),
    (11, 2, "2026-04-01", "2026-04-01 00:00:00", "B06", 7, 2),
    (12, 4, "2026-04-20", "2026-04-20 16:45:00", "B01", 4, 4),
]
ORDER_LINES = [
    # (line_id, order_id, product_id, qty, line_amount) ; line_amount = qty * products.unit_price
    (1, 1, 1, 2, 20),
    (2, 1, 3, 1, 40),
    (3, 2, 2, 1, 25),
    (4, 3, 1, 3, 30),
    (5, 3, 4, 4, 20),
    (6, 4, 2, 2, 50),
    (7, 4, 3, 1, 40),
    (8, 4, 4, 1, 5),
    (9, 5, 3, 2, 80),
    (10, 6, 1, 1, 10),
    (11, 6, 2, 1, 25),
    (12, 7, 4, 5, 25),
    (13, 7, 1, 2, 20),
    (14, 8, 2, 2, 50),
    (15, 9, 1, 1, 10),
    (16, 9, 3, 1, 40),
    (17, 9, 4, 2, 10),
    (18, 10, 3, 3, 120),
    (19, 11, 1, 4, 40),
    (20, 11, 2, 1, 25),
    (21, 12, 4, 6, 30),
]
ACCOUNTS = [
    (1, 1, 1, "2025-11-01"),
    (2, 1, 2, "2025-12-01"),
    (3, 2, 3, "2026-01-10"),
    (4, 3, 1, "2026-01-15"),
    (5, 4, 2, "2026-02-01"),
    (6, 4, 3, "2026-02-10"),
]
# (account_id, snapshot_date, balance); balance_id is the position in ACCOUNT_BALANCE_ROWS, 1-based.
# Account 2, February: the later date (02-28) is stored BEFORE the earlier one (02-14), so "last by row id" is not "last by date".
ACCOUNT_BALANCE_ROWS = [
    (1, "2026-01-10", 100),
    (1, "2026-01-31", 120),
    (1, "2026-02-14", 90),
    (1, "2026-02-28", 110),
    (1, "2026-03-15", 130),
    (1, "2026-03-31", 140),
    (2, "2026-01-10", 200),
    (2, "2026-01-31", 180),
    (2, "2026-02-28", 190),
    (2, "2026-02-14", 210),
    (2, "2026-03-15", 170),
    (2, "2026-03-31", 160),
    (3, "2026-01-10", 50),
    (3, "2026-01-31", 60),
    (3, "2026-02-14", 70),
    (3, "2026-02-28", 80),
    (3, "2026-03-15", 85),
    (3, "2026-03-31", 95),
    (4, "2026-02-14", 30),
    (4, "2026-02-28", 40),
    (4, "2026-03-15", 45),
    (4, "2026-03-31", 55),
]
STORE_COSTS = [(1, 1, 50), (2, 2, 60), (3, 3, 70), (4, 4, 80), (5, 5, 90), (6, 6, 100)]
ACCOUNT_USERS = [(1, "user_a", "role_x"), (2, "user_b", "role_y"), (3, "user_c", "role_x")]
SALES_DATES = ["2026-01-31", "2026-02-01", "2026-02-28", "2026-03-01", "2026-03-31", "2026-04-01"]
# daily_fulfilment rows: (store_id, fulfil_date, requested, fulfilled); fulfil_id is the 1-based position.
FULFILMENT_ROWS = [
    (1, "2026-01-05", 10, 8),
    (1, "2026-01-06", 5, 5),
    (1, "2026-02-02", 3, 1),
    (2, "2026-01-05", 10, 9),
    (2, "2026-01-06", 2, 0),
    (2, "2026-02-03", 4, 3),
    (2, "2026-02-04", 20, 10),
    (3, "2026-01-05", 6, 3),
    (3, "2026-03-02", 8, 8),
    (3, "2026-03-03", 0, 0),
    (4, "2026-03-02", 0, 0),
    (4, "2026-03-03", 0, 0),
]
CORE_METRIC_ROWS = 50_000
TARGET_MONTHS = ["2026-01", "2026-02", "2026-03", "2026-04"]


def daily_sales_rows() -> list[tuple[int, int, str, str, int, int, int]]:
    """24 rows: store 1..4 x the 6 boundary dates, in store-major order; sale_id = 1-based position.

    With i = date index 0..5 and s = store_id:
      status = 'cancelled' when sale_id % 5 == 0 else 'booked'
      sales_amount = 100 + 10*s + 7*i ; returns_amount = ((s*i) % 4) * 3 ; transactions = 3 + ((s + i) % 4)
    """
    rows = []
    sale_id = 0
    for s in (1, 2, 3, 4):
        for i, d in enumerate(SALES_DATES):
            sale_id += 1
            status = "cancelled" if sale_id % 5 == 0 else "booked"
            rows.append((sale_id, s, d, status, 100 + 10 * s + 7 * i, ((s * i) % 4) * 3, 3 + ((s + i) % 4)))
    return rows


def core_metric_sales_rows() -> list[tuple[int, int, str, int, str]]:
    """Copy of the CORE-METRIC-01 harness generator rule (run_core_harness.py:54-61), CORE_METRIC_ROWS rows, i = 1-based id:
      core_day = i % 30 + 1 ; core_region = 'east' if i % 2 == 0 else 'west' ; core_amount = 100 + i % 23 ;
      core_status = 'cancelled' if i % 13 == 0 else 'booked'
    """
    rows = []
    for i in range(1, CORE_METRIC_ROWS + 1):
        rows.append((i, i % 30 + 1, "east" if i % 2 == 0 else "west", 100 + i % 23, "cancelled" if i % 13 == 0 else "booked"))
    return rows


def target_rows() -> list[tuple[int, int, str, int]]:
    """16 rows: store 1..4 x 4 months; target_id = 1-based position; target_amount = 1000*store_id + 100*(month index + 1)."""
    rows = []
    tid = 0
    for s in (1, 2, 3, 4):
        for m, key in enumerate(TARGET_MONTHS):
            tid += 1
            rows.append((tid, s, key, 1000 * s + 100 * (m + 1)))
    return rows


def calendar_rows() -> list[tuple[str, str, int]]:
    rows = []
    day = G3_CALENDAR_FIRST
    while day <= G3_CALENDAR_LAST:
        rows.append((day.isoformat(), day.strftime("%Y-%m"), 1 if day.day == 1 else 0))
        day += _dt.timedelta(days=1)
    return rows


def expected_row_counts() -> dict[str, int]:
    return {
        "store_costs": len(STORE_COSTS),
        "account_users": len(ACCOUNT_USERS),
        "stores": len(STORES),
        "store_segments": len(STORE_SEGMENTS),
        "products": len(PRODUCTS),
        "calendar": len(calendar_rows()),
        "orders": len(ORDERS),
        "order_lines": len(ORDER_LINES),
        "accounts": len(ACCOUNTS),
        "account_balances": len(ACCOUNT_BALANCE_ROWS),
        "store_month_targets": len(target_rows()),
        "daily_sales": len(daily_sales_rows()),
        "daily_fulfilment": len(FULFILMENT_ROWS),
        "core_metric_sales": CORE_METRIC_ROWS,
    }


def build_g3_sqlite(db_path: Path | str) -> Path:
    """Create the fixture database at db_path (any existing file there is replaced) and return the path."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    with closing(sqlite3.connect(path)) as conn:
        for stmt in _SCHEMA:
            conn.execute(stmt)
        conn.executemany("INSERT INTO store_costs VALUES (?,?,?)", STORE_COSTS)
        conn.executemany("INSERT INTO account_users VALUES (?,?,?)", ACCOUNT_USERS)
        conn.executemany("INSERT INTO stores VALUES (?,?,?,?)", STORES)
        conn.executemany("INSERT INTO store_segments VALUES (?,?,?,?,?)", STORE_SEGMENTS)
        conn.executemany("INSERT INTO products VALUES (?,?,?,?)", PRODUCTS)
        conn.executemany("INSERT INTO calendar VALUES (?,?,?)", calendar_rows())
        conn.executemany("INSERT INTO orders VALUES (?,?,?,?,?,?,?)", ORDERS)
        conn.executemany("INSERT INTO order_lines VALUES (?,?,?,?,?)", ORDER_LINES)
        conn.executemany("INSERT INTO accounts VALUES (?,?,?,?)", ACCOUNTS)
        conn.executemany(
            "INSERT INTO account_balances VALUES (?,?,?,?,?)",
            [(n, a, d, d[:7], b) for n, (a, d, b) in enumerate(ACCOUNT_BALANCE_ROWS, start=1)],
        )
        conn.executemany("INSERT INTO store_month_targets VALUES (?,?,?,?)", target_rows())
        conn.executemany("INSERT INTO daily_sales VALUES (?,?,?,?,?,?,?)", daily_sales_rows())
        conn.executemany(
            "INSERT INTO daily_fulfilment VALUES (?,?,?,?,?)",
            [(n, s, d, r, f) for n, (s, d, r, f) in enumerate(FULFILMENT_ROWS, start=1)],
        )
        conn.executemany("INSERT INTO core_metric_sales VALUES (?,?,?,?,?)", core_metric_sales_rows())
        conn.commit()
    return path


def g3_scan_config(svc: ConfigService | None = None) -> EngineConfig:
    """Default config (masking on) with the two hidden fixture tables declared the way an admin would."""
    svc = svc or ConfigService()
    cfg = svc.load()
    return cfg.model_copy(
        update={
            "auto_build": cfg.auto_build.model_copy(update={"excluded_tables": list(G3_EXCLUDED_TABLES)}),
            "auth": cfg.auth.model_copy(update={"users_table": G3_USERS_TABLE}),
        }
    )


def _read_only_connector(db_path: Path, allowed: list[str], cfg: EngineConfig, svc: ConfigService) -> ReadOnlySqlConnector:
    uri = f"{db_path.resolve().as_uri()}?mode=ro"

    def _connect() -> sqlite3.Connection:
        return sqlite3.connect(uri, uri=True)

    engine = create_engine("sqlite://", creator=_connect, poolclass=NullPool)

    @event.listens_for(engine, "connect")
    def _ro(dbapi_conn: Any, record: Any) -> None:
        record.info["sqlite_uri_mode_ro"] = True
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA query_only = ON")
        cur.close()

    return ReadOnlySqlConnector(
        engine=engine,
        dialect="sqlite",
        allowed_tables=allowed,
        config=cfg,
        egress_guard=EgressGuard.from_config(cfg, config_service=svc),
        config_service=svc,
    )


def scan_g3_fixture(db_path: Path | str) -> discovery.Snapshot:
    """Run the existing G2 `discovery.scan()` on the fixture database under the G3 test config (masking on)."""
    svc = ConfigService()
    cfg = g3_scan_config(svc)
    path = Path(db_path)
    return discovery.scan(
        _read_only_connector(path, [], cfg, svc),
        data_connector_factory=lambda allowed: _read_only_connector(path, list(allowed), cfg, svc),
        config_service=svc,
        config=cfg,
    )


def snapshot_json_text(snap: discovery.Snapshot) -> str:
    """The exact text written to fixture_snapshot.json (same serialisation the scan writer uses)."""
    return snap.model_dump_json(indent=2)


def main(argv: list[str]) -> int:
    """`python -m autorag.testsupport.g3_fixture <work_dir> <snapshot_out>`: build the DB in work_dir and write the snapshot."""
    if len(argv) != 2:
        print("usage: python -m autorag.testsupport.g3_fixture <work_dir> <snapshot_out>")
        return 2
    db = build_g3_sqlite(Path(argv[0]) / "g3_fixture.db")
    snap = scan_g3_fixture(db)
    with open(argv[1], "w", encoding="utf-8", newline="\n") as fh:
        fh.write(snapshot_json_text(snap))
    print(json.dumps({"content_sha256": snap.content_sha256, "tables": len(snap.tables), "views": len(snap.views)}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
