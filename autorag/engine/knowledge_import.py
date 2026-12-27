"""Knowledge import (SC 10, D8): packs, item files and a discovery snapshot become typed knowledge items.

Order of work: `validate_pack` first for every pack; then the snapshot, the relationships, the packs and the item files in that
order. Pack and snapshot items have no start date (null = "no start limit"); dates are never read from snapshot columns and
never invented. A hidden object (hidden table, or a column marked sensitive in the snapshot) is only ever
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
from autorag.engine.join_evidence import HIDDEN_LINK_ONLY, NOT_ASKED, REJECTED, JoinEdge, JoinEvidence, found_needs_confirmation
from autorag.engine.pack_validator import validate_pack

CODE_PACK_INVALID = "PACK_INVALID"
CODE_BAD_RANGE = "BAD_RANGE"
CODE_FORMULA_REJECTED = "FORMULA_REJECTED"
CODE_BAD_ITEM = "BAD_ITEM"

MSG_HIDDEN = "MSG-KNW-16"
_MSG_COULD_NOT_IMPORT = "MSG-KNW-53"
MSG_NOT_ACCEPTED = "MSG-KNW-17"
MSG_NOT_USABLE = "MSG-KNW-18"

_HIDDEN_PREFIX = "hidden-"
_PACK_AUTHORITY = "installed_pack"
_SNAPSHOT_AUTHORITY = "data_evidence"
_GRAIN_TRUST = "inferred"
_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_KIND_PACK = "pack"
_KIND_SNAPSHOT = km.SOURCE_KIND_SNAPSHOT
_KIND_RELATION = km.SOURCE_KIND_RELATION
_KIND_GRAIN = "grain_candidate"
_KIND_METRIC = "metric"
_KIND_MEASURE = "measure"
_OWNER_SYSTEM = "system"
_OWNER_ADMIN = "admin"
_ENC = "utf-8"
_COMPUTED = "computed"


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
    hidden_names: frozenset[str] = frozenset()


class _Hidden:
    """Hidden-object registry: names map to `hidden-<n>` ids by first reference; the names stay inside this object."""

    def __init__(self, config: EngineConfig, snapshot: discovery.Snapshot | None, prefix: str) -> None:
        self._prefix = prefix
        self._ids: dict[str, str] = {}
        self._ordinals: dict[str, int] = {}
        tables = {km.normalize_hidden_name(str(t)) for t in config.auto_build.excluded_tables}
        users = getattr(config.auth, "users_table", None)
        if users:
            tables.add(km.normalize_hidden_name(str(users)))
        self._tables = tables
        self._pairs: set[tuple[str, str]] = set()
        self._by_column: dict[str, list[str]] = {}
        if snapshot is not None:
            for table in snapshot.tables:
                for col in table.columns:
                    if col.sensitive:
                        table_name = km.normalize_hidden_name(table.name)
                        column_name = km.normalize_hidden_name(col.name)
                        self._pairs.add((table_name, column_name))
                        owners = self._by_column.setdefault(column_name, [])
                        if table_name not in owners:
                            owners.append(table_name)

    @property
    def count(self) -> int:
        return len(self._ids)

    def next_ordinal(self, refs: Sequence[str]) -> str:
        """`<ids>:<n>`: the n-th hidden link on the same hidden ids, so two links never share an id and no name is used."""
        key = "+".join(refs)
        self._ordinals[key] = self._ordinals.get(key, 0) + 1
        return f"{key}:{self._ordinals[key]}"

    def is_hidden_table(self, name: str) -> bool:
        return km.normalize_hidden_name(name) in self._tables

    def is_hidden_column(self, table: str, column: str) -> bool:
        return (km.normalize_hidden_name(table), km.normalize_hidden_name(column)) in self._pairs

    @property
    def names(self) -> frozenset[str]:
        return frozenset(km.normalize_hidden_name(name) for name in self._tables) | frozenset(
            km.normalize_hidden_name(column) for _, column in self._pairs
        )

    def _id_for(self, key: str) -> str:
        if key not in self._ids:
            self._ids[key] = f"{self._prefix}{len(self._ids) + 1}"
        return self._ids[key]

    def _keys_for_name(self, low: str) -> list[str]:
        low = km.normalize_hidden_name(low)
        if low in self._by_column:
            return list(self._by_column[low])
        return [low] if low in self._tables else []

    def ids_for_columns(self, table: str, columns: Iterable[str]) -> list[str]:
        """Ids of the hidden columns among `columns` of `table` (a hidden column counts as its table)."""
        found: list[str] = []
        for col in columns:
            if self.is_hidden_column(table, col):
                ident = self._id_for(table.lower())
                if ident not in found:
                    found.append(ident)
        return found

    def refs_in(self, texts: Iterable[str | None], declared: str | None = None) -> list[str]:
        """Hidden ids referenced by a declared hidden name and by identifier tokens, in order of first appearance."""
        keys: list[str] = []
        if declared:
            normalized = km.normalize_hidden_name(declared)
            keys.extend(self._keys_for_name(normalized) or [normalized])
        for text in texts:
            for token in _TOKEN.findall(text or ""):
                keys.extend(self._keys_for_name(km.normalize_hidden_name(token)))
        found: list[str] = []
        for key in keys:
            ident = self._id_for(key)
            if ident not in found:
                found.append(ident)
        return found


def hidden_names(config: EngineConfig, snapshot: discovery.Snapshot | None = None) -> frozenset[str]:
    """Every hidden table and sensitive column name (lower case): the one registry the display-time redaction reads."""
    return _Hidden(config, snapshot, _HIDDEN_PREFIX).names


def _to_date(value: Any) -> _dt.date | None:
    if value is None or value == "":
        return None
    if isinstance(value, _dt.datetime):
        return value.date()
    if isinstance(value, _dt.date):
        return value
    return _dt.date.fromisoformat(str(value))


def _formula_reject(item_label: str, res: fa.FormulaCheck) -> Rejection:
    return Rejection(item_label, CODE_FORMULA_REJECTED, fa.refusal_message(item_label, res))


def _bad_item(item_label: str) -> Rejection:
    return Rejection(item_label, CODE_BAD_ITEM, get_message("MSG-KNW-19", item=item_label))


def _bare_measure(res: fa.FormulaCheck) -> str | None:
    ast = res.ast
    return str(ast["n"]) if isinstance(ast, dict) and ast.get("t") == "col" else None


def _formula_content(res: fa.FormulaCheck) -> dict[str, Any]:
    content: dict[str, Any] = {
        "formula_hash": res.formula_hash, "formula_text": fa.normalized_formula_text(res.ast),
        "row_ratio_average": bool(res.row_ratio_average),
    }
    measure = _bare_measure(res)
    if measure is not None:
        content["measure_ref"] = measure
    return content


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
    result: ImportResult,
    measures_out: set[str],
) -> None:
    check = validate_pack(pack_dir)
    if not check.valid:
        label = check.pack_id or pack_dir.name
        result.rejected.append(Rejection(label, CODE_PACK_INVALID, get_message("MSG-KNW-15", pack=label)))
        return
    manifest_path = pack_dir / "manifest.yaml"
    manifest = _read_yaml(manifest_path)
    defs_name = str(manifest["files"]["definitions"])
    defs_path = pack_dir / defs_name
    doc = _read_yaml(defs_path)
    pack_id, version = str(manifest.get("id")), str(manifest.get("version"))
    inputs = [(Path(defs_name).name, defs_path.read_bytes(), None), (manifest_path.name, manifest_path.read_bytes(), None)]
    authority = _PACK_AUTHORITY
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
                    item_id=label, kind=_KIND_MEASURE, subject=str(name), scope={}, effective_from=None, effective_to=None,
                    grain=km.Grain(), additivity=meta.get("additivity"), authority=authority, owner=_OWNER_SYSTEM, trust_level=None,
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
            result.items.append(_hidden_item(label, kid, source(f"kpis/{kid}"), refs, authority, inputs))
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
                content["direction"] = km.normalize_direction(str(kpi["direction"]), kid)
            result.items.append(
                km.build_item(
                    item_id=label, kind=_KIND_METRIC, subject=res.subject or kid, scope={}, effective_from=None,
                    effective_to=None, grain=km.Grain(), additivity=res.additivity or kpi.get("additivity"), authority=authority,
                    owner=_OWNER_SYSTEM, trust_level=None, source=source(f"kpis/{kid}"), inputs=inputs, content=content,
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
    inputs: Sequence[tuple[str, bytes | str, str | None]],
    *,
    owner: str = _OWNER_SYSTEM,
    scope: dict[str, str] | None = None,
    effective_from: _dt.date | None = None,
    effective_to: _dt.date | None = None,
    trust: str | None = None,
    traceable: bool = True,
) -> km.KnowledgeItem:
    src = source.model_copy(update={"hidden_refs": refs}) if source is not None else None
    return km.build_item(
        item_id=item_id, kind=_KIND_METRIC, subject=subject, scope=scope or {}, effective_from=effective_from,
        effective_to=effective_to, grain=km.Grain(), additivity=None, authority=authority, owner=owner, trust_level=trust,
        source=src, inputs=inputs, content={"hidden_refs": refs}, usable=False, unusable_reason=get_message(MSG_HIDDEN), traceable=traceable,
    )


def _snapshot_items(
    snapshot: discovery.Snapshot, label: str, *, hidden: _Hidden, result: ImportResult
) -> None:
    authority = _SNAPSHOT_AUTHORITY
    trust = _GRAIN_TRUST
    inputs = [(label, str(snapshot.content_sha256), snapshot.hash_source)]
    for table in snapshot.tables:
        if hidden.is_hidden_table(table.name):
            continue
        keysets: list[tuple[str, ...]] = []
        if table.primary_key:
            keysets.append(tuple(table.primary_key))
        keysets.extend(tuple(k) for k in table.unique_keys)
        keysets = list(dict.fromkeys(keysets))  # a key declared twice (primary key and unique) is one grain item
        subject = f"{table.schema_name}.{table.name}"
        for keys in keysets:
            if any(hidden.is_hidden_column(table.name, k) for k in keys):
                continue
            ident = f"{_KIND_GRAIN}:{subject}:{','.join(keys)}"
            try:
                result.items.append(
                    km.build_item(
                        item_id=ident, kind=_KIND_GRAIN, subject=subject, scope={}, effective_from=None, effective_to=None,
                        grain=km.Grain(keys=list(keys)), additivity=None, authority=authority, owner=_OWNER_SYSTEM, trust_level=trust,
                        source=km.ItemSource(kind=_KIND_SNAPSHOT, locator=f"{label}#{subject}", file=label), inputs=inputs,
                        content={"keys": list(keys)},
                    )
                )
            except (ValidationError, ValueError):
                result.rejected.append(_bad_item(ident))


def _relation_id(rel_id: str, refs: list[str], hidden: _Hidden) -> str:
    if not refs:
        return f"{_KIND_RELATION}:{rel_id}"
    return f"{_KIND_RELATION}:{hidden.next_ordinal(refs)}"


def _edge_item(
    edge: JoinEdge, *, snapshot: discovery.Snapshot | None, label: str, hidden: _Hidden, result: ImportResult, wait: bool
) -> None:
    if hidden.is_hidden_table(edge.from_table) or hidden.is_hidden_table(edge.to_table):
        return
    if edge.dropped and edge.cardinality == "one_to_one" and NOT_ASKED in edge.corroboration_flags and "declared_fk" not in edge.sources:
        return  # links36: never asked, listed or used (one row each, no name points there): nothing to publish
    trust = km.map_trust(edge.trust_level)
    refs = hidden.ids_for_columns(edge.from_table, edge.from_cols)
    for ident in hidden.ids_for_columns(edge.to_table, edge.to_cols):
        if ident not in refs:
            refs.append(ident)
    accepted = edge.accepted and not (wait and "declared_fk" not in edge.sources)
    usable = accepted and trust != km.TRUST_LEVELS[-1] and not refs
    if refs:
        reason = get_message(MSG_HIDDEN)
    elif usable:
        reason = None
    else:
        reason = get_message(MSG_NOT_USABLE if trust == km.TRUST_LEVELS[-1] else MSG_NOT_ACCEPTED)
    doc = edge.model_dump(mode="json")
    content: dict[str, Any] = {
        "rel_id": edge.rel_id,
        "from": f"{edge.from_schema}.{edge.from_table}",
        "to": f"{edge.to_schema}.{edge.to_table}",
        "cardinality": edge.cardinality,
        "accepted": accepted,
        "sources": list(edge.sources),
    }
    if refs:
        content.pop("rel_id")
        content["hidden_refs"] = refs
        content["hidden_edge"] = km.sha256_hex(f"hidden-edge:{edge.rel_id}")  # finds the measured edge; not its id
        if HIDDEN_LINK_ONLY in edge.corroboration_flags:  # offered to the admin as a connection only; no name is written
            content["link_only"] = True
            content["parent_key_origin"] = edge.parent_key_origin
    else:
        content["from_cols"] = list(edge.from_cols)
        content["to_cols"] = list(edge.to_cols)
        # what the link search measured (no value of the data): the app builds its answers from the published items alone
        content["edge"] = edge.model_dump(mode="json", exclude={"evidence", "status_text"})
    content["ruled_out"] = edge.dropped or edge.trust_level == REJECTED
    ident = _relation_id(edge.rel_id, refs, hidden)
    inputs: list[tuple[str, bytes | str, str | None]] = []
    if snapshot is not None:
        inputs.append((label, str(snapshot.content_sha256), snapshot.hash_source))
    inputs.append((ident, km.sha256_hex(km.canonical_json(content if refs else doc)), _COMPUTED))
    src = km.ItemSource(kind=_KIND_RELATION, locator=ident.split(':', 1)[1], file=label, hidden_refs=refs)
    try:
        result.items.append(
            km.build_item(
                item_id=ident, kind=_KIND_RELATION, subject=f"{content['from']}->{content['to']}", scope={},
                effective_from=None, effective_to=None, grain=km.Grain(), additivity=None, authority=_SNAPSHOT_AUTHORITY,
                owner=_OWNER_SYSTEM, trust_level=trust, source=src, inputs=inputs, content=content,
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
            if start is not None and end is not None and end <= start:
                message = get_message("MSG-KNW-08", subject=str(row.get("subject")))
                result.rejected.append(Rejection(ident, CODE_BAD_RANGE, message))
                continue
            authority = str(row.get("authority"))
            owner = str(row.get("owner") or _OWNER_SYSTEM)
            try:
                trust = str(row["trust_level"]) if row.get("trust_level") else None
                source = _source_from(row.get("source"))
                traceable = bool(row.get("traceable")) and source is not None
                scope = {str(k): str(v) for k, v in (row.get("scope") or {}).items()}
                formula, where = str(row.get("formula") or ""), row.get("where")
                refs = hidden.refs_in([formula, where], row.get("hidden_ref"))
                if refs:
                    item = _hidden_item(
                        ident, str(row.get("subject")), source, refs, authority, inputs, owner=owner, scope=scope,
                        effective_from=start, effective_to=end, trust=trust, traceable=traceable,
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


def _overlap(a: km.KnowledgeItem, b: km.KnowledgeItem) -> bool:
    a_start, b_start = a.effective_from or _dt.date.min, b.effective_from or _dt.date.min
    a_end, b_end = a.effective_to or _dt.date.max, b.effective_to or _dt.date.max
    return a_start < b_end and b_start < a_end


def _same_definition(a: km.KnowledgeItem, b: km.KnowledgeItem) -> bool:
    """Compare full definitions, allowing only a matching measure/formula representation pair."""
    ha, hb = a.content.get("formula_hash"), b.content.get("formula_hash")
    if (ha is None) != (hb is None):
        measure, formula = (a, b) if ha is None else (b, a)
        if measure.kind != _KIND_MEASURE or formula.kind != _KIND_METRIC or formula.content.get("measure_ref") != measure.subject:
            return False
        if measure.grain != formula.grain or not _additivity_agrees(measure, formula):
            return False
        measure_content = {k: v for k, v in km.definition_content(measure).items() if v is not None}
        formula_content = {k: v for k, v in km.definition_content(formula).items() if v is not None}
        formula_content.pop("formula_hash", None)
        formula_content.pop("measure_ref", None)
        if formula_content.get("row_ratio_average") is False:
            formula_content.pop("row_ratio_average")
        if formula_content.get("where") is None:
            formula_content.pop("where", None)
        return measure_content == formula_content
    if ha is not None and hb is not None:
        return _normalized_formula_definition(a) == _normalized_formula_definition(b)
    return km.definition_sha256(a) == km.definition_sha256(b)


def _normalized_formula_definition(item: km.KnowledgeItem) -> dict[str, Any]:
    """Ignore only optional null metadata and the false default representation; preserve every stated definition field."""
    content = km.definition_content(item)
    content = {key: value for key, value in content.items() if value is not None}
    if content.get("row_ratio_average") is False:
        content.pop("row_ratio_average")
    return {"kind": item.kind, "subject": item.subject, "grain": item.grain.model_dump(mode="json"),
            "additivity": item.additivity, "content": content}


def _additivity_agrees(a: km.KnowledgeItem, b: km.KnowledgeItem) -> bool:
    measure, formula = (a, b) if a.kind == _KIND_MEASURE else (b, a)
    if formula.kind == _KIND_METRIC and formula.content.get("measure_ref") == measure.subject and formula.additivity is None:
        # A bare formula reference inherits the referenced measure's add-up rule.
        return True
    return a.additivity == b.additivity


class AdminIdClash(ValueError):
    """A rebuilt item that is not admin-owned uses the id of an admin item; ids stay unique per generation, so the rebuild is refused."""

    def __init__(self, item_id: str) -> None:
        super().__init__(item_id)
        self.item_id = item_id


_LEARNED = ("layer_suggestion", "layer_change")  # knowledge_layer.SUGGESTION_KIND, layer_changes.KIND


def carry_admin_items(previous: Sequence[km.KnowledgeItem], rebuilt: Sequence[km.KnowledgeItem]) -> list[km.KnowledgeItem]:
    """C5: a rebuild never drops an admin item. One is replaced only by an admin-owned item with the same id; any other item with
    that id raises `AdminIdClash`; an admin item not in the rebuilt list is carried over unchanged from the previous generation."""
    admin_ids = {i.item_id for i in previous if i.owner == _OWNER_ADMIN}
    for item in rebuilt:
        if item.item_id in admin_ids and item.owner != _OWNER_ADMIN:
            raise AdminIdClash(item.item_id)
    replaced = {i.item_id for i in rebuilt if i.owner == _OWNER_ADMIN}
    rebuilt_ids = {i.item_id for i in rebuilt}
    learned = [i for i in previous if i.kind in _LEARNED and i.item_id not in rebuilt_ids]  # L1: a rebuild keeps learned names
    return list(rebuilt) + [i for i in previous if i.item_id in admin_ids and i.item_id not in replaced] + learned


def mark_admin_conflicts(items: Sequence[km.KnowledgeItem]) -> list[km.KnowledgeItem]:
    """C5 step 0: an `owner = system` item with the same subject and scope as an `owner = admin` item, an overlapping interval
    and a different definition is kept but flagged `admin_conflict`; the admin item is never changed."""
    admin = [i for i in items if i.owner == _OWNER_ADMIN]
    out: list[km.KnowledgeItem] = []
    for item in items:
        flag = item.owner == _OWNER_SYSTEM and any(
            a.subject == item.subject and a.scope == item.scope and _overlap(a, item) and not _same_definition(a, item)
            for a in admin
        )
        out.append(item.model_copy(update={"admin_conflict": True}) if flag else item)
    return out


@km.owner_boundary(km.KnowledgeRefusedError, _MSG_COULD_NOT_IMPORT)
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
    hidden = _Hidden(config, snapshot, _HIDDEN_PREFIX)
    measures: set[str] = set()
    if snapshot is not None:
        _snapshot_items(snapshot, snapshot_label, hidden=hidden, result=result)
    if relationships is not None:
        wait = found_needs_confirmation(service)
        for edge in [*relationships.edges, *relationships.undecided()]:
            _edge_item(edge, snapshot=snapshot, label=snapshot_label, hidden=hidden, result=result, wait=wait)
    for pack in pack_dirs:
        _pack_items(Path(pack), config=config, service=service, dimensions=dims, hidden=hidden, result=result, measures_out=measures)
    for path in item_files:
        _file_items(
            Path(path), item_sections, config=config, service=service, measures=frozenset(measures), dimensions=dims,
            hidden=hidden, result=result,
        )
    result.items = mark_admin_conflicts(result.items)
    result.hidden_count = hidden.count
    result.hidden_names = hidden.names
    result.rejected = [
        Rejection(km.redact_hidden(r.item_id, hidden.names), r.code, km.redact_hidden(r.message, hidden.names)) for r in result.rejected
    ]
    return result
