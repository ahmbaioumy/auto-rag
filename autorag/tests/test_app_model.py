"""App-owned model lifecycle, candidate activation, and shared thinking settings."""

from __future__ import annotations

import secrets
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from autorag.engine.app_model import AppModelService
from autorag.engine.config import ConfigService
from autorag.engine.stop_errors import ModelEmptyAnswerError


_KEY_SLOT = ConfigService().engine_setting("app_model", "api_key_slot")


class _Config:
    def __init__(self, values=None):
        self.values = values or {}

    def load(self):
        return self

    def get(self, key):
        return self.values.get(key)

    def engine_setting(self, group, key):
        return {"model_folder": "models", "memory_reserve_bytes": 64,
                "restart_limit": 2, "port_attempts": 3, "log_limit_bytes": 256,
                "cpu_threads": 2, "health_timeout_sec": 3,
                "health_poll_sec": 0.01, "shutdown_timeout_sec": 1,
                "health_freshness_sec": 30, "health_check_every_sec": 10, "health_failures_before_dead": 3,
                "fingerprint_file_name": "model-test-fingerprint.json",
                "win32_create_suspended_flag": 4,
                "kill_wait_sec": 1, "log_file_name": "model-server.log",
                "llama_executable_relpath": "llama_cpp/llama-server.exe",
                "test_prompt_id": "UI-ADMIN-MODEL-TEST-PROMPT", "monitor_poll_seconds": 0.01,
                "tight_memory_ratio": 0.85, "min_model_bytes": 10,
                "api_key_slot": _KEY_SLOT}.get(key)

    def safety_floor(self, key):
        return "127.0.0.1"

    def get_message(self, key, **values):
        return key.format(**values)

    def save(self, value):
        self.values.update({"model." + key: val for key, val in value.get("model", {}).items()})
        return self


class _Vault:
    def __init__(self):
        self.values = {}

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value):
        self.values[key] = value

    def delete(self, key):
        self.values.pop(key, None)


class _Server:
    def __init__(self, *, port=8123, fail=False, **_kwargs):
        self.port = port
        self.base_url = "http://127.0.0.1:{}".format(port)
        self.fail = fail
        self.stopped = False

    def start(self):
        if self.fail:
            raise RuntimeError("server did not start")
        return self.base_url

    def stop(self):
        self.stopped = True
        return True


class _Adapter:
    def __init__(self, *, fail=False, **_kwargs):
        self.fail = fail
        self.calls = 0

    def complete_json(self, prompt, required_keys, schema_name, **_kwargs):
        self.calls += 1
        allowed = (_kwargs.get("schema") or {}).get("properties", {}).get("status", {}).get("enum")
        if allowed != ["ready"]:
            raise AssertionError("the connection test lets the model write another word")
        # a small model that thinks first writes hundreds of tokens; a slow PC then runs out of the time limit
        if _kwargs.get("template_args") != {"enable_thinking": False}:
            raise AssertionError("the connection test lets the model think")
        if self.fail:
            raise RuntimeError("connection test failed")
        if not prompt or required_keys != {"status"} or not schema_name:
            raise AssertionError("unexpected connection-test request")
        return {"parsed": {"status": "ready"}}


