import copy
import json
import unittest
from pathlib import Path

from tools.check_v63_readiness import AUDIT, check_data


class ReadinessLedgerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.checklist = json.loads((AUDIT / "V6_3_EXTERNAL_CHECKLIST.json").read_text(encoding="utf-8"))
        cls.ledger = json.loads((AUDIT / "V6_3_READINESS_LEDGER.json").read_text(encoding="utf-8"))

    def test_all_external_checks_and_evidence_are_complete(self):
        self.assertEqual(check_data(self.checklist, self.ledger), [])

    def test_missing_check_id_is_rejected(self):
        checklist = copy.deepcopy(self.checklist)
        checklist["checks"].pop()
        self.assertIn("EXT-01 through EXT-20", " ".join(check_data(checklist, self.ledger)))

    def test_unmapped_module_is_rejected(self):
        checklist = copy.deepcopy(self.checklist)
        for row in checklist["checks"]:
            row["areas"] = [a for a in row["areas"] if a != "0a Configuration and decision traceability"]
        self.assertIn("matrix area 0a", " ".join(check_data(checklist, self.ledger)))

    def test_missing_gate_is_rejected(self):
        checklist = copy.deepcopy(self.checklist)
        for row in checklist["checks"]:
            row["gates"] = [g for g in row["gates"] if g != "G10"]
        self.assertIn("G0–G10", " ".join(check_data(checklist, self.ledger)))

    def test_unverified_runtime_is_required_for_document_only_baseline(self):
        ledger = copy.deepcopy(self.ledger)
        ledger["checks"][0]["runtime_verdict"] = "pass"
        self.assertIn("asserts runtime evidence absent", " ".join(check_data(self.checklist, ledger)))

    def test_missing_file_evidence_is_rejected(self):
        ledger = copy.deepcopy(self.ledger)
        ledger["checks"][0]["v62_evidence"] = ["CX_Knowledge_Assistant_Build_Kit/missing-file.md"]
        self.assertIn("evidence file is missing", " ".join(check_data(self.checklist, ledger)))

    def test_owner_adaptations_are_separately_audited(self):
        self.assertEqual(len(self.ledger["owner_adaptations"]), 8)
        own08 = next(row for row in self.ledger["owner_adaptations"] if row["id"] == "OWN-08")
        self.assertEqual(own08["baseline_artifact_verdict"], "fail")
        self.assertEqual(own08["v63_fix_status"], "corrected_and_tested")

    def test_missing_owner_overlay_is_rejected(self):
        ledger = copy.deepcopy(self.ledger)
        ledger["owner_adaptations"].pop()
        self.assertIn("OWN-01 through OWN-08", " ".join(check_data(self.checklist, ledger)))


if __name__ == "__main__":
    unittest.main()
