"""Kit consistency checker (OI-02, WO-G0 Step 4 + Fix Round 2).

Scope verified:
1. config/config.schema.yaml vs config/default.yaml (exact key parity, default match,
   declared types incl. bool/int/float/string/enum/path/time/date/business_profile/list[*],
   allowed values, and numeric ranges).
2. config/profiles/*.yaml (every group.key exists in schema, declared types, locked floors,
   allowed values, and numeric ranges).
3. Config Key Map tables in docs/contracts/*.md (validates EVERY row — FAILS on unknown
   groups and unknown keys outside config.schema.yaml).
4. Backticked group.key references across all active *.md (every markdown file except those
   marked HISTORICAL in docs/KIT_FILE_MAP.md); misspelled known groups are rejected.
5. OWN-10 metadata on every schema key (admin_label, description, recommended, group, tier)
   and schema setting & locked counts (224 settings, 18 locked) in PRD.md, OWNER_DECISIONS.md,
   and PROJECT_HQ/02_STRUCTURE.md.
"""

from __future__ import annotations

import datetime
import re
import sys
from pathlib import Path
from typing import Any

import yaml

KIT_ROOT = Path(__file__).resolve().parent.parent

# OI-01 G1-pending schema keys (aligned in WO-G1 Step 2; must remain empty)
G1_PENDING_KEYS_OI_01: frozenset[str] = frozenset()

# Documented pack-level YAML keys cited in active docs (not engine config.schema.yaml keys)
PACK_YAML_KEYS = frozenset({
    "diagnosis.materiality",  # PRD.md:776 — domain pack YAML key (DIAGNOSTIC_VALIDATION.md)
    "diagnosis.checks",  # diagnosis-engine SKILL.md — domain pack check list
    "files.definitions",  # docs/DOMAIN_PACK_CONTRACT.md:55 — domain pack file definitions
})

# Keys removed or renamed by an owner decision; historical docs may cite them without implying they exist.
LEGACY_REMOVED_KEYS = frozenset({
    "evaluation.mapping_accuracy_min_pct",  # removed by D21; only CHANGELOG.md cites it
    "sql.allow_model_written_sql",  # renamed during the config restructure recorded in CHANGELOG.md
    "sources.max_rows",  # aligned to sources.max_rows_per_query in OI-01; cited in OPEN_ITEMS.md
    "sources.max_concurrent_queries",  # aligned to sources.max_parallel_queries in OI-01; cited in OPEN_ITEMS.md
})

