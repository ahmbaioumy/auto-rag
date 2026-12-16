"""Knowledge import (SC 10, D8): packs, item files and a discovery snapshot become typed knowledge items.

Order of work: `validate_pack` first for every pack; then the snapshot, the packs and the item files in that order. Dates are
never read from snapshot columns. A hidden object (hidden table, or a column marked sensitive in the snapshot) is only ever
named by a `hidden-<n>` id, one id per hidden table, numbered by first reference; the real name is never copied.
"""

from __future__ import annotations

import datetime as _dt
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

import yaml
from pydantic import ValidationError

from autorag.engine import discovery
from autorag.engine import formula_ast as fa
from autorag.engine import knowledge_model as km
from autorag.engine.config import ConfigService, EngineConfig, get_message
from autorag.engine.join_evidence import JoinEdge, JoinEvidence
from autorag.engine.pack_validator import validate_pack

CODE_PACK_INVALID = "PACK_INVALID"
CODE_BAD_RANGE = "BAD_RANGE"
CODE_FORMULA_REJECTED = "FORMULA_REJECTED"
CODE_BAD_ITEM = "BAD_ITEM"

REASON_HIDDEN = "hidden_reference"
REASON_NOT_ACCEPTED = "not_accepted"
REASON_NOT_USABLE = "not_usable"

_SECTION = "knowledge_import"
_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_KIND_PACK = "pack"
_KIND_SNAPSHOT = "snapshot"
_KIND_RELATION = "relationship"
_KIND_GRAIN = "grain_candidate"
_KIND_METRIC = "metric"
_KIND_MEASURE = "measure"
_OWNER_SYSTEM = "system"
_OWNER_ADMIN = "admin"
_ENC = "utf-8"
_COMPUTED = "computed"
_MAIN_SECTION = "items"


@dataclass(frozen=True)
class Rejection:
    item_id: str
    code: str
    message: str


@dataclass
class ImportResult:
    items: list[km.KnowledgeItem] = field(default_factory=list)
    rejected: list[Rejection] = field(default_factory=list)
    hidden_count: int = 0


def default_effective_from(config_service: ConfigService | None = None) -> str:
    return str((config_service or ConfigService()).engine_setting(_SECTION, "default_effective_from"))


class _Hidden:
    """Hidden-object registry: names map to `hidden-<n>` ids by first reference; the names stay inside this object."""

    def __init__(self, config: EngineConfig, snapshot: discovery.Snapshot | None, prefix: str) -> None:
        self._prefix = prefix
        self._ids: dict[str, str] = {}
        tables = {str(t).lower() for t in config.auto_build.excluded_tables}
        users = getattr(config.auth, "users_table", None)
        if users:
            tables.add(str(users).lower())
        self._tables = tables
        self._columns: dict[str, str] = {}
        if snapshot is not None:
            for table in snapshot.tables:
                for col in table.columns:
                    if col.sensitive:
                        self._columns[col.name.lower()] = table.name.lower()

    @property
    def count(self) -> int:
        return len(self._ids)

    def is_hidden_table(self, name: str) -> bool:
        return name.lower() in self._tables

    def is_hidden_column(self, table: str, column: str) -> bool:
        return self._columns.get(column.lower()) == table.lower()

    def _id_for(self, key: str) -> str:
        if key not in self._ids:
            self._ids[key] = f"{self._prefix}{len(self._ids) + 1}"
        return self._ids[key]

    def refs_in(self, texts: Iterable[str | None], declared: str | None = None) -> list[str]:
        """Hidden ids referenced by a declared hidden name and by identifier tokens, in order of first appearance."""
        keys: list[str] = []
        if declared:
            keys.append(self._columns.get(declared.lower(), declared.lower()))
        for text in texts:
            for token in _TOKEN.findall(text or ""):
                low = token.lower()
                if low in self._columns:
                    keys.append(self._columns[low])
                elif low in self._tables:
                    keys.append(low)
        found: list[str] = []
        for key in keys:
            ident = self._id_for(key)
            if ident not in found:
                found.append(ident)
        return found


def _to_date(value: Any) -> _dt.date | None:
    if value is None or value == "":
        return None
    if isinstance(value, _dt.datetime):
        return value.date()
    if isinstance(value, _dt.date):
        return value
    return _dt.date.fromisoformat(str(value))


def _trust(config_service: ConfigService, authority: str) -> str:
    table = config_service.engine_setting(_SECTION, "authority_trust")
    return str(table[authority])


def _formula_reject(item_label: str, res: fa.FormulaCheck) -> Rejection:
    return Rejection(item_label, CODE_FORMULA_REJECTED, fa.refusal_message(item_label, res))


def _bad_item(item_label: str) -> Rejection:
    return Rejection(item_label, CODE_BAD_ITEM, get_message("MSG-CFG-03", config_key="item", detail=CODE_BAD_ITEM))


