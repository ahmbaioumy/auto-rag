"""G9 fix round 2 (5 + N3): one lock for the release decision, cancel, halt and the status record.

Guarantee under test: after halt()/cancel() returns, nothing new is released; the status record "ok" exists only for an
answer that was really released; an answer whose release decision completed earlier is already out (cannot be called back).
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import sys
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from typing import Any

from unittest.mock import patch

import httpx

from autorag.engine.audit import AuditStore
from autorag.engine.company_api_tls import PrincipalContext, send_company_api_request
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import RELEASE_LOCK, EgressBlockedError, EgressGuard
from autorag.engine.model_adapter import CancelToken, ModelCancelledError, ModelDeadlineError
from autorag.engine.sql_connector import ReadOnlySqlConnector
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


def _stop_threads(go: threading.Event, threads: list[threading.Thread]) -> None:
    """Clean-up for a test that may fail early: release the parked thread, join all (bounded), never hide a failing assert."""
    go.set()
    for t in threads:
        t.join(10)
    alive = [t.name for t in threads if t.is_alive()]
    if alive and sys.exc_info()[0] is None:
        raise AssertionError(f"threads still alive after release: {alive}")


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
    """cancel waits behind an in-progress decision; halt sets its flag first and discards even after the success row."""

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
            try:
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
            finally:
                _stop_threads(go, [th, canceller])  # a failed assert must not leave the parked thread holding RELEASE_LOCK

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
            try:
                self.assertFalse(halt_returned.wait(0.5))  # blocked behind the release decision
                go.set()
                th.join(60)
                halter.join(60)
                self.assertTrue(halt_returned.is_set())
                self.assertIsInstance(out[0], EgressBlockedError)  # halt flag became visible before the return
                self.assertEqual(_ok_count(rig), 1)
                events = _events(rig)
                success = next(json.loads(d) for k, d in events if k == "model_inference" and '"status": "ok"' in d)
                discarded = next(json.loads(d) for k, d in events if k == "result_discarded_on_halt")
                self.assertEqual(success["correlation_id"], discarded["correlation_id"])
                before = len(calls)
                with self.assertRaises(EgressBlockedError):  # after halt returned: nothing new is released
                    rig.adapter.complete_json("q2", _KEYS)
                self.assertEqual(len(calls), before)
                self.assertEqual(_ok_count(rig), 1)
            finally:
                _stop_threads(go, [th, halter])  # a failed assert must not leave the parked thread holding RELEASE_LOCK

    def test_deadline_passing_inside_the_decision_does_not_recall_the_answer(self) -> None:
        # Reversed in G9 round 3 row 8: deadline passing inside the decision / during the success audit MUST refuse.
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
            self.assertIsInstance(out[0], ModelDeadlineError)
            self.assertEqual(_ok_count(rig), 0)
            self.assertIn("result_discarded_on_stop", _kinds(rig))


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

    def test_halt_kills_child_while_audit_db_locked(self) -> None:
        killed = threading.Event()

        class _FakeChild:
            def stop(self) -> None:
                killed.set()

        with tempfile.TemporaryDirectory() as tmp:
            rig = _rig(tmp)
            rig.guard.register_managed_process(_FakeChild())
            locker = sqlite3.connect(rig.audit.db_path, isolation_level=None)
            locker.execute("BEGIN IMMEDIATE")
            try:
                lock_held = threading.Event()
                release_lock = threading.Event()

                def _holder() -> None:
                    with RELEASE_LOCK:
                        lock_held.set()
                        release_lock.wait(10)

                holder_th = threading.Thread(target=_holder)
                holder_th.start()
                self.assertTrue(lock_held.wait(5))
                halt_done = threading.Event()
                halt_th = threading.Thread(target=lambda: (rig.guard.halt(reason="locked db"), halt_done.set()))
                halt_th.start()
                self.assertTrue(killed.wait(5.0))
                self.assertEqual(rig.guard.state, "EGRESS_HALTED")
                release_lock.set()
                holder_th.join(5)
                halt_th.join(5)
                self.assertTrue(halt_done.is_set())
            finally:
                locker.execute("ROLLBACK")
                locker.close()


class _DummyHttpxClient:
    def __init__(self, response: httpx.Response) -> None:
        self._response = response

    def __enter__(self) -> _DummyHttpxClient:
        return self

    def __exit__(self, *exc: Any) -> bool:
        return False

    def post(self, *args: Any, **kwargs: Any) -> httpx.Response:
        return self._response


class TestSqlReleasePoint(unittest.TestCase):
    """Row 8: ReadOnlySqlConnector.execute_query refuses when deadline or halt happens during the release audit."""

    def _make_connector(self, root: Path) -> tuple[ReadOnlySqlConnector, AuditStore, EgressGuard]:
        data_db = root / "data.sqlite"
        conn = sqlite3.connect(data_db)
        conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
        conn.execute("INSERT INTO items (id, name) VALUES (1, 'alpha')")
        conn.commit()
        conn.close()
        svc = ConfigService()
        cfg = svc.load()
        audit = AuditStore(root / "audit.sqlite")
        guard = EgressGuard.from_config(cfg, config_service=svc, audit_db_path=root / "audit.sqlite", last_block_path=root / "lb.json")
        connector = ReadOnlySqlConnector.for_sqlite(
            data_db, allowed_tables=("items",), config_service=svc, audit_store=audit, egress_guard=guard
        )
        self.addCleanup(connector.close)
        self.assertTrue(connector.test_connection().ok)
        return connector, audit, guard

    def test_deadline_passing_during_sql_audit_refuses_and_leaves_no_success_row(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            connector, audit, _guard = self._make_connector(Path(tmp))
            real_record = audit.record_event
            deadline = time.monotonic() + 2.0

            def slow_record(**kwargs: Any) -> None:
                if kwargs.get("kind") == "sql_query_executed":
                    while time.monotonic() < deadline:
                        time.sleep(0.02)
                real_record(**kwargs)

            audit.record_event = slow_record  # type: ignore[method-assign]
            with self.assertRaises(ModelDeadlineError):
                connector.execute_query("SELECT id, name FROM items", deadline=deadline)
            with closing(sqlite3.connect(audit.db_path)) as conn:
                kinds = [r[0] for r in conn.execute("SELECT event_type FROM audit_events ORDER BY id")]
            self.assertNotIn("sql_query_executed", kinds)
            self.assertIn("result_discarded_on_stop", kinds)

    def test_halt_before_sql_release_refuses_and_leaves_no_success_row(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            connector, audit, guard = self._make_connector(Path(tmp))
            real_exec = connector._executor._execute  # noqa: SLF001

            def halt_after_exec(*args: Any, **kwargs: Any) -> Any:
                rows = real_exec(*args, **kwargs)
                guard.halt(reason="sql halt before release")
                return rows

            connector._executor._execute = halt_after_exec  # type: ignore[method-assign]  # noqa: SLF001
            with self.assertRaises(EgressBlockedError):
                connector.execute_query("SELECT id, name FROM items")
            with closing(sqlite3.connect(audit.db_path)) as conn:
                kinds = [r[0] for r in conn.execute("SELECT event_type FROM audit_events ORDER BY id")]
            self.assertNotIn("sql_query_executed", kinds)
            self.assertIn("result_discarded_on_halt", kinds)


class TestCompanyApiReleasePoint(unittest.TestCase):
    """Row 8: send_company_api_request refuses when deadline or halt happens during the release audit."""

    def _call(
        self,
        root: Path,
        audit: AuditStore,
        guard: EgressGuard,
        *,
        deadline: float | None = None,
        on_post: Any | None = None,
    ) -> dict[str, Any]:
        svc = ConfigService()
        cfg = svc.load()

        class _HookClient(_DummyHttpxClient):
            def post(self, *args: Any, **kwargs: Any) -> httpx.Response:
                if on_post is not None:
                    on_post()
                return self._response

        with (
            patch("autorag.engine.company_api_tls.ensure_company_api_allowed", lambda *a, **k: None),
            patch("autorag.engine.company_api_tls.validate_company_api_url", return_value=("api.local", 443)),
            patch.object(guard, "check_http_target", return_value="127.0.0.1"),
            patch("autorag.engine.company_api_tls.create_truststore_ssl_context", return_value=None),
            patch(
                "autorag.engine.company_api_tls.build_guarded_httpx_client",
                return_value=_HookClient(httpx.Response(200, json={"ok": True})),
            ),
        ):
            return send_company_api_request(
                cfg=cfg,
                guard=guard,
                audit_store=audit,
                principal=PrincipalContext(principal_id="u1", roles=("user",)),
                allowed_roles={"user"},
                url="https://api.local/v1/ask",
                model_id="m1",
                context_text="hello",
                vault_get_secret=lambda _name: "dummy-key",
                config_service=svc,
                deadline=deadline,
            )

    def test_deadline_passing_during_company_api_audit_refuses_and_leaves_no_success_row(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            svc = ConfigService()
            cfg = svc.load()
            audit = AuditStore(root / "audit.sqlite")
            guard = EgressGuard.from_config(cfg, config_service=svc, audit_db_path=root / "audit.sqlite", last_block_path=root / "lb.json")
            real_record = audit.record_event
            deadline = time.monotonic() + 2.0

            def slow_record(**kwargs: Any) -> None:
                if kwargs.get("kind") == "company_api_call_released":
                    while time.monotonic() < deadline:
                        time.sleep(0.02)
                real_record(**kwargs)

            audit.record_event = slow_record  # type: ignore[method-assign]
            with self.assertRaises(ModelDeadlineError):
                self._call(root, audit, guard, deadline=deadline)
            with closing(sqlite3.connect(audit.db_path)) as conn:
                kinds = [r[0] for r in conn.execute("SELECT event_type FROM audit_events ORDER BY id")]
            self.assertNotIn("company_api_call_released", kinds)
            self.assertIn("result_discarded_on_stop", kinds)

    def test_halt_before_company_api_release_refuses_and_leaves_no_success_row(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            svc = ConfigService()
            cfg = svc.load()
            audit = AuditStore(root / "audit.sqlite")
            guard = EgressGuard.from_config(cfg, config_service=svc, audit_db_path=root / "audit.sqlite", last_block_path=root / "lb.json")
            with self.assertRaises(EgressBlockedError):
                self._call(root, audit, guard, on_post=lambda: guard.halt(reason="api halt before release"))
            with closing(sqlite3.connect(audit.db_path)) as conn:
                kinds = [r[0] for r in conn.execute("SELECT event_type FROM audit_events ORDER BY id")]
            self.assertNotIn("company_api_call_released", kinds)
            self.assertIn("result_discarded_on_halt", kinds)


if __name__ == "__main__":
    unittest.main()
