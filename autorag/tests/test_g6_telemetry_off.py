"""WO-G6-DOCS S-B1 Step 0 part (c): failing-first tests for ONNX Runtime telemetry-off ordering.

Proves:
- disable_telemetry_events() is called BEFORE the FIRST InferenceSession() construction.
- The assertion helper detects and fails if InferenceSession() is called before disable_telemetry_events().
- Real onnxruntime in the isolated venv exposes disable_telemetry_events and accepts it before InferenceSession.
"""

from __future__ import annotations

import os
import subprocess
import unittest
from pathlib import Path

from autorag.engine import embedding_adapter


class _FakeOrt:
    def __init__(self, events: list[str]) -> None:
        self._events = events

    def disable_telemetry_events(self) -> None:
        self._events.append("disable_telemetry_events")

    def InferenceSession(self, model_path: str, providers: list[str] | None = None) -> dict[str, object]:
        self._events.append("InferenceSession")
        return {"model_path": model_path, "providers": providers}


class TestOrtTelemetryOrdering(unittest.TestCase):
    def test_disable_telemetry_called_before_first_session(self) -> None:
        events: list[str] = []
        fake_ort = _FakeOrt(events)
        session = embedding_adapter.create_ort_session(fake_ort, "model.onnx", providers=["CPUExecutionProvider"])
        self.assertIsNotNone(session)
        self.assertEqual(events, ["disable_telemetry_events", "InferenceSession"])
        self.assertLess(events.index("disable_telemetry_events"), events.index("InferenceSession"))

    def test_order_guard_fails_if_session_called_before_disable(self) -> None:
        reversed_events = ["InferenceSession", "disable_telemetry_events"]
        with self.assertRaises(AssertionError):
            embedding_adapter.assert_telemetry_disabled_first(reversed_events)

    def test_order_guard_fails_if_disable_missing(self) -> None:
        with self.assertRaises(AssertionError):
            embedding_adapter.assert_telemetry_disabled_first(["InferenceSession"])

    def test_real_ort_in_isolated_venv_exposes_disable_telemetry_events(self) -> None:
        py = Path(os.path.expandvars(r"%TEMP%\g6-step0-venv\Scripts\python.exe"))
        if not py.is_file():
            self.skipTest("Isolated venv not present")
        code = (
            "import onnxruntime as ort\n"
            "assert callable(getattr(ort, 'disable_telemetry_events', None))\n"
            "ort.disable_telemetry_events()\n"
            "print('ort_telemetry_disabled_ok', ort.__version__)\n"
        )
        proc = subprocess.run([str(py), "-B", "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")
        self.assertIn("ort_telemetry_disabled_ok", proc.stdout)


if __name__ == "__main__":
    unittest.main()
