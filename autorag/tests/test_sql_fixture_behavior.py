"""Python unittest wrapper for WO-G1-SQL real behavior tests (a-e, standard user, scratch HKCU)."""

from __future__ import annotations

import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from autorag.proofs.prove_g1_live_sql import compare_db_snapshots
from autorag.testsupport.sql_fixture_driver import capture_db_snapshot

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_PS1_BEHAVIOR_SUITE = _REPO_ROOT / "PROJECT_HQ" / "tools" / "test_sql_fixture_behavior.ps1"


def _make_fake_sqlcmd_rows(
    count: int = 14,
    *,
    override_state: dict[int, str] | None = None,
    override_recovery: dict[int, str] | None = None,
    override_size_pages: dict[int, int] | None = None,
) -> str:
    """Render pipe-delimited sqlcmd stdout for *count* user databases with 2 files each."""
    lines: list[str] = []
    for i in range(1, count + 1):
        name = f"UserDB_{i:02d}"
        state = (override_state or {}).get(i, "ONLINE")
        rec = (override_recovery or {}).get(i, "FULL")
        data_kb = ((override_size_pages or {}).get(i, 1024)) * 8
        log_kb = 512 * 8
        lines.append(f"{name}|{state}|{rec}|1|{name}_data|ROWS|{data_kb}")
        lines.append(f"{name}|{state}|{rec}|2|{name}_log|LOG|{log_kb}")
    return "\n".join(lines) + "\n"


class TestSqlFixtureBehavior(unittest.TestCase):
    def test_admin_core_behavior_cases_a_b_c_e(self) -> None:
        self.assertTrue(_PS1_BEHAVIOR_SUITE.is_file(), f"Missing {_PS1_BEHAVIOR_SUITE}")
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(_PS1_BEHAVIOR_SUITE)],
            text=True,
            capture_output=True,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"PowerShell behavior suite failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )
        summary = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(summary["failed_count"], 0, f"Failed cases: {summary['failed']}")
        passed = set(summary["passed"])
        # Verify all required groups (a, b, c, e) executed
        self.assertIn("a_happy_path_apply", passed)
        self.assertGreaterEqual(sum(1 for p in passed if p.startswith("b_")), 22)
        self.assertGreaterEqual(sum(1 for p in passed if p.startswith("c_")), 7)
        self.assertGreaterEqual(sum(1 for p in passed if p.startswith("e_")), 3)

    def test_d_14_db_before_after_and_online_polling_with_fake_sqlcmd(self) -> None:
        baseline_stdout = _make_fake_sqlcmd_rows(14)

        def _proc(stdout: str) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(args=["sqlcmd"], returncode=0, stdout=stdout, stderr="")

        with patch("autorag.testsupport.sql_fixture_driver.subprocess.run", return_value=_proc(baseline_stdout)):
            before_snap = capture_db_snapshot(exclude_test_db=True, wait_online_sec=0)
        self.assertEqual(len(before_snap), 14)

        # (d.1) Identical -> PASS
        with patch("autorag.testsupport.sql_fixture_driver.subprocess.run", return_value=_proc(baseline_stdout)):
            after_same = capture_db_snapshot(exclude_test_db=True, wait_online_sec=0)
        self.assertTrue(compare_db_snapshots(before_snap, after_same)["passed"])

        # (d.2) Changed file size -> FAIL
        size_stdout = _make_fake_sqlcmd_rows(14, override_size_pages={7: 2048})
        with patch("autorag.testsupport.sql_fixture_driver.subprocess.run", return_value=_proc(size_stdout)):
            after_size = capture_db_snapshot(exclude_test_db=True, wait_online_sec=0)
        res_size = compare_db_snapshots(before_snap, after_size)
        self.assertFalse(res_size["passed"])
        self.assertTrue(any("size" in d or "files_changed" in d for d in res_size["diffs"]))

        # (d.3) Changed state -> FAIL
        state_stdout = _make_fake_sqlcmd_rows(14, override_state={3: "RESTORING"})
        with patch("autorag.testsupport.sql_fixture_driver.subprocess.run", return_value=_proc(state_stdout)):
            after_state = capture_db_snapshot(exclude_test_db=True, wait_online_sec=0)
        self.assertFalse(compare_db_snapshots(before_snap, after_state)["passed"])

        # (d.4) Changed recovery model -> FAIL
        rec_stdout = _make_fake_sqlcmd_rows(14, override_recovery={11: "SIMPLE"})
        with patch("autorag.testsupport.sql_fixture_driver.subprocess.run", return_value=_proc(rec_stdout)):
            after_rec = capture_db_snapshot(exclude_test_db=True, wait_online_sec=0)
        self.assertFalse(compare_db_snapshots(before_snap, after_rec)["passed"])

        # (d.5) DBs come ONLINE after N=3 polls -> wait succeeds and compares PASS
        recovering_stdout = _make_fake_sqlcmd_rows(14, override_state={5: "RECOVERY_PENDING"})
        poll_outputs = [_proc(recovering_stdout), _proc(recovering_stdout), _proc(baseline_stdout)]
        with (
            patch("autorag.testsupport.sql_fixture_driver.subprocess.run", side_effect=poll_outputs) as mock_run,
            patch("autorag.testsupport.sql_fixture_driver.time.sleep", return_value=None),
        ):
            after_polled = capture_db_snapshot(exclude_test_db=True, wait_online_sec=30.0, poll_interval_sec=0.1)
        self.assertEqual(mock_run.call_count, 3)
        self.assertTrue(compare_db_snapshots(before_snap, after_polled)["passed"])

        # (d.6) DB never comes ONLINE within timeout -> returns non-ONLINE -> compare FAIL
        fake_clock = iter([0.0, 0.5, 1.5, 2.5, 5.0])
        with (
            patch("autorag.testsupport.sql_fixture_driver.subprocess.run", return_value=_proc(recovering_stdout)),
            patch("autorag.testsupport.sql_fixture_driver.time.monotonic", side_effect=lambda: next(fake_clock, 99.0)),
            patch("autorag.testsupport.sql_fixture_driver.time.sleep", return_value=None),
        ):
            after_timeout = capture_db_snapshot(exclude_test_db=True, wait_online_sec=2.0, poll_interval_sec=0.1)
        res_timeout = compare_db_snapshots(before_snap, after_timeout)
        self.assertFalse(res_timeout["passed"])
        self.assertTrue(any("db_not_online" in d for d in res_timeout["diffs"]))


if __name__ == "__main__":
    unittest.main()
