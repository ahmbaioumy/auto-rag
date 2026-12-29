"""Durable publication latch checked by the web server at every user boundary."""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from collections.abc import Mapping
from pathlib import Path
from typing import Any

_REASONS = {"ai_tested": "UI-PUBLISH-NEEDS-AI_TESTED", "data_built_read": "UI-PUBLISH-NEEDS-DATA_BUILT_READ",
            "step_4a": "UI-PUBLISH-NEEDS-STEP_4A", "update_succeeded": "UI-PUBLISH-NEEDS-UPDATE_SUCCEEDED",
            "user_with_rights": "UI-PUBLISH-NEEDS-USER_WITH_RIGHTS"}


class PublishState:
    """One installation's published flag and the step that must be checked again."""

    def __init__(self, path: Path, *, initial_open: bool = False) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._state: dict[str, Any] = {"published": bool(initial_open), "published_at": "", "reopen_step": "", "reason": "", "checks": {}}
        with self._lock:
            if self.path.exists():
                self._read()
            else:
                self._write()

    def _read(self) -> None:
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(value, dict) or not isinstance(value.get("published"), bool) \
                    or not isinstance(value.get("reopen_step", ""), str):
                raise ValueError("publish_state_invalid")
            self._state = {"published": value["published"], "published_at": value.get("published_at", ""),
                           "reopen_step": value.get("reopen_step", ""),
                           "reason": value.get("reason", ""),
                           "checks": value.get("checks", {}) if isinstance(value.get("checks", {}), dict) else {}}
        except (OSError, ValueError, TypeError):
            self._state = {"published": False, "reopen_step": "", "reason": "UI-PUBLISH-STATE-UNREADABLE", "checks": {}}

    def _write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + ".tmp")
        with temporary.open("w", encoding="utf-8") as stream:
            stream.write(json.dumps(self._state, ensure_ascii=False))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, self.path)

    def is_open(self) -> bool:
        with self._lock:
            self._read()
            return bool(self._state["published"])

    def publish(self, prerequisites: Mapping[str, bool]) -> bool:
        required = ("ai_tested", "data_built_read", "step_4a", "update_succeeded", "user_with_rights")
        with self._lock:
            previous = dict(self._state)
            missing = next((name for name in required if prerequisites.get(name) is not True), "")
            if missing:
                self._state["reason"] = _REASONS[missing]
                self._state["reopen_step"] = _REASONS[missing]
            else:
                self._state.update(published=True, published_at=datetime.now(timezone.utc).isoformat(),
                                   reopen_step="", reason="")
            try:
                self._write()
            except Exception:
                self._state = previous
                return False
            if missing and not previous.get("published"):
                return False
            return bool(self._state["published"])

    def record_step(self, step: str, passed: bool, reason: str = "") -> None:
        with self._lock:
            self._read()
            checks = dict(self._state.get("checks") or {})
            checks[str(step)] = {"passed": bool(passed), "reason": str(reason)}
            self._state["checks"] = checks
            self._write()

    def step_passed(self, step: str) -> bool:
        with self._lock:
            self._read()
            result = (self._state.get("checks") or {}).get(str(step), {})
            return isinstance(result, dict) and result.get("passed") is True

    def reopen(self, step: str) -> None:
        with self._lock:
            self._read()
            self._state["reopen_step"] = str(step)
            checks = dict(self._state.get("checks") or {})
            if "step_4a" in checks:
                checks["step_4a"] = {"passed": False, "reason": str(step)}
                self._state["checks"] = checks
            self._write()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            self._read()
            return dict(self._state)
