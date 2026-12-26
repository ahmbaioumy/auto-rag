"""The one place where hidden fields are kept out of stored knowledge and out of released answers.

G5 uses it today; G4 (answers), G6 (documents) and G9 use the SAME module. There is no second copy: a document or a pack
that is stored goes through `gate_in`, and every answer object that is handed to a caller goes through `gate_out`.

GATE IN - `gate_in(items, *, source_id, hidden_names, record)` -> list of cleaned `KnowledgeItem`
  Inputs : the items of ONE source; `hidden_names` (the admin hide list now); `record` (salted digests of the withheld
           values, `sensitive.hidden_value_record`, or None when nothing was withheld).
  Output : new items. A hidden NAME or VALUE is in no field of them: not in ids, subject, scope (keys and values), grain,
           dates, source, provenance, content (keys, text, numbers). Names become the display placeholder; a hidden value
           removes the entry, list item or key it sits in; a date that equals a hidden value is removed; an id that holds
           a hidden name or value becomes `<source>-h<n>`. `content_sha256` and `provenance.item_sha256` are recomputed
           AFTER cleaning (same formula as `knowledge_model.build_item`). An item that needed no cleaning is returned as is.
  Errors : `GateRefused` (message MSG-PRV-01) when a model field has no rule below (fail closed). Nothing is stored.
  Marks  : `gate_in_mark(text, ...)` does the same for a source cursor or watermark (a hit becomes a hash).

GATE OUT - `gate_out(text, evidence_ids, hist_label, *, records)`
  Inputs : the WHOLE answer object that is about to be handed over and the digest records of the sources used.
  Output : None when the object is clean.
  Errors : `GateRefused` (MSG-PRV-01) when any field of the object holds a hidden value (names are masked before).
  The caller (`knowledge_refresh.AnswerOrchestrator._release`) runs it under ONE lock together with the ACL check, the
  hide-list comparison and the hand-over. Nothing slow runs there (no model, no SQL).

HOW TO ADD A FIELD to a stored model (`KnowledgeItem`, `ItemSource`, `Provenance`, `InputHash`, `Grain`): add it to the
rule table of that model below with a rule and the reason. Until you do, `gate_in` refuses every item (a test also
compares the tables with the models). Rules:
  APP   filled by the app itself, never from a data column: kept as is.
  TEXT  text that may come from data or from a name: cleaned.   LIST  a list of such texts: cleaned.
  DATE  a date that may come from a data column: removed when it equals a hidden value.
  ID    the item id.   MAP  scope / content (nested, cleaned at every level).   HASH / PROV  recomputed after cleaning.
  SUB   a nested model with its own table.
"""

from __future__ import annotations

import datetime as _dt
import re
from collections.abc import Callable, Collection, Mapping, Sequence
from typing import Any, NamedTuple

from pydantic import BaseModel

from autorag.engine import knowledge_model as km
from autorag.engine import sensitive
from autorag.engine.config import get_engine_setting, get_message

MSG_REFUSED = "MSG-PRV-01"
# Counted from strings.en.yaml: PRV-01..03 exist, so 04 is the next free id. Text (top PM): "The privacy settings were just
# changed, so this answer was not given. Please ask again."
# PRV-05 is the neutral marker shown where a hidden value was cut out of a text ("[hidden]"; it names no field).
MSG_HIDE_CHANGED = "MSG-PRV-04"
MSG_MARKER = "MSG-PRV-05"
EMPTIED = "emptied_by_gate"  # unusable_reason of an item whose text was nothing but a hidden value

_APP, _TEXT, _LIST, _DATE, _ID, _MAP, _HASH, _PROV, _SUB = "app", "text", "list", "date", "id", "map", "hash", "prov", "sub"
_JOIN_KEY = "source_id"


class Rule(NamedTuple):
    kind: str
    why: str


class GateRefused(km.KnowledgeRefusedError):
    """A stored model has a field this gate has no rule for, or an answer object holds a hidden name or value."""

    def __init__(self, message_id: str = MSG_REFUSED) -> None:
        self.message_id = message_id
        super().__init__(message_id)


