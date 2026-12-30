"""Turns source packages into bounded, rights-filtered slices of evidence for the Build AI.

Values of private and unclassified columns never enter a slice: not as examples, not through a comment, not through a key.
Every column and every span appears in exactly one item per asked field, over all slices."""
from __future__ import annotations

import json
import struct
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

from autorag.engine.build_checks import EvidenceRecord
from autorag.engine.source_package import Envelope, PackageError, package_hash, recombine_packages

Tokenizer = Callable[[str], Sequence[int]]


@dataclass(frozen=True)
class Item:
    handle: str
    subject: str  # prompt handle of the subject
    field: str


@dataclass(frozen=True)
class Slice:
    handle: str
    text: str
    items: tuple[Item, ...]
    subjects: Mapping[str, str]  # prompt handle -> resource id
    evidence: Mapping[str, EvidenceRecord]  # prompt handle -> record
    pieces: Mapping[str, tuple[str, int, int]] = field(default_factory=dict)  # item -> (span id, start, end)


def tables_of(packages: Sequence[Envelope], allowed: frozenset[str] | None = None) -> tuple[Envelope, ...]:
    """One whole package per table the caller may use, parts put together."""
    grouped: dict[str, list[Envelope]] = {}
    for package in packages:
        if package_hash(package) != package.package_hash:
            raise PackageError("hash_mismatch")
        if package.payload_kind == "TABLE" and (allowed is None or package.resource_id in allowed):
            grouped.setdefault(package.resource_id, []).append(package)
    return tuple(parts[0] if len(parts) == 1 else recombine_packages(parts) for parts in grouped.values())


