"""Strict RULES format 1.1 records for located business logic."""
from __future__ import annotations
from dataclasses import dataclass, replace
import hashlib
import json
import re
from typing import Literal

RuleState = Literal["resolved", "unresolved", "unsupported"]
_UNIT_KINDS = {"module", "procedure", "query", "formula"}
_STATES = {"resolved", "unresolved", "unsupported"}

class RuleContractError(ValueError):
    """Invalid or incomplete RULES payload."""

@dataclass(frozen=True)
class RuleHole:
    name: str
    kind: str
    locator: str
    def __post_init__(self):
        if not self.name or self.kind not in {"cell", "parameter", "function", "variable", "secret"} or not self.locator:
            raise RuleContractError("hole_invalid")

@dataclass(frozen=True)
class RuleAlternative:
    text: str
    condition: str
    holes: tuple[RuleHole, ...] = ()

@dataclass(frozen=True)
class RuleUnit:
    id: str
    kind: str
    module: str
    name: str
    locator: str
    evidence: str
    evidence_hash: str
    state: RuleState
    limitations: tuple[str, ...]
    holes: tuple[RuleHole, ...] = ()
    alternatives: tuple[RuleAlternative, ...] = ()
    metadata: tuple[tuple[str, str], ...] = ()
    def __post_init__(self):
        if not all(isinstance(v, str) and v for v in (self.id, self.kind, self.module, self.name, self.locator)):
            raise RuleContractError("unit_identity_required")
        if self.kind not in _UNIT_KINDS or self.state not in _STATES:
            raise RuleContractError("unit_kind_or_state_invalid")
        if not isinstance(self.evidence, str) or not isinstance(self.limitations, tuple) or any(not isinstance(v, str) for v in self.limitations):
            raise RuleContractError("unit_shape_invalid")
        if not re.fullmatch(r"[0-9a-f]{64}", self.evidence_hash):
            raise RuleContractError("evidence_hash_invalid")
        if self.state == "resolved" and not self.evidence:
            raise RuleContractError("resolved_unit_requires_evidence")
        if self.evidence and hashlib.sha256(self.evidence.encode("utf-8")).hexdigest() != self.evidence_hash:
            raise RuleContractError("evidence_hash_mismatch")
        if self.state == "resolved" and self.holes:
            raise RuleContractError("resolved_unit_has_holes")

@dataclass(frozen=True)
class RuleDependency:
    source_id: str
    target_id: str
    kind: str
    state: RuleState
    locator: str
    def __post_init__(self):
        if not all((self.source_id, self.target_id, self.kind, self.locator)) or self.state not in _STATES:
            raise RuleContractError("dependency_invalid")

@dataclass(frozen=True)
class RuleParameter:
    name: str
    kind: str
    required: bool
    default: str | None = None
    locator: str | None = None
    def __post_init__(self):
        if not self.name or self.kind not in {"text", "int", "decimal", "date", "bool"} or type(self.required) is not bool:
            raise RuleContractError("parameter_invalid")
        if self.default is not None and not isinstance(self.default, str):
            raise RuleContractError("parameter_default_invalid")

@dataclass(frozen=True)
class RuleManifest:
    report_version: str
    declared_entry_points: tuple[str, ...]
    input_snapshots: tuple[str, ...]
    finished_outputs: tuple[str, ...]
    missing_parts: tuple[str, ...]
    def __post_init__(self):
        sequences = (self.declared_entry_points, self.input_snapshots, self.finished_outputs, self.missing_parts)
        if not isinstance(self.report_version, str) or any(not isinstance(values, tuple) for values in sequences):
            raise RuleContractError("manifest_shape_invalid")
        if any(not isinstance(value, str) or not value for values in sequences for value in values):
            raise RuleContractError("manifest_value_invalid")

