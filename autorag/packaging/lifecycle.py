"""UNTESTED temp-root backup/restore mechanics and non-destructive uninstall planning.

Protection callbacks are mandatory. This module provides no encryption or key service.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
from typing import Callable


def _safe_relative(value: str) -> Path:
    normalized = value.replace("\\", "/")
    parts = normalized.split("/")
    candidate = Path(*parts)
    if not normalized or candidate.is_absolute() or any(part in ("", ".", "..") for part in parts):
        raise ValueError(f"unsafe relative path: {value!r}")
    if len(normalized) > 1 and normalized[1] == ":":
        raise ValueError(f"unsafe relative path: {value!r}")
    return candidate


def _files(root: Path):
    for item in sorted(root.rglob("*")):
        if item.is_symlink():
            raise ValueError(f"symlinks are not supported: {item}")
        if item.is_file():
            yield item


def backup_tree(source_root: Path, backup_root: Path, *, protect: Callable[[bytes], bytes]) -> dict[str, str]:
    """Copy a tree into a caller-provided backup folder through a protection callback."""
    source = Path(source_root).resolve(strict=True)
    backup = Path(backup_root).resolve()
    if not source.is_dir() or source == backup or source in backup.parents or backup in source.parents:
        raise ValueError("source and backup must be separate directories")
    if backup.exists() and any(backup.iterdir()):
        raise ValueError("backup folder must be empty")
    backup.mkdir(parents=True, exist_ok=True)
    entries: dict[str, str] = {}
    for item in _files(source):
        relative = item.relative_to(source)
        name = relative.as_posix()
        payload = item.read_bytes()
        protected = protect(payload)
        if not isinstance(protected, bytes):
            raise TypeError("protection callback must return bytes")
        destination = backup / "files" / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(protected)
        entries[name] = hashlib.sha256(payload).hexdigest()
    (backup / "manifest.json").write_text(json.dumps(entries, sort_keys=True), encoding="utf-8")
    return dict(sorted(entries.items()))


def restore_tree(backup_root: Path, target_root: Path, *, unprotect: Callable[[bytes], bytes]) -> dict[str, str]:
    """Restore a protected backup into an empty caller-provided target directory."""
    backup = Path(backup_root).resolve(strict=True)
    target = Path(target_root).resolve()
    manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in manifest.items()):
        raise ValueError("invalid backup manifest")
    if target == backup or target in backup.parents or backup in target.parents:
        raise ValueError("backup and restore target must be separate directories")
    if target.exists() and any(target.iterdir()):
        raise ValueError("restore target must be empty")
    target.mkdir(parents=True, exist_ok=True)
    restored: dict[str, str] = {}
    for name, expected_hash in sorted(manifest.items()):
        relative = _safe_relative(name)
        if len(expected_hash) != 64 or any(char not in "0123456789abcdef" for char in expected_hash):
            raise ValueError(f"invalid digest for {name}")
        source = backup / "files" / relative
        if not source.is_file() or source.is_symlink():
            raise ValueError(f"missing or unsafe backup member: {name}")
        payload = unprotect(source.read_bytes())
        if not isinstance(payload, bytes):
            raise TypeError("unprotection callback must return bytes")
        digest = hashlib.sha256(payload).hexdigest()
        if digest != expected_hash:
            raise ValueError(f"backup member hash mismatch: {name}")
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(payload)
        restored[name] = digest
    actual_names = {item.relative_to(backup / "files").as_posix() for item in _files(backup / "files")} if (backup / "files").exists() else set()
    if actual_names != set(manifest):
        raise ValueError("backup files do not match manifest")
    return restored


def plan_uninstall(app_root: Path, *, owned_paths: tuple[str, ...], retain_data: bool) -> tuple[str, ...]:
    """List present, declared app-owned files to remove; never deletes anything."""
    root = Path(app_root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("app root must be a directory")
    planned: set[str] = set()
    for name in owned_paths:
        try:
            relative = _safe_relative(name)
        except ValueError:
            continue
        if retain_data and (relative.parts[0].casefold() in {"data", "appdata", "knowledge", "logs", "accounts"}):
            continue
        candidate = root / relative
        try:
            resolved = candidate.resolve(strict=True)
        except FileNotFoundError:
            continue
        if root not in resolved.parents or not resolved.is_file() or candidate.is_symlink():
            continue
        planned.add(relative.as_posix())
    return tuple(sorted(planned))
