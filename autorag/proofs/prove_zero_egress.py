"""Proof (b): Standard-user bounded egress detection & offline observation (WO-G0 Step 7)."""

from __future__ import annotations

import argparse
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

import httpx
import psutil

from autorag.tools.config_loader import load_proof_config
from autorag.tools.manifest import sha256_file, verify_manifest


class EgressBlockedError(RuntimeError):
    """Raised when Python socket guard blocks a non-allowlisted target."""


class WatchdogFailureError(RuntimeError):
    """Raised on fail-closed watchdog initialization, polling, or AccessDenied failure."""


class SocketGuard:
    """Application-level outbound socket allow-list guard with real socket interception."""

    def __init__(self, allowlist: set[tuple[str, int]] | None = None) -> None:
        self.allowlist = allowlist or set()

    def check_target(self, addr: Any) -> None:
        if not isinstance(addr, tuple) or len(addr) < 2:
            raise EgressBlockedError(f"Blocked non-IP outbound target {addr!r}")
        host, port = str(addr[0]), int(addr[1])
        if (host, port) not in self.allowlist:
            raise EgressBlockedError(f"Blocked non-allowlisted outbound target {host}:{port}")

    @contextmanager
    def intercept_sockets(self) -> Iterator[None]:
        """Monkey-patch socket.socket.connect / connect_ex to intercept real Python connections."""
        orig_connect = socket.socket.connect
        orig_connect_ex = socket.socket.connect_ex
        guard = self

        def _guarded_connect(sock_self: socket.socket, address: Any) -> Any:
            guard.check_target(address)
            return orig_connect(sock_self, address)

        def _guarded_connect_ex(sock_self: socket.socket, address: Any) -> Any:
            guard.check_target(address)
            return orig_connect_ex(sock_self, address)

        socket.socket.connect = _guarded_connect  # type: ignore[method-assign]
        socket.socket.connect_ex = _guarded_connect_ex  # type: ignore[method-assign]
        try:
            yield
        finally:
            socket.socket.connect = orig_connect  # type: ignore[method-assign]
            socket.socket.connect_ex = orig_connect_ex  # type: ignore[method-assign]


def _record_egress_block(
    audit_db_path: Path | None,
    last_block_path: Path | None,
    payload: dict[str, Any],
) -> None:
    """Synchronously flush egress_blocked row to audit.sqlite and atomic last_egress_block.json."""
    if audit_db_path is not None:
        audit_db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(audit_db_path)) as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS audit_events ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "timestamp_utc TEXT NOT NULL, "
                "event_type TEXT NOT NULL, "
                "rule_id TEXT NOT NULL, "
                "pid INTEGER NOT NULL, "
                "protocol TEXT NOT NULL, "
                "remote_ip TEXT NOT NULL, "
                "remote_port INTEGER NOT NULL)"
            )
            conn.execute(
                "INSERT INTO audit_events (timestamp_utc, event_type, rule_id, pid, protocol, remote_ip, remote_port) "
                "VALUES (?, 'egress_blocked', ?, ?, ?, ?, ?)",
                (
                    payload["timestamp_utc"],
                    payload["rule_id"],
                    int(payload["pid"]),
                    str(payload.get("protocol", "UNKNOWN")),
                    str(payload["remote_ip"]),
                    int(payload["remote_port"]),
                ),
            )
            conn.commit()

    if last_block_path is not None:
        last_block_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = last_block_path.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp_path, last_block_path)


def _collect_tree_pids(root_pid: int) -> list[psutil.Process]:
    try:
        root_proc = psutil.Process(root_pid)
        procs = [root_proc]
        procs.extend(root_proc.children(recursive=True))
        return procs
    except Exception as exc:
        raise WatchdogFailureError(f"Watchdog process tree inspection failed: {exc}") from exc


