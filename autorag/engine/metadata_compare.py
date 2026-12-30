"""Deterministic accounting and comparison of imported metadata rows."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Mapping, Sequence

from autorag.engine.metadata_contract import MetadataEntry, comparison_hash
from autorag.engine.metadata_exchange import ImportedRow, example_fits_type


FIELDS = ("description", "example", "unit", "code_meanings", "other_names")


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


NUMBER_TYPES = frozenset({"int", "integer", "bigint", "smallint", "tinyint", "decimal", "numeric", "float", "float64", "real", "money", "number"})
TAKABLE = frozenset({"changed", "changed_by_excel", "contradicting", "outdated"})


def compare_rows(rows: Sequence[ImportedRow], entries: Sequence[MetadataEntry]) -> Comparison:
    """Every row of the file lands in exactly one group. Nothing is guessed: a name must fit exactly one entry."""
    by_id = {entry.item_id: entry for entry in entries}
    by_name: dict[str, list[MetadataEntry]] = {}
    for entry in entries:
        names = {(entry.item.value or "").casefold()}
        names |= {alias.strip().casefold() for alias in (entry.other_names.value or "").splitlines() if alias.strip()}
        for name in names:
            by_name.setdefault(name, []).append(entry)

    def resolve(data: Mapping[str, str]) -> tuple[MetadataEntry | None, str, str | None]:
        """(entry, group when it is not a plain match, reason)."""
        identity = data.get("item_id", "")
        if identity in by_id:
            return by_id[identity], "", None
        found = list({e.item_id: e for e in by_name.get(data.get("item", "").strip().casefold(), [])}.values())
        for key in ("source", "place"):
            if data.get(key):
                found = [e for e in found if getattr(e, key).casefold() == data[key].strip().casefold()]
        if identity:
            if len(found) == 1 and data.get("source") and data.get("place"):
                return found[0], "outdated", "renamed_or_rebuilt_check"
            return None, "outdated", "unknown_item_id"
        if not found:
            return None, "unknown", "no_match"
        if len(found) > 1:
            return None, "ambiguous", "non_unique_name"
        return found[0], "", None

    resolved = [None if _empty(row.values) else resolve(row.values) for row in rows]
    counts: dict[str, int] = {}
    for found in resolved:
        if found is not None and found[0] is not None:
            counts[found[0].item_id] = counts.get(found[0].item_id, 0) + 1
    compared: list[ComparedRow] = []
    for index, (row, found) in enumerate(zip(rows, resolved), start=1):
        data = dict(row.values)
        if found is None:
            compared.append(ComparedRow(index, "empty", "empty_row", None, (),
                                        comparison_hash({"row": data, "index": index}), False))
            continue
        entry, group, reason = found
        if entry is None:
            compared.append(ComparedRow(index, group, reason, None, (),
                                        comparison_hash({"row": data, "index": index}), False))
            continue
        row_hash = comparison_hash({"row": data, "present": entry.model_dump(), "index": index,
                                    "changed_by_excel": list(row.changed_by_excel)})
        left_out: tuple[str, ...] = ()
        if entry.private:
            if data.pop("example", ""):
                left_out = ("example",)
        if counts[entry.item_id] > 1:
            compared.append(ComparedRow(index, "double", "repeated_identity", entry.item_id, (), row_hash, False, left_out))
            continue
        changes = _changes(data, entry)
        excel = any((change.field in row.changed_by_excel and _excel_doubt(change)) or _lost_zeros(change) for change in changes)
        if not group:
            group, reason = _contradiction(data, entry, changes)
        if not group and data.get("source") and data["source"].casefold() != entry.source.casefold():
            group, reason = "outdated", "source_or_place_changed"
        if not group and data.get("place") and data["place"].casefold() != entry.place.casefold():
            group, reason = "outdated", "source_or_place_changed"
        if not group and data.get("item_id") and data.get("item") and \
                data["item"].strip().casefold() != (entry.item.value or "").casefold():
            group, reason = "outdated", "item_name_changed"
        if not group and data.get("content_revision") and data["content_revision"] != entry.content_revision:
            group, reason = "outdated", "content_revision_changed"
        if not group:
            group = "changed_by_excel" if excel else ("changed" if changes else "unchanged")
        compared.append(ComparedRow(index, group, reason, entry.item_id, changes, row_hash, group == "changed", left_out))
    group_names = ("changed", "changed_by_excel", "unchanged", "unknown", "ambiguous", "double", "outdated",
                   "contradicting", "empty")
    grouped = {name: tuple(row.row_number for row in compared if row.group == name) for name in group_names}
    overall_hash = comparison_hash([{"row": row.row_number, "group": row.group, "present_hash": row.comparison_hash}
                                    for row in compared])
    return Comparison(tuple(compared), grouped, overall_hash)


def _empty(data: Mapping[str, str]) -> bool:
    return not any(str(value).strip() for value in data.values())


def _lost_zeros(change: FieldChange) -> bool:
    """"002" came back as "2": a CSV saved by a spreadsheet program drops leading zeros and says nothing."""
    old, new = change.old or "", change.new or ""
    return bool(re.match(r"0\d+$", old)) and new == old.lstrip("0")


def _excel_doubt(change: FieldChange) -> bool:
    """A spreadsheet program may have rewritten the typed text: a date, or a number where leading zeros stood."""
    return bool(re.match(r"\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}", change.new or "")) or bool(re.match(r"0\d", change.old or ""))


def _contradiction(data: Mapping[str, str], entry: MetadataEntry,
                   changes: Sequence[FieldChange]) -> tuple[str, str | None]:
    """Only what code can prove, and only for what the file changes."""
    new = {change.field: change.new or "" for change in changes}
    if data.get("kind") and data["kind"] != entry.kind:
        return "contradicting", "type_conflict"
    if "example" in new and not example_fits_type(new["example"], entry.value_type):
        return "contradicting", "example_type_conflict"
    if "unit" in new and entry.kind == "TABLE" and (entry.value_type or "").casefold() not in NUMBER_TYPES:
        return "contradicting", "unit_type_conflict"
    if "code_meanings" in new and entry.code_meanings.approved:
        old_codes, new_codes = code_map(entry.code_meanings.value or ""), code_map(new["code_meanings"])
        if any(code in old_codes and old_codes[code].casefold() != meaning.casefold()
               for code, meaning in new_codes.items()):
            return "contradicting", "code_meaning_conflict"
    return "", None


def exported_mark(value: str) -> str:
    """A short mark of an exported text: a field the admin left as it was is no change, whatever happened since."""
    return comparison_hash(_plain(value))[:12]


def _plain(value: str) -> str:
    return value.replace("\r\n", "\n").replace("\r", "\n").strip()


def _changes(data: Mapping[str, str], entry: MetadataEntry) -> tuple[FieldChange, ...]:
    try:
        marks = json.loads(data.get("exported") or "{}")
    except ValueError:
        marks = {}
    changes = []
    for field_name in FIELDS:
        new = _plain(data.get(field_name, ""))
        old = getattr(entry, field_name).value
        if not new or (isinstance(marks, dict) and marks.get(field_name) == exported_mark(new)):
            continue
        if new != _plain(old or ""):
            changes.append(FieldChange(field_name, old, new, bool(old and getattr(entry, field_name).approved)))
    return tuple(changes)


def code_map(text: str) -> dict[str, str]:
    result = {}
    for line in re.split(r"[;\n]", text):
        if "=" in line:
            code, meaning = line.split("=", 1)
            if code.strip() and meaning.strip():
                result[code.strip()] = meaning.strip()
    return result
