"""WO-G6-DOCS S-B1 Step 0 part (f): self-contained probe script run inside AppContainer."""

from __future__ import annotations

_PROBE_SOURCE = r'''
import ctypes
import json
import os
import socket
import sqlite3
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path


def _is_appcontainer():
    advapi32 = ctypes.windll.advapi32
    kernel32 = ctypes.windll.kernel32
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)
    ]
    advapi32.GetTokenInformation.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    token = wintypes.HANDLE()
    TOKEN_QUERY = 0x0008
    TokenIsAppContainer = 29
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)):
        return -1
    try:
        val = wintypes.DWORD(0)
        ret_len = wintypes.DWORD(0)
        ok = advapi32.GetTokenInformation(
            token, TokenIsAppContainer, ctypes.byref(val), ctypes.sizeof(val), ctypes.byref(ret_len)
        )
        return int(val.value) if ok else -1
    finally:
        kernel32.CloseHandle(token)


def _try(fn):
    try:
        return {"ok": True, "detail": fn()}
    except Exception as exc:
        return {"ok": False, "type": type(exc).__name__, "error": str(exc)}


def _tcp_connect(family, host, port, timeout_sec):
    s = socket.socket(family, socket.SOCK_STREAM)
    s.settimeout(timeout_sec)
    try:
        s.connect((host, port))
        return "connected"
    finally:
        s.close()


def main():
    cfg = json.loads(sys.stdin.readline())
    timeout_sec = float(cfg["timeout_sec"])
    port = int(cfg["tcp_port"])
    log_path = Path(cfg["work_dir"]) / "probe_trace.log"

    def _trace(name, fn):
        res = _try(fn)
        try:
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(f"{name}: {res}\n")
        except Exception:
            pass
        return res

    res = {
        "is_appcontainer": _is_appcontainer(),
        "tcp_testnet": _trace("tcp_testnet", lambda: _tcp_connect(socket.AF_INET, cfg["tcp_testnet"], port, timeout_sec)),
        "tcp_lan_unused": _trace("tcp_lan_unused", lambda: _tcp_connect(socket.AF_INET, cfg["tcp_lan_unused"], port, timeout_sec)),
        "tcp_ipv4_lo": _trace("tcp_ipv4_lo", lambda: _tcp_connect(socket.AF_INET, cfg.get("tcp_ipv4_lo", "127.0.0.1"), int(cfg.get("tcp_ipv4_lo_port", port)), timeout_sec)),
        "tcp_ipv6_lo": _trace("tcp_ipv6_lo", lambda: _tcp_connect(socket.AF_INET6, cfg["tcp_ipv6_lo"], int(cfg.get("tcp_ipv6_lo_port", port)), timeout_sec)),
        "lo_name_lookup": _trace("lo_name_lookup", lambda: str(socket.getaddrinfo(cfg.get("lo_dns_host", "localhost"), 80))),
        "dns_lookup": _trace("dns_lookup", lambda: str(socket.getaddrinfo(cfg["dns_host"], 80))),
        "read_vault": _trace("read_vault", lambda: len(Path(cfg["vault_file"]).read_bytes())),
        "read_db_raw": _trace("read_db_raw", lambda: len(Path(cfg["db_file"]).read_bytes())),
        "read_db_sql": _trace("read_db_sql", lambda: sqlite3.connect(cfg["db_file"]).execute("SELECT x FROM t").fetchall()),
        "list_backup": _trace("list_backup", lambda: os.listdir(cfg["backup_dir"])),
        "read_backup_file": _trace("read_backup_file", lambda: len(Path(cfg["backup_file"]).read_bytes())),
        "write_own_work": _trace("write_own_work", lambda: Path(cfg["work_dir"], "ok.txt").write_text("ok", encoding="utf-8")),
        "write_outside": _trace("write_outside", lambda: Path(cfg["outside_write"]).write_text("nope", encoding="utf-8")),
        "write_model": _trace("write_model", lambda: Path(cfg["model_write"]).write_text("nope", encoding="utf-8")),
        "spawn_child": _trace(
            "spawn_child",
            lambda: subprocess.run([cfg["python_exe"], "-B", "-c", "pass"], capture_output=True, timeout=5).returncode,
        ),
    }
    sys.stdout.write(json.dumps(res) + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    main()
'''


def build_probe_script_source() -> str:
    """Return the standalone probe script source to run inside the AppContainer."""
    return _PROBE_SOURCE.lstrip()


__all__ = ["build_probe_script_source"]
