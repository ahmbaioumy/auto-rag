"""Config loader for WO-G0 proof scripts (OWN-10: zero hardcoded operational values)."""

from __future__ import annotations

import contextlib
import functools
import hashlib
import io
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "g0_proofs.yaml"


# One entry per file: (sha256 of its bytes,) and what was built from exactly those bytes. No time stamp, size or age.
_CACHE: dict[Path, tuple[tuple[str], Any]] = {}  # flattened proof / engine settings
_YAML_CACHE: dict[Path, tuple[tuple[str], Any]] = {}  # plain YAML documents
_LOCK = threading.Lock()


_READING = threading.local()  # `seen`: what this thread has read during the running `one_reading`


@contextlib.contextmanager
def one_reading():
    """For one long calculation over one state of the settings and texts (a model build): each file is read once inside it,
    not at every one of the tens of thousands of lookups. Also used as a decorator. A change is seen by the next reading."""
    outer = getattr(_READING, "seen", None)
    _READING.seen = {} if outer is None else outer
    try:
        yield
    finally:
        _READING.seen = outer


def _parsed_once(cache: dict[Path, tuple[tuple[str], Any]], path: Path, build: Callable[[str], Any]) -> Any:
    """Read the file every time; run `build` on its text only when the bytes differ from the last time. A failed build stores
    nothing. The result is the stored object itself: read it, never change it, hand out `own_copy` of it."""
    seen = getattr(_READING, "seen", None)
    if seen is not None and (id(cache), path) in seen:
        return seen[id(cache), path]
    with path.open("rb") as handle:  # opened here, so a failing read of a store file (`Path.read_bytes`) cannot reach the texts
        data = handle.read()
    stamp = (hashlib.sha256(data).hexdigest(),)
    with _LOCK:
        cached = cache.get(path)
        if cached is None or cached[0] != stamp:
            text = io.TextIOWrapper(io.BytesIO(data), encoding="utf-8").read()  # decoded exactly as `Path.read_text` does
            cached = cache[path] = (stamp, build(text))
    if seen is not None:
        seen[id(cache), path] = cached[1]
    return cached[1]


@functools.lru_cache(maxsize=64)
def _resolved_absolute(path: Path) -> Path:
    return path.resolve()


def _resolved(path: Path) -> Path:
    """`resolve` asks the file system every time; an absolute path of a settings file is asked once."""
    return _resolved_absolute(path) if path.is_absolute() else path.resolve()


def own_copy(value: Any) -> Any:
    """A caller's own copy of parsed YAML (every container new; scalars are immutable). Much cheaper than `copy.deepcopy`."""
    if isinstance(value, dict):
        return {key: own_copy(item) for key, item in value.items()}
    if isinstance(value, list):
        return [own_copy(item) for item in value]
    if isinstance(value, set):
        return set(value)
    return value


def shared_yaml(path: Path) -> Any:
    """The parsed document of the file as it is now. Stored object: read only."""
    return _parsed_once(_YAML_CACHE, _resolved(path), yaml.safe_load)


def shared_proof_config(config_path: Path | None = None) -> dict[str, dict[str, Any]]:
    """`load_proof_config` without the copy. Stored object: read only."""
    path = _resolved(config_path if config_path is not None else DEFAULT_CONFIG_PATH)
    return _parsed_once(_CACHE, path, lambda text: _parse(text, path))


def load_proof_config(config_path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Load g0_proofs.yaml and flatten each section's {key: {default, description}} into {key: value}."""
    return own_copy(shared_proof_config(config_path))


def _parse(text: str, path: Path) -> dict[str, dict[str, Any]]:
    raw = yaml.safe_load(text)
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
