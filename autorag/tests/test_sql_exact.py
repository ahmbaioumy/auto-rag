"""sqlon33: on SQL Server a text means its bytes everywhere (the column's collation merges cafe and café, 'a' and 'a ')."""
from __future__ import annotations

import dataclasses
import unittest
from types import SimpleNamespace

from sqlglot import exp

from autorag.engine import answer_factory as fa
from autorag.engine import answer_model as am
from autorag.engine import metric_guards as mg
from autorag.engine import sql_guard

BYTES = "VARBINARY(MAX)"


def _model(text: tuple = ()) -> mg.Model:
    link = mg.Link("sales", "shop_code", "shops", "shop_code", accepted=True)
    made = mg.Model(
        tables=(mg.Table("sales", ("sale_id",)), mg.Table("shops", ("shop_code",))),
        measures=(mg.Measure("amount", "sales", "amount", additivity="additive", column_type="int"),),
        dimensions=(mg.Dimension("item", "sales", "item", column_type="nvarchar"),
                    mg.Dimension("city", "shops", "city", column_type="nvarchar")),
        links=(link,))
    return dataclasses.replace(made, text_columns=text) if text else made


TEXT = (("sales", "item", "var"), ("sales", "shop_code", "var"), ("shops", "shop_code", "var"), ("shops", "city", "var"))


def _plan(model: mg.Model, **request) -> mg.Decision:
    request.setdefault("formula", "SUM(amount)")
    world = mg._World(model)  # noqa: SLF001
    decision = mg._plan(world, mg.Request("m", **request), None)  # noqa: SLF001
    assert decision.allowed, decision.message
    return decision


class TextMeansItsBytesTest(unittest.TestCase):
    def test_a_filter_compares_bytes(self) -> None:
        one = mg.Filter("item", "cafe")
        sql = _plan(_model(TEXT), filters=(one,)).sql("tsql")
        self.assertIn(BYTES, sql)
        self.assertIn("CAST(N'cafe' AS NVARCHAR(MAX))", sql)

    def test_a_breakdown_groups_bytes(self) -> None:
        sql = _plan(_model(TEXT), group_by=("item",)).sql("tsql")
        self.assertIn(BYTES, sql.split("GROUP BY", 1)[1])

    def test_a_distinct_count_counts_bytes(self) -> None:
        sql = _plan(_model(TEXT), formula="COUNT(DISTINCT item)").sql("tsql")
        self.assertIn(BYTES, sql)

    def test_a_text_link_is_checked(self) -> None:
        decision = _plan(_model(TEXT), group_by=("city",))
        self.assertIn(mg.CHECK_SPELLING, [check.kind for check in decision.checks])
        self.assertIn(BYTES, decision.sql("tsql"))

    def test_a_fixed_width_column_ignores_its_padding(self) -> None:
        text = (("sales", "item", "fixed"),)
        sql = _plan(_model(text), filters=(mg.Filter("item", "cafe  "),)).sql("tsql")
        self.assertIn("RTRIM(", sql)
        self.assertIn("CAST(N'cafe' AS NVARCHAR(MAX))", sql)

    def test_a_file_source_is_not_changed(self) -> None:
        for request in ({"filters": (mg.Filter("item", "cafe"),)}, {"group_by": ("city",)}, {"formula": "COUNT(DISTINCT item)"}):
            plain = _plan(_model(), **request)
            self.assertNotIn(BYTES, plain.sql("tsql"))
            self.assertEqual(plain.checks, ())

    def test_the_model_learns_the_text_columns_of_a_server_snapshot(self) -> None:
        column = lambda name, kind: SimpleNamespace(name=name, type_name=kind)  # noqa: E731
        table = SimpleNamespace(schema_name="dbo", name="items", columns=[column("item", "nvarchar"), column("mark", "char"),
                                                                        column("amount", "int")])
        server = SimpleNamespace(dialect="tsql", tables=[table])
        self.assertEqual(am._server_texts(server, ()), (("dbo.items", "item", "var"), ("dbo.items", "mark", "fixed")))  # noqa: SLF001
        self.assertEqual(am._server_texts(SimpleNamespace(dialect="sqlite", tables=[table]), ()), ())  # noqa: SLF001

    def test_the_guard_lets_every_server_statement_through(self) -> None:
        requests = ({"filters": (mg.Filter("item", "cafe", ("cafe", "café")),)}, {"group_by": ("city",)},
                    {"group_by": ("item",), "group_members": (("item", "cafe", ("cafe",)),)},
                    {"formula": "COUNT(DISTINCT item)"})
        for request in requests:
            sql = _plan(_model(TEXT), **request).sql("tsql")
            sql_guard.validate_and_bound_sql(sql, allowed_tables=("sales", "shops"), dialect="tsql")
        for query in (fa._member_query("sales", "item", "tsql"), fa._member_count_query("sales", "item", "tsql")):  # noqa: SLF001
            sql = mg.Decision(True, plan=query).sql("tsql")
            self.assertIn(BYTES, sql)
            sql_guard.validate_and_bound_sql(sql, allowed_tables=("sales", "shops"), dialect="tsql")


if __name__ == "__main__":
    unittest.main()
