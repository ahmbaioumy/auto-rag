"""Read-only standard-user dev PC inventory script (WO-G0 Step 2)."""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_PF_AVX2_INSTRUCTIONS_AVAILABLE = 40


class _MemoryStatusEx(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_uint32),
        ("dwMemoryLoad", ctypes.c_uint32),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


def _is_admin_windows() -> bool:
    """Return True if running with elevated admin token (read-only check)."""
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _get_ram_total_gb() -> float:
    """Return total physical RAM in GiB using read-only GlobalMemoryStatusEx."""
    if os.name != "nt":
        return 0.0
    stat = _MemoryStatusEx()
    stat.dwLength = ctypes.sizeof(_MemoryStatusEx)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
        return round(stat.ullTotalPhys / (1024**3), 2)
    return 0.0


def _is_avx2_supported() -> bool:
    """Return True if Windows reports AVX2 instruction support."""
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.kernel32.IsProcessorFeaturePresent(_PF_AVX2_INSTRUCTIONS_AVAILABLE))
    except Exception:
        return False


def collect_inventory(target_path: Path | None = None) -> dict[str, Any]:
    """Collect read-only standard-user hardware and OS inventory for dev PC."""
    disk_root = target_path if target_path is not None else Path.cwd()
    disk = shutil.disk_usage(disk_root)
    return {
        "os_version": platform.platform(),
        "is_admin": _is_admin_windows(),
        "python_version": platform.python_version(),
        "ram_total_gb": _get_ram_total_gb(),
        "cpu_cores": os.cpu_count() or 0,
        "disk_free_gb": round(disk.free / (1024**3), 2),
        "avx2_supported": _is_avx2_supported(),
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "host_scope": "dev_pc_only",
    }


def run_and_write(out_path: Path) -> Path:
    """Collect inventory and write JSON report to out_path."""
    data = collect_inventory()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return out_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only dev PC inventory (WO-G0 Step 2).")
    parser.add_argument(
        "--out",
        required=True,
        type=Path,
        help="Output JSON path (e.g. PROJECT_HQ/WORK_ORDERS/g0_evidence/pc_inventory.json)",
    )
    args = parser.parse_args(argv)
    written = run_and_write(args.out)
    print(f"Wrote dev PC inventory to {written}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