# Single fail-closed ignore list for backticked `word.word` tokens that are NOT config keys.
# Each entry is (kind, value, reason); kind is "suffix", "prefix" or "exact". Matching is narrow:
# a token is ignored only if it ends with a listed file extension, starts with a listed
# module/SQL/pack prefix, or equals a listed external field/product exactly.
IGNORE_CONFIG_REF_RULES: tuple[tuple[str, str, str], ...] = (
    ("suffix", ".py", "file name"),
    ("suffix", ".md", "file name"),
    ("suffix", ".yaml", "file name"),
    ("suffix", ".yml", "file name"),
    ("suffix", ".json", "file name"),
    ("suffix", ".jsonl", "file name"),
    ("suffix", ".csv", "file name"),
    ("suffix", ".ps1", "file name"),
    ("suffix", ".txt", "file name"),
    ("suffix", ".toml", "file name"),
    ("suffix", ".lock", "file name"),
    ("suffix", ".sql", "file name"),
    ("suffix", ".sqlite", "file name"),
    ("suffix", ".db", "file name"),
    ("suffix", ".gguf", "file name"),
    ("suffix", ".png", "file name"),
    ("suffix", ".html", "file name"),
    ("suffix", ".xml", "file name"),
    ("suffix", ".cmd", "file name"),
    ("suffix", ".ini", "file name"),
    ("suffix", ".cfg", "file name"),
    ("suffix", ".log", "file name"),
    ("prefix", "os.", "Python/OS module attribute"),
    ("prefix", "sys.", "Python/SQL object"),
    ("prefix", "time.", "Python module attribute"),
    ("prefix", "re.", "Python module attribute"),
    ("prefix", "json.", "Python module attribute"),
    ("prefix", "pathlib.", "Python module attribute"),
    ("prefix", "subprocess.", "Python module attribute"),
    ("prefix", "socket.", "Python module attribute"),
    ("prefix", "hashlib.", "Python module attribute"),
    ("prefix", "hmac.", "Python module attribute"),
    ("prefix", "sqlite3.", "Python module attribute"),
    ("prefix", "typing.", "Python module attribute"),
    ("prefix", "ssl.", "Python module attribute"),
    ("prefix", "shutil.", "Python module attribute"),
    ("prefix", "urllib.", "Python module attribute"),
    ("prefix", "psutil.", "Python module attribute"),
    ("prefix", "sqlglot.", "third-party library attribute"),
    ("prefix", "dbo.", "SQL schema object"),
    ("exact", "t_asset_batch.batch_id", "SQL table.column"),
    ("exact", "t_ticket_seq.seq_id", "SQL table.column"),
    ("exact", "principal.status", "SQL table.column"),
    ("exact", "refresh_checkpoints.last_cursor", "SQL table.column"),
    ("exact", "dim_queue.wfm_skill_code", "SQL table.column"),
    ("prefix", "wfm.", "domain pack name"),
    ("prefix", "wfm_methods.", "domain pack name"),
    ("prefix", "utilisation.", "domain pack name"),
    ("prefix", "time_grains.", "domain pack name"),
    ("prefix", "insurance.", "domain pack example"),
    ("prefix", "retail.", "domain pack example"),
    ("prefix", "banking.", "domain pack example"),
    ("exact", "group.key", "documentation placeholder"),
    ("exact", "llama.cpp", "product name"),
    ("exact", "vm.max_map_count", "OS sysctl name"),
    ("exact", "bootstrap.token", "conceptual token, not a setting"),
    ("exact", "email.lead", "data column"),
    ("exact", "meta.ai_context", "external research field"),
    ("exact", "ai_context.synonyms", "external research field"),
    ("exact", "extended_metadata.default_aggregation", "external research field"),
)

_TIME_RE = re.compile(r"^\d{2}:\d{2}(:\d{2})?$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_INTERNAL_ID_RE = re.compile(
    r"\b(?:OFF-\w+|OWN-\d+|D-REUSE|OI-\d+|MSG-\w+|D\d+|E\d+|C\d|P\d|A\d+)\b"
)
_ENUM_SNAKE_TOKEN_RE = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
_ENUM_BACKTICK_TOKEN_RE = re.compile(r"`([a-z0-9_-]+)`")


def _check_schema_descriptions(schema_flat: dict[str, dict[str, Any]]) -> list[str]:
    """Fail if any schema description contains an internal ID, repeats admin_label, or mentions invalid enum values."""
    errs: list[str] = []
    for k, spec in schema_flat.items():
        desc = str(spec.get("description") or "").strip()
        label = str(spec.get("admin_label") or "").strip()
        if desc and label and desc.rstrip(".").lower() == label.rstrip(".").lower():
            errs.append(f"{k}: description repeats admin_label {label!r}")
        m = _INTERNAL_ID_RE.search(desc)
        if m:
            errs.append(f"{k}: description contains internal ID {m.group(0)!r}")
        if spec.get("type") == "enum" and isinstance(spec.get("allowed"), list):
            allowed_strs = {str(v) for v in spec["allowed"]}
            for tok in _ENUM_SNAKE_TOKEN_RE.findall(desc):
                if tok not in allowed_strs:
                    errs.append(f"{k}: description mentions enum value {tok!r} not in allowed {sorted(allowed_strs)}")
            for tok in _ENUM_BACKTICK_TOKEN_RE.findall(desc):
                if tok not in allowed_strs:
                    errs.append(f"{k}: description mentions enum value {tok!r} not in allowed {sorted(allowed_strs)}")
            for av in allowed_strs:
                alt = av.replace("-", "_") if "-" in av else (av.replace("_", "-") if "_" in av else "")
                if alt and re.search(rf"\b{re.escape(alt)}\b", desc):
                    errs.append(f"{k}: description mentions variant {alt!r} instead of allowed {av!r}")
    return errs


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


