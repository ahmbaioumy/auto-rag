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


if __name__ == "__main__":
    unittest.main()