def scan_pid_tree_once(
    *,
    root_pid: int,
    allowlisted_ports: set[int],
    audit_db_path: Path | None,
    last_block_path: Path | None,
    rule_id: str = "OFF-NATIVE-015",
    target_pid: int | None = None,
    allowed_system_pids: set[int] | None = None,
) -> dict[str, Any] | None:
    """Scan root_pid and all descendant PIDs for non-allowlisted TCP/UDP sockets; fail closed on AccessDenied."""
    allowed_sys = allowed_system_pids or set()
    procs = _collect_tree_pids(root_pid)
    for proc in procs:
        if target_pid is not None and proc.pid != target_pid:
            continue
        try:
            conns = proc.net_connections(kind="inet")
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied as exc:
            if proc.pid in allowed_sys:
                continue
            raise WatchdogFailureError(
                f"Fail-closed: AccessDenied reading sockets for PID {proc.pid} (not in allowed_system_pids)"
            ) from exc
        except Exception as exc:
            raise WatchdogFailureError(f"Watchdog net_connections failed for PID {proc.pid}: {exc}") from exc

        for conn in conns:
            is_udp = conn.type == socket.SOCK_DGRAM
            raddr = conn.raddr
            laddr = conn.laddr
            if is_udp:
                # On Windows, GetExtendedUdpTable exposes UDP sockets via laddr with empty raddr.
                if not laddr and not raddr:
                    continue
                if raddr and raddr.ip in ("127.0.0.1", "::1") and int(raddr.port) in allowlisted_ports:
                    continue
                if not raddr and laddr and laddr.ip in ("127.0.0.1", "::1") and int(laddr.port) in allowlisted_ports:
                    continue
                rip = raddr.ip if raddr else laddr.ip
                rport = int(raddr.port) if raddr else int(laddr.port)
                payload = {
                    "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                    "rule_id": rule_id,
                    "pid": proc.pid,
                    "remote_ip": rip,
                    "remote_port": rport,
                    "protocol": "UDP",
                }
                _record_egress_block(audit_db_path, last_block_path, payload)
                return payload

            if not raddr:
                continue
            rip, rport = raddr.ip, int(raddr.port)
            if rip in ("127.0.0.1", "::1") and rport in allowlisted_ports:
                continue
            payload = {
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "rule_id": rule_id,
                "pid": proc.pid,
                "remote_ip": rip,
                "remote_port": rport,
                "protocol": "TCP",
            }
            _record_egress_block(audit_db_path, last_block_path, payload)
            return payload
    return None


def wait_for_violation_and_kill(
    *,
    root_pid: int,
    target_child_pid: int,
    allowlisted_ports: set[int],
    audit_db_path: Path,
    last_block_path: Path,
    timeout_s: float = 5.0,
    poll_interval_s: float = 0.05,
    kill_wait_s: float = 5.0,
    allowed_system_pids: set[int] | None = None,
) -> dict[str, Any]:
    """Poll descendant child PID for non-allowlisted socket, log synchronously, and kill child."""
    deadline = time.perf_counter() + timeout_s
    while time.perf_counter() < deadline:
        hit = scan_pid_tree_once(
            root_pid=root_pid,
            allowlisted_ports=allowlisted_ports,
            audit_db_path=audit_db_path,
            last_block_path=last_block_path,
            rule_id="OFF-CHILD-011",
            target_pid=target_child_pid,
            allowed_system_pids=allowed_system_pids,
        )
        if hit is not None:
            try:
                child = psutil.Process(target_child_pid)
                child.kill()
                child.wait(timeout=kill_wait_s)
                hit["killed"] = True
            except Exception:
                hit["killed"] = False
            return hit
        time.sleep(poll_interval_s)
    raise RuntimeError(f"Timed out waiting for child PID {target_child_pid} socket violation")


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
    """Evaluate explicit soak pass marks (B2): max_gap_ms <= limit, health_ok >= expected, zero violations."""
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