@dataclass(frozen=True)
class RuleBundle:
    bundle_id: str
    report_revision: str
    entry_points: tuple[str, ...]
    units: tuple[RuleUnit, ...]
    parameters: tuple[RuleParameter, ...]
    dependencies: tuple[RuleDependency, ...]
    output_bindings: tuple[str, ...]
    limitations: tuple[str, ...]
    format_major: int = 1
    format_minor: int = 1
    redaction_count: int = 0
    redaction_positions: tuple[tuple[str, int, int], ...] = ()
    manifest: RuleManifest = RuleManifest("unversioned", (), (), (), ("report_version", "entry_points", "input_snapshots", "finished_outputs"))
    def __post_init__(self):
        if (not self.bundle_id or not self.report_revision or self.format_major != 1 or self.format_minor != 1
                or any(not isinstance(seq, tuple) for seq in (self.entry_points, self.units, self.parameters, self.dependencies, self.output_bindings, self.limitations))):
            raise RuleContractError("bundle_invalid")
        if type(self.redaction_count) is not int or self.redaction_count < 0 or not isinstance(self.redaction_positions, tuple):
            raise RuleContractError("redaction_metadata_invalid")
        ids = [u.id for u in self.units]
        if len(set(ids)) != len(ids) or any(entry not in ids for entry in self.entry_points):
            raise RuleContractError("entry_point_or_unit_identity_invalid")
        for edge in self.dependencies:
            if edge.source_id not in ids or (edge.target_id not in ids and edge.state == "resolved"):
                raise RuleContractError("dependency_target_missing")
        if len({p.name for p in self.parameters}) != len(self.parameters):
            raise RuleContractError("parameter_name_duplicate")

def make_unit(*, id: str, kind: str, module: str, name: str, locator: str, evidence: str,
              state: RuleState = "resolved", limitations: tuple[str, ...] = (),
              holes: tuple[RuleHole, ...] = (), alternatives: tuple[RuleAlternative, ...] = (),
              metadata: tuple[tuple[str, str], ...] = ()) -> RuleUnit:
    return RuleUnit(id, kind, module, name, locator, evidence, hashlib.sha256(evidence.encode("utf-8")).hexdigest(),
                    state, limitations, holes, alternatives, metadata)

