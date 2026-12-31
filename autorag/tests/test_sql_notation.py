"""Synthetic contract tests for the strict SQL notation adapter."""
from __future__ import annotations

import unittest
from dataclasses import fields, replace

from sqlglot import exp

from autorag.engine import catalogue as cg
from autorag.engine import sql_notation as notation


def relation() -> notation.Relation:
    return notation.Relation(
        name="Sales",
        columns=(
            notation.Column("Sales.Amount", "Amount", "decimal", False, frozenset({"sum", "average", "smallest", "largest"})),
            notation.Column("Sales.Region", "Region", "nvarchar", True, frozenset({"different"}), group=True,
                            collation="approved", identity=True),
            notation.Column("Sales.SoldAt", "SoldAt", "date", False, frozenset(), date=True),
            notation.Column("Sales.Optional", "Optional", "int", True, frozenset({"sum", "average"})),
            notation.Column("Sales.Code", "Code", "nvarchar", False, frozenset({"different"}), collation="approved", identity=True),
            notation.Column("Sales.LabelTotal", "LabelTotal", "nvarchar", False, frozenset({"sum"})),
            notation.Column("Sales.CustomerId", "CustomerId", "int", False, frozenset()),
            notation.Column("Customers.CustomerId", "CustomerId", "int", False, frozenset({"different"}),
                            collation="approved", identity=True),
            notation.Column("Customers.Region", "Region", "nvarchar", True, frozenset({"different"}), group=True),
        ),
        row_grain="sale",
        links=(notation.ApprovedLink("CustomerId", "Customers", "CustomerId", True, True),),
    )


