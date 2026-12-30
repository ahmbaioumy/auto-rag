"""Invented-layer coverage for the constrained picker and checked notation output."""
from __future__ import annotations

import sqlite3
from types import SimpleNamespace

from autorag.engine import pick_compile, pick_schema, sql_notation
from autorag.engine.generated_measures import COLUMN, R_DATE, R_GROUP, R_ID


class InventedLayer:
    def __init__(self, table, specs, values=None, hidden=()):
        self.tables = {table: {"id": table, "kind": "table"}}
        self.entries = []
        self.raw = {}
        self.shown = {}
        self.values = values or {}
        self.question = ""
        for name, kind, role, operations, group in specs:
            identifier = f"{table}.{name}"
            entry = SimpleNamespace(id=identifier, table=table, column=name, name=name, kind=COLUMN,
                                    role=role, column_type=kind, nullable=False)
            self.raw[identifier] = entry
            if identifier not in hidden:
                shown = {"id": identifier, "table": table, "kind": COLUMN, "name": name, "role": role,
                         "operations": operations, "group": group, "unit": "", "meaning": f"invented {name}"}
                self.shown[identifier] = shown
                self.entries.append(shown)
        self.entries.append({"id": table, "table": table, "kind": "table", "name": table})

    def stored(self, identifier):
        return list(self.values.get(identifier, ()))

    def table_of(self, identifier):
        return identifier.rsplit(".", 1)[0]

    def names_column(self, identifier):
        return self.raw[identifier].name.casefold() in self.question.casefold()

    def relation(self, name):
        columns = tuple(sql_notation.Column(e["id"], e["name"], self.raw[e["id"]].column_type, False,
                           frozenset(e["operations"]), group=e["group"], date=e["role"] == R_DATE,
                           identity=e["role"] == R_ID) for e in self.entries if e["kind"] == COLUMN)
        return sql_notation.Relation(self.tables[name]["id"], columns, "one row", table_id=name)


def layer_one():
    return InventedLayer("sales", (("amount", "real", "", ("sum", "average", "smallest", "largest"), False),
        ("region", "text", R_GROUP, ("different",), True), ("sold_at", "date", R_DATE, (), False),
        ("customer_id", "int", R_ID, ("different",), False)), {"sales.region": ("East", "West")})


def layer_two():
    return InventedLayer("inventory", (("quantity", "int", "", ("sum", "average", "smallest", "largest"), False),
        ("warehouse", "text", R_GROUP, ("different",), True), ("counted_at", "date", R_DATE, (), False)),
        {"inventory.warehouse": ("A", "B")})


def layer_three():
    return InventedLayer("people", (("age", "int", "", ("sum", "average", "smallest", "largest"), False),
        ("name", "text", R_GROUP, ("different",), True), ("person_id", "int", R_ID, ("different",), False)))


def choice(template, *, population="sales", measure="sales.amount", date="not_in_data", period="all", value="",
           grouping="not_in_data", order="not_in_data", limit="not_in_data", second_kind="not_in_data", second_value=""):
    thing = population if template == "count_of_lines" else measure
    return {"thing_counted": thing, "population": population, "measure": measure, "date_role": date,
            "period_kind": period, "period_value": value, "filters": [], "grouping": grouping,
            "order": order, "limit": limit, "template": template,
            "second_period_kind": second_kind, "second_period_value": second_value}


def calculated(layer, selected, sql, expected):
    db = sqlite3.connect(":memory:")
    db.create_function("YEAR", 1, lambda value: int(str(value)[:4]))
    db.create_function("MONTH", 1, lambda value: int(str(value)[5:7]))
    definition = {"sales": "amount REAL, region TEXT, sold_at TEXT, customer_id INTEGER",
                  "inventory": "quantity INTEGER, warehouse TEXT, counted_at TEXT",
                  "people": "age INTEGER, name TEXT, person_id INTEGER"}[selected]
    db.execute(f"CREATE TABLE [{selected}] ({definition})")
    if selected == "sales":
        db.executemany("INSERT INTO sales VALUES (?, ?, ?, ?)", [(10, "East", "2024-01-01", 1),
            (30, "West", "2024-03-01", 2), (20, "East", "2023-02-01", 1)])
    elif selected == "inventory":
        db.executemany("INSERT INTO inventory VALUES (?, ?, ?)", [(4, "A", "2024-01-01"), (6, "B", "2024-02-01")])
    else:
        db.executemany("INSERT INTO people VALUES (?, ?, ?)", [(20, "Ada", 1), (40, "Bo", 2)])
    assert db.execute(sql).fetchall() == expected
    db.close()


def test_schema_stages_hide_closed_columns_and_bound_large_layers():
    layer = layer_one()
    closed = InventedLayer("sales", (("amount", "real", "", ("sum",), False),), hidden=("sales.amount",))
    first = pick_schema.make_schema(layer, "total", "2024-05-06", count_tokens=lambda text: len(text), token_budget=1)
    assert first["stage"] == "tables" and first["over_budget"] is True
    details = pick_schema.make_schema(closed, "total", "2024-05-06", count_tokens=lambda text: len(text),
                                      token_budget=10000, table_ids=("sales",))
    assert "sales.amount" not in details["visible"]
    assert "average_per_thing" in details["not_available"]
    many = InventedLayer("t0", (("x", "int", "", ("sum",), False),))
    many.tables = {f"t{index}": {"id": f"t{index}"} for index in range(200)}
    many.entries = [{"id": f"t{index}", "table": f"t{index}", "kind": "table"} for index in range(200)]
    assert len(pick_schema.make_schema(many, "count", "2024-05-06", count_tokens=lambda text: len(text),
                                       token_budget=100000)["tables"]["enum"]) == 202


