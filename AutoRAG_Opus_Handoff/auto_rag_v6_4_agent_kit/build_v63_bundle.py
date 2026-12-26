"""Build a separate v6.3 kit ZIP and verify it from a clean temporary extraction."""
from __future__ import annotations
raise SystemExit("Historical v6.3 builder disabled in v6.4; use build_v64_bundle.py.")

import hashlib
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
INNER = HERE / "CX_Knowledge_Assistant_Build_Kit"
OUT = HERE.parent / "AutoRAG_v6.3_Opus_Kit.zip"
V62_ORIGINAL = HERE.parent / "AutoRAG_v6.2_Team_Kit.zip"
V62_COPY = HERE / "provenance" / "AutoRAG_v6.2_Team_Kit.zip"
EXPECTED_V62 = "c9a2ae5e82cc8fbbf4438fba14e5465e44129e754070f35885be57e7a9d80c86"
EXPECTED_V61 = "15026abf1792bee7efca88fbe0676c37dd349cac2c0370ba23d892db0751744b"
PREFIX = "auto_rag_v6_3_readiness_kit/"
EXCLUDED = {".git", "__pycache__", ".pytest_cache"}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def safe_extract(archive: zipfile.ZipFile, destination: Path) -> None:
    root = destination.resolve()
    names = set()
    for info in archive.infolist():
        name = info.filename
        rel = PurePosixPath(name)
        if name in names:
            raise ValueError(f"duplicate archive member: {name}")
        names.add(name)
        if rel.is_absolute() or ".." in rel.parts or "\\" in name:
            raise ValueError(f"unsafe archive member: {name}")
        target = (destination / Path(*rel.parts)).resolve()
        if root not in target.parents and target != root:
            raise ValueError(f"archive path escapes destination: {name}")
        if info.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, target.open("wb") as output:
                shutil.copyfileobj(source, output)


def write_manifest() -> int:
    rows = []
    for path in sorted(HERE.rglob("*"), key=lambda item: str(item.relative_to(HERE)).casefold()):
        rel = path.relative_to(HERE)
        if not path.is_file() or path.name == "MANIFEST.sha256":
            continue
        if path.suffix == ".pyc" or any(part in EXCLUDED for part in rel.parts):
            continue
        rows.append(f"{sha256(path)}  {rel.as_posix()}")
    (HERE / "MANIFEST.sha256").write_text("\n".join(rows) + "\n", encoding="utf-8")
    return len(rows)


def run(command: list[str], cwd: Path) -> None:
    print("RUN", " ".join(command), flush=True)
    subprocess.run(command, cwd=cwd, check=True)


def main() -> int:
    if not INNER.is_dir():
        raise FileNotFoundError(INNER)
    if sha256(V62_ORIGINAL) != EXPECTED_V62 or sha256(V62_COPY) != EXPECTED_V62:
        raise ValueError("v6.2 original/provenance hash mismatch")
    with zipfile.ZipFile(V62_COPY) as archive:
        v62_members = archive.namelist()
        if len(v62_members) != len(set(v62_members)) or any(".." in PurePosixPath(name).parts for name in v62_members):
            raise ValueError("v6.2 provenance archive has duplicate or unsafe paths")
        v62_members_count = len(v62_members)
        v61 = HERE / "provenance" / "AutoRAG_v6.1_Core_Kit.zip"
        if not v61.is_file() or sha256(v61) != EXPECTED_V61:
            raise ValueError("embedded v6.1 baseline hash mismatch")
    manifest_entries = write_manifest()
    files = []
    for path in HERE.rglob("*"):
        rel = path.relative_to(HERE)
        # Ship the manifest as a verification index; it intentionally omits its own hash.
        if path.is_file() and path.suffix != ".pyc" and not any(part in EXCLUDED for part in rel.parts):
            files.append((path, rel))
    with tempfile.TemporaryDirectory(prefix="autorag_v63_release_") as temporary:
        temp_root = Path(temporary)
        with zipfile.ZipFile(OUT, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=7) as archive:
            for path, rel in sorted(files, key=lambda pair: str(pair[1]).casefold()):
                archive.write(path, PREFIX + rel.as_posix())
        with zipfile.ZipFile(OUT) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)):
                raise ValueError("duplicate v6.3 archive paths")
            if any(name.startswith("/") or ".." in PurePosixPath(name).parts for name in names):
                raise ValueError("unsafe v6.3 archive paths")
            safe_extract(archive, temp_root / "clean")
        clean_outer = temp_root / "clean" / PREFIX.rstrip("/")
        clean_inner = clean_outer / "CX_Knowledge_Assistant_Build_Kit"
        if sha256(clean_outer / "provenance" / "AutoRAG_v6.2_Team_Kit.zip") != EXPECTED_V62:
            raise ValueError("clean-extract v6.2 provenance mismatch")
        if sha256(clean_outer / "provenance" / "AutoRAG_v6.1_Core_Kit.zip") != EXPECTED_V61:
            raise ValueError("clean-extract v6.1 provenance mismatch")
        run([sys.executable, "tools/check_v62_kit.py"], clean_inner)
        run([sys.executable, "-m", "unittest", "tests.test_review_record", "tests.test_v63_readiness", "-v"], clean_inner)
        run([sys.executable, "tools/check_review_record.py", "--preflight", "examples/preflight-record-example.json"], clean_inner)
        run([sys.executable, "tools/check_review_record.py", "--handoff", "examples/handoff-record-example.json"], clean_inner)
        run([sys.executable, "tools/check_review_record.py", "examples/review-record-example.json"], clean_inner)
        run([sys.executable, "tools/check_v63_readiness.py"], clean_inner)
        run([sys.executable, "poc/v6_validation/check_bundle_integrity.py"], clean_inner)
        run([sys.executable, "poc/v6_validation/validate_fixtures.py"], clean_inner)
        run([sys.executable, "tests/test_upstream_regressions.py"], clean_inner)
        run([sys.executable, "poc/v6_1_core_validation/run_core_harness.py"], clean_inner)
        print(f"ARCHIVE_OK path={OUT} members={len(names)} embedded_v62_members={v62_members_count} manifest_entries={manifest_entries} sha256={sha256(OUT)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