class StrictNotation(unittest.TestCase):
    def translate(self, sql: str, card: notation.Relation | None = None, *, limit: int = 10000):
        return notation.translate(sql, card or relation(), max_chars=limit)

    def test_aggregate_and_exact_plan(self):
        result = self.translate("SELECT SUM(s.Amount) FROM Sales AS s")
        self.assertEqual(result.plan, cg.read_plan({"operation": "sum", "column": "Sales.Amount"}))
        for operation, sql_name in (("average", "AVG"), ("smallest", "MIN"), ("largest", "MAX")):
            with self.subTest(operation=operation):
                self.assertEqual(self.translate(f"SELECT {sql_name}(Amount) FROM Sales").plan,
                                 cg.read_plan({"operation": operation, "column": "Sales.Amount"}))

    def test_filter_operator_and_typed_value_are_preserved(self):
        result = self.translate("SELECT SUM(Amount) FROM Sales WHERE Amount >= 12.5")
        self.assertEqual(result.plan.filters, (("Sales.Amount", "12.5"),))
        self.assertEqual(result.plan.compare, (("Sales.Amount", ">="),))
        integer = self.translate("SELECT SUM(Amount) FROM Sales WHERE Amount >= 12")
        self.assertEqual(integer.plan.filters, (("Sales.Amount", "12"),))
        self.assertEqual(integer.plan.compare, (("Sales.Amount", ">="),))

    def test_group_and_period_map(self):
        grouped = self.translate("SELECT Region, SUM(Amount) FROM Sales GROUP BY Region")
        self.assertEqual(grouped.plan.split, ("Sales.Region",))
        year = self.translate("SELECT SUM(Amount) FROM Sales WHERE YEAR(SoldAt) = 2024")
        self.assertEqual((year.plan.date_column, year.plan.year), ("Sales.SoldAt", 2024))
        bounds = self.translate("SELECT SUM(Amount) FROM Sales WHERE SoldAt >= '2024-03-01' AND SoldAt < '2024-04-01'")
        self.assertEqual((bounds.plan.date_column, bounds.plan.year, bounds.plan.month), ("Sales.SoldAt", 2024, 3))

    def test_year_and_month_in_where_reach_the_plan(self):
        result = self.translate("SELECT SUM(Amount) FROM Sales WHERE YEAR(SoldAt) = 2024 AND MONTH(SoldAt) = 3")
        self.assertTrue(result.accepted, result.refusal)
        self.assertEqual((result.plan.date_column, result.plan.year, result.plan.month), ("Sales.SoldAt", 2024, 3))

    def test_bounds_of_months_years_and_days_are_one_period(self):
        for where, expected in (
                ("YEAR(SoldAt) = 2024 AND MONTH(SoldAt) BETWEEN 1 AND 3", {"from": "2024-01", "to": "2024-03"}),
                ("YEAR(SoldAt) = 2024 AND MONTH(SoldAt) <= 11", {"from": "2024-01", "to": "2024-11"}),
                ("YEAR(SoldAt) = 2024 AND MONTH(SoldAt) > 11", {"year": 2024, "month": 12}),
                ("SoldAt >= '2024-07-01' AND SoldAt <= '2025-11-30'", {"from": "2024-07", "to": "2025-11"}),
                ("SoldAt BETWEEN '2024-03-01' AND '2024-03-31'", {"year": 2024, "month": 3}),
                ("YEAR(SoldAt) BETWEEN 2023 AND 2024", {"from": "2023-01", "to": "2024-12"}),
                ("SoldAt = '2024-03-05'", {"from": "2024-03-05", "to": "2024-03-05"}),
                ("YEAR(SoldAt) = 2024 AND MONTH(SoldAt) = 3 AND DAY(SoldAt) = 5",
                 {"from": "2024-03-05", "to": "2024-03-05"})):
            with self.subTest(where=where):
                result = self.translate(f"SELECT SUM(Amount) FROM Sales WHERE {where}")
                self.assertEqual(result.plan, cg.read_plan({"operation": "sum", "column": "Sales.Amount",
                                                            "date": "Sales.SoldAt", **expected}), result.refusal)
        for where in ("YEAR(SoldAt) >= 2023", "MONTH(SoldAt) <= 3", "DAY(SoldAt) = 5",
                      "YEAR(SoldAt) = 2024 AND MONTH(SoldAt) BETWEEN 5 AND 2"):
            with self.subTest(where=where):
                self.assertFalse(self.translate(f"SELECT SUM(Amount) FROM Sales WHERE {where}").accepted)

    def test_a_quoted_number_beside_a_number_column_is_that_number(self):
        quoted = self.translate("SELECT SUM(Amount) FROM Sales WHERE Amount >= '12'")
        self.assertEqual(quoted.plan, self.translate("SELECT SUM(Amount) FROM Sales WHERE Amount >= 12").plan)
        self.assertFalse(self.translate("SELECT SUM(Amount) FROM Sales WHERE Amount = 'many'").accepted)

    def test_a_node_no_handler_used_refuses(self):
        used = notation._Used()
        tree = notation.parse_ast("SELECT SUM(Amount) FROM Sales")
        used(tree)
        with self.assertRaises(notation._Reject):
            used.all_of(tree)

    def test_what_would_change_the_number_refuses(self):
        for sql, code in (
                ("SELECT SUM(Amount) FROM Sales WHERE YEAR(SoldAt) = 0", "unsupported_value"),
                ("SELECT SUM(Amount) FROM Sales WHERE YEAR(SoldAt) = 2023 AND YEAR(SoldAt) = 2024", "period_conflict"),
                ("SELECT SUM(Amount) FROM Sales WHERE MONTH(SoldAt) = 3", "open_month"),
                ("SELECT SUM(Amount) FROM Sales GROUP BY MONTH(SoldAt)", "open_month"),
                ("SELECT SUM(Amount) FROM Sales WHERE YEAR(SoldAt) = 2024 AND SoldAt >= '2023-01-01' "
                 "AND SoldAt < '2024-01-01'", "period_conflict"),
                ("SELECT SUM(Amount) FROM Sales WHERE Region = 'North '", "unsupported_value"),
                ("SELECT SUM(s.Amount) FROM Sales s JOIN Sales t ON s.CustomerId = t.CustomerId", "unsupported_shape")):
            with self.subTest(sql=sql):
                refusal = self.translate(sql).refusal
                self.assertEqual(refusal.code if refusal else "accepted", code)

    def test_a_join_that_would_drop_rows_refuses(self):
        sql = "SELECT SUM(s.Amount) FROM Sales s JOIN Customers c ON s.CustomerId = c.CustomerId"
        self.assertTrue(self.translate(sql).accepted)
        orphans = replace(relation(), links=(notation.ApprovedLink("CustomerId", "Customers", "CustomerId", True, True,
                                                                   False),))
        self.assertEqual(self.translate(sql, orphans).refusal.code, "empty_link")

    def test_exact_approved_many_to_one_join_binds_parent_filter(self):
        result = self.translate("SELECT SUM(s.Amount) FROM Sales AS s JOIN Customers AS c "
                                "ON s.CustomerId = c.CustomerId WHERE c.Region = 'North'")
        self.assertEqual(result.plan.column, "Sales.Amount")
        self.assertEqual(result.plan.filters, (("Customers.Region", "North"),))

    def test_other_join_and_unapproved_join_refuse(self):
        unapproved = replace(relation(), links=(notation.ApprovedLink("CustomerId", "Customers", "CustomerId", False, True),))
        sql = "SELECT SUM(s.Amount) FROM Sales AS s JOIN Customers AS c ON s.CustomerId = c.CustomerId"
        self.assertFalse(self.translate(sql, unapproved).accepted)
        wrong_key = sql.replace("c.CustomerId", "c.Region")
        self.assertFalse(self.translate(wrong_key).accepted)
        self.assertFalse(self.translate(sql.replace(" JOIN ", " LEFT JOIN ")).accepted)

    def test_approved_product_maps_to_its_generated_measure(self):
        card = replace(relation(), columns=relation().columns + (
            notation.Column("Sales.UnitPrice", "UnitPrice", "decimal", False, frozenset()),
            notation.Column("Sales.Quantity", "Quantity", "int", False, frozenset()),
            notation.Column("Sales.Extended", "Extended", "decimal", False, frozenset({"sum"}),
                            product_columns=("Sales.UnitPrice", "Sales.Quantity")),
        ))
        self.assertEqual(self.translate("SELECT SUM(UnitPrice * Quantity) FROM Sales", card).plan.column,
                         "Sales.Extended")

    def test_count_and_distinct_require_proven_semantics(self):
        self.assertEqual(self.translate("SELECT COUNT(*) FROM Sales").plan.operation, "rows")
        self.assertEqual(self.translate("SELECT COUNT(DISTINCT Code) FROM Sales").plan.operation, "different")
        counted = self.translate("SELECT COUNT(Optional) FROM Sales")  # the rows that have a value in it
        self.assertEqual((counted.plan.operation, [op for _, op in counted.plan.compare]), ("rows", ["filled"]))
        self.assertEqual(self.translate("SELECT COUNT(DISTINCT Region) FROM Sales").plan.column, "Sales.Region")
        without_operation = replace(relation(), columns=tuple(
            replace(column, operations=frozenset()) if column.id == "Sales.Code" else column
            for column in relation().columns))
        self.assertEqual(self.translate("SELECT COUNT(DISTINCT Code) FROM Sales", without_operation).refusal.code,
                         "operation_not_approved")

    def test_multi_statement_and_comment_second_statement_refuse(self):
        for sql in ("SELECT SUM(Amount) FROM Sales; SELECT COUNT(*) FROM Sales",
                    "SELECT SUM(Amount) FROM Sales -- comment\n; SELECT COUNT(*) FROM Sales"):
            with self.subTest(sql=sql):
                self.assertEqual(self.translate(sql).refusal.code, "one_statement")

    def test_names_bind_case_insensitively_but_ambiguity_refuses(self):
        self.assertTrue(self.translate("SELECT SUM(amount) FROM sales").accepted)
        self.assertTrue(self.translate('SELECT SUM("Amount") FROM "Sales"').accepted)
        self.assertTrue(self.translate("SELECT SUM(`Amount`) FROM `Sales`").accepted)
        duplicate = replace(relation(), columns=relation().columns +
                            (notation.Column("dbo.Sales.Amount", "Amount", "decimal", False, frozenset({"sum"})),))
        self.assertEqual(self.translate("SELECT SUM(Amount) FROM Sales", duplicate).refusal.code, "ambiguous_name")

    def test_unapproved_unknown_and_unqualified_foreign_names_refuse(self):
        self.assertEqual(self.translate("SELECT SUM(Missing) FROM Sales").refusal.code, "unknown_name")
        self.assertEqual(self.translate("SELECT SUM(x.Amount) FROM Sales").refusal.code, "unknown_qualifier")
        self.assertEqual(self.translate("SELECT SUM(LabelTotal) FROM Sales").refusal.code, "bad_type")

    def test_unsupported_constructs_refuse(self):
        queries = ("SELECT CAST(Amount AS INT) FROM Sales", "SELECT ROUND(Amount, 2) FROM Sales",
                   "SELECT SUM(Amount) FROM Sales HAVING SUM(Amount) > 1",
                   "SELECT SUM(Amount) FROM Sales WHERE Region IN ('x')",
                   "SELECT SUM(Amount) FROM Sales WHERE Region IS NULL",
                   "SELECT SUM(Amount) FROM Sales WHERE NOT (Amount > 1)",
                   "SELECT SUM(Amount) FROM Sales WHERE Region = NULL",
                   "SELECT SUM(Amount) FROM Sales WHERE Amount > 1 OR Amount < 0",
                   "SELECT DISTINCT Region FROM Sales",
                   "SELECT SUM(Amount) FROM (SELECT Amount FROM Sales) AS inner_rows",
                   "SELECT SUM(Amount) FROM Sales UNION SELECT SUM(Amount) FROM Sales",
                   "SELECT SUM(Amount) FROM Sales WHERE Amount NOT BETWEEN 1 AND 2",
                   "SELECT SUM(Amount) OVER () FROM Sales", "SELECT * FROM Sales",
                   "SELECT SUM(Amount) FROM Sales ORDER BY Amount", "SELECT TOP 2 SUM(Amount) FROM Sales")
        for sql in queries:
            with self.subTest(sql=sql):
                self.assertFalse(self.translate(sql).accepted)

    def test_injected_value_is_not_repaired_or_interpreted_as_sql(self):
        result = self.translate("SELECT SUM(Amount) FROM Sales WHERE Region = 'x' OR 1=1")
        self.assertFalse(result.accepted)
        self.assertIsNotNone(result.refusal)

    def test_unicode_quoted_identifiers_and_brackets(self):
        card = notation.Relation("[Ventes]", (notation.Column("[Ventes].[Montant été]", "Montant été", "decimal", False,
                        frozenset({"sum"})),), row_grain="ligne")
        result = self.translate("SELECT SUM([Montant été]) FROM [Ventes]", card)
        self.assertEqual(result.plan.column, "[Ventes].[Montant été]")

    def test_limit_is_an_argument(self):
        self.assertEqual(self.translate("SELECT SUM(Amount) FROM Sales", limit=5).refusal.code, "input_too_long")

    def test_every_unhandled_ast_node_is_rejected_by_the_node_gate(self):
        import inspect

        known = notation.HANDLED_NODE_TYPES
        tree = notation.parse_ast("SELECT SUM(Amount) FROM Sales")
        self.assertTrue(all(type(node) in known for node in tree.walk()))
        notation._audit(tree)
        node_classes = {item for item in vars(exp).values() if inspect.isclass(item) and issubclass(item, exp.Expression)}
        self.assertFalse(any(notation.node_is_handled(item) for item in node_classes - known))
        self.assertTrue(notation.node_is_handled(type(tree)))

    def test_populated_unhandled_ast_field_refuses(self):
        tree = notation.parse_ast("SELECT SUM(Amount) FROM Sales")
        tree.set("hint", "force index")
        with self.assertRaises(notation._Reject):
            notation._audit(tree)


