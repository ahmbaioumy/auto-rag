from __future__ import annotations

import sqlite3
import unittest
import random

from autorag.engine.live_sql import (LivePlan, LiveSourceMember, MemberProjection, compile_approved_sql,
                                     compile_sql, register_sqlite_functions)
from autorag.testsupport.live_topics import generate_topic


class LiveSqlTests(unittest.TestCase):
    def test_sqlite_union_converts_before_union_and_binds_hostile_value(self) -> None:
        plan = LivePlan("sum", "amount", filters=( ("label", "=", "'; DROP TABLE x;--"), ))
        members = (
            MemberProjection("member-a", "jan", "row_id", {"amount": "qty", "label": "label"},
                             {"amount": ("multiply", "60", "0")}, {"amount": ("decimal", 20, 0)}),
            MemberProjection("member-b", "feb", "row_id", {"amount": "minutes", "label": "label"},
                             {"amount": ("multiply", "1", "0")}, {"amount": ("decimal", 20, 0)}),
        )
        query = compile_sql(plan, members, dialect="sqlite")
        self.assertIn("UNION ALL", query.sql)
        self.assertIn("_bad_amount", query.sql)
        self.assertNotIn("DROP TABLE", query.sql)
        self.assertIn("'; DROP TABLE x;--", query.parameters.values())
        with sqlite3.connect(":memory:") as db:
            register_sqlite_functions(db)
            db.execute('CREATE TABLE "jan" ("row_id" INTEGER, "qty" TEXT, "label" TEXT)')
            db.execute('CREATE TABLE "feb" ("row_id" INTEGER, "minutes" TEXT, "label" TEXT)')
            db.execute('CREATE TABLE x (id INTEGER)')
            db.execute('INSERT INTO "jan" VALUES (1, "2", ?)', ("'; DROP TABLE x;--",))
            db.execute('INSERT INTO "jan" VALUES (2, "not numeric", ?)', ("'; DROP TABLE x;--",))
            db.execute('INSERT INTO "feb" VALUES (1, "3", ?)', ("'; DROP TABLE x;--",))
            rows = db.execute(query.sql, query.parameters).fetchall()
            self.assertEqual(rows[0][0], 123)
            self.assertEqual(rows[0][-1], 1)
            self.assertIsNotNone(db.execute("SELECT * FROM x").fetchall())

    def test_unknown_shape_refuses(self) -> None:
        with self.assertRaises(ValueError):
            compile_sql(LivePlan("median", "amount"), (), dialect="sqlite")

    def test_missing_required_column_refuses_before_sql_runs(self) -> None:
        member = MemberProjection("member", "events", "row_id", {"region": "region"})
        with self.assertRaisesRegex(ValueError, "required_member_column_missing"):
            compile_sql(LivePlan("sum", "amount"), (member,), dialect="sqlite")

    def test_average_excludes_null_from_sum_and_count(self) -> None:
        member = MemberProjection("member", "events", "row_id", {"amount": "amount"})
        with sqlite3.connect(":memory:") as db:
            db.execute('CREATE TABLE events (row_id INTEGER, amount INTEGER)')
            db.executemany('INSERT INTO events VALUES (?, ?)', ((1, 10), (2, None), (3, 20)))
            query = compile_sql(LivePlan("average", "amount", result_scale=2), (member,), dialect="sqlite")
            result = db.execute(query.sql, query.parameters).fetchone()
        self.assertEqual(result[0], "15.00")

    def test_two_generated_non_call_topics_match_independent_answers(self) -> None:
        for topic, seed in (("shipments", 811), ("warehouse_stock", 1291)):
            with self.subTest(topic=topic):
                table, records, columns = generate_topic(topic, seed, 80)
                with sqlite3.connect(":memory:") as db:
                    names = [columns[key] for key in ("identity", "amount", "dimension", "date")]
                    qtable = '"' + table.replace('"', '""') + '"'
                    qcols = [ '"' + name.replace('"', '""') + '"' for name in names ]
                    db.execute(f"CREATE TABLE {qtable} ({qcols[0]} TEXT, {qcols[1]} INTEGER, {qcols[2]} TEXT, {qcols[3]} TEXT)")
                    db.executemany(f"INSERT INTO {qtable} VALUES (?, ?, ?, ?)",
                                   [tuple(record[name] for name in names) for record in records])
                    member = MemberProjection(topic, table, names[0], {
                        "identity": names[0], "amount": names[1], "region": names[2], "when": names[3],
                    })
                    plan = LivePlan("sum", "amount", dimensions=("region",), filters=(("region", "=", "'; DROP TABLE x;--"),))
                    query = compile_sql(plan, (member,), dialect="sqlite")
                    actual = db.execute(query.sql, query.parameters).fetchall()
                    expected = sum(row[names[1]] for row in records if row[names[2]] == "'; DROP TABLE x;--")
                    actual_by_group = {row[0]: row[1] for row in actual if row[2] is not None}
                    self.assertEqual(actual_by_group, {"'; DROP TABLE x;--": expected})
                    self.assertEqual(actual[0][-1], 0)

    def test_generated_plans_match_independent_answers(self) -> None:
        _table, records, columns = generate_topic("shipments", 877, 120)
        with sqlite3.connect(":memory:") as db:
            db.execute('CREATE TABLE "shipment data" ("shipment ref" TEXT, "weight kg" INTEGER, "destination" TEXT, "shipped on" TEXT)')
            db.executemany('INSERT INTO "shipment data" VALUES (?, ?, ?, ?)',
                           [(row[columns["identity"]], row[columns["amount"]], row[columns["dimension"]], row[columns["date"]]) for row in records])
            member = MemberProjection("shipment", "shipment data", columns["identity"], {
                "identity": columns["identity"], "amount": columns["amount"], "region": columns["dimension"], "when": columns["date"],
            })
            rng = random.Random(9221)
            shapes = ("count", "distinct_count", "sum", "average", "smallest", "largest")
            for _ in range(2000):
                shape = rng.choice(shapes)
                group = rng.choice(((), ("region",)))
                selected = [row for row in records if row[columns["dimension"]] == "'; DROP TABLE x;--"] if rng.choice((True, False)) else list(records)
                plan = LivePlan(shape, "identity" if shape == "distinct_count" else (None if shape == "count" else "amount"),
                                dimensions=group,
                                filters=(("region", "=", "'; DROP TABLE x;--"),) if len(selected) != len(records) else (),
                                result_scale=4 if shape == "average" else None)
                query = compile_sql(plan, (member,), dialect="sqlite")
                got = db.execute(query.sql, query.parameters).fetchall()
                buckets: dict[str, list[dict]] = {}
                for row in selected:
                    buckets.setdefault(row[columns["dimension"]], []).append(row)
                expected_by_group: dict[str, object] = {}
                groups = buckets if group else {"all": selected}
                for group_name, group_rows in groups.items():
                    vals = [row[columns["identity"] if shape == "distinct_count" else columns["amount"]] for row in group_rows]
                    vals_nonnull = [value for value in vals if value is not None]
                    if shape == "count":
                        expected = len(group_rows)
                    elif shape == "distinct_count":
                        expected = len(set(vals_nonnull))
                    elif shape == "sum":
                        expected = sum(vals_nonnull) if vals_nonnull else None
                    elif shape == "average":
                        expected = f"{sum(vals_nonnull) / len(vals_nonnull):.4f}" if vals_nonnull else None
                    elif shape == "smallest":
                        expected = min(vals_nonnull) if vals_nonnull else None
                    else:
                        expected = max(vals_nonnull) if vals_nonnull else None
                    expected_by_group[group_name] = expected
                if group:
                    actual_by_group = {row[0]: row[len(group)] for row in got}
                    self.assertEqual(actual_by_group, expected_by_group)
                else:
                    self.assertEqual(got[0][0], expected_by_group["all"])

    def test_coredata_24_month_generator_distinct_count_matches_truth(self) -> None:
        from scripts.coredata.make_data import database_tables, make_events, month_table_name, month_keys

        databases, _stats = database_tables(calls_per_month=20)
        month_names = {month_table_name(year, month) for year, month in month_keys()}
        monthly = [table for tables in databases.values() for table in tables if table.name in month_names]
        self.assertEqual(len(monthly), len(month_names))
        with sqlite3.connect(":memory:") as db:
            members = []
            for table in monthly:
                db.execute(f'CREATE TABLE "{table.name}" ("delivery_id" TEXT, "call_id" TEXT)')
                db.executemany(f'INSERT INTO "{table.name}" VALUES (?, ?)',
                               [(row["delivery_id"], row["call_id"]) for row in table.rows])
                members.append(MemberProjection(table.name, table.name, "delivery_id", {"identity": "call_id"}))
            query = compile_sql(LivePlan("distinct_count", "identity"), members, dialect="sqlite")
            live_value = db.execute(query.sql, query.parameters).fetchone()[0]
        independent_value = len({event["call_id"] for event in make_events(calls_per_month=20)})
        self.assertEqual(live_value, independent_value)

    def test_tsql_is_parseable_by_sqlglot(self) -> None:
        import sqlglot

        member = MemberProjection("member", "shipment data", "shipment ref", {"amount": "weight kg"},
                                  {"amount": ("multiply", "60", "0")}, {"amount": ("decimal", 20, 0)})
        query = compile_sql(LivePlan("sum", "amount"), (member,), dialect="tsql")
        self.assertEqual(len(sqlglot.parse(query.sql, read="tsql")), 1)

    def test_approved_map_binding_uses_member_and_column_ids(self) -> None:
        from types import SimpleNamespace as NS

        approved_decision = NS(state="approved")
        canonical = NS(id="canonical-weight", name="Weight", type=NS(kind="decimal", precision=12, scale=2),
                       decision=approved_decision)
        member = NS(table_id="table-1", source_id="source-1", state="approved", decision=approved_decision)
        mapping = NS(table_id="table-1", canonical_column_id="canonical-weight", source_column_id="column-weight",
                     effective_from=None, effective_to=None, codes=(), cast="identity", scale="1", offset="0",
                     decision=approved_decision)
        identity = NS(canonical_key_ids=("canonical-key",), namespace="table", decision=approved_decision)
        key_column = NS(id="canonical-key", name="Shipment ID", type=NS(kind="text", precision=None, scale=None),
                        decision=approved_decision)
        key_mapping = NS(table_id="table-1", canonical_column_id="canonical-key", source_column_id="column-key",
                         effective_from=None, effective_to=None, codes=(), cast="identity", scale="1", offset="0",
                         decision=approved_decision)
        group = NS(id="group-1", members=(member,), columns=(canonical, key_column),
                   mappings=(mapping, key_mapping), identity=identity,
                   correction=NS(mode="none", decision=approved_decision), decision=approved_decision)
        execution = NS(group=group, delivery_policy=NS(repeat_action="keep_all"), hash="map-hash")
        approved = NS(map=execution, lookups=())
        source = LiveSourceMember("table-1", "database-1", "shipping", "shipment facts",
                                  {"column-weight": "Weight kg", "column-key": "Shipment ref"},
                                  {"column-weight": ("decimal", 12, 2), "column-key": ("text", None, None)},
                                  {"column-weight": False, "column-key": False},
                                  (("column-key",),))
        compiled = compile_approved_sql(LivePlan("sum", "canonical-weight"), approved, (source,),
                                        database_id="database-1", dialect="tsql")
        self.assertIn("[shipping].[shipment facts]", compiled.sql)
        self.assertIn("[Weight kg]", compiled.sql)
        text_source = LiveSourceMember(source.table_id, source.database_id, source.schema_name, source.table_name,
                                       source.columns, {**source.column_types, "column-weight": ("text", None, None)},
                                       source.column_nullable, source.unique_keys)
        with self.assertRaisesRegex(ValueError, "text_numeric_conversion_exactness_unproven"):
            compile_approved_sql(LivePlan("sum", "canonical-weight"), approved, (text_source,),
                                 database_id="database-1", dialect="tsql")

    def test_approved_map_repeat_collapse_refuses_until_source_deduplication_exists(self) -> None:
        from types import SimpleNamespace as NS

        approved_decision = NS(state="approved")
        group = NS(decision=approved_decision,
                   identity=NS(decision=approved_decision, namespace="table"),
                   correction=NS(decision=approved_decision, mode="none"))
        approved = NS(map=NS(group=group, delivery_policy=NS(repeat_action="collapse_equal_same_identity")))
        with self.assertRaisesRegex(ValueError, "live_repeat_policy_requires_staging"):
            compile_approved_sql(LivePlan("count"), approved, (), database_id="database-1", dialect="tsql")

    def test_distinct_exchange_returns_keys_instead_of_local_counts(self) -> None:
        member = MemberProjection("member", "events", "row_id", {"region": "region", "identity": "identity"})
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE TABLE events (row_id INTEGER, region TEXT, identity TEXT)")
            db.executemany("INSERT INTO events VALUES (?, ?, ?)",
                           ((1, "North", "a"), (2, "North", "a"), (3, "South", None)))
            query = compile_sql(LivePlan("distinct_count", "identity", dimensions=("region",)),
                                (member,), dialect="sqlite", exchange_distinct_keys=True,
                                max_result_rows=10)
            rows = db.execute(query.sql, query.parameters).fetchall()
        self.assertIn("_key", query.sql)
        self.assertEqual(rows, [("North", "a", 1, 0)])

    def test_multi_database_partials_expose_average_sums_counts_and_date_bounds(self) -> None:
        member = MemberProjection("member", "events", "row_id", {"amount": "amount", "when": "when"})
        average = compile_sql(LivePlan("average", "amount", result_scale=2), (member,), dialect="tsql")
        date_range = compile_sql(LivePlan("date_range", period_column_id="when"), (member,), dialect="tsql")
        self.assertIn("AS _sum", average.sql)
        self.assertIn("AS _count", average.sql)
        self.assertIn("AS _minimum", date_range.sql)
        self.assertIn("AS _maximum", date_range.sql)


if __name__ == "__main__":
    unittest.main()
