from __future__ import annotations

import sqlite3
import unittest

from autorag.engine.live_scan import scan_relation
from autorag.engine.live_sql import LivePlan, MemberProjection
from autorag.testsupport.live_topics import generate_topic


class LiveScanTests(unittest.TestCase):
    def test_small_group_uses_fresh_sqlite_relation_and_filters_before_aggregate(self) -> None:
        table, records, columns = generate_topic("warehouse_stock", 628, 100)
        selected = [row for row in records if row[columns["dimension"]] == "'; DROP TABLE x;--"]
        with sqlite3.connect(":memory:") as db:
            db.execute(f'CREATE TABLE "{table}" ("{columns["identity"]}" TEXT, "{columns["amount"]}" INTEGER, "{columns["dimension"]}" TEXT, "{columns["date"]}" TEXT)')
            db.executemany(f'INSERT INTO "{table}" VALUES (?, ?, ?, ?)',
                           [(row[columns["identity"]], row[columns["amount"]], row[columns["dimension"]], row[columns["date"]])
                            for row in records])
            member = MemberProjection("events-member", table, columns["identity"], {
                "weight": columns["amount"], "region": columns["dimension"],
            })
            result = scan_relation(db, LivePlan("sum", "weight", filters=(("region", "=", "'; DROP TABLE x;--"),)),
                                   (member,), max_result_rows=10)
        self.assertEqual(result[0][0], sum(row[columns["amount"]] for row in selected))


if __name__ == "__main__":
    unittest.main()
