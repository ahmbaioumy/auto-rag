"""Generic domain pack contract validator (OI-03, D-01..D-10, P2)."""

from __future__ import annotations

import hashlib
import importlib.util
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version

CORE_CONTRACT_VERSION = "1.1.0"

_REQUIRED_MANIFEST_KEYS = (
    "id",
    "version",
    "core_contract",
    "languages",
    "files",
    "plugins",
    "golden_tests",
)
_REQUIRED_DEF_SECTIONS = (
    "pack",
    "standard_fields",
    "time_grains",
    "entities",
    "relationships",
    "validation_rules",
    "kpis",
    "glossary",
    "calendar",
    "answer_rules",
)
_ALLOWED_FUNCS = frozenset({"SUM", "AVG", "MAX", "MIN", "ABS"})
_ALLOWED_PRIMITIVES = frozenset({"dimension", "time_grain", "fact", "event_entity"})
_ALLOWED_DIRECTIONS = frozenset({"higher_better", "lower_better", "target_band", "none"})
_ADDITIVITY_RE = re.compile(
    r"^(additive|semi_additive:(avg|first|last)|non_additive(:[A-Za-z_]+(\([A-Za-z_,\s]*\))?)?)$"
)
_TOKEN_RE = re.compile(
    r"\s*(?:([A-Za-z_][A-Za-z0-9_]*)|(\d+(?:\.\d+)?)|([-+*/(),<>=!]+))"
)
_PACK_ID_RE = re.compile(r"^[a-z0-9_]+$")


@dataclass
class PackValidationResult:
    """Structured outcome of validating a domain pack against the core contract."""

    valid: bool
    pack_id: str
    version: str
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    disabled_kpis: list[str] = field(default_factory=list)
    disabled_plugins: list[str] = field(default_factory=list)
    declared_terms: set[str] = field(default_factory=set)