def _validate_declared_type(full_key: str, val: Any, spec: dict[str, Any]) -> list[str]:
    """Validate value against every declared schema type (including date, time, business_profile, list[*])."""
    declared = str(spec.get("type", "")).strip()
    if val is None:
        if spec.get("default") is None or spec.get("nullable") is True:
            return []
        return [f"{full_key}: null value not allowed for non-nullable type '{declared}'"]

    if declared == "bool":
        if not isinstance(val, bool):
            return [f"{full_key}: expected bool, got {type(val).__name__} ({val!r})"]
    elif declared == "int":
        if isinstance(val, bool) or not isinstance(val, int):
            return [f"{full_key}: expected int, got {type(val).__name__} ({val!r})"]
    elif declared == "float":
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            return [f"{full_key}: expected float, got {type(val).__name__} ({val!r})"]
    elif declared in ("string", "enum", "path"):
        if not isinstance(val, str):
            return [f"{full_key}: expected {declared} (str), got {type(val).__name__} ({val!r})"]
    elif declared == "time":
        if not isinstance(val, str) or not _TIME_RE.match(val):
            return [f"{full_key}: expected time HH:MM, got {val!r}"]
    elif declared == "date":
        if isinstance(val, datetime.date) and not isinstance(val, datetime.datetime):
            return []
        if not isinstance(val, str) or not _DATE_RE.match(val):
            return [f"{full_key}: expected ISO date YYYY-MM-DD, got {val!r}"]
        try:
            datetime.date.fromisoformat(val)
        except ValueError:
            return [f"{full_key}: invalid calendar date {val!r}"]
    elif declared in ("dict", "map", "object", "business_profile"):
        if not isinstance(val, dict):
            return [f"{full_key}: expected {declared} (dict), got {type(val).__name__}"]
    elif declared.startswith("list[") and declared.endswith("]"):
        if not isinstance(val, list):
            return [f"{full_key}: expected {declared} (list), got {type(val).__name__}"]
        inner = declared[5:-1]
        if inner == "string":
            bad = [x for x in val if not isinstance(x, str)]
            if bad:
                return [f"{full_key}: expected list[string], found non-str items {bad!r}"]
        elif inner == "int":
            bad = [x for x in val if isinstance(x, bool) or not isinstance(x, int)]
            if bad:
                return [f"{full_key}: expected list[int], found non-int items {bad!r}"]
        else:
            bad = [x for x in val if not isinstance(x, dict)]
            if bad:
                return [f"{full_key}: expected {declared} (list of dicts), found non-dict items {bad!r}"]
    else:
        return [f"{full_key}: unsupported declared schema type '{declared}'"]
    return []


def _validate_value(full_key: str, val: Any, spec: dict[str, Any], *, is_profile: bool = False) -> list[str]:
    errs: list[str] = []
    errs.extend(_validate_declared_type(full_key, val, spec))
    if is_profile and spec.get("locked") is True and val != spec.get("default"):
        errs.append(f"{full_key}: profile overrides locked setting ({val!r} != {spec.get('default')!r})")
    if "allowed" in spec:
        items = val if isinstance(val, list) else [val]
        if any(i not in spec["allowed"] for i in items):
            errs.append(f"{full_key}: value {val!r} not in allowed {spec['allowed']!r}")
    if "range" in spec and val is not None and isinstance(val, (int, float)) and not isinstance(val, bool):
        lo, hi = spec["range"]
        if val < lo or val > hi:
            errs.append(f"{full_key}: value {val!r} outside range [{lo}, {hi}]")
    return errs


def _check_config_key_map_tables(
    doc_files: list[Path],
    schema_groups: set[str],
    schema_keys: set[str],
) -> tuple[int, list[str]]:
    """Validate EVERY row of | Config Key | tables; FAIL on unknown groups as well as unknown keys."""
    errors: list[str] = []
    rows_checked = 0
    g1_groups = {k.split(".")[0] for k in G1_PENDING_KEYS_OI_01}
    known_groups = schema_groups | g1_groups
    for md in doc_files:
        in_map = False
        for line in md.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if "| Config Key |" in stripped:
                in_map = True
                continue
            if in_map and not stripped.startswith("|"):
                in_map = False
                continue
            if in_map and stripped.startswith("| `"):
                m = re.match(r"\|\s*`([^`]+)`", stripped)
                if not m:
                    continue
                ref = m.group(1).strip()
                rows_checked += 1
                if "." not in ref:
                    errors.append(f"{md.name}: malformed Config Key Map entry '{ref}' (missing group.key)")
                    continue
                grp = ref.split(".", 1)[0]
                if grp not in known_groups:
                    errors.append(f"{md.name}: unknown config group '{grp}' in Config Key Map entry '{ref}'")
                elif ref not in schema_keys and ref not in G1_PENDING_KEYS_OI_01:
                    errors.append(f"{md.name}: unknown config key '{ref}' in Config Key Map")
    return rows_checked, errors


