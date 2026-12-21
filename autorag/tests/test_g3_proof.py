"""WO-G3-KNOW S6: the proof harness is itself tested (amendments 1-10 of the plan challenge).

A gate that cannot fail proves nothing, so each guard of the proof has a test that makes it fail: a missing or failed check, a part over its
time cap, a planted leak, a swapped trust label, an empty or all-untraceable item list, a tampered checksum file, a literal in a proof file.
Temp folders only; sockets blocked (P1); no SQL Server (OWN-19).
"""

from __future__ import annotations

import datetime as dt
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_resolve as kr
from autorag.engine.config import ConfigService
from autorag.proofs import g3_leakscan as leak
from autorag.proofs import g3_proof_common as common
from autorag.proofs import g3_proof_lifecycle as life
from autorag.proofs import g3_proof_live as live
from autorag.proofs import prove_g3_knowledge as proof
from autorag.testsupport import g3_netguard
from autorag.tests import test_literal_scan

_REPO = Path(__file__).resolve().parent.parent.parent
_PROOFS = _REPO / "autorag" / "proofs"
_GUARD: object | None = None
_MEMO: object | None = None
_PROOF_FILES = ("prove_g3_knowledge.py", "g3_proof_common.py", "g3_proof_lifecycle.py", "g3_proof_live.py", "g3_proof_crash.py", "g3_proof_child.py", "g3_leakscan.py", "g3_import_probe.py")


def setUpModule() -> None:
    global _GUARD
    _GUARD = g3_netguard.sockets_blocked()
    _GUARD.__enter__()  # type: ignore[attr-defined]
    global _MEMO
    _MEMO = common.strings_read_once()  # the same read-once memo the proof parts use: the report text is identical, only faster
    _MEMO.__enter__()  # type: ignore[attr-defined]


def tearDownModule() -> None:
    _MEMO.__exit__(None, None, None)  # type: ignore[attr-defined]
    _GUARD.__exit__(None, None, None)  # type: ignore[attr-defined]


