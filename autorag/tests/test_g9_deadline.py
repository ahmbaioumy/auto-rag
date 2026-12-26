"""G9 S-A: model call wait timeout, cancellation and end-to-end deadline (plan S1 items 5-8)."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any

import httpx

from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigService
from contextlib import closing
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.model_adapter import (
    CancelToken,
    LocalModelAdapter,
    ModelAdapterError,
    ModelCancelledError,
    ModelDeadlineError,
    ModelSlotConfig,
    request_deadline,
)

_OK = {"choices": [{"message": {"content": json.dumps({"intent": "ok", "confidence": "high"})}}]}


def _slot(concurrent: int = 1, pending: int = 4, retries: int = 1, timeout: float = 5.0) -> ModelSlotConfig:
    return ModelSlotConfig(
        slot_name="slot_a", engine_type="bundled_llama_cpp", endpoint_url="http://127.0.0.1:18110",
        model_id="m", ctx_size=1024, temperature=0.0, max_tokens=64, request_timeout_sec=timeout,
        malformed_output_retries=retries, pending_limit=pending, max_concurrent_requests=concurrent,
    )


class _Rig:
    def __init__(self, tmp: Path, handler: Any, slot: ModelSlotConfig) -> None:
        self.svc = ConfigService()
        cfg = self.svc.load()
        db = tmp / "audit.sqlite"
        self.guard = EgressGuard.from_config(cfg, config_service=self.svc, audit_db_path=db, last_block_path=tmp / "lb.json")
        self.audit = AuditStore(db)
        self.adapter = LocalModelAdapter(slot, self.guard, audit_store=self.audit, config_service=self.svc,
                                         transport=httpx.MockTransport(handler))


class TestDeadline(unittest.TestCase):
    def test_expired_refusal_survives_locked_audit_and_logs_failed_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rig = _Rig(Path(tmp), lambda _r: httpx.Response(200, json=_OK), _slot())
            rig.audit.busy_timeout_sec = 0
            lock = sqlite3.connect(rig.audit.db_path, timeout=0)
            lock.execute("BEGIN EXCLUSIVE")
            try:
                with self.assertLogs("autorag.engine.model_adapter", level="ERROR"):
                    with self.assertRaises(ModelDeadlineError):
                        rig.adapter.complete_json("q", {"intent", "confidence"}, deadline=time.monotonic() - 1)
            finally:
                lock.rollback()
                lock.close()

    def test_deadline_helper_uses_max_answer_sec(self) -> None:
        cfg = ConfigService().load()
        now = time.monotonic()
        dl = request_deadline(cfg, now=now)
        self.assertAlmostEqual(dl - now, float(cfg.get("conversation.max_answer_sec")), places=3)

    def test_queue_wait_times_out_with_message_id_and_no_leak(self) -> None:
        entered, release = threading.Event(), threading.Event()

        def handler(_r: httpx.Request) -> httpx.Response:
            entered.set()
            release.wait(30)
            return httpx.Response(200, json=_OK)

        with tempfile.TemporaryDirectory() as tmp:
            rig = _Rig(Path(tmp), handler, _slot())
            first = threading.Thread(target=lambda: rig.adapter.complete_json("q", {"intent", "confidence"}))
            first.start()
            self.assertTrue(entered.wait(30))
            t0 = time.monotonic()
            with self.assertRaises(ModelDeadlineError) as ctx:
                rig.adapter.complete_json("q2", {"intent", "confidence"}, deadline=t0 + 0.3)  # pre-admission config work may use most of it on a slow PC
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 12.0)  # old code blocked until the holder finished (30 s)
            self.assertEqual(ctx.exception.message_id, "MSG-OFF-05")
            self.assertIn("MSG-OFF-05", str(ctx.exception))
            self.assertEqual(rig.adapter._waiting, 0)
            self.assertEqual(rig.adapter._in_flight, 1)
            release.set()
            first.join(5)
            self.assertEqual(rig.adapter._in_flight, 0)

    def test_expired_deadline_refused_before_admission(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            calls: list[int] = []
            rig = _Rig(Path(tmp), lambda r: (calls.append(1), httpx.Response(200, json=_OK))[1], _slot())
            with self.assertRaises(ModelDeadlineError):
                rig.adapter.complete_json("q", {"intent", "confidence"}, deadline=time.monotonic() - 1)
            self.assertEqual(calls, [])
            self.assertEqual(rig.adapter._in_flight, 0)

    def test_cancel_wakes_queued_caller_promptly(self) -> None:
        entered, release = threading.Event(), threading.Event()

        def handler(_r: httpx.Request) -> httpx.Response:
            entered.set()
            release.wait(30)
            return httpx.Response(200, json=_OK)

        with tempfile.TemporaryDirectory() as tmp:
            rig = _Rig(Path(tmp), handler, _slot())
            first = threading.Thread(target=lambda: rig.adapter.complete_json("q", {"intent", "confidence"}))
            first.start()
            self.assertTrue(entered.wait(30))
            token = CancelToken()
            out: list[object] = []

            def waiter() -> None:
                try:
                    rig.adapter.complete_json("q2", {"intent", "confidence"}, cancel=token,
                                              deadline=time.monotonic() + 30)
                except Exception as exc:  # noqa: BLE001
                    out.append(exc)

            w = threading.Thread(target=waiter)
            w.start()
            for _ in range(300):
                if rig.adapter._waiting == 1:
                    break
                time.sleep(0.05)
            self.assertEqual(rig.adapter._waiting, 1)
            t0 = time.monotonic()
            token.cancel()
            while rig.adapter._waiting and time.monotonic() - t0 < 5.0:
                time.sleep(0.01)
            self.assertEqual(rig.adapter._waiting, 0)  # woken by the cancel, not by the holder finishing
            self.assertLess(time.monotonic() - t0, 3.0)
            w.join(30)
            self.assertFalse(w.is_alive())
            self.assertIsInstance(out[0], ModelCancelledError)
            self.assertNotIn("successful", str(out[0]).lower())
            self.assertEqual(rig.adapter._waiting, 0)
            self.assertEqual(rig.adapter._in_flight, 1)
            release.set()
            first.join(5)

    def test_slow_model_call_cancelled_returns_no_partial_answer(self) -> None:
        entered, release = threading.Event(), threading.Event()

        def handler(_r: httpx.Request) -> httpx.Response:
            entered.set()
            release.wait(30)
            return httpx.Response(200, json=_OK)

        with tempfile.TemporaryDirectory() as tmp:
            rig = _Rig(Path(tmp), handler, _slot())
            token = CancelToken()
            out: list[object] = []

            def run() -> None:
                try:
                    out.append(rig.adapter.complete_json("q", {"intent", "confidence"}, cancel=token))
                except Exception as exc:  # noqa: BLE001
                    out.append(exc)

            th = threading.Thread(target=run)
            th.start()
            self.assertTrue(entered.wait(30))
            token.cancel()
            release.set()
            th.join(5)
            self.assertIsInstance(out[0], ModelCancelledError)
            self.assertEqual(rig.adapter._in_flight, 0)

    def test_retries_never_reset_the_budget(self) -> None:
        calls: list[float] = []

        def handler(_r: httpx.Request) -> httpx.Response:
            calls.append(time.monotonic())
            time.sleep(2.0)
            return httpx.Response(200, json={"choices": [{"message": {"content": "not json"}}]})

        with tempfile.TemporaryDirectory() as tmp:
            rig = _Rig(Path(tmp), handler, _slot(retries=10))
            t0 = time.monotonic()
            with self.assertRaises(ModelDeadlineError):
                rig.adapter.complete_json("q", {"intent", "confidence"}, deadline=t0 + 6.0)
            self.assertLess(time.monotonic() - t0, 14.0)  # 10 retries x 2 s would be 20 s+ if the budget reset
            self.assertLessEqual(len(calls), 4)

    def test_deadline_exceeded_audited_and_no_cache_of_answer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rig = _Rig(Path(tmp), lambda r: httpx.Response(200, json=_OK), _slot())
            with self.assertRaises(ModelDeadlineError):
                rig.adapter.complete_json("q", {"intent", "confidence"}, deadline=time.monotonic() - 1)
            import sqlite3
            from contextlib import closing
            with closing(sqlite3.connect(rig.audit.db_path)) as conn:
                rows = conn.execute("SELECT event_type, rule_id, details_json FROM audit_events").fetchall()
            self.assertTrue(any(r[0] == "model_refusal" and r[1] == "MSG-OFF-05" and "deadline" in r[2] for r in rows))

    def test_default_call_unchanged_without_deadline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rig = _Rig(Path(tmp), lambda r: httpx.Response(200, json=_OK), _slot())
            res = rig.adapter.complete_json("q", {"intent", "confidence"})
            self.assertEqual(res["parsed"]["intent"], "ok")


class TestSingleReleasePoint(unittest.TestCase):
    """Cancel and the release decision share one lock (halt and the status record: test_g9_release_boundary)."""

    def test_cancel_cannot_interleave_with_the_release_check(self) -> None:
        token = CancelToken()
        started = threading.Event()
        with token.hold_release() as cancelled_at_entry:
            self.assertFalse(cancelled_at_entry)
            th = threading.Thread(target=lambda: (started.set(), token.cancel()))
            th.start()
            self.assertTrue(started.wait(10))
            time.sleep(0.2)
            self.assertFalse(token.is_cancelled())  # cancel waits for the release decision
        th.join(10)
        self.assertTrue(token.is_cancelled())

    def test_trickling_response_is_cut_at_the_total_deadline(self) -> None:
        chunks_sent: list[int] = []
        final_chunk = json.dumps(_OK).encode("utf-8")

        def slow_body() -> Any:
            for i in range(40):
                chunks_sent.append(i)
                time.sleep(0.25)
                yield final_chunk if i == 39 else b" "

        with tempfile.TemporaryDirectory() as tmp:
            rig = _Rig(Path(tmp), lambda r: httpx.Response(200, content=slow_body()), _slot(retries=0, timeout=300.0))
            t0 = time.monotonic()
            with self.assertRaises(ModelDeadlineError):
                rig.adapter.complete_json("q", {"intent", "confidence"}, deadline=t0 + 4.0)
            self.assertLess(len(chunks_sent), 25)  # 40 chunks x 0.25 s = 10 s total; valid JSON at end so mutant returns late

    def test_deadline_passing_during_success_audit_never_returns_the_answer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rig = _Rig(Path(tmp), lambda r: httpx.Response(200, json=_OK), _slot(retries=0, timeout=30.0))
            real_record = rig.audit.record_event
            entered_audit = threading.Event()
            deadline = time.monotonic() + 5.0

            def slow_record(**kwargs: Any) -> None:
                if kwargs.get("kind") == "model_inference":
                    entered_audit.set()
                    while time.monotonic() < deadline:
                        time.sleep(0.02)
                real_record(**kwargs)

            rig.audit.record_event = slow_record  # type: ignore[method-assign]
            with self.assertRaises(ModelDeadlineError):
                rig.adapter.complete_json("q", {"intent", "confidence"}, deadline=deadline)
            self.assertTrue(entered_audit.is_set())
            with closing(sqlite3.connect(rig.audit.db_path)) as conn:
                rows = conn.execute("SELECT event_type, details_json FROM audit_events ORDER BY id").fetchall()
            self.assertEqual(
                sum(1 for k, d in rows if k == "model_inference" and '"status": "ok"' in d),
                0,
            )
            self.assertTrue(any(k == "result_discarded_on_stop" for k, _d in rows))


if __name__ == "__main__":
    unittest.main()
