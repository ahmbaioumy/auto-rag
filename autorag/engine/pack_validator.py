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

from autorag.engine.config import get_engine_setting, get_message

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
        return [get_message("MSG-PAK-01", kpi_id=kpi_id, label=label)]
    errs: list[str] = []
    pos = 0
    depth = 0
    snippet_len = int(get_engine_setting("pack_validator", "formula_error_snippet_len"))
    while pos < len(formula):
        match = _TOKEN_RE.match(formula, pos)
        if not match or match.end() == pos:
            if not formula[pos:].strip():
                break
            errs.append(
                get_message(
                    "MSG-PAK-02",
                    kpi_id=kpi_id,
                    label=label,
                    snippet=repr(formula[pos : pos + snippet_len]),
                )
            )
            return errs
        pos = match.end()
        ident, _num, op = match.groups()
        if ident:
            if ident not in _ALLOWED_FUNCS and ident not in known_identifiers:
                errs.append(
                    get_message("MSG-PAK-03", kpi_id=kpi_id, label=label, ident=ident)
                )
        elif op:
            depth += op.count("(") - op.count(")")
            if depth < 0:
                errs.append(get_message("MSG-PAK-04", kpi_id=kpi_id, label=label))
                return errs
    if depth != 0:
        errs.append(get_message("MSG-PAK-04", kpi_id=kpi_id, label=label))
    return errs


