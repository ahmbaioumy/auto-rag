"""Tests for PM order w2ai: model folder, test result, --parallel slots, context overflow, total-context memory."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import httpx

from autorag.engine.app_model import (
    AppModelService,
    context_memory_bytes,
    memory_fit,
    validate_model_folder,
)
from autorag.engine.config import ConfigService
from autorag.engine.model_adapter import (
    LlamaServerProcess,
    LocalModelAdapter,
    ModelAdapterError,
    ModelSlotConfig,
    build_llama_command,
)


class _Vault:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def get(self, key: str) -> str | None:
        return self.values.get(key)

    def set(self, key: str, value: str) -> None:
        self.values[key] = value

    def delete(self, key: str) -> None:
        self.values.pop(key, None)


class _Cfg:
    """Minimal ConfigService stand-in backed by real strings/defaults for w2.ai."""

    def __init__(self, settings_path: Path | None = None, **values: object) -> None:
        self._svc = ConfigService()
        self._settings_path = settings_path
        self.values = {"model.context_tokens": 2048, "model.source": "local", **values}

    def load(self) -> "_Cfg":
        return self

    def get(self, key: str) -> object:
        return self.values.get(key)

    def settings_file(self) -> Path | None:
        return self._settings_path

    def engine_setting(self, group: str, key: str) -> object:
        if group == "w2.ai":
            return self._svc.engine_setting(group, key)
        if group == "app_model":
            return {
                "model_folder": "models",
                "memory_reserve_bytes": 64,
                "min_model_bytes": 10,
                "tight_memory_ratio": 0.85,
                "fingerprint_file_name": "model-test-fingerprint.json",
                "api_key_slot": "company_model_api_key",
                "cpu_threads": 2,
                "cors_origins": "localhost",
                "health_timeout_sec": 3,
                "health_poll_sec": 0.01,
                "shutdown_timeout_sec": 1,
                "kill_wait_sec": 1,
                "log_file_name": "model-server.log",
                "port_attempts": 1,
                "runtime_categories": ["llm_binary"],
                "llama_executable_relpath": "llama_cpp/llama-server.exe",
                "health_freshness_sec": 300,
                "health_failures_before_dead": 3,
            }.get(key)
        return self._svc.engine_setting(group, key)

    def safety_floor(self, key: str) -> object:
        return self._svc.safety_floor(key)

    def get_message(self, key: str, **values: object) -> str:
        return self._svc.get_message(key, **values)

    def save(self, update: dict[str, object]) -> "_Cfg":
        for k, v in dict(update.get("model", {})).items():  # type: ignore[arg-type]
            self.values["model." + k] = v
        return self


class _Adapter:
    def complete_json(self, *_args: object, **_kwargs: object) -> dict[str, object]:
        return {"parsed": {"status": "ready", "text": "one two three"}}


class W2AiFolderTests(unittest.TestCase):
    def test_validate_model_folder_refuses_each_reason(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a_file = root / "not_a_dir.gguf"
            a_file.write_bytes(b"x")

            self.assertEqual(validate_model_folder("")[1], "w2.ai.folder.empty")
            self.assertEqual(validate_model_folder("   ")[1], "w2.ai.folder.empty")
            self.assertEqual(validate_model_folder(r"\\server\share\models")[1], "w2.ai.folder.network")
            self.assertEqual(validate_model_folder("//server/share/models")[1], "w2.ai.folder.network")
            self.assertEqual(validate_model_folder(r"\\?\UNC\server\share")[1], "w2.ai.folder.network")
            self.assertEqual(validate_model_folder("relative/models")[1], "w2.ai.folder.not_absolute")
            self.assertEqual(validate_model_folder(str(root / "does_not_exist"))[1], "w2.ai.folder.missing")
            self.assertEqual(validate_model_folder(a_file)[1], "w2.ai.folder.not_dir")

            with mock.patch("autorag.engine.app_model.os.scandir", side_effect=PermissionError("denied")):
                self.assertEqual(validate_model_folder(root)[1], "w2.ai.folder.unreadable")

    def test_set_folder_persists_across_restart_and_lists_without_copying(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            chosen = Path(tmp) / "external_models"
            sub = chosen / "sub_dir"
            sub.mkdir(parents=True)
            (chosen / "good.gguf").write_bytes(b"x" * 20)
            (chosen / "tiny.gguf").write_bytes(b"x" * 2)
            (chosen / "ignore.txt").write_text("nope", encoding="utf-8")
            settings_file = data_dir / "settings.yaml"
            cfg = _Cfg(settings_path=settings_file)

            svc1 = AppModelService(
                config_service=cfg, egress_guard=mock.Mock(), audit_store=None,
                vault=_Vault(), data_dir=data_dir, memory_probe=lambda: 10**12,
            )
            self.assertEqual(svc1.model_folder(), data_dir / "models")
            ok, reason = svc1.set_model_folder(r"\\server\share")
            self.assertFalse(ok)
            self.assertEqual(reason, "w2.ai.folder.network")
            self.assertEqual(svc1.model_folder(), data_dir / "models")

            ok, reason = svc1.set_model_folder(chosen)
            self.assertTrue(ok)
            self.assertIsNone(reason)
            self.assertFalse((data_dir / "models" / "good.gguf").exists())

            # Simulate restart: fresh service reads persisted folder choice.
            svc2 = AppModelService(
                config_service=cfg, egress_guard=mock.Mock(), audit_store=None,
                vault=_Vault(), data_dir=data_dir, memory_probe=lambda: 10**12,
            )
            self.assertEqual(svc2.model_folder(), chosen)
            listing = svc2.list_folder(chosen)
            self.assertIsNone(listing["error_id"])
            self.assertEqual(listing["folders"], ("sub_dir",))
            names = [f["name"] for f in listing["files"]]
            self.assertEqual(names, ["good.gguf", "tiny.gguf"])
            by_name = {f["name"]: f for f in listing["files"]}
            self.assertFalse(by_name["good.gguf"]["broken"])
            self.assertTrue(by_name["tiny.gguf"]["broken"])
            self.assertEqual(by_name["good.gguf"]["fits"], "yes")


class W2AiTestResultAndRestartTests(unittest.TestCase):
    def test_saved_untested_choice_never_shows_working_after_restart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            model = data_dir / "models" / "sample.gguf"
            model.parent.mkdir(parents=True)
            model.write_bytes(b"m" * 20)
            cfg = _Cfg(settings_path=data_dir / "settings.yaml", **{"model.model_file": str(model)})

            svc = AppModelService(
                config_service=cfg, egress_guard=mock.Mock(), audit_store=None,
                vault=_Vault(), data_dir=data_dir, memory_probe=lambda: 10**12,
            )
            # Before any test runs, status must never be working.
            snap_before = svc.snapshot()
            self.assertEqual(snap_before["test_result"]["status"], "untested")
            self.assertNotEqual(snap_before["state"], "ready")

            # After restart initialization without fingerprint, fails with FILE-CHANGED, never working.
            svc._initialize("local", str(model), None)  # noqa: SLF001
            snap_after = svc.snapshot()
            self.assertEqual(snap_after["test_result"]["status"], "failed")
            self.assertEqual(snap_after["test_result"]["reason_id"], "UI-ADMIN-MODEL-FILE-CHANGED")
            self.assertTrue(snap_after["test_result"]["action"])

    def test_working_test_result_includes_model_seconds_and_wps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            data_dir.mkdir(parents=True)
            cfg = _Cfg(settings_path=data_dir / "settings.yaml")
            svc = AppModelService(
                config_service=cfg, egress_guard=mock.Mock(), audit_store=None,
                vault=_Vault(), data_dir=data_dir,
                local_candidate_factory=lambda **_kw: (None, _Adapter()),
                memory_probe=lambda: 10**12,
            )
            svc._start_monitor = lambda: None  # noqa: SLF001
            self.assertTrue(svc.test_choice(source="local", model_file=Path("small.gguf")))
            tr = svc.snapshot()["test_result"]
            self.assertEqual(tr["status"], "working")
            self.assertEqual(tr["model_name"], "small")
            self.assertIsNotNone(tr["seconds"])
            self.assertIsNotNone(tr["words_per_second"])
            self.assertIn("small", tr["text"])


class W2AiParallelAndMemoryTests(unittest.TestCase):
    def test_build_llama_command_adds_parallel_flag(self) -> None:
        cmd = build_llama_command(
            Path("llama-server.exe"), host="127.0.0.1", port=8080,
            gguf_path=Path("m.gguf"), ctx_size=4096, threads=2,
            cors_origins="localhost", parallel=2, config_service=ConfigService(),
        )
        idx = cmd.index("--parallel")
        self.assertEqual(cmd[idx + 1], "2")

    def test_probe_server_slots_flags_below_need_and_logs(self) -> None:
        proc = LlamaServerProcess.__new__(LlamaServerProcess)
        proc.base_url = "http://127.0.0.1:8080"
        proc.parallel = 2
        proc.ctx_size = 4096
        proc.config_service = ConfigService()
        proc.server_slots = None
        proc.server_ctx_per_slot = None
        proc.server_notice = None

        transport = httpx.MockTransport(lambda req: (
            httpx.Response(200, json=[{"id": 0, "n_ctx": 1024}])
            if req.url.path == "/slots"
            else httpx.Response(200, json={"total_slots": 1, "default_generation_settings": {"n_ctx": 1024}})
        ))
        with httpx.Client(transport=transport) as client, self.assertLogs("autorag.engine.model_adapter", level="WARNING") as logs:
            proc._probe_server_slots(client)  # noqa: SLF001

        self.assertEqual(proc.server_slots, 1)
        self.assertEqual(proc.server_ctx_per_slot, 1024)
        self.assertIsNotNone(proc.server_notice)
        self.assertIn("1", proc.server_notice or "")
        self.assertIn("1024", proc.server_notice or "")
        self.assertIn("2", proc.server_notice or "")
        self.assertIn("2048", proc.server_notice or "")
        self.assertTrue(any("model_slots_below_need" in msg for msg in logs.output))

    def test_complete_json_overflow_is_logged_and_gives_true_sentence(self) -> None:
        from autorag.engine.egress_guard import EgressGuard

        with tempfile.TemporaryDirectory() as tmp:
            svc = ConfigService()
            guard = EgressGuard.from_config(
                svc.load(), config_service=svc,
                audit_db_path=Path(tmp) / "audit.sqlite",
                last_block_path=Path(tmp) / "block.json",
            )
            slot = ModelSlotConfig(
                slot_name="s", engine_type="bundled_llama_cpp", endpoint_url="http://127.0.0.1:18111",
                model_id="m", ctx_size=128, temperature=0.0, max_tokens=64,
                request_timeout_sec=5.0, malformed_output_retries=0, pending_limit=1, max_concurrent_requests=1,
            )
            adapter = LocalModelAdapter(slot, guard, config_service=svc,
                                        transport=httpx.MockTransport(lambda _r: httpx.Response(500)))
            with self.assertLogs("autorag.engine.model_adapter", level="WARNING") as logs:
                with self.assertRaises(ModelAdapterError) as ctx:
                    adapter.complete_json("word " * 200, {"status"}, max_tokens=64)
            self.assertIn("exceeds one slot", str(ctx.exception))
            self.assertIn("128", str(ctx.exception))
            self.assertTrue(any("model_context_overflow" in msg for msg in logs.output))

    def test_memory_check_uses_total_context(self) -> None:
        extra = context_memory_bytes(2048 * 2, 131072)
        self.assertEqual(memory_fit(100, 100 + 64 + extra - 1, 64, 0.85, extra_bytes=extra), "no")
        self.assertEqual(memory_fit(100, 100 + 64 + extra + 1000000000, 64, 0.85, extra_bytes=extra), "yes")
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            data_dir.mkdir(parents=True)
            cfg = _Cfg(settings_path=data_dir / "settings.yaml", **{"model.context_tokens": 2048})
            svc = AppModelService(
                config_service=cfg, egress_guard=mock.Mock(), audit_store=None,
                vault=_Vault(), data_dir=data_dir, memory_probe=lambda: 10**12,
            )
            snap = svc.snapshot()
            self.assertEqual(snap["parallel_slots"], 2)
            self.assertEqual(snap["context_per_request"], 2048)
            self.assertEqual(snap["total_context"], 4096)


if __name__ == "__main__":
    unittest.main()