def chain() -> notation.Relation:
    """lines -> orders -> buyers, asked from any of the three."""
    def column(table: str, name: str, kind: str = "int", **more: object) -> notation.Column:
        return notation.Column(f"{table}.{name}", name, kind, False, frozenset({"different", "sum"}), **more)

    columns = (column("lines", "line_id"), column("lines", "order_id"), column("lines", "price"),
               column("orders", "order_id"), column("orders", "buyer_id"), column("orders", "placed", "date", date=True),
               column("buyers", "buyer_id"), column("buyers", "town", "text", group=True))
    links = (notation.ApprovedLink("order_id", "orders", "order_id", True, True, True, "lines"),
             notation.ApprovedLink("buyer_id", "buyers", "buyer_id", True, True, True, "orders"))
    return notation.Relation("orders", columns, "order", links, "orders",
                             (("lines", "lines", "line"), ("buyers", "buyers", "buyer")))


class SeveralLinksAndDateWritings(unittest.TestCase):
    JOINED = ("FROM buyers b JOIN orders o ON o.buyer_id = b.buyer_id JOIN lines l ON l.order_id = o.order_id "
              "WHERE b.town = 'Lima'")

    def translate(self, sql: str, card: notation.Relation | None = None):
        return notation.translate(sql, card or chain(), max_chars=10000)

    def test_the_finest_table_is_the_root_whatever_the_from_says(self):
        result = self.translate("SELECT COUNT(*) " + self.JOINED)
        self.assertEqual((result.plan.operation, result.plan.column), ("rows", "lines"), result.refusal)
        self.assertEqual(set(result.joins), {("orders", "buyer_id", "buyers", "buyer_id"),
                                             ("lines", "order_id", "orders", "order_id")})
        self.assertEqual(self.translate("SELECT SUM(l.price) " + self.JOINED).plan.column, "lines.price")

    def test_a_figure_of_a_table_above_the_root_refuses(self):
        self.assertEqual(self.translate("SELECT SUM(o.buyer_id) " + self.JOINED).refusal.code, "unsupported_shape")
        self.assertEqual(self.translate("SELECT COUNT(DISTINCT b.buyer_id) " + self.JOINED).refusal.code,
                         "unsupported_shape")  # two links away: no column of the root holds it

    def test_the_key_of_a_joined_table_is_counted_on_the_root(self):
        result = self.translate("SELECT COUNT(DISTINCT o.order_id) " + self.JOINED)
        self.assertEqual((result.plan.operation, result.plan.column), ("different", "lines.order_id"), result.refusal)

    def test_a_second_way_or_a_gap_refuses(self):
        card = chain()
        second = replace(card, links=card.links + (
            notation.ApprovedLink("line_id", "buyers", "buyer_id", True, True, True, "lines"),))
        self.assertEqual(self.translate("SELECT COUNT(*) " + self.JOINED, second).refusal.code, "several_links")
        gap = replace(card, links=(card.links[0], replace(card.links[1], complete=False)))
        self.assertEqual(self.translate("SELECT COUNT(*) " + self.JOINED, gap).refusal.code, "empty_link")
        sibling = "SELECT COUNT(*) FROM lines l JOIN orders o ON l.order_id = o.order_id JOIN buyers b ON b.buyer_id = l.line_id"
        self.assertFalse(self.translate(sibling).accepted)

    def test_strftime_says_the_year_and_the_month(self):
        for where, expected in (("strftime('%Y', o.placed) = '2024'", (2024, 0)),
                                ("strftime('%Y', o.placed) = '2024' AND strftime('%m', o.placed) = '03'", (2024, 3)),
                                ("strftime('%Y-%m', o.placed) = '2024-03'", (2024, 3))):
            with self.subTest(where=where):
                result = self.translate("SELECT COUNT(*) FROM orders o WHERE " + where)
                self.assertTrue(result.accepted, result.refusal)
                self.assertEqual((result.plan.year, result.plan.month), expected)
        grouped = self.translate("SELECT strftime('%Y-%m', o.placed), COUNT(*) FROM orders o "
                                 "GROUP BY strftime('%Y-%m', o.placed)")
        self.assertEqual(grouped.plan.split, ("year", "month"), grouped.refusal)
        for where in ("strftime('%Y', o.placed) = 2024", "strftime('%m', o.placed) = '3'",
                      "strftime('%d', o.placed) = '03'", "strftime('%Y', o.placed) > '2020'",
                      "strftime('%Y', o.placed, '-1 year') = '2024'", "lower(o.placed) = '2024'",
                      "strftime('%m', o.placed) = '03'", "strftime('%Y', o.buyer_id) = '2024'"):
            with self.subTest(where=where):
                self.assertFalse(self.translate("SELECT COUNT(*) FROM orders o WHERE " + where).accepted)