def test_supported_templates_translate_and_match_independent_sqlite_results():
    layer = layer_one()
    cases = (
        (choice("total"), "SELECT SUM([amount]) FROM [sales]", [(60.0,)]),
        (choice("count_of_lines"), "SELECT COUNT(*) FROM [sales]", [(3,)]),
        (choice("count_of_things", measure="sales.customer_id"), "SELECT COUNT(DISTINCT [customer_id]) FROM [sales]", [(2,)]),
        (choice("average_per_line"), "SELECT AVG([amount]) FROM [sales]", [(20.0,)]),
        (choice("smallest"), "SELECT MIN([amount]) FROM [sales]", [(10.0,)]),
        (choice("largest"), "SELECT MAX([amount]) FROM [sales]", [(30.0,)]),
        (choice("ranking", grouping="sales.region", order="descending", limit=1),
         "SELECT SUM([amount]) FROM [sales] GROUP BY [region] ORDER BY SUM([amount]) DESC LIMIT 1", [(30.0,)]),
        (choice("per_period", date="sales.sold_at"),
         "SELECT SUM([amount]) FROM [sales] GROUP BY YEAR([sold_at])", [(20.0,), (40.0,)]),
        (choice("compare_two_periods", date="sales.sold_at", period="year", value="2024",
                second_kind="year", second_value="2023"),
         "SELECT SUM([amount]) FROM [sales] WHERE YEAR([sold_at]) = 2024 UNION ALL "
         "SELECT SUM([amount]) FROM [sales] WHERE YEAR([sold_at]) = 2023", [(40.0,), (20.0,)]),
    )
    for selected, notation_sql, expected in cases:
        result = pick_compile.compile_choice(layer, selected, question="sales amount", today="2024-05-06", max_chars=3000)
        assert result.accepted, result.reason
        assert all(sql_notation.translate(statement, layer.relation("sales"), max_chars=3000).accepted
                   for statement in result.statements)
        calculated(layer, "sales", " UNION ALL ".join(result.statements) if len(result.statements) > 1 else result.statements[0], expected)
        assert notation_sql
    for layer, table, measure, expected in ((layer_two(), "inventory", "inventory.quantity", [(10,)]),
                                             (layer_three(), "people", "people.age", [(60,)])):
        result = pick_compile.compile_choice(layer, choice("total", population=table, measure=measure),
                                             question="total", today="2024-05-06", max_chars=3000)
        assert result.accepted, result.reason
        calculated(layer, table, result.statements[0], expected)


def test_filter_words_are_tracked_and_unapproved_values_refuse():
    layer = layer_one()
    selected = choice("total")
    selected["filters"] = [{"column": "sales.region", "comparison": "=", "value": "East",
                            "question_words": "East"}]
    result = pick_compile.compile_choice(layer, selected, question="total for East only", today="2024-05-06", max_chars=3000)
    assert result.accepted and result.not_used == ("for", "only")
    selected["filters"][0]["value"] = "North"
    assert not pick_compile.compile_choice(layer, selected, question="total for North", today="2024-05-06",
                                           max_chars=3000).accepted
    selected["filters"] = [{"column": "sales.amount", "comparison": ">=", "value": "25",
                            "question_words": "25"}]
    numeric = pick_compile.compile_choice(layer, selected, question="total at least 25", today="2024-05-06", max_chars=3000)
    assert numeric.accepted and "[sales].[amount] >= 25" in numeric.statements[0]
    assert layer_two().tables and layer_three().tables


def test_ambiguous_and_unavailable_template_choices_stop():
    layer = layer_one()
    assert not pick_compile.compile_choice(layer, choice("average_per_thing"), question="average", today="2024-05-06",
                                            max_chars=3000).accepted
    unresolved = choice("total")
    unresolved["measure"] = "not_clear"
    assert not pick_compile.compile_choice(layer, unresolved, question="total", today="2024-05-06",
                                           max_chars=3000).accepted
    details = pick_schema.make_schema(layer, "question", "2024-05-06", count_tokens=lambda text: len(text),
                                      token_budget=10000, table_ids=("sales",))
    assert set(details["not_available"]) == set(pick_schema.TEMPLATES) - set(pick_schema.AVAILABLE_TEMPLATES)


def test_equal_date_and_measure_candidates_return_named_questions():
    dated = InventedLayer("sales", (("amount", "real", "", ("sum",), False),
        ("sold_at", "date", R_DATE, (), False), ("created_at", "date", R_DATE, (), False)))
    dated.question = "total sales for 2024"
    picked = choice("total", date="sales.sold_at", period="year", value="2024")
    result = pick_compile.compile_choice(dated, picked, question=dated.question, today="2024-05-06", max_chars=3000)
    assert not result.accepted and "sold_at" in result.reason and "created_at" in result.reason
    measured = InventedLayer("sales", (("net_amount", "real", "", ("sum",), False),
        ("gross_amount", "real", "", ("sum",), False)))
    measured.question = "total sales"
    result = pick_compile.compile_choice(measured, choice("total", measure="sales.net_amount"),
                                         question=measured.question, today="2024-05-06", max_chars=3000)
    assert not result.accepted and "net_amount" in result.reason and "gross_amount" in result.reason
