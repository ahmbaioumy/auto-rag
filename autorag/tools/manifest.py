"""Trust-anchored offline manifest, directory tree-hash & licence allow-list verifier (WO-G0)."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

PERMISSIVE_LICENCES = frozenset({
    "MIT",
    "Apache-2.0",
    "BSD-2-Clause",
    "BSD-3-Clause",
    "PSF-2.0",
    "MIT-0",
    "ISC",
    "Public Domain",
    "MIT-CMU",  # Pillow (needed by pdfplumber)
    "CNRI-Python",  # regex (needed by dateparser)
})

# Exact-match scoped exceptions (PM Ruling #7 + Fix Round 1 PM exception for certifi; zero startswith matching)
LGPL_2_1_EXACT_ASSETS = frozenset({"pymssql"})
MPL_2_ALLOWED_EXACT_ASSETS = frozenset({
    "python-build-standalone",
    "python-build-standalone-runtime-tree",
    "certifi",
})

REJECTED_MARKERS = (
    "GPL",
    "AGPL",
    "CC-BY-SA",
    "NON-COMMERCIAL",
    "NONCOMMERCIAL",
    "ENTERPRISE",
    "SOURCE-AVAILABLE",
)

TREE_IGNORE_DIRS = frozenset({"__pycache__"})
TREE_IGNORE_SUFFIXES = (".pyc", ".pyo")


class ManifestVerificationError(RuntimeError):
    """Raised when trust-anchor, SHA-256, tree-hash, DPAPI anchor, or licence verification fails."""


def sha256_file(path: Path) -> str:
    """Compute uppercase SHA-256 hex digest of a file."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def sha256_directory_tree(dir_path: Path) -> tuple[str, int, int]:
    """Compute deterministic uppercase SHA-256 tree hash, file count, and total bytes."""
    if not dir_path.is_dir():
        raise ManifestVerificationError(f"OFF-CHK-006 / MSG-OFF-02: Missing staged directory {dir_path}")
    h = hashlib.sha256()
    file_count = 0
    total_bytes = 0
    files: list[tuple[str, Path]] = []
    for p in dir_path.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(dir_path)
        if any(part in TREE_IGNORE_DIRS for part in rel.parts):
            continue
        if p.suffix.lower() in TREE_IGNORE_SUFFIXES:
            continue
        files.append((rel.as_posix(), p))
    files.sort(key=lambda item: item[0])
    for rel_posix, fpath in files:
        f_sha = sha256_file(fpath)
        f_size = fpath.stat().st_size
        h.update(f"{rel_posix}\t{f_size}\t{f_sha}\n".encode("utf-8"))
        file_count += 1
        total_bytes += f_size
    return h.hexdigest().upper(), file_count, total_bytes


def validate_licence(
    asset_id: str,
    licence: str | None,
    *,
    kind: str = "code",
    asset: dict[str, Any] | None = None,
) -> None:
    """Validate code or weight licence against PM Ruling #7 allow-list."""
    if not licence or not licence.strip():
        if kind == "weight":
            return
        raise ManifestVerificationError(f"Missing {kind} licence for asset '{asset_id}'")

    norm = licence.strip()
    upper = norm.upper()
    base_pkg = asset_id.split("==", 1)[0].strip().lower()

    # LGPL-2.1 exception: ONLY exact-match unmodified dynamically linked pymssql (D22)
    if norm == "LGPL-2.1":
        if base_pkg not in LGPL_2_1_EXACT_ASSETS:
            raise ManifestVerificationError(
                f"LGPL-2.1 is only permitted for exact packages {sorted(LGPL_2_1_EXACT_ASSETS)} (D22), rejected for '{asset_id}'"
            )
        if asset is None:
            raise ManifestVerificationError(
                f"LGPL-2.1 for '{asset_id}' requires asset metadata with strict booleans "
                "dynamically_replaceable=true, dynamic_link=true and unmodified=true"
            )
        repl = asset.get("dynamically_replaceable")
        if type(repl) is not bool or repl is not True:
            raise ManifestVerificationError(
                f"LGPL-2.1 for '{asset_id}' requires strict boolean dynamically_replaceable=true (got {repl!r})"
            )
        dyn = asset.get("dynamic_link")
        if type(dyn) is not bool or dyn is not True:
            raise ManifestVerificationError(
                f"LGPL-2.1 for '{asset_id}' requires strict boolean dynamic_link=true (got {dyn!r})"
            )
        unmod = asset.get("unmodified")
        if type(unmod) is not bool or unmod is not True:
            raise ManifestVerificationError(
                f"LGPL-2.1 for '{asset_id}' requires strict boolean unmodified=true (got {unmod!r})"
            )
        return

    for bad in REJECTED_MARKERS:
        if bad in upper:
            raise ManifestVerificationError(
                f"Rejected {kind} licence '{norm}' for '{asset_id}' (matches disallowed '{bad}')"
            )

    parts = [
        p.strip()
        for p in norm.replace(" OR ", "/").replace(" AND ", "/").replace(",", "/").split("/")
        if p.strip()
    ]
    if not parts:
        raise ManifestVerificationError(f"Empty/invalid {kind} licence '{norm}' for '{asset_id}'")

    for part in parts:
        if part in PERMISSIVE_LICENCES:
            continue
        if part == "MPL-2.0":
            if base_pkg in MPL_2_ALLOWED_EXACT_ASSETS:
                continue
            raise ManifestVerificationError(
                f"MPL-2.0 is scoped to exact assets {sorted(MPL_2_ALLOWED_EXACT_ASSETS)} only, rejected for '{asset_id}'"
            )
        raise ManifestVerificationError(
            f"Unlisted {kind} licence '{norm}' (token '{part}') for '{asset_id}' (not in PM Ruling #7 allow-list)"
        )


