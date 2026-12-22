"""WO-G6-DOCS S-B1 Step 0 part (e): failing-first tests for zero-capability AppContainer worker launcher."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from autorag.engine.config import ConfigService
from autorag.engine.doc_ingest import DocRefusal
from autorag.engine import appcontainer_worker as acw


class TestAppContainerWorkerLaunch(unittest.TestCase):
    def setUp(self) -> None:
        self.svc = ConfigService()
        self.python_exe = Path(sys.executable)

    def test_launch_ping_pong_and_clean_teardown(self) -> None:
        if os.name != "nt":
            self.skipTest("Windows AppContainer test")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"
            inputs = root / "inputs"
            model = root / "model"
            work.mkdir()
            inputs.mkdir()
            model.mkdir()
            (inputs / "sample.txt").write_text("hello-input", encoding="utf-8")
            script = inputs / "echo_worker.py"
            script.write_text(
                "import json, sys\n"
                "line = sys.stdin.readline()\n"
                "msg = json.loads(line)\n"
                "sys.stdout.write(json.dumps({'echo': msg, 'ok': True}) + '\\n')\n"
                "sys.stdout.flush()\n",
                encoding="utf-8",
            )
            worker = acw.launch_worker(
                executable=self.python_exe,
                args=["-B", "-u", str(script)],
                runtime_dirs=[self.python_exe.parent],
                model_dirs=[model],
                input_dirs=[inputs],
                work_dir=work,
                svc=self.svc,
            )
            sid = worker.sid_str
            try:
                self.assertTrue(sid.startswith("S-1-15-2-"), f"unexpected SID: {sid}")
                worker.write_line(json.dumps({"ping": "g6-s0"}))
                reply = json.loads(worker.read_line(timeout_sec=15.0))
                self.assertEqual(reply, {"echo": {"ping": "g6-s0"}, "ok": True})
                rc = worker.wait(timeout_sec=15.0)
                self.assertEqual(rc, 0)
            finally:
                report = worker.teardown()

            self.assertEqual(report["profile_delete_hresult"], 0)
            self.assertEqual(report["remaining_acl_sids"], [])
            self.assertFalse(acw.has_sid_in_acl(work, sid))
            self.assertFalse(acw.has_sid_in_acl(inputs, sid))
            self.assertFalse(acw.has_sid_in_acl(model, sid))

    def test_fail_closed_no_unconfined_fallback_when_container_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"
            work.mkdir()
            with (
                mock.patch.object(acw, "_create_or_derive_profile", side_effect=OSError("profile denied")),
                mock.patch("subprocess.Popen", side_effect=AssertionError("unconfined fallback attempted")),
            ):
                with self.assertRaises(DocRefusal) as ctx:
                    acw.launch_worker(
                        executable=self.python_exe,
                        args=["-B", "-c", "print('should never run')"],
                        runtime_dirs=[self.python_exe.parent],
                        model_dirs=[],
                        input_dirs=[],
                        work_dir=work,
                        svc=self.svc,
                    )
                self.assertEqual(ctx.exception.message_id, "MSG-DOC-12")

    def test_job_object_limit_failure_fails_closed_and_cleans_up(self) -> None:
        if os.name != "nt":
            self.skipTest("Windows AppContainer test")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"
            work.mkdir()
            with mock.patch.object(acw, "_assign_job", side_effect=OSError("job denied")):
                with self.assertRaises(DocRefusal) as ctx:
                    acw.launch_worker(
                        executable=self.python_exe,
                        args=["-B", "-c", "import time; time.sleep(30)"],
                        runtime_dirs=[self.python_exe.parent],
                        model_dirs=[],
                        input_dirs=[],
                        work_dir=work,
                        svc=self.svc,
                    )
                self.assertEqual(ctx.exception.message_id, "MSG-DOC-12")

    def test_capability_count_is_zero(self) -> None:
        caps = acw._build_security_capabilities(sid_ptr=12345)
        self.assertEqual(caps.CapabilityCount, 0)
        self.assertIsNone(caps.Capabilities)

    def test_partial_grant_failure_still_rolls_back_failing_directory(self) -> None:
        """F3: a mid-tree /T icacls failure must still trigger /remove on that exact path."""
        revoked_paths: list[Path] = []
        calls = {"grant": 0}

        def _fake_grant(path, *_a, **_kw):
            calls["grant"] += 1
            if calls["grant"] == 2:
                raise OSError(5, "partial /T failure mid-tree")
            return acw.AclGrant(path=path, sid_str="S-1-15-2-1", rights="(OI)(CI)(RX)", is_dir=True)

        def _fake_revoke(grant, **_kw):
            revoked_paths.append(grant.path)
            return True

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rt = root / "rt"
            inp = root / "inp"
            work = root / "work"
            rt.mkdir()
            inp.mkdir()
            work.mkdir()
            with (
                mock.patch.object(acw, "_create_or_derive_profile", return_value=(None, "S-1-15-2-1")),
                mock.patch.object(acw, "_grant_acl", side_effect=_fake_grant),
                mock.patch.object(acw, "_revoke_acl", side_effect=_fake_revoke),
                mock.patch.object(acw, "_delete_profile", return_value=0),
            ):
                with self.assertRaises(DocRefusal) as ctx:
                    acw.launch_worker(
                        executable=self.python_exe,
                        args=["-B", "-c", "pass"],
                        runtime_dirs=[rt],
                        model_dirs=[],
                        input_dirs=[inp],
                        work_dir=work,
                        svc=self.svc,
                    )
                self.assertEqual(ctx.exception.message_id, "MSG-DOC-12")
            self.assertIn(inp, revoked_paths)
            self.assertIn(rt, revoked_paths)

    def test_teardown_continues_when_grant_1_of_3_fails_and_blocks_relaunch(self) -> None:
        """F3: one icacls timeout/failure on grant 1 of 3 must not skip grants 2, 3, or profile delete, and blocks relaunch."""
        acw.clear_pending_cleanup_failures()
        self.addCleanup(acw.clear_pending_cleanup_failures)
        attempted: list[Path] = []
        deleted_profiles: list[str] = []

        def _fake_revoke(grant, **_kw):
            attempted.append(grant.path)
            if len(attempted) == 1:
                raise subprocess.TimeoutExpired(cmd=["icacls"], timeout=1.0)
            return True

        def _fake_delete(prof: str) -> int:
            deleted_profiles.append(prof)
            return 0

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p1, p2, p3 = root / "g1", root / "g2", root / "g3"
            for p in (p1, p2, p3):
                p.mkdir()
            grants = [
                acw.AclGrant(path=p1, sid_str="S-1-15-2-9", rights="(OI)(CI)(RX)", is_dir=True),
                acw.AclGrant(path=p2, sid_str="S-1-15-2-9", rights="(OI)(CI)(R)", is_dir=True),
                acw.AclGrant(path=p3, sid_str="S-1-15-2-9", rights="(OI)(CI)(M)", is_dir=True),
            ]
            wk = acw.AppContainerWorker(
                profile_name="AutoRAG.G6.Worker.test-f3",
                sid_str="S-1-15-2-9",
                sid_ptr=None,
                proc_handle=0,
                thread_handle=0,
                job_handle=0,
                pid=0,
                stdin_write=0,
                stdout_read=0,
                grants=grants,
                svc=self.svc,
            )
            with (
                mock.patch.object(acw, "_revoke_acl", side_effect=_fake_revoke),
                mock.patch.object(acw, "has_sid_in_acl", return_value=False),
                mock.patch.object(acw, "_delete_profile", side_effect=_fake_delete),
            ):
                rep = wk.teardown()

            # Teardown iterates in reverse: p3 (1st, fails), p2 (2nd, ok), p1 (3rd, ok)
            self.assertEqual(attempted, [p3, p2, p1])
            self.assertEqual(rep["grants_revoked"], 2)
            self.assertEqual(len(rep["cleanup_errors"]), 1)
            self.assertTrue(rep["relaunch_blocked"])
            self.assertEqual(deleted_profiles, ["AutoRAG.G6.Worker.test-f3"])
            self.assertFalse(wk._torn_down)

            # Next start MUST retry leftover cleanup; if retry still fails, block with MSG-DOC-12.
            retry_calls: list[Path] = []
            def _retry_fail(grant, **_kw):
                retry_calls.append(grant.path)
                return False

            with (
                mock.patch.object(acw, "_revoke_acl", side_effect=_retry_fail),
                mock.patch.object(acw, "has_sid_in_acl", return_value=True),
            ):
                with self.assertRaises(DocRefusal) as ctx:
                    acw.launch_worker(
                        executable=self.python_exe,
                        args=["-B", "-c", "pass"],
                        runtime_dirs=[p1],
                        model_dirs=[],
                        input_dirs=[],
                        work_dir=p3,
                        svc=self.svc,
                    )
                self.assertEqual(ctx.exception.message_id, "MSG-DOC-12")
                self.assertIn("pending_cleanup_failures", str(ctx.exception))
            self.assertEqual(retry_calls, [p3])
            self.assertEqual(len(acw.get_pending_cleanup_failures()), 1)

            # Once retry succeeds, leftovers are cleared and launch proceeds past the cleanup guard.
            cleared_calls: list[Path] = []
            def _retry_ok(grant, **_kw):
                cleared_calls.append(grant.path)
                return True

            with (
                mock.patch.object(acw, "_revoke_acl", side_effect=_retry_ok),
                mock.patch.object(acw, "has_sid_in_acl", return_value=False),
                mock.patch.object(acw, "_create_or_derive_profile", side_effect=OSError("stop_after_cleanup")),
            ):
                with self.assertRaises(DocRefusal) as ctx2:
                    acw.launch_worker(
                        executable=self.python_exe,
                        args=["-B", "-c", "pass"],
                        runtime_dirs=[p1],
                        model_dirs=[],
                        input_dirs=[],
                        work_dir=p3,
                        svc=self.svc,
                    )
                self.assertIn("stop_after_cleanup", str(ctx2.exception))
            self.assertEqual(cleared_calls, [p3])
            self.assertEqual(acw.get_pending_cleanup_failures(), [])

    def test_doc_worker_saved_settings_change_runtime_values(self) -> None:
        """F4: persisted doc_worker.* values from ConfigService must drive runtime behavior (not g1_config.yaml)."""
        import yaml

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "user_cfg.yaml"
            saved_updates = {
                "doc_worker": {
                    "active_process_limit": 3,
                    "wait_poll_sec": 0.25,
                    "teardown_wait_sec": 12.0,
                    "pipe_buffer_bytes": 32768,
                    "icacls_timeout_sec": 95.0,
                }
            }
            cfg_path.write_text(yaml.safe_dump(saved_updates), encoding="utf-8")
            svc = ConfigService(user_config_path=cfg_path)
            self.assertEqual(acw._setting(svc, "active_process_limit"), 3)
            self.assertAlmostEqual(acw._setting(svc, "wait_poll_sec"), 0.25)
            self.assertAlmostEqual(acw._setting(svc, "teardown_wait_sec"), 12.0)
            self.assertEqual(acw._setting(svc, "pipe_buffer_bytes"), 32768)
            self.assertAlmostEqual(acw._setting(svc, "icacls_timeout_sec"), 95.0)


if __name__ == "__main__":
    unittest.main()
