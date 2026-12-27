"""ONE admin review item per SQL source (WO-APP5 point 2): what the build could not prove, with a proposed answer.

The build publishes the per-source classification the G5 gate needs (g5-step2 structure capture). Two things the code may be
unable to prove are collected here, per source, into ONE proposal (`source_reviews.json` in the generation):
  * columns the scan could not decide (`why` = too_few_values / not_checked) whose type is a number or a date: proposed `public`
    (a text column is never proposed: it stays out of answers);
  * pack fields without a proof whose ranked column proposal exists: proposed binding = the first proposal.
Unconfirmed: those columns stay `unchecked` and those fields unbound, so a question that needs them is refused with MSG-KNW-04
(nearest kit text: "... nobody has confirmed it. Ask your admin to confirm it."). Never a made-up row, never a loosened gate: the
G5 classification row and its hashes are not touched; a confirmed tag only replaces `unchecked`, never a proven tag.
Confirming (`confirm`) publishes the active generation again with ONE admin item (owner "admin") holding the accepted proposal:
it takes effect without a build (new generation = new answer model) and survives every rebuild (admin items are carried).
"""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from autorag.engine import answer_model as am
from autorag.engine import discovery
from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_refresh as kref
from autorag.engine import metric_guards as mg
from autorag.engine.config import ConfigService
from autorag.engine.knowledge_store import KnowledgeStore, PublishResult

REVIEW_FILE = "source_reviews.json"
KIND = "source_review"
MSG_UNCONFIRMED = "MSG-KNW-04"  # {subject}
MSG_NO_REVIEW = "MSG-KNW-01"  # nearest kit text: no saved fact (here: no proposal to confirm)
_PROPOSABLE = frozenset({"too_few_values", "not_checked"})
NEW_KEY = "new_columns"  # review entry: columns an update found; unusable until the admin confirms them


class ReviewMissing(LookupError):
    """There is no proposal for this source in the active generation (nothing to confirm)."""


def path_of(table: discovery.TableInfo, column: discovery.ColumnInfo) -> str:
    return f"{table.schema_name}.{table.name}{kref.COLUMN_PATH_SEPARATOR}{column.name}"


def column_rows(store: KnowledgeStore, generation: int, source_id: str) -> dict[str, Mapping[str, str]]:
    """The per-column result (tag and why) the G5 classification stored for one source; none = {} (all unchecked)."""
    name = kref._SOURCE_CLASSIFICATIONS_NAME  # noqa: SLF001 - the one stored classification file
    if not (store.gen_dir(generation) / name).exists():
        return {}
    with store.reader_for(generation) as reader:
        rows = json.loads(reader.read_file(name).decode("utf-8"))
    row = rows.get(source_id) if isinstance(rows, Mapping) else None
    columns = row.get("columns") if isinstance(row, Mapping) else None
    return {str(k): v for k, v in columns.items() if isinstance(v, Mapping)} if isinstance(columns, Mapping) else {}


def proposed_columns(rows: Mapping[str, Mapping[str, str]], snapshot: discovery.Snapshot, config_service: ConfigService) -> dict[str, str]:
    """Undecided number columns (the measure types of metric_guards) and date columns (the model's `time_types` setting)."""
    dates = am._Settings.read(config_service).time_types  # noqa: SLF001 - the one date-type setting of the answer model
    out = {}
    for t in snapshot.tables:
        for c in t.columns:
            row = rows.get(path_of(t, c)) or {}
            fits = mg.is_numeric_type(c.type_name) or mg._base_type(str(c.type_name or "")) in dates  # noqa: SLF001
            if row.get("tag") == kref.TAG_UNCHECKED and row.get("why") in _PROPOSABLE and fits:
                out[path_of(t, c)] = kref.TAG_PUBLIC
    return out


def classes(store: KnowledgeStore, generation: int, source_id: str, snapshot: discovery.Snapshot,
            accepted: Mapping[str, str] | None = None, new: Collection[str] = ()) -> dict[tuple[str, str, str], str]:
    """(schema, table, column) -> tag for the answer model: the G5 tags (`read_column_tags`), where `unchecked` is replaced by an
    accepted tag of the admin's review. A column missing from the classification is `unchecked`. A column in `new` (found by an
    update) is `unchecked` whatever its tag until the admin accepted it: nothing new is answered by itself."""
    tags = kref.read_column_tags(store, generation, source_id)
    chosen = accepted or {}
    out = {}
    for t in snapshot.tables:
        for c in t.columns:
            tag = tags.get(path_of(t, c), kref.TAG_UNCHECKED)
            path = path_of(t, c)
            if path in new and path not in chosen:
                tag = kref.TAG_UNCHECKED
            out[(t.schema_name, t.name, c.name)] = chosen.get(path, tag) if tag == kref.TAG_UNCHECKED else tag
    return out


