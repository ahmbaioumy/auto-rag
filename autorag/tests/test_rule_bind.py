"""Hand-checked binding examples for two unrelated invented topic domains."""
from __future__ import annotations

import unittest
import json
from types import SimpleNamespace

from autorag.engine.rule_bind import (
    _column_candidates,
    _conflicts,
    _holes,
    _table_candidates,
    bind_rule,
)
from autorag.engine.rule_contract import RuleHole, make_unit


def _package(table_id: str, schema: str, table_name: str):
    return SimpleNamespace(
        payload=SimpleNamespace(
            table=SimpleNamespace(id=table_id, name=table_name,
                                  locator=SimpleNamespace(selector=schema), native_key=None)
        )
    )


def _binding_facts(*, privacy: str = "public"):
    package = SimpleNamespace(
        package_id="package-depot",
        content_fingerprint="fingerprint-depot",
        payload_kind="TABLE",
        payload=SimpleNamespace(
            table=SimpleNamespace(id="table-depot", name="Charges", native_key=None,
                                  locator=SimpleNamespace(selector="dbo")),
            columns=(SimpleNamespace(resource=SimpleNamespace(id="source-charge", name="ChargeAmount"),
                                     privacy=privacy),),
        ),
    )
    group = SimpleNamespace(
        id="group-depot", revision=1, content_hash="group-hash", dependencies=(),
        decision=SimpleNamespace(state="approved"),
        members=(SimpleNamespace(table_id="table-depot", state="approved"),),
        mappings=(SimpleNamespace(table_id="table-depot", source_column_id="source-charge",
                                  canonical_column_id="canonical-charge",
                                  decision=SimpleNamespace(state="approved")),),
        columns=(SimpleNamespace(id="canonical-charge", name="ChargeAmount", aliases=(),
                                 decision=SimpleNamespace(state="approved")),),
    )
    return group, package


