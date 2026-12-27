"""G9: the llama-server child is started offline, with no download arguments or download-related environment.

These tests prove only that. They do NOT prove that the native child cannot open a connection: that preventive blocking is
HOLD-G9-7-NATIVE-CHILD (open, bound to S1-N job limit 1; see PROJECT_HQ/BACKLOG.md BL-G9-02). Do not read them as closing it.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from autorag.engine.config import ConfigService
from autorag.engine.model_adapter import (
    LlamaServerProcess,
    ModelAdapterError,
    build_llama_command,
    build_llama_env,
    sanitize_llama_args,
)
from autorag.tools.manifest import sha256_file

_PINNED_EXE = Path(__file__).resolve().parents[2] / "autorag_staging" / "llama_cpp" / "llama-server.exe"
_MAIN_EXE = Path(r"C:\Users\lenovo\Desktop\Auto_RAG\autorag_staging\llama_cpp\llama-server.exe")

_HOSTILE_ENV = {
    "LLAMA_ARG_MODEL_URL": "https://models.invalid/x.gguf",
    "LLAMA_ARG_HF_REPO": "someone/model",
    "LLAMA_ARG_DOCKER_REPO": "ai/model",
    "LLAMA_ARG_MMPROJ_URL": "https://models.invalid/p.gguf",
    "LLAMA_ARG_OFFLINE": "0",
    "HF_TOKEN": "hf_secret_canary",
    "HF_ENDPOINT": "https://hf-mirror.invalid",
    "HF_HOME": "C:/hf",
    "HTTPS_PROXY": "http://proxy.invalid:3128",
    "PATH": os.environ.get("PATH", ""),
}


class TestLlamaChild(unittest.TestCase):
    def test_native_child_prevention_is_an_open_named_hold(self) -> None:
        import inspect

        doc = inspect.getdoc(build_llama_command) or ""
        self.assertIn("HOLD-G9-7-NATIVE-CHILD", doc)
        self.assertNotIn("closed", doc.lower())

    def test_command_is_offline_and_has_only_the_pinned_model(self) -> None:
        cmd = build_llama_command(
            Path("llama-server.exe"), host="127.0.0.1", port=1234, gguf_path=Path("model.gguf"),
            ctx_size=512, threads=2, cors_origins="http://127.0.0.1",
        )
        self.assertIn("--offline", cmd)
        self.assertEqual(cmd.count("--model"), 1)
        self.assertEqual(cmd[cmd.index("--model") + 1], str(Path("model.gguf")))
        self.assertFalse([t for t in cmd if "://" in t and not t.startswith("http://127.0.0.1")])

    def test_injected_download_arguments_are_stripped_with_their_values(self) -> None:
        dirty = [
            "llama-server.exe", "--model", "m.gguf", "-hf", "user/model", "--model-url", "https://x.invalid/m.gguf",
            "-mmu", "https://x.invalid/p.gguf", "--hf-repo", "a/b", "-dr", "ai/m", "-hft", "tok", "--threads", "2",
            "--hf-repo-draft", "c/d", "--sneaky", "https://y.invalid/z",
        ]
        clean = sanitize_llama_args(dirty)
        for banned in ("-hf", "--model-url", "-mmu", "--hf-repo", "-dr", "-hft", "--hf-repo-draft", "user/model", "tok"):
            self.assertNotIn(banned, clean)
        self.assertFalse([t for t in clean if "://" in t])
        self.assertIn("--model", clean)
        self.assertIn("m.gguf", clean)
        self.assertIn("--threads", clean)

    def test_child_env_has_no_llama_arg_or_hf_variables_and_no_proxy(self) -> None:
        env = build_llama_env(dict(_HOSTILE_ENV))
        self.assertEqual([k for k in env if k.upper().startswith(("LLAMA_ARG_", "HF_"))], [])
        self.assertNotIn("HTTPS_PROXY", env)
        self.assertEqual(env["NO_PROXY"], "*")
        self.assertIn("PATH", env)

    def test_start_passes_the_clean_command_and_env_to_the_child(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "llama-server.exe"
            gguf = Path(tmp) / "m.gguf"
            exe.write_bytes(b"exe")
            gguf.write_bytes(b"gguf")
            seen: dict[str, object] = {}

            class _FakeProc:
                returncode = 1
                stderr = stdout = None
                _handle = 0  # wo-aijoin-6 (71b62d67): the server is put in its own job; the job call is replaced below

                def poll(self) -> int:
                    return 1

            def fake_popen(cmd: list[str], **kwargs: object) -> _FakeProc:
                seen["cmd"], seen["env"] = cmd, kwargs["env"]
                return _FakeProc()

            proc = LlamaServerProcess(
                llama_exe=exe, expected_llama_sha256=sha256_file(exe), gguf_path=gguf,
                expected_gguf_sha256=sha256_file(gguf), host="127.0.0.1", ctx_size=512, threads=1,
                cors_origins="http://127.0.0.1", health_timeout_sec=5.0, health_poll_sec=0.05,
                shutdown_timeout_sec=1.0, kill_wait_sec=1.0, port=18999,
            )
            with patch.dict(os.environ, _HOSTILE_ENV, clear=False), patch.object(subprocess, "Popen", fake_popen), \
                    patch("autorag.engine.model_adapter.assign_job_object", lambda *args, **kwargs: None), \
                    patch("autorag.engine.model_adapter.resume_suspended_process", lambda *args, **kwargs: None):
                with self.assertRaises(ModelAdapterError):
                    proc.start()
            cmd = list(seen["cmd"])  # type: ignore[arg-type]
            env = dict(seen["env"])  # type: ignore[arg-type]
            self.assertIn("--offline", cmd)
            self.assertEqual(cmd.count("--model"), 1)
            self.assertEqual(cmd[cmd.index("--model") + 1], str(gguf))
            self.assertEqual([k for k in env if k.upper().startswith(("LLAMA_ARG_", "HF_"))], [])
            self.assertNotIn("HTTPS_PROXY", env)

    def test_pinned_build_help_lists_the_offline_option(self) -> None:
        exe = _PINNED_EXE if _PINNED_EXE.is_file() else _MAIN_EXE
        if not exe.is_file():
            self.skipTest("pinned llama-server build not staged on this machine")
        out = subprocess.run([str(exe), "--help"], capture_output=True, text=True, timeout=60).stdout
        offline = ConfigService().engine_setting("g9_security", "llama_offline_flag")
        self.assertIn(str(offline), out)


if __name__ == "__main__":
    unittest.main()
