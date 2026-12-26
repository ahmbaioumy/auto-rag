"""Historical v6.2 builder retained for provenance; disabled inside v6.3."""
from __future__ import annotations
raise SystemExit("Historical v6.2 builder disabled in v6.4; use build_v64_bundle.py.")
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
INNER = HERE / "CX_Knowledge_Assistant_Build_Kit"
OUT = HERE.parent / "AutoRAG_v6.2_Team_Kit.zip"
BASELINE = HERE / "provenance" / "AutoRAG_v6.1_Core_Kit.zip"
EXPECTED_BASELINE = "15026abf1792bee7efca88fbe0676c37dd349cac2c0370ba23d892db0751744b"
PREFIX = "auto_rag_v6_2_team_kit/"

def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""): h.update(block)
    return h.hexdigest()

def safe_extract(zf: zipfile.ZipFile, dest: Path) -> None:
    root = dest.resolve()
    for info in zf.infolist():
        rel = PurePosixPath(info.filename)
        if rel.is_absolute() or ".." in rel.parts or "\\" in info.filename:
            raise ValueError(f"unsafe archive member: {info.filename}")
        target = (dest / Path(*rel.parts)).resolve()
        if root not in target.parents and target != root: raise ValueError(f"archive path escapes: {info.filename}")
        if info.is_dir(): target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, target.open("wb") as dst: shutil.copyfileobj(src, dst)

def run(cmd: list[str], cwd: Path) -> None:
    print("RUN", " ".join(cmd))
    subprocess.run(cmd, cwd=cwd, check=True)

def write_manifest() -> None:
    rows = []
    for path in sorted(HERE.rglob("*"), key=lambda p: str(p.relative_to(HERE)).casefold()):
        if not path.is_file() or path.name == "MANIFEST.sha256": continue
        rel = path.relative_to(HERE)
        if any(p in {".git", "__pycache__", ".pytest_cache"} for p in rel.parts) or path.suffix == ".pyc": continue
        rows.append(f"{sha256(path)}  {rel.as_posix()}")
    (HERE / "MANIFEST.sha256").write_text("\n".join(rows) + "\n", encoding="utf-8")

def main() -> int:
    print("This historical builder is disabled in the v6.3 package to protect the original v6.2 ZIP.")
    print("Run build_v63_bundle.py from this package root.")
    return 2

    # The original v6.2 implementation remains below as source material only.
    if not INNER.is_dir(): raise FileNotFoundError(INNER)
    if sha256(BASELINE) != EXPECTED_BASELINE: raise ValueError("embedded v6.1 baseline ZIP hash mismatch")
    write_manifest()
    with tempfile.TemporaryDirectory(prefix="autorag_v62_clean_") as tmp:
        tmp_root = Path(tmp) / "payload"
        excluded = {".git", "__pycache__", ".pytest_cache"}
        files = []
        for path in HERE.rglob("*"):
            if not path.is_file(): continue
            rel = path.relative_to(HERE)
            if any(p in excluded for p in rel.parts) or path.suffix == ".pyc": continue
            files.append((path, rel))
        with zipfile.ZipFile(OUT, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=7) as zf:
            for path, rel in sorted(files, key=lambda pair: str(pair[1]).casefold()):
                zf.write(path, PREFIX + rel.as_posix())
        with zipfile.ZipFile(OUT) as zf:
            names = zf.namelist()
            if len(names) != len(set(names)): raise ValueError("duplicate archive paths")
            if any(n.startswith("/") or ".." in PurePosixPath(n).parts for n in names): raise ValueError("unsafe archive paths")
            safe_extract(zf, tmp_root)
        clean_outer = tmp_root / PREFIX.rstrip("/")
        clean_inner = clean_outer / "CX_Knowledge_Assistant_Build_Kit"
        if sha256(clean_outer / "provenance" / BASELINE.name) != EXPECTED_BASELINE: raise ValueError("clean-extract baseline hash mismatch")
        run([sys.executable, "tools/check_v62_kit.py"], clean_inner)
        run([sys.executable, "-m", "unittest", "tests.test_review_record", "-v"], clean_inner)
        run([sys.executable, "tools/check_review_record.py", "--preflight", "examples/preflight-record-example.json"], clean_inner)
        run([sys.executable, "tools/check_review_record.py", "examples/review-record-example.json"], clean_inner)
        run([sys.executable, "poc/v6_validation/check_bundle_integrity.py"], clean_inner)
        run([sys.executable, "poc/v6_validation/validate_fixtures.py"], clean_inner)
        run([sys.executable, "poc/v6_1_core_validation/run_core_harness.py"], clean_inner)
        print(f"ARCHIVE_OK path={OUT} members={len(names)} sha256={sha256(OUT)}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
