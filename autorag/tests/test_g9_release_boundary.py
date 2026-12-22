"""G9 fix round 2 (5 + N3): one lock for the release decision, cancel, halt and the status record.

Guarantee under test: after halt()/cancel() returns, nothing new is released; the status record "ok" exists only for an
answer that was really released; an answer whose release decision completed earlier is already out (cannot be called back).
"""

from __future__ import annotations

import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from typing import Any

import httpx

from autorag.engine.egress_guard import RELEASE_LOCK, EgressBlockedError
from autorag.engine.model_adapter import CancelToken, ModelCancelledError, ModelDeadlineError
from autorag.tests.test_g9_deadline import _OK, _Rig, _slot

_KEYS = {"intent", "confidence"}


def _events(rig: _Rig) -> list[tuple[str, str]]:
    with closing(sqlite3.connect(rig.audit.db_path)) as conn:
        return [(r[0], r[1]) for r in conn.execute("SELECT event_type, details_json FROM audit_events ORDER BY id")]


def _ok_count(rig: _Rig) -> int:
    return sum(1 for k, d in _events(rig) if k == "model_inference" and '"status": "ok"' in d)


def _kinds(rig: _Rig) -> list[str]:
    return [k for k, _d in _events(rig)]


class _Hooks:
    """Park the adapter at a named point: just before the release decision, or inside it (status record write)."""

    @staticmethod
    def before_decision(rig: _Rig, reached: threading.Event, go: threading.Event) -> None:
        real = rig.adapter._mask_final

        def wrapper(result: dict[str, Any]) -> dict[str, Any]:
            out = real(result)
            reached.set()  # the earlier checks are done, the release decision has not started
            go.wait(60)
            return out

        rig.adapter._mask_final = wrapper  # type: ignore[method-assign]

    @staticmethod
    def inside_decision(rig: _Rig, reached: threading.Event, go: threading.Event) -> None:
        real = rig.audit.record_event

        def wrapper(**kwargs: Any) -> None:
            if kwargs.get("kind") == "model_inference":
                reached.set()  # RELEASE_LOCK is held here: the last check passed, the answer is being released
                go.wait(60)
            real(**kwargs)

        rig.audit.record_event = wrapper  # type: ignore[method-assign]


def _run(rig: _Rig, out: list[object], **kwargs: Any) -> threading.Thread:
    def go() -> None:
        try:
            out.append(rig.adapter.complete_json("q", _KEYS, **kwargs))
        except Exception as exc:  # noqa: BLE001
            out.append(exc)

    th = threading.Thread(target=go)
    th.start()
    return th


def _rig(tmp: str) -> _Rig:
    return _Rig(Path(tmp), lambda r: httpx.Response(200, json=_OK), _slot())


class TestStopBeforeTheDecision(unittest.TestCase):
    """Stop right after the earlier checks and before the release decision: discarded, no status "ok"."""

    def _parked(self, tmp: str) -> tuple[_Rig, threading.Event, threading.Event]:
        rig = _rig(tmp)
        reached, go = threading.Event(), threading.Event()
        _Hooks.before_decision(rig, reached, go)
        return rig, reached, go

    def test_cancel_after_the_last_early_check_discards_the_answer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rig, reached, go = self._parked(tmp)
            token, out = CancelToken(), []
            th = _run(rig, out, cancel=token)
            self.assertTrue(reached.wait(60))
            token.cancel()  # returns at once: the decision has not taken the lock yet
            go.set()
            th.join(60)
            self.assertIsInstance(out[0], ModelCancelledError)
            self.assertEqual(_ok_count(rig), 0)
            self.assertIn("result_discarded_on_stop", _kinds(rig))

    def test_deadline_passing_after_the_last_early_check_discards_the_answer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rig, reached, go = self._parked(tmp)
            deadline = time.monotonic() + 25.0
            out: list[object] = []
            th = _run(rig, out, deadline=deadline)
            self.assertTrue(reached.wait(60), "never reached the decision (pre-admission work used the whole budget)")
            while time.monotonic() < deadline:
                time.sleep(0.05)
            go.set()
            th.join(60)
            self.assertIsInstance(out[0], ModelDeadlineError)
            self.assertEqual(_ok_count(rig), 0)
            self.assertIn("result_discarded_on_stop", _kinds(rig))

    def test_halt_after_the_last_early_check_discards_the_answer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rig, reached, go = self._parked(tmp)
            out: list[object] = []
            th = _run(rig, out)
            self.assertTrue(reached.wait(60))
            rig.guard.halt(reason="test halt before the decision")
            go.set()
            th.join(60)
            self.assertIsInstance(out[0], EgressBlockedError)
            self.assertEqual(_ok_count(rig), 0)
            self.assertIn("result_discarded_on_halt", _kinds(rig))