def verify_dpapi_weight_anchor(service: str, key: str, expected_sha256: str) -> bool:
    """Verify staged model SHA-256 against Windows Credential Manager (DPAPI) anchor."""
    try:
        import keyring
    except ImportError as exc:
        raise ManifestVerificationError(f"DPAPI anchor verification requires keyring: {exc}") from exc
    stored = keyring.get_password(service, key)
    if stored is None:
        raise ManifestVerificationError(
            f"OFF-TAMP-014: DPAPI keyring anchor missing for {service}/{key}"
        )
    if stored.strip().upper() != expected_sha256.strip().upper():
        raise ManifestVerificationError(
            f"OFF-TAMP-014: DPAPI keyring anchor mismatch for {service}/{key}"
        )
    return True


def verify_manifest(
    manifest_path: Path,
    anchor_path: Path,
    staging_root: Path,
    *,
    verify_dpapi: bool = False,
    categories: frozenset[str] | None = None,
) -> dict[str, Any]:
    """Verify external trust anchor, file/tree SHA-256s, sizes, licences, and optional DPAPI anchor."""
    if not manifest_path.is_file():
        raise ManifestVerificationError(f"Manifest not found: {manifest_path}")
    if not anchor_path.is_file():
        raise ManifestVerificationError(f"OFF-TAMP-014: Trust anchor not found: {anchor_path}")

    expected_anchor = anchor_path.read_text(encoding="utf-8").strip().upper()
    actual_manifest_hash = sha256_file(manifest_path)
    if actual_manifest_hash != expected_anchor:
        raise ManifestVerificationError(
            f"OFF-TAMP-014: Manifest hash {actual_manifest_hash} != trust anchor {expected_anchor}"
        )

    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    assets = data.get("assets", [])
    if not isinstance(assets, list) or not assets:
        raise ManifestVerificationError("Manifest contains no assets")

    if categories is not None:  # one runtime part only (the model server); the anchor above covers the whole list
        assets = [asset for asset in assets if str(asset.get("category")) in categories]
        if {str(asset.get("category")) for asset in assets} != set(categories):
            raise ManifestVerificationError("Manifest contains no assets")

    verified = 0
    dpapi_checked = 0
    for asset in assets:
        asset_id = str(asset["asset_id"])
        entry_type = str(asset.get("entry_type", "file"))
        rel_path = Path(asset["local_path"])
        target = (staging_root / rel_path).resolve()

        validate_licence(asset_id, asset.get("code_licence"), kind="code", asset=asset)
        if asset.get("weight_licence") is not None:
            validate_licence(asset_id, asset.get("weight_licence"), kind="weight", asset=asset)

        expected_sha = str(asset["sha256"]).strip().upper()

        if entry_type == "directory_tree":
            actual_sha, actual_files, actual_size = sha256_directory_tree(target)
            expected_files = int(asset.get("file_count", -1))
            if expected_files >= 0 and actual_files != expected_files:
                raise ManifestVerificationError(
                    f"OFF-CHK-006 / MSG-OFF-02: Tree file count mismatch for {asset_id}: {actual_files} != {expected_files}"
                )
            expected_size = int(asset["size_bytes"])
            if actual_size != expected_size:
                raise ManifestVerificationError(
                    f"OFF-CHK-006 / MSG-OFF-02: Tree size mismatch for {asset_id}: {actual_size} != {expected_size}"
                )
            if actual_sha != expected_sha:
                raise ManifestVerificationError(
                    f"OFF-CHK-006 / MSG-OFF-02: Tree SHA-256 mismatch for {asset_id}: {actual_sha} != {expected_sha}"
                )
        else:
            if not target.is_file():
                raise ManifestVerificationError(f"OFF-CHK-006 / MSG-OFF-02: Missing staged asset {target}")
            actual_size = target.stat().st_size
            expected_size = int(asset["size_bytes"])
            if actual_size != expected_size:
                raise ManifestVerificationError(
                    f"OFF-CHK-006 / MSG-OFF-02: Size mismatch for {asset_id}: {actual_size} != {expected_size}"
                )
            actual_sha = sha256_file(target)
            if actual_sha != expected_sha:
                raise ManifestVerificationError(
                    f"OFF-CHK-006 / MSG-OFF-02: SHA-256 mismatch for {asset_id}: {actual_sha} != {expected_sha}"
                )

        if verify_dpapi and asset.get("dpapi_keyring_service") and asset.get("dpapi_keyring_key"):
            verify_dpapi_weight_anchor(
                str(asset["dpapi_keyring_service"]),
                str(asset["dpapi_keyring_key"]),
                expected_sha,
            )
            dpapi_checked += 1

        verified += 1

    return {
        "status": "PASS",
        "manifest_sha256": actual_manifest_hash,
        "verified_assets": verified,
        "dpapi_anchors_verified": dpapi_checked,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify trust-anchored offline manifest.")
    parser.add_argument("--verify", required=True, type=Path, help="Path to offline_manifest.json")
    parser.add_argument("--anchor", required=True, type=Path, help="Path to manifest_anchor.sha256")
    parser.add_argument("--root", required=True, type=Path, help="Path to staging root")
    parser.add_argument("--verify-dpapi", action="store_true", help="Also verify DPAPI keyring anchors")
    args = parser.parse_args(argv)
    try:
        res = verify_manifest(args.verify, args.anchor, args.root, verify_dpapi=args.verify_dpapi)
        print(json.dumps(res))
        return 0
    except ManifestVerificationError as exc:
        print(f"MANIFEST_VERIFY_FAILED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