def _formula_content(res: fa.FormulaCheck) -> dict[str, Any]:
    return {"formula_hash": res.formula_hash, "row_ratio_average": bool(res.row_ratio_average)}


def _read_yaml(path: Path) -> dict[str, Any]:
    doc = yaml.safe_load(path.read_text(encoding=_ENC))
    return doc if isinstance(doc, dict) else {}


def _pack_items(
    pack_dir: Path,
    *,
    config: EngineConfig,
    service: ConfigService,
    dimensions: frozenset[str],
    hidden: _Hidden,
    effective_from: _dt.date,
    result: ImportResult,
    measures_out: set[str],
) -> None:
    check = validate_pack(pack_dir)
    if not check.valid:
        message = " ".join(str(e) for e in check.errors) or pack_dir.name
        result.rejected.append(Rejection(check.pack_id or pack_dir.name, CODE_PACK_INVALID, message))
        return
    manifest_path = pack_dir / "manifest.yaml"
    manifest = _read_yaml(manifest_path)
    defs_name = str(manifest["files"]["definitions"])
    defs_path = pack_dir / defs_name
    doc = _read_yaml(defs_path)
    pack_id, version = str(manifest.get("id")), str(manifest.get("version"))
    inputs = [(Path(defs_name).name, defs_path.read_bytes(), None), (manifest_path.name, manifest_path.read_bytes(), None)]
    authority = str(service.engine_setting(_SECTION, "pack_authority"))
    trust = _trust(service, authority)
    fields = doc.get("standard_fields") or {}
    kpis = [k for k in (doc.get("kpis") or []) if isinstance(k, dict)]
    top_params = set((doc.get("parameters") or {}).keys())
    measures = frozenset(fields) | {str(k.get("id")) for k in kpis}
    measures_out.update(measures)

    def source(locator: str) -> km.ItemSource:
        return km.ItemSource(kind=_KIND_PACK, locator=locator, file=Path(defs_name).name, pack_id=pack_id, pack_version=version)

    for name, meta in fields.items():
        meta = meta if isinstance(meta, dict) else {}
        label = f"{pack_id}:{name}"
        try:
            result.items.append(
                km.build_item(
                    item_id=label, kind=_KIND_MEASURE, subject=str(name), scope={}, effective_from=effective_from, effective_to=None,
                    grain=km.Grain(), additivity=meta.get("additivity"), authority=authority, owner=_OWNER_SYSTEM, trust_level=trust,
                    source=source(f"standard_fields/{name}"), inputs=inputs,
                    content={"unit": meta.get("unit"), "grain": meta.get("grain"), "meaning": meta.get("meaning")},
                )
            )
        except (ValidationError, ValueError):
            result.rejected.append(_bad_item(label))

    for kpi in kpis:
        kid = str(kpi.get("id"))
        label = f"{pack_id}:{kid}"
        variants = kpi.get("formula_variants") or {}
        active = kpi.get("active_variant")
        formula = str(variants[active].get("formula")) if variants and active in variants else str(kpi.get("formula") or "")
        where = kpi.get("where")
        refs = hidden.refs_in([formula, where])
        if refs:
            result.items.append(_hidden_item(label, kid, source(f"kpis/{kid}"), refs, authority, trust, effective_from, inputs))
            continue
        params = top_params | set((kpi.get("parameters") or {}).keys())
        res = fa.check_formula(
            formula, measures=measures, dimensions=dimensions, where=where, config=config, parameters=params
        )
        if not res.ok:
            result.rejected.append(_formula_reject(label, res))
            continue
        content = _formula_content(res)
        content.update({"unit": kpi.get("unit"), "where": where})
        if variants and active in variants:
            content["variant"] = active
        try:
            if kpi.get("direction") is not None:
                content["direction"] = km.normalize_direction(str(kpi["direction"]))
            result.items.append(
                km.build_item(
                    item_id=label, kind=_KIND_METRIC, subject=res.subject or kid, scope={}, effective_from=effective_from,
                    effective_to=None, grain=km.Grain(), additivity=res.additivity or kpi.get("additivity"), authority=authority,
                    owner=_OWNER_SYSTEM, trust_level=trust, source=source(f"kpis/{kid}"), inputs=inputs, content=content,
                    formula_hash=res.formula_hash, dialect=res.dialect, sqlglot_version=res.sqlglot_version,
                )
            )
        except (ValidationError, ValueError):
            result.rejected.append(_bad_item(label))


