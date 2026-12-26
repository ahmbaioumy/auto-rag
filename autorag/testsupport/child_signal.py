"""Waiting for a child process or a thread signal, with the limits taken from engine settings (no literals, no fixed sleeps).

Limits live in autorag/config/g1_config.yaml, section proof_runtime. A child that exits early is reported at once with
its exit code (a crash is not a slow start); a slow start is simply waited for, up to the configured limit.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from autorag.engine.config import get_engine_setting


def _limit(key: str) -> float:
    return float(get_engine_setting("proof_runtime", key))


def signal_limit() -> float:
    """Seconds to wait for an in-process thread signal (Event / join)."""
    return _limit("thread_signal_wait_sec")


def child_exit_limit() -> float:
    """Seconds a child process may take to start AND finish a short job (or to die after kill)."""
    return _limit("child_exit_wait_sec")


def wait_for_ready_file(ready: Path, proc: subprocess.Popen) -> None:
    """Block until the child has written its ready file; fail early if the child exits first, late if the limit passes."""
    limit = _limit("child_ready_wait_sec")
    poll = _limit("poll_interval_sec")
    waited = 0.0
    while not ready.exists():
        try:
            code = proc.wait(timeout=poll)  # wakes at once if the child exits; otherwise this is the poll interval
        except subprocess.TimeoutExpired:
            waited += poll
            if waited >= limit:
                raise AssertionError(f"child gave no ready signal within {limit} seconds") from None
            continue
        if ready.exists():
            return
        raise AssertionError(f"child exited with code {code} before it signalled ready")
