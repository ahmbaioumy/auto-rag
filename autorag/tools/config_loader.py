"""Config loader for WO-G0 proof scripts (OWN-10: zero hardcoded operational values)."""

from __future__ import annotations

import copy
import hashlib
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "g0_proofs.yaml"


_CACHE: dict[Path, tuple[tuple[int, int, str], dict[str, dict[str, Any]]]] = {}


def load_proof_config(config_path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Load g0_proofs.yaml and flatten each section's {key: {default, description}} into {key: value}."""
    path = (config_path if config_path is not None else DEFAULT_CONFIG_PATH).resolve()
    info = path.stat()
    stamp = (info.st_mtime_ns, info.st_size, hashlib.sha256(path.read_bytes()).hexdigest())
    cached = _CACHE.get(path)
    if cached is not None and cached[0] == stamp:
        return copy.deepcopy(cached[1])
    resolved = _parse(path)
    _CACHE[path] = (stamp, resolved)
    return copy.deepcopy(resolved)


def _parse(path: Path) -> dict[str, dict[str, Any]]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Invalid proof config format in {path}")
    resolved: dict[str, dict[str, Any]] = {}
    for section, entries in raw.items():
        if not isinstance(entries, dict):
            continue
        resolved[section] = {}
        for k, meta in entries.items():
            if isinstance(meta, dict) and "default" in meta:
                resolved[section][k] = meta["default"]
            else:
                resolved[section][k] = meta
    return resolved