class RuleBindInventedTopics(unittest.TestCase):
    def test_eighty_distinct_depot_and_library_name_cases(self):
        depot = ("DepotCharges",)
        library_columns = {"fine-total": (("fine-total", "FineAmount"),)}
        depot_cases = tuple("DepotCharges" + suffix for suffix in (
            "Old", "Archive", "History", "Daily", "Monthly", "Current", "Backup", "Copy", "Stage", "Raw",
            "2024", "2025", "East", "West", "North", "South", "Closed", "Open", "Legacy", "Import",
            "Snapshot", "Detail", "Summary", "Audit", "Source", "Export", "Cache", "Temp", "Final", "New",
            "V1", "V2", "V3", "Test", "Review", "Extract", "Replica", "Mirror", "Prior", "Next"))
        library_cases = tuple(prefix + "FineAmount" for prefix in (
            "Old", "Net", "Gross", "Daily", "Monthly", "Annual", "Branch", "Member", "Overdue", "Late",
            "Waived", "Paid", "Unpaid", "Current", "Prior", "Adjusted", "Original", "Estimated", "Actual", "Total",
            "Base", "Tax", "Local", "Foreign", "Staff", "Student", "Adult", "Child", "Renewal", "Return",
            "Short", "Long", "Manual", "System", "Posted", "Pending", "Reversed", "Charged", "Collected", "Balance"))
        targets = (("depot", _package("depot", "EastDepot", depot[0]), {}),)
        self.assertEqual(len(depot_cases) + len(library_cases), 80)
        for name in depot_cases:
            result = _table_candidates(name, targets)
            self.assertEqual(tuple(item.target_id for item in result), ("depot",))
            self.assertIn("similar_name:DepotCharges", result[0].evidence)
        for name in library_cases:
            result = _column_candidates(name, library_columns)
            self.assertEqual(tuple(item.target_id for item in result), ("fine-total",))
            self.assertIn("similar_name:FineAmount", result[0].evidence)

    def test_depot_charge_table_names(self):
        """Depot topic: exact qualified names resolve; leaf collisions remain questions."""
        targets = tuple((f"depot-{schema}", _package(f"depot-{schema}", schema, "Charges"), {})
                        for schema in ("EastDepot", "WestDepot"))
        expected = (
            ("EastDepot.Charges", ("depot-EastDepot",)),
            ("WestDepot.Charges", ("depot-WestDepot",)),
            ("Charges", ("depot-EastDepot", "depot-WestDepot")),
            ("OtherDepot.Charges", ("depot-EastDepot", "depot-WestDepot")),
        )
        for _ in ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"):
            for name, ids in expected:
                self.assertEqual(tuple(item.target_id for item in _table_candidates(name, targets)), ids)

    def test_library_checkout_column_names(self):
        """Library topic: canonical aliases resolve; duplicate meanings remain questions."""
        columns = {
            "checkout-date": (("checkout-date", "LoanDate"), ("checkout-date", "DateOut")),
            "branch-code": (("branch-code", "Branch"),),
            "fine-total": (("fine-total", "FineAmount"),),
        }
        expected = (
            ("LoanDate", ("checkout-date",)),
            ("DateOut", ("checkout-date",)),
            ("Branch", ("branch-code",)),
            ("FineAmount", ("fine-total",)),
            ("BorrowerName", ()),
        )
        for _ in ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"):
            for name, ids in expected:
                self.assertEqual(tuple(item.target_id for item in _column_candidates(name, columns)), ids)

    def test_bracketed_names_match_and_other_schemas_do_not(self):
        targets = (("east", _package("east", "EastDepot", "Charges"), {}),
                   ("west", _package("west", "WestDepot", "Charges"), {}))
        self.assertEqual(tuple(item.target_id for item in _table_candidates("[EastDepot].[Charges]", targets)), ("east",))
        other_schema = _table_candidates("Archive.Charges", targets)
        self.assertEqual(tuple(item.target_id for item in other_schema), ("east", "west"))
        self.assertTrue(all(item.evidence[0].startswith("other_schema_name:") for item in other_schema))

    def test_qualification_without_retained_schema_is_a_question_candidate(self):
        targets = (("depot", _package("depot", "", "Charges"), {}),)
        result = _table_candidates("RemoteDepot.Charges", targets)
        self.assertEqual(tuple(item.target_id for item in result), ("depot",))
        self.assertEqual(result[0].evidence, ("qualified_name_schema_not_retained",))

    def test_similar_depot_table_candidates_require_review(self):
        targets = (("depot", _package("depot", "EastDepot", "DepotCharges"), {}),)
        cases = ("DepotCharge", "DepotCharg", "DepotChargesOld", "OldDepotCharges")
        for _ in ("a", "b", "c", "d", "e", "f", "g", "h", "i", "j"):
            for name in cases:
                result = _table_candidates(name, targets)
                self.assertEqual(tuple(item.target_id for item in result), ("depot",))
                self.assertIn("similar_name:DepotCharges", result[0].evidence)

    def test_similar_library_column_candidates_require_review(self):
        columns = {"fine-total": (("fine-total", "FineAmount"),)}
        cases = ("FineAmoun", "FineAm", "FineAmountDue", "Amount")
        for _ in ("a", "b", "c", "d", "e", "f", "g", "h", "i", "j"):
            for name in cases:
                result = _column_candidates(name, columns)
                self.assertEqual(tuple(item.target_id for item in result), ("fine-total",))
                self.assertIn("similar_name:FineAmount", result[0].evidence)

    def test_holes_get_place_based_kinds_and_no_frozen_values(self):
        examples = (
            ("B2", "SELECT CallDate FROM dbo.Charges WHERE CallDate >= {{cell:B2}}", "period"),
            ("B3", "SELECT Status FROM dbo.Charges WHERE Status IN ({{cell:B3}})", "code_list_value"),
            ("B4", "SELECT Amount FROM dbo.Charges WHERE Amount > {{cell:B4}}", "number_limit"),
            ("B5", "SELECT Memo FROM dbo.Charges WHERE Memo = '{{cell:B5}}'", "free_text"),
        )
        for name, evidence, kind in examples:
            unit = make_unit(id=name, kind="query", module="Depot.bas", name="LoadCharges",
                             locator=f"Depot.bas:{name}", evidence=evidence, state="unresolved",
                             holes=(RuleHole(name, "cell", f"Depot.bas:{name}"),))
            result = _holes(unit)
            self.assertEqual(result[0].kind, kind)
            self.assertIsNone(result[0].value)
            self.assertEqual(result[0].value_state, "not_captured")

    def test_cell_hole_keeps_exact_layer_binding_and_requests_answer(self):
        group, package = _binding_facts()
        unit = make_unit(id="hole-rule", kind="query", module="Depot.bas", name="LoadCharges",
                         locator="Depot.bas:36",
                         evidence="SELECT SUM(ChargeAmount) AS Total FROM dbo.Charges WHERE ChargeAmount >= {{cell:B2}}",
                         state="unresolved", holes=(RuleHole("B2", "cell", "Depot.bas:36"),))
        result = bind_rule(SimpleNamespace(bundle_id="bundle", report_revision="r1", dependencies=(),
                                           units=(unit,)), group, (package,))
        self.assertEqual(result.state, "needs_answer")
        self.assertEqual(result.units[0].tables[0].target_id, "table-depot")
        self.assertEqual(result.units[0].holes[0].kind, "number_limit")
        self.assertEqual(result.units[0].holes[0].value_state, "not_captured")

    def test_cell_hole_shows_typed_current_value_from_workbook_reader(self):
        group, package = _binding_facts()
        unit = make_unit(id="hole-rule", kind="query", module="Depot.xlsx", name="LoadCharges",
                         locator="Depot.xlsx:Charges!B2",
                         evidence="SELECT SUM(ChargeAmount) AS Total FROM dbo.Charges WHERE ChargeAmount >= {{cell:B2}}",
                         state="unresolved", holes=(RuleHole("B2", "cell", "Depot.xlsx:Charges!B2"),))
        inventory = make_unit(id="book", kind="module", module="Depot.xlsx", name="workbook_inventory",
                              locator="Depot.xlsx:workbook", evidence="inventory",
                              metadata=(("cell_values", json.dumps((("Charges", "B2", "number", "125"),))),))
        result = bind_rule(SimpleNamespace(bundle_id="bundle", report_revision="r1", dependencies=(),
                                           units=(unit, inventory)), group, (package,))
        self.assertEqual(result.units[0].holes[0].value, "125")
        self.assertEqual(result.units[0].holes[0].value_state, "today:number")

    def test_private_column_closes_binding_without_names_or_values(self):
        group, package = _binding_facts(privacy="private")
        unit = make_unit(id="private-rule", kind="query", module="Depot.bas", name="PayrollTotal",
                         locator="Depot.bas:private", evidence="SELECT SUM(ChargeAmount) AS Total FROM dbo.Charges")
        from autorag.engine.rule_bind import _group_targets, _unit_binding
        targets, columns, privacy = _group_targets(group, (package,))
        result = _unit_binding(unit, targets, columns, privacy)
        self.assertEqual(result.state, "bound_closed")
        self.assertEqual(result.tables, ())
        self.assertEqual(result.columns, ())
        self.assertEqual(result.holes, ())

    def test_conflicting_measure_calculations_are_one_question_with_both_sources(self):
        first = make_unit(id="first-rule", kind="query", module="Jan.bas", name="RunJan",
                          locator="Jan.bas:11", evidence="SELECT SUM(ChargeAmount) AS TotalCharge FROM dbo.Charges")
        second = make_unit(id="second-rule", kind="query", module="Feb.bas", name="RunFeb",
                           locator="Feb.bas:19", evidence="SELECT SUM(NetAmount) AS TotalCharge FROM dbo.Charges")
        bindings = tuple(SimpleNamespace(private=False) for _ in ("first", "second"))
        conflicts = _conflicts((first, second), bindings)
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0].measure_name, "totalcharge")
        self.assertEqual(tuple(side.locator for side in conflicts[0].sides), ("Jan.bas:11", "Feb.bas:19"))
        self.assertEqual(tuple(side.input_names for side in conflicts[0].sides), (("ChargeAmount",), ("NetAmount",)))
        self.assertEqual(tuple(side.plain_words for side in conflicts[0].sides),
                         ("sum of ChargeAmount", "sum of NetAmount"))

    def test_changed_source_evidence_invalidates_prior_binding(self):
        group, package = _binding_facts()
        first_unit = make_unit(id="source-rule", kind="query", module="Depot.bas", name="LoadCharges",
                               locator="Depot.bas:21", evidence="SELECT SUM(ChargeAmount) AS Total FROM dbo.Charges")
        first_bundle = SimpleNamespace(bundle_id="depot-report", report_revision="revision-one",
                                       dependencies=(), units=(first_unit,))
        initial = bind_rule(first_bundle, group, (package,))
        changed_unit = make_unit(id="source-rule", kind="query", module="Depot.bas", name="LoadCharges",
                                 locator="Depot.bas:21", evidence="SELECT SUM(ChargeAmount + 1) AS Total FROM dbo.Charges")
        changed_bundle = SimpleNamespace(bundle_id="depot-report", report_revision="revision-one",
                                         dependencies=(), units=(changed_unit,))
        updated = bind_rule(changed_bundle, group, (package,), prior_binding=initial)
        self.assertEqual(initial.state, "bound")
        self.assertEqual(updated.state, "needs_answer")
        self.assertEqual(updated.reason, "dependency_changed_check_again")

    def test_changed_whole_source_file_hash_invalidates_binding(self):
        group, package = _binding_facts()
        first_unit = make_unit(id="hashed-rule", kind="query", module="Depot.bas", name="LoadCharges",
                               locator="Depot.bas:21", evidence="SELECT SUM(ChargeAmount) AS Total FROM dbo.Charges",
                               metadata=(("source_file_hash", "first-file-hash"),))
        bundle = SimpleNamespace(bundle_id="depot-report", report_revision="revision-one", dependencies=(),
                                 units=(first_unit,))
        initial = bind_rule(bundle, group, (package,))
        changed_unit = make_unit(id="hashed-rule", kind="query", module="Depot.bas", name="LoadCharges",
                                 locator="Depot.bas:21", evidence=first_unit.evidence,
                                 metadata=(("source_file_hash", "second-file-hash"),))
        changed = bind_rule(SimpleNamespace(bundle_id="depot-report", report_revision="revision-one",
                                            dependencies=(), units=(changed_unit,)), group, (package,),
                            prior_binding=initial)
        self.assertEqual(changed.reason, "dependency_changed_check_again")

    def test_formula_binds_by_sheet_and_complete_header_set(self):
        group, package = _binding_facts()
        unit = make_unit(id="formula", kind="formula", module="Depot.xlsx", name="C2", locator="Depot.xlsx:Charges!C2",
                         evidence="=SUM(A2:A10)", metadata=(("input_ranges", json.dumps((("Charges", "A2:A10", ("ChargeAmount",)),))),))
        result = bind_rule(SimpleNamespace(bundle_id="depot-book", report_revision="r1", dependencies=(), units=(unit,)),
                           group, (package,))
        self.assertEqual(result.units[0].state, "bound")

    def test_formula_with_a_column_subset_binds_by_sheet_and_exact_heading(self):
        group, package = _binding_facts()
        package.payload.columns = package.payload.columns + (
            SimpleNamespace(resource=SimpleNamespace(id="source-kind", name="ChargeKind"), privacy="public"),)
        group.mappings = group.mappings + (
            SimpleNamespace(table_id="table-depot", source_column_id="source-kind", canonical_column_id="canonical-kind",
                            decision=SimpleNamespace(state="approved")),)
        group.columns = group.columns + (
            SimpleNamespace(id="canonical-kind", name="ChargeKind", aliases=(),
                            decision=SimpleNamespace(state="approved")),)
        unit = make_unit(id="formula-subset", kind="formula", module="Depot.xlsx", name="C2",
                         locator="Depot.xlsx:Charges!C2", evidence="=SUM(A2:A10)",
                         metadata=(("input_ranges", json.dumps((("Charges", "A2:A10", ("ChargeAmount",)),))),))
        result = bind_rule(SimpleNamespace(bundle_id="depot-book", report_revision="r1", dependencies=(), units=(unit,)),
                           group, (package,))
        self.assertEqual(result.units[0].state, "bound")

    def test_formula_binding_ignores_scalar_criterion_cells_when_data_ranges_are_present(self):
        group, package = _binding_facts()
        unit = make_unit(id="formula-criteria", kind="formula", module="Depot.xlsx", name="D2:D4",
                         locator="Depot.xlsx:Charges!D2:D4", evidence="=SUMIF(A2:A10,C2,A2:A10)",
                         metadata=(("input_ranges", json.dumps((
                             ("Charges", "A2:A10", ("ChargeAmount",)),
                             ("Charges", "C2", ("Group",)),
                         ))),))
        result = bind_rule(SimpleNamespace(bundle_id="depot-book", report_revision="r1", dependencies=(), units=(unit,)),
                           group, (package,))
        self.assertEqual(result.units[0].state, "bound")

    def test_formula_wrong_heading_never_binds_by_column_position(self):
        group, package = _binding_facts()
        unit = make_unit(id="formula-wrong-heading", kind="formula", module="Depot.xlsx", name="C2",
                         locator="Depot.xlsx:Charges!C2", evidence="=SUM(A2:A10)",
                         metadata=(("input_ranges", json.dumps((("Charges", "A2:A10", ("ChargeCost",)),))),))
        result = bind_rule(SimpleNamespace(bundle_id="depot-book", report_revision="r1", dependencies=(), units=(unit,)),
                           group, (package,))
        self.assertEqual(result.units[0].state, "needs_answer")

    def test_complete_exact_name_binding_and_explicit_missing_names(self):
        group, package = _binding_facts()
        exact = make_unit(id="exact", kind="query", module="Depot.bas", name="LoadCharges",
                          locator="Depot.bas:31", evidence="SELECT SUM(ChargeAmount) AS Total FROM dbo.Charges")
        missing = make_unit(id="missing", kind="query", module="Depot.bas", name="LoadCharges",
                            locator="Depot.bas:32", evidence="SELECT SUM(ChargeAmount) AS Total FROM dbo.Penalties")
        exact_result = bind_rule(SimpleNamespace(bundle_id="bundle", report_revision="r1", dependencies=(),
                                                 units=(exact,)), group, (package,))
        missing_result = bind_rule(SimpleNamespace(bundle_id="bundle", report_revision="r1", dependencies=(),
                                                   units=(missing,)), group, (package,))
        self.assertEqual(exact_result.state, "bound")
        self.assertEqual(missing_result.state, "needs_answer")
        self.assertEqual(missing_result.units[0].reason, "not_in_your_data")

    def test_approved_renamed_column_alias_is_evidence(self):
        group, package = _binding_facts()
        group.columns[0].aliases = ("OldChargeName",)
        unit = make_unit(id="rename", kind="query", module="Depot.bas", name="LoadCharges",
                         locator="Depot.bas:33", evidence="SELECT SUM(OldChargeName) AS Total FROM dbo.Charges")
        result = bind_rule(SimpleNamespace(bundle_id="bundle", report_revision="r1", dependencies=(),
                                           units=(unit,)), group, (package,))
        self.assertEqual(result.state, "bound")
        self.assertTrue(any("exact_name:OldChargeName" in candidate.evidence for candidate in result.units[0].columns))

    def test_similar_or_other_schema_binding_never_resolves_silently(self):
        group, package = _binding_facts()
        near = make_unit(id="near", kind="query", module="Depot.bas", name="LoadCharges",
                         locator="Depot.bas:34", evidence="SELECT SUM(ChargeAmoun) AS Total FROM dbo.Charges")
        other_schema = make_unit(id="schema", kind="query", module="Depot.bas", name="LoadCharges",
                                 locator="Depot.bas:35", evidence="SELECT SUM(ChargeAmount) AS Total FROM payroll.Charges")
        for unit in (near, other_schema):
            result = bind_rule(SimpleNamespace(bundle_id="bundle", report_revision="r1", dependencies=(),
                                               units=(unit,)), group, (package,))
            self.assertEqual(result.state, "needs_answer")
            self.assertEqual(result.units[0].reason, "candidate_ambiguity_requires_admin")


if __name__ == "__main__":
    unittest.main()