def wait_for_server_ready(
    *,
    probe: Callable[[], bool],
    on_tick: Callable[[], None],
    timeout_s: float,
    poll_s: float,
    probe_interval_s: float | None = None,
    clock: Callable[[], float] = time.perf_counter,
    sleeper: Callable[[float], None] = time.sleep,
) -> int:
    """Poll probe() until it returns True while calling on_tick() every poll_s (egress stays covered).

    probe() is attempted at most every probe_interval_s (defaults to poll_s). Returns the number of
    on_tick() calls performed. Raises RuntimeError if the server is not ready within timeout_s.
    """
    started = clock()
    next_probe_s = 0.0
    probe_every = probe_interval_s if probe_interval_s is not None else poll_s
    ticks = 0
    while clock() - started < timeout_s:
        on_tick()
        ticks += 1
        now_s = clock() - started
        if now_s >= next_probe_s:
            if probe():
                return ticks
            next_probe_s = now_s + probe_every
        sleeper(poll_s)
    raise RuntimeError(f"llama-server /health not ready within {timeout_s:g}s; cannot start offline soak")


def effective_max_poll_gap_ms(readiness_max_poll_gap_ms: float, soak_max_poll_gap_ms: float) -> float:
    """Return the single acceptance max poll gap across readiness and soak phases.

    Readiness gaps are never discarded; the larger of the two phase maxima is the one tested
    against the configured limit, so a >limit gap during readiness fails acceptance.
    """
    return max(float(readiness_max_poll_gap_ms), float(soak_max_poll_gap_ms))