def _hidden_item(
    item_id: str,
    subject: str,
    source: km.ItemSource | None,
    refs: list[str],
    authority: str,
    trust: str,
    effective_from: _dt.date,
    inputs: Sequence[tuple[str, bytes | str, str | None]],
    *,
    owner: str = _OWNER_SYSTEM,
    scope: dict[str, str] | None = None,
    effective_to: _dt.date | None = None,
    traceable: bool = True,
) -> km.KnowledgeItem:
    src = source.model_copy(update={"hidden_refs": refs}) if source is not None else None
    return km.build_item(
        item_id=item_id, kind=_KIND_METRIC, subject=subject, scope=scope or {}, effective_from=effective_from,
        effective_to=effective_to, grain=km.Grain(), additivity=None, authority=authority, owner=owner, trust_level=trust,
        source=src, inputs=inputs, content={"hidden_refs": refs}, usable=False, unusable_reason=REASON_HIDDEN, traceable=traceable,
    )


def _snapshot_items(
    snapshot: discovery.Snapshot, label: str, *, service: ConfigService, hidden: _Hidden, effective_from: _dt.date, result: ImportResult
) -> None:
    authority = str(service.engine_setting(_SECTION, "snapshot_authority"))
    trust = _trust(service, authority)
    inputs = [(label, str(snapshot.content_sha256), snapshot.hash_source)]
    for table in snapshot.tables:
        if hidden.is_hidden_table(table.name):
            continue
        keysets: list[tuple[str, ...]] = []
        if table.primary_key:
            keysets.append(tuple(table.primary_key))
        keysets.extend(tuple(k) for k in table.unique_keys)
        subject = f"{table.schema_name}.{table.name}"
        for keys in keysets:
            if any(hidden.is_hidden_column(table.name, k) for k in keys):
                continue
            ident = f"{_KIND_GRAIN}:{subject}:{','.join(keys)}"
            try:
                result.items.append(
                    km.build_item(
                        item_id=ident, kind=_KIND_GRAIN, subject=subject, scope={}, effective_from=effective_from, effective_to=None,
                        grain=km.Grain(keys=list(keys)), additivity=None, authority=authority, owner=_OWNER_SYSTEM, trust_level=trust,
                        source=km.ItemSource(kind=_KIND_SNAPSHOT, locator=f"{label}#{subject}", file=label), inputs=inputs,
                        content={"keys": list(keys)},
                    )
                )
            except (ValidationError, ValueError):
                result.rejected.append(_bad_item(ident))


def _edge_item(
    edge: JoinEdge, *, service: ConfigService, hidden: _Hidden, effective_from: _dt.date, result: ImportResult
) -> None:
    if hidden.is_hidden_table(edge.from_table) or hidden.is_hidden_table(edge.to_table):
        return
    authority = str(service.engine_setting(_SECTION, "snapshot_authority"))
    trust = km.map_trust(edge.trust_level)
    usable = edge.accepted and trust != km.TRUST_LEVELS[-1]
    reason = None if usable else (REASON_NOT_USABLE if trust == km.TRUST_LEVELS[-1] else REASON_NOT_ACCEPTED)
    doc = edge.model_dump(mode="json")
    content = {
        "rel_id": edge.rel_id,
        "from": f"{edge.from_schema}.{edge.from_table}",
        "from_cols": list(edge.from_cols),
        "to": f"{edge.to_schema}.{edge.to_table}",
        "to_cols": list(edge.to_cols),
        "cardinality": edge.cardinality,
        "accepted": edge.accepted,
        "sources": list(edge.sources),
    }
    ident = f"{_KIND_RELATION}:{edge.rel_id}"
    try:
        result.items.append(
            km.build_item(
                item_id=ident, kind=_KIND_RELATION, subject=f"{content['from']}->{content['to']}", scope={},
                effective_from=effective_from, effective_to=None, grain=km.Grain(), additivity=None, authority=authority,
                owner=_OWNER_SYSTEM, trust_level=trust,
                source=km.ItemSource(kind=_KIND_RELATION, locator=edge.rel_id),
                inputs=[(ident, km.sha256_hex(km.canonical_json(doc)), _COMPUTED)], content=content,
                usable=usable, unusable_reason=reason,
            )
        )
    except (ValidationError, ValueError):
        result.rejected.append(_bad_item(ident))


def _source_from(doc: Any) -> km.ItemSource | None:
    if not isinstance(doc, dict) or not doc:
        return None
    allowed = {"kind", "locator", "file", "pack_id", "pack_version", "edit_id", "draft_id"}
    return km.ItemSource(**{k: v for k, v in doc.items() if k in allowed})