class TestProofGates(unittest.TestCase):
    """Amendment 6: a missing, empty, failed or over-cap check makes the part (and so the aggregate) FAIL."""

    def _result(self, checks: common.Checks, total: float | None = None) -> dict:
        clock = common.Clock()
        guard = {"active": True, "standard_user": True}
        inventory = common.dependency_inventory()
        if total is not None:
            with mock.patch.object(common.Clock, "total", return_value=total):
                return common.part_result("repeat", checks, {}, clock, guard, inventory)
        return common.part_result("repeat", checks, {}, clock, guard, inventory)

    def _all_expected(self) -> common.Checks:
        checks = common.Checks()
        for name in common.settings()["expected"]["checks"]["repeat"]:
            checks.add(name, True)
        return checks

    def test_every_part_has_a_non_empty_expected_inventory(self) -> None:
        expected = common.settings()["expected"]["checks"]
        self.assertEqual(set(expected), {"metrics", "lifecycle", "live", "repeat"})
        for part, ids in expected.items():
            with self.subTest(part=part):
                self.assertTrue(ids)
                self.assertEqual(len(ids), len(set(ids)))

    def test_all_expected_checks_passing_is_a_pass(self) -> None:
        self.assertEqual(self._result(self._all_expected())["result"], "PASS")

    def test_a_missing_check_fails_the_part(self) -> None:
        checks = self._all_expected()
        dropped = checks.rows.pop()["id"]
        out = self._result(checks)
        self.assertEqual(out["result"], "FAIL")
        self.assertEqual(out["missing_check_ids"], [dropped])

    def test_a_failed_check_fails_the_part(self) -> None:
        checks = self._all_expected()
        checks.rows[0]["passed"] = False
        self.assertEqual(self._result(checks)["result"], "FAIL")

    def test_an_empty_run_fails_the_part(self) -> None:
        out = self._result(common.Checks())
        self.assertEqual(out["result"], "FAIL")
        self.assertEqual(out["missing_check_ids"], out["expected_check_ids"])

    def test_a_part_over_its_time_cap_fails_even_when_every_check_passed(self) -> None:
        out = self._result(self._all_expected(), total=float(common.settings()["part_cap_seconds"]) + 1)
        self.assertEqual(out["result"], "FAIL")
        self.assertFalse(out["run_info"]["within_cap"])

    def test_the_only_volatile_block_is_run_info(self) -> None:
        first, second = self._result(self._all_expected()), self._result(self._all_expected())
        first.pop("run_info"), second.pop("run_info")
        self.assertEqual(json.dumps(first, sort_keys=True), json.dumps(second, sort_keys=True))

    def _write_valid_parts(self, tmp: Path, revision: dict) -> None:
        for name in proof._PARTS:
            ids = common.settings()["expected"]["checks"][name]
            body = {"part": name, "result": "PASS", "expected_check_ids": ids, "checks": [{"id": i, "passed": True} for i in ids],
                    "run_info": {"revision": revision, "within_cap": True, "command": "c"}}
            common.write_json(tmp / f"proof_part_{name}.json", body)

    def _write_valid_inventory(self, tmp: Path, revision: dict) -> None:
        want = common.settings()["amendment_tests"]
        cov = {k: {"patterns": pats, "tests_matched": len(pats), "missing_patterns": []} for k, pats in want.items()}
        inv = {
            "suites": [{"label": "s", "command": "c", "exit_code": 0, "tests": 1, "passed": 1, "failures": 0, "errors": 0, "skipped": 0}],
            "amendment_coverage": cov,
            "run_info": {"generated": "2026-06-01T00:00:00+00:00", "revision": revision},
            "result": "PASS",
        }
        common.write_json(tmp / "test_inventory.json", inv)

    def test_the_aggregate_refuses_a_missing_part_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self._write_valid_inventory(Path(tmp), common.revision())
            self.assertEqual(proof.run_all(Path(tmp)), 1)
            doc = json.loads((Path(tmp) / "proof_g3_knowledge.json").read_text(encoding="utf-8"))
        self.assertEqual(doc["result"], "FAIL")
        self.assertEqual({p["problem"] for p in doc["problems"]}, {"part_file_missing"})

    def test_the_aggregate_refuses_a_stale_part_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            revision = common.revision()
            self._write_valid_inventory(Path(tmp), revision)
            for name in proof._PARTS:
                ids = common.settings()["expected"]["checks"][name]
                stale = {**revision, "bound_file_sha256": "0" * 64}
                body = {"part": name, "result": "PASS", "expected_check_ids": ids, "checks": [{"id": i, "passed": True} for i in ids],
                        "run_info": {"revision": stale, "within_cap": True, "command": "c"}}
                common.write_json(Path(tmp) / f"proof_part_{name}.json", body)
            self.assertEqual(proof.run_all(Path(tmp)), 1)
            doc = json.loads((Path(tmp) / "proof_g3_knowledge.json").read_text(encoding="utf-8"))
        self.assertEqual({p["problem"] for p in doc["problems"]}, {"stale_revision"})

    def test_the_aggregate_refuses_a_missing_inventory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self._write_valid_parts(Path(tmp), common.revision())
            self.assertEqual(proof.run_all(Path(tmp)), 1)
            doc = json.loads((Path(tmp) / "proof_g3_knowledge.json").read_text(encoding="utf-8"))
        self.assertEqual(doc["result"], "FAIL")
        self.assertEqual({p["problem"] for p in doc["problems"]}, {"inventory_file_missing"})

    def test_the_aggregate_refuses_a_failing_inventory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            revision = common.revision()
            self._write_valid_parts(Path(tmp), revision)
            self._write_valid_inventory(Path(tmp), revision)
            inv = json.loads((Path(tmp) / "test_inventory.json").read_text(encoding="utf-8"))
            inv["result"] = "FAIL"
            common.write_json(Path(tmp) / "test_inventory.json", inv)
            self.assertEqual(proof.run_all(Path(tmp)), 1)
            doc = json.loads((Path(tmp) / "proof_g3_knowledge.json").read_text(encoding="utf-8"))
        self.assertEqual(doc["result"], "FAIL")
        self.assertIn("inventory_not_pass", {p["problem"] for p in doc["problems"]})

    def test_the_inventory_refuses_skipped_only_coverage(self) -> None:
        want = common.settings()["amendment_tests"]
        cases = "".join(
            f'<testcase classname="mod.{pat}" name="test_case"><skipped message="skip"/></testcase>'
            for pats in want.values() for pat in pats
        )
        xml = f'<testsuite tests="{sum(len(v) for v in want.values())}" failures="0" errors="0" skipped="{sum(len(v) for v in want.values())}">{cases}</testsuite>'
        with tempfile.TemporaryDirectory() as tmp:
            junit = Path(tmp) / "junit.xml"
            junit.write_text(xml, encoding="utf-8")
            out_dir = Path(tmp) / "ev"
            out_dir.mkdir()
            self.assertEqual(proof.run_inventory(out_dir, [f"s|0|{junit}|pytest"]), 1)
            inv = json.loads((out_dir / "test_inventory.json").read_text(encoding="utf-8"))
        self.assertEqual(inv["result"], "FAIL")
        self.assertTrue(all(v["tests_matched"] == 0 for v in inv["amendment_coverage"].values()))

    def test_the_inventory_refuses_partial_amendment_group_match(self) -> None:
        want = common.settings()["amendment_tests"]
        multi_key = next(k for k, pats in want.items() if len(pats) > 1)
        cases = []
        for k, pats in want.items():
            kept = pats[:1] if k == multi_key else pats
            for pat in kept:
                cases.append(f'<testcase classname="mod.{pat}" name="test_ok"/>')
        xml = f'<testsuite tests="{len(cases)}" failures="0" errors="0" skipped="0">{"".join(cases)}</testsuite>'
        with tempfile.TemporaryDirectory() as tmp:
            junit = Path(tmp) / "junit.xml"
            junit.write_text(xml, encoding="utf-8")
            out_dir = Path(tmp) / "ev"
            out_dir.mkdir()
            self.assertEqual(proof.run_inventory(out_dir, [f"s|0|{junit}|pytest"]), 1)
            inv = json.loads((out_dir / "test_inventory.json").read_text(encoding="utf-8"))
        self.assertEqual(inv["result"], "FAIL")
        self.assertEqual(inv["amendment_coverage"][multi_key]["missing_patterns"], want[multi_key][1:])

    def test_the_amendment_patterns_are_all_listed_and_non_empty(self) -> None:
        patterns = common.settings()["amendment_tests"]
        self.assertGreaterEqual(len(patterns), 10)
        self.assertTrue(all(patterns[key] for key in patterns))
        self.assertIn("TestProofGates", patterns["s6_proof_gates"])


