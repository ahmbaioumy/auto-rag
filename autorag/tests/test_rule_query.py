"""Hand-authored report-query cases for the standalone SQL explanation inventory."""
from __future__ import annotations

import unittest

from pathlib import Path
import re

import yaml

from autorag.engine import build_prompts
from autorag.engine.rule_query import analyze
from autorag.tests import rule_query_cases as rq


class RuleQueryInventoryTests(unittest.TestCase):
    def test_sixty_report_queries_across_two_invented_topics(self):
        # Each topic varies one report feature at a time; expected measure kind and source table are explicit.
        topics = {
            "orders": ("sales_order", "order_amount", "region"),
            "tickets": ("support_ticket", "handling_minutes", "queue_name"),
        }
        operations = (
            ("COUNT(*)", "count"), ("SUM({value})", "sum"), ("AVG({value})", "average"),
            ("MIN({value})", "smallest"), ("MAX({value})", "largest"),
        )
        for topic, (table, value, dimension) in topics.items():
            cases, formulas = [], []
            for aggregate, expected in operations:
                cases.append((f"SELECT {aggregate.format(value=value)} AS metric FROM {table}", expected))
                cases.append((f"SELECT {aggregate.format(value=value)} AS metric FROM {table} WHERE {dimension} = 'A'", expected))
                cases.append((f"SELECT {aggregate.format(value=value)} AS metric FROM {table} GROUP BY {dimension}", expected))
                cases.append((f"SELECT {aggregate.format(value=value)} AS metric FROM {table} WHERE {dimension} = 'A' GROUP BY {dimension} ORDER BY metric DESC", expected))
                cases.append((f"SELECT {aggregate.format(value=value)} AS metric FROM {table} WHERE {dimension} = 'B' GROUP BY {dimension} HAVING {aggregate.format(value=value)} > 0", expected))
                cases.append((f"SELECT {aggregate.format(value=value)} AS metric FROM {table} WHERE {dimension} = 'C' ORDER BY metric OFFSET 0 ROWS FETCH NEXT 3 ROWS ONLY", expected))
                formulas += [aggregate.format(value=value)] * 6
            for (query, expected), formula in zip(cases, formulas):
                with self.subTest(topic=topic, query=query):
                    report = analyze(query)
                    self.assertEqual(len(report.measures), 1)
                    self.assertEqual(report.measures[0].kind, expected)
                    self.assertEqual(report.measures[0].formula.text, formula)
                    self.assertEqual(report.tables[0].text, table)
                    if " HAVING " in query:
                        self.assertTrue(report.having)
            self.assertEqual(len(cases), 30)

    def test_inventory_retains_join_steps_template_and_dates(self):
        report = analyze("WITH base AS (SELECT a.id, b.amount FROM sales_order a "
                         "LEFT JOIN order_line b ON a.id = b.order_id WHERE a.created_at BETWEEN '2026-01-01' "
                         "AND '2026-01-31') SELECT SUM(amount) AS total FROM base")
        self.assertTrue(report.tables)
        self.assertTrue(report.joins)
        self.assertEqual(report.joins[0]["kind"], "LEFT")
        self.assertTrue(report.filters)
        self.assertTrue(report.date_limits)
        self.assertTrue(report.date_warnings)
        self.assertTrue(report.steps)
        self.assertEqual([text.split(":")[0] for _, text in report.steps], ["cte base", "select"])
        self.assertEqual(report.measures[0].name, "total")
        self.assertEqual(report.measures[0].formula.text, "SUM(amount)")

    def test_report_template_holes_are_located(self):
        report = analyze("SELECT SUM(amount) FROM sale WHERE sale_id = {{kind:order_id}}")
        self.assertEqual((report.holes[0].name, report.holes[0].kind), ("order_id", "variable"))
        self.assertEqual(report.measures[0].reason, "value_missing")
        self.assertEqual(report.tables[0].text, "sale")
        self.assertEqual(len(report.measures), 1)

    def test_conditional_aggregate_conditions_are_named(self):
        report = analyze("SELECT SUM(CASE WHEN state = 'closed' THEN cost ELSE 0 END) AS closed_cost, "
                         "COUNT(CASE WHEN state = 'closed' THEN 1 ELSE 0 END) AS closed_rows FROM ticket")
        self.assertEqual(len(report.measures), 2)
        self.assertIn("case_else_zero_empty_and_null", report.measures[0].reason_keys)
        self.assertEqual(report.measures[1].reason, "count_else_nonnull_counts_all_rows")
        self.assertEqual(report.measures[0].form.status, "proposal")
        self.assertTrue(all(measure.own_filter for measure in report.measures))

    def test_parse_failure_is_explicitly_not_readable(self):
        report = analyze("SELECT FROM")
        self.assertEqual(report.state, "not readable")
        self.assertIn("parse_failed", report.reason_keys)

    def test_opaque_command_is_not_readable_and_query_steps_are_listed(self):
        opaque = analyze("BACKUP DATABASE reports TO DISK = 'archive.bak'")
        self.assertEqual(opaque.state, "not readable")
        self.assertTrue({"opaque_command_not_readable", "parse_failed"} & set(opaque.reason_keys))
        nested = analyze("SELECT SUM(amount) AS total FROM sale WHERE id IN "
                         "(SELECT sale_id FROM refund) UNION SELECT SUM(amount) AS total FROM archived_sale")
        self.assertIn("sub-query", [text.split(":")[0] for _, text in nested.steps])
        self.assertIn("union", [text.split(":")[0] for _, text in nested.steps])
        self.assertEqual(len(nested.measures), 2)

    def test_ratio_and_midnight_equality_stay_explanation_only(self):
        report = analyze("SELECT SUM(paid_amount) / SUM(order_amount) AS share FROM invoice "
                         "WHERE created_at = '2026-01-01'")
        self.assertEqual(report.measures[0].kind, "ratio")
        self.assertEqual(report.measures[0].state, "explained only")
        self.assertEqual(report.measures[0].reason, "division_type_unknown")
        self.assertIn("date_equality_midnight", [warning["key"] for warning in report.date_warnings])

    def test_every_invented_report_query_gets_its_hand_written_verdict(self):
        total, wrong = 0, []
        for topic in rq.TOPICS:
            for kind, expected, query in rq.cases(topic):
                total += 1
                report = analyze(query, catalog=rq.catalog(topic))
                refused = [m.reason for m in report.measures if m.form is None]
                got = "-" if not report.measures else refused[0] if refused else "ok"
                if got != expected:
                    wrong.append(f"{topic} [{kind}] expected {expected}, got {got}: {query}")
        self.assertGreaterEqual(total, 200)
        self.assertEqual(wrong, [], "\n".join(wrong))

    def test_without_the_catalogue_a_join_and_a_division_are_doubtful(self):
        join = analyze("SELECT COUNT(*) AS n FROM orders o JOIN shops s ON s.id = o.shop_id")
        self.assertEqual(join.measures[0].reason, "join_keys_unknown")
        division = analyze("SELECT SUM(paid) / COUNT(*) AS each FROM orders")
        self.assertEqual(division.measures[0].reason, "division_type_unknown")

    def test_the_dialect_is_the_build_setting_and_every_code_has_a_text(self):
        self.assertEqual(build_prompts.settings()["sql_dialect"], "tsql")
        other = analyze("SELECT COUNT(*) AS n FROM orders", dialect="sqlite")
        self.assertEqual(other.measures[0].reason, "dialect_not_supported")
        root = Path(__file__).resolve().parents[1]
        texts = yaml.safe_load((root / "ui" / "strings.proposal.yaml").read_text(encoding="utf-8"))
        codes: set[str] = set()
        for name in ("rule_query.py", "rule_form.py", "rule_rows.py"):
            source = (root / "engine" / name).read_text(encoding="utf-8")
            codes |= set(re.findall(r'(?:Refuse\(|blocked or |failed = |reason = |notes\.append\()"([a-z_]{6,})"', source))
        self.assertTrue(codes)
        self.assertEqual(sorted(code for code in codes if f"RULE-QUERY-{code}" not in texts), [])

    def test_what_changes_the_rows_and_is_not_read_is_never_complete(self):
        catalog = rq.catalog("contact")
        for query in (
            "SELECT COUNT(*) FROM calls TABLESAMPLE (10 PERCENT)",
            "SELECT COUNT(*) FROM calls FOR SYSTEM_TIME AS OF '2026-01-01'",
            "SELECT COUNT(*) FROM calls WHERE outcome COLLATE Latin1_General_CS_AS = 'Answered'",
            "SELECT COUNT(*) FROM calls WHERE offered_at AT TIME ZONE 'UTC' >= '2026-01-01'",
            "SELECT COUNT(*) FROM calls CROSS APPLY (SELECT 1 AS x) a",
            "SELECT COUNT(*) FROM calls GROUP BY ALL queue_id",
            "SELECT COUNT(*) FROM calls WHERE queue_id !< 3",
            "SELECT COUNT(*) FROM calls WHERE outcome LIKE 'a!%' ESCAPE '!'",
            "SELECT COUNT(*) FROM calls OPTION (MAXRECURSION 5)",
            "SELECT SUM(talk_seconds) FROM calls PIVOT (COUNT(call_id) FOR outcome IN ([answered])) p",
            "IF 1 = 1 SELECT COUNT(*) FROM calls",
            "WITH a AS (SELECT CHECKSUM_AGG(call_id) AS x FROM calls) SELECT COUNT(*) FROM a",
            "WITH a AS (SELECT STRING_AGG(outcome, ',') AS x FROM calls) SELECT COUNT(*) FROM a",
        ):
            with self.subTest(query=query):
                report = analyze(query, catalog=catalog)
                self.assertEqual([m.formula.text for m in report.measures if m.form is not None], [])
                self.assertNotEqual(report.state, "can be calculated")


if __name__ == "__main__":
    unittest.main()
