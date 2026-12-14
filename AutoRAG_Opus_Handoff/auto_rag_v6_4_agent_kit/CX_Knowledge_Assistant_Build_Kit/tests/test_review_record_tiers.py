"""Tier-S (OWN-09), skills/sources traceability and OWN-10 checks for tools/check_review_record.py."""
import copy
import hashlib
import json
import unittest
from pathlib import Path

from tools.check_review_record import check, check_handoff, check_preflight

ROOT = Path(__file__).resolve().parents[1]


def rehash(record):
    """Re-freeze the scope hash everywhere after a test edits the work order."""
    wo = record["work_order"]
    body = {k: v for k, v in wo.items() if k != "scope_hash"}
    new = hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()
    wo["scope_hash"] = new
    for review in record["reviews"]:
        review["scope_hash"] = new
    for event in record["events"]:
        event["scope_hash"] = new
    record["worker_authorization"]["scope_hash"] = new
    return record


class TierAndTraceabilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.good = json.loads((ROOT / "examples" / "review-record-example.json").read_text(encoding="utf-8"))

    def tier_s(self):
        record = copy.deepcopy(self.good)
        record["tier"] = "S"
        record["work_order"]["risk_dimensions"] = ["docs"]
        record["reviews"] = [r for r in record["reviews"] if r["dimensions"] != ["security_offline"]]
        by_step = {e["step"]: e for e in record["events"]}
        auditor = dict(by_step["auditor"], step="auditor_challenger")
        steps = ["need_value", "reuse_search", "security_review", "committee", "authorization", "worker", "validator"]
        record["events"] = [by_step[s] for s in steps] + [auditor, by_step["pm_last"]]
        return rehash(record)

    def test_tier_s_record_validates(self):
        self.assertEqual(check(self.tier_s()), [])

    def test_tier_f_default_keeps_full_chain(self):
        record = copy.deepcopy(self.good)
        del record["tier"]
        self.assertEqual(check(record), [])
        record["events"] = self.tier_s()["events"]
        self.assertIn("events must be exactly", " ".join(check(record)))

    def test_tier_s_rejects_full_chain_events(self):
        record = self.tier_s()
        record["events"] = copy.deepcopy(self.good["events"])
        self.assertIn("events must be exactly", " ".join(check(record)))

    def test_tier_s_rejects_separate_auditor_and_challenger(self):
        record = self.tier_s()
        record["events"].insert(-2, dict(record["events"][-2], step="challenger", actor="adversarial-reviewer"))
        self.assertIn("events must be exactly", " ".join(check(record)))

    def test_tier_s_needs_exactly_two_reviewers(self):
        record = self.tier_s()
        record["reviews"].append(copy.deepcopy(self.good["reviews"][1]))
        record["reviews"][-1]["scope_hash"] = record["work_order"]["scope_hash"]
        self.assertIn("requires 2 distinct reviewers", " ".join(check(record)))

    def test_tier_s_rejects_security_touching_work(self):
        for flag in ("data", "offline", "permissions", "ui", "dependency", "packaging", "gate_exit"):
            record = self.tier_s()
            record["work_order"]["risk_dimensions"] = [flag]
            rehash(record)
            self.assertIn("use Tier-F", " ".join(check(record)), flag)

    def test_tier_s_workflow_actors_must_be_distinct(self):
        record = self.tier_s()
        record["events"][-2]["actor"] = "implementer"
        self.assertIn("workflow actors are reused", " ".join(check(record)))

    def test_tier_s_downstream_change_hash_mismatch_rejected(self):
        record = self.tier_s()
        record["events"][-2]["change_hash"] = "d" * 64
        self.assertIn("downstream reviews are stale", " ".join(check(record)))

    def test_unknown_tier_rejected(self):
        record = copy.deepcopy(self.good)
        record["tier"] = "X"
        self.assertIn("tier must be S or F", " ".join(check(record)))

    def test_tier_s_preflight_and_handoff_use_same_prework_steps(self):
        record = self.tier_s()
        record["events"] = record["events"][:5]
        self.assertEqual(check_handoff(record), [])

    def test_missing_traceability_fields_rejected(self):
        for key in ("skills_required", "skills_applied", "sources_used", "own10_check"):
            record = copy.deepcopy(self.good)
            del record[key]
            self.assertTrue(check(record), key)
            self.assertIn(key, " ".join(check(record)))

    def test_empty_traceability_fields_rejected(self):
        for key in ("skills_required", "skills_applied", "sources_used"):
            for bad in ([], [""], ["  "], "work-protocol"):
                record = copy.deepcopy(self.good)
                record[key] = bad
                self.assertIn(f"{key} must be a non-empty list", " ".join(check(record)), (key, bad))

    def test_required_skill_must_be_applied(self):
        record = copy.deepcopy(self.good)
        record["skills_required"].append("audit-checklist")
        self.assertIn("skills_required not in skills_applied: audit-checklist", " ".join(check(record)))

    def test_extra_applied_skill_is_allowed(self):
        record = copy.deepcopy(self.good)
        record["skills_applied"].append("audit-checklist")
        self.assertEqual(check(record), [])

    def test_sources_must_be_paths(self):
        record = copy.deepcopy(self.good)
        record["sources_used"] = ["just some words"]
        self.assertIn("kit file paths", " ".join(check(record)))

    def test_traceability_required_in_preflight_and_handoff_too(self):
        pre = json.loads((ROOT / "examples" / "preflight-record-example.json").read_text(encoding="utf-8"))
        hand = json.loads((ROOT / "examples" / "handoff-record-example.json").read_text(encoding="utf-8"))
        self.assertEqual(check_preflight(pre), [])
        self.assertEqual(check_handoff(hand), [])
        del pre["sources_used"]
        del hand["skills_applied"]
        self.assertIn("sources_used", " ".join(check_preflight(pre)))
        self.assertIn("skills_applied", " ".join(check_handoff(hand)))

    def test_own10_check_shape(self):
        record = copy.deepcopy(self.good)
        record["own10_check"] = {"no_hardcoded_values": "yes", "all_settings_admin_editable": True, "evidence": ["x"]}
        self.assertIn("no_hardcoded_values must be true or false", " ".join(check(record)))
        record["own10_check"] = {"no_hardcoded_values": True, "all_settings_admin_editable": True, "evidence": []}
        self.assertIn("own10_check.evidence", " ".join(check(record)))
        record["own10_check"] = "ok"
        self.assertIn("own10_check must be an object", " ".join(check(record)))

    def test_own10_false_blocks_final_record(self):
        for key in ("no_hardcoded_values", "all_settings_admin_editable"):
            record = copy.deepcopy(self.good)
            record["own10_check"][key] = False
            self.assertIn("OWN-10 check failed", " ".join(check(record)), key)

    def test_own10_false_blocks_tier_s_final_record(self):
        record = self.tier_s()
        record["own10_check"]["all_settings_admin_editable"] = False
        self.assertIn("OWN-10 check failed", " ".join(check(record)))


    # --- final-audit bypass regressions (setup-final-fix) ---

    def test_tier_s_rejects_normalized_risk_strings(self):
        for flag in ("ACL/security", "gate exits", "Gate-Exit", "DATA", "acl", "security", "Dependencies", "ACL / Security", "UI"):
            record = self.tier_s()
            record["work_order"]["risk_dimensions"] = [flag]
            rehash(record)
            self.assertIn("use Tier-F", " ".join(check(record)), flag)

    def test_tier_f_security_risk_variants_need_security_dimension(self):
        for flag in ("acl", "security", "acl_security", "ACL/security", "DATA", "Dependencies", "Offline"):
            record = copy.deepcopy(self.good)
            record["work_order"]["risk_dimensions"] = [flag]
            record["reviews"] = [r for r in record["reviews"] if r["dimensions"] != ["security_offline"]]
            rehash(record)
            self.assertIn("security/offline coverage", " ".join(check(record)), flag)

    def test_placeholder_sources_rejected(self):
        for bad in ("N/A", "n/a", "TBD", "none", "x", "a/b", "docs/", "/etc/passwd.txt", "docs//x.md"):
            record = copy.deepcopy(self.good)
            record["sources_used"] = [bad]
            self.assertIn("kit file paths", " ".join(check(record)), bad)

    def test_real_paths_accepted(self):
        record = copy.deepcopy(self.good)
        record["sources_used"] = ["docs/contracts/ACCESS_CONTRACT.md", "tools\\check_review_record.py", "docs/OPEN_ITEMS.md:118", "README.md#intro"]
        self.assertEqual(check(record), [])

    def test_placeholder_strings_rejected_in_every_text_field(self):
        for bad in ("TBD", "TODO", "N/A", "none", "placeholder", "   "):
            for key in ("skills_required", "skills_applied"):
                record = copy.deepcopy(self.good)
                record[key] = [bad]
                self.assertIn(f"{key} must be a non-empty list", " ".join(check(record)), (key, bad))
            record = copy.deepcopy(self.good)
            record["own10_check"]["evidence"] = [bad]
            self.assertIn("own10_check.evidence", " ".join(check(record)), bad)
            record = copy.deepcopy(self.good)
            record["evidence"] = [bad]
            self.assertIn("no direct evidence", " ".join(check(record)), bad)
            record = copy.deepcopy(self.good)
            record["reviews"][0]["evidence"] = [bad]
            self.assertIn("missing direct evidence", " ".join(check(record)), bad)

    def test_whitespace_or_placeholder_work_order_fields_rejected(self):
        for key in ("id", "need", "value_target", "no_value_condition"):
            for bad in ("   ", "TBD", "N/A"):
                record = copy.deepcopy(self.good)
                record["work_order"][key] = bad
                self.assertIn(f"missing work_order.{key}", " ".join(check(record)), (key, bad))

    def test_empty_review_dimensions_rejected(self):
        record = copy.deepcopy(self.good)
        record["reviews"][0]["dimensions"] = []
        self.assertIn("dimensions are malformed", " ".join(check(record)))

    def test_real_acceptance_needs_meaningful_user_evidence(self):
        for bad in ([""], ["  "], ["TBD"], [], "evidence"):
            record = copy.deepcopy(self.good)
            record["client_acceptance"] = "real"
            record["real_user_evidence"] = bad
            self.assertTrue(any("real_user_evidence" in e or "lacks real user evidence" in e for e in check(record)), bad)
        record = copy.deepcopy(self.good)
        record["client_acceptance"] = "real"
        record["real_user_evidence"] = ["pilot-session-notes.md"]
        self.assertEqual(check(record), [])

    def test_malformed_real_user_evidence_rejected_even_if_simulated(self):
        record = copy.deepcopy(self.good)
        record["real_user_evidence"] = [""]
        self.assertIn("real_user_evidence must be a list", " ".join(check(record)))


if __name__ == "__main__":
    unittest.main()