def _historical_doc_paths(kit_root: Path) -> set[Path]:
    """Return resolved paths of docs marked HISTORICAL in docs/KIT_FILE_MAP.md (column 6)."""
    file_map = kit_root / "docs" / "KIT_FILE_MAP.md"
    if not file_map.is_file():
        return set()
    historical: set[Path] = set()
    prefix = kit_root.name + "/"
    for line in file_map.read_text(encoding="utf-8").splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 7 or cells[5] != "HISTORICAL":
            continue
        ref = cells[0].strip("`").strip()
        if not ref:
            continue
        if ref.startswith(prefix):
            ref = ref[len(prefix):]
        historical.add((kit_root / ref).resolve())
    return historical


def _active_doc_files(kit_root: Path) -> list[Path]:
    """All *.md under the kit root except docs marked HISTORICAL in KIT_FILE_MAP.md."""
    historical = _historical_doc_paths(kit_root)
    return sorted(p for p in kit_root.rglob("*.md") if p.resolve() not in historical)


def _is_ignored_config_ref(ref: str, real_groups: set[str]) -> bool:
    """Return True when ref matches an ignore rule (fail-closed otherwise).

    Prefix and suffix rules must never exempt a token whose group is a real schema/G1/pack
    group; only an exact entry can. Otherwise `logging.levle` or `auth.json` would slip past.
    """
    group_is_real = ref.split(".", 1)[0] in real_groups
    for kind, value, _reason in IGNORE_CONFIG_REF_RULES:
        if kind == "exact" and ref == value:
            return True
        if group_is_real:
            continue
        if kind == "suffix" and ref.endswith(value):
            return True
        if kind == "prefix" and ref.startswith(value):
            return True
    return False


def _validate_ignore_rules(
    rules: tuple[tuple[str, str, str], ...],
    real_groups: set[str],
) -> list[str]:
    """Self-check: no prefix rule may shadow a real group; only exact entries may exempt one."""
    errors: list[str] = []
    for kind, value, _reason in rules:
        if kind != "prefix":
            continue
        for grp in sorted(real_groups):
            if value == grp + "." or value.startswith(grp + "."):
                errors.append(
                    f"IGNORE_CONFIG_REF_RULES prefix '{value}' overlaps real config group '{grp}.' "
                    f"(only an exact entry may exempt a real group)"
                )
                break
    return errors


def _check_doc_group_key_references(
    kit_root: Path,
    schema_groups: set[str],
    schema_keys: set[str],
) -> tuple[int, int, int, list[str]]:
    """Validate Config Key Map tables and backticked group.key refs across all active docs.

    Fail-closed: every backticked `word.word` token is treated as a config reference and must
    resolve to a schema/G1/pack/legacy key, unless it matches an explicit rule in
    IGNORE_CONFIG_REF_RULES (file names, Python module attributes, SQL objects, pack names).
    """
    contract_docs = sorted((kit_root / "docs" / "contracts").glob("*.md"))
    map_rows, errors = _check_config_key_map_tables(contract_docs, schema_groups, schema_keys)

    g1_groups = {k.split(".")[0] for k in G1_PENDING_KEYS_OI_01}
    pack_groups = {k.split(".", 1)[0] for k in PACK_YAML_KEYS}
    real_groups = schema_groups | g1_groups | pack_groups
    all_known_groups = real_groups
    all_known_keys = set(schema_keys) | set(G1_PENDING_KEYS_OI_01)
    pat = re.compile(r"`([a-z][a-z0-9_]*\.[a-z][a-z0-9_]*)`")
    checked_refs = 0
    active_docs = _active_doc_files(kit_root)
    for md in active_docs:
        try:
            text = md.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for m in pat.finditer(text):
            ref = m.group(1)
            if ref in LEGACY_REMOVED_KEYS or _is_ignored_config_ref(ref, real_groups):
                continue
            checked_refs += 1
            if ref in all_known_keys or ref in PACK_YAML_KEYS:
                continue
            grp = ref.split(".", 1)[0]
            if grp not in all_known_groups:
                errors.append(
                    f"{md.name}: unknown config group '{grp}' in reference '{ref}' (fail-closed; add a schema key or an explicit ignore rule)"
                )
            else:
                errors.append(
                    f"{md.name}: unknown config reference '{ref}' (not in config.schema.yaml or OI-01)"
                )
    return map_rows, checked_refs, len(active_docs), errors


