"""Deterministic accounting and comparison of imported metadata rows."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

from autorag.engine.metadata_contract import MetadataEntry, MetadataRowDecision, comparison_hash
from autorag.engine.metadata_exchange import ImportedRow, _message, example_fits_type


FIELDS = ("item", "description", "example", "unit", "code_meanings", "other_names")


@dataclass(frozen=True)
class FieldChange:
    field: str
    old: str | None
    new: str | None
    replaces_own_text: bool


@dataclass(frozen=True)
class ComparedRow:
    row_number: int
    group: str
    reason: str | None
    item_id: str | None
    changes: tuple[FieldChange, ...]
    comparison_hash: str
    tick_all_eligible: bool
    left_out_fields: tuple[str, ...] = ()


@dataclass(frozen=True)
class Comparison:
    rows: tuple[ComparedRow, ...]
    groups: Mapping[str, tuple[int, ...]]
    comparison_hash: str


def compare_rows(rows: Sequence[ImportedRow], entries: Sequence[MetadataEntry]) -> Comparison:
    by_id = {entry.item_id: entry for entry in entries}
    by_name: dict[str, list[MetadataEntry]] = {}
    for entry in entries:
        by_name.setdefault(entry.item.value.casefold() if entry.item.value else "", []).append(entry)
        for alias in (entry.other_names.value or "").splitlines():
            by_name.setdefault(alias.casefold(), []).append(entry)
    resolved_ids: list[str | None] = []
    for row in rows:
        identity = row.values.get("item_id", "")
        if identity in by_id:
            resolved_ids.append(identity)
        elif identity:
            resolved_ids.append(None)
        else:
            candidates = by_name.get(row.values.get("item", "").casefold(), [])
            if row.values.get("source"):
                candidates = [entry for entry in candidates if entry.source == row.values["source"]]
            if row.values.get("place"):
                candidates = [entry for entry in candidates if entry.place == row.values["place"]]
            matches = {entry.item_id for entry in candidates}
            resolved_ids.append(next(iter(matches)) if len(matches) == 1 else None)
    counts: dict[str, int] = {}
    for resolved in resolved_ids:
        if resolved is not None:
            counts[resolved] = counts.get(resolved, 0) + 1
    seen: set[str] = set()
    compared: list[ComparedRow] = []
    for index, row in enumerate(rows, start=1):
        data = row.values
        if not any(str(value).strip() for value in data.values()):
            compared.append(ComparedRow(index, "empty", "empty_row", None, (),
                                        comparison_hash({"row": dict(data), "index": index}), False))
            continue
        identity = data.get("item_id", "")
        candidates = [by_id[identity]] if identity in by_id else by_name.get(data.get("item", "").casefold(), [])
        if not identity:
            if data.get("source"):
                candidates = [entry for entry in candidates if entry.source == data["source"]]
            if data.get("place"):
                candidates = [entry for entry in candidates if entry.place == data["place"]]
        if identity and identity not in by_id:
            scoped = [entry for entry in candidates if data.get("source") == entry.source
                      and data.get("place") == entry.place and data.get("item", "").casefold() == (entry.item.value or "").casefold()]
            candidates = scoped
            if len(candidates) == 1:
                compared.append(ComparedRow(index, "outdated", "renamed_or_rebuilt_check", candidates[0].item_id,
                                             _changes(data, candidates[0]), comparison_hash({"row": dict(data),
                                             "present": candidates[0].model_dump(), "index": index}), False))
                continue
            compared.append(ComparedRow(index, "outdated", "unknown_item_id", None, (),
                                         comparison_hash({"row": dict(data), "index": index}), False))
            continue
        candidates = list({entry.item_id: entry for entry in candidates}.values())
        row_hash = comparison_hash({"row": dict(data), "index": index,
                                    "changed_by_excel": row.changed_by_excel})
        if row.private:
            compared.append(ComparedRow(index, "left_out", "private", None, (), row_hash, False))
            continue
        if not candidates:
            compared.append(ComparedRow(index, "unknown", "no_match", None, (), row_hash, False))
            continue
        if len(candidates) != 1:
            compared.append(ComparedRow(index, "ambiguous", "non_unique_name", None, (), row_hash, False))
            continue
        entry = candidates[0]
        row_hash = comparison_hash({"row": dict(data), "present": entry.model_dump(), "index": index,
                                    "changed_by_excel": row.changed_by_excel})
        left_out_fields: tuple[str, ...] = ()
        if entry.private:
            if data.get("example") or data.get("example_note"):
                left_out_fields = ("example",)
            safe = dict(data)
            safe.pop("example", None)
            if entry.example.value:
                safe = {key: value.replace(entry.example.value, "") for key, value in safe.items()}
            data = safe
        pending_changes = _changes(data, entry)
        if (data.get("source") and data["source"] != entry.source) or (data.get("place") and data["place"] != entry.place):
            compared.append(ComparedRow(index, "outdated", "source_or_place_changed", entry.item_id, pending_changes, row_hash, False, left_out_fields))
            continue
        if data.get("item") and data["item"].casefold() != (entry.item.value or "").casefold():
            compared.append(ComparedRow(index, "outdated", "item_name_changed", entry.item_id, pending_changes, row_hash, False, left_out_fields))
            continue
        if counts.get(entry.item_id, 0) > 1 or entry.item_id in seen:
            compared.append(ComparedRow(index, "double", "repeated_identity", entry.item_id, (), row_hash, False, left_out_fields))
            continue
        seen.add(entry.item_id)
        if data.get("content_revision") and data["content_revision"] != entry.content_revision:
            compared.append(ComparedRow(index, "outdated", "content_revision_changed", entry.item_id, pending_changes, row_hash, False, left_out_fields))
            continue
        if data.get("kind") and data["kind"] != entry.kind:
            compared.append(ComparedRow(index, "contradicting", "type_conflict", entry.item_id, pending_changes, row_hash, False, left_out_fields))
            continue
        if data.get("example") and not example_fits_type(data["example"], entry.value_type):
            compared.append(ComparedRow(index, "contradicting", "example_type_conflict", entry.item_id, pending_changes, row_hash, False, left_out_fields))
            continue
        old_codes = _code_map(entry.code_meanings.value or "")
        new_codes = _code_map(data.get("code_meanings", ""))
        if any(code in old_codes and old_codes[code].casefold() != meaning.casefold()
               for code, meaning in new_codes.items()):
            compared.append(ComparedRow(index, "contradicting", "code_meaning_conflict", entry.item_id, pending_changes, row_hash, False, left_out_fields))
            continue
        changes = pending_changes
        group = "changed_by_excel" if row.changed_by_excel else ("changed" if changes else "unchanged")
        compared.append(ComparedRow(index, group, None, entry.item_id, tuple(changes), row_hash,
                                    group in {"changed", "unchanged"}, left_out_fields))
    group_names = ("changed", "changed_by_excel", "unchanged", "unknown", "ambiguous", "double", "outdated", "contradicting", "left_out", "empty")
    grouped = {name: tuple(row.row_number for row in compared if row.group == name) for name in group_names}
    overall_hash = comparison_hash([{"row": row.row_number, "group": row.group, "reason": row.reason,
                                   "item_id": row.item_id, "changes": [(c.field, c.old, c.new) for c in row.changes],
                                    "present_hash": row.comparison_hash}
                                   for row in compared])
    return Comparison(tuple(compared), grouped, overall_hash)


def _changes(data: Mapping[str, str], entry: MetadataEntry) -> tuple[FieldChange, ...]:
    changes = []
    for field_name in FIELDS:
        new = data.get(field_name, "")
        old = getattr(entry, field_name).value
        if new != "" and (new.casefold() != (old or "").casefold() if field_name == "item" else new != (old or "")):
            changes.append(FieldChange(field_name, old, new, bool(old and getattr(entry, field_name).approved)))
    return tuple(changes)


def _code_map(text: str) -> dict[str, str]:
    result = {}
    for line in text.splitlines():
        if "=" in line:
            code, meaning = line.split("=", 1)
            if code.strip() and meaning.strip():
                result[code.strip()] = meaning.strip()
    return result


def validate_decision(decision: MetadataRowDecision, current: ComparedRow) -> None:
    """Reject a click captured against another version of this comparison row."""
    if decision.item_id != current.item_id or decision.comparison_hash != current.comparison_hash:
        raise ValueError(_message("stale_comparison"))
    if current.group not in {"changed", "changed_by_excel", "unchanged", "contradicting", "outdated"}:
        raise ValueError(_message("decision_mismatch"))
    changes = {change.field: change.new for change in current.changes}
    for field in decision.fields:
        if field.state == "taken" and changes.get(field.field_name) != field.value:
            raise ValueError(_message("decision_mismatch"))
        if field.state in {"kept_old", "undecided", "cleared"} and field.field_name not in changes:
            raise ValueError(_message("decision_mismatch"))