def rules_payload(files, *, bundle_id: str = "rules", report_revision: str = "unversioned",
                  entry_points: tuple[str, ...] | None = None, manifest=None) -> RuleBundle:
    """Build one RULES payload from a mapping of source names to bytes or text."""
    from pathlib import PurePosixPath
    if manifest is not None and not isinstance(manifest, dict):
        raise RuleContractError("manifest_invalid")
    manifest = manifest or {}
    allowed_manifest_keys = {"report_version", "entry_points", "input_snapshots", "finished_outputs"}
    if set(manifest) - allowed_manifest_keys:
        raise RuleContractError("manifest_unknown_field")
    raw_entry_points = entry_points if entry_points is not None else manifest.get("entry_points", ())
    raw_input_snapshots = manifest.get("input_snapshots", ())
    raw_finished_outputs = manifest.get("finished_outputs", ())
    manifest_values = (raw_entry_points, raw_input_snapshots, raw_finished_outputs)
    if any(not isinstance(values, (tuple, list)) or any(not isinstance(value, str) or not value for value in values)
           for values in manifest_values):
        raise RuleContractError("manifest_list_invalid")
    declared_names = tuple(raw_entry_points)
    input_snapshots = tuple(raw_input_snapshots)
    finished_outputs = tuple(raw_finished_outputs)
    report_version = manifest.get("report_version", report_revision)
    if not isinstance(report_version, str) or not report_version:
        raise RuleContractError("manifest_report_version_invalid")
    from autorag.engine.rule_vba import extract_vba, parse_vba_text, procedure_names, silent_procedures
    file_items = tuple(files.items())
    source_hashes = {str(source_name): hashlib.sha256(
        raw if isinstance(raw, bytes) else str(raw).encode("utf-8")).hexdigest()
        for source_name, raw in file_items}
    prepared_sources = {}
    project_procedure_names = set()
    for source_name, raw in file_items:
        suffix = PurePosixPath(str(source_name)).suffix.casefold()
        if suffix not in {".bas", ".cls", ".vba"}:
            continue
        try:
            source = raw.decode("utf-8-sig") if isinstance(raw, bytes) else str(raw)
        except UnicodeDecodeError:
            continue
        prepared_sources[source_name] = source
        project_procedure_names.update(procedure_names(source))
    lowered = {name.casefold() for name in project_procedure_names}
    project_silent = set().union(*(silent_procedures(source, lowered) for source in prepared_sources.values())) if prepared_sources else set()
    units: list[RuleUnit] = []
    edges: list[RuleDependency] = []
    parameters: list[RuleParameter] = []
    entry_ids: list[str] = []
    pending_calls: list[tuple[str, str, str, str, str]] = []
    redaction_positions: list[tuple[str, int, int]] = []
    redaction_count = 0

    def add_vba_result(source_name, result):
        nonlocal redaction_count
        redaction_count += result.removed_secret_count
        redaction_positions.extend((str(source_name), start, end) for start, end in result.redacted_positions)
        for module_index, module_unit in enumerate(result.module_units):
            kind = "procedure" if module_unit.kind == "property" else "module"
            unit_id = f"{source_name}:{module_unit.kind}:{module_unit.name}:{module_index}:{module_unit.locator}"
            units.append(make_unit(id=unit_id, kind=kind, module=module_unit.module, name=module_unit.name,
                                   locator=module_unit.locator, evidence=module_unit.text,
                                   state=module_unit.state, limitations=module_unit.limitations))
        # a workbook holds many modules: the module belongs to every identity and place
        def origin(module):
            return str(source_name) if module == str(source_name) else f"{source_name}/{module}"

        procedure_ids = {}
        for procedure in result.procedures:
            place = origin(procedure.module)
            unit_id = f"{place}:{procedure.name}:{procedure.start_line}"
            procedure_ids[(procedure.module, procedure.name.casefold())] = unit_id
            units.append(make_unit(id=unit_id, kind="procedure", module=procedure.module, name=procedure.name,
                                   locator=f"{place}:{procedure.start_line}-{procedure.end_line}",
                                   evidence=procedure.text, state="unresolved",
                                   limitations=("procedure_control_flow_not_fully_interpreted",),
                                   metadata=(("parameters", json.dumps(procedure.typed_parameters, ensure_ascii=False)),)))
            if procedure.name.casefold() in {name.casefold() for name in declared_names}:
                entry_ids.append(unit_id)
            for name, kind, required, default in procedure.typed_parameters:
                full = f"{place}:{procedure.name}.{name}"
                if any(item.name == full for item in parameters):
                    full = f"{full}@{procedure.start_line}"
                parameters.append(RuleParameter(name=full, kind=kind, required=required, default=default,
                                                locator=f"{place}:{procedure.start_line}"))
        for call in result.calls:
            module = call.locator.rsplit(":", 1)[0]
            source_id = procedure_ids.get((module, call.caller.casefold()))
            if source_id:
                pending_calls.append((source_id, call.name.casefold(),
                                      f"{origin(module)}:{call.locator.rsplit(':', 1)[-1]}", call.state, call.kind))
        for query_index, query in enumerate(result.queries):
            module, _, lines = query.locator.rpartition(":")
            locator = f"{origin(module)}:{lines}"
            query_id = f"{origin(module)}:{query.procedure}:query:{query_index}:{lines}"
            holes = tuple(RuleHole(hole.name, hole.kind, hole.locator) for hole in query.holes)
            alternatives = tuple(RuleAlternative(item.text, item.condition,
                                tuple(RuleHole(hole.name, hole.kind, hole.locator) for hole in item.holes))
                                for item in query.alternatives)
            units.append(make_unit(id=query_id, kind="query", module=module, name=query.procedure,
                                   locator=locator, evidence=query.text, state=query.state,
                                   limitations=(query.reason,) if query.reason else (), holes=holes,
                                   alternatives=alternatives,
                                   metadata=(("sink_kind", query.sink_kind), ("condition", query.condition or ""))))
            procedure_id = procedure_ids.get((module, query.procedure.casefold()))
            if procedure_id:
                edges.append(RuleDependency(query_id, procedure_id, "contained_in", "resolved", locator))

    def add_excel_result(source_name, raw):
        nonlocal redaction_count
        from autorag.engine.rule_excel import inspect_workbook
        try:
            content = raw if isinstance(raw, bytes) else bytes(raw)
            result = inspect_workbook(content, str(source_name))
        except Exception:
            unit_id = f"{source_name}:unreadable"
            units.append(make_unit(id=unit_id, kind="module", module=str(source_name), name="unreadable",
                                   locator=f"{source_name}:workbook", evidence="", state="unresolved",
                                   limitations=("unreadable", "workbook_unreadable")))
            return
        redaction_count += result.removed_secret_count
        redaction_positions.extend((f"{source_name}:{part}", start, end)
                                   for part, start, end in result.redacted_positions)
        inventory_text = json.dumps({"hidden_sheets": result.hidden_sheets, "named_ranges": result.named_ranges,
                                     "pivots": result.pivots, "power_query_parts": result.power_query_parts,
                                     "unsupported": result.unsupported}, ensure_ascii=False, sort_keys=True)
        units.append(make_unit(id=f"{source_name}:workbook_inventory", kind="module", module=str(source_name),
                               name="workbook_inventory", locator=f"{source_name}:workbook", evidence=inventory_text,
                               state="unresolved" if result.unsupported or result.pivots or result.power_query_parts else "resolved",
                               limitations=result.unsupported,
                                metadata=(("removed_secret_count", str(result.removed_secret_count)),
                                          ("cell_values", json.dumps(result.cell_values, ensure_ascii=False)))))
        for formula in result.units:
            unit_id = f"{source_name}:{formula.sheet}:{formula.range}"
            units.append(make_unit(id=unit_id, kind="formula", module=str(source_name), name=formula.range,
                                   locator=f"{source_name}:{formula.sheet}!{formula.range}", evidence=formula.formula,
                                   state=formula.state,
                                   limitations=tuple(item for item in (formula.note, formula.result_note) if item),
                                   metadata=(("cells", str(formula.cells)),
                                             ("dependencies", json.dumps(formula.dependencies, ensure_ascii=False)),
                                              ("input_ranges", json.dumps(formula.references, ensure_ascii=False)),
                                             ("stored_result_state", formula.stored_result_state),
                                             ("stored_result_note", formula.result_note),
                                             ("reasons", json.dumps(formula.reasons, ensure_ascii=False)),
                                             ("stored_results", json.dumps(formula.stored_results, ensure_ascii=False, default=str)))))
            for dependency in formula.dependencies:
                edges.append(RuleDependency(unit_id, f"{source_name}:{formula.sheet}!{dependency}", "formula_reference",
                                            "unresolved", f"{source_name}:{formula.sheet}!{formula.range}"))
    for source_name, raw in file_items:
        suffix = PurePosixPath(str(source_name)).suffix.casefold()
        if suffix in {".bas", ".cls", ".vba"}:
            try:
                source = prepared_sources[source_name]
                result = parse_vba_text(source, str(source_name), project_procedure_names, project_silent=project_silent)
            except (UnicodeDecodeError, ValueError):
                result = None
            if result is None:
                unit_id = f"{source_name}:unreadable"
                units.append(make_unit(id=unit_id, kind="module", module=str(source_name), name="unreadable",
                                       locator=f"{source_name}:1", evidence="", state="unresolved",
                                       limitations=("source_unreadable",)))
                continue
            add_vba_result(source_name, result)
        elif suffix == ".sql":  # saved queries: each batch that reads rows is one calculation
            from autorag.engine.rule_redact import redact_text

            content = raw if isinstance(raw, bytes) else str(raw).encode("utf-8")
            encoding = "utf-16" if content[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
            text = redact_text(content.decode(encoding, errors="replace")).text
            line = 1
            for number, batch in enumerate(re.split(r"(?im)^[ \t]*GO[ \t]*$|;", text)):
                if re.search(r"(?i)\bselect\b", batch):
                    at = line + len(batch) - len(batch.lstrip("\r\n"))
                    units.append(make_unit(id=f"{source_name}:query:{number}", kind="query", module=str(source_name),
                                           name=PurePosixPath(str(source_name)).stem, locator=f"{source_name}:{at}",
                                           evidence=batch.strip()))
                line += batch.count("\n")
        elif suffix in {".xls", ".xlsb", ".xlam"}:
            try:
                result = extract_vba(raw, str(source_name))
            except RuntimeError:
                result = None
            if result is None:
                units.append(make_unit(id=f"{source_name}:unreadable", kind="module", module=str(source_name),
                                       name="unreadable", locator=f"{source_name}:macro_project", evidence="",
                                       state="unresolved", limitations=("olevba_unavailable",)))
            else:
                add_vba_result(source_name, result)
            if suffix in {".xls", ".xlsb"}:
                units.append(make_unit(id=f"{source_name}:formula_reader", kind="module", module=str(source_name),
                                       name="formula_reader", locator=f"{source_name}:workbook", evidence="",
                                       state="unsupported", limitations=("openpyxl_does_not_read_this_format",)))
        elif suffix in {".xlsm", ".xltm"}:
            try:
                macro_result = extract_vba(raw, str(source_name))
            except RuntimeError:
                macro_result = None
            if macro_result is None:
                units.append(make_unit(id=f"{source_name}:macros_unreadable", kind="module", module=str(source_name),
                                       name="macro_project", locator=f"{source_name}:macros", evidence="",
                                       state="unresolved", limitations=("olevba_unavailable",)))
            else:
                add_vba_result(source_name, macro_result)
            add_excel_result(source_name, raw)
        elif suffix in {".xlsx", ".xltx"}:
            add_excel_result(source_name, raw)
        else:
            unit_id = f"{source_name}:unsupported"
            units.append(make_unit(id=unit_id, kind="module", module=str(source_name), name="unsupported_source",
                                   locator=f"{source_name}:1", evidence="", state="unsupported",
                                   limitations=("source_type_unsupported",)))
    # only the cells a hole names are kept: the rest of the workbook's values stay out of the rules
    asked = {hole.name.rsplit("!", 1)[-1].replace("$", "").casefold()
             for unit in units for hole in unit.holes if hole.kind == "cell"}
    file_of = {unit.id: next((name for name in source_hashes
                              if unit.id == name or unit.id.startswith((f"{name}:", f"{name}/"))), None) for unit in units}
    final = []
    for unit in units:
        metadata = [(key, json.dumps([item for item in json.loads(value) if item[1].replace("$", "").casefold() in asked],
                                     ensure_ascii=False) if key == "cell_values" else value)
                    for key, value in unit.metadata]
        if file_of[unit.id] is not None:
            metadata.append(("source_file_hash", source_hashes[file_of[unit.id]]))
        final.append(replace(unit, metadata=tuple(metadata)))
    units = final
    by_name: dict[str, list[str]] = {}
    for unit in units:
        if unit.kind == "procedure":
            by_name.setdefault(unit.name.casefold(), []).append(unit.id)
    for source_id, called, locator, call_state, call_kind in pending_calls:
        target_ids = by_name.get(called, [])
        if call_state != "resolved":
            edges.append(RuleDependency(source_id, f"unresolved:{called}", f"call:{call_kind}", "unresolved", locator))
        elif len(target_ids) == 1:
            edges.append(RuleDependency(source_id, target_ids[0], f"call:{call_kind}", "resolved", locator))
        elif not target_ids:
            edges.append(RuleDependency(source_id, f"unresolved:{called}", f"call:{call_kind}", "unresolved", locator))
        else:
            edges.append(RuleDependency(source_id, f"ambiguous:{called}", f"call:{call_kind}", "unsupported", locator))
    for declared_name in dict.fromkeys(declared_names):
        if declared_name.casefold() not in {unit.name.casefold() for unit in units if unit.kind == "procedure"}:
            unit_id = f"manifest:entry:{declared_name}"
            units.append(make_unit(id=unit_id, kind="procedure", module="manifest", name=declared_name,
                                   locator=f"manifest:entry:{declared_name}", evidence="", state="unresolved",
                                   limitations=("declared_entry_point_not_found",)))
            entry_ids.append(unit_id)
    missing_parts = []
    if report_version == "unversioned":
        missing_parts.append("report_version")
    if not declared_names:
        missing_parts.append("entry_points")
    if not input_snapshots:
        missing_parts.append("input_snapshots")
    if not finished_outputs:
        missing_parts.append("finished_outputs")
    bundle_manifest = RuleManifest(report_version, tuple(declared_names), input_snapshots, finished_outputs, tuple(missing_parts))
    return RuleBundle(bundle_id, report_version, tuple(entry_ids), tuple(units), tuple(parameters), tuple(edges), (),
                      tuple(limitation for unit in units for limitation in unit.limitations),
                      redaction_count=redaction_count, redaction_positions=tuple(redaction_positions), manifest=bundle_manifest)