def _file_items(
    path: Path,
    sections: Sequence[str],
    *,
    config: EngineConfig,
    service: ConfigService,
    measures: frozenset[str],
    dimensions: frozenset[str],
    hidden: _Hidden,
    result: ImportResult,
    rebuilt: set[str],
) -> None:
    doc = _read_yaml(path)
    inputs = [(path.name, path.read_bytes(), None)]
    for section in sections:
        for row in doc.get(section) or []:
            if not isinstance(row, dict):
                continue
            ident = str(row.get("item_id"))
            try:
                start = _to_date(row.get("effective_from"))
                end = _to_date(row.get("effective_to"))
            except ValueError:
                result.rejected.append(_bad_item(ident))
                continue
            if start is None or (end is not None and end <= start):
                message = get_message("MSG-CFG-03", config_key="effective_to", detail=km._REASON_RANGE)
                result.rejected.append(Rejection(ident, CODE_BAD_RANGE, message))
                continue
            authority = str(row.get("authority"))
            owner = str(row.get("owner") or _OWNER_SYSTEM)
            try:
                trust = str(row.get("trust_level") or _trust(service, authority))
                source = _source_from(row.get("source"))
                traceable = bool(row.get("traceable")) and source is not None
                scope = {str(k): str(v) for k, v in (row.get("scope") or {}).items()}
                formula, where = str(row.get("formula") or ""), row.get("where")
                refs = hidden.refs_in([formula, where], row.get("hidden_ref"))
                if refs:
                    item = _hidden_item(
                        ident, str(row.get("subject")), source, refs, authority, trust, start, inputs, owner=owner, scope=scope,
                        effective_to=end, traceable=traceable,
                    )
                else:
                    res = fa.check_formula(formula, measures=measures, dimensions=dimensions, where=where, config=config)
                    if not res.ok:
                        result.rejected.append(_formula_reject(ident, res))
                        continue
                    content = _formula_content(res)
                    content["where"] = where
                    item = km.build_item(
                        item_id=ident, kind=_KIND_METRIC, subject=str(row.get("subject")), scope=scope, effective_from=start,
                        effective_to=end, grain=km.Grain(), additivity=res.additivity, authority=authority, owner=owner,
                        trust_level=trust, source=source, inputs=inputs, content=content, formula_hash=res.formula_hash,
                        dialect=res.dialect, sqlglot_version=res.sqlglot_version, traceable=traceable,
                    )
            except (ValidationError, ValueError, KeyError):
                result.rejected.append(_bad_item(ident))
                continue
            result.items.append(item)
            if section != _MAIN_SECTION:
                rebuilt.add(ident)


def _overlap(a: km.KnowledgeItem, b: km.KnowledgeItem) -> bool:
    a_end = a.effective_to or _dt.date.max
    b_end = b.effective_to or _dt.date.max
    return a.effective_from < b_end and b.effective_from < a_end


def mark_admin_conflicts(items: Sequence[km.KnowledgeItem], candidates: Iterable[str] | None = None) -> list[km.KnowledgeItem]:
    """C5: a system item with the same subject and scope as an admin item, overlapping dates and different content is kept
    but flagged `admin_conflict`; the admin item is never changed. `candidates` limits which system items may be flagged."""
    allowed = None if candidates is None else set(candidates)
    admin = [i for i in items if i.owner == _OWNER_ADMIN]
    out: list[km.KnowledgeItem] = []
    for item in items:
        flag = (
            item.owner == _OWNER_SYSTEM
            and (allowed is None or item.item_id in allowed)
            and any(
                a.subject == item.subject and a.scope == item.scope and _overlap(a, item) and a.content != item.content
                for a in admin
            )
        )
        out.append(item.model_copy(update={"admin_conflict": True}) if flag else item)
    return out


def import_knowledge(
    *,
    config: EngineConfig,
    config_service: ConfigService,
    snapshot: discovery.Snapshot | None = None,
    snapshot_label: str = "snapshot",
    pack_dirs: Sequence[Path | str] = (),
    item_files: Sequence[Path | str] = (),
    dimensions: Iterable[str] = (),
    relationships: JoinEvidence | None = None,
    item_sections: Sequence[str] = ("items",),
) -> ImportResult:
    service = config_service
    result = ImportResult()
    dims = frozenset(dimensions)
    start = _to_date(default_effective_from(service)) or _dt.date.min
    hidden = _Hidden(config, snapshot, str(service.engine_setting(_SECTION, "hidden_id_prefix")))
    measures: set[str] = set()
    if snapshot is not None:
        _snapshot_items(snapshot, snapshot_label, service=service, hidden=hidden, effective_from=start, result=result)
    if relationships is not None:
        for edge in relationships.edges:
            _edge_item(edge, service=service, hidden=hidden, effective_from=start, result=result)
    for pack in pack_dirs:
        _pack_items(
            Path(pack), config=config, service=service, dimensions=dims, hidden=hidden, effective_from=start, result=result,
            measures_out=measures,
        )
    rebuilt: set[str] = set()
    for path in item_files:
        _file_items(
            Path(path), item_sections, config=config, service=service, measures=frozenset(measures), dimensions=dims,
            hidden=hidden, result=result, rebuilt=rebuilt,
        )
    result.items = mark_admin_conflicts(result.items, rebuilt)
    result.hidden_count = hidden.count
    return result