DOUBTFUL_KEY = "doubtful"  # review entry: proposed bindings the one button never accepts


def build_review(source_id: str, columns: Mapping[str, str], records: Sequence[am.AdminRecord]) -> dict[str, Any]:
    bindings = {r.subject: r.choices[0] for r in records if r.kind == am.Q_BINDING and r.reason == am.R_NO_PROOF and r.choices}
    review: dict[str, Any] = {"source_id": source_id, "columns": dict(sorted(columns.items())), "bindings": dict(sorted(bindings.items()))}
    review["fingerprint"] = km.sha256_hex(km.canonical_json(review))
    return review


def _signed(review: Mapping[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in review.items() if k != "fingerprint"}
    out["fingerprint"] = km.sha256_hex(km.canonical_json(out))
    return out


def with_doubts(review: Mapping[str, Any], doubtful: Collection[str]) -> dict[str, Any]:
    """The review with the bindings named that lack evidence; unchanged when there is none."""
    found = sorted(set(doubtful) & set(review.get("bindings") or {}))
    if not found:
        return dict(review)
    return _signed({**review, DOUBTFUL_KEY: sorted({*found, *(review.get(DOUBTFUL_KEY) or ())})})


def mark_new_columns(raw: bytes, source_id: str, previous: discovery.Snapshot, current: discovery.Snapshot, *,
                     rows: Mapping[str, Mapping[str, str]] | None = None, config_service: ConfigService | None = None) -> bytes:
    """The review file with the columns `current` has and `previous` did not (also those of a new table) listed under `NEW_KEY`
    (names only) and, when their classification `rows` are given, offered for confirmation in the same step. Entries no longer
    in the data are dropped. Unchanged bytes when nothing is new."""
    reviews = json.loads(raw.decode("utf-8"))
    if not isinstance(reviews, dict):
        return raw
    old = {path_of(t, c) for t in previous.tables for c in t.columns}
    present = {path_of(t, c) for t in current.tables for c in t.columns}
    found = present - old
    held = reviews.get(source_id)
    if not isinstance(held, Mapping) and not found:
        return raw
    review = dict(held) if isinstance(held, Mapping) else {"source_id": source_id, "columns": {}, "bindings": {}}
    listed = set(review.get(NEW_KEY) or ())
    wanted = sorted((listed | found) & present)
    listed_new: dict[str, str] = {}
    if rows is not None and config_service is not None:
        proposed = proposed_columns(rows, current, config_service)
        listed_new = {p: kref.TAG_PUBLIC for p in wanted if p in proposed or (rows.get(p) or {}).get("tag") == kref.TAG_PUBLIC}
    if wanted == sorted(listed) and set(listed_new) <= set(review.get("columns") or {}):
        return raw
    review[NEW_KEY] = wanted
    review["columns"] = dict(sorted({**dict(review.get("columns") or {}), **listed_new}.items()))
    reviews[source_id] = _signed(review)
    return json.dumps(reviews, sort_keys=True, ensure_ascii=False).encode("utf-8")


def merged_review(review: Mapping[str, Any], columns: Mapping[str, str], bindings: Mapping[str, str]) -> dict[str, Any]:
    """The review with more proposals; what it already held stays (the admin's confirm replaces the whole accepted item)."""
    out = dict(review)
    out["columns"] = dict(sorted({**dict(review.get("columns") or {}), **columns}.items()))
    out["bindings"] = dict(sorted({**dict(review.get("bindings") or {}), **bindings}.items()))
    return _signed(out)


def pending_new(review: Mapping[str, Any], accepted_review: Mapping[str, Any], hidden_names: Collection[str]) -> int:
    """How many new columns the "Confirm data" page offers that are not accepted yet."""
    columns, _ = on_page(review, hidden_names)
    done = accepted_review.get("columns") or {}
    return sum(1 for path in review.get(NEW_KEY) or () if path in columns and path not in done)


def read_reviews(store: KnowledgeStore, generation: int) -> dict[str, dict[str, Any]]:
    if not (store.gen_dir(generation) / REVIEW_FILE).exists():
        return {}
    with store.reader_for(generation) as reader:
        loaded = json.loads(reader.read_file(REVIEW_FILE).decode("utf-8"))
    return {str(k): dict(v) for k, v in loaded.items() if isinstance(v, Mapping)} if isinstance(loaded, Mapping) else {}


def _item_id(source_id: str) -> str:
    return f"admin-review-{km.sha256_hex(source_id)[:16]}"


def accepted(items: Sequence[km.KnowledgeItem], source_id: str) -> dict[str, Any]:
    """The review the admin confirmed for this source (carried across builds), or {}."""
    for item in items:
        if item.kind == KIND and item.owner == "admin" and item.item_id == _item_id(source_id):
            return dict(item.content)
    return {}


def confirmations(accepted_review: Mapping[str, Any]) -> tuple[am.Confirmation, ...]:
    out = []
    for field, place in (accepted_review.get("bindings") or {}).items():
        table, _, column = str(place).rpartition(".")
        if table and column:
            out.append(am.Confirmation(am.Q_BINDING, str(field), table=table, column=column))
    return tuple(out)


def pending_fields(review: Mapping[str, Any], accepted_review: Mapping[str, Any]) -> frozenset[str]:
    """Pack fields the proposal names whose proposed binding the admin has not accepted (yet)."""
    done = accepted_review.get("bindings") or {}
    return frozenset(f for f, place in (review.get("bindings") or {}).items() if done.get(f) != place)


def pending_places(review: Mapping[str, Any], accepted_review: Mapping[str, Any]) -> dict[str, str]:
    """`pending_fields` with the proposed place of each ("table.column", the table as plans spell it). (n10 point H, from app-join)"""
    waiting = pending_fields(review, accepted_review)
    return {str(f): str(place) for f, place in (review.get("bindings") or {}).items() if f in waiting}


def review_item(review: Mapping[str, Any]) -> km.KnowledgeItem:
    source_id = str(review["source_id"])
    return km.build_item(item_id=_item_id(source_id), kind=KIND, subject=source_id, scope={KIND: source_id}, effective_from=None,
                         effective_to=None, grain=km.Grain(), additivity=None, authority="verified_admin", owner="admin",
                         trust_level=None, source=km.ItemSource(kind="admin", locator=KIND), inputs=(), content=dict(review))


def redacted(name: str, hidden_names: Collection[str]) -> bool:
    """Whether a column or table name is on the hide list (THE rule of `on_page`)."""
    return km.normalize_hidden_name(name) in {km.normalize_hidden_name(str(n)) for n in hidden_names}


def on_page(review: Mapping[str, Any], hidden_names: Collection[str]) -> tuple[dict[str, str], dict[str, str]]:
    """(columns, bindings) of a proposal that the "Confirm data" page shows: an entry that names a hidden table, column or field
    is left out. The same rule decides what `confirm` accepts: nobody confirms what he can not see."""
    hidden = {km.normalize_hidden_name(str(n)) for n in hidden_names}

    def shown(*names: str) -> bool:
        return not any(km.normalize_hidden_name(part) in hidden for name in names for part in re.split(r"[./]", str(name)) if part)

    columns = {str(path): str(tag) for path, tag in sorted((review.get("columns") or {}).items()) if shown(path)}
    bindings = {str(f): str(place) for f, place in sorted((review.get("bindings") or {}).items()) if shown(f, place)}
    return columns, bindings


def confirm(store: KnowledgeStore, source_id: str, *, expected_fingerprint: str | None = None,
            also: Collection[str] = ()) -> PublishResult:
    """THE admin call: accept the proposal of `source_id` in the active generation, as far as the page shows it (`on_page`); a
    column or binding it does not show stays undecided. `expected_fingerprint` (what the admin saw) must still match. Publishes the active generation again (files kept); refused with MSG-SEC-13 if another generation became active
    meanwhile (nothing lost)."""
    from autorag.engine import knowledge_build as kb  # late import: the build module imports this one

    generation = store.active_generation()
    review = read_reviews(store, generation).get(source_id) if generation is not None else None
    if not review or (expected_fingerprint is not None and review.get("fingerprint") != expected_fingerprint):
        raise ReviewMissing(source_id)
    columns, bindings = on_page(review, kb.read_hidden_names(store, generation))
    with store.reader_for(generation) as reader:
        before = accepted(reader.read_items(), source_id).get("bindings") or {}
    doubtful = set(review.get(DOUBTFUL_KEY) or ()) - set(also) - set(before)  # one by one, never with the rest
    bindings = {f: place for f, place in bindings.items() if f not in doubtful}
    return kb.republish(store, generation, add_items=[review_item({**review, "columns": columns, "bindings": bindings})])