def run_engine_self_halt_worker(trap_port: int, audit_db_path: Path, last_block_path: Path) -> int:
    """Simulated engine process: opens a native socket to trap_port, detects own-PID violation, flushes, and halts."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as cli:
        cli.connect(("127.0.0.1", trap_port))
        hit = scan_pid_tree_once(
            root_pid=os.getpid(),
            allowlisted_ports=set(),
            audit_db_path=audit_db_path,
            last_block_path=last_block_path,
            rule_id="OFF-NATIVE-015",
            target_pid=os.getpid(),
        )
        if hit is not None:
            # Synchronous flush completed before immediate halt (OFF-HALT-017)
            return 99
    return 0


def _snapshot_network_interfaces() -> dict[str, Any]:
    """Record current network adapter status (read-only) for scope honesty."""
    stats = psutil.net_if_stats()
    addrs = psutil.net_if_addrs()
    non_loopback_up: list[str] = []
    for name, st in stats.items():
        if not st.isup:
            continue
        has_non_loopback = any(
            a.family in (socket.AF_INET, socket.AF_INET6)
            and not a.address.startswith(("127.", "::1", "fe80:"))
            for a in addrs.get(name, [])
        )
        if has_non_loopback:
            non_loopback_up.append(name)
    return {
        "non_loopback_adapters_up": non_loopback_up,
        "nic_disconnected": len(non_loopback_up) == 0,
    }


def run_guard_mode(out_path: Path, *, config_path: Path | None = None) -> dict[str, Any]:
    """Run Sub-proof 7b: real socket interception, own-PID halt, separate TCP & UDP child kills, fail-closed checks."""
    cfg = load_proof_config(config_path)["egress"]
    poll_ms = int(cfg["guard_poll_interval_ms"])
    child_timeout = float(cfg["child_timeout_sec"])
    child_kill_wait = float(cfg["child_kill_wait_sec"])
    self_halt_timeout = float(cfg["self_halt_timeout_sec"])
    trap_udp_port = int(cfg["trap_udp_port"])
    allowed_sys = set(int(x) for x in cfg.get("allowed_system_pids", []))

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        audit_db = tmp_path / "audit.sqlite"
        block_json = tmp_path / "last_egress_block.json"

        # (i) Real Python socket interception against a live loopback trap listener
        python_guard_blocked = False
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as trap_srv:
            trap_srv.bind(("127.0.0.1", 0))
            trap_srv.listen(1)
            trap_port = trap_srv.getsockname()[1]
            guard = SocketGuard(allowlist={("127.0.0.1", trap_port + 1)})
            with guard.intercept_sockets():
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as cli:
                    try:
                        cli.connect(("127.0.0.1", trap_port))
                    except EgressBlockedError:
                        python_guard_blocked = True

        # (ii) Real engine-own-PID native socket violation + synchronous flush + immediate halt (exit code 99)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as own_srv:
            own_srv.bind(("127.0.0.1", 0))
            own_srv.listen(1)
            own_port = own_srv.getsockname()[1]
            own_res = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "autorag.proofs.prove_zero_egress",
                    "--self-halt-probe",
                    "--trap-port",
                    str(own_port),
                    "--audit-db",
                    str(audit_db),
                    "--last-block",
                    str(block_json),
                ],
                capture_output=True,
                text=True,
                timeout=self_halt_timeout,
            )
            own_pid_halted = own_res.returncode == 99

        # (iii-a) Separate descendant child-PID TCP violation -> OFF-CHILD-011 + kill
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as tcp_srv:
            tcp_srv.bind(("127.0.0.1", 0))
            tcp_srv.listen(1)
            tcp_port = tcp_srv.getsockname()[1]
            tcp_child_code = (
                "import socket, time; "
                f"s = socket.socket(socket.AF_INET, socket.SOCK_STREAM); s.connect(('127.0.0.1', {tcp_port})); "
                "time.sleep(10)"
            )
            tcp_proc = subprocess.Popen([sys.executable, "-c", tcp_child_code])
            try:
                tcp_hit = wait_for_violation_and_kill(
                    root_pid=os.getpid(),
                    target_child_pid=tcp_proc.pid,
                    allowlisted_ports=set(),
                    audit_db_path=audit_db,
                    last_block_path=block_json,
                    timeout_s=child_timeout,
                    poll_interval_s=poll_ms / 1000.0,
                    kill_wait_s=child_kill_wait,
                    allowed_system_pids=allowed_sys,
                )
            finally:
                if tcp_proc.poll() is None:
                    tcp_proc.kill()
                    tcp_proc.wait(timeout=child_kill_wait)

        # (iii-b) Separate descendant child-PID UDP violation -> OFF-CHILD-011 + kill
        udp_child_code = (
            "import socket, time; "
            f"s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(('127.0.0.1', {trap_udp_port})); "
            "time.sleep(10)"
        )
        udp_proc = subprocess.Popen([sys.executable, "-c", udp_child_code])
        try:
            udp_hit = wait_for_violation_and_kill(
                root_pid=os.getpid(),
                target_child_pid=udp_proc.pid,
                allowlisted_ports=set(),
                audit_db_path=audit_db,
                last_block_path=block_json,
                timeout_s=child_timeout,
                poll_interval_s=poll_ms / 1000.0,
                kill_wait_s=child_kill_wait,
                allowed_system_pids=allowed_sys,
            )
        finally:
            if udp_proc.poll() is None:
                udp_proc.kill()
                udp_proc.wait(timeout=child_kill_wait)

        # (iv) Verify audit.sqlite & last_egress_block.json captured all 3 violations (own, TCP child, UDP child)
        with closing(sqlite3.connect(audit_db)) as conn:
            rows = conn.execute(
                "SELECT rule_id, protocol FROM audit_events WHERE event_type='egress_blocked'"
            ).fetchall()
        last_block_exists = block_json.is_file()

        # (v) Fail-closed watchdog checks: init failure + AccessDenied polling failure
        fail_closed_init_ok = False
        try:
            _collect_tree_pids(-999999)
        except WatchdogFailureError:
            fail_closed_init_ok = True

        fail_closed_access_denied_ok = False
        from unittest import mock

        fake_proc = mock.Mock(pid=os.getpid())
        fake_proc.children.return_value = []
        fake_proc.net_connections.side_effect = psutil.AccessDenied(pid=os.getpid())
        with mock.patch("autorag.proofs.prove_zero_egress.psutil.Process", return_value=fake_proc):
            try:
                scan_pid_tree_once(
                    root_pid=os.getpid(),
                    allowlisted_ports=set(),
                    audit_db_path=None,
                    last_block_path=None,
                    allowed_system_pids=allowed_sys,
                )
            except WatchdogFailureError:
                fail_closed_access_denied_ok = True

    tcp_ok = tcp_hit.get("killed") is True and tcp_hit.get("protocol") == "TCP"
    udp_ok = udp_hit.get("killed") is True and udp_hit.get("protocol") == "UDP"
    halt_log_ok = len(rows) >= 3 and last_block_exists and ("OFF-NATIVE-015", "TCP") in rows and ("OFF-CHILD-011", "UDP") in rows
    fail_closed_ok = fail_closed_init_ok and fail_closed_access_denied_ok

    all_pass = python_guard_blocked and own_pid_halted and tcp_ok and udp_ok and halt_log_ok and fail_closed_ok
    report = {
        "proof": "zero_egress_guard",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "evidence_scope": "bounded_detect_and_kill",
        "residual_risk": "<250 ms native short-burst residual risk retained (user-mode psutil polling)",
        "poll_interval_ms": poll_ms,
        "checks": {
            "python_socket_guard_real_intercept": python_guard_blocked,
            "engine_own_pid_off_native_015_halted": own_pid_halted,
            "child_pid_tcp_off_child_011": tcp_ok,
            "child_pid_udp_off_child_011": udp_ok,
            "synchronous_halt_log_off_halt_017": halt_log_ok,
            "fail_closed_watchdog_init_and_access_denied": fail_closed_ok,
        },
        "detected_protocols": {"tcp_child": tcp_hit.get("protocol"), "udp_child": udp_hit.get("protocol")},
        "status": "PASS" if all_pass else "FAIL",
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if not all_pass:
        raise RuntimeError(f"Guard proof failed: {report}")
    return report


def run_offline_soak_mode(
    duration_min: float | None,
    out_path: Path,
    *,
    log_file: Path | None = None,
    merge_into: Path | None = None,
    config_path: Path | None = None,
    require_disconnected: bool = False,
) -> dict[str, Any]:
    """Run Sub-proof 7a: manifest+GGUF verified soak with active /health probes, fail-closed AccessDenied, and explicit pass marks."""
    cfg_all = load_proof_config(config_path)
    p_cfg = cfg_all["paths"]
    e_cfg = cfg_all["egress"]
    llm_cfg = cfg_all["llm_loopback"]

    staging_root = Path(p_cfg["staging_root"]).resolve()
    manifest_path = Path(p_cfg["manifest_path"]).resolve()
    anchor_path = Path(p_cfg["manifest_anchor_path"]).resolve()

    # Every-load manifest + tree-hash + GGUF + DPAPI verification before launch (B4 / A2)
    manifest_res = verify_manifest(manifest_path, anchor_path, staging_root, verify_dpapi=True)
    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
    assets_by_cat = {a["category"]: a for a in manifest_data["assets"]}
    llama_exe = (staging_root / assets_by_cat["llm_binary"]["local_path"]).resolve()
    gguf_asset = assets_by_cat["gguf_model"]
    gguf_path = (staging_root / gguf_asset["local_path"]).resolve()
    if sha256_file(gguf_path) != str(gguf_asset["sha256"]).upper():
        raise RuntimeError("OFF-CHK-006: GGUF SHA-256 mismatch before soak launch")

    dur_min = float(duration_min if duration_min is not None else e_cfg["soak_duration_min"])
    poll_interval_ms = int(e_cfg["soak_poll_interval_ms"])
    max_poll_gap_limit_ms = float(e_cfg["soak_max_poll_gap_limit_ms"])
    http_timeout_s = float(e_cfg["soak_http_timeout_sec"])
    initial_health_delay_s = float(e_cfg["soak_initial_health_delay_sec"])
    health_interval_s = float(e_cfg["soak_health_interval_sec"])
    progress_interval_s = float(e_cfg["soak_progress_interval_sec"])
    shutdown_timeout_s = float(e_cfg["soak_shutdown_timeout_sec"])
    kill_wait_s = float(e_cfg["soak_kill_wait_sec"])
    ready_timeout_s = float(e_cfg["soak_server_ready_timeout_sec"])
    ready_poll_s = float(e_cfg["soak_server_ready_poll_sec"])
    allowed_sys = set(int(x) for x in e_cfg.get("allowed_system_pids", []))
    host = str(llm_cfg["host"])

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        port = int(s.getsockname()[1])

    env = dict(os.environ)
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        env.pop(k, None)
    env["HF_HUB_OFFLINE"] = "1"
    env["TRANSFORMERS_OFFLINE"] = "1"
    env["PIP_NO_INDEX"] = "1"
    env["NO_PROXY"] = "*"

    cmd = [
        str(llama_exe),
        "--host",
        host,
        "--port",
        str(port),
        "--no-webui",
        "--no-agent",
        "--cors-origins",
        str(llm_cfg["cors_origins"]),
        "--no-cors-credentials",
        "--model",
        str(gguf_path),
        "--ctx-size",
        str(int(e_cfg["soak_ctx_size"])),
        "--threads",
        str(int(e_cfg["soak_threads"])),
    ]
    nic_snapshot = _snapshot_network_interfaces()
    proc = subprocess.Popen(
        cmd,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    polls = 0
    health_probes_ok = 0
    unreadable_socket_errors = 0
    non_allowlisted: list[dict[str, Any]] = []
    guard_started = time.perf_counter()
    last_poll_t = guard_started
    max_poll_gap_ms = 0.0
    readiness_max_poll_gap_ms = 0.0
    gap_sum_ms = 0.0
    in_readiness = True
    duration_s = max(1.0, dur_min * 60.0)
    next_log_s = 0.0

    def _emit_progress(msg: str) -> None:
        line = f"[{datetime.now(timezone.utc).isoformat()}] {msg}"
        print(line, file=sys.stderr, flush=True)
        if log_file is not None:
            log_file.parent.mkdir(parents=True, exist_ok=True)
            with log_file.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")

    if log_file is not None and log_file.exists():
        log_file.unlink()

    client = httpx.Client(trust_env=False, timeout=http_timeout_s)
    try:
        engine_proc = psutil.Process(os.getpid())

        def _scan_egress_once() -> None:
            nonlocal unreadable_socket_errors
            if proc.poll() is not None:
                raise RuntimeError(f"llama-server exited unexpectedly during soak: {proc.returncode}")
            scanned = [engine_proc] + engine_proc.children(recursive=True)
            for p in scanned:
                try:
                    conns = p.net_connections(kind="inet")
                except psutil.NoSuchProcess:
                    continue
                except psutil.AccessDenied:
                    if p.pid in allowed_sys:
                        continue
                    unreadable_socket_errors += 1
                    raise WatchdogFailureError(
                        f"Fail-closed during soak: AccessDenied reading sockets for PID {p.pid}"
                    )
                for c in conns:
                    if c.type == socket.SOCK_DGRAM:
                        non_allowlisted.append({"pid": p.pid, "proto": "UDP", "laddr": str(c.laddr), "raddr": str(c.raddr)})
                    elif (c.laddr and c.laddr.ip not in ("127.0.0.1", "::1")) or (
                        c.raddr and c.raddr.ip not in ("127.0.0.1", "::1")
                    ):
                        non_allowlisted.append({"pid": p.pid, "proto": "TCP", "laddr": str(c.laddr), "raddr": str(c.raddr)})

        def _egress_tick() -> None:
            nonlocal last_poll_t, max_poll_gap_ms, readiness_max_poll_gap_ms, gap_sum_ms, polls
            now_t = time.perf_counter()
            if polls > 0:
                gap_ms = (now_t - last_poll_t) * 1000.0
                gap_sum_ms += gap_ms
                if gap_ms > max_poll_gap_ms:
                    max_poll_gap_ms = gap_ms
                if in_readiness and gap_ms > readiness_max_poll_gap_ms:
                    readiness_max_poll_gap_ms = gap_ms
            last_poll_t = now_t
            _scan_egress_once()
            polls += 1

        def _probe_health(timeout_s: float | None = None) -> bool:
            try:
                resp = client.get(f"http://{host}:{port}/health", timeout=timeout_s) if timeout_s is not None else client.get(
                    f"http://{host}:{port}/health"
                )
                return resp.status_code == 200
            except httpx.HTTPError:
                return False

        _emit_progress(
            f"SOAK_START engine_pid={engine_proc.pid} child_pid={proc.pid} duration_min={dur_min} "
            f"manifest_assets={manifest_res['verified_assets']} nic_disconnected={nic_snapshot['nic_disconnected']} "
            f"ready_timeout_s={ready_timeout_s}"
        )
        # Wait for llama-server readiness BEFORE the soak timer and probe schedule start,
        # while egress polling stays active across the whole wait (tick at the soak poll cadence;
        # each readiness probe is capped so it cannot create a >max_poll_gap_limit_ms blind spot).
        tick_interval_s = poll_interval_ms / 1000.0
        ready_probe_timeout_s = min(ready_poll_s, tick_interval_s)
        ready_ticks = wait_for_server_ready(
            probe=lambda: _probe_health(ready_probe_timeout_s),
            on_tick=_egress_tick,
            timeout_s=ready_timeout_s,
            poll_s=tick_interval_s,
            probe_interval_s=ready_poll_s,
        )
        ready_wait_s = round(time.perf_counter() - guard_started, 2)
        _emit_progress(
            f"SOAK_SERVER_READY ready_wait_s={ready_wait_s} ready_ticks={ready_ticks}; starting soak timer"
        )

        # Do NOT reset the gap counters: readiness gaps plus the readiness→soak transition gap
        # count toward the single measured max_poll_gap_ms. readiness_max_poll_gap_ms reports
        # that phase on its own; acceptance fails if either exceeds the configured limit.
        in_readiness = False
        started = time.perf_counter()
        next_health_s = initial_health_delay_s
        while (time.perf_counter() - started) < duration_s:
            _egress_tick()
            elapsed = time.perf_counter() - started
            if elapsed >= next_health_s:
                if _probe_health():
                    health_probes_ok += 1
                next_health_s = elapsed + health_interval_s
            if elapsed >= next_log_s:
                _emit_progress(
                    f"SOAK_PROGRESS elapsed_s={elapsed:.1f}/{duration_s:.1f} polls={polls} "
                    f"max_gap_ms={max_poll_gap_ms:.1f} health_ok={health_probes_ok} "
                    f"unreadable={unreadable_socket_errors} non_allowlisted={len(non_allowlisted)}"
                )
                next_log_s = elapsed + progress_interval_s
            time.sleep(poll_interval_ms / 1000.0)
    finally:
        client.close()
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=shutdown_timeout_s)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=kill_wait_s)

    elapsed_s = round(time.perf_counter() - started, 2)
    mean_gap_ms = round(gap_sum_ms / max(polls - 1, 1), 2)
    expected_health = (
        max(1, int(max(0.0, duration_s - initial_health_delay_s) // health_interval_s) + 1)
        if duration_s >= initial_health_delay_s
        else 0
    )
    pass_marks = evaluate_soak_pass_marks(
        non_allowlisted_count=len(non_allowlisted),
        unreadable_socket_errors=unreadable_socket_errors,
        max_poll_gap_ms=round(effective_max_poll_gap_ms(readiness_max_poll_gap_ms, max_poll_gap_ms), 2),
        max_poll_gap_limit_ms=max_poll_gap_limit_ms,
        health_probes_ok=health_probes_ok,
        expected_health_probes=expected_health,
        nic_disconnected=bool(nic_snapshot["nic_disconnected"]),
        require_disconnected=require_disconnected,
    )
    passed = pass_marks["all_passed"]
    obs_mode = "guard-active, disconnected" if nic_snapshot["nic_disconnected"] else "guard-active, connected"
    report = {
        "proof": "offline_soak",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "observation_mode": obs_mode,
        "engine_pid": os.getpid(),
        "child_pid": proc.pid,
        "manifest_verified_before_launch": True,
        "manifest_verified_assets": manifest_res["verified_assets"],
        "dpapi_anchors_verified": manifest_res["dpapi_anchors_verified"],
        "network_interfaces_snapshot": nic_snapshot,
        "duration_min_requested": dur_min,
        "server_ready_wait_sec": ready_wait_s,
        "server_ready_poll_ticks": ready_ticks,
        "readiness_max_poll_gap_ms": round(readiness_max_poll_gap_ms, 2),
        "elapsed_sec": elapsed_s,
        "poll_interval_ms": poll_interval_ms,
        "max_poll_gap_ms": round(effective_max_poll_gap_ms(readiness_max_poll_gap_ms, max_poll_gap_ms), 2),
        "mean_poll_gap_ms": mean_gap_ms,
        "total_polls": polls,
        "health_probes_ok": health_probes_ok,
        "expected_health_probes": expected_health,
        "unreadable_socket_errors": unreadable_socket_errors,
        "non_allowlisted_sockets": len(non_allowlisted),
        "violations": non_allowlisted[:10],
        "pass_marks": pass_marks,
        "evidence_scope": "bounded_detect_and_kill",
        "residual_risk": "<250 ms target polling + measured max_poll_gap_ms native short-burst residual risk retained",
        "status": "PASS" if passed else "FAIL",
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if merge_into is not None:
        merge_into.parent.mkdir(parents=True, exist_ok=True)
        existing = json.loads(merge_into.read_text(encoding="utf-8")) if merge_into.is_file() else {}
        existing["offline_soak"] = report
        merge_into.write_text(json.dumps(existing, indent=2) + "\n", encoding="utf-8")
    _emit_progress(
        f"SOAK_DONE status={report['status']} elapsed_s={elapsed_s} polls={polls} "
        f"max_gap_ms={report['max_poll_gap_ms']} health_ok={health_probes_ok} non_allowlisted={len(non_allowlisted)}"
    )
    if not passed:
        raise RuntimeError(f"Soak failed: {report}")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="WO-G0 Step 7: Bounded egress detection proof.")
    parser.add_argument("--mode", choices=("guard", "offline_soak"))
    parser.add_argument("--duration-min", type=float, default=None)
    parser.add_argument("--log-file", type=Path, default=None)
    parser.add_argument("--also-merge-into", type=Path, default=None)
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--require-disconnected", action="store_true")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--self-halt-probe", action="store_true")
    parser.add_argument("--trap-port", type=int)
    parser.add_argument("--audit-db", type=Path)
    parser.add_argument("--last-block", type=Path)
    args = parser.parse_args(argv)

    if args.self_halt_probe:
        return run_engine_self_halt_worker(args.trap_port, args.audit_db, args.last_block)
    if not args.mode or not args.out:
        parser.error("--mode and --out are required unless --self-halt-probe is set")
    if args.mode == "guard":
        res = run_guard_mode(args.out, config_path=args.config)
    else:
        res = run_offline_soak_mode(
            args.duration_min,
            args.out,
            log_file=args.log_file,
            merge_into=args.also_merge_into,
            config_path=args.config,
            require_disconnected=args.require_disconnected,
        )
    print(json.dumps(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