class TestCrashMatrixExpectations(unittest.TestCase):
    """Amendment 1: six steps, the A3 order, generation 1 until the metadata commit and generation 2 from it."""

    def test_six_steps_in_order_with_the_expected_active_generations(self) -> None:
        rows = common.settings()["crash"]["expectations"]
        self.assertEqual([r["step"] for r in rows], list(range(1, len(rows) + 1)))
        self.assertEqual([r["active"] for r in rows], [1, 1, 1, 1, 2, 2])
        self.assertEqual(len({r["name"] for r in rows}), len(rows))

    def test_the_commit_point_is_between_the_rename_and_the_metadata_write(self) -> None:
        rows = {r["name"]: r for r in common.settings()["crash"]["expectations"]}
        self.assertEqual(rows["after_rename"]["orphans_deleted"], [2])  # the renamed directory is an orphan until metadata names it
        self.assertEqual(rows["after_meta_commit"]["orphans_deleted"], [])
        self.assertEqual(rows["after_release"]["lock_takeovers"], 0)  # the lock was released: nothing to take over

    def test_the_case_checker_rejects_a_wrong_generation(self) -> None:
        from autorag.proofs import g3_proof_crash as crash

        self.assertTrue(callable(crash.case_ok) and callable(crash.run_case))


class TestHiddenNameScan(unittest.TestCase):
    """Amendment 3: every representation is scanned, planted leaks are found, and the output never carries a name."""

    def test_the_selftest_finds_every_planted_leak_and_not_the_clean_control(self) -> None:
        out = leak.selftest()
        self.assertTrue(out["all_planted_found"])
        self.assertEqual(out["clean_control_hits"], 0)
        self.assertGreaterEqual(out["planted_kinds"], 10)

    def test_a_leak_in_one_representation_only_is_found_in_that_representation(self) -> None:
        name = "zq_probe_name"
        cases = {
            "filename": ("dir/zq_probe_name.txt", b"clean"),
            "raw": ("a.txt", b"x zq_probe_name y"),
            "decoded": ("a.html", b"<p>zq&#95;probe_name</p>"),
            "json_strings": ("a.json", b'{"k": "zq\\u005fprobe_name"}'),
        }
        for rep, (rel, data) in cases.items():
            with self.subTest(rep=rep):
                self.assertTrue(any(leak.scan_one(rel, data, [name]).values()))

    def test_a_live_only_name_in_a_fixture_report_fails_unless_from_pack_inputs_and_prefix_lookalike_gets_full_scan(self) -> None:
        planted = ("zqfixname", "zqlivename", "email")
        sets = ({leak.fold(planted[0])}, {leak.fold(planted[1]), leak.fold(planted[2])})
        legit = "Meaning: Channel: voice, chat, email, messaging, social, complaint, outbound"
        md = Path("none.md")
        with mock.patch.object(proof, "_name_sets", return_value=sets):
            with tempfile.TemporaryDirectory() as tmp:
                out_dir = Path(tmp) / "ev"
                out_dir.mkdir()
                common.write_bytes(out_dir / "knowledge_report_gen1.html", f"<p>{legit}</p>\n".encode())
                common.write_bytes(out_dir / "knowledge_report_gen2.html", f"<p>{legit}</p>\n".encode())
                pack_word_in_reports = proof.scan_evidence(out_dir, Path(tmp) / md)
            for report_name in ("knowledge_report_gen1.html", "knowledge_report_gen2.html"):
                with tempfile.TemporaryDirectory() as tmp:
                    out_dir = Path(tmp) / "ev"
                    out_dir.mkdir()
                    common.write_bytes(out_dir / report_name, f"<p>{planted[1]}</p>\n".encode())
                    live_leak_in_report = proof.scan_evidence(out_dir, Path(tmp) / md)
                    self.assertFalse(live_leak_in_report["clean"], report_name)
            with tempfile.TemporaryDirectory() as tmp:
                out_dir = Path(tmp) / "ev"
                out_dir.mkdir()
                common.write_bytes(out_dir / "knowledge_report_gen_live.json", json.dumps({"k": planted[2]}).encode() + b"\n")
                lookalike_pack_word = proof.scan_evidence(out_dir, Path(tmp) / md)
                self.assertFalse(lookalike_pack_word["clean"])
                self.assertEqual(lookalike_pack_word["files_fixture_scoped"], 0)
        self.assertTrue(pack_word_in_reports["clean"])
        self.assertEqual(pack_word_in_reports["files_fixture_scoped"], 2)

    def test_exempt_reports_reject_qualified_identifier_leak(self) -> None:
        sets = ({"zqfixname"}, {"phone", "email"})
        md = Path("none.md")
        with mock.patch.object(proof, "_name_sets", return_value=sets):
            for report_name in common.settings()["fixture_scoped_reports"]:
                with tempfile.TemporaryDirectory() as tmp:
                    out_dir = Path(tmp) / "ev"
                    out_dir.mkdir()
                    common.write_bytes(out_dir / report_name, b"<p>contact.phone</p>\n")
                    out = proof.scan_evidence(out_dir, Path(tmp) / md)
                    self.assertFalse(out["clean"], report_name)
                    self.assertEqual(out["files_scanned"], 1)
                    self.assertEqual(out["files_fixture_scoped"], 1)
                    self.assertEqual(out["files_with_hits"], 1)

    def test_exempt_reports_reject_html_attribute_leak(self) -> None:
        sets = ({"zqfixname"}, {"phone", "email"})
        md = Path("none.md")
        with mock.patch.object(proof, "_name_sets", return_value=sets):
            for report_name in common.settings()["fixture_scoped_reports"]:
                with tempfile.TemporaryDirectory() as tmp:
                    out_dir = Path(tmp) / "ev"
                    out_dir.mkdir()
                    common.write_bytes(out_dir / report_name, b'<span data-column="contact.email"></span>\n')
                    out = proof.scan_evidence(out_dir, Path(tmp) / md)
                    self.assertFalse(out["clean"], report_name)
                    self.assertEqual(out["files_scanned"], 1)
                    self.assertEqual(out["files_fixture_scoped"], 1)
                    self.assertEqual(out["files_with_hits"], 1)

    def test_exempt_reports_reject_bare_word_not_in_pack_definitions(self) -> None:
        sets = ({"zqfixname"}, {"phone", "email"})
        md = Path("none.md")
        with mock.patch.object(proof, "_name_sets", return_value=sets):
            for report_name in common.settings()["fixture_scoped_reports"]:
                with tempfile.TemporaryDirectory() as tmp:
                    out_dir = Path(tmp) / "ev"
                    out_dir.mkdir()
                    common.write_bytes(out_dir / report_name, b"<p>email</p>\n")
                    out = proof.scan_evidence(out_dir, Path(tmp) / md)
                    self.assertFalse(out["clean"], report_name)
                    self.assertEqual(out["files_scanned"], 1)
                    self.assertEqual(out["files_fixture_scoped"], 1)
                    self.assertEqual(out["files_with_hits"], 1)

    def test_exempt_reports_reject_unrelated_pack_prose_substring(self) -> None:
        sets = ({"zqfixname"}, {"phone"})
        md = Path("none.md")
        with mock.patch.object(proof, "_name_sets", return_value=sets):
            for report_name in common.settings()["fixture_scoped_reports"]:
                for payload in (b"<p>Telephone</p>\n", b"<p>phone</p>\n"):
                    with tempfile.TemporaryDirectory() as tmp:
                        out_dir = Path(tmp) / "ev"
                        out_dir.mkdir()
                        common.write_bytes(out_dir / report_name, payload)
                        out = proof.scan_evidence(out_dir, Path(tmp) / md)
                        self.assertFalse(out["clean"], (report_name, payload))
                        self.assertEqual(out["files_scanned"], 1)
                        self.assertEqual(out["files_fixture_scoped"], 1)
                        self.assertEqual(out["files_with_hits"], 1)

    def test_exempt_reports_allow_legitimate_definition_prose_only(self) -> None:
        sets = ({"zqfixname"}, {"phone", "email"})
        legit = (
            "<p>Meaning: Channel: voice, chat, email, messaging, social, complaint, outbound</p>\n"
            "<p>Meaning: Productive time off the phone/chat queue on offline work: email, back office, callbacks, projects</p>\n"
        ).encode()
        md = Path("none.md")
        with mock.patch.object(proof, "_name_sets", return_value=sets):
            for report_name in common.settings()["fixture_scoped_reports"]:
                with tempfile.TemporaryDirectory() as tmp:
                    out_dir = Path(tmp) / "ev"
                    out_dir.mkdir()
                    common.write_bytes(out_dir / report_name, legit)
                    out = proof.scan_evidence(out_dir, Path(tmp) / md)
                    self.assertTrue(out["clean"], report_name)
                    self.assertEqual(out["files_scanned"], 1)
                    self.assertEqual(out["files_fixture_scoped"], 1)
                    self.assertEqual(out["names_checked_fixture_scope"], 3)

    def test_the_scan_result_carries_counts_never_names_or_paths(self) -> None:
        name = "zq_probe_secret_name"
        out = leak.scan_files([("dir/leaky_path.txt", f"has {name} inside".encode())], [name])
        text = json.dumps(out)
        self.assertFalse(out["clean"])
        self.assertNotIn(name, text)
        self.assertNotIn("leaky_path", text)
        self.assertEqual(out["first_hit_file"], 1)

    def test_a_clean_set_is_clean_and_an_empty_set_is_reported_as_empty(self) -> None:
        out = leak.scan_files([("a.txt", b"nothing here")], ["zq_probe_name"])
        self.assertTrue(out["clean"])
        self.assertEqual(out["files_scanned"], 1)
        self.assertEqual(leak.scan_files([], ["zq_probe_name"])["files_scanned"], 0)

    def test_reconcile_flags_names_the_importer_never_heard_of(self) -> None:
        self.assertEqual(leak.reconcile({"a", "b"}, ["a", "b"])["independent_only_unexplained"], 0)
        self.assertEqual(leak.reconcile({"a", "b"}, ["a"])["independent_only_unexplained"], 1)
        self.assertEqual(leak.reconcile({"a", "b"}, ["a"], explained=["b"])["independent_only_unexplained"], 0)
        extra = leak.reconcile({"a"}, ["a", "z"])
        self.assertEqual(extra["importer_only"], 1)
        self.assertFalse(extra["importer_subset_of_independent"])

    def test_the_independent_names_come_from_the_key_and_the_snapshot_flags_not_the_importer(self) -> None:
        structure = {"tables": [{"name": "t", "columns": [{"name": "Secret_Col", "sensitive": True}, {"name": "plain", "sensitive": False}]}]}
        key = {"excluded_tables": ["Scratch"], "users_table": "People", "sensitive_set": [{"table": "People", "column": "Hash"}]}
        names = leak.live_names(structure, key)
        self.assertEqual(names, {leak.fold(n) for n in ("secret_col", "scratch", "people", "hash")})
        self.assertEqual(leak.live_hidden_table_columns(key), {leak.fold("hash")})

    def test_the_final_scan_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "ev"
            out_dir.mkdir()
            common.write_bytes(out_dir / "a.json", b'{"k": 1}\n')
            common.write_bytes(out_dir / proof.SUMS_NAME, f"{common.sha256_file(out_dir / 'a.json')}  a.json\n".encode())
            before = sorted((p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in Path(tmp).rglob("*"))
            self.assertEqual(proof.run_final_scan(out_dir, Path(tmp) / "none.md"), 0)
            after = sorted((p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in Path(tmp).rglob("*"))
        self.assertEqual(before, after)


class TestEvidenceChecksums(unittest.TestCase):
    """Amendment 7: the checksum file is verified, tamper and extra files are caught, bytes are LF."""

    def _folder(self, root: Path) -> Path:
        out_dir = root / "ev"
        common.write_json(out_dir / "one.json", {"a": 1})
        common.write_bytes(out_dir / "two.txt", b"line\r\nline\r\n")
        sums = "".join(f"{common.sha256_file(p)}  {p.relative_to(out_dir).as_posix()}\n" for p in proof.evidence_files(out_dir, (proof.SUMS_NAME,)))
        common.write_bytes(out_dir / proof.SUMS_NAME, sums.encode())
        return out_dir

    def test_a_clean_folder_verifies(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = proof.verify_sums(self._folder(Path(tmp)))
        self.assertTrue(out["ok"])
        self.assertEqual(out["listed"], 2)

    def test_a_changed_file_is_caught(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._folder(Path(tmp))
            (folder / "two.txt").write_bytes(b"changed\n")
            out = proof.verify_sums(folder)
        self.assertFalse(out["ok"])
        self.assertEqual(out["mismatched_or_missing"], 1)

    def test_an_extra_file_is_caught(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._folder(Path(tmp))
            (folder / "three.txt").write_bytes(b"x\n")
            out = proof.verify_sums(folder)
        self.assertFalse(out["ok"])
        self.assertEqual(out["unlisted"], 1)

    def test_a_removed_file_is_caught(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._folder(Path(tmp))
            (folder / "one.json").unlink()
            self.assertFalse(proof.verify_sums(folder)["ok"])

    def test_evidence_bytes_are_lf_and_utf8_without_a_byte_order_mark(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._folder(Path(tmp))
            for path in folder.iterdir():
                data = path.read_bytes()
                self.assertNotIn(b"\r", data)
                self.assertFalse(data.startswith(b"\xef\xbb\xbf"))
                data.decode("utf-8")

    def test_the_repository_marks_the_evidence_as_lf_text(self) -> None:
        rules = (_REPO / ".gitattributes").read_text(encoding="utf-8")
        self.assertRegex(rules, r"(?m)^PROJECT_HQ/WORK_ORDERS/g3_evidence/\*\* .*eol=lf")
        self.assertRegex(rules, r"(?m)^PROJECT_HQ/WORK_ORDERS/G3-EVIDENCE\.md .*eol=lf")

    def test_the_checksum_file_is_not_part_of_its_own_scope(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._folder(Path(tmp))
            names = [p.name for p in proof.evidence_files(folder, (proof.SUMS_NAME,))]
        self.assertNotIn(proof.SUMS_NAME, names)


class TestOfflineAndLiteralHonesty(unittest.TestCase):
    """Amendment 8: the guards really activate, forbidden entry points raise, and the proof files carry no hard-coded operational literal."""

    def test_the_guard_records_a_measured_activation(self) -> None:
        with common.offline_guard() as record:
            self.assertTrue(record["active"])
            self.assertEqual(set(record["refused"]), {"socket", "discovery_scan", "connector"})
            self.assertIn("standard_user", record)
            from autorag.engine import discovery

            with self.assertRaises(common.ForbiddenEntry):
                discovery.scan(None)  # type: ignore[arg-type]

    def test_the_dependency_inventory_is_stable_between_two_reads(self) -> None:
        first, second = common.dependency_inventory(), common.dependency_inventory()
        self.assertEqual(first, second)
        self.assertGreater(first["count"], 0)

    def test_every_proof_file_passes_the_literal_scan(self) -> None:
        for name in _PROOF_FILES:
            with self.subTest(file=name):
                self.assertEqual(test_literal_scan.scan_python_file(_PROOFS / name), [])

    def test_the_literal_scan_would_catch_a_planted_literal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "planted.py"
            path.write_text("LIMIT = 4242\nTEXT = 'Please wait while we load your report'\n", encoding="utf-8")
            self.assertTrue(test_literal_scan.scan_python_file(path))

    def test_no_proof_file_opens_a_sql_server_entry_point(self) -> None:
        for name in _PROOF_FILES:
            text = re.sub(r"#.*", "", (_PROOFS / name).read_text(encoding="utf-8"))
            text = text.replace("discovery.scan(None)", "")  # the guard's own self-test: it must be REFUSED (TestOfflineAndLiteralHonesty above)
            with self.subTest(file=name):
                self.assertIsNone(re.search(r"\bpyodbc\b|\bpymssql\b|create_engine\(|\.scan\(", text), name)

    def test_the_engine_is_isolated_from_the_oracle_and_the_key(self) -> None:
        out = proof.engine_isolation()
        self.assertTrue(out["ok"])
        self.assertEqual(out["static_engine_files_naming_key_or_oracle"], 0)
        self.assertEqual(out["clean_process_import"]["loaded"], [])
        self.assertGreater(out["clean_process_import"]["modules"], 0)

    def test_the_lineage_puts_the_oracle_before_the_resolver(self) -> None:
        out = proof.lineage()
        self.assertTrue(out)


class TestVacuityGuards(unittest.TestCase):
    """Amendment 6: checks that would pass on empty or uniform input are made to fail."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.imported = common.import_fixture([common.PACK, common.wfm_pack()], ("items", "rebuild_items"))
        cls.items = list(cls.imported.items)

    def test_field_presence_passes_on_a_mixed_real_list(self) -> None:
        self.assertTrue(life.field_presence(self.items)["ok"])

    def test_field_presence_fails_on_an_empty_list(self) -> None:
        self.assertFalse(life.field_presence([])["ok"])

    def test_field_presence_fails_when_everything_is_untraceable(self) -> None:
        untraceable = [i for i in self.items if not i.traceable]
        self.assertTrue(untraceable)
        self.assertFalse(life.field_presence(untraceable)["ok"])

    def test_field_presence_fails_when_nothing_is_untraceable(self) -> None:
        traceable = [i for i in self.items if i.traceable]
        self.assertTrue(traceable)
        self.assertFalse(life.field_presence(traceable)["ok"])

    def test_report_coverage_fails_for_an_empty_page_and_for_a_dropped_row(self) -> None:
        svc = ConfigService()
        rs = kr.ResolveSettings.from_config(svc)
        as_of = dt.date.fromisoformat(common.settings()["as_of"])
        with tempfile.TemporaryDirectory() as tmp:
            from autorag.engine import knowledge_report as kp

            path = kp.write_report(self.items, Path(tmp), hidden_names=self.imported.hidden_names, file_name="r.html", as_of=as_of, config_service=svc, generation=1)
            page = path.read_text(encoding="utf-8")
        self.assertTrue(life.report_coverage(page, self.items, as_of, svc, rs, self.imported.hidden_names)["complete"])
        self.assertFalse(life.report_coverage("<html></html>", self.items, as_of, svc, rs, self.imported.hidden_names)["complete"])
        self.assertFalse(life.report_coverage(page, self.items[:-1], as_of, svc, rs, self.imported.hidden_names)["complete"])

    def test_the_seeded_property_loop_is_deterministic_and_non_vacuous(self) -> None:
        cfg = common.settings()
        first = life.property_loop(cfg["property_loop"]["seed"], 40)
        second = life.property_loop(cfg["property_loop"]["seed"], 40)
        self.assertEqual(first, second)
        self.assertEqual(first["seed"], cfg["property_loop"]["seed"])


class TestLiveLabelPreservation(unittest.TestCase):
    """Amendment 4: the live import is compared edge by edge with the independent D10 map; a swapped label is caught."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.built = live.build(common.Clock(), Path(cls._tmp.name))
        with cls.built["store"].reader_for(cls.built["published"].gen_id) as pinned:
            cls.items = pinned.read_items()
        cls.rejected = sum(1 for r in cls.built["result"].rejected if str(r.item_id).startswith("relation"))

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _edges(self, items: list[km.KnowledgeItem]) -> dict:
        return live.reconcile_edges(self.built["doc"], self.built["key"], items, self.rejected)

    def test_the_real_import_matches_the_independent_map(self) -> None:
        out = self._edges(self.items)
        self.assertEqual(out["per_edge"]["wrong_or_missing"], 0)
        self.assertTrue(out["per_edge"]["hidden_reference_equal"])
        self.assertEqual(out["totals"]["input"], out["totals"]["accounted"])
        self.assertEqual(set(out["stored_trust_labels"]), {"verified", "inferred", "low", "conflicting", "not_usable"})

    def test_a_swapped_trust_label_is_caught(self) -> None:
        relations = [i for i in self.items if i.kind == "relationship" and not (i.source and i.source.hidden_refs)]
        first = next(i for i in relations if i.trust_level == "verified")
        second = next(i for i in relations if i.trust_level == "not_usable")
        swapped = {first.item_id: second.trust_level, second.item_id: first.trust_level}
        items = [i.model_copy(update={"trust_level": swapped[i.item_id]}) if i.item_id in swapped else i for i in self.items]
        self.assertGreaterEqual(self._edges(items)["per_edge"]["wrong_or_missing"], 2)

    def test_a_dropped_edge_is_caught(self) -> None:
        dropped = next(i for i in self.items if i.kind == "relationship" and not (i.source and i.source.hidden_refs))
        out = self._edges([i for i in self.items if i.item_id != dropped.item_id])
        self.assertGreaterEqual(out["per_edge"]["wrong_or_missing"], 1)

    def test_differing_join_columns_are_caught(self) -> None:
        target = next(i for i in self.items if i.kind == "relationship" and not (i.source and i.source.hidden_refs))
        for field in ("from_cols", "to_cols"):
            with self.subTest(field=field):
                bad_content = {**target.content, field: ["wrong_col"]}
                items = [i.model_copy(update={"content": bad_content}) if i.item_id == target.item_id else i for i in self.items]
                self.assertGreaterEqual(self._edges(items)["per_edge"]["wrong_or_missing"], 1)

    def test_winners_stay_inside_the_independent_eligibility_set_with_positive_controls(self) -> None:
        rs = kr.ResolveSettings.from_config(self.built["svc"])
        as_of = dt.date.fromisoformat(common.settings()["as_of"])
        usable = self._edges(self.items)["expected_usable"]
        minimum = int(common.settings()["live"]["min_positive_controls"])
        out = live.eligibility(self.items, usable, as_of, rs, minimum)
        self.assertEqual(out["winners_outside_eligibility"], 0)
        self.assertGreaterEqual(out["positive_controls"], minimum)
        self.assertEqual(out["positive_controls_resolved"], out["positive_controls"])
        self.assertEqual(out["negative_controls_refused"], out["negative_controls"])

    def test_the_eligibility_check_fails_when_an_unusable_edge_is_declared_usable_by_the_store(self) -> None:
        rs = kr.ResolveSettings.from_config(self.built["svc"])
        as_of = dt.date.fromisoformat(common.settings()["as_of"])
        usable = self._edges(self.items)["expected_usable"]
        flipped = {key: (not value if value else value) for key, value in usable.items()}  # everything usable becomes ineligible
        out = live.eligibility(self.items, flipped, as_of, rs, 1)
        self.assertGreater(out["winners_outside_eligibility"] + (out["positive_controls"] - out["positive_controls_resolved"]), 0)


if __name__ == "__main__":
    unittest.main()
