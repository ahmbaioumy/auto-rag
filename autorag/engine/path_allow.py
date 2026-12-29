"""WO-G6-DOCS S-B1 Step 0 part (a): shared path ALLOW validator (OWN-10, OD-06).

Replaces the block-list ``unsafe_path_pattern`` with one shared ALLOW validator:
1. Lexical rejection BEFORE any filesystem access (UNC unless allow_lan, URL,
   device/NT namespaces, mixed separators, drive-relative, ADS, NUL).
2. Resolution against the declared base; relative paths must remain inside base.
3. Metadata checks only: local fixed drive (unless allow_lan), no symlink,
   junction, or reparse point along existing path components.
"""

from __future__ import annotations

import ctypes
import os
import re
from pathlib import Path
from typing import Any

from autorag.tools.config_loader import load_proof_config

from autorag.engine.config import _G1_PATHS_CONFIG as _G1_CONFIG_PATH  # noqa: E402 - the one path of the engine settings file
_PATH_ALLOW_RULE_KEYS = (
    "drive_fixed_type",
    "reparse_point_attr",
    "url_scheme_pattern",
    "drive_abs_pattern",
    "drive_rel_pattern",
    "unc_prefix_pattern",
    "device_nt_pattern",
    "parent_path_part",
    "windows_drive_prefix_len",
    "forbidden_chars",
    "path_separator_fwd",
    "path_separator_back",
    "ads_separator",
    "reasons",
)
# Loaded once at module import so cold first-call lexical rejection performs ZERO filesystem access.
_STARTUP_RULES: dict[str, Any] = {
    k: load_proof_config(_G1_CONFIG_PATH)["path_allow"][k] for k in _PATH_ALLOW_RULE_KEYS
}


class PathRejectedError(ValueError):
    """Raised when a candidate path fails the shared ALLOW validator."""

    def __init__(self, raw_path: str, reason: str) -> None:
        super().__init__(f"{reason}:{raw_path}")
        self.raw_path = raw_path
        self.reason = reason


def _rules(svc: Any | None) -> dict[str, Any]:
    if svc is None:
        return _STARTUP_RULES
    cached = getattr(svc, "_path_allow_rules", None)
    if cached is not None:
        return cached
    return _STARTUP_RULES


def _cfg(svc: Any | None, key: str) -> Any:
    return _rules(svc)[key]


def _reason(svc: Any, code: str) -> str:
    return str(_cfg(svc, "reasons")[code])


def _get_drive_type(root: str, default_fixed: int = 0) -> int:
    """Return Windows GetDriveTypeW code (DRIVE_FIXED from config)."""
    if os.name != "nt":
        return default_fixed
    return int(ctypes.windll.kernel32.GetDriveTypeW(root))


