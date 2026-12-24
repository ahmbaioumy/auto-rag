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

from autorag.engine.config import ConfigError, ConfigService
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

    @staticmethod
    def _svc_with_doc_worker(tmp_dir: str, overrides: dict[str, object]) -> ConfigService:
        import yaml

        cfg_path = Path(tmp_dir) / "user_cfg.yaml"
        cfg_path.write_text(yaml.safe_dump({"doc_worker": overrides}), encoding="utf-8")
        return ConfigService(user_config_path=cfg_path)

    def test_saved_active_process_limit_changes_job_limit(self) -> None:
        """F4 (1/5) + fix2f: doc_worker.active_process_limit is locked at 1 and reaches _assign_job."""
        acw.clear_pending_cleanup_failures()
        self.addCleanup(acw.clear_pending_cleanup_failures)
        seen: dict[str, object] = {}

        def _capture_job(_proc, **kw):
            seen["active_process_limit"] = kw["active_process_limit"]
            raise OSError("stop_after_job")

        with tempfile.TemporaryDirectory() as tmp:
            locked_svc = self._svc_with_doc_worker(tmp, {"active_process_limit": 3})
            with self.assertRaises(ConfigError) as lock_ctx:
                locked_svc.load()
            self.assertIn("doc_worker.active_process_limit", str(lock_ctx.exception))

            svc = self._svc_with_doc_worker(tmp, {"active_process_limit": 1})
            root = Path(tmp)
            work = root / "work"
            work.mkdir()
            fake_k32 = mock.MagicMock()
            fake_k32.InitializeProcThreadAttributeList.return_value = True
            fake_k32.UpdateProcThreadAttribute.return_value = True

            def _fake_create_process(*cp_args):
                pi_out = cp_args[9]._obj
                pi_out.hProcess = 101
                pi_out.hThread = 102
                pi_out.dwProcessId = 103
                return True

            fake_k32.CreateProcessW.side_effect = _fake_create_process
            fake_k32.GetDriveTypeW.return_value = 3
            with (
                mock.patch.object(acw, "_create_or_derive_profile", return_value=(None, "S-1-15-2-41")),
                mock.patch.object(acw, "_grant_acl", side_effect=lambda p, *_a, **_kw: acw.AclGrant(path=p, sid_str="S-1-15-2-41", rights="(M)", is_dir=True)),
                mock.patch.object(acw, "_revoke_acl", return_value=True),
                mock.patch.object(acw, "_delete_profile", return_value=0),
                mock.patch.object(acw, "_create_inheritable_pipe", return_value=(10, 11)),
                mock.patch.object(acw, "_set_non_inheritable"),
                mock.patch.object(acw, "_close_handle"),
                mock.patch.object(acw, "_assign_job", side_effect=_capture_job),
                mock.patch("ctypes.windll.kernel32", fake_k32),
            ):
                with self.assertRaises(DocRefusal) as ctx:
                    acw.launch_worker(
                        executable=self.python_exe,
                        args=["-B", "-c", "pass"],
                        runtime_dirs=[],
                        model_dirs=[],
                        input_dirs=[],
                        work_dir=work,
                        svc=svc,
                    )
                self.assertEqual(ctx.exception.message_id, "MSG-DOC-12")
                self.assertIsInstance(ctx.exception.__context__, OSError)
                self.assertIn("stop_after_job", str(ctx.exception.__context__))
            self.assertEqual(seen.get("active_process_limit"), 1)

    def test_saved_wait_poll_sec_changes_read_poll_interval(self) -> None:
        """F4 (2/5): saved doc_worker.wait_poll_sec drives time.sleep in read_line."""
        sleeps: list[float] = []
        with tempfile.TemporaryDirectory() as tmp:
            svc = self._svc_with_doc_worker(tmp, {"wait_poll_sec": 0.25})
            wk = acw.AppContainerWorker(
                profile_name="p", sid_str="s", sid_ptr=None, proc_handle=0,
                thread_handle=0, job_handle=0, pid=0, stdin_write=0, stdout_read=99,
                grants=[], svc=svc,
            )
            with (
                mock.patch.object(acw, "_read_available", return_value=b""),
                mock.patch("time.sleep", side_effect=sleeps.append),
                mock.patch("time.monotonic", side_effect=[0.0, 0.1, 1.0]),
            ):
                with self.assertRaises(TimeoutError):
                    wk.read_line(timeout_sec=0.5)
            self.assertEqual(sleeps, [0.25])

    def test_saved_teardown_wait_sec_changes_wait_ms(self) -> None:
        """F4 (3/5): saved doc_worker.teardown_wait_sec drives WaitForSingleObject ms in teardown."""
        acw.clear_pending_cleanup_failures()
        self.addCleanup(acw.clear_pending_cleanup_failures)
        waited: list[int] = []
        fake_k32 = mock.MagicMock()
        fake_k32.GetDriveTypeW.return_value = 3

        def _fake_exit_code(_h, ptr):
            ptr._obj.value = 259  # STILL_ACTIVE

        fake_k32.GetExitCodeProcess.side_effect = _fake_exit_code
        fake_k32.WaitForSingleObject.side_effect = lambda _h, ms: waited.append(int(ms))
        with tempfile.TemporaryDirectory() as tmp:
            svc = self._svc_with_doc_worker(tmp, {"teardown_wait_sec": 12.0})
            wk = acw.AppContainerWorker(
                profile_name="p", sid_str="s", sid_ptr=None, proc_handle=42,
                thread_handle=0, job_handle=0, pid=0, stdin_write=0, stdout_read=0,
                grants=[], svc=svc,
            )
            with (
                mock.patch("ctypes.windll.kernel32", fake_k32),
                mock.patch.object(acw, "_close_handle"),
                mock.patch.object(acw, "_delete_profile", return_value=0),
            ):
                wk.teardown()
            self.assertEqual(waited, [12000])

    def test_saved_pipe_buffer_bytes_changes_create_pipe_size(self) -> None:
        """F4 (4/5): saved doc_worker.pipe_buffer_bytes reaches _create_inheritable_pipe."""
        acw.clear_pending_cleanup_failures()
        self.addCleanup(acw.clear_pending_cleanup_failures)
        seen_bufs: list[int] = []

        def _capture_pipe(buf_bytes, _inherit_flag, _err):
            seen_bufs.append(int(buf_bytes))
            raise OSError("stop_after_pipe")

        with tempfile.TemporaryDirectory() as tmp:
            svc = self._svc_with_doc_worker(tmp, {"pipe_buffer_bytes": 32768})
            work = Path(tmp) / "work"
            work.mkdir()
            with (
                mock.patch.object(acw, "_create_or_derive_profile", return_value=(None, "S-1-15-2-44")),
                mock.patch.object(acw, "_grant_acl", side_effect=lambda p, *_a, **_kw: acw.AclGrant(path=p, sid_str="S-1-15-2-44", rights="(M)", is_dir=True)),
                mock.patch.object(acw, "_revoke_acl", return_value=True),
                mock.patch.object(acw, "_delete_profile", return_value=0),
                mock.patch.object(acw, "_create_inheritable_pipe", side_effect=_capture_pipe),
            ):
                with self.assertRaises(DocRefusal):
                    acw.launch_worker(
                        executable=self.python_exe,
                        args=["-B", "-c", "pass"],
                        runtime_dirs=[],
                        model_dirs=[],
                        input_dirs=[],
                        work_dir=work,
                        svc=svc,
                    )
            self.assertEqual(seen_bufs, [32768])

    def test_saved_icacls_timeout_sec_changes_revoke_timeout(self) -> None:
        """F4 (5/5): saved doc_worker.icacls_timeout_sec reaches _revoke_acl during teardown."""
        acw.clear_pending_cleanup_failures()
        self.addCleanup(acw.clear_pending_cleanup_failures)
        seen_timeouts: list[float] = []

        def _capture_revoke(_grant, **kw):
            seen_timeouts.append(float(kw["timeout_sec"]))
            return True

        with tempfile.TemporaryDirectory() as tmp:
            svc = self._svc_with_doc_worker(tmp, {"icacls_timeout_sec": 95.0})
            work = Path(tmp) / "work"
            work.mkdir()
            wk = acw.AppContainerWorker(
                profile_name="p", sid_str="s", sid_ptr=None, proc_handle=0,
                thread_handle=0, job_handle=0, pid=0, stdin_write=0, stdout_read=0,
                grants=[acw.AclGrant(path=work, sid_str="s", rights="(OI)(CI)(M)", is_dir=True)],
                svc=svc,
            )
            with (
                mock.patch.object(acw, "_revoke_acl", side_effect=_capture_revoke),
                mock.patch.object(acw, "has_sid_in_acl", return_value=False),
                mock.patch.object(acw, "_delete_profile", return_value=0),
            ):
                wk.teardown()
            self.assertEqual(seen_timeouts, [95.0])

    def test_save_with_all_defaults_works(self) -> None:
        """Real ConfigService.save with all defaults succeeds with no fakes."""
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "user_cfg.yaml"
            svc = ConfigService(user_config_path=cfg_path)
            saved = svc.save({})
            self.assertTrue(cfg_path.is_file())
            self.assertIsNotNone(saved.doc_worker)

    def test_build_child_env_forces_pythonnousersite(self) -> None:
        """Child env always sets PYTHONNOUSERSITE=1 regardless of caller env or case."""
        env_default = acw._build_child_env(None)  # noqa: SLF001
        self.assertEqual(env_default["PYTHONNOUSERSITE"], "1")
        env_override = acw._build_child_env({"PYTHONNOUSERSITE": "0", "FOO": "bar"})  # noqa: SLF001
        self.assertEqual(env_override["PYTHONNOUSERSITE"], "1")
        self.assertNotIn("FOO", env_override)
        env_lower = acw._build_child_env({"pythonnousersite": "0"})  # noqa: SLF001
        self.assertEqual(env_lower["PYTHONNOUSERSITE"], "1")
        self.assertNotIn("pythonnousersite", env_lower)

    def test_build_child_env_allowlist_drops_unlisted_and_secrets(self) -> None:
        """Explicit env goes through the configured allow-list; secrets, proxy, PYTHONPATH, and user dirs are dropped."""
        caller = {
            "SystemRoot": r"C:\Windows",
            "WINDIR": r"C:\Windows",
            "TEMP": r"C:\temp",
            "TMP": r"C:\temp",
            "PYTHONPATH": r"C:\planted",
            "APPDATA": r"C:\Users\alice\AppData\Roaming",
            "USERPROFILE": r"C:\Users\alice",
            "HTTP_PROXY": "http://proxy.internal:8080",
            "HTTPS_PROXY": "http://proxy.internal:8443",
            "ALL_PROXY": "socks5://proxy.internal:1080",
            "AUTORAG_SECRET_TOKEN": "super-secret-value",
            "PYTHONNOUSERSITE": "0",
        }
        filtered = acw._build_child_env(caller, svc=self.svc)  # noqa: SLF001
        self.assertEqual(filtered.get("SystemRoot"), r"C:\Windows")
        self.assertEqual(filtered.get("WINDIR"), r"C:\Windows")
        self.assertEqual(filtered.get("TEMP"), r"C:\temp")
        self.assertEqual(filtered.get("TMP"), r"C:\temp")
        self.assertEqual(filtered.get("PYTHONNOUSERSITE"), "1")
        for blocked in (
            "PYTHONPATH",
            "APPDATA",
            "USERPROFILE",
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "ALL_PROXY",
            "AUTORAG_SECRET_TOKEN",
        ):
            self.assertNotIn(blocked, filtered)

    def test_build_child_env_mixed_case_names_preserved(self) -> None:
        """Mixed-case allowed names are matched case-insensitively and deduplicated."""
        caller = {
            "SystemRoot": r"C:\Windows",
            "windir": r"C:\Windows",
            "Temp": r"C:\old_temp",
            "TEMP": r"C:\new_temp",
            "Tmp": r"C:\tmp",
            "SystemDrive": "C:",
            "Secret": "should-not-pass",
        }
        filtered = acw._build_child_env(caller, svc=self.svc)  # noqa: SLF001
        upper_keys = [k.upper() for k in filtered]
        self.assertEqual(len(upper_keys), len(set(upper_keys)))
        by_upper = {k.upper(): v for k, v in filtered.items()}
        self.assertEqual(by_upper["SYSTEMROOT"], r"C:\Windows")
        self.assertEqual(by_upper["WINDIR"], r"C:\Windows")
        self.assertEqual(by_upper["TEMP"], r"C:\new_temp")
        self.assertEqual(by_upper["TMP"], r"C:\tmp")
        self.assertEqual(by_upper["SYSTEMDRIVE"], "C:")
        self.assertEqual(by_upper["PYTHONNOUSERSITE"], "1")
        self.assertNotIn("SECRET", by_upper)
        self.assertEqual(upper_keys, sorted(upper_keys))

    def test_format_env_block_sorted_nul_separated_double_nul_end(self) -> None:
        """CREATE_UNICODE_ENVIRONMENT block is case-insensitively sorted, NUL-separated, double-NUL terminated."""
        block = acw._format_env_block(  # noqa: SLF001
            {
                "WINDIR": r"C:\Windows",
                "SystemRoot": r"C:\Windows",
                "TEMP": r"C:\t",
                "PYTHONNOUSERSITE": "1",
            }
        )
        self.assertTrue(block.endswith("\0\0"))
        entries = block[:-2].split("\0")
        self.assertEqual(
            entries,
            [
                "PYTHONNOUSERSITE=1",
                r"SystemRoot=C:\Windows",
                r"TEMP=C:\t",
                r"WINDIR=C:\Windows",
            ],
        )
        self.assertEqual(acw._format_env_block({}), "\0\0")  # noqa: SLF001

    def test_create_process_failure_logs_winerror_and_records_admin_detail_not_user_text(self) -> None:
        """Forced CreateProcessW failure records GetLastError (e.g. 203) in log and admin record, not in user text."""
        acw.clear_pending_cleanup_failures()
        acw.clear_last_launch_failure()
        self.addCleanup(acw.clear_pending_cleanup_failures)
        self.addCleanup(acw.clear_last_launch_failure)

        fake_k32 = mock.MagicMock()
        fake_k32.InitializeProcThreadAttributeList.return_value = True
        fake_k32.UpdateProcThreadAttribute.return_value = True
        fake_k32.CreateProcessW.return_value = False
        fake_k32.GetLastError.return_value = 203

        real_cfg = self.svc.load()  # load BEFORE kernel32 is mocked: path_allow calls GetDriveTypeW on it

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            work.mkdir()
            with (
                mock.patch.object(self.svc, "load", return_value=real_cfg),
                mock.patch.object(acw, "_create_or_derive_profile", return_value=(None, "S-1-15-2-99")),
                mock.patch.object(
                    acw,
                    "_grant_acl",
                    side_effect=lambda p, *_a, **_kw: acw.AclGrant(path=p, sid_str="S-1-15-2-99", rights="(M)", is_dir=True),
                ),
                mock.patch.object(acw, "_revoke_acl", return_value=True),
                mock.patch.object(acw, "_delete_profile", return_value=0),
                mock.patch.object(acw, "_create_inheritable_pipe", return_value=(10, 11)),
                mock.patch.object(acw, "_set_non_inheritable"),
                mock.patch.object(acw, "_close_handle"),
                mock.patch("ctypes.windll.kernel32", fake_k32),
                self.assertLogs(acw._LOG, level="ERROR") as log_ctx,  # noqa: SLF001
            ):
                with self.assertRaises(DocRefusal) as ctx:
                    acw.launch_worker(
                        executable=self.python_exe,
                        args=["-B", "-c", "pass"],
                        runtime_dirs=[],
                        model_dirs=[],
                        input_dirs=[],
                        work_dir=work,
                        svc=self.svc,
                    )

            self.assertEqual(ctx.exception.message_id, "MSG-DOC-12")
            self.assertNotIn("203", str(ctx.exception))
            self.assertTrue(any("203" in line for line in log_ctx.output), log_ctx.output)
            rec = acw.get_last_launch_failure()
            self.assertIsNotNone(rec)
            self.assertEqual(rec["winerror"], 203)

    def test_child_cannot_import_planted_user_site_package(self) -> None:
        """A planted package under APPDATA/Python/Python312/site-packages is NOT importable in the worker child."""
        if os.name != "nt":
            self.skipTest("Windows AppContainer test")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"
            inputs = root / "inputs"
            fake_appdata = root / "appdata"
            pkg_dir = fake_appdata / "Python" / "Python312" / "site-packages" / "autorag_planted_pkg"
            work.mkdir()
            inputs.mkdir()
            pkg_dir.mkdir(parents=True)
            (pkg_dir / "__init__.py").write_text("PLANTED = True\n", encoding="utf-8")
            script = inputs / "probe_user_site.py"
            script.write_text(
                "import json, os, site, sys\n"
                "try:\n"
                "    import autorag_planted_pkg\n"
                "    imported = True\n"
                "except ImportError:\n"
                "    imported = False\n"
                "sys.stdout.write(json.dumps({\n"
                "    'imported': imported,\n"
                "    'pythonnousersite': os.environ.get('PYTHONNOUSERSITE'),\n"
                "    'enable_user_site': site.ENABLE_USER_SITE,\n"
                "}) + '\\n')\n"
                "sys.stdout.flush()\n",
                encoding="utf-8",
            )
            child_env = dict(os.environ)
            child_env["APPDATA"] = str(fake_appdata)
            worker = acw.launch_worker(
                executable=self.python_exe,
                args=["-B", "-u", str(script)],
                runtime_dirs=[self.python_exe.parent],
                model_dirs=[],
                input_dirs=[inputs, fake_appdata],
                work_dir=work,
                env=child_env,
                svc=self.svc,
            )
            try:
                reply = json.loads(worker.read_line(timeout_sec=15.0))
                rc = worker.wait(timeout_sec=15.0)
            finally:
                worker.teardown()

            self.assertEqual(rc, 0)
            self.assertFalse(reply["imported"])
            self.assertEqual(reply["pythonnousersite"], "1")
            self.assertFalse(reply["enable_user_site"])

    def test_child_blocks_pythonpath_user_site_and_secret_env(self) -> None:
        """Planted PYTHONPATH package, user-site package, secret token, and proxy var are all absent/blocked in the worker child."""
        if os.name != "nt":
            self.skipTest("Windows AppContainer test")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"
            inputs = root / "inputs"
            pp_dir = root / "pp_dir"
            pp_pkg = pp_dir / "autorag_planted_pp"
            fake_appdata = root / "appdata"
            us_pkg = fake_appdata / "Python" / "Python312" / "site-packages" / "autorag_planted_us"
            work.mkdir()
            inputs.mkdir()
            pp_pkg.mkdir(parents=True)
            us_pkg.mkdir(parents=True)
            (pp_pkg / "__init__.py").write_text("PLANTED = True\n", encoding="utf-8")
            (us_pkg / "__init__.py").write_text("PLANTED = True\n", encoding="utf-8")
            script = inputs / "probe_allowlist_env.py"
            script.write_text(
                "import json, os, site, sys\n"
                "def _try_import(name):\n"
                "    try:\n"
                "        __import__(name)\n"
                "        return True\n"
                "    except ImportError:\n"
                "        return False\n"
                "sys.stdout.write(json.dumps({\n"
                "    'pp_imported': _try_import('autorag_planted_pp'),\n"
                "    'us_imported': _try_import('autorag_planted_us'),\n"
                "    'secret_present': 'AUTORAG_TEST_SECRET' in os.environ,\n"
                "    'proxy_present': 'HTTP_PROXY' in os.environ,\n"
                "    'pythonpath_present': 'PYTHONPATH' in os.environ,\n"
                "    'appdata_present': 'APPDATA' in os.environ,\n"
                "    'pythonnousersite': os.environ.get('PYTHONNOUSERSITE'),\n"
                "    'enable_user_site': site.ENABLE_USER_SITE,\n"
                "}) + '\\n')\n"
                "sys.stdout.flush()\n",
                encoding="utf-8",
            )
            child_env = dict(os.environ)
            child_env["PYTHONPATH"] = str(pp_dir)
            child_env["APPDATA"] = str(fake_appdata)
            child_env["AUTORAG_TEST_SECRET"] = "top-secret-value"
            child_env["HTTP_PROXY"] = "http://proxy.internal:8080"
            worker = acw.launch_worker(
                executable=self.python_exe,
                args=["-B", "-u", str(script)],
                runtime_dirs=[self.python_exe.parent],
                model_dirs=[],
                input_dirs=[inputs, pp_dir, fake_appdata],
                work_dir=work,
                env=child_env,
                svc=self.svc,
            )
            try:
                reply = json.loads(worker.read_line(timeout_sec=15.0))
                rc = worker.wait(timeout_sec=15.0)
            finally:
                worker.teardown()

            self.assertEqual(rc, 0)
            self.assertFalse(reply["pp_imported"])
            self.assertFalse(reply["us_imported"])
            self.assertFalse(reply["secret_present"])
            self.assertFalse(reply["proxy_present"])
            self.assertFalse(reply["pythonpath_present"])
            self.assertFalse(reply["appdata_present"])
            self.assertEqual(reply["pythonnousersite"], "1")
            self.assertFalse(reply["enable_user_site"])

    def test_real_worker_reads_docx_pdf_xlsx_with_allowlist_env(self) -> None:
        """Real AppContainer worker with allow-listed env still starts and reads one DOCX, PDF, and XLSX."""
        if os.name != "nt":
            self.skipTest("Windows AppContainer test")
        from autorag.tests.fixtures.g6 import builders

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"
            inputs = root / "inputs"
            work.mkdir()
            inputs.mkdir()
            docx_path = builders.make_docx(
                inputs / "sample.docx",
                title="Worker DOCX",
                headings_and_bodies=[("Heading", "docx allowlist body")],
            )
            pdf_path = builders.make_text_pdf(
                inputs / "sample.pdf",
                pages=["pdf allowlist page one"],
            )
            xlsx_path = builders.make_xlsx(
                inputs / "sample.xlsx",
                sheets={"Summary": [["Metric", "Val"], ["AllowListRow", 42]]},
            )
            script = inputs / "read_docs_worker.py"
            script.write_text(
                "import json, sys\n"
                "import docx, openpyxl, pypdfium2\n"
                "req = json.loads(sys.stdin.readline())\n"
                "d = docx.Document(req['docx'])\n"
                "docx_text = ' '.join(p.text for p in d.paragraphs if p.text.strip())\n"
                "pdf = pypdfium2.PdfDocument(req['pdf'])\n"
                "try:\n"
                "    pg = pdf[0]\n"
                "    tp = pg.get_textpage()\n"
                "    try:\n"
                "        pdf_text = str(tp.get_text_range() or '').strip()\n"
                "    finally:\n"
                "        tp.close()\n"
                "        pg.close()\n"
                "finally:\n"
                "    pdf.close()\n"
                "wb = openpyxl.load_workbook(req['xlsx'], data_only=True, read_only=True)\n"
                "try:\n"
                "    ws = wb.active\n"
                "    xlsx_vals = [str(c) for row in ws.iter_rows(values_only=True) for c in row if c is not None]\n"
                "finally:\n"
                "    wb.close()\n"
                "sys.stdout.write(json.dumps({'docx': docx_text, 'pdf': pdf_text, 'xlsx': ' '.join(xlsx_vals)}) + '\\n')\n"
                "sys.stdout.flush()\n",
                encoding="utf-8",
            )
            worker = acw.launch_worker(
                executable=self.python_exe,
                args=["-B", "-u", str(script)],
                runtime_dirs=[self.python_exe.parent],
                model_dirs=[],
                input_dirs=[inputs],
                work_dir=work,
                svc=self.svc,
            )
            try:
                worker.write_line(
                    json.dumps(
                        {
                            "docx": str(docx_path),
                            "pdf": str(pdf_path),
                            "xlsx": str(xlsx_path),
                        }
                    )
                )
                reply = json.loads(worker.read_line(timeout_sec=30.0))
                rc = worker.wait(timeout_sec=15.0)
            finally:
                worker.teardown()

            self.assertEqual(rc, 0)
            self.assertIn("docx allowlist body", reply["docx"])
            self.assertIn("pdf allowlist page one", reply["pdf"])
            self.assertIn("AllowListRow", reply["xlsx"])


if __name__ == "__main__":
    unittest.main()
