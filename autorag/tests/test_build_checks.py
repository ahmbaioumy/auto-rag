from __future__ import annotations

import unittest

from autorag.engine.build_checks import EvidenceRecord, CheckContext, ClaimProposal, check_claim, check_exact_conversion, LinkFacts, check_link_facts, mark_conflicts, context_from_packages
from autorag.engine.source_package import Profile, package_hash
from autorag.tests.test_source_package_contract import _package

class BuildChecksTests(unittest.TestCase):
    def test_exact_quote_name_scope_and_supplied_examples(self):
        package = _package(count=1)
        column = package.payload.columns[0].model_copy(update={"comment": "Mass in kilograms"})
        package = package.model_copy(update={"payload": package.payload.model_copy(update={"columns": (column,)})})
        package = package.model_copy(update={"package_hash": package_hash(package)})
        context = context_from_packages((package,))
        subject_id = column.resource.id
        evidence_id = f"metadata:{subject_id}"
        supported = check_claim(ClaimProposal(subject_id=subject_id, field="unit", value="kg", evidence_id=evidence_id, quote="Mass in kilograms"), context)
        self.assertEqual(supported.validation, "supported")
        bad_quote = check_claim(ClaimProposal(subject_id=subject_id, field="unit", value="kg", evidence_id=evidence_id, quote=" mass in kilograms"), context)
        self.assertEqual(bad_quote.validation, "unsupported")
        foreign = check_claim(ClaimProposal(subject_id="other", field="unit", value="kg", evidence_id=evidence_id, quote="Mass in kilograms"), context)
        self.assertEqual(foreign.validation, "unsupported")

    def test_sample_population_claim_and_conflict_stay_explicit(self):
        profile = Profile(column_id="table-col-0", scope_hash="a" * 64, method="sample", examined_rows=4, population_rows=100,
                          truncated=False, null_count=0, distinct_count=3, minimum=None, maximum=None, examples=(), limitations=())
        context = context_from_packages((_package(count=1, profiles=(profile,)),))
        sample_claim = check_claim(ClaimProposal(subject_id="table-col-0", field="count", value="100", evidence_id=None, quote=None,
                                                 profile_claim=True, profile_field="population", population_claim=True), context)
        self.assertEqual(sample_claim.validation, "unsupported")

    def test_conversion_is_exact_and_link_requires_full_unique_proof(self):
        self.assertEqual(check_exact_conversion("1.25", "2", "0", 2).converted, "2.50")
        self.assertEqual(check_exact_conversion("1.25", "1", "0", 1).reason, "conversion_would_round")
        facts = LinkFacts(parent_key_count=2, distinct_parent_keys=2, child_rows=3, null_children=0, orphan_children=0, max_matches_per_child=1, complete=True)
        self.assertEqual(check_link_facts(facts, many_to_one=True).validation, "supported")
        self.assertEqual(check_link_facts(LinkFacts(2, 1, 3, 0, 0, 1, True), many_to_one=True).validation, "unsupported")

    def test_supported_disagreement_stays_conflicting(self):
        claims = (ClaimProposal("c", "unit", "seconds", "e", "Mass in kilograms"), ClaimProposal("c", "unit", "minutes", "e", "Mass in kilograms"))
        checks = (check_claim(claims[0], CheckContext(frozenset({"c"}), {"e": EvidenceRecord("e", "c", "Mass in kilograms", "a", True)}, {}, {})),) * 2
        self.assertEqual({item.validation for item in mark_conflicts(claims, checks)}, {"conflicting"})