class AppModelTests(unittest.TestCase):
    def test_connection_test_records_elapsed_seconds_and_words_per_second(self):
        service = AppModelService(config_service=_Config({"model.context_tokens": 512}), egress_guard=mock.Mock(), audit_store=None,
                                  vault=_Vault(), data_dir=Path("/app"), local_candidate_factory=lambda **_kw: (None, _Adapter()))
        self.addCleanup(service.stop)
        service._start_monitor = lambda: None  # its thread would read the patched clock
        clock = iter((10.0, 10.5))
        with mock.patch("autorag.engine.app_model.time.monotonic", side_effect=lambda: next(clock, 10.5)):
            self.assertTrue(service.test_choice(source="local", model_file=Path("model.gguf")))
        self.assertEqual(service.snapshot()["test_seconds"], 0.5)
        self.assertEqual(service.snapshot()["test_words_per_second"], 2.0)

    def test_a_failed_test_shows_no_speed(self):
        service = AppModelService(config_service=_Config({"model.context_tokens": 512}), egress_guard=mock.Mock(), audit_store=None,
                                  vault=_Vault(), data_dir=Path("/app"),
                                  local_candidate_factory=lambda **_kw: (None, _Adapter(fail=True)))
        self.addCleanup(service.stop)
        self.assertFalse(service.test_choice(source="local", model_file=Path("model.gguf")))
        self.assertIsNone(service.snapshot()["test_seconds"])
        self.assertIsNone(service.snapshot()["test_words_per_second"])

    def test_timeout_missing_file_and_low_memory_keep_distinct_reasons(self):
        service = AppModelService(config_service=_Config({"model.context_tokens": 512}), egress_guard=mock.Mock(), audit_store=None,
                                  vault=_Vault(), data_dir=Path("/app"),
                                  local_candidate_factory=lambda **_kw: (_ for _ in ()).throw(TimeoutError()))
        self.addCleanup(service.stop)
        self.assertFalse(service.test_choice(source="local", model_file=Path("model.gguf")))
        self.assertEqual(service.snapshot()["reason_id"], "UI-ADMIN-MODEL-TIMEOUT")

        service.local_candidate_factory = lambda **_kw: (_ for _ in ()).throw(FileNotFoundError())
        self.assertFalse(service.test_choice(source="local", model_file=Path("missing.gguf")))
        self.assertEqual(service.snapshot()["reason_id"], "UI-ADMIN-MODEL-MISSING-FILE")

        service.local_candidate_factory = lambda **_kw: (_ for _ in ()).throw(MemoryError())
        self.assertFalse(service.test_choice(source="local", model_file=Path("large.gguf")))
        self.assertEqual(service.snapshot()["reason_id"], "UI-ADMIN-MODEL-MEMORY-LOW")

    def test_no_answer_has_its_own_reason(self):
        class EmptyAdapter(_Adapter):
            def complete_json(self, *_args, **_kwargs):
                raise ModelEmptyAnswerError("empty")

        service = AppModelService(config_service=_Config({"model.context_tokens": 512}), egress_guard=mock.Mock(), audit_store=None,
                                  vault=_Vault(), data_dir=Path("/app"),
                                  local_candidate_factory=lambda **_kw: (None, EmptyAdapter()))
        self.addCleanup(service.stop)
        self.assertFalse(service.test_choice(source="local", model_file=Path("model.gguf")))
        self.assertEqual(service.snapshot()["reason_id"], "UI-ADMIN-MODEL-EMPTY-CONTENT")

    def test_model_fingerprint_store_round_trips_hash_size_and_date(self):
        with tempfile.TemporaryDirectory() as folder:
            service = AppModelService(config_service=_Config(), egress_guard=mock.Mock(), audit_store=None,
                                      vault=_Vault(), data_dir=Path(folder), server_factory=_Server,
                                      adapter_factory=_Adapter)
            model = Path(folder) / "model.gguf"
            fingerprint = {"model_sha256": "pinned-hash", "model_size_bytes": 123,
                           "model_modified_ns": 456}
            service._store_fingerprint(model, fingerprint)  # noqa: SLF001
            self.assertEqual(service._stored_fingerprint(model), fingerprint)  # noqa: SLF001

    def test_no_model_is_a_normal_not_chosen_state(self):
        service = AppModelService(config_service=_Config(), egress_guard=mock.Mock(), audit_store=None,
                                  vault=_Vault(), data_dir=Path("/app"),
                                  server_factory=_Server, adapter_factory=_Adapter)
        service.start()
        self.assertEqual(service.snapshot()["state"], "not_chosen")
        self.assertIsNone(service.get_adapter())

    def test_choice_becomes_active_only_after_fixed_connection_test(self):
        cfg = _Config({"model.source": "local", "model.model_file": "model.gguf",
                       "model.context_tokens": 512, "model.temperature": 0.1,
                       "model.engine_type": "bundled_llama_cpp", "model.max_concurrent_requests": 1,
                       "model.pending_queue_max": 1, "model.request_timeout_sec": 2,
                       "model.malformed_output_retries": 1})
        service = AppModelService(config_service=cfg, egress_guard=mock.Mock(), audit_store=None,
                                  vault=_Vault(), data_dir=Path("/app"),
                                  server_factory=_Server, adapter_factory=_Adapter,
                                  local_candidate_factory=lambda **_kw: (_Server(), _Adapter()))
        self.addCleanup(service.stop)
        self.assertTrue(service.test_choice(source="local", model_file=Path("model.gguf")))
        self.assertEqual(service.snapshot()["state"], "ready")
        self.assertIsNotNone(service.get_adapter())

    def test_failed_replacement_keeps_previous_adapter_active(self):
        cfg = _Config({"model.source": "local", "model.model_file": "model.gguf",
                       "model.context_tokens": 512, "model.temperature": 0.1,
                       "model.engine_type": "bundled_llama_cpp", "model.max_concurrent_requests": 1,
                       "model.pending_queue_max": 1, "model.request_timeout_sec": 2,
                       "model.malformed_output_retries": 1})
        candidates = iter(((_Server(), _Adapter()), (_Server(), _Adapter(fail=True))))
        service = AppModelService(config_service=cfg, egress_guard=mock.Mock(), audit_store=None,
                                  vault=_Vault(), data_dir=Path("/app"),
                                  server_factory=_Server, adapter_factory=_Adapter,
                                  local_candidate_factory=lambda **_kw: next(candidates))
        self.addCleanup(service.stop)
        self.assertTrue(service.test_choice(source="local", model_file=Path("model.gguf")))
        active = service.get_adapter()
        self.assertFalse(service.test_choice(source="local", model_file=Path("other.gguf")))
        self.assertIs(service.get_adapter(), active)
        self.assertEqual(service.snapshot()["state"], "ready")
        self.assertTrue(service.snapshot()["reason_id"])

    def test_failed_replacement_rechecks_old_adapter_before_reporting_ready(self):
        cfg = _Config({"model.context_tokens": 512, "model.temperature": 0.1,
                       "model.engine_type": "bundled_llama_cpp", "model.max_concurrent_requests": 1,
                       "model.pending_queue_max": 1, "model.request_timeout_sec": 2,
                       "model.malformed_output_retries": 1})
        old = _Adapter()
        bad_candidate = _Adapter(fail=True)
        candidates = iter(((_Server(), old), (_Server(), bad_candidate)))
        service = AppModelService(config_service=cfg, egress_guard=mock.Mock(), audit_store=None,
                                  vault=_Vault(), data_dir=Path("/app"), server_factory=_Server,
                                  adapter_factory=_Adapter, local_candidate_factory=lambda **_kw: next(candidates))
        self.addCleanup(service.stop)
        self.assertTrue(service.test_choice(source="local", model_file=Path("model.gguf")))
        old.calls = 0
        old.fail = True
        self.assertFalse(service.test_choice(source="local", model_file=Path("other.gguf")))
        self.assertGreater(old.calls, 0)
        self.assertEqual(service.snapshot()["state"], "failed")
        self.assertIsNone(service.answering_adapter())

    def test_stale_health_check_is_repeated_before_an_adapter_answers(self):
        cfg = _Config({"model.context_tokens": 512, "model.temperature": 0.1,
                       "model.engine_type": "bundled_llama_cpp", "model.max_concurrent_requests": 1,
                       "model.pending_queue_max": 1, "model.request_timeout_sec": 2,
                       "model.malformed_output_retries": 1})
        adapter = _Adapter()
        service = AppModelService(config_service=cfg, egress_guard=mock.Mock(), audit_store=None,
                                  vault=_Vault(), data_dir=Path("/app"), server_factory=_Server,
                                  adapter_factory=_Adapter,
                                  local_candidate_factory=lambda **_kw: (_Server(), adapter))
        self.addCleanup(service.stop)
        self.assertTrue(service.test_choice(source="local", model_file=Path("model.gguf")))
        adapter.fail = True
        service._healthy_at = 0  # noqa: SLF001 - make the saved check stale without waiting
        self.assertIsNone(service.answering_adapter())
        self.assertEqual(service.snapshot()["state"], "failed")
        self.assertEqual(service.snapshot()["reason_id"], "UI-ADMIN-MODEL-NOT-ANSWERING")

    def test_a_running_model_that_misses_a_check_is_busy_and_not_dead(self):
        with tempfile.TemporaryDirectory() as folder:
            service = AppModelService(config_service=_Config(), egress_guard=mock.Mock(), audit_store=None, vault=_Vault(),
                                                data_dir=Path(folder))
            running = mock.Mock(proc=mock.Mock(poll=lambda: None))
            service._state = "ready"
            self.assertFalse(service._not_answered(running))
            self.assertFalse(service._not_answered(running))
            self.assertEqual(service._state, "ready")
            self.assertTrue(service._not_answered(running))  # silent check after check: seen on the status page
            self.assertEqual(service._state, "failed")
            self.assertTrue(service._not_answered(mock.Mock(proc=mock.Mock(poll=lambda: 1))))

    def test_the_connection_test_does_not_fail_a_model_that_is_busy_reading(self):
        with tempfile.TemporaryDirectory() as folder:
            service = AppModelService(config_service=_Config(), egress_guard=mock.Mock(), audit_store=None, vault=_Vault(),
                                      data_dir=Path(folder))
            service._active_adapter = mock.Mock(busy=True)  # noqa: SLF001
            service._active_process = mock.Mock(proc=mock.Mock(poll=lambda: None))  # noqa: SLF001
            with mock.patch.object(service, "_test_adapter", side_effect=TimeoutError) as test:
                self.assertTrue(service.test_running())
                test.assert_not_called()
                service._active_process.proc.poll = lambda: 1  # noqa: SLF001 - a process that has ended is tested
                self.assertRaises(TimeoutError, service.test_running)

    def test_local_model_start_refuses_when_file_differs_from_saved_test_fingerprint(self):
        with tempfile.TemporaryDirectory() as folder:
            model = Path(folder) / "model.gguf"
            model.write_bytes(b"a complete model")
            cfg = _Config({"model.source": "local", "model.model_file": str(model),
                           "model.context_tokens": 512})
            (Path(folder) / "model-test-fingerprint.json").write_text(json.dumps({
                "model_path": str(model), "model_sha256": "stored-test-hash", "model_size_bytes": 12,
                "model_modified_ns": 1,
            }), encoding="utf-8")
            server = mock.Mock()
            service = AppModelService(config_service=cfg, egress_guard=mock.Mock(), audit_store=None,
                                      vault=_Vault(), data_dir=Path(folder), server_factory=server,
                                      adapter_factory=_Adapter, memory_probe=lambda: 10**12)
            service._initialize("local", str(model), None)  # noqa: SLF001
            self.assertEqual(service.snapshot()["state"], "failed")
            self.assertEqual(service.snapshot()["reason_id"], "UI-ADMIN-MODEL-FILE-CHANGED")
            server.assert_not_called()

    def test_company_key_is_saved_only_in_vault_and_model_state_hides_it(self):
        service = AppModelService(config_service=_Config({"model.company_api_enabled": True}),
                                  egress_guard=mock.Mock(), audit_store=None,
                                  vault=_Vault(), data_dir=Path("/app"),
                                  server_factory=_Server, adapter_factory=_Adapter,
                                  company_candidate_factory=lambda **_kw: (_Server(), _Adapter()))
        self.addCleanup(service.stop)
        typed = secrets.token_urlsafe()
        self.assertTrue(service.test_choice(source="company", endpoint="https://company.example/v1", api_key=typed))
        self.assertEqual(service.vault.get(service.api_key_slot), typed)
        self.assertNotIn(typed, repr(service.snapshot()))

    def test_the_company_server_lock_holds_for_a_hand_made_choice(self):
        """Sol r9s point 4 (PM ruling): off as delivered, and a choice sent without the page's field is still refused."""
        self.assertIs(ConfigService().load().get("model.company_api_enabled"), False)
        guard, asked = mock.Mock(), []
        service = AppModelService(config_service=_Config({"model.company_api_enabled": False}), egress_guard=guard,
                                  audit_store=None, vault=_Vault(), data_dir=Path("/app"), server_factory=_Server,
                                  adapter_factory=_Adapter, company_candidate_factory=lambda **kw: asked.append(kw))
        self.addCleanup(service.stop)
        self.assertFalse(service.test_choice(source="company", endpoint="https://10.0.0.5:443",
                                             api_key=secrets.token_urlsafe()))
        self.assertEqual((asked, guard.resolve_host_ipv4.call_count, service.vault.values), ([], 0, {}))

    def test_restart_limit_and_zero_context_are_rejected(self):
        service = AppModelService(config_service=_Config({"model.context_tokens": 0}),
                                  egress_guard=mock.Mock(), audit_store=None, vault=_Vault(),
                                  data_dir=Path("/app"), server_factory=_Server, adapter_factory=_Adapter)
        self.assertFalse(service.test_choice(source="local", model_file=Path("model.gguf")))
        self.assertEqual(service.snapshot()["state"], "failed")

    def test_port_collision_retries_only_up_to_configured_limit(self):
        from autorag.engine.model_adapter import LlamaServerProcess, ModelAdapterError

        class Server(LlamaServerProcess):
            def __init__(self, failures):
                self.port, self.host, self.port_attempts, self.base_url = 0, "127.0.0.1", 3, ""
                self.config_service = ConfigService()
                self.failures, self.ports = failures, []

            def _start_once(self):
                self.ports.append(self.port)
                if len(self.ports) <= self.failures:
                    raise ModelAdapterError("couldn't bind HTTP server socket")
                return "started"

            def _start_error_text(self):
                return ""

            def stop(self):
                return True

        once = Server(1)
        self.assertEqual(once.start(), "started")
        self.assertEqual(len(once.ports), 2)
        always = Server(99)
        with self.assertRaises(ModelAdapterError):
            always.start()
        self.assertEqual(len(always.ports), 3)

    def test_model_server_check_covers_only_its_own_files(self):
        import hashlib
        import json
        import tempfile

        from autorag.tools.manifest import ManifestVerificationError, verify_manifest

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "server.bin").write_bytes(b"abc")
            assets = [{"asset_id": "s", "category": "llm_binary", "local_path": "server.bin", "size_bytes": 3,
                       "sha256": hashlib.sha256(b"abc").hexdigest(), "code_licence": "MIT"},
                      {"asset_id": "w", "category": "wheel", "local_path": "absent.whl", "size_bytes": 1,
                       "sha256": "0" * 64, "code_licence": "MIT"}]
            listing = root / "list.json"
            listing.write_text(json.dumps({"assets": assets}), encoding="utf-8")
            anchor = root / "anchor"
            anchor.write_text(hashlib.sha256(listing.read_bytes()).hexdigest(), encoding="utf-8")
            verify_manifest(listing, anchor, root, categories=frozenset({"llm_binary"}))
            (root / "server.bin").write_bytes(b"abd")
            with self.assertRaises(ManifestVerificationError):
                verify_manifest(listing, anchor, root, categories=frozenset({"llm_binary"}))

    def test_memory_guard_uses_model_size_plus_reserve_before_start(self):
        cfg = _Config({"model.context_tokens": 512})
        server = mock.Mock()
        service = AppModelService(config_service=cfg, egress_guard=mock.Mock(), audit_store=None,
                                  vault=_Vault(), data_dir=Path("/app"), server_factory=server,
                                  adapter_factory=_Adapter, memory_probe=lambda: 100)
        with unittest.mock.patch.object(service, "_local_candidate", wraps=service._local_candidate):
            real_stat = Path.stat
            fake_stat = mock.Mock(st_size=100, st_mtime_ns=1)

            def model_size(path, *args, **kwargs):  # only the model file is faked: the settings files stay readable
                return fake_stat if path.name == "model.gguf" else real_stat(path, *args, **kwargs)

            with (unittest.mock.patch.object(Path, "stat", autospec=True, side_effect=model_size),
                  mock.patch("autorag.engine.app_model.sha256_file", return_value="model-hash")):
                self.assertFalse(service.test_choice(source="local", model_file=Path("model.gguf")))
        server.assert_not_called()
        seen = service.snapshot()
        self.assertEqual(seen["reason_id"], "UI-ADMIN-MODEL-MEMORY-LOW")
        self.assertEqual(seen["reason_values"], {"required": 164, "available": 100})

    def test_tiny_model_file_is_broken_and_never_shown_as_fitting(self):
        with tempfile.TemporaryDirectory() as folder:
            server = mock.Mock()
            service = AppModelService(config_service=_Config({"model.context_tokens": 4096}), egress_guard=mock.Mock(), audit_store=None,
                                      vault=_Vault(), data_dir=Path(folder), server_factory=server,
                                      memory_probe=lambda: 10 ** 9)
            tiny = service.model_file_path("tiny.gguf")
            tiny.parent.mkdir(parents=True, exist_ok=True)
            tiny.write_bytes(b"x")
            self.assertTrue(service.snapshot()["files"][0]["broken"])
            self.assertFalse(service.test_choice(source="local", model_file=tiny))
            self.assertEqual("UI-ADMIN-MODEL-FILE-BROKEN", service.snapshot()["reason_id"])
            server.assert_not_called()

    def test_empty_answer_of_the_model_keeps_its_own_reason(self):
        def empty(*_args, **_kwargs):
            raise ModelEmptyAnswerError("nothing")

        service = AppModelService(config_service=_Config({"model.context_tokens": 4096}), egress_guard=mock.Mock(), audit_store=None,
                                  vault=_Vault(), data_dir=Path("/app"),
                                  local_candidate_factory=lambda **_: (None, mock.Mock(complete_json=empty)))
        self.assertFalse(service.test_choice(source="local", model_file=Path("model.gguf")))
        self.assertEqual("UI-ADMIN-MODEL-EMPTY-CONTENT", service.snapshot()["reason_id"])

    def test_process_crash_restarts_only_within_configured_limit(self):
        import threading
        import time
        from types import SimpleNamespace

        cfg = _Config({"model.context_tokens": 512, "model.temperature": 0.1,
                       "model.engine_type": "bundled_llama_cpp", "model.max_concurrent_requests": 1,
                       "model.pending_queue_max": 1, "model.request_timeout_sec": 2,
                       "model.malformed_output_retries": 1})
        replacement_ready = threading.Event()
        servers = []

        def candidate(**_kw):
            server = _Server()
            servers.append(server)
            if len(servers) > 1:
                replacement_ready.set()
            return server, _Adapter()

        service = AppModelService(config_service=cfg, egress_guard=mock.Mock(), audit_store=None,
                                  vault=_Vault(), data_dir=Path("/app"), server_factory=_Server,
                                  adapter_factory=_Adapter, local_candidate_factory=candidate)
        self.assertTrue(service.test_choice(source="local", model_file=Path("model.gguf")))
        previous = service.get_adapter()
        servers[0].proc = SimpleNamespace(poll=lambda: 1)
        self.assertTrue(replacement_ready.wait(timeout=2))
        deadline = time.monotonic() + 2
        while (len(servers) < 2 or service.get_adapter() is previous) and time.monotonic() < deadline:
            threading.Event().wait(0.01)
        self.assertIsNot(service.get_adapter(), previous)
        second_adapter = service.get_adapter()
        servers[1].proc = SimpleNamespace(poll=lambda: 1)
        deadline = time.monotonic() + 2
        while (len(servers) < 3 or service.get_adapter() is second_adapter) and time.monotonic() < deadline:
            threading.Event().wait(0.01)
        self.assertIsNot(service.get_adapter(), second_adapter)
        servers[2].proc = SimpleNamespace(poll=lambda: 1)
        deadline = time.monotonic() + 2
        while service.snapshot()["state"] != "failed" and time.monotonic() < deadline:
            threading.Event().wait(0.01)
        self.assertEqual(service.snapshot()["state"], "failed")
        self.assertIsNone(service.get_adapter())
        service.stop()