class TestStopInsideTheDecision(unittest.TestCase):
    """cancel()/halt() issued while the decision runs wait for it: that answer is out, nothing after it is."""

    def _parked(self, tmp: str) -> tuple[_Rig, threading.Event, threading.Event]:
        rig = _rig(tmp)
        reached, go = threading.Event(), threading.Event()
        _Hooks.inside_decision(rig, reached, go)
        return rig, reached, go

    def test_cancel_waits_for_the_decision_and_the_answer_stays_out(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rig, reached, go = self._parked(tmp)
            token, out = CancelToken(), []
            th = _run(rig, out, cancel=token)
            self.assertTrue(reached.wait(60))
            cancel_returned = threading.Event()
            canceller = threading.Thread(target=lambda: (token.cancel(), cancel_returned.set()))
            canceller.start()
            self.assertFalse(cancel_returned.wait(0.5))  # blocked behind the release decision
            go.set()
            th.join(60)
            canceller.join(60)
            self.assertTrue(cancel_returned.is_set())
            self.assertIsInstance(out[0], dict)  # decision completed first: already released
            self.assertEqual(out[0]["parsed"]["intent"], "ok")
            self.assertEqual(_ok_count(rig), 1)
            self.assertNotIn("result_discarded_on_stop", _kinds(rig))
            self.assertTrue(token.is_cancelled())

    def test_halt_waits_for_the_decision_and_nothing_new_is_released_afterwards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            calls: list[int] = []
            rig = _Rig(Path(tmp), lambda r: (calls.append(1), httpx.Response(200, json=_OK))[1], _slot())
            reached, go = threading.Event(), threading.Event()
            _Hooks.inside_decision(rig, reached, go)
            out: list[object] = []
            th = _run(rig, out)
            self.assertTrue(reached.wait(60))
            halt_returned = threading.Event()
            halter = threading.Thread(target=lambda: (rig.guard.halt(reason="test"), halt_returned.set()))
            halter.start()
            self.assertFalse(halt_returned.wait(0.5))  # blocked behind the release decision
            go.set()
            th.join(60)
            halter.join(60)
            self.assertTrue(halt_returned.is_set())
            self.assertIsInstance(out[0], dict)  # that answer was already out when halt took effect
            self.assertEqual(_ok_count(rig), 1)
            before = len(calls)
            with self.assertRaises(EgressBlockedError):  # after halt returned: nothing new is released
                rig.adapter.complete_json("q2", _KEYS)
            self.assertEqual(len(calls), before)
            self.assertEqual(_ok_count(rig), 1)

    def test_deadline_passing_inside_the_decision_does_not_recall_the_answer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rig, reached, go = self._parked(tmp)
            deadline = time.monotonic() + 25.0
            out: list[object] = []
            th = _run(rig, out, deadline=deadline)
            self.assertTrue(reached.wait(60))
            while time.monotonic() < deadline:
                time.sleep(0.05)
            go.set()
            th.join(60)
            self.assertIsInstance(out[0], dict)  # the last check passed before the deadline: released, status "ok" matches
            self.assertEqual(_ok_count(rig), 1)


class TestOneLock(unittest.TestCase):
    def test_cancel_and_halt_share_the_release_lock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rig = _rig(tmp)
            token = CancelToken()
            done = {"cancel": threading.Event(), "halt": threading.Event()}
            with RELEASE_LOCK:
                threads = [
                    threading.Thread(target=lambda: (token.cancel(), done["cancel"].set())),
                    threading.Thread(target=lambda: (rig.guard.halt(reason="lock test"), done["halt"].set())),
                ]
                for t in threads:
                    t.start()
                time.sleep(0.4)
                self.assertFalse(done["cancel"].is_set())
                self.assertFalse(done["halt"].is_set())
                self.assertFalse(token.is_cancelled())
            for t in threads:
                t.join(60)
            self.assertTrue(done["cancel"].is_set() and done["halt"].is_set())
            self.assertEqual(rig.guard.state, "EGRESS_HALTED")

    def test_status_ok_is_written_once_per_released_answer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rig = _rig(tmp)
            rig.adapter.complete_json("q", _KEYS)
            rig.adapter.complete_json("q", _KEYS)
            self.assertEqual(_ok_count(rig), 2)


if __name__ == "__main__":
    unittest.main()
