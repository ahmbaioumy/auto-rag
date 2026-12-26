"""Tier-S (OWN-09), skills/sources traceability and OWN-10 checks for tools/check_review_record.py."""
import copy
import json
import unittest
from pathlib import Path

from tools.check_review_record import check, check_handoff, check_preflight, scope_hash_of

ROOT = Path(__file__).resolve().parents[1]


def rehash(record):
    """Re-freeze the scope hash everywhere after a test edits the work order, tier, skills_required or sources_used."""
    new = scope_hash_of(record)
    record["work_order"]["scope_hash"] = new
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
        record.pop("skills_applied")
        record.pop("own10_check")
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

    def test_skills_required_and_sources_required_in_every_phase(self):
        pre = json.loads((ROOT / "examples" / "preflight-record-example.json").read_text(encoding="utf-8"))
        hand = json.loads((ROOT / "examples" / "handoff-record-example.json").read_text(encoding="utf-8"))
        self.assertEqual(check_preflight(pre), [])
        self.assertEqual(check_handoff(hand), [])
        del pre["sources_used"]
        del hand["skills_required"]
        self.assertIn("sources_used", " ".join(check_preflight(pre)))
        self.assertIn("skills_required", " ".join(check_handoff(hand)))

    def test_phase_aware_final_only_fields_rejected_if_preclaimed(self):
        pre = json.loads((ROOT / "examples" / "preflight-record-example.json").read_text(encoding="utf-8"))
        hand = json.loads((ROOT / "examples" / "handoff-record-example.json").read_text(encoding="utf-8"))
        for record, fn in ((pre, check_preflight), (hand, check_handoff)):
            claimed = copy.deepcopy(record)
            claimed["skills_applied"] = ["work-protocol"]
            self.assertIn("skills_applied cannot be pre-claimed", " ".join(fn(claimed)))
            claimed = copy.deepcopy(record)
            claimed["own10_check"] = {"no_hardcoded_values": True, "all_settings_admin_editable": True, "evidence": ["x.md"]}
            self.assertIn("own10_check cannot be pre-claimed", " ".join(fn(claimed)))

    def test_final_record_requires_skills_applied_and_own10(self):
        for key in ("skills_applied", "own10_check"):
            record = copy.deepcopy(self.good)
            del record[key]
            self.assertIn(key, " ".join(check(record)))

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
        rehash(record)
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


    # --- final-challenge regressions (challenge-fix) ---

    def test_risk_dimensions_required_and_non_empty(self):
        for bad in ([], None, [""], ["TBD"], "data"):
            record = self.tier_s()
            if bad is None:
                del record["work_order"]["risk_dimensions"]
            else:
                record["work_order"]["risk_dimensions"] = bad
            rehash(record)
            self.assertIn("risk_dimensions must be a non-empty list", " ".join(check(record)), bad)

    def test_tier_tamper_after_votes_invalidates_scope_hash(self):
        record = copy.deepcopy(self.good)
        record["tier"] = "S"
        self.assertIn("changed after scope hash", " ".join(check(record)))

    def test_skills_required_tamper_after_votes_invalidates_scope_hash(self):
        record = copy.deepcopy(self.good)
        record["skills_required"] = record["skills_required"][:1]
        record["skills_applied"] = record["skills_applied"][:1]
        self.assertIn("changed after scope hash", " ".join(check(record)))

    def test_sources_used_tamper_after_votes_invalidates_scope_hash(self):
        record = copy.deepcopy(self.good)
        record["sources_used"] = record["sources_used"][:1]
        self.assertIn("changed after scope hash", " ".join(check(record)))

    def test_model_family_required_on_worker_and_reviewers(self):
        for step in ("worker", "auditor", "challenger"):
            record = copy.deepcopy(self.good)
            for e in record["events"]:
                if e["step"] == step:
                    del e["model_family"]
            self.assertIn(f"{step} event is missing model_family", " ".join(check(record)), step)

    def test_same_family_auditor_or_challenger_rejected(self):
        for step in ("auditor", "challenger"):
            record = copy.deepcopy(self.good)
            for e in record["events"]:
                if e["step"] == step:
                    e["model_family"] = "deepseek"
            self.assertIn("same model_family as the worker", " ".join(check(record)), step)

    def test_same_family_allowed_with_owner_exception_or_emergency_flag(self):
        record = copy.deepcopy(self.good)
        for e in record["events"]:
            if e["step"] == "auditor":
                e["model_family"] = "DeepSeek"
        record["owner_exception"] = "owner order 2026-12-14: no other family available"
        self.assertEqual(check(record), [])
        del record["owner_exception"]
        record["emergency_same_family"] = True
        self.assertEqual(check(record), [])
        record["emergency_same_family"] = "yes"
        self.assertIn("emergency_same_family must be true or false", " ".join(check(record)))
        record["emergency_same_family"] = False
        self.assertIn("same model_family as the worker", " ".join(check(record)))

    def test_tier_s_combined_event_needs_independent_family(self):
        record = self.tier_s()
        for e in record["events"]:
            if e["step"] == "auditor_challenger":
                e["model_family"] = "DeepSeek"
        self.assertIn("auditor_challenger has the same model_family", " ".join(check(record)))

    def test_sources_checked_against_kit_file_map(self):
        for bad, text in (("docs/AUTO_RAG_ARCHITECTURE_v5.md", "HISTORICAL"), ("docs/does_not_exist.md", "does not exist"), ("docs/worklog_missing.md:3", "does not exist")):
            record = copy.deepcopy(self.good)
            record["sources_used"] = record["sources_used"] + [bad]
            rehash(record)
            self.assertIn(text, " ".join(check(record)), bad)

    def test_existing_file_missing_from_map_rejected(self):
        extra = ROOT / "docs" / "_unmapped_probe_file.md"
        extra.write_text("probe", encoding="utf-8")
        try:
            record = copy.deepcopy(self.good)
            record["sources_used"] = record["sources_used"] + ["docs/_unmapped_probe_file.md"]
            rehash(record)
            self.assertIn("not listed in KIT_FILE_MAP.md", " ".join(check(record)))
        finally:
            extra.unlink()

    def test_outer_kit_sources_and_active_gate_doc_validated(self):
        record = copy.deepcopy(self.good)
        record["sources_used"] = record["sources_used"] + ["00_OPUS_HANDOFF.md", "docs/V6_2_GATES_G0_G10.md"]
        rehash(record)
        self.assertEqual(check(record), [])

        bad_hist = copy.deepcopy(self.good)
        bad_hist["sources_used"] = bad_hist["sources_used"] + ["build_v63_bundle.py"]
        rehash(bad_hist)
        self.assertIn("HISTORICAL", " ".join(check(bad_hist)))

    def test_preflight_accepts_active_gate_and_protocol_docs(self):
        preflight = copy.deepcopy(self.good)
        preflight.pop("skills_applied", None)
        preflight.pop("own10_check", None)
        preflight.pop("client_acceptance", None)
        preflight.pop("real_user_evidence", None)
        preflight["decision"] = "not_authorized_preflight_only"
        preflight["worker_authorization"] = {
            "authorized": False,
            "actor": "",
            "actor_role": "",
            "at_utc": "",
            "work_order_id": preflight["work_order"]["id"],
            "scope_hash": preflight["work_order"]["scope_hash"],
            "worker_actor": "",
            "status": "not_authorized_preflight_only",
        }
        preflight["events"] = [e for e in preflight["events"] if e["step"] in ("need_value", "reuse_search", "security_review", "committee")]
        preflight["sources_used"] = ["00_OPUS_HANDOFF.md", "docs/V6_2_GATES_G0_G10.md", "docs/V6_2_REVIEW_PROTOCOL.md"]
        rehash(preflight)
        from tools.check_review_record import check_preflight
        self.assertEqual(check_preflight(preflight), [])

    def test_own10_manual_and_glossary_verified_required_for_ui_or_gate_exit(self):
        for dim in ("ui", "gate_exit"):
            record = copy.deepcopy(self.good)
            record["work_order"]["risk_dimensions"] = [dim]
            rehash(record)
            self.assertIn("manual_and_glossary_verified", " ".join(check(record)), dim)
            record["own10_check"]["manual_and_glossary_verified"] = False
            self.assertIn("manual_and_glossary_verified", " ".join(check(record)), dim)
            record["own10_check"]["manual_and_glossary_verified"] = True
            self.assertEqual(check(record), [], dim)


if __name__ == "__main__":
    unittest.main()