def _is_reparse_point(path: Path, reparse_attr: int) -> bool:
    """Check FILE_ATTRIBUTE_REPARSE_POINT via lstat without following links."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    file_attrs = int(getattr(st, "st_file_attributes", 0))
    if file_attrs & reparse_attr:
        return True
    return os.path.islink(path)


def check_lexical_path(raw: str, *, allow_lan: bool, svc: Any) -> str:
    """Pure lexical check; NEVER touches the filesystem. Returns stripped text."""
    if not isinstance(raw, str):
        raise PathRejectedError(repr(raw), _reason(svc, "not_string"))
    text = raw.strip()
    if not text:
        raise PathRejectedError(raw, _reason(svc, "empty_path"))

    for ch in _cfg(svc, "forbidden_chars"):
        if ch in text:
            raise PathRejectedError(raw, _reason(svc, "forbidden_char"))

    fwd = str(_cfg(svc, "path_separator_fwd"))
    back = str(_cfg(svc, "path_separator_back"))
    has_fwd = fwd in text
    has_back = back in text

    if re.match(str(_cfg(svc, "device_nt_pattern")), text):
        raise PathRejectedError(raw, _reason(svc, "device_or_nt_namespace"))
    if re.match(str(_cfg(svc, "url_scheme_pattern")), text):
        raise PathRejectedError(raw, _reason(svc, "url_scheme"))

    is_unc = re.match(str(_cfg(svc, "unc_prefix_pattern")), text) is not None
    if is_unc and not allow_lan:
        raise PathRejectedError(raw, _reason(svc, "unc_path"))
    if has_fwd and has_back:
        raise PathRejectedError(raw, _reason(svc, "mixed_separators"))
    if re.match(str(_cfg(svc, "drive_rel_pattern")), text):
        raise PathRejectedError(raw, _reason(svc, "drive_relative"))

    ads_sep = str(_cfg(svc, "ads_separator"))
    drive_abs = re.match(str(_cfg(svc, "drive_abs_pattern")), text) is not None
    prefix_len = int(_cfg(svc, "windows_drive_prefix_len")) if drive_abs else 0
    if ads_sep in text[prefix_len:]:
        raise PathRejectedError(raw, _reason(svc, "alternate_data_stream"))

    return text


def _check_no_reparse_ancestors(target: Path, reparse_attr: int, reparse_reason: str) -> None:
    """Reject any existing symlink/junction/reparse point from anchor to target."""
    probe = Path(target.anchor) if target.anchor else Path()
    for part in target.parts:
        if part == target.anchor:
            continue
        probe = probe / part
        if _is_reparse_point(probe, reparse_attr):
            raise PathRejectedError(str(target), reparse_reason)


def _drive_root_for(candidate: Path) -> str:
    anchor = candidate.anchor
    if anchor:
        return anchor
    return str(candidate)


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def validate_path(
    raw: str | Path,
    *,
    base: Path,
    allow_lan: bool = False,
    svc: Any | None = None,
) -> Path:
    """Validate and resolve a path candidate against the ALLOW rules.

    For relative paths, resolved target must stay inside ``base``.
    For ``allow_lan=False``, target must reside on a local fixed drive and
    have no symlink/junction/reparse point along its path.
    """
    if svc is None:
        from autorag.engine.config import ConfigService

        svc = ConfigService()

    text = check_lexical_path(str(raw), allow_lan=allow_lan, svc=svc)

    # UNC paths accepted ONLY when allow_lan is explicitly True (backup.folder / OD-06).
    is_unc = re.match(str(_cfg(svc, "unc_prefix_pattern")), text) is not None
    if is_unc:
        return Path(text)

    reparse_attr = int(_cfg(svc, "reparse_point_attr"))
    fixed_type = int(_cfg(svc, "drive_fixed_type"))

    candidate = Path(text)
    is_relative = not candidate.is_absolute()

    # Check base reparse ancestors BEFORE calling base.resolve().
    if is_relative:
        _check_no_reparse_ancestors(Path(os.path.normpath(str(base))), reparse_attr, _reason(svc, "reparse_point"))
    base_resolved = base.resolve()
    joined = (base_resolved / candidate) if is_relative else candidate

    # Check lexical parent traversal / containment BEFORE resolving reparse points.
    parent_part = str(_cfg(svc, "parent_path_part"))
    if is_relative and parent_part in candidate.parts:
        norm = Path(os.path.normpath(str(joined)))
        if not _is_within(norm, base_resolved):
            raise PathRejectedError(str(raw), _reason(svc, "escapes_base"))

    # Check drive type on the joined path BEFORE following links/reads.
    if not allow_lan and _get_drive_type(_drive_root_for(joined), fixed_type) != fixed_type:
        raise PathRejectedError(str(raw), _reason(svc, "non_local_drive"))

    # Check every existing component along the path for reparse points (symlinks/junctions).
    _check_no_reparse_ancestors(joined, reparse_attr, _reason(svc, "reparse_point"))

    resolved = joined.resolve()

    if is_relative and not _is_within(resolved, base_resolved):
        raise PathRejectedError(str(raw), _reason(svc, "escapes_base"))

    if not allow_lan and _get_drive_type(_drive_root_for(resolved), fixed_type) != fixed_type:
        raise PathRejectedError(str(raw), _reason(svc, "non_local_drive"))

    return resolved


__all__ = ["PathRejectedError", "check_lexical_path", "validate_path"]
