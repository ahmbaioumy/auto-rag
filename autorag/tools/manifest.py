"""Trust-anchored offline manifest & licence allow-list verifier (WO-G0 Step 4)."""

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
    "MPL-2.0",
    "Unlicense",
    "Zlib",
})

REJECTED_MARKERS = ("GPL", "AGPL", "CC-BY-SA", "NON-COMMERCIAL", "NONCOMMERCIAL", "ENTERPRISE", "SOURCE-AVAILABLE")


class ManifestVerificationError(RuntimeError):
    """Raised when trust-anchor, SHA-256, or licence verification fails."""


def sha256_file(path: Path) -> str:
    """Compute uppercase SHA-256 hex digest of a file."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def validate_licence(asset_id: str, licence: str | None, *, kind: str = "code") -> None:
    """Validate code or weight licence against PM Ruling #7 allow-list."""
    if not licence:
        if kind == "weight":
            return
        raise ManifestVerificationError(f"Missing {kind} licence for asset '{asset_id}'")

    norm = licence.strip()
    upper = norm.upper()

    # Check LGPL-2.1 exception: ONLY unmodified dynamically replaceable pymssql (D22)
    if norm == "LGPL-2.1":
        if asset_id.lower().startswith("pymssql"):
            return
        raise ManifestVerificationError(
            f"LGPL-2.1 is only permitted for pymssql (D22), rejected for '{asset_id}'"
        )

    for bad in REJECTED_MARKERS:
        if bad in upper:
            raise ManifestVerificationError(
                f"Rejected {kind} licence '{norm}' for '{asset_id}' (matches disallowed '{bad}')"
            )

    # Support compound permissive expressions like "MIT OR Apache-2.0" or "PSF-2.0 / MPL-2.0"
    parts = [p.strip() for p in norm.replace(" OR ", "/").replace(" AND ", "/").replace(",", "/").split("/") if p.strip()]
    if all(p in PERMISSIVE_LICENCES for p in parts):
        return

    raise ManifestVerificationError(
        f"Unlisted {kind} licence '{norm}' for '{asset_id}' (not in PM Ruling #7 allow-list)"
    )


def verify_manifest(
    manifest_path: Path,
    anchor_path: Path,
    staging_root: Path,
) -> dict[str, Any]:
    """Verify external trust anchor, asset SHA-256s, sizes, and licences."""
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

    verified = 0
    for asset in assets:
        asset_id = str(asset["asset_id"])
        rel_path = Path(asset["local_path"])
        target = (staging_root / rel_path).resolve()
        if not target.is_file():
            raise ManifestVerificationError(f"OFF-CHK-006 / MSG-OFF-02: Missing staged asset {target}")

        validate_licence(asset_id, asset.get("code_licence"), kind="code")
        if asset.get("weight_licence") is not None:
            validate_licence(asset_id, asset.get("weight_licence"), kind="weight")

        actual_size = target.stat().st_size
        expected_size = int(asset["size_bytes"])
        if actual_size != expected_size:
            raise ManifestVerificationError(
                f"OFF-CHK-006 / MSG-OFF-02: Size mismatch for {asset_id}: {actual_size} != {expected_size}"
            )

        actual_sha = sha256_file(target)
        expected_sha = str(asset["sha256"]).strip().upper()
        if actual_sha != expected_sha:
            raise ManifestVerificationError(
                f"OFF-CHK-006 / MSG-OFF-02: SHA-256 mismatch for {asset_id}: {actual_sha} != {expected_sha}"
            )
        verified += 1

    return {
        "status": "PASS",
        "manifest_sha256": actual_manifest_hash,
        "verified_assets": verified,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify trust-anchored offline manifest.")
    parser.add_argument("--verify", required=True, type=Path, help="Path to offline_manifest.json")
    parser.add_argument("--anchor", required=True, type=Path, help="Path to manifest_anchor.sha256")
    parser.add_argument("--root", required=True, type=Path, help="Path to staging root")
    args = parser.parse_args(argv)
    try:
        res = verify_manifest(args.verify, args.anchor, args.root)
        print(json.dumps(res))
        return 0
    except ManifestVerificationError as exc:
        print(f"MANIFEST_VERIFY_FAILED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
