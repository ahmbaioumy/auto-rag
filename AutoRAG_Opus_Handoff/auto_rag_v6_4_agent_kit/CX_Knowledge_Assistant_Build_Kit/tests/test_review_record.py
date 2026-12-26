import copy
import json
import unittest
from pathlib import Path

from tools.check_review_record import check, check_handoff, check_preflight

ROOT = Path(__file__).resolve().parents[1]


class ReviewRecordTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.good = json.loads((ROOT / "examples" / "review-record-example.json").read_text(encoding="utf-8"))
        cls.prework_example = json.loads((ROOT / "examples" / "preflight-record-example.json").read_text(encoding="utf-8"))

    def prework(self):
        record = copy.deepcopy(self.good)
        record["events"] = record["events"][:4]
        record["worker_authorization"] = copy.deepcopy(self.prework_example["worker_authorization"])
        record.pop("decision", None)
        record.pop("no_value_condition_met", None)
        record.pop("skills_applied", None)
        record.pop("own10_check", None)
        return record

    def handoff(self):
        record = self.prework()
        auth = copy.deepcopy(self.good["worker_authorization"])
        record["worker_authorization"] = auth
        record["events"].append({"step": "authorization", "actor": auth["actor"], "scope_hash": auth["scope_hash"]})
        return record

    def errors(self, mutate):
        record = copy.deepcopy(self.good)
        mutate(record)
        return " ".join(check(record))

    def test_complete_example_is_structural_only(self):
        self.assertEqual(check(self.good), [])

    def test_missing_worker_authorization_rejected(self):
        record = copy.deepcopy(self.good)
        del record["worker_authorization"]
        self.assertIn("worker_authorization object is required", " ".join(check(record)))

    def test_false_worker_authorization_rejected_after_worker(self):
        record = copy.deepcopy(self.good)
        record["worker_authorization"]["authorized"] = False
        self.assertIn("not explicitly authorized", " ".join(check(record)))

    def test_stale_authorization_scope_rejected(self):
        record = copy.deepcopy(self.good)
        record["worker_authorization"]["scope_hash"] = "d" * 64
        self.assertIn("scope hash mismatch", " ".join(check(record)))

    def test_authorizer_actor_must_match_event(self):
        record = copy.deepcopy(self.good)
        record["events"][4]["actor"] = "different-pm"
        self.assertIn("authorization event actor", " ".join(check(record)))

    def test_worker_must_match_named_authorized_worker(self):
        record = copy.deepcopy(self.good)
        record["events"][5]["actor"] = "different-worker"
        self.assertIn("worker event actor", " ".join(check(record)))

    def test_authorizer_cannot_be_worker(self):
        record = copy.deepcopy(self.good)
        record["worker_authorization"]["worker_actor"] = "pm-orchestrator"
        self.assertIn("cannot authorize themselves", " ".join(check(record)))

    def test_reviewer_cannot_authorize_or_implement(self):
        record = copy.deepcopy(self.good)
        record["worker_authorization"]["actor"] = "review-technical"
        record["events"][4]["actor"] = "review-technical"
        errors = " ".join(check(record))
        self.assertTrue("reviewer context is reused" in errors or "reviewer cannot authorize or implement" in errors)

    def test_preflight_is_unapproved_packet(self):
        self.assertEqual(check_preflight(self.prework()), [])

    def test_preflight_does_not_accept_authorized_flag(self):
        record = self.prework()
        record["worker_authorization"]["authorized"] = True
        self.assertIn("authorized=false", " ".join(check_preflight(record)))

    def test_preflight_rejects_stale_unapproved_hash(self):
        record = self.prework()
        record["worker_authorization"]["scope_hash"] = "d" * 64
        self.assertIn("bind to this work order", " ".join(check_preflight(record)))

    def test_handoff_requires_complete_pm_authorization(self):
        record = self.handoff()
        self.assertEqual(check_handoff(record), [])

    def test_handoff_fails_without_security_dimension(self):
        record = self.handoff()
        record["reviews"][1]["dimensions"] = ["technical_reuse"]
        errors = " ".join(check_handoff(record))
        self.assertIn("security/offline coverage", errors)

    def test_handoff_rejects_dissent(self):
        record = self.handoff()
        record["reviews"][0]["vote"] = "no"
        self.assertIn("not unanimous", " ".join(check_handoff(record)))

    def test_handoff_rejects_no_value_even_with_pm_yes(self):
        record = self.handoff()
        record["no_value_condition_met"] = True
        self.assertIn("no-value condition", " ".join(check_handoff(record)))

    def test_handoff_rejects_premature_worker(self):
        record = self.handoff()
        record["events"].append(copy.deepcopy(self.good["events"][5]))
        self.assertIn("events must be exactly", " ".join(check_handoff(record)))

    def test_preflight_rejects_skipped_reuse(self):
        record = self.prework()
        record["work_order"]["reuse_search"]["status"] = "missing"
        self.assertIn("reuse search is not complete", " ".join(check_preflight(record)))

    def test_preflight_rejects_missing_security_review(self):
        record = self.prework()
        record["work_order"]["security_review"]["status"] = "missing"
        self.assertIn("security/offline review is not complete", " ".join(check_preflight(record)))

    def test_unsafe_string_flag_rejected(self):
        record = self.prework()
        record["work_order"]["security_review"]["unsafe_flags"] = "none"
        self.assertIn("unsafe review flags", " ".join(check_preflight(record)))

    def test_blank_reviewer_actor_rejected(self):
        record = self.prework()
        record["reviews"][0]["actor"] = " "
        self.assertIn("actor is missing", " ".join(check_preflight(record)))

    def test_malformed_reviewer_dimensions_rejected(self):
        record = self.prework()
        record["reviews"][0]["dimensions"] = "technical_reuse"
        self.assertIn("dimensions are malformed", " ".join(check_preflight(record)))

    def test_same_review_context_rejected(self):
        record = self.prework()
        record["reviews"][1]["context_id"] = record["reviews"][0]["context_id"]
        self.assertIn("contexts are reused", " ".join(check_preflight(record)))

    def test_changed_work_order_invalidates_votes(self):
        record = self.prework()
        record["work_order"]["artifact_hashes"]["new.bin"] = "d" * 64
        self.assertIn("work-order content changed", " ".join(check_preflight(record)))

    def test_wrong_event_order_rejected(self):
        record = self.prework()
        record["events"].reverse()
        self.assertIn("events must be exactly", " ".join(check_preflight(record)))

    def test_scope_mismatch_in_event_rejected(self):
        record = self.prework()
        record["events"][1]["scope_hash"] = "d" * 64
        self.assertIn("event scope hash mismatch", " ".join(check_preflight(record)))

    def test_invalid_artifact_hash_rejected(self):
        record = self.prework()
        record["work_order"]["artifact_hashes"]["bad.bin"] = "not-a-hash"
        self.assertIn("artifact_hashes must map", " ".join(check_preflight(record)))

    def test_missing_proof_rejected(self):
        record = self.prework()
        record["evidence"] = []
        self.assertIn("no direct evidence", " ".join(check_preflight(record)))

    def test_downstream_change_hash_mismatch_rejected(self):
        record = copy.deepcopy(self.good)
        record["events"][7]["change_hash"] = "d" * 64
        self.assertIn("downstream reviews are stale", " ".join(check(record)))

    def test_pm_identity_must_persist_to_last_recommendation(self):
        record = copy.deepcopy(self.good)
        record["events"][-1]["actor"] = "other-pm"
        self.assertIn("same orchestrator identity", " ".join(check(record)))

    def test_simulated_client_does_not_claim_real_acceptance(self):
        record = copy.deepcopy(self.good)
        record["client_acceptance"] = "real"
        self.assertIn("lacks real user evidence", " ".join(check(record)))

    def test_no_value_record_is_a_prework_no_build_without_worker(self):
        record = self.prework()
        record["no_value_condition_met"] = True
        record["decision"] = "no_build"
        self.assertEqual(check(record), [])

    def test_no_value_cannot_be_attached_to_built_record(self):
        record = copy.deepcopy(self.good)
        record["no_value_condition_met"] = True
        self.assertIn("no-value condition cannot authorize build", " ".join(check(record)))


if __name__ == "__main__":
    unittest.main()