ITEM_RULES: dict[str, Rule] = {
    "item_id": Rule(_ID, "built_from_data"),
    "kind": Rule(_TEXT, "builder_set_may_copy_data"),
    "subject": Rule(_TEXT, "free text"),
    "scope": Rule(_MAP, "data_keys_values_join_key_stays"),
    "effective_from": Rule(_DATE, "from_data_column"),
    "effective_to": Rule(_DATE, "from_data_column"),
    "grain": Rule(_SUB, "column names"),
    "additivity": Rule(_TEXT, "free_text_reason"),
    "authority": Rule(_APP, "app_assigned_fixed_list"),
    "owner": Rule(_APP, "app_assigned_fixed_list"),
    "trust_level": Rule(_APP, "app_assigned_fixed_list"),
    "source": Rule(_SUB, "file_names_references"),
    "provenance": Rule(_PROV, "hash_over_identity_content"),
    "version": Rule(_APP, "store_assigned"),
    "traceable": Rule(_APP, "app_flag"),
    "admin_conflict": Rule(_APP, "app_flag"),
    "usable": Rule(_APP, "app_flag"),
    "unusable_reason": Rule(_TEXT, "free text"),
    "content": Rule(_MAP, "row_data_text_schema"),
    "content_sha256": Rule(_HASH, "hash_recomputed_after_cleaning"),
}
SOURCE_RULES: dict[str, Rule] = {
    "kind": Rule(_TEXT, "builder_set_may_copy_data"),
    "locator": Rule(_TEXT, "may_name_file_or_field"),
    "file": Rule(_TEXT, "file_name_may_hold_name"),
    "pack_id": Rule(_TEXT, "free text"),
    "pack_version": Rule(_TEXT, "free text"),
    "edit_id": Rule(_TEXT, "free text"),
    "draft_id": Rule(_TEXT, "free text"),
    "hidden_refs": Rule(_LIST, "references_may_carry_name"),
}
PROVENANCE_RULES: dict[str, Rule] = {
    "item_sha256": Rule(_PROV, "hash_recomputed_after_cleaning"),
    "inputs": Rule(_SUB, "named_input_hashes"),
    "hash_source": Rule(_APP, "app_label"),
    "formula_hash": Rule(_APP, "app_computed_hash"),
    "dialect": Rule(_APP, "app_set"),
    "sqlglot_version": Rule(_APP, "app_set"),
}
INPUT_RULES: dict[str, Rule] = {
    "name": Rule(_TEXT, "may_name_file_or_field"),
    "sha256": Rule(_APP, "app_computed_hash"),
    "hash_source": Rule(_APP, "app_label"),
}
GRAIN_RULES: dict[str, Rule] = {
    "keys": Rule(_LIST, "column names"),
    "time_grain": Rule(_TEXT, "free text"),
}
_TABLES: tuple[tuple[type[BaseModel], dict[str, Rule]], ...] = (
    (km.KnowledgeItem, ITEM_RULES),
    (km.ItemSource, SOURCE_RULES),
    (km.Provenance, PROVENANCE_RULES),
    (km.InputHash, INPUT_RULES),
    (km.Grain, GRAIN_RULES),
)


def _require_rules() -> None:
    """Fail closed: every model field has a rule and every rule names a model field."""
    for model, rules in _TABLES:
        if set(model.model_fields) != set(rules):
            raise GateRefused(MSG_REFUSED)


class _Cleaner:
    def __init__(self, hidden_names: Collection[str], record: Mapping[str, Any] | None) -> None:
        self.hidden = frozenset(sensitive.hidden_key(n) for n in hidden_names if str(n).strip())
        self.names = tuple(str(n) for n in hidden_names if str(n).strip())
        self.record = record
        self.emptied = False  # set when a text was nothing but a hidden value (it was removed completely)
        self.marker = get_message(MSG_MARKER) if record is not None and record.get("digests") else ""

    def has_value(self, text: str) -> bool:
        return self.record is not None and sensitive.contains_hidden_value(text, self.record)

    def redact(self, text: str) -> str | None:
        """Text with hidden names replaced by the placeholder and a hidden value cut out (the gap shows the neutral marker).

        None when nothing of the text is left after the cut: the entry is removed."""
        if self.record is not None and self.has_value(text):
            cut = sensitive.cut_hidden_values(text, self.record, self.marker)
            if cut == text or not any(ch.isalnum() for ch in cut.replace(self.marker, "")):
                self.emptied = True
                return None
            text = cut
        return km.redact_hidden(text, self.names) if self.names else text

    def text(self, value: str | None, *, required: bool) -> str | None:
        if value is None:
            return None
        cleaned = self.redact(value)
        if cleaned is None:
            return "" if required else None
        return cleaned

    def items(self, values: Sequence[str]) -> list[str]:
        out: list[str] = []
        for value in values:
            if sensitive.hidden_key(value.strip()) in self.hidden:
                continue
            cleaned = self.redact(value)
            if cleaned is not None:
                out.append(cleaned)
        return out

    def mapping(
        self, value: Mapping[Any, Any], *, about: str | None = None, describing_top: bool = True, keep_about_text: bool = False
    ) -> dict[Any, Any]:
        return sensitive.strip_hidden_names(
            value, self.names, self.redact, about=about, describing_top=describing_top, keep_about_text=keep_about_text
        )

    def date(self, value: _dt.date | None) -> _dt.date | None:
        return None if value is not None and self.has_value(value.isoformat()) else value


