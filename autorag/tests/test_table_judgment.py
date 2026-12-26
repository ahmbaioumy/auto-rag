from __future__ import annotations

import unittest

from autorag.engine.discovery import ColumnInfo, TableInfo
from autorag.engine.config import ConfigService
from autorag.engine.generated_measures import Settings, _products
from autorag.engine import knowledge_model as km
from autorag.engine.join_evidence import JoinEdge
from autorag.engine.table_judgment import collect_facts, derive_columns, judge


def column(name: str, kind: str = "varchar", **kwargs: object) -> ColumnInfo:
    return ColumnInfo(name=name, type_name=kind, nullable=True, ordinal=0, **kwargs)


def table(name: str, columns: list[ColumnInfo], **kwargs: object) -> TableInfo:
    return TableInfo(schema_name="dbo", name=name, columns=columns, **kwargs)


class TableJudgmentTests(unittest.TestCase):
    def test_depot_contacts_do_not_make_people_and_are_protected(self) -> None:
        depot = table(
            "Depot",
            [
                column("id", "int"),
                column("title"),
                column("contact_first"),
                column("contact_last"),
                column("email"),
                column("opened_on", "date"),
            ],
            primary_key=("id",),
        )
        facts = collect_facts(
            depot,
            [],
            value_kinds={
                "contact_first": {"name_like"},
                "contact_last": {"name_like"},
                "email": {"mail"},
            },
        )
        result = judge(facts)
        columns = derive_columns(result, facts)
        self.assertNotEqual(result["kind"], "persons")
        self.assertIn("contact_first", result["protect_columns"])
        self.assertIn("contact_last", result["protect_columns"])
        self.assertIn("email", result["protect_columns"])
        self.assertNotIn("title", result["protect_columns"])
        self.assertEqual(columns["title"]["role"], "name")

    def test_resident_explicit_person_description_protects_identifying_text(self) -> None:
        resident = table(
            "Resident",
            [column("resident_id", "int"), column("full_name")],
            primary_key=("resident_id",),
            comment="A person who resides here",
        )
        facts = collect_facts(resident, [], value_kinds={"full_name": {"full_name"}})
        result = judge(facts)
        self.assertEqual(result["kind"], "persons")
        self.assertIn("full_name", result["protect_columns"])

    def test_person_table_without_description_still_protects_name_columns(self) -> None:
        staff = table(
            "Staff",
            [column("id", "int"), column("first_name"), column("last_name"), column("email"), column("note")],
            primary_key=("id",),
            row_count=50,
        )
        facts = collect_facts(
            staff,
            [],
            value_kinds={"first_name": {"name_like"}, "last_name": {"name_like"}, "email": {"mail"}, "note": {"free_text"}},
        )
        result = judge(facts)
        self.assertEqual(result["kind"], "persons")
        self.assertIn("first_name", result["protect_columns"])
        self.assertIn("last_name", result["protect_columns"])
        self.assertIn("email", result["protect_columns"])
        self.assertIn("note", result["protect_columns"])

    def test_unknown_table_never_opens_positive_person_evidence(self) -> None:
        mystery = table(
            "X99",
            [column("col_a"), column("col_b"), column("col_c")],
            row_count=40,
        )
        facts = collect_facts(
            mystery,
            [],
            value_kinds={"col_a": {"mail"}, "col_b": {"full_name"}, "col_c": {"phone"}},
        )
        result = judge(facts)
        self.assertIn("col_a", result["protect_columns"])
        self.assertIn("col_b", result["protect_columns"])
        self.assertIn("col_c", result["protect_columns"])

    def test_region_casing_and_old_date_are_not_person_evidence(self) -> None:
        region = table(
            "Region",
            [
                column("code", "varchar", distinct_count=12),
                column("label"),
                column("parent_code"),
                column("established", "date"),
            ],
            primary_key=("code",),
            row_count=12,
        )
        result = judge(collect_facts(region, []))
        self.assertNotEqual(result["kind"], "persons")

    def test_honorific_group_is_not_safe_person_text(self) -> None:
        resident = table(
            "Resident",
            [column("resident_id", "int"), column("name"), column("title")],
            primary_key=("resident_id",),
            comment="A person record",
        )
        facts = collect_facts(resident, [], value_kinds={"name": {"full_name"}, "title": {"name_like"}})
        result = judge(facts)
        self.assertIn("title", result["protect_columns"])

    def test_derive_columns_emits_amount_and_quantity_and_allows_clear_figure_on_doubtful_table(self) -> None:
        from autorag.engine.config import ConfigService

        orders = table(
            "X_Orders",
            [
                column("id", "int", distinct_count=100),
                column("amount", "money", distinct_count=80, bad_values=0),
                column("quantity", "int", distinct_count=20, negative=False, running=False, bad_values=0),
                column("score", "decimal", distinct_count=10, bad_values=0),
            ],
            primary_key=("id",),
            row_count=100,
        )
        facts = collect_facts(
            orders,
            [],
            min_value_check_rows=int(ConfigService().load().get("auto_build.min_value_check_rows")),
        )
        result = judge(facts)
        self.assertEqual(result["state"], "doubtful")
        cols = derive_columns(result, facts)
        self.assertEqual(cols["amount"]["role"], "amount")
        self.assertTrue(cols["amount"]["calculable"])
        self.assertTrue(cols["amount"]["over_things"])
        self.assertTrue(cols["amount"]["over_time"])
        self.assertEqual(cols["quantity"]["role"], "quantity")
        self.assertTrue(cols["quantity"]["calculable"])
        self.assertEqual(cols["score"]["role"], "score")
        self.assertFalse(cols["score"]["calculable"])

    def test_repeated_nondecreasing_readings_are_cumulative_candidate(self) -> None:
        info = table(
            "Reading",
            [column("device_id", "int", distinct_count=8), column("day", "date"), column("hits", "bigint")],
            row_count=30,
        )
        facts = collect_facts(info, [], cumulative_columns={"hits"})
        result = judge(facts)
        columns = derive_columns(result, facts)
        self.assertEqual(result["temporal_kind"], "cumulative_candidate")
        self.assertFalse(columns["hits"]["over_time"])
        self.assertTrue(any(c["code"] == "cumulative_candidate" for c in result["conflicts"]))

    def test_increasing_independent_dispatches_are_not_cumulative(self) -> None:
        info = table(
            "Dispatch",
            [
                column("dispatch_id", "int"),
                column("shipped_on", "date"),
                column("quantity", "int", distinct_count=30, negative=False, running=False),
            ],
            primary_key=("dispatch_id",),
            row_count=30,
        )
        facts = collect_facts(info, [], cumulative_columns=set())
        result = judge(facts)
        self.assertNotEqual(result["temporal_kind"], "cumulative_candidate")
        self.assertEqual(result["kind"], "event")

    def test_keyed_day_keeps_date_role_but_is_not_sure_without_meaning(self) -> None:
        info = table(
            "Observation",
            [column("sensor_id", "int"), column("day", "date"), column("value", "decimal")],
            unique_keys=[("sensor_id", "day")],
        )
        facts = collect_facts(info, [])
        result = judge(facts)
        columns = derive_columns(result, facts)
        self.assertTrue(columns["day"]["key_member"])
        self.assertEqual(columns["day"]["role"], "date")
        self.assertIsNone(result["usual_date"])
        self.assertIsNotNone(result["named_date"])
        self.assertFalse(result["named_date"]["sure"])

    def test_confirmed_observation_date_becomes_usual_date(self) -> None:
        info = table(
            "Observation",
            [column("sensor_id", "int"), column("day", "date"), column("value", "decimal")],
        )
        facts = collect_facts(info, [])
        result = judge(facts, decision={"kind": "event", "usual_date": "day", "state": "confirmed"})
        self.assertEqual(result["usual_date"], "day")
        self.assertTrue(result["named_date"]["sure"])

    def test_order_date_beats_shipping_date_only_when_order_relation_is_evidenced(self) -> None:
        info = table("Orders", [column("order_date", "date"), column("shipped_date", "date")],
                     comment="Orders recorded by order date; shipped date records dispatch")
        facts = collect_facts(info, [])
        result = judge(facts)
        self.assertEqual(result["usual_date"], "order_date")
        self.assertTrue(result["named_date"]["sure"])

    def test_only_change_date_is_named_but_not_usual(self) -> None:
        info = table("Ledger", [column("last_update", "datetime")])
        result = judge(collect_facts(info, []))
        self.assertIsNone(result["usual_date"])
        self.assertEqual(result["named_date"]["column"], "last_update")
        self.assertFalse(result["named_date"]["sure"])

    def test_constant_or_latest_record_change_date_cannot_replace_event_date(self) -> None:
        info = table(
            "Orders",
            [
                column("order_date", "date", distinct_count=30, max_value="2026-10-01"),
                column("sync_time", "datetime", distinct_count=1, max_value="2026-12-01"),
            ],
            row_count=30,
        )
        result = judge(collect_facts(info, []))
        self.assertEqual(result["usual_date"], "order_date")

    def test_equal_dates_remain_ambiguous_and_both_are_named(self) -> None:
        info = table("Records", [column("created_on", "date"), column("effective_on", "date")])
        result = judge(collect_facts(info, []))
        self.assertIsNone(result["usual_date"])
        self.assertEqual(result["named_date"]["columns"], ["created_on", "effective_on"])
        self.assertTrue(any(c["code"] == "ambiguous_usual_date" for c in result["conflicts"]))

    def test_month_without_year_is_not_usual_date(self) -> None:
        info = table("MonthlyResults", [column("month", "varchar", date_form="month")])
        result = judge(collect_facts(info, []))
        self.assertIsNone(result["usual_date"])
        self.assertFalse(result["named_date"]["sure"])

    def test_description_free_table_does_not_guess_sole_date(self) -> None:
        info = table("Dispatch", [column("shipped_on", "date")], primary_key=("id",))
        result = judge(collect_facts(info, []))
        self.assertIsNone(result["usual_date"])
        self.assertFalse(result["named_date"]["sure"])

    def test_person_birth_date_is_never_usual_date(self) -> None:
        info = table("Resident", [column("resident_id", "int"), column("birth_date", "date")],
                     primary_key=("resident_id",))
        facts = collect_facts(info, [], birth_columns={"birth_date"})
        result = judge(facts)
        self.assertIsNone(result["usual_date"])
        self.assertEqual(result["named_date"]["column"], "birth_date")
        self.assertFalse(result["named_date"]["sure"])

    def test_opaque_unique_code_and_declared_fk_are_link_evidence(self) -> None:
        parcel = table("Parcel", [column("code", "varchar", looks="code"), column("label")], unique_keys=[("code",)])
        edge = JoinEdge(
            rel_id="r",
            from_schema="dbo",
            from_table="Movement",
            from_cols=("parcel_code",),
            to_schema="dbo",
            to_table="Parcel",
            to_cols=("code",),
            cardinality="many_to_one",
            trust_level="declared",
            status_text="declared",
        )
        facts = collect_facts(parcel, [edge])
        result = judge(facts)
        self.assertIn("code", result["grain_columns"])
        self.assertEqual(facts["incoming"]["checked"], 1)
        self.assertIsNone(facts["incoming"]["complete"])

    def test_missing_links_report_null_coverage(self) -> None:
        parent = table("Parcel", [column("code", "int", distinct_count=10)], unique_keys=[("code",)])
        facts = collect_facts(parent, None)
        self.assertIsNone(facts["incoming"]["checked"])
        self.assertIsNone(facts["incoming"]["total"])
        self.assertIsNone(facts["incoming"]["complete"])

    def test_two_foreign_keys_and_tuple_key_support_link_table(self) -> None:
        info = table(
            "Membership",
            [column("member_id", "int"), column("club_id", "int"), column("since", "date")],
            primary_key=("member_id", "club_id"),
        )
        edges = [
            JoinEdge(
                rel_id="m", from_schema="dbo", from_table="Membership", from_cols=("member_id",),
                to_schema="dbo", to_table="Member", to_cols=("id",), cardinality="many_to_one",
                trust_level="declared", status_text="declared",
            ),
            JoinEdge(
                rel_id="c", from_schema="dbo", from_table="Membership", from_cols=("club_id",),
                to_schema="dbo", to_table="Club", to_cols=("id",), cardinality="many_to_one",
                trust_level="declared", status_text="declared",
            ),
        ]
        result = judge(collect_facts(info, edges))
        self.assertEqual(result["kind"], "link_table")

    def test_event_with_two_foreign_keys_is_not_forced_into_bridge(self) -> None:
        info = table(
            "Membership",
            [column("id", "int"), column("member_id", "int"), column("club_id", "int"), column("since", "date")],
            primary_key=("id",),
        )
        edges = [
            JoinEdge(
                rel_id="m", from_schema="dbo", from_table="Membership", from_cols=("member_id",),
                to_schema="dbo", to_table="Member", to_cols=("id",), cardinality="many_to_one",
                trust_level="declared", status_text="declared",
            ),
            JoinEdge(
                rel_id="c", from_schema="dbo", from_table="Membership", from_cols=("club_id",),
                to_schema="dbo", to_table="Club", to_cols=("id",), cardinality="many_to_one",
                trust_level="declared", status_text="declared",
            ),
        ]
        result = judge(collect_facts(info, edges))
        self.assertEqual(result["kind"], "event")

    def test_numeric_text_failures_are_visible_and_never_sum(self) -> None:
        info = table(
            "Amounts",
            [column("amount_text", "varchar", looks="number_text", bad_values=3, type_inference_shares={"number": 0.9994})],
        )
        facts = collect_facts(info, [])
        result = judge(facts)
        column_result = derive_columns(result, facts)["amount_text"]
        self.assertEqual(column_result["bad_values"], 3)
        self.assertFalse(column_result["calculable"])
        self.assertTrue(any(c["code"] == "unparsed_numeric_text" for c in result["conflicts"]))

    def test_fully_parsed_quantity_still_needs_semantics(self) -> None:
        info = table("Measurements", [column("value", "decimal", looks="number_text", bad_values=0)])
        facts = collect_facts(info, [])
        value = derive_columns(judge(facts), facts)["value"]
        self.assertFalse(value["over_things"])

    def test_yes_does_not_override_mixed_currency_or_unresolved_role(self) -> None:
        info = table(
            "RateCard",
            [column("price", "decimal", comment="price"), column("units", "int", comment="units"), column("currency", "varchar")],
            row_count=20,
        )
        facts = collect_facts(info, [])
        result = judge(facts, decision={"products": ["price", "units"], "currency_compatible": False, "state": "confirmed"})
        values = derive_columns(result, facts)
        self.assertFalse(values["price"]["calculable"])
        self.assertFalse(values["units"]["calculable"])
        self.assertTrue(any(c["code"] == "admin_vs_currency" for c in result["conflicts"]))

    def test_product_uses_judged_price_and_quantity_roles(self) -> None:
        service = ConfigService()
        settings = Settings.read(service)
        info = table(
            "RateCard",
            [
                column("id", "int"),
                column("unit_price", "money", distinct_count=25, bad_values=0),
                column("units", "int", distinct_count=12, negative=False, running=False, bad_values=0),
            ],
            primary_key=("id",),
            row_count=30,
        )
        facts = collect_facts(
            info,
            [],
            settings=settings,
            min_value_check_rows=int(service.load().get("auto_build.min_value_check_rows")),
        )
        info.table_facts = facts
        info.table_judgment = judge(facts, settings=settings)
        usable = {("RateCard", c.name): c for c in info.columns}
        self.assertEqual(_products("RateCard", info, usable, settings, ()), [("unit_price", "units")])

    def test_ai_suggestion_only_raises_protection_never_opens(self) -> None:
        info = table("Mystery", [column("email"), column("note")], row_count=20)
        facts = collect_facts(info, [], value_kinds={"email": {"mail"}})
        result = judge(facts, suggestion={"kind": "thing", "protect": ["note"]})
        self.assertEqual(result["origin"], "ai")
        self.assertEqual(result["state"], "doubtful")
        self.assertIn("email", result["protect_columns"])
        self.assertIn("note", result["protect_columns"])


class FastSkeletonTest(unittest.TestCase):
    def test_the_short_way_for_ascii_gives_what_the_walk_gives(self) -> None:
        texts = ["", " ", "a  b", "A b\tc\nD", "x_Y-z.9", "".join(map(chr, range(128))), "Mission San Jose High"]
        for text in texts + [chr(code) for code in range(128)]:
            walked: list[tuple[str, bool, int, int]] = []
            for index, char in enumerate(text):
                for item, trailing in km._skeleton_char(char, False):
                    if item == " " and walked and walked[-1][0] == " ":
                        walked[-1] = (*walked[-1][:3], index + 1)
                        continue
                    walked.append((item, trailing, index, index + 1))
            chars, flags, starts, stops = km._skeleton(text, False)
            self.assertEqual(list(zip(chars, flags, starts, stops)), walked, repr(text))


if __name__ == "__main__":
    unittest.main()
