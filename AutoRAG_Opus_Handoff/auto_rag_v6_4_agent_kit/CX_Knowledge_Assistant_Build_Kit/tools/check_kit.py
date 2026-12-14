"""Kit consistency checker (OI-02, WO-G0 Step 4)."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

import yaml

KIT_ROOT = Path(__file__).resolve().parent.parent


def _flatten_schema(schema: dict[str, Any]) -> dict[str, dict[str, Any]]:
    keys: dict[str, dict[str, Any]] = {}
    for group, entries in schema.items():
        if not isinstance(entries, dict):
            continue
        for key, spec in entries.items():
            if isinstance(spec, dict) and "type" in spec:
                keys[f"{group}.{key}"] = spec
    return keys


def _flatten_values(doc: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for group, entries in doc.items():
        if not isinstance(entries, dict):
            continue
        for key, val in entries.items():
            out[f"{group}.{key}"] = val
    return out


def _validate_value(full_key: str, val: Any, spec: dict[str, Any], *, is_profile: bool = False) -> list[str]:
    errs: list[str] = []
    if is_profile and spec.get("locked") is True and val != spec.get("default"):
        errs.append(f"{full_key}: profile overrides locked setting ({val!r} != {spec.get('default')!r})")
    if "allowed" in spec and val not in spec["allowed"]:
        errs.append(f"{full_key}: value {val!r} not in allowed {spec['allowed']!r}")
    if "range" in spec and val is not None and isinstance(val, (int, float)) and not isinstance(val, bool):
        lo, hi = spec["range"]
        if val < lo or val > hi:
            errs.append(f"{full_key}: value {val!r} outside range [{lo}, {hi}]")
    return errs


def run_checks(kit_root: Path = KIT_ROOT) -> dict[str, Any]:
    errors: list[str] = []
    schema_path = kit_root / "config" / "config.schema.yaml"
    default_path = kit_root / "config" / "default.yaml"

    schema_raw = yaml.safe_load(schema_path.read_text(encoding="utf-8"))
    default_raw = yaml.safe_load(default_path.read_text(encoding="utf-8"))

    schema_flat = _flatten_schema(schema_raw)
    default_flat = _flatten_values(default_raw)

    missing_in_default = sorted(set(schema_flat) - set(default_flat))
    extra_in_default = sorted(set(default_flat) - set(schema_flat))
    if missing_in_default:
        errors.append(f"Missing in default.yaml: {missing_in_default}")
    if extra_in_default:
        errors.append(f"Extra in default.yaml: {extra_in_default}")

    for k, spec in schema_flat.items():
        if k in default_flat:
            if default_flat[k] != spec.get("default"):
                errors.append(f"default.yaml mismatch for {k}: {default_flat[k]!r} != {spec.get('default')!r}")
            errors.extend(_validate_value(k, default_flat[k], spec, is_profile=False))

    # Validate config/profiles/*.yaml
    profiles_dir = kit_root / "config" / "profiles"
    profile_count = 0
    for prof_path in sorted(profiles_dir.glob("*.yaml")):
        profile_count += 1
        prof_raw = yaml.safe_load(prof_path.read_text(encoding="utf-8")) or {}
        prof_flat = _flatten_values(prof_raw)
        for k, val in prof_flat.items():
            if k not in schema_flat:
                errors.append(f"{prof_path.name}: unknown group.key '{k}'")
            else:
                errors.extend(
                    f"{prof_path.name}: {msg}"
                    for msg in _validate_value(k, val, schema_flat[k], is_profile=True)
                )

    locked_count = sum(1 for spec in schema_flat.values() if spec.get("locked") is True)
    total_count = len(schema_flat)

    # Check doc counts (PRD.md, OWNER_DECISIONS.md, and PROJECT_HQ/02_STRUCTURE.md if present)
    doc_targets = [
        kit_root / "docs" / "PRD.md",
        kit_root / "docs" / "OWNER_DECISIONS.md",
    ]
    struct_doc = kit_root.parent.parent.parent / "PROJECT_HQ" / "02_STRUCTURE.md"
    if struct_doc.is_file():
        doc_targets.append(struct_doc)

    count_pat = re.compile(rf"\b{total_count}\s+settings\s*[\(,]\s*{locked_count}\s+locked\b")
    for doc in doc_targets:
        text = doc.read_text(encoding="utf-8")
        if not count_pat.search(text):
            errors.append(f"{doc.name}: expected '{total_count} settings ({locked_count} locked)'")

    if errors:
        raise RuntimeError("; ".join(errors))

    return {
        "status": "KIT_CHECK_OK",
        "schema_keys": total_count,
        "locked_keys": locked_count,
        "profiles_checked": profile_count,
        "docs_checked": len(doc_targets),
    }


def main() -> int:
    try:
        res = run_checks()
        print(
            f"{res['status']} schema_keys={res['schema_keys']} "
            f"locked_keys={res['locked_keys']} profiles={res['profiles_checked']} docs={res['docs_checked']}"
        )
        return 0
    except Exception as exc:
        print(f"KIT_CHECK_FAILED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
