"""UNTESTED deterministic file inventory and damage comparison."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path


@dataclass(frozen=True)
class InventoryResult:
    missing: tuple[str, ...]
    changed: tuple[str, ...]
    extra: tuple[str, ...]
    actual_sha256: dict[str, str]


def _relative_name(name: str) -> str:
    normalized = name.replace("\\", "/")
    path = Path(normalized)
    if not normalized or path.is_absolute() or any(part in ("", ".", "..") for part in normalized.split("/")):
        raise ValueError(f"unsafe inventory path: {name!r}")
    if len(normalized) >= 2 and normalized[1] == ":":
        raise ValueError(f"unsafe inventory path: {name!r}")
    return normalized


def inspect_inventory(root: Path, expected_sha256: dict[str, str]) -> InventoryResult:
    """Compare a caller-provided root with an independent path-to-hash allowlist."""
    base = Path(root).resolve(strict=True)
    if not base.is_dir():
        raise ValueError("inventory root must be a directory")

    expected: dict[str, str] = {}
    for name, digest in expected_sha256.items():
        rel = _relative_name(name)
        if rel in expected:
            raise ValueError(f"duplicate normalized inventory path: {rel}")
        if len(digest) != 64 or any(c not in "0123456789abcdefABCDEF" for c in digest):
            raise ValueError(f"invalid SHA-256 for {rel}")
        expected[rel] = digest.lower()

    actual: dict[str, str] = {}
    for item in base.rglob("*"):
        if item.is_symlink():
            raise ValueError(f"symlink is not allowed in inventory root: {item}")
        if item.is_file():
            rel = item.relative_to(base).as_posix()
            hasher = hashlib.sha256()
            with item.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    hasher.update(chunk)
            actual[rel] = hasher.hexdigest()

    expected_names, actual_names = set(expected), set(actual)
    missing = tuple(sorted(expected_names - actual_names))
    extra = tuple(sorted(actual_names - expected_names))
    changed = tuple(sorted(name for name in expected_names & actual_names if expected[name] != actual[name]))
    return InventoryResult(missing, changed, extra, dict(sorted(actual.items())))