def _validate_plugin_entry(pack_dir: Path, plugin: Any) -> tuple[list[str], bool]:
    if not isinstance(plugin, dict):
        return [get_message("MSG-PAK-38")], True

    plugin_id = str(plugin.get("id") or "?")
    errs: list[str] = []
    disabled = False

    # D-10: applicability declaration
    supports = plugin.get("supports_channels")
    if not isinstance(supports, list) or not supports:
        errs.append(get_message("MSG-PAK-39", plugin_id=plugin_id))
        disabled = True

    entry = plugin.get("entry")
    if not isinstance(entry, str) or ":" not in entry:
        errs.append(get_message("MSG-PAK-40", plugin_id=plugin_id, entry=entry))
        return errs, True

    rel_file, func_name = entry.split(":", 1)
    entry_path = (pack_dir / rel_file).resolve()
    if not entry_path.is_file() or not entry_path.is_relative_to(pack_dir.resolve()):
        errs.append(get_message("MSG-PAK-41", plugin_id=plugin_id, rel_file=rel_file))
        return errs, True

    expected_sha = plugin.get("sha256")
    if expected_sha:
        actual_sha = hashlib.sha256(entry_path.read_bytes()).hexdigest()
        if actual_sha.lower() != str(expected_sha).lower():
            errs.append(
                get_message(
                    "MSG-PAK-05",
                    plugin_id=plugin_id,
                    expected=expected_sha,
                    actual=actual_sha,
                )
            )
            disabled = True

    spec = importlib.util.spec_from_file_location(f"_pack_plugin_{plugin_id}", entry_path)
    if spec is None or spec.loader is None:
        errs.append(get_message("MSG-PAK-28", plugin_id=plugin_id))
        return errs, True
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        errs.append(get_message("MSG-PAK-06", plugin_id=plugin_id, error=exc))
        return errs, True

    target_fn = getattr(module, func_name, None)
    if not callable(target_fn):
        errs.append(get_message("MSG-PAK-29", plugin_id=plugin_id, func_name=func_name))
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
            errors=[get_message("MSG-PAK-07", pack_dir=root)],
        )

    try:
        manifest = _read_yaml(manifest_path)
    except Exception as exc:
        return PackValidationResult(
            valid=False,
            pack_id="",
            version="",
            errors=[get_message("MSG-PAK-08", error=exc)],
        )

    if not isinstance(manifest, dict):
        return PackValidationResult(
            valid=False,
            pack_id="",
            version="",
            errors=[get_message("MSG-PAK-09")],
        )

    pack_id = str(manifest.get("id") or "")
    version_str = str(manifest.get("version") or "")

    # D-01: required manifest keys, pack id format, semver, core_contract syntax
    for key in _REQUIRED_MANIFEST_KEYS:
        if key not in manifest:
            errors.append(get_message("MSG-PAK-10", key=key))
    if not pack_id or not _PACK_ID_RE.match(pack_id):
        errors.append(get_message("MSG-PAK-30", pack_id=pack_id))
    try:
        Version(version_str)
    except InvalidVersion:
        errors.append(get_message("MSG-PAK-11", version=version_str))

    spec_raw = manifest.get("core_contract")
    spec_set: SpecifierSet | None = None
    if not isinstance(spec_raw, str) or not spec_raw.strip():
        errors.append(get_message("MSG-PAK-31"))
    else:
        normalized_spec = ",".join(part.strip() for part in spec_raw.split() if part.strip())
        try:
            spec_set = SpecifierSet(normalized_spec)
        except InvalidSpecifier:
            errors.append(get_message("MSG-PAK-12", contract=spec_raw))

    # D-02: core_contract includes running core version
    if spec_set is not None and Version(core_version) not in spec_set:
        errors.append(
            get_message("MSG-PAK-32", spec_raw=spec_raw, core_version=core_version)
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
        errors.append(get_message("MSG-PAK-42"))

    # Locate definitions.yaml
    files_meta = manifest.get("files") if isinstance(manifest.get("files"), dict) else {}
    defs_rel = files_meta.get("definitions")
    if not isinstance(defs_rel, str) or not defs_rel:
        errors.append(get_message("MSG-PAK-43"))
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
        errors.append(get_message("MSG-PAK-44", defs_rel=defs_rel))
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
        errors.append(get_message("MSG-PAK-13", error=exc))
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
        errors.append(get_message("MSG-PAK-33"))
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
            errors.append(get_message("MSG-PAK-14", sec=section))

    # D-09: standard_fields additivity & time_grains seconds + rolls_up_to
    std_fields = defs.get("standard_fields") or {}
    if not isinstance(std_fields, dict):
        errors.append(get_message("MSG-PAK-34"))
        std_fields = {}
    for fname, fmeta in std_fields.items():
        declared_terms.add(str(fname).lower())
        if not isinstance(fmeta, dict):
            errors.append(get_message("MSG-PAK-15", fid=fname))
            continue
        additivity = fmeta.get("additivity")
        if not additivity or not _ADDITIVITY_RE.match(str(additivity)):
            errors.append(get_message("MSG-PAK-16", fid=fname, additivity=additivity))

    time_grains = defs.get("time_grains") or {}
    if not isinstance(time_grains, dict):
        errors.append(get_message("MSG-PAK-35"))
        time_grains = {}
    for gname, gmeta in time_grains.items():
        declared_terms.add(str(gname).lower())
        if not isinstance(gmeta, dict):
            errors.append(get_message("MSG-PAK-17", gid=gname))
            continue
        secs = gmeta.get("seconds")
        if not isinstance(secs, (int, float)) or isinstance(secs, bool) or secs <= 0:
            errors.append(get_message("MSG-PAK-18", gid=gname))
        if "rolls_up_to" not in gmeta:
            errors.append(get_message("MSG-PAK-19", gid=gname))

    entities = defs.get("entities") or {}
    if isinstance(entities, dict):
        for ename, emeta in entities.items():
            declared_terms.add(str(ename).lower())
            if isinstance(emeta, dict) and emeta.get("primitive") not in _ALLOWED_PRIMITIVES:
                errors.append(
                    get_message("MSG-PAK-20", eid=ename, primitive=emeta.get("primitive"))
                )

    channels = defs.get("channels") or {}
    if isinstance(channels, dict):
        for cname in channels:
            declared_terms.add(str(cname).lower())

    for rule in defs.get("validation_rules") or []:
        if isinstance(rule, dict) and rule.get("severity") not in ("error", "warning"):
            errors.append(get_message("MSG-PAK-21", rid=rule.get("id")))

    # D-03 & D-04: KPIs, formulas, variants
    kpis = defs.get("kpis") or []
    if not isinstance(kpis, list):
        errors.append(get_message("MSG-PAK-36"))
        kpis = []

    kpi_ids: set[str] = set()
    for kpi in kpis:
        if isinstance(kpi, dict) and kpi.get("id"):
            kid = str(kpi["id"])
            if kid in kpi_ids:
                errors.append(get_message("MSG-PAK-22", kid=kid))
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
            errors.append(get_message("MSG-PAK-37"))
            continue
        kid = str(kpi.get("id") or "?")
        direction = kpi.get("direction")
        if direction is not None and direction not in _ALLOWED_DIRECTIONS:
            errors.append(get_message("MSG-PAK-23", kid=kid, direction=direction))

        extra_params = set((kpi.get("parameters") or {}).keys())
        local_known = known_identifiers | extra_params

        has_formula = "formula" in kpi
        has_variants = "formula_variants" in kpi
        if has_formula == has_variants:
            errors.append(get_message("MSG-PAK-24", kid=kid))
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
                    get_message("MSG-PAK-25", kid=kid, active_variant=active_var)
                )
            if isinstance(variants, dict):
                for vname, vmeta in variants.items():
                    if not isinstance(vmeta, dict) or "formula" not in vmeta:
                        kpi_errs.append(
                            get_message("MSG-PAK-26", kid=kid, variant_name=vname)
                        )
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
                get_message("MSG-PAK-27", term=entry.get("term"), kpi_ref=ref_kpi)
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
