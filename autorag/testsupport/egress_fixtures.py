"""Test-only and proof-only egress soak & self-halt worker helpers."""

from __future__ import annotations

import os
import socket
from pathlib import Path
from typing import Any

from autorag.engine.config import ConfigService, get_engine_setting
from autorag.engine.egress_guard import scan_pid_tree_once


def evaluate_soak_pass_marks(
    *,
    non_allowlisted_count: int,
    unreadable_socket_errors: int,
    max_poll_gap_ms: float,
    max_poll_gap_limit_ms: float,
    health_probes_ok: int,
    expected_health_probes: int,
    nic_disconnected: bool,
    require_disconnected: bool = False,
) -> dict[str, Any]:
    """Evaluate explicit soak pass marks: max_gap_ms <= limit, health_ok >= expected, zero violations."""
    checks = {
        "zero_non_allowlisted_sockets": non_allowlisted_count == 0,
        "zero_unreadable_socket_errors": unreadable_socket_errors == 0,
        "max_poll_gap_within_limit": max_poll_gap_ms <= max_poll_gap_limit_ms,
        "health_probes_meet_expected": health_probes_ok >= expected_health_probes,
    }
    if require_disconnected:
        checks["network_disconnected_required"] = nic_disconnected is True
    return {
        "max_poll_gap_limit_ms": max_poll_gap_limit_ms,
        "expected_health_probes": expected_health_probes,
        "require_disconnected": require_disconnected,
        "checks": checks,
        "all_passed": all(checks.values()),
    }


def run_engine_self_halt_worker(trap_port: int, audit_db_path: Path, last_block_path: Path) -> int:
    """Simulated engine process: opens a native socket to trap_port, detects own-PID violation, flushes, and halts."""
    loopback_host = str(ConfigService().safety_floor("network.engine_host"))
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as cli:
        cli.connect((loopback_host, trap_port))
        hit = scan_pid_tree_once(
            root_pid=os.getpid(),
            allowlisted_ports=set(),
            audit_db_path=audit_db_path,
            last_block_path=last_block_path,
            rule_id="OFF-NATIVE-015",
            target_pid=os.getpid(),
        )
        if hit is not None:
            return int(get_engine_setting("egress", "self_test_detect_exit_code"))
    return 0