class ConfirmationIdentity(unittest.TestCase):
    def test_every_catalogue_plan_field_is_listed_in_confirmation_identity(self):
        from autorag.engine import plan_rules
        plan_fields = {field.name for field in fields(cg.Plan)}
        mapped = {"operation", "column", "filters", "split", "year", "month", "date_column", "top", "per", "typed", "compare", "days", "low", "things", "having"}
        self.assertLessEqual(plan_fields, mapped)
        self.assertTrue(set(plan_rules._READING_FIELDS) >= {"date", "typed", "compare", "grain", "unit", "population"})

    def test_filter_operator_value_and_typed_semantics_change_identity(self):
        from autorag.engine import plan_rules
        entry = {"id": "Sales.Amount", "table": "Sales"}
        left = {"operation": "sum", "column": "Sales.Amount", "filters": [
            {"column": "Sales.Amount", "value": "12", "op": ">="}], "split": [], "typed": [], "compare": []}
        for change in ({"filters": [{"column": "Sales.Amount", "value": "12", "op": ">"}]},
                       {"filters": [{"column": "Sales.Amount", "value": "13", "op": ">="}]},
                       {"filters": [{"column": "Sales.Amount", "value": "12", "op": ">=", "kind": "number",
                                     "raw": "12"}]},
                       {"filters": [{"column": "Sales.Amount", "value": "12", "op": ">=", "kind": "number",
                                     "raw": "13"}]},
                       {"typed": [("Sales.Amount", "12", "number")]},
                       {"compare": [("Sales.Amount", ">=")]}, {"date": "Sales.SoldAt"}, {"year": 2024},
                       {"split": ["Sales.Region"]}, {"top": 2}, {"grain": "sale"}, {"unit": "USD"},
                       {"population": "active sales"}):
            self.assertFalse(plan_rules.same_to_read(left, {**left, **change}, [entry]))
        self.assertTrue(plan_rules.same_to_read(left, left, [entry]))

    def test_notation_completion_does_not_rewrite_plan(self):
        from autorag.engine import plan_rules
        source = {"operation": "sum", "column": "Sales.Amount", "date": "Sales.SoldAt", "year": 2024,
                  "month": 0, "split": [], "filters": [], "top": 0, "sure": "yes"}
        self.assertEqual(plan_rules.completed("changed wording", source, (), {}, notation=True), source)


if __name__ == "__main__":
    unittest.main()
