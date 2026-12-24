"""WO-G6-DOCS S-B1 Step 0 part (d): measure INSTALLED bytes on disk by component.

Measures actual installed bytes (not ZIP bytes) for:
- Each installed package in the isolated venv site-packages (via .dist-info/RECORD)
- Model files (resolved to real file sizes on disk)
- Notices/licence files
Reports the total against the provisional 350 MB ceiling without trimming.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
from pathlib import Path
from typing import Any, Sequence

_BYTES_PER_MB = 1_000_000
_BYTES_PER_MIB = 1_048_576
_DEFAULT_PROVISIONAL_CEILING_MB = 350


def _file_size(path: Path) -> int:
    try:
        return int(path.stat().st_size)
    except OSError:
        return 0


def _measure_packages(site_packages: Path) -> tuple[dict[str, dict[str, Any]], int]:
    packages: dict[str, dict[str, Any]] = {}
    if not site_packages.is_dir():
        return packages, 0

    seen_files: set[Path] = set()
    total = 0
    for dist_info in sorted(site_packages.glob("*.dist-info")):
        name = dist_info.name.removesuffix(".dist-info").split("-", 1)[0]
        record_path = dist_info / "RECORD"
        pkg_bytes = 0
        file_count = 0
        if record_path.is_file():
            with record_path.open("r", encoding="utf-8", errors="replace", newline="") as handle:
                reader = csv.reader(handle)
                for row in reader:
                    if not row or not row[0]:
                        continue
                    rel = row[0]
                    if rel.endswith("RECORD"):
                        continue
                    target = (site_packages / rel).resolve()
                    if target.is_file() and target not in seen_files:
                        seen_files.add(target)
                        pkg_bytes += _file_size(target)
                        file_count += 1
        # Include RECORD itself if not already counted.
        if record_path.is_file():
            rec_res = record_path.resolve()
            if rec_res not in seen_files:
                seen_files.add(rec_res)
                pkg_bytes += _file_size(rec_res)
                file_count += 1
        packages[name] = {
            "dist_info": dist_info.name,
            "installed_bytes": pkg_bytes,
            "installed_mb": round(pkg_bytes / _BYTES_PER_MB, 3),
            "installed_mib": round(pkg_bytes / _BYTES_PER_MIB, 3),
            "file_count": file_count,
        }
        total += pkg_bytes

    return packages, total


def _measure_dir_files(root: Path) -> tuple[dict[str, int], int]:
    files: dict[str, int] = {}
    if not root.is_dir():
        return files, 0
    total = 0
    for path in sorted(p for p in root.rglob("*") if p.is_file() or p.is_symlink()):
        real = path.resolve()
        size = _file_size(real)
        rel = str(path.relative_to(root)).replace("\\", "/")
        files[rel] = size
        total += size
    return files, total


def _measure_notices(paths: Sequence[Path]) -> tuple[dict[str, int], int]:
    files: dict[str, int] = {}
    total = 0
    for item in paths:
        if item.is_file():
            sz = _file_size(item)
            files[str(item).replace("\\", "/")] = sz
            total += sz
        elif item.is_dir():
            for child in sorted(p for p in item.rglob("*") if p.is_file()):
                sz = _file_size(child)
                files[str(child).replace("\\", "/")] = sz
                total += sz
    return files, total


def measure_installed_size(
    *,
    site_packages: Path,
    model_dir: Path,
    notices_paths: Sequence[Path],
    provisional_ceiling_bytes: int,
) -> dict[str, Any]:
    """Measure installed disk bytes by component and compare to provisional ceiling."""
    packages, pkg_total = _measure_packages(site_packages)
    model_files, model_total = _measure_dir_files(model_dir)
    notice_files, notice_total = _measure_notices(notices_paths)

    grand_total = pkg_total + model_total + notice_total
    exceeds = grand_total > provisional_ceiling_bytes
    overrun = max(0, grand_total - provisional_ceiling_bytes)

    return {
        "measurement_type": "installed_bytes_on_disk",
        "site_packages": str(site_packages),
        "model_dir": str(model_dir),
        "packages": packages,
        "packages_total_bytes": pkg_total,
        "packages_total_mb": round(pkg_total / _BYTES_PER_MB, 3),
        "packages_total_mib": round(pkg_total / _BYTES_PER_MIB, 3),
        "model_files": model_files,
        "model_files_total_bytes": model_total,
        "model_files_total_mb": round(model_total / _BYTES_PER_MB, 3),
        "model_files_total_mib": round(model_total / _BYTES_PER_MIB, 3),
        "notices_files": notice_files,
        "notices_total_bytes": notice_total,
        "notices_total_mb": round(notice_total / _BYTES_PER_MB, 3),
        "notices_total_mib": round(notice_total / _BYTES_PER_MIB, 3),
        "grand_total_bytes": grand_total,
        "grand_total_mb": round(grand_total / _BYTES_PER_MB, 3),
        "grand_total_mib": round(grand_total / _BYTES_PER_MIB, 3),
        "provisional_ceiling_bytes": provisional_ceiling_bytes,
        "provisional_ceiling_mb": round(provisional_ceiling_bytes / _BYTES_PER_MB, 3),
        "provisional_ceiling_mib": round(provisional_ceiling_bytes / _BYTES_PER_MIB, 3),
        "exceeds_provisional_ceiling": exceeds,
        "overrun_bytes": overrun,
        "overrun_mb": round(overrun / _BYTES_PER_MB, 3),
        "overrun_mib": round(overrun / _BYTES_PER_MIB, 3),
        "note": "Provisional ceiling overrun is a top-PM decision; nothing was trimmed or hidden.",
    }


def _default_model_snapshot() -> Path:
    cache = Path(
        os.path.expandvars(
            r"%LOCALAPPDATA%\Temp\g6-measure\models_cache\models--Qdrant--paraphrase-multilingual-MiniLM-L12-v2-onnx-Q\snapshots"
        )
    )
    if cache.is_dir():
        snaps = sorted(p for p in cache.iterdir() if p.is_dir())
        if snaps:
            return snaps[0]
    return cache


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure G6 installed bytes on disk by component.")
    parser.add_argument(
        "--site-packages",
        type=Path,
        default=Path(os.path.expandvars(r"%TEMP%\g6-step0-venv\Lib\site-packages")),
    )
    parser.add_argument("--model-dir", type=Path, default=_default_model_snapshot())
    parser.add_argument(
        "--notices",
        type=Path,
        action="append",
        default=[],
    )
    parser.add_argument(
        "--ceiling-bytes",
        type=int,
        default=_DEFAULT_PROVISIONAL_CEILING_MB * _BYTES_PER_MIB,
        help="Provisional ceiling in bytes (default: 350 MiB = 367,001,600 bytes).",
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)

    notices = list(args.notices)
    if not notices:
        repo_root = Path(__file__).resolve().parent.parent.parent
        for rel in (
            "PROJECT_HQ/WORK_ORDERS/G6-DEP-EVIDENCE/licence_table.md",
            "PROJECT_HQ/WORK_ORDERS/G6-DEP-EVIDENCE/vcpp_redist_source.md",
        ):
            p = repo_root / rel
            if p.is_file():
                notices.append(p)

    report = measure_installed_size(
        site_packages=args.site_packages,
        model_dir=args.model_dir,
        notices_paths=notices,
        provisional_ceiling_bytes=args.ceiling_bytes,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "packages_total_bytes": report["packages_total_bytes"],
        "model_files_total_bytes": report["model_files_total_bytes"],
        "notices_total_bytes": report["notices_total_bytes"],
        "grand_total_bytes": report["grand_total_bytes"],
        "grand_total_mb": report["grand_total_mb"],
        "grand_total_mib": report["grand_total_mib"],
        "provisional_ceiling_bytes": report["provisional_ceiling_bytes"],
        "exceeds_provisional_ceiling": report["exceeds_provisional_ceiling"],
        "overrun_bytes": report["overrun_bytes"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
