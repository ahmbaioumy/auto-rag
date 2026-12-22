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


if __name__ == "__main__":
    unittest.main()