def _required(model: type[BaseModel], field: str) -> bool:
    return model.model_fields[field].is_required()


def _clean_grain(grain: km.Grain, cleaner: _Cleaner) -> km.Grain:
    return grain.model_copy(update={
        "keys": cleaner.items(grain.keys),
        "time_grain": cleaner.text(grain.time_grain, required=False),
    })


def _clean_source(source: km.ItemSource | None, cleaner: _Cleaner) -> km.ItemSource | None:
    if source is None:
        return None
    update: dict[str, Any] = {}
    for field, rule in SOURCE_RULES.items():
        value = getattr(source, field)
        if rule.kind == _TEXT:
            update[field] = cleaner.text(value, required=_required(km.ItemSource, field))
        elif rule.kind == _LIST:
            update[field] = cleaner.items(value)
    return source.model_copy(update=update)


def _clean_inputs(inputs: Sequence[km.InputHash], cleaner: _Cleaner) -> list[km.InputHash]:
    return [h.model_copy(update={"name": cleaner.text(h.name, required=True)}) for h in inputs]


def _content_hash(item: km.KnowledgeItem) -> str:
    """Same document as `knowledge_model.build_item`: the hash ignores id, source and dates."""
    return km.item_sha256({
        "kind": item.kind, "subject": item.subject, "scope": item.scope, "grain": item.grain.model_dump(mode="json"),
        "additivity": item.additivity, "authority": item.authority, "owner": item.owner, "trust_level": item.trust_level,
        "content": item.content,
    })


def _provenance(item: km.KnowledgeItem) -> km.Provenance | None:
    old = item.provenance
    if old is None:
        return None
    identity = {
        "item_id": item.item_id,
        "source": item.source.model_dump(mode="json") if item.source else None,
        "effective_from": item.effective_from.isoformat() if item.effective_from else None,
        "effective_to": item.effective_to.isoformat() if item.effective_to else None,
        "content_sha256": item.content_sha256,
    }
    fresh = km.build_provenance(
        identity, [(h.name, h.sha256, h.hash_source) for h in old.inputs], old.formula_hash, old.dialect, old.sqlglot_version
    )
    return old.model_copy(update={"item_sha256": fresh.item_sha256})