def _read_yaml(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _check_formula_tokens(
    kpi_id: str,
    label: str,
    formula: Any,
    known_identifiers: set[str],
) -> list[str]:
    if not isinstance(formula, str) or not formula.strip():
        return [f"D-03: {kpi_id} {label} has empty or non-string formula."]
    errs: list[str] = []
    pos = 0
    depth = 0
    while pos < len(formula):
        match = _TOKEN_RE.match(formula, pos)
        if not match or match.end() == pos:
            if not formula[pos:].strip():
                break
            errs.append(f"D-03: {kpi_id} {label} cannot parse near {formula[pos:pos + 25]!r}.")
            return errs
        pos = match.end()
        ident, _num, op = match.groups()
        if ident:
            if ident not in _ALLOWED_FUNCS and ident not in known_identifiers:
                errs.append(f"D-03: {kpi_id} {label} references unknown identifier '{ident}'.")
        elif op:
            depth += op.count("(") - op.count(")")
            if depth < 0:
                errs.append(f"D-03: {kpi_id} {label} has unbalanced parentheses.")
                return errs
    if depth != 0:
        errs.append(f"D-03: {kpi_id} {label} has unbalanced parentheses.")
    return errs


def _validate_plugin_entry(pack_dir: Path, plugin: Any) -> tuple[list[str], bool]:
    if not isinstance(plugin, dict):
        return ["D-05: plugin entry must be a mapping."], True

    plugin_id = str(plugin.get("id") or "?")
    errs: list[str] = []
    disabled = False

    # D-10: applicability declaration
    supports = plugin.get("supports_channels")
    if not isinstance(supports, list) or not supports:
        errs.append(f"D-10: plugin '{plugin_id}' must declare non-empty supports_channels.")
        disabled = True

    entry = plugin.get("entry")
    if not isinstance(entry, str) or ":" not in entry:
        errs.append(f"D-05: plugin '{plugin_id}' has invalid entry '{entry}'.")
        return errs, True

    rel_file, func_name = entry.split(":", 1)
    entry_path = (pack_dir / rel_file).resolve()
    if not entry_path.is_file() or not entry_path.is_relative_to(pack_dir.resolve()):
        errs.append(f"D-05: plugin '{plugin_id}' entry file missing or outside pack: '{rel_file}'.")
        return errs, True

    expected_sha = plugin.get("sha256")
    if expected_sha:
        actual_sha = hashlib.sha256(entry_path.read_bytes()).hexdigest()
        if actual_sha.lower() != str(expected_sha).lower():
            errs.append(
                f"D-05: plugin '{plugin_id}' sha256 mismatch "
                f"(expected {expected_sha}, got {actual_sha})."
            )
            disabled = True

    spec = importlib.util.spec_from_file_location(f"_pack_plugin_{plugin_id}", entry_path)
    if spec is None or spec.loader is None:
        errs.append(f"D-05: plugin '{plugin_id}' could not load module spec.")
        return errs, True
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        errs.append(f"D-05: plugin '{plugin_id}' failed to import: {exc}")
        return errs, True

    target_fn = getattr(module, func_name, None)
    if not callable(target_fn):
        errs.append(f"D-05: plugin '{plugin_id}' entry function '{func_name}' is not callable.")
        disabled = True

    return errs, disabled


def validate_pack(
    pack_dir: Path | str,
    core_version: str = CORE_CONTRACT_VERSION,
) -> PackValidationResult:
    """Validate a domain pack directory against DOMAIN_PACK_CONTRACT rules D-01..D-10."""
    root = Path(pack_dir)
    errors: list[str] = []
    warnings: list[str] = []
    disabled_kpis: list[str] = []
    disabled_plugins: list[str] = []
    declared_terms: set[str] = set()

    manifest_path = root / "manifest.yaml"
    if not manifest_path.is_file():
        return PackValidationResult(
            valid=False,
            pack_id="",
            version="",
            errors=[f"D-01: missing manifest.yaml in {root}."],
        )

    try:
        manifest = _read_yaml(manifest_path)
    except Exception as exc:
        return PackValidationResult(
            valid=False,
            pack_id="",
            version="",
            errors=[f"D-01: manifest.yaml failed to parse: {exc}"],
        )

    if not isinstance(manifest, dict):
        return PackValidationResult(
            valid=False,
            pack_id="",
            version="",
            errors=["D-01: manifest.yaml root must be a mapping."],
        )

    pack_id = str(manifest.get("id") or "")
    version_str = str(manifest.get("version") or "")

    # D-01: required manifest keys, pack id format, semver, core_contract syntax
    for key in _REQUIRED_MANIFEST_KEYS:
        if key not in manifest:
            errors.append(f"D-01: manifest.yaml missing required key '{key}'.")
    if not pack_id or not _PACK_ID_RE.match(pack_id):
        errors.append(f"D-01: manifest.id '{pack_id}' must be lowercase alphanumeric/underscore.")
    try:
        Version(version_str)
    except InvalidVersion:
        errors.append(f"D-01: manifest.version '{version_str}' is not a valid semantic version.")

    spec_raw = manifest.get("core_contract")
    spec_set: SpecifierSet | None = None
    if not isinstance(spec_raw, str) or not spec_raw.strip():
        errors.append("D-01: manifest.core_contract must be a non-empty version specifier string.")
    else:
        normalized_spec = ",".join(part.strip() for part in spec_raw.split() if part.strip())
        try:
            spec_set = SpecifierSet(normalized_spec)
        except InvalidSpecifier:
            errors.append(f"D-01: manifest.core_contract '{spec_raw}' failed to parse.")

    # D-02: core_contract includes running core version
    if spec_set is not None and Version(core_version) not in spec_set:
        errors.append(
            f"D-02: core_contract '{spec_raw}' does not include running core version {core_version}."
        )

    # D-05 & D-10: plugins
    plugins = manifest.get("plugins")
    if isinstance(plugins, list):
        for plugin in plugins:
            p_errs, p_disabled = _validate_plugin_entry(root, plugin)
            errors.extend(p_errs)
            if p_disabled and isinstance(plugin, dict):
                disabled_plugins.append(str(plugin.get("id") or "?"))
    elif "plugins" in manifest:
        errors.append("D-01: manifest.plugins must be a list.")

    # Locate definitions.yaml
    files_meta = manifest.get("files") if isinstance(manifest.get("files"), dict) else {}
    defs_rel = files_meta.get("definitions")
    if not isinstance(defs_rel, str) or not defs_rel:
        errors.append("D-01: manifest.files.definitions is required.")
        return PackValidationResult(
            valid=False,
            pack_id=pack_id,
            version=version_str,
            errors=errors,
            warnings=warnings,
            disabled_kpis=disabled_kpis,
            disabled_plugins=disabled_plugins,
            declared_terms=declared_terms,
        )

    defs_path = (root / defs_rel).resolve()
    if not defs_path.is_file() or not defs_path.is_relative_to(root.resolve()):
        errors.append(f"D-01: definitions file '{defs_rel}' missing or outside pack.")
        return PackValidationResult(
            valid=False,
            pack_id=pack_id,
            version=version_str,
            errors=errors,
            warnings=warnings,
            disabled_kpis=disabled_kpis,
            disabled_plugins=disabled_plugins,
            declared_terms=declared_terms,
        )

    try:
        defs = _read_yaml(defs_path)
    except Exception as exc:
        errors.append(f"D-01: definitions YAML failed to parse: {exc}")
        return PackValidationResult(
            valid=False,
            pack_id=pack_id,
            version=version_str,
            errors=errors,
            warnings=warnings,
            disabled_kpis=disabled_kpis,
            disabled_plugins=disabled_plugins,
            declared_terms=declared_terms,
        )

    if not isinstance(defs, dict):
        errors.append("D-01: definitions YAML root must be a mapping.")
        return PackValidationResult(
            valid=False,
            pack_id=pack_id,
            version=version_str,
            errors=errors,
            warnings=warnings,
            disabled_kpis=disabled_kpis,
            disabled_plugins=disabled_plugins,
            declared_terms=declared_terms,
        )

    for section in _REQUIRED_DEF_SECTIONS:
        if section not in defs:
            errors.append(f"D-01: definitions.yaml missing required section '{section}'.")

    # D-09: standard_fields additivity & time_grains seconds + rolls_up_to
    std_fields = defs.get("standard_fields") or {}
    if not isinstance(std_fields, dict):
        errors.append("D-09: standard_fields must be a mapping.")
        std_fields = {}
    for fname, fmeta in std_fields.items():
        declared_terms.add(str(fname).lower())
        if not isinstance(fmeta, dict):
            errors.append(f"D-09: standard field '{fname}' must be a mapping.")
            continue
        additivity = fmeta.get("additivity")
        if not additivity or not _ADDITIVITY_RE.match(str(additivity)):
            errors.append(f"D-09: standard field '{fname}' has invalid or missing additivity '{additivity}'.")

    time_grains = defs.get("time_grains") or {}
    if not isinstance(time_grains, dict):
        errors.append("D-09: time_grains must be a mapping.")
        time_grains = {}
    for gname, gmeta in time_grains.items():
        declared_terms.add(str(gname).lower())
        if not isinstance(gmeta, dict):
            errors.append(f"D-09: time grain '{gname}' must be a mapping.")
            continue
        secs = gmeta.get("seconds")
        if not isinstance(secs, (int, float)) or isinstance(secs, bool) or secs <= 0:
            errors.append(f"D-09: time grain '{gname}' must declare positive numeric 'seconds'.")
        if "rolls_up_to" not in gmeta:
            errors.append(f"D-09: time grain '{gname}' must declare 'rolls_up_to'.")

    entities = defs.get("entities") or {}
    if isinstance(entities, dict):
        for ename, emeta in entities.items():
            declared_terms.add(str(ename).lower())
            if isinstance(emeta, dict) and emeta.get("primitive") not in _ALLOWED_PRIMITIVES:
                errors.append(f"D-01: entity '{ename}' has invalid primitive '{emeta.get('primitive')}'.")

    channels = defs.get("channels") or {}
    if isinstance(channels, dict):
        for cname in channels:
            declared_terms.add(str(cname).lower())

    for rule in defs.get("validation_rules") or []:
        if isinstance(rule, dict) and rule.get("severity") not in ("error", "warning"):
            errors.append(f"D-01: validation rule '{rule.get('id')}' has invalid severity.")

    # D-03 & D-04: KPIs, formulas, variants
    kpis = defs.get("kpis") or []
    if not isinstance(kpis, list):
        errors.append("D-03: kpis must be a list.")
        kpis = []

    kpi_ids: set[str] = set()
    for kpi in kpis:
        if isinstance(kpi, dict) and kpi.get("id"):
            kid = str(kpi["id"])
            if kid in kpi_ids:
                errors.append(f"D-03: duplicate KPI id '{kid}'.")
            kpi_ids.add(kid)
            declared_terms.add(kid.lower())
            if kpi.get("name"):
                norm = re.sub(r"[^A-Za-z0-9]+", "_", str(kpi["name"]).strip()).strip("_").lower()
                if norm:
                    declared_terms.add(norm)

    global_params = set((defs.get("parameters") or {}).keys())
    known_identifiers = set(std_fields.keys()) | kpi_ids | global_params

    for kpi in kpis:
        if not isinstance(kpi, dict):
            errors.append("D-03: KPI entry must be a mapping.")
            continue
        kid = str(kpi.get("id") or "?")
        direction = kpi.get("direction")
        if direction is not None and direction not in _ALLOWED_DIRECTIONS:
            errors.append(f"D-03: KPI '{kid}' has invalid direction '{direction}'.")

        extra_params = set((kpi.get("parameters") or {}).keys())
        local_known = known_identifiers | extra_params

        has_formula = "formula" in kpi
        has_variants = "formula_variants" in kpi
        if has_formula == has_variants:
            errors.append(f"D-04: KPI '{kid}' must define exactly one of formula or formula_variants.")
            disabled_kpis.append(kid)
            continue

        kpi_errs: list[str] = []
        if has_formula:
            kpi_errs.extend(_check_formula_tokens(kid, "formula", kpi["formula"], local_known))
        if has_variants:
            variants = kpi.get("formula_variants")
            active_var = kpi.get("active_variant")
            if not isinstance(variants, dict) or not active_var or active_var not in variants:
                kpi_errs.append(
                    f"D-04: KPI '{kid}' active_variant '{active_var}' not found in formula_variants."
                )
            if isinstance(variants, dict):
                for vname, vmeta in variants.items():
                    if not isinstance(vmeta, dict) or "formula" not in vmeta:
                        kpi_errs.append(f"D-04: KPI '{kid}' variant '{vname}' missing formula.")
                    else:
                        kpi_errs.extend(
                            _check_formula_tokens(kid, f"variant '{vname}'", vmeta["formula"], local_known)
                        )
        if kpi.get("where"):
            kpi_errs.extend(_check_formula_tokens(kid, "where", kpi["where"], local_known))

        if kpi_errs:
            errors.extend(kpi_errs)
            disabled_kpis.append(kid)

    # D-06: glossary references -> warning if unknown KPI
    for entry in defs.get("glossary") or []:
        if not isinstance(entry, dict):
            continue
        if entry.get("term"):
            norm = re.sub(r"[^A-Za-z0-9]+", "_", str(entry["term"]).strip()).strip("_").lower()
            if norm:
                declared_terms.add(norm)
        ref_kpi = entry.get("kpi")
        if ref_kpi and ref_kpi not in kpi_ids:
            warnings.append(
                f"D-06: glossary term '{entry.get('term')}' points to unknown KPI '{ref_kpi}'."
            )

    return PackValidationResult(
        valid=len(errors) == 0,
        pack_id=pack_id,
        version=version_str,
        errors=errors,
        warnings=warnings,
        disabled_kpis=disabled_kpis,
        disabled_plugins=disabled_plugins,
        declared_terms=declared_terms,
    )
