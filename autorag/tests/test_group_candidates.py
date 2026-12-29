from __future__ import annotations

import unittest

from autorag.engine.group_candidates import CandidateTable, CandidateSettings, score_candidates, parse_period, detect_unit_jump, code_difference, snapshot_overlap, type_conflict, duplicate_payloads, candidate_tables_from_packages
from autorag.tests.test_source_package_contract import _package

class GroupCandidateTests(unittest.TestCase):
    def test_deterministic_pairwise_seed_grouping_does_not_chain(self):
        tables = (
            CandidateTable(id="a", name="loads_2025_01", columns=("x", "y"), type_families=("int", "text")),
            CandidateTable(id="b", name="loads_2025_02", columns=("x", "y"), type_families=("int", "text")),
            CandidateTable(id="c", name="other", columns=("x", "z"), type_families=("int", "text")),
        )
        result = score_candidates(tables, CandidateSettings(), declared_pairs=())
        self.assertEqual(result.groups[0].seed_id, "a")
        self.assertEqual(tuple(sorted(result.groups[0].member_ids)), ("a", "b"))
        self.assertEqual(score_candidates(tables, CandidateSettings()).scores, result.scores)

    def test_period_ambiguity_and_validation(self):
        self.assertEqual(parse_period("calls_2025_03").value, "2025-03")
        self.assertIsNone(parse_period("calls_202513").value)
        self.assertIsNone(parse_period("2025_03_2025_04").value)

    def test_unit_jump_requires_configured_sample_and_records_inputs(self):
        settings = CandidateSettings(unit_min_values=3, unit_factors=(60.0,), unit_log_tolerance=0.1)
        flag = detect_unit_jump((1.0, 2.0, 3.0), (60.0, 120.0, 180.0), settings)
        self.assertTrue(flag.flagged)
        self.assertEqual(flag.factor, 60.0)
        self.assertFalse(detect_unit_jump((0.0, 1.0), (0.0, 60.0), settings).assessed)

    def test_change_flags_retain_the_numbers_that_led_to_them(self):
        left = CandidateTable(id="a", name="x", columns=("amount",), type_families=("int",))
        right = CandidateTable(id="b", name="y", columns=("amount",), type_families=("text",))
        self.assertTrue(type_conflict(left, right).flagged)
        self.assertTrue(code_difference(("A", "B"), ("A", "C")).flagged)
        self.assertTrue(snapshot_overlap(("1", "2"), ("1", "2", "3"), 0.9).flagged)
        self.assertTrue(duplicate_payloads((("k", "x"), ("k", "y"))).flagged)

    def test_changed_setting_changes_ranking_without_changing_the_input(self):
        tables = (CandidateTable("a", "north", ("x",), ("int",)), CandidateTable("b", "south", ("x",), ("int",)))
        strict = score_candidates(tables, CandidateSettings(threshold=0.55))
        permissive = score_candidates(tables, CandidateSettings(threshold=0.4))
        self.assertFalse(strict.groups)
        self.assertTrue(permissive.groups)

    def test_candidate_metadata_is_derived_from_the_registered_package_contract(self):
        candidates = candidate_tables_from_packages((_package(count=2),))
        self.assertEqual(candidates[0].id, "table")
        self.assertEqual(candidates[0].columns, ("Column 0", "Column 1"))
