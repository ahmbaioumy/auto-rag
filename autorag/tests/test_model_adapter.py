"""Unit tests for local loopback model adapter & single-GGUF 2-port config-only swap (WO-G1 Step 9)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
import sys
import threading
import time
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx

from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.model_adapter import (
    LlamaServerProcess,
    LocalModelAdapter,
    ModelAdapterError,
    ModelSlotConfig,
    assert_no_db_credentials,
    build_offline_env,
    parse_json_schema_content,
    validate_loopback_endpoint,
    verify_gguf_sha256,
)
from autorag.engine.stop_errors import ModelDeadlineError
from autorag.proofs.prove_g1_model_swap import parse_args as parse_swap_args


# Event waits only: these are safety caps for a hung test, never the thing the test measures. A slow or busy PC must
# not turn "the event has not happened yet" into a pass or a failure (WO-G9 fix round 1, finding 8).
_EVENT_WAIT_SEC = 180.0
_QUEUE_WAIT_SEC = 180.0  # polling for "t2 is queued" only; the G9 mutation test shortens just this one


def _make_guard_and_audit(tmp_dir: Path) -> tuple[ConfigService, EgressGuard, AuditStore]:
    svc = ConfigService()
    cfg = svc.load()
    audit_db = tmp_dir / "audit.sqlite"
    guard = EgressGuard.from_config(
        cfg,
        config_service=svc,
        audit_db_path=audit_db,
        last_block_path=tmp_dir / "last_block.json",
    )
    audit = AuditStore(audit_db)
    return svc, guard, audit


class TestModelAdapter(unittest.TestCase):
    def test_server_listener_must_belong_to_our_child_process(self) -> None:
        from types import SimpleNamespace

        server = LlamaServerProcess.__new__(LlamaServerProcess)
        server.proc = SimpleNamespace(pid=731, poll=lambda: None)
        server.port = 8123
        listener = SimpleNamespace(status="LISTEN", laddr=SimpleNamespace(port=8123), pid=944)
        with patch("autorag.engine.model_adapter.psutil.net_connections", return_value=[listener]):
            self.assertFalse(server.listener_is_ours())
        stranger = SimpleNamespace(status="LISTEN", laddr=SimpleNamespace(port=8123), pid=944)
        listener.pid = 731
        with patch("autorag.engine.model_adapter.psutil.net_connections", return_value=[listener]):
            self.assertTrue(server.listener_is_ours())
        with patch("autorag.engine.model_adapter.psutil.net_connections", return_value=[listener, stranger]):
            self.assertFalse(server.listener_is_ours())

    def test_deadline_closes_request_before_headers_and_releases_waiting_call(self) -> None:
        import http.server

        entered = threading.Event()
        times: dict[str, float] = {}
        response_body = json.dumps({"choices": [{"message": {"content": json.dumps(
            {"intent": "metric_query", "confidence": "high"})}}]}).encode("utf-8")

        class _HeaderStallHandler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                request = json.loads(self.rfile.read(length))
                prompt = request["messages"][1]["content"]
                if prompt == "first call held before headers":
                    entered.set()
                    try:
                        self.connection.settimeout(10.0)
                        self.connection.recv(1)
                        times["client_closed"] = time.monotonic()
                    except OSError:
                        times["client_closed"] = time.monotonic()
                    return
                times["second_handler"] = time.monotonic()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(response_body)))
                self.end_headers()
                self.wfile.write(response_body)

            def log_message(self, format: str, *args: object) -> None:
                return

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _HeaderStallHandler)
        port = server.server_address[1]
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                service, guard, audit = _make_guard_and_audit(Path(tmp))
                slot = ModelSlotConfig(
                    slot_name="slot_a", engine_type="bundled_llama_cpp", endpoint_url=f"http://127.0.0.1:{port}",
                    model_id="qwen2.5-0.5b", ctx_size=1024, temperature=0.0, max_tokens=64,
                    request_timeout_sec=10.0, malformed_output_retries=0, pending_limit=2, max_concurrent_requests=1,
                )
                adapter = LocalModelAdapter(slot, guard, audit_store=audit, config_service=service)
                results: dict[str, Any] = {}
                first_deadline = time.monotonic() + 3.0

                def call(prompt: str, deadline: float, key: str) -> None:
                    try:
                        results[key] = adapter.complete_json(prompt, {"intent", "confidence"}, deadline=deadline)
                    except Exception as exc:  # recorded for assertions in the parent thread
                        results[key] = exc
                    finally:
                        times[key + "_finished"] = time.monotonic()

                first = threading.Thread(target=call, args=("first call held before headers", first_deadline, "first"), daemon=True)
                first.start()
                self.assertTrue(entered.wait(1.0))
                second = threading.Thread(target=call, args=("second waiting call", time.monotonic() + 10.0, "second"), daemon=True)
                second.start()
                first.join(5.0)
                second.join(5.0)
                self.assertFalse(first.is_alive())
                self.assertFalse(second.is_alive())
                self.assertIsInstance(results.get("first"), ModelDeadlineError)
                second_result = results.get("second")
                self.assertIsInstance(second_result, dict)
                self.assertEqual(second_result["parsed"]["intent"], "metric_query")
                self.assertLessEqual(times["first_finished"], first_deadline + 0.25)
                self.assertLess(times["client_closed"], times["second_handler"])
        finally:
            server.shutdown()
            server.server_close()
            server_thread.join(timeout=2.0)

    def test_reasoning_only_or_empty_content_is_not_an_empty_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            svc, guard, audit = _make_guard_and_audit(Path(tmp))
            slot = ModelSlotConfig(
                slot_name="slot_a", engine_type="bundled_llama_cpp", endpoint_url="http://127.0.0.1:18080",
                model_id="model", ctx_size=1024, temperature=0.0, max_tokens=64, request_timeout_sec=2.0,
                malformed_output_retries=1, pending_limit=2, max_concurrent_requests=1,
            )
            transport = httpx.MockTransport(lambda _req: httpx.Response(200, json={"choices": [{"message": {
                "content": "", "reasoning_content": "{\"status\":\"ready\"}"
            }}]}))
            adapter = LocalModelAdapter(slot, guard, audit_store=audit, config_service=svc, transport=transport)
            with self.assertRaises(ModelAdapterError):
                adapter.complete_json("connection check", {"status"}, schema_name="connection_check")

    def test_f4_halt_before_the_release_decision_discards_result_and_writes_no_ok_status(self) -> None:
        from autorag.engine.egress_guard import EgressBlockedError

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            svc, guard, audit = _make_guard_and_audit(root)
            slot = ModelSlotConfig(
                slot_name="slot_a", engine_type="bundled_llama_cpp", endpoint_url="http://127.0.0.1:18080",
                model_id="model", ctx_size=1024, temperature=0.0, max_tokens=64, request_timeout_sec=2.0,
                malformed_output_retries=0, pending_limit=2, max_concurrent_requests=1,
            )
            adapter = LocalModelAdapter(
                slot, guard, audit_store=audit, config_service=svc,
                transport=httpx.MockTransport(lambda _req: httpx.Response(200, json={"choices": [{"message": {
                    "content": '{"intent":"metric_query","confidence":"high"}'
                }}]})),
            )
            real_mask = adapter._mask_final

            def _halt_then_mask(result: dict[str, object]) -> dict[str, object]:
                guard.halt(reason="f4_halt_before_release")  # after the early checks, before the release decision
                return real_mask(result)

            adapter._mask_final = _halt_then_mask  # type: ignore[method-assign]
            with self.assertRaises(EgressBlockedError):
                adapter.complete_json("question", {"intent", "confidence"})
            self.assertTrue(audit.verify_chain())
            conn = sqlite3.connect(audit.db_path)
            try:
                rows = conn.execute(
                    "SELECT event_type, details_json FROM audit_events ORDER BY id ASC"
                ).fetchall()
            finally:
                conn.close()
            kinds = [r[0] for r in rows]
            self.assertNotIn("model_inference", kinds)  # status "ok" is written only for an answer that was released
            self.assertIn("result_discarded_on_halt", kinds)
            comp_details = json.loads(next(r[1] for r in rows if r[0] == "result_discarded_on_halt"))
            self.assertTrue(comp_details.get("correlation_id"))
            self.assertEqual(comp_details.get("reason"), "EGRESS_HALTED")

    def test_rejects_non_loopback_endpoint_off_host_007(self) -> None:
        for bad_url in (
            "http://0.0.0.0:8080",
            "http://192.168.1.10:8080",
            "https://api.openai.com/v1",
            "http://localhost:8080",
        ):
            with self.assertRaises(ModelAdapterError) as ctx:
                validate_loopback_endpoint(bad_url)
            self.assertIn("OFF-HOST-007", str(ctx.exception))

        validate_loopback_endpoint("http://127.0.0.1:18080/v1/chat/completions")

    def test_flipped_byte_gguf_sha256_rejected_msg_off_02(self) -> None:
        svc = ConfigService()
        with tempfile.TemporaryDirectory() as tmp:
            gguf = Path(tmp) / "model.gguf"
            raw = bytearray(b"GGUF-valid-weights-payload-12345")
            gguf.write_bytes(bytes(raw))
            expected_sha = hashlib.sha256(bytes(raw)).hexdigest().upper()
            self.assertTrue(verify_gguf_sha256(gguf, expected_sha, config_service=svc))

            # Flip one byte
            raw[10] ^= 0xFF
            gguf.write_bytes(bytes(raw))
            with self.assertRaises(ModelAdapterError) as ctx:
                verify_gguf_sha256(gguf, expected_sha, config_service=svc)
            msg = str(ctx.exception)
            self.assertIn("MSG-OFF-02", msg)
            self.assertIn("OFF-CHK-006", msg)

    def test_malformed_json_retry_then_refusal_msg_off_05(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            svc, guard, audit = _make_guard_and_audit(tmp_path)

            # Case 1: 1 malformed response, then valid JSON on retry -> succeeds
            attempts_retry_ok = 0

            def _handler_retry_ok(request: httpx.Request) -> httpx.Response:
                nonlocal attempts_retry_ok
                attempts_retry_ok += 1
                if attempts_retry_ok == 1:
                    content = "not-valid-json{"
                else:
                    content = json.dumps({"intent": "metric_query", "confidence": "high"})
                return httpx.Response(
                    200,
                    json={
                        "choices": [{"message": {"content": content}}],
                        "usage": {"completion_tokens": 12},
                    },
                )

            slot = ModelSlotConfig(
                slot_name="slot_a",
                engine_type="bundled_llama_cpp",
                endpoint_url="http://127.0.0.1:18101",
                model_id="qwen2.5-0.5b",
                ctx_size=1024,
                temperature=0.0,
                max_tokens=64,
                request_timeout_sec=5.0,
                malformed_output_retries=1,
                pending_limit=4,
                max_concurrent_requests=2,
            )
            adapter = LocalModelAdapter(
                slot,
                guard,
                audit_store=audit,
                config_service=svc,
                transport=httpx.MockTransport(_handler_retry_ok),
            )
            result = adapter.complete_json("total calls yesterday", {"intent", "confidence"})
            self.assertEqual(result["parsed"]["intent"], "metric_query")
            self.assertEqual(attempts_retry_ok, 2)

            # Case 2: All attempts return malformed JSON -> refuses with MSG-OFF-05
            attempts_fail = 0

            def _handler_always_bad(request: httpx.Request) -> httpx.Response:
                nonlocal attempts_fail
                attempts_fail += 1
                return httpx.Response(
                    200,
                    json={
                        "choices": [{"message": {"content": "still-not-json"}}],
                        "usage": {"completion_tokens": 5},
                    },
                )

            adapter_bad = LocalModelAdapter(
                slot,
                guard,
                audit_store=audit,
                config_service=svc,
                transport=httpx.MockTransport(_handler_always_bad),
            )
            with self.assertRaises(ModelAdapterError) as ctx:
                adapter_bad.complete_json("total calls yesterday", {"intent", "confidence"})
            self.assertIn("MSG-OFF-05", str(ctx.exception))
            self.assertEqual(attempts_fail, 2)  # initial + 1 retry

    def test_queue_overflow_rejected_msg_off_06(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            svc, guard, audit = _make_guard_and_audit(tmp_path)

            entered = threading.Event()
            release = threading.Event()

            def _blocking_handler(request: httpx.Request) -> httpx.Response:
                entered.set()
                release.wait(timeout=_EVENT_WAIT_SEC)
                return httpx.Response(
                    200,
                    json={
                        "choices": [
                            {"message": {"content": json.dumps({"intent": "ok", "confidence": "high"})}}
                        ],
                        "usage": {"completion_tokens": 4},
                    },
                )

            # max_concurrent_requests=1, pending_limit=1 -> 1st in-flight, 2nd waiting, 3rd overflows
            slot = ModelSlotConfig(
                slot_name="slot_a",
                engine_type="bundled_llama_cpp",
                endpoint_url="http://127.0.0.1:18102",
                model_id="qwen2.5-0.5b",
                ctx_size=1024,
                temperature=0.0,
                max_tokens=64,
                request_timeout_sec=5.0,
                malformed_output_retries=1,
                pending_limit=1,
                max_concurrent_requests=1,
            )
            adapter = LocalModelAdapter(
                slot,
                guard,
                audit_store=audit,
                config_service=svc,
                transport=httpx.MockTransport(_blocking_handler),
            )

            results: list[Any] = []
            errors: list[Exception] = []

            def _worker() -> None:
                try:
                    results.append(adapter.complete_json("hello", {"intent", "confidence"}))
                except Exception as exc:
                    errors.append(exc)

            started: list[threading.Thread] = []
            try:
                t1 = threading.Thread(target=_worker)
                started.append(t1)
                t1.start()
                self.assertTrue(entered.wait(timeout=_EVENT_WAIT_SEC))

                t2 = threading.Thread(target=_worker)
                started.append(t2)
                t2.start()
                # Wait for the event "t2 is queued" (not a fixed sleep): saturation is then certain
                deadline = time.monotonic() + _QUEUE_WAIT_SEC
                while adapter._waiting < 1 and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(adapter._waiting, 1)

                # 3rd request must be rejected immediately with MSG-OFF-06
                with self.assertRaises(ModelAdapterError) as ctx:
                    adapter.complete_json("overflow", {"intent", "confidence"})
                self.assertIn("MSG-OFF-06", str(ctx.exception))

                release.set()
                t1.join(timeout=3.0)
                t2.join(timeout=3.0)
                self.assertEqual(len(errors), 0, f"Unexpected worker errors: {errors}")
                self.assertEqual(len(results), 2)
            finally:
                # Whatever failed above: let the blocked request go and stop every thread before the temp dir (audit.sqlite) is removed.
                release.set()
                for th in started:
                    th.join(timeout=10.0)
                still_alive = [th.name for th in started if th.is_alive()]
                if still_alive and sys.exc_info()[0] is None:  # never hide an assertion that is already failing
                    raise AssertionError(f"worker threads still alive after release: {still_alive}")

    def test_timeout_handling_raises_model_adapter_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            svc, guard, audit = _make_guard_and_audit(tmp_path)

            def _timeout_handler(request: httpx.Request) -> httpx.Response:
                raise httpx.ReadTimeout("timed out", request=request)

            slot = ModelSlotConfig(
                slot_name="slot_a",
                engine_type="bundled_llama_cpp",
                endpoint_url="http://127.0.0.1:18103",
                model_id="qwen2.5-0.5b",
                ctx_size=1024,
                temperature=0.0,
                max_tokens=64,
                request_timeout_sec=0.5,
                malformed_output_retries=1,
                pending_limit=4,
                max_concurrent_requests=2,
            )
            adapter = LocalModelAdapter(
                slot,
                guard,
                audit_store=audit,
                config_service=svc,
                transport=httpx.MockTransport(_timeout_handler),
            )
            with self.assertRaises(ModelAdapterError) as ctx:
                adapter.complete_json("slow query", {"intent", "confidence"})
            self.assertIn("MSG-OFF-05", str(ctx.exception))

    def test_cli_root_and_out_parsing(self) -> None:
        args_default = parse_swap_args([])
        self.assertIsNotNone(args_default.root)
        self.assertIsNotNone(args_default.out)

        args_custom = parse_swap_args(["--root", "D:\\readonly_stage", "--out", "C:\\tmp\\out.json"])
        self.assertEqual(args_custom.root, Path("D:\\readonly_stage"))
        self.assertEqual(args_custom.out, Path("C:\\tmp\\out.json"))

    def test_config_only_slot_swap_without_code_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            svc, guard, audit = _make_guard_and_audit(tmp_path)
            seen_urls: list[str] = []
            seen_payloads: list[dict[str, Any]] = []

            def _swap_handler(request: httpx.Request) -> httpx.Response:
                seen_urls.append(str(request.url))
                payload = json.loads(request.content.decode("utf-8"))
                seen_payloads.append(payload)
                return httpx.Response(
                    200,
                    json={
                        "choices": [
                            {
                                "message": {
                                    "content": json.dumps(
                                        {"intent": "metric_query", "confidence": "high"}
                                    )
                                }
                            }
                        ],
                        "usage": {"completion_tokens": 10},
                    },
                )

            slot_a = ModelSlotConfig(
                slot_name="slot_a",
                engine_type="bundled_llama_cpp",
                endpoint_url="http://127.0.0.1:18201",
                model_id="qwen2.5-0.5b-instruct-q4_k_m",
                ctx_size=1024,
                temperature=0.0,
                max_tokens=64,
                request_timeout_sec=10.0,
                malformed_output_retries=1,
                pending_limit=4,
                max_concurrent_requests=2,
            )
            slot_b = ModelSlotConfig(
                slot_name="slot_b",
                engine_type="openai_compatible_local",
                endpoint_url="http://127.0.0.1:18202",
                model_id="qwen2.5-0.5b-instruct-q4_k_m",
                ctx_size=512,
                temperature=0.0,
                max_tokens=64,
                request_timeout_sec=10.0,
                malformed_output_retries=1,
                pending_limit=4,
                max_concurrent_requests=2,
            )

            adapter = LocalModelAdapter(
                slot_a,
                guard,
                audit_store=audit,
                config_service=svc,
                transport=httpx.MockTransport(_swap_handler),
            )
            res_a = adapter.complete_json("total calls yesterday", {"intent", "confidence"})
            self.assertEqual(res_a["slot_name"], "slot_a")

            # Config-only swap: no code changes, just swap ModelSlotConfig
            adapter.swap_slot(slot_b)
            res_b = adapter.complete_json("total calls yesterday", {"intent", "confidence"})
            self.assertEqual(res_b["slot_name"], "slot_b")

            self.assertEqual(len(seen_urls), 2)
            self.assertTrue(seen_urls[0].startswith("http://127.0.0.1:18201/"))
            self.assertTrue(seen_urls[1].startswith("http://127.0.0.1:18202/"))
            for payload in seen_payloads:
                self.assertTrue(assert_no_db_credentials(payload))

    def test_a02_n6_halted_guard_refuses_model_request(self) -> None:
        from autorag.engine.egress_guard import EgressBlockedError

        with tempfile.TemporaryDirectory() as tmp:
            svc, guard, audit = _make_guard_and_audit(Path(tmp))
            guard.state = "EGRESS_HALTED"
            slot = ModelSlotConfig(
                slot_name="slot_a",
                engine_type="bundled_llama_cpp",
                endpoint_url="http://127.0.0.1:18101",
                model_id="qwen2.5-0.5b",
                ctx_size=1024,
                temperature=0.0,
                max_tokens=64,
                request_timeout_sec=1.0,
                malformed_output_retries=1,
                pending_limit=4,
                max_concurrent_requests=2,
            )
            adapter = LocalModelAdapter(
                slot,
                guard,
                audit_store=audit,
                config_service=svc,
                transport=httpx.MockTransport(lambda _req: httpx.Response(200, json={})),
            )
            with self.assertRaises(EgressBlockedError):
                adapter.complete_json("blocked while halted", {"intent", "confidence"})

    def test_r08_halt_during_model_request_discards_response(self) -> None:
        import http.server
        from autorag.engine.egress_guard import EgressBlockedError

        entered = threading.Event()
        allow_reply = threading.Event()

        class _SlowHandler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                if length:
                    self.rfile.read(length)
                entered.set()
                allow_reply.wait(timeout=_EVENT_WAIT_SEC)
                body = json.dumps(
                    {
                        "choices": [
                            {"message": {"content": json.dumps({"intent": "metric_query", "confidence": "high"})}}
                        ],
                        "usage": {"completion_tokens": 5},
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                return

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _SlowHandler)
        port = srv.server_address[1]
        srv_thread = threading.Thread(target=srv.serve_forever, daemon=True)
        srv_thread.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                svc, guard, audit = _make_guard_and_audit(Path(tmp))
                slot = ModelSlotConfig(
                    slot_name="slot_a",
                    engine_type="bundled_llama_cpp",
                    endpoint_url=f"http://127.0.0.1:{port}",
                    model_id="qwen2.5-0.5b",
                    ctx_size=1024,
                    temperature=0.0,
                    max_tokens=64,
                    request_timeout_sec=5.0,
                    malformed_output_retries=1,
                    pending_limit=4,
                    max_concurrent_requests=2,
                )
                adapter = LocalModelAdapter(slot, guard, audit_store=audit, config_service=svc)

                halt_requested = threading.Event()

                def _halt_when_inflight() -> None:
                    # wait for the real event (request is in flight); never give up silently
                    if entered.wait(timeout=_EVENT_WAIT_SEC):
                        guard.halt(reason="r08_model_inflight_test")
                        halt_requested.set()
                    allow_reply.set()

                halter = threading.Thread(target=_halt_when_inflight, daemon=True)
                halter.start()
                with self.assertRaises(EgressBlockedError):
                    adapter.complete_json("slow in-flight request", {"intent", "confidence"})
                halter.join(timeout=_EVENT_WAIT_SEC)
                self.assertTrue(halt_requested.is_set())  # the halt really was requested while in flight
        finally:
            allow_reply.set()
            srv.shutdown()
            srv.server_close()
            srv_thread.join(timeout=2.0)

    def test_deadline_interrupts_slow_response_body_and_releases_waiting_call(self) -> None:
        import http.server

        headers_sent = threading.Event()
        times: dict[str, float] = {}
        deadline_holder: dict[str, float] = {}
        release_stall = threading.Event()
        response_body = (
            b'{"choices":[{"message":{"content":"{\\"intent\\":\\"metric_query\\",'
            b'\\"confidence\\":\\"high\\"}"}}],"usage":{"completion_tokens":1}}'
        )

        class _SlowBodyHandler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                request = json.loads(self.rfile.read(length))
                prompt = request["messages"][1]["content"]
                if prompt == "first waiting call":
                    time.sleep(max(0.0, deadline_holder["first"] - time.monotonic() - 2.0))
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(response_body)))
                    self.end_headers()
                    self.wfile.write(response_body[:1])
                    self.wfile.flush()
                    times["headers_sent"] = time.monotonic()
                    headers_sent.set()
                    release_stall.wait(timeout=60.0)
                    return
                times["second_handler"] = time.monotonic()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(response_body)))
                self.end_headers()
                self.wfile.write(response_body)

            def log_message(self, format: str, *args: object) -> None:
                return

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _SlowBodyHandler)
        port = srv.server_address[1]
        srv_thread = threading.Thread(target=srv.serve_forever, daemon=True)
        srv_thread.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                svc, guard, audit = _make_guard_and_audit(Path(tmp))
                slot = ModelSlotConfig(
                    slot_name="slot_a", engine_type="bundled_llama_cpp", endpoint_url=f"http://127.0.0.1:{port}",
                    model_id="qwen2.5-0.5b", ctx_size=1024, temperature=0.0, max_tokens=64,
                    request_timeout_sec=60.0, malformed_output_retries=0, pending_limit=2, max_concurrent_requests=1,
                )
                adapter = LocalModelAdapter(slot, guard, audit_store=audit, config_service=svc)
                results: dict[str, Any] = {}
                second_started = threading.Event()
                first_started = time.monotonic()
                first_deadline = first_started + 30.0
                deadline_holder["first"] = first_deadline

                def first_call() -> None:
                    try:
                        results["first"] = adapter.complete_json(
                            "first waiting call", {"intent", "confidence"},
                            deadline=first_deadline, retry_note=lambda reason: reason,
                        )
                    except Exception as exc:  # recorded for assertions in the parent thread
                        results["first_error"] = exc
                    finally:
                        times["first_finished"] = time.monotonic()

                def second_call() -> None:
                    times["second_started"] = time.monotonic()
                    second_started.set()
                    try:
                        results["second"] = adapter.complete_json(
                            "second waiting call", {"intent", "confidence"},
                            deadline=time.monotonic() + 30.0,
                        )
                    except Exception as exc:  # recorded for assertions in the parent thread
                        results["second_error"] = exc

                first_thread = threading.Thread(target=first_call, daemon=True)
                first_thread.start()
                self.assertTrue(headers_sent.wait(timeout=29.0), repr((results, times)))
                self.assertLessEqual(first_deadline - times["headers_sent"], 2.5)
                second_thread = threading.Thread(target=second_call, daemon=True)
                second_thread.start()
                self.assertTrue(second_started.wait(timeout=1.0))
                first_thread.join(timeout=32.0)
                second_thread.join(timeout=32.0)
                self.assertFalse(first_thread.is_alive())
                self.assertFalse(second_thread.is_alive())
                self.assertIsInstance(results.get("first_error"), ModelDeadlineError)
                self.assertLessEqual(times["first_finished"], first_deadline + 0.25, repr(times))
                self.assertEqual(results.get("second", {}).get("parsed", {}).get("intent"), "metric_query")
                self.assertLess(times["second_started"], times["first_finished"])
                self.assertLess(times["first_finished"], times["second_handler"])
        finally:
            release_stall.set()
            srv.shutdown()
            srv.server_close()
            srv_thread.join(timeout=2.0)

    def test_deadline_interrupts_one_byte_per_second_response(self) -> None:
        import http.server

        headers_sent = threading.Event()
        times: dict[str, float] = {}
        response_body = (
            b'{"choices":[{"message":{"content":"{\\"intent\\":\\"metric_query\\",'
            b'\\"confidence\\":\\"high\\"}"}}],"usage":{"completion_tokens":1}}'
        )

        class _BytewiseHandler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                request = json.loads(self.rfile.read(length))
                prompt = request["messages"][1]["content"]
                if prompt == "one byte per second":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(response_body)))
                    self.end_headers()
                    headers_sent.set()
                    try:
                        for value in response_body:
                            self.wfile.write(bytes((value,)))
                            self.wfile.flush()
                            time.sleep(1.0)
                    except OSError:
                        return
                    return
                times["second_handler"] = time.monotonic()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(response_body)))
                self.end_headers()
                self.wfile.write(response_body)

            def log_message(self, format: str, *args: object) -> None:
                return

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _BytewiseHandler)
        port = srv.server_address[1]
        srv_thread = threading.Thread(target=srv.serve_forever, daemon=True)
        srv_thread.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                svc, guard, audit = _make_guard_and_audit(Path(tmp))
                slot = ModelSlotConfig(
                    slot_name="slot_a", engine_type="bundled_llama_cpp", endpoint_url=f"http://127.0.0.1:{port}",
                    model_id="qwen2.5-0.5b", ctx_size=1024, temperature=0.0, max_tokens=64,
                    request_timeout_sec=60.0, malformed_output_retries=0, pending_limit=2, max_concurrent_requests=1,
                )
                adapter = LocalModelAdapter(slot, guard, audit_store=audit, config_service=svc)
                results: dict[str, Any] = {}
                first_started = time.monotonic()
                first_deadline = first_started + 20.0

                def first_call() -> None:
                    try:
                        adapter.complete_json("one byte per second", {"intent", "confidence"}, deadline=first_deadline)
                    except Exception as exc:  # recorded for assertions in the parent thread
                        results["first_error"] = exc
                    finally:
                        times["first_finished"] = time.monotonic()

                def second_call() -> None:
                    times["second_started"] = time.monotonic()
                    try:
                        results["second"] = adapter.complete_json(
                            "waiting question", {"intent", "confidence"}, deadline=time.monotonic() + 30.0,
                        )
                    except Exception as exc:  # recorded for assertions in the parent thread
                        results["second_error"] = exc

                first_thread = threading.Thread(target=first_call, daemon=True)
                first_thread.start()
                self.assertTrue(headers_sent.wait(timeout=18.0), repr(results))
                second_thread = threading.Thread(target=second_call, daemon=True)
                second_thread.start()
                first_thread.join(timeout=22.0)
                second_thread.join(timeout=22.0)
                self.assertFalse(first_thread.is_alive())
                self.assertFalse(second_thread.is_alive())
                self.assertIsInstance(results.get("first_error"), ModelDeadlineError)
                self.assertLessEqual(times["first_finished"], first_deadline + 0.25, repr(times))
                self.assertEqual(results.get("second", {}).get("parsed", {}).get("intent"), "metric_query")
                self.assertLess(times["second_started"], times["first_finished"])
                self.assertLess(times["first_finished"], times["second_handler"])
        finally:
            srv.shutdown()
            srv.server_close()
            srv_thread.join(timeout=2.0)


if __name__ == "__main__":
    unittest.main()