class LoadingServerTests(unittest.TestCase):
    def test_health_503_means_still_loading_and_is_not_an_error(self):
        import hashlib
        import tempfile

        import httpx

        from autorag.engine import model_adapter as ma

        answers = [503, 503, 200]

        class Client:
            def __init__(self, **_kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def get(self, _url):
                return httpx.Response(answers.pop(0))

        with tempfile.TemporaryDirectory() as folder:
            exe, model = Path(folder) / "server.exe", Path(folder) / "model.gguf"
            exe.write_bytes(b"exe")
            model.write_bytes(b"model")
            child = mock.Mock(stdout=None, _handle=0, **{"poll.return_value": None})
            server = ma.LlamaServerProcess(
                llama_exe=exe, expected_llama_sha256=hashlib.sha256(b"exe").hexdigest(), gguf_path=model,
                expected_gguf_sha256=hashlib.sha256(b"model").hexdigest(), host="127.0.0.1", ctx_size=64, threads=1,
                cors_origins="localhost", health_timeout_sec=5, health_poll_sec=0.01, shutdown_timeout_sec=1,
                kill_wait_sec=1, log_path=Path(folder) / "server.log")
            with mock.patch.object(ma.subprocess, "Popen", return_value=child), \
                    mock.patch.object(ma, "assign_job_object", return_value=0), \
                    mock.patch.object(ma, "resume_suspended_process"), \
                    mock.patch.object(ma.LlamaServerProcess, "listener_is_ours", return_value=True), \
                    mock.patch.object(ma.httpx, "Client", Client):
                self.assertTrue(server.start().startswith("http://127.0.0.1:"))
                self.assertEqual(answers, [])
                server.stop()


class BoundedModelLogTests(unittest.TestCase):
    def test_server_output_is_drained_and_log_size_is_limited(self):
        import io
        import tempfile
        import threading

        from autorag.engine.model_adapter import LlamaServerProcess

        class Config:
            def engine_setting(self, _group, key):
                return {"log_limit_bytes": 8, "log_chunk_bytes": 4}.get(key)

        with tempfile.TemporaryDirectory() as folder:
            proc = LlamaServerProcess.__new__(LlamaServerProcess)
            proc.config_service = Config()
            proc.log_path = Path(folder) / "server.log"
            proc.proc = mock.Mock(stdout=io.BytesIO(b"abcdefghijklmnop"))
            proc._log_lock = threading.Lock()
            proc._drain_output()
            self.assertEqual(proc.log_path.read_bytes(), b"abcdefgh")


if __name__ == "__main__":
    unittest.main()


class StoppedModel(unittest.TestCase):
    def test_a_stopped_model_is_not_called_and_its_port_ends_after_its_process(self):
        """core2-join3: ending the permission first halted the app, and an advance reading then called the closed port."""
        from autorag.engine import model_adapter as ma

        order: list[str] = []
        guard = SimpleNamespace(allowlisted_ports={5}, unregister_managed_process=lambda _p: None,
                                revoke_loopback_port=lambda _port: order.append("revoke"))
        server = SimpleNamespace(egress_guard=guard, port=5, _end_process=lambda: order.append("end") or True)
        assert ma.LlamaServerProcess.stop(server) is True and order == ["end", "revoke"]
        adapter = SimpleNamespace(egress_guard=guard)
        slot = SimpleNamespace(company_endpoint=False, endpoint_url="http://127.0.0.1:5/v1")
        assert not ma.LocalModelAdapter._server_stopped(adapter, slot)
        guard.allowlisted_ports.clear()
        assert ma.LocalModelAdapter._server_stopped(adapter, slot)
