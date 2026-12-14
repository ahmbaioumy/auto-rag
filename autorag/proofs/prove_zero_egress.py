"""Proof (b): Standard-user bounded egress detection & 30-min offline observation (WO-G0 Step 7)."""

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
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psutil


class EgressBlockedError(RuntimeError):
    """Raised when Python socket guard blocks a non-allowlisted target."""


class WatchdogFailureError(RuntimeError):
    """Raised on fail-closed watchdog initialization or polling failure."""


class SocketGuard:
    """Application-level outbound socket allow-list guard."""

    def __init__(self, allowlist: set[tuple[str, int]] | None = None) -> None:
        self.allowlist = allowlist or set()

    def check_target(self, addr: tuple[str, int]) -> None:
        host, port = addr[0], int(addr[1])
        if (host, port) not in self.allowlist:
            raise EgressBlockedError(f"Blocked non-allowlisted outbound target {host}:{port}")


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
                "remote_ip TEXT NOT NULL, "
                "remote_port INTEGER NOT NULL)"
            )
            conn.execute(
                "INSERT INTO audit_events (timestamp_utc, event_type, rule_id, pid, remote_ip, remote_port) "
                "VALUES (?, 'egress_blocked', ?, ?, ?, ?)",
                (
                    payload["timestamp_utc"],
                    payload["rule_id"],
                    int(payload["pid"]),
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
) -> dict[str, Any] | None:
    """Scan root_pid and all descendant PIDs for non-allowlisted TCP/UDP sockets."""
    procs = _collect_tree_pids(root_pid)
    for proc in procs:
        if target_pid is not None and proc.pid != target_pid:
            continue
        try:
            conns = proc.net_connections(kind="inet")
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        except Exception as exc:
            raise WatchdogFailureError(f"Watchdog net_connections failed: {exc}") from exc

        for conn in conns:
            raddr = conn.raddr
            if not raddr:
                continue
            rip, rport = raddr.ip, int(raddr.port)
            if rip in ("127.0.0.1", "::1") and rport in allowlisted_ports:
                continue
            if target_pid is None and rip not in ("127.0.0.1", "::1") and proc.pid == os.getpid():
                # Only inspect loopback/test violations in unit tests if target_pid is None
                pass
            payload = {
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "rule_id": rule_id,
                "pid": proc.pid,
                "remote_ip": rip,
                "remote_port": rport,
                "protocol": "UDP" if conn.type == socket.SOCK_DGRAM else "TCP",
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
        )
        if hit is not None:
            try:
                child = psutil.Process(target_child_pid)
                child.kill()
                child.wait(timeout=5)
                hit["killed"] = True
            except Exception:
                hit["killed"] = False
            return hit
        time.sleep(poll_interval_s)
    raise RuntimeError(f"Timed out waiting for child PID {target_child_pid} socket violation")


def run_guard_mode(out_path: Path) -> dict[str, Any]:
    """Run Sub-proof 7b: 5 guard, watchdog, synchronous halt-log, and fail-closed checks."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        audit_db = tmp_path / "audit.sqlite"
        block_json = tmp_path / "last_egress_block.json"

        # (i) Pure-Python socket guard
        guard = SocketGuard(allowlist={("127.0.0.1", 18080)})
        python_guard_blocked = False
        try:
            guard.check_target(("127.0.0.1", 19999))
        except EgressBlockedError:
            python_guard_blocked = True

        # (ii) Engine-own-PID native socket violation -> OFF-NATIVE-015 + (iv) audit.sqlite + last_egress_block.json
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
            srv.bind(("127.0.0.1", 0))
            srv.listen(1)
            trap_port = srv.getsockname()[1]
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as cli:
                cli.connect(("127.0.0.1", trap_port))
                own_hit = scan_pid_tree_once(
                    root_pid=os.getpid(),
                    allowlisted_ports=set(),
                    audit_db_path=audit_db,
                    last_block_path=block_json,
                    rule_id="OFF-NATIVE-015",
                    target_pid=os.getpid(),
                )

        # (iii) Descendant child-PID TCP & UDP violation -> OFF-CHILD-011 + kill
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as tcp_srv:
            tcp_srv.bind(("127.0.0.1", 0))
            tcp_srv.listen(1)
            tcp_port = tcp_srv.getsockname()[1]
            child_code = (
                "import socket, time; "
                f"s1 = socket.socket(socket.AF_INET, socket.SOCK_STREAM); s1.connect(('127.0.0.1', {tcp_port})); "
                "s2 = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s2.connect(('127.0.0.1', 59999)); "
                "time.sleep(10)"
            )
            proc = subprocess.Popen([sys.executable, "-c", child_code])
            try:
                child_hit = wait_for_violation_and_kill(
                    root_pid=os.getpid(),
                    target_child_pid=proc.pid,
                    allowlisted_ports=set(),
                    audit_db_path=audit_db,
                    last_block_path=block_json,
                    timeout_s=5.0,
                )
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)

        with closing(sqlite3.connect(audit_db)) as conn:
            audit_rows = conn.execute("SELECT COUNT(*) FROM audit_events WHERE event_type='egress_blocked'").fetchone()[0]
        last_block_exists = block_json.is_file()

        # (v) Fail-closed watchdog check (invalid PID)
        fail_closed_ok = False
        try:
            _collect_tree_pids(-999999)
        except WatchdogFailureError:
            fail_closed_ok = True

    all_pass = (
        python_guard_blocked
        and own_hit is not None
        and child_hit.get("killed") is True
        and audit_rows >= 2
        and last_block_exists
        and fail_closed_ok
    )
    report = {
        "proof": "zero_egress_guard",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "evidence_scope": "bounded_detect_and_kill",
        "residual_risk": "<250 ms native short-burst residual risk retained (user-mode psutil polling)",
        "poll_interval_ms": 50,
        "checks": {
            "python_socket_guard": python_guard_blocked,
            "engine_own_pid_off_native_015": own_hit is not None,
            "child_pid_tcp_udp_off_child_011": child_hit.get("killed") is True,
            "synchronous_halt_log_off_halt_017": audit_rows >= 2 and last_block_exists,
            "fail_closed_watchdog_abort": fail_closed_ok,
        },
        "status": "PASS" if all_pass else "FAIL",
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if not all_pass:
        raise RuntimeError(f"Guard proof failed: {report}")
    return report


def run_offline_soak_mode(
    duration_min: float,
    out_path: Path,
    log_file: Path | None = None,
    merge_into: Path | None = None,
) -> dict[str, Any]:
    """Run Sub-proof 7a: observe staged Python engine + descendant llama-server for duration_min minutes."""
    staging_root = Path("autorag_staging").resolve()
    llama_exe = staging_root / "llama_cpp" / "llama-server.exe"
    gguf_path = staging_root / "models" / "qwen2.5-0.5b-instruct-q4_k_m.gguf"

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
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
        "127.0.0.1",
        "--port",
        str(port),
        "--no-webui",
        "--no-agent",
        "--cors-origins",
        "localhost",
        "--no-cors-credentials",
        "--model",
        str(gguf_path),
        "--ctx-size",
        "512",
        "--threads",
        "2",
    ]
    proc = subprocess.Popen(
        cmd,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    poll_interval_ms = 200
    polls = 0
    non_allowlisted: list[dict[str, Any]] = []
    started = time.perf_counter()
    duration_s = max(1.0, duration_min * 60.0)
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

    try:
        engine_proc = psutil.Process(os.getpid())
        _emit_progress(f"SOAK_START engine_pid={engine_proc.pid} child_pid={proc.pid} duration_min={duration_min}")
        while (time.perf_counter() - started) < duration_s:
            if proc.poll() is not None:
                raise RuntimeError(f"llama-server exited unexpectedly during soak: {proc.returncode}")
            procs = [engine_proc] + engine_proc.children(recursive=True)
            for p in procs:
                try:
                    conns = p.net_connections(kind="inet")
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
                for c in conns:
                    if c.laddr and c.laddr.ip not in ("127.0.0.1", "::1"):
                        non_allowlisted.append({"pid": p.pid, "laddr": str(c.laddr), "raddr": str(c.raddr)})
                    if c.raddr and c.raddr.ip not in ("127.0.0.1", "::1"):
                        non_allowlisted.append({"pid": p.pid, "laddr": str(c.laddr), "raddr": str(c.raddr)})
            polls += 1
            elapsed = time.perf_counter() - started
            if elapsed >= next_log_s:
                _emit_progress(
                    f"SOAK_PROGRESS elapsed_s={elapsed:.1f}/{duration_s:.1f} "
                    f"polls={polls} pids={len(procs)} non_allowlisted={len(non_allowlisted)}"
                )
                next_log_s = elapsed + 60.0
            time.sleep(poll_interval_ms / 1000.0)
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)

    elapsed_s = round(time.perf_counter() - started, 2)
    report = {
        "proof": "offline_soak",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "engine_pid": os.getpid(),
        "child_pid": proc.pid,
        "duration_min_requested": duration_min,
        "elapsed_sec": elapsed_s,
        "poll_interval_ms": poll_interval_ms,
        "total_polls": polls,
        "non_allowlisted_sockets": len(non_allowlisted),
        "violations": non_allowlisted[:10],
        "evidence_scope": "bounded_detect_and_kill",
        "residual_risk": "<250 ms native short-burst residual risk retained",
        "status": "PASS" if len(non_allowlisted) == 0 else "FAIL",
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if merge_into is not None:
        merge_into.parent.mkdir(parents=True, exist_ok=True)
        if merge_into.is_file():
            existing = json.loads(merge_into.read_text(encoding="utf-8"))
        else:
            existing = {}
        existing["offline_soak"] = report
        merge_into.write_text(json.dumps(existing, indent=2) + "\n", encoding="utf-8")
    _emit_progress(f"SOAK_DONE status={report['status']} elapsed_s={elapsed_s} polls={polls} non_allowlisted={len(non_allowlisted)}")
    if non_allowlisted:
        raise RuntimeError(f"Non-allowlisted sockets observed during soak: {non_allowlisted[:5]}")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="WO-G0 Step 7: Bounded egress detection proof.")
    parser.add_argument("--mode", required=True, choices=("guard", "offline_soak"))
    parser.add_argument("--duration-min", type=float, default=30.0)
    parser.add_argument("--log-file", type=Path, default=None)
    parser.add_argument("--also-merge-into", type=Path, default=None)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    if args.mode == "guard":
        res = run_guard_mode(args.out)
    else:
        res = run_offline_soak_mode(
            args.duration_min,
            args.out,
            log_file=args.log_file,
            merge_into=args.also_merge_into,
        )
    print(json.dumps(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
