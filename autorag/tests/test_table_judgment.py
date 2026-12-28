from __future__ import annotations

import unittest

from autorag.engine.discovery import ColumnInfo, TableInfo
from autorag.engine.config import ConfigService
from autorag.engine.generated_measures import Settings, _products
from autorag.engine import knowledge_model as km
from autorag.engine.join_evidence import JoinEdge
from autorag.engine import generated_measures as gm
from autorag.engine.table_judgment import collect_facts, derive_columns, judge
from autorag.engine import knowledge_build as kb
from autorag.tests import test_app3_rights as tr
from autorag.tests import test_run_measures as trm

setUpModule = tr.setUpModule  # noqa: N816 - the same socket guard as the G4 engine tests
tearDownModule = tr.tearDownModule  # noqa: N816


def column(name: str, kind: str = "varchar", **kwargs: object) -> ColumnInfo:
    return ColumnInfo(name=name, type_name=kind, nullable=True, ordinal=0, **kwargs)


def table(name: str, columns: list[ColumnInfo], **kwargs: object) -> TableInfo:
    return TableInfo(schema_name="dbo", name=name, columns=columns, **kwargs)


class TableJudgmentTests(unittest.TestCase):
    def test_readable_text_key_keeps_id_role_and_gets_separate_measured_fact(self) -> None:
        info = table(
            "ProductKinds",
            [column("product_line", "varchar", distinct_count=3, max_length=18, checked=True)],
            primary_key=("product_line",),
            row_count=40,
        )
        facts = collect_facts(info, [])
        judged = judge(facts)
        projected = derive_columns(judged, facts)
        self.assertEqual(projected["product_line"]["role"], gm.R_ID)
        self.assertTrue(projected["product_line"]["readable_key"])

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
        self.assertEqual(result["usual_date"], "day")  # one date only: it is the date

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

    def test_only_change_date_is_the_usual_date(self) -> None:
        info = table("Ledger", [column("last_update", "datetime")])
        result = judge(collect_facts(info, []))
        self.assertEqual(result["usual_date"], "last_update")
        self.assertEqual(result["named_date"]["column"], "last_update")
        self.assertTrue(result["named_date"]["sure"])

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
        self.assertEqual(result["usual_date"], "shipped_on")
        self.assertTrue(result["named_date"]["sure"])

    def test_person_birth_date_is_never_usual_date(self) -> None:
        info = table("Resident", [column("resident_id", "int"), column("birth_date", "date")],
                     primary_key=("resident_id",))
        facts = collect_facts(info, [], birth_columns={"birth_date"})
        result = judge(facts)
        self.assertIsNone(result["usual_date"])
        self.assertIsNone(result["named_date"]["column"])  # a birth date is never offered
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


_PEOPLE = ["Anna Ahrens", "Bernd Brandt", "Clara Celik", "Dirk Dorn", "Elif Engel", "Farid Fuchs", "Greta Graf", "Hamza Haas",
           "Ines Iver", "Jonas Jung", "Karim Kaya", "Lena Lang", "Mona Moser", "Nils Nagel", "Olga Otte", "Pavel Pohl",
           "Rosa Roth", "Sven Sommer", "Tara Thiel", "Uwe Ulrich"]


def _made(case: unittest.TestCase, tables: list) -> tuple:
    """A real SQLite file through the real scan, judgement and Build."""
    world, _auth = trm._shaped(case, tables)  # noqa: SLF001
    build = world.model()
    entries = {e.id: e for e in build.entries}
    snapshot = kb.read_structure(world.store, world.store.active_generation(), trm.SRC)
    return world, entries, {t.name: t for t in snapshot.tables}


def _ready(entry: object) -> set:
    return {op for op, ready in entry.operations if ready}


def _columns(info: object) -> dict:
    return {c.name: c for c in info.columns}