def _validate_own10_metadata(schema_flat: dict[str, dict[str, Any]]) -> list[str]:
    """Enforce OWN-10 metadata (admin_label, description, recommended, group, tier) on every schema key."""
    errs: list[str] = []
    for full_key, spec in sorted(schema_flat.items()):
        expected_group = full_key.split(".", 1)[0]
        label = spec.get("admin_label")
        if not isinstance(label, str) or not label.strip():
            errs.append(f"{full_key}: missing or empty OWN-10 'admin_label'")
        desc = spec.get("description")
        if not isinstance(desc, str) or not desc.strip():
            errs.append(f"{full_key}: missing or empty OWN-10 'description'")
        if "recommended" not in spec:
            errs.append(f"{full_key}: missing OWN-10 'recommended'")
        grp = spec.get("group")
        if not isinstance(grp, str) or not grp.strip():
            errs.append(f"{full_key}: missing or empty OWN-10 'group'")
        elif grp != expected_group:
            errs.append(f"{full_key}: OWN-10 'group' {grp!r} != {expected_group!r}")
        tier = spec.get("tier")
        if tier not in ("Basic", "Advanced"):
            errs.append(f"{full_key}: OWN-10 'tier' must be 'Basic' or 'Advanced', got {tier!r}")
        declared = str(spec.get("type", "")).strip()
        if declared in ("int", "float"):
            rng = spec.get("range")
            if not isinstance(rng, list) or len(rng) != 2:
                errs.append(f"{full_key}: numeric type '{declared}' requires 2-item 'range'")
        elif declared == "enum":
            allowed = spec.get("allowed")
            if not isinstance(allowed, list) or not allowed:
                errs.append(f"{full_key}: enum type requires non-empty 'allowed' list")
    return errs


def run_checks(kit_root: Path = KIT_ROOT) -> dict[str, Any]:
    errors: list[str] = []
    schema_path = kit_root / "config" / "config.schema.yaml"
    default_path = kit_root / "config" / "default.yaml"

    schema_raw = yaml.safe_load(schema_path.read_text(encoding="utf-8"))
    default_raw = yaml.safe_load(default_path.read_text(encoding="utf-8"))

    schema_groups = {g for g, v in schema_raw.items() if isinstance(v, dict)}
    schema_flat = _flatten_schema(schema_raw)
    default_flat = _flatten_values(default_raw)

    errors.extend(_validate_own10_metadata(schema_flat))

    real_groups = (
        schema_groups
        | {k.split(".", 1)[0] for k in G1_PENDING_KEYS_OI_01}
        | {k.split(".", 1)[0] for k in PACK_YAML_KEYS}
    )
    errors.extend(_validate_ignore_rules(IGNORE_CONFIG_REF_RULES, real_groups))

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

    map_rows, refs_checked, ref_docs_checked, ref_errors = _check_doc_group_key_references(
        kit_root, schema_groups, set(schema_flat.keys())
    )
    errors.extend(ref_errors)
    errors.extend(_check_schema_descriptions(schema_flat))

    locked_count = sum(1 for spec in schema_flat.values() if spec.get("locked") is True)
    total_count = len(schema_flat)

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
        "map_rows_checked": map_rows,
        "doc_refs_checked": refs_checked,
        "ref_docs_checked": ref_docs_checked,
        "docs_checked": len(doc_targets),
        "ref_scan_scope": "all active *.md (KIT_FILE_MAP HISTORICAL excluded)",
    }


def main() -> int:
    try:
        res = run_checks()
        print(
            f"{res['status']} schema_keys={res['schema_keys']} "
            f"locked_keys={res['locked_keys']} profiles={res['profiles_checked']} "
            f"map_rows={res['map_rows_checked']} doc_refs={res['doc_refs_checked']} "
            f"docs={res['docs_checked']} scope=\"{res['ref_scan_scope']}\""
        )
        return 0
    except Exception as exc:
        print(f"KIT_CHECK_FAILED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