def _has_text(value: Any) -> bool:
    """True when a non-empty string is left anywhere in `value`."""
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, Mapping):
        return any(_has_text(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(_has_text(v) for v in value)
    return False


def _is_hash(value: str | None) -> bool:
    length = int(get_engine_setting("item_gate", "hash_hex_length"))
    return value is not None and len(value) == length and set(value) <= frozenset("0123456789abcdef")


def _check_app_formats(item: km.KnowledgeItem, cleaner: _Cleaner) -> None:
    """APP fields of a stored item come from the item builder, but an item can be handed in ready-made (A3): they are checked by
    FORMAT and refused (never cleaned, never copied on trust) when they do not look like what the app writes."""
    if item.content_sha256 and not _is_hash(item.content_sha256):
        raise GateRefused(MSG_REFUSED)
    prov = item.provenance
    if prov is None:
        return
    labels = frozenset(str(x) for x in get_engine_setting("item_gate", "hash_source_labels"))
    dialects = frozenset(str(x) for x in get_engine_setting("item_gate", "dialects"))
    version = re.compile(str(get_engine_setting("item_gate", "version_pattern")))
    ok = (
        _is_hash(prov.item_sha256)
        and (prov.formula_hash is None or _is_hash(prov.formula_hash))
        and (prov.dialect is None or prov.dialect in dialects)
        and (
            prov.sqlglot_version is None
            or (version.fullmatch(prov.sqlglot_version) is not None and not cleaner.has_value(prov.sqlglot_version))
        )
        and (prov.hash_source is None or prov.hash_source in labels)
        and all(_is_hash(h.sha256) and (h.hash_source is None or h.hash_source in labels) for h in prov.inputs)
    )
    if not ok:
        raise GateRefused(MSG_REFUSED)


def _empty_value(model: type[BaseModel], field: str, rule: Rule) -> Any:
    """Empty form of one model field, driven by its gate rule and the model's own default so a field added later is emptied
    automatically and a non-empty default fails closed with GateRefused."""
    info = model.model_fields[field]
    if rule.kind == _SUB:
        if model is km.KnowledgeItem and field == "grain":
            return _empty_model(km.Grain, GRAIN_RULES)
        if model is km.Provenance and field == "inputs":
            return []
    if not info.is_required():
        default = info.get_default(call_default_factory=True)
        if default in (None, "", [], {}, ()) or (rule.kind == _APP and default is False):
            return default
        raise GateRefused(MSG_REFUSED)
    if rule.kind in (_TEXT, _ID, _HASH, _PROV):
        return ""
    if rule.kind == _LIST:
        return []
    if rule.kind == _MAP:
        return {}
    if rule.kind == _DATE:
        return None
    raise GateRefused(MSG_REFUSED)


def _empty_model(model: type[BaseModel], rules: Mapping[str, Rule], keep: Mapping[str, Any] | None = None) -> Any:
    kept = keep or {}
    values = {field: kept[field] if field in kept else _empty_value(model, field, rule) for field, rule in rules.items()}
    return model(**values)


def _refused_item(item: km.KnowledgeItem, source_id: str, ordinal: int, cleaner: _Cleaner) -> km.KnowledgeItem:
    """Allow-list for a refused data item (Rule 2b / MSG-PRV-01): keep only what the app itself sets and needs
    (source_id in scope, position id, usable=False, unusable_reason=MSG-PRV-01, source.kind, version, required fixed-enum /
    invariant app fields authority/owner/traceable, and recomputed hashes). Every other field gets its empty form from
    ITEM_RULES, SOURCE_RULES, PROVENANCE_RULES and GRAIN_RULES (and INPUT_RULES via an empty inputs list)."""
    scope = {_JOIN_KEY: item.scope[_JOIN_KEY]} if _JOIN_KEY in item.scope else {}
    keep_source: dict[str, Any] = {"kind": cleaner.text(item.source.kind, required=True)} if item.source is not None else {}
    if item.source is not None and item.source.kind in km.STRUCTURE_SOURCE_KINDS and item.source.file == source_id:
        keep_source["file"] = source_id  # the owning SQL source id (app-set), so the refused item is still replaced by its source
    source = _empty_model(km.ItemSource, SOURCE_RULES, keep_source) if item.source is not None else None
    provenance = _empty_model(km.Provenance, PROVENANCE_RULES) if item.provenance is not None else None
    keep: dict[str, Any] = {
        "item_id": f"{source_id}-h{ordinal}",
        "scope": scope,
        "usable": False,
        "unusable_reason": MSG_REFUSED,
        "source": source,
        "provenance": provenance,
        "version": item.version,
        "authority": item.authority,
        "owner": item.owner,
        "traceable": item.traceable,
    }
    cleaned: km.KnowledgeItem = _empty_model(km.KnowledgeItem, ITEM_RULES, keep)
    cleaned = cleaned.model_copy(update={"content_sha256": _content_hash(cleaned)})
    return cleaned.model_copy(update={"provenance": _provenance(cleaned)})


def _gate_one(item: km.KnowledgeItem, source_id: str, ordinal: int, cleaner: _Cleaner,
              columns: Mapping[str, Sequence[str]]) -> km.KnowledgeItem:
    _check_app_formats(item, cleaner)
    field_names = [*item.grain.keys, *(name for path, names in columns.items()
                                      if path in {"from_cols", "to_cols", "edge.from_cols", "edge.to_cols"}
                                      for name in names)]
    excluded = frozenset(tuple(path.split(".")) for path, names in columns.items()
                         if path in {"from_cols", "to_cols", "edge.from_cols", "edge.to_cols"} and names)
    if sensitive.has_hidden_table_form(item.content, item.scope, cleaner.names, field_names, excluded):
        raise GateRefused(MSG_REFUSED)
    about = sensitive.about_hidden_field(item.content, item.scope, cleaner.names)
    keep_text = sensitive.is_definition_source(item.source)
    # Rule 2b decided EITHER here OR already by the split step (`knowledge_refresh._split_ready_items` strips the content's own
    # name entry and marks the item `usable=False, unusable_reason=MSG-PRV-01`, so `about` can no longer be seen here; fix19e B1).
    # An item that arrives refused with MSG-PRV-01 is emptied by the same allow-list helper (fix19f).
    refused_before = not item.usable and item.unusable_reason == MSG_REFUSED
    if (about is not None and not keep_text) or refused_before:
        return _refused_item(item, source_id, ordinal, cleaner)
    cleaned_id = cleaner.redact(item.item_id)
    scope_rest = {k: v for k, v in item.scope.items() if k != _JOIN_KEY}
    scope = cleaner.mapping(scope_rest, describing_top=False, keep_about_text=keep_text)
    if _JOIN_KEY in item.scope:
        scope = {_JOIN_KEY: item.scope[_JOIN_KEY], **scope}
    update: dict[str, Any] = {
        "item_id": item.item_id if cleaned_id == item.item_id else f"{source_id}-h{ordinal}",
        "kind": cleaner.text(item.kind, required=True),
        "subject": cleaner.text(item.subject, required=True),
        "scope": scope,
        "effective_from": cleaner.date(item.effective_from),
        "effective_to": cleaner.date(item.effective_to),
        "grain": _clean_grain(item.grain, cleaner),
        "additivity": cleaner.text(item.additivity, required=False),
        "source": _clean_source(item.source, cleaner),
        "unusable_reason": cleaner.text(item.unusable_reason, required=False),
    }
    cleaner.emptied = False
    update["content"] = cleaner.mapping(item.content, about=about, keep_about_text=keep_text)
    for path, names in columns.items():
        if path not in {"from_cols", "to_cols", "edge.from_cols", "edge.to_cols"}:
            continue
        target = update["content"]
        parts = path.split(".")
        for part in parts[:-1]:
            child = target.get(part)
            if not isinstance(child, dict):
                child = {}
                target[part] = child
            target = child
        target[parts[-1]] = list(names)  # checked column labels, not data
    if cleaner.emptied and _has_text(item.content.get("text")) and not _has_text(update["content"].get("text")):
        # Nothing is left of the answer text after cleaning: the item is marked so that no answer is built from it (refused at release).
        update["usable"] = False
        update["unusable_reason"] = EMPTIED
    if item.provenance is not None:
        update["provenance"] = item.provenance.model_copy(update={"inputs": _clean_inputs(item.provenance.inputs, cleaner)})
    cleaned = item.model_copy(update=update)
    cleaned = cleaned.model_copy(update={"content_sha256": _content_hash(cleaned)})
    return cleaned.model_copy(update={"provenance": _provenance(cleaned)})


def gate_in(
    items: Sequence[km.KnowledgeItem],
    *,
    source_id: str,
    hidden_names: Collection[str],
    record: Mapping[str, Any] | None,
    column_lists: Mapping[str, Mapping[str, Sequence[str]]] | None = None,
) -> list[km.KnowledgeItem]:
    """The items as they may be stored: no hidden name or value at any level (see the module docstring). `column_lists`: per
    item id, content lists that the caller has proven to be columns of their own tables, none of them hidden there; they stay
    (a name that is hidden only as a column of another table is a field name here). `column_lists` also carries exact metadata
    paths proven by the caller; only those paths are omitted from row-shape detection. Values still use the common cleaner."""
    _require_rules()
    cleaner = _Cleaner(hidden_names, record)
    proven = column_lists or {}
    return [_gate_one(item, source_id, n, cleaner, proven.get(item.item_id, {}))
            for n, item in enumerate(items, start=1)]


def gate_in_mark(
    text: str | None,
    *,
    hidden_names: Collection[str],
    record: Mapping[str, Any] | None,
    prefix: str,
    hasher: Callable[[str, str], str],
    no_key_label: str,
) -> str | None:
    """A cursor or watermark: kept when it is an exact mark hash, or holds no hidden name or value; else replaced by `prefix` + its hash."""
    if text is None or sensitive.is_hashed_mark(text, prefix, no_key_label):
        return text
    cleaner = _Cleaner(hidden_names, record)
    if cleaner.redact(text) == text:
        return text
    return hasher(prefix, text)


def gate_out(
    text: str,
    evidence_ids: Sequence[str],
    hist_label: str | None,
    *,
    records: Sequence[Mapping[str, Any]],
) -> None:
    """Refuse (GateRefused) when any part of the answer object holds a hidden value (names are masked by the caller)."""
    for part in (text, *evidence_ids, hist_label or ""):
        if any(sensitive.contains_hidden_value(part, record) for record in records):
            raise GateRefused(MSG_REFUSED)