def _one_line(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def shown(scalar: Any) -> str:
    """The value as a person reads it (a float is stored as its bytes)."""
    if scalar.type.kind == "float64":
        return repr(struct.unpack(">d", bytes.fromhex(scalar.lexical))[0])
    return scalar.lexical


def column_line(column: Any, profile: Any, examples: int) -> str:
    """One column as the AI and the admin see it. A column that is not public shows its name and type only."""
    parts = [_one_line(column.resource.name), f"type: {column.type.kind}"]
    if column.privacy != "public":
        return " | ".join(parts + ["values withheld"])
    if column.comment:
        parts.append("comment: " + _one_line(column.comment))
    if profile is not None and profile.method != "none":
        if profile.distinct_count is not None:
            parts.append(f"different values: {profile.distinct_count}")
        seen: list[str] = []
        for scalar in profile.examples:
            if shown(scalar) not in seen:
                seen.append(shown(scalar))
            if len(seen) >= examples:
                break
        if seen:
            parts.append("examples: " + "; ".join(_one_line(value) for value in seen))
        parts.append(f"looked at: {profile.examined_rows} rows ({profile.method})")
    return " | ".join(parts)


def _record(package: Envelope, column: Any, line: str, table_level: bool) -> EvidenceRecord:
    # the cited line itself is whole even when the source schema was not read in full; what it rests on stands in it
    return EvidenceRecord(f"metadata:{column.resource.id}", column.resource.id, line, package.package_hash,
                          True, quote_required=False,
                          parents=(package.resource_id,) if table_level else ())


def _count(tokenizer: Tokenizer, text: str) -> int:
    return len(tokenizer(text))


def table_slices(package: Envelope, settings: Mapping[str, Any], tokenizer: Tokenizer,
                 only: frozenset[str] | None = None, table_level: bool = True) -> tuple[Slice, ...]:
    """Column slices (meaning, unit, ...) and then one slice about the table as a whole.

    `only`: the columns that get a slice; `table_level`: whether the table as a whole is asked about."""
    if package.part.count != 1:
        raise PackageError("already_split")
    payload = package.payload
    fields = tuple(settings["read_fields"])
    per_call = max(1, min(int(settings["read_columns"]), int(settings["read_max_items"]) // len(fields)))
    budget = int(settings["evidence_tokens"])
    columns = tuple(sorted(payload.columns, key=lambda c: c.ordinal))
    profiles = {p.column_id: p for p in payload.profiles}
    name = _one_line(payload.table.name)
    slices: list[Slice] = []

    def build(group: Sequence[Any], number: int, examples: int) -> Slice:
        handle = f"S{number}"
        subjects, evidence, items, lines = {}, {}, [], [f"TABLE {name}"]
        for index, column in enumerate(group, 1):
            line = column_line(column, profiles.get(column.resource.id), examples)
            subjects[f"C{index}"] = column.resource.id
            evidence[f"E{index}"] = _record(package, column, line, False)
            lines.append(f"E{index} C{index}: {line}")
            for name_of_field in fields:
                items.append(Item(f"I{len(items) + 1}", f"C{index}", name_of_field))
        lines.append("ITEMS:")
        lines += [f"{item.handle} subject {item.subject} field {item.field}" for item in items]
        return Slice(handle, "\n".join(lines), tuple(items), subjects, evidence)

    wanted = columns if only is None else tuple(c for c in columns if c.resource.id in only)
    start = 0
    while start < len(wanted):
        size = min(per_call, len(wanted) - start)
        examples = int(settings["examples"])
        while True:
            made = build(wanted[start:start + size], len(slices) + 1, examples)
            if _count(tokenizer, made.text) <= budget:
                break
            if size > 1:
                size -= 1
            elif examples:
                examples -= 1  # long values: fewer examples, never a cut one
            else:
                raise PackageError("column_exceeds_size_limit")
        slices.append(made)
        start += size

    if not table_level:
        return tuple(slices)
    # the table as a whole: every column by name, so that an identity can be chosen
    handle = f"S{len(slices) + 1}"
    by_id = {column.resource.id: column.resource.name for column in columns}
    keys = [f"{key.kind} key: " + ", ".join(_one_line(by_id[c]) for c in key.columns)
            for key in payload.keys if all(c in by_id for c in key.columns)]
    items = tuple(Item(f"I{index}", "T1", name_of_field)
                  for index, name_of_field in enumerate(("grain", "row_kind", "identity", "period"), 1))
    asked = ["ITEMS:"] + [f"{item.handle} subject T1 field {item.field}" for item in items]

    def whole(listed: int, detail: int) -> Slice:
        subjects, evidence, lines = {"T1": package.resource_id}, {}, [f"TABLE {name} (handle T1)"]
        for index, column in enumerate(columns[:listed], 1):
            line = (column_line(column, profiles.get(column.resource.id), 1) if detail == 2
                    else f"{_one_line(column.resource.name)} | type: {column.type.kind}")
            subjects[f"C{index}"] = column.resource.id
            evidence[f"E{index}"] = _record(package, column, line, True)
            lines.append(f"E{index} C{index}: {line}")
        if listed < len(columns):
            lines.append(f"{len(columns) - listed} more columns are not listed here")
        return Slice(handle, "\n".join(lines + keys + asked), items, subjects, evidence)

    listed, detail = len(columns), 2
    made = whole(listed, detail)
    while _count(tokenizer, made.text) > budget:
        if detail == 2:
            detail = 1
        elif listed > 1:
            listed = listed * 3 // 4  # a very wide table: the columns have their own slices, this one is context
        else:
            raise PackageError("table_exceeds_size_limit")
        made = whole(listed, detail)
    slices.append(made)
    return tuple(slices)


def _pieces(text: str, limit: int, tokenizer: Tokenizer) -> list[tuple[int, int]]:
    """Code-point ranges that cover `text` exactly once, each within `limit` tokens."""
    ranges, start = [], 0
    while start < len(text):
        end = len(text)
        if _count(tokenizer, text[start:end]) > limit:
            low, high = start + 1, end
            while low < high:
                middle = (low + high + 1) // 2
                if _count(tokenizer, text[start:middle]) <= limit:
                    low = middle
                else:
                    high = middle - 1
            end = low
            space = text.rfind(" ", start + (end - start) // 2, end)
            if space > start:
                end = space + 1
        ranges.append((start, end))
        start = end
    return ranges or [(0, 0)]


# what the reader did not give about the layout; the words it did give are still the words of the document
_LAYOUT_ONLY = frozenset({"markdown_full_heading_path_not_returned_by_reader",
                          "structured_table_cells_not_returned_as_typed_table_by_document_reader"})


def text_slices(package: Envelope, settings: Mapping[str, Any], tokenizer: Tokenizer) -> tuple[Slice, ...]:
    payload = package.payload
    limit, most = int(settings["read_text_tokens"]), int(settings["read_max_items"])
    pending: list[tuple[Any, int, int, str]] = []
    slices: list[Slice] = []

    def flush() -> None:
        if not pending:
            return
        subjects, evidence, pieces, items, lines = {"D1": payload.document.id}, {}, {}, [], [f"DOCUMENT {_one_line(payload.title)}"]
        for index, (span, start, end, text) in enumerate(pending, 1):
            handle = f"I{index}"
            items.append(Item(handle, "D1", "statements"))
            pieces[handle] = (span.id, span.start + start, span.start + end)
            evidence[f"E{index}"] = EvidenceRecord(span.id, payload.document.id, text, package.content_fingerprint,
                                                   not span.limitations and not set(payload.extraction_limitations) - _LAYOUT_ONLY,
                                                   span.start + start)
            lines.append(f"{handle} E{index}: {text}")
        slices.append(Slice(f"S{len(slices) + 1}", "\n".join(lines), tuple(items), subjects, evidence, pieces))
        pending.clear()

    used = 0
    for span in sorted(payload.spans, key=lambda s: (s.order, s.start)):
        for start, end in _pieces(span.text, limit, tokenizer):
            text = span.text[start:end]
            size = _count(tokenizer, text)
            if pending and (len(pending) >= most or used + size > limit):
                flush()
                used = 0
            pending.append((span, start, end, text))
            used += size
    flush()
    return tuple(slices)


def render_package(package: Envelope, authorization: frozenset[str] | None, svc_settings: Mapping[str, Any],
                   tokenizer: Tokenizer) -> tuple[str, ...]:
    """The plain-text view the AI gets; a package the caller has no right to gives nothing."""
    if authorization is not None and package.resource_id not in authorization:
        return ()
    make = table_slices if package.payload_kind == "TABLE" else text_slices
    return tuple(part.text for part in make(package, svc_settings, tokenizer))