class MeasuredOnRealFilesTest(unittest.TestCase):
    def test_b_person_table_defaults_to_protected_except_positive_measured_roles(self) -> None:
        rows = [(i + 1, p.split()[0], p.split()[1], f"mail{i}@example.org", f"user{i}",
                 20 + i % 40, i % 3, 100 + i, f"2026-03-{i % 28 + 1:02d}",
                 ("Kiel", "Bonn")[i % 2], ("active", "inactive")[i % 2],
                 ("sales", "lab")[i % 2], ("junior", "senior")[i % 2],
                 1 + i % 5, 10 + i, 2 + i % 4, i % 2, "memo", ("DE", "US")[i % 2], ("north", "south")[i % 2],
                 ("team_a", "team_b")[i % 2], 2 + i, 4 + i, f"2020-03-{i % 28 + 1:02d}")
                for i, p in enumerate(_PEOPLE)]
        _w, _entries, tables = _made(self, [(
            "CREATE TABLE resident (id INTEGER PRIMARY KEY, first_name TEXT, last_name TEXT, email TEXT, account TEXT, "
            "age INTEGER, dependents INTEGER, salary INTEGER, joined_on DATE, city TEXT, status TEXT, department TEXT, "
            "level TEXT, visits INTEGER, payment_amount INTEGER, units INTEGER, is_active INTEGER, comment TEXT, "
            "country TEXT, region TEXT, team TEXT, order_count INTEGER, call_count INTEGER, hire_date DATE)",
            "resident", rows)])
        info = tables["resident"]
        self.assertEqual(info.table_judgment["kind"], "persons")
        protected = set(info.table_judgment["protect_columns"])
        self.assertTrue({"first_name", "last_name", "email", "account", "age", "comment"} <= protected,
                        protected)
        self.assertTrue({"id", "joined_on", "city", "status", "department", "level", "visits", "payment_amount", "units",
                         "country", "region", "team", "order_count", "call_count", "hire_date", "is_active"}.isdisjoint(protected),
                        protected)

    def test_b_person_evidence_never_gets_cleared_by_name_or_crowd_flags(self) -> None:
        rows = [(i + 1, p.split()[0], p.split()[1], ("sales", "lab")[i % 2], ("A", "B")[i % 2], f"staff{i}")
                for i, p in enumerate(_PEOPLE)]
        _w, _entries, tables = _made(self, [(
            "CREATE TABLE employee (id INTEGER PRIMARY KEY, first_name TEXT, last_name TEXT, department TEXT, "
            "plain_label TEXT, user_name TEXT)", "employee", rows)])
        protected = set(tables["employee"].table_judgment["protect_columns"])
        self.assertIn("user_name", protected)
        self.assertNotIn("plain_label", protected)  # two values shared by many: a group, not one person
        forced_kind = judge(tables["employee"].table_facts, decision={"kind": "event", "state": "confirmed"})
        self.assertIn("user_name", forced_kind["protect_columns"])

    def test_b_person_account_and_web_identity_columns_stay_protected(self) -> None:
        rows = [(i + 1, p.split()[0], p.split()[1], p.split()[0], p.split()[1], p.split()[1], p.split()[0], p.split()[0], p,
                 f"u{i}", f"h{i}", f"l{i}", f"p{i}", f"mail{i}@example.org",
                 f"https://people.example/{i}", f"https://people.example/{i}/home")
                for i, p in enumerate(_PEOPLE)]
        _w, _entries, tables = _made(self, [(
            "CREATE TABLE resident (id INTEGER PRIMARY KEY, first_name TEXT, last_name TEXT, middle_name TEXT, "
            "maiden_name TEXT, surname TEXT, forename TEXT, given_name TEXT, contact_name TEXT, account TEXT, handle TEXT, login TEXT, "
            "profile TEXT, email TEXT, personal_website TEXT, homepage TEXT)", "resident", rows)])
        protected = set(tables["resident"].table_judgment["protect_columns"])
        self.assertTrue({"first_name", "last_name", "middle_name", "maiden_name", "surname", "forename", "given_name", "contact_name",
                         "account", "handle", "login", "profile", "email", "personal_website", "homepage"} <= protected,
                        protected)

    def test_b_copied_person_names_are_protected_in_other_tables(self) -> None:
        people = [(i + 1, p.split()[0], p.split()[1]) for i, p in enumerate(_PEOPLE)]
        copied = [(i + 1, p) for i, p in enumerate(_PEOPLE)]
        _w, _entries, tables = _made(self, [
            ("CREATE TABLE resident (id INTEGER PRIMARY KEY, first_name TEXT, last_name TEXT)", "resident", people),
            ("CREATE TABLE request (id INTEGER PRIMARY KEY, requested_by TEXT)", "request", copied),
        ])
        self.assertIn("requested_by", tables["request"].table_judgment["protect_columns"])

    def test_b_accounts_stand_ins_sentences_and_rare_days_are_protected_without_a_person_shape(self) -> None:
        people = [(i + 1, p.split()[0], p.split()[1], f"19{50 + i}-03-11") for i, p in enumerate(_PEOPLE)]
        handles = [(f"M{i:03d}", f"qu{chr(97 + i % 26)}{chr(97 + i // 26)}zo", f"FX-{i:04d}", ("news", "mail")[i % 2])
                   for i in range(1, 21)]
        logs = [(i, None if i % 10 == 0 else 1 + i % 20, f"gone{chr(97 + i % 26)}{chr(97 + i // 26)}" if i % 10 == 0 else None,
                 " ".join(("the", "gate", "was", "left", "open", f"x{i}")) if i % 3 == 0 else None,
                 f"2026-03-{i % 28 + 1:02d}" if i % 25 == 0 else None) for i in range(1, 401)]
        _w, _e, tables = _made(self, [
            ("CREATE TABLE member (member_ref TEXT PRIMARY KEY, first_name TEXT, last_name TEXT, born_on DATE)", "member",
             [(f"M{i:03d}", a, b, d) for i, a, b, d in people]),
            ("CREATE TABLE presence (member_ref TEXT PRIMARY KEY, board_tag TEXT, part_number TEXT, follow_kind TEXT)",
             "presence", handles),
            ("CREATE TABLE visit (id INTEGER PRIMARY KEY, member_id INTEGER REFERENCES member(member_ref), written_as TEXT, "
             "jotting TEXT, gone_on DATE)", "visit", logs)])
        self.assertIn("board_tag", tables["presence"].table_judgment["protect_columns"])
        self.assertNotIn("follow_kind", tables["presence"].table_judgment["protect_columns"])
        self.assertTrue({"written_as", "jotting", "gone_on"} <= set(tables["visit"].table_judgment["protect_columns"]))

    def test_c_running_total_by_the_date_of_the_parent_and_a_quantity_without_unit_wait(self) -> None:
        meetings = [(i, f"2026-{1 + i // 28:02d}-{1 + i % 28:02d}") for i in range(1, 41)]
        tally = [(i + 1, 1 + i // 10, 1 + i % 10, (1 + i // 10) * (1 + i % 10 % 3)) for i in range(400)]
        mix = [(i, ("clay", "ash", "flint")[i % 3], 1 + i % 7, 2 + i % 5) for i in range(1, 41)]
        _w, entries, tables = _made(self, [
            ("CREATE TABLE meeting (meeting_no INTEGER PRIMARY KEY, held_on DATE)", "meeting", meetings),
            ("CREATE TABLE member (member_no INTEGER PRIMARY KEY, label TEXT)", "member",
             [(i, f"seat{i}") for i in range(1, 11)]),
            ("CREATE TABLE tally (id INTEGER PRIMARY KEY, meeting_no INTEGER REFERENCES meeting(meeting_no), "
             "member_no INTEGER REFERENCES member(member_no), attendance INTEGER)", "tally", tally),
            ("CREATE TABLE mix (id INTEGER PRIMARY KEY, stuff TEXT, clay_volume INTEGER, volume_ml INTEGER)", "mix", mix)])
        self.assertTrue(_columns(tables["tally"])["attendance"].cumulative)
        self.assertNotIn("sum", _ready(entries["tally.attendance"]))
        self.assertNotIn("sum", _ready(entries["mix.clay_volume"]))
        self.assertIn("sum", _ready(entries["mix.volume_ml"]))

    def test_b_person5_own_evidence_protects_and_the_table_alone_does_not(self) -> None:
        words = [f"{chr(97 + i % 26)}{chr(97 + i // 26)}row" for i in range(60)]
        said = " ".join(("the", "gate", "stood", "wide", "open"))
        people = [(100 + i, f"m{i}@example.org", f"19{40 + i % 50}-03-1{i % 9}", ("oak", "elm")[i % 2], ("QX", "ZP")[i % 2],
                   1 + i % 5, "2026-01-02 10:00:00" if i == 7 else "") for i in range(60)]
        _w, _e, tables = _made(self, [
            ("CREATE TABLE keeper (keeper_ref INTEGER, contact_email TEXT, born_on DATE, craft_line TEXT, kiln_code TEXT, "
             "age_class INTEGER, gone_at TEXT)", "keeper", people),
            ("CREATE TABLE board (keeper_ref INTEGER, board_tag TEXT)", "board", [(100 + i, w) for i, w in enumerate(words)]),
            ("CREATE TABLE note (id INTEGER, jotting TEXT)", "note",
             [(i, f"{said} {words[i % 18]}" if i % 2 else "") for i in range(60)])])
        protected = set(tables["keeper"].table_judgment["protect_columns"])
        self.assertTrue({"contact_email", "born_on", "gone_at"} <= protected, protected)
        self.assertTrue({"craft_line", "kiln_code", "age_class"}.isdisjoint(protected), protected)
        self.assertIn("board_tag", tables["board"].table_judgment["protect_columns"])
        self.assertIn("jotting", tables["note"].table_judgment["protect_columns"])

    def test_c_person5_restarting_totals_and_a_one_word_unit_column_wait(self) -> None:
        ladder = [(i + 1, 1 + i // 30, (i % 30 + 1) * 3) for i in range(300)]
        issue = [(i, 5 + i % 9, ("g", "ml", "m")[i % 3]) for i in range(1, 61)]
        _w, entries, _t = _made(self, [
            ("CREATE TABLE ladder (step_no INTEGER, rider_ref INTEGER, hours_total INTEGER)", "ladder", ladder),
            ("CREATE TABLE issue (line_no INTEGER PRIMARY KEY, issued_amount INTEGER, issueunit TEXT)", "issue", issue)])
        self.assertNotIn("sum", _ready(entries["ladder.hours_total"]))
        self.assertNotIn("sum", _ready(entries["issue.issued_amount"]))

    def test_a_only_repeating_short_values_are_a_sure_group(self) -> None:
        rows = [(i, f"A long story number {i} about how this thing was found, repaired and sent back to the owner again",
                 f"https://example.org/{i}", f"big box {i}", ("red", "blue")[i % 2]) for i in range(1, 41)]
        _w, _e, tables = _made(self, [("CREATE TABLE part (id INTEGER PRIMARY KEY, story TEXT, address TEXT, label TEXT, "
                                       "colour TEXT)", "part", rows)])
        found = _columns(tables["part"])
        self.assertEqual([found[c].unclear for c in ("story", "address", "label", "colour")],
                         ["values", "values", "varied", ""])

    def test_b_facts_about_one_person_are_protected_and_membership_stays_open(self) -> None:
        rows = [(i + 1, p.split()[0], p.split()[1], f"{1950 + i}-03-1{i % 9}", None if i % 2 else f"20{10 + i}-01-01",
                 ("Kiel", "Bonn")[i % 2], ("ace", "bo")[i % 2], f"u{i}x", ("sales", "lab")[i % 2])
                for i, p in enumerate(_PEOPLE)]
        _w, _e, tables = _made(self, [("CREATE TABLE resident (id INTEGER PRIMARY KEY, first_name TEXT, last_name TEXT, "
                                       "birth_date DATE, death_date DATE, birth_place TEXT, nickname TEXT, account TEXT, "
                                       "department TEXT)", "resident", rows)])
        protected = set(tables["resident"].table_judgment["protect_columns"])
        self.assertTrue({"first_name", "last_name", "birth_date", "death_date", "birth_place", "nickname", "account"} <= protected,
                        protected)
        self.assertNotIn("department", protected)
        reasons = tables["resident"].table_judgment["protection_reasons"]
        self.assertTrue(reasons["birth_date"])
        self.assertTrue(reasons["first_name"])

    def test_b_a_firm_with_one_contact_is_not_people(self) -> None:
        rows = [(i + 1, f"Firm {i} Ltd", p, f"+49 30 55{i:05d}") for i, p in enumerate(_PEOPLE)]
        _w, _e, tables = _made(self, [("CREATE TABLE carriers (id INTEGER PRIMARY KEY, company_name TEXT, contact_name TEXT, "
                                       "phone TEXT)", "carriers", rows)])
        self.assertNotEqual(tables["carriers"].table_judgment["kind"], "persons")

    def test_c_running_total_and_per_piece_have_no_ready_sum(self) -> None:
        meters = [(m, f"2026-03-{d:02d}", 100 * m + 7 * d) for m in range(1, 5) for d in range(1, 11)]
        goods = [(i, f"good{i}", 3 + i % 7, 10 + i % 5) for i in range(1, 21)]
        _w, entries, tables = _made(self, [
            ("CREATE TABLE reading (meter INTEGER, day DATE, total_volume INTEGER, PRIMARY KEY (meter, day))", "reading", meters),
            ("CREATE TABLE goods (id INTEGER PRIMARY KEY, label TEXT, cost INTEGER, weight INTEGER)", "goods", goods)])
        self.assertTrue(_columns(tables["reading"])["total_volume"].cumulative)
        for subject in ("reading.total_volume", "goods.cost", "goods.weight"):
            with self.subTest(subject=subject):
                self.assertNotIn("sum", _ready(entries[subject]))

    def test_c_amount_with_row_varying_unit_has_no_ready_sum(self) -> None:
        rows = [(i, i * 3, ("kg", "lb")[i % 2]) for i in range(1, 41)]
        world, entries, _tables = _made(self, [(
            "CREATE TABLE shipment (id INTEGER PRIMARY KEY, amount INTEGER, amount_unit TEXT)", "shipment", rows)])
        self.assertNotIn("sum", _ready(entries["shipment.amount"]))
        proposal = next(p for p in world.model().proposals if p.subject == "shipment.amount")
        self.assertNotEqual(proposal.certainty, "clear")

    def test_c_a_state_is_added_over_things_and_over_days_only_for_one_day(self) -> None:
        shelf = [(i, f"2026-0{1 + i % 6}-10", i + 3, 2) for i in range(1, 21)]
        daily = [(p, f"2026-03-0{d}", (p * 7 + d * 5) % 11 + 1) for p in range(1, 11) for d in range(1, 4)]
        world, entries, _t = _made(self, [
            ("CREATE TABLE shelf (id INTEGER PRIMARY KEY, last_changed DATE, parts_in_stock INTEGER, fill_rate INTEGER)",
             "shelf", shelf),
            ("CREATE TABLE count_sheet (part INTEGER, count_date DATE, stock_level INTEGER, PRIMARY KEY (part, count_date))",
             "count_sheet", daily)])
        self.assertIn("sum", _ready(entries["shelf.parts_in_stock"]))
        self.assertNotIn("sum", _ready(entries["shelf.fill_rate"]))
        self.assertEqual(entries["count_sheet.stock_level"].holds, "daily")
        self.assertIn("sum", _ready(entries["count_sheet.stock_level"]))
        auth = tr._auth(self)  # noqa: SLF001
        auth.grant_resource("analyst", [trm.SRC])
        engine = world.engine(auth)
        result = engine.calculate({"operation": "sum", "column": "count_sheet.stock_level", "filters": [], "split": [],
                                   "year": 0, "month": 0, "top": 0, "per": ""}, "ann")
        self.assertEqual([float(v) for _, v in result.rows],
                         [float(world.sql("SELECT SUM(stock_level) FROM count_sheet WHERE count_date='2026-03-03'"))])

    def test_c_rows_that_may_be_a_history_wait_for_the_admin(self) -> None:
        made = [(i, f"2026-03-{1 + i % 5:02d}", i % 7 + 1) for i in range(1, 41)]
        monthly = [(i, f"2026-{1 + i % 5:02d}", i % 7 + 1) for i in range(1, 41)]
        _w, entries, _t = _made(self, [
            ("CREATE TABLE snap (id INTEGER PRIMARY KEY, created_at DATE, stock_level INTEGER)", "snap", made),
            ("CREATE TABLE closing (id INTEGER PRIMARY KEY, month TEXT, stock_level INTEGER)", "closing", monthly)])
        for subject in ("snap.stock_level", "closing.stock_level"):
            with self.subTest(subject=subject):
                self.assertNotIn("sum", _ready(entries[subject]))

    def test_c_a_discount_that_is_not_applied_is_said_on_the_product(self) -> None:
        whole = [(i, i % 9 + 1, i % 40 + 5, 0 if i % 3 else 15) for i in range(1, 41)]
        parts = [(i, i % 9 + 1, i % 40 + 5, 0 if i % 3 else 0.15) for i in range(1, 41)]
        _w, entries, _t = _made(self, [
            ("CREATE TABLE a_line (id INTEGER PRIMARY KEY, quantity INTEGER, price INTEGER, rebate_percent INTEGER)", "a_line", whole),
            ("CREATE TABLE b_line (id INTEGER PRIMARY KEY, quantity INTEGER, price INTEGER, discount INTEGER)", "b_line", parts)])
        self.assertIn("Is it already taken off?", entries["a_line.price*quantity"].meaning)
        self.assertNotIn("Is it already taken off?", entries["b_line.price*quantity"].meaning)
        self.assertIn("discount", [c for c, _ in entries["b_line.price*quantity"].parts])

    def test_d_the_date_it_happened_and_a_day_stored_as_a_number(self) -> None:
        rows = [(i, f"2026-03-{i % 20 + 1:02d}", f"2026-04-{i % 20 + 1:02d}", f"2026-05-{i % 20 + 1:02d}") for i in range(1, 41)]
        days = [(i, 20260301 + i % 20) for i in range(1, 41)]
        _w, _e, tables = _made(self, [
            ("CREATE TABLE visit (id INTEGER PRIMARY KEY, seen_on DATE, entered_on DATE, ended_on DATE)", "visit", rows),
            ("CREATE TABLE run (id INTEGER PRIMARY KEY, happened INTEGER)", "run", days)])
        self.assertEqual(tables["visit"].table_judgment["usual_date"], "seen_on")
        self.assertEqual(_columns(tables["run"])["happened"].looks, "date_number")
        self.assertEqual(tables["run"].table_judgment["named_date"]["column"], "happened")

    def test_d_single_event_date_is_usual_and_validity_or_price_list_date_is_not(self) -> None:
        _w, _e, tables = _made(self, [
            ("CREATE TABLE admission (id INTEGER PRIMARY KEY, admitted_on DATE)", "admission",
             [(i, f"2026-03-{i:02d}") for i in range(1, 21)]),
            ("CREATE TABLE permit (id INTEGER PRIMARY KEY, valid_until DATE)", "permit",
             [(i, f"2027-03-{i:02d}") for i in range(1, 21)]),
            ("CREATE TABLE price_list (id INTEGER PRIMARY KEY, price_list_date DATE)", "price_list",
             [(i, f"2026-03-{i:02d}") for i in range(1, 21)]),
            ("CREATE TABLE annual_report (id INTEGER PRIMARY KEY, year INTEGER)", "annual_report",
             [(i, 2000 + i) for i in range(1, 21)]),
        ])
        self.assertEqual(tables["admission"].table_judgment["usual_date"], "admitted_on")
        for name in ("permit", "price_list"):
            self.assertIsNone(tables[name].table_judgment["usual_date"], name)
        self.assertEqual(tables["annual_report"].table_judgment["usual_date"], "year")

    def test_d_date_roles_follow_start_end_and_filled_row_evidence(self) -> None:
        _w, _e, tables = _made(self, [
            ("CREATE TABLE booking (id INTEGER PRIMARY KEY, starts_on DATE, ends_on DATE)", "booking",
             [(i, f"2026-01-{i:02d}", f"2026-02-{i:02d}") for i in range(1, 21)]),
            ("CREATE TABLE logbook (id INTEGER PRIMARY KEY, happened_on DATE, entered_on DATE)", "logbook",
             [(i, f"2026-01-{i:02d}", f"2026-02-{i:02d}") for i in range(1, 21)]),
            ("CREATE TABLE checkin (id INTEGER PRIMARY KEY, checked_on DATE, verified_on DATE)", "checkin",
             [(i, f"2026-01-{i:02d}", None if i % 2 else f"2026-02-{i:02d}") for i in range(1, 21)]),
        ])
        self.assertEqual(tables["booking"].table_judgment["usual_date"], "starts_on")
        self.assertEqual(tables["logbook"].table_judgment["usual_date"], "happened_on")
        self.assertEqual(tables["checkin"].table_judgment["usual_date"], "checked_on")


if __name__ == "__main__":
    unittest.main()
