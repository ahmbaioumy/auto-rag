"""run-layer L6: what an update found changed, and what that means for what was confirmed.

One item per changed column, made inside the update's ONE publish from the old and the new structure:
  content = {"on": day, "why": type | meaning | date | unique | gone | new,
             "open": its figures wait whenever no decision of the admin stands on it (also again after one is taken back),
             "stale": [[decision kind, subject]] confirmed choices that are not used until the admin confirms them again}
Nothing confirmed is deleted. `hold` withholds the stale ones from the answer model; a new decision of the admin closes them
(`resolve`). An update without a change writes no item.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import replace
from typing import Any

from autorag.engine import answer_model as am
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_model as km

KIND = "layer_change"
SUMMARY_FILE = "layer_summary.json"
TYPE, MEANING, DATE, UNIQUE, GONE, NEW = "type", "meaning", "date", "unique", "gone", "new"
PROTECTED = "protected"
_NEUTRAL = PROTECTED + ":"  # subject of the one entry per table that stands for its protected columns, without any name
_HARD = (TYPE, MEANING, DATE, GONE)


def _columns(snapshot: Any) -> dict[str, tuple[str, Any, Any]]:
    """ "table.column" -> (table as plans spell it, table, column)."""
    out = {}
    for t in snapshot.tables:
        plan = am.physical_name(snapshot.dialect, t.schema_name, t.name)
        for c in t.columns:
            out[f"{plan}.{c.name}"] = (plan, t, c)
    return out


def _never_repeats(table: Any, column: Any) -> bool:
    declared = column.name in table.primary_key and len(table.primary_key) == 1 \
        or any(tuple(u) == (column.name,) for u in table.unique_keys)
    return declared or (bool(table.row_count) and column.distinct_count == table.row_count)


def _parts(decision: Any) -> tuple[str, ...]:
    """The columns a figure decision is about ("orders.price*quantity" = two)."""
    table, _, rest = decision.subject.rpartition(".")
    return tuple(f"{table}.{part}" for part in rest.split("*"))


def detect(previous: Any, current: Any, decisions: Sequence[Any], before: Any) -> dict[str, dict[str, Any]]:
    """column id -> {"why", "open", "stale"} of this update. `before`: the answer model of the old version (links, usual dates)."""
    old, new = _columns(previous), _columns(current)
    why: dict[str, str] = {}
    for place, (_plan, table, column) in old.items():
        if place not in new:
            why[place] = GONE
            continue
        _p, now_table, now = new[place]
        if gm.base_type(column.type_name) != gm.base_type(now.type_name):
            why[place] = TYPE
        elif (column.comment or "") != (now.comment or ""):
            why[place] = MEANING
        elif _never_repeats(table, column) and not _never_repeats(now_table, now):
            why[place] = UNIQUE
    entries = tuple(before.entries) if before is not None else ()
    links = tuple(before.link_states) if before is not None else ()
    dates = {f"{t.name}.{t.time_column}" for t in before.model.tables if t.time_column} if before is not None else set()
    lost_dates = {p for p, w in why.items() if w in _HARD and (p in dates or any(e.id == p and e.role == gm.R_DATE
                                                                               for e in entries))}

    stale: dict[str, list[list[str]]] = {}

    def withhold(place: str, decision: Any) -> None:
        stale.setdefault(place, []).append([decision.kind, decision.subject])
        why.setdefault(place, DATE)

    for d in decisions:
        if d.kind == gm.Q_MEASURE and d.choice not in ("", gm.HIDDEN, gm.WITHDRAWN, gm.WAITS):  # "keep hidden" always holds
            table = d.subject.rpartition(".")[0]
            hard = [p for p in _parts(d) if why.get(p) in _HARD]
            if hard:
                withhold(hard[0], d)
            elif d.time_column and f"{table}.{d.time_column}" in lost_dates:
                withhold(_parts(d)[0], d)
        elif d.kind == am.Q_TIME and why.get(f"{d.subject}.{d.column}") in _HARD:
            withhold(f"{d.subject}.{d.column}", d)
        elif d.kind == am.Q_LINK and d.choice == am.ACCEPT:
            state = next((s for s in links if s.subject == d.subject), None)
            ends = () if state is None else (f"{state.child}.{state.child_column}", f"{state.parent}.{state.parent_column}")
            hit = next((p for p in ends if p in why), None)
            if hit is not None:
                withhold(hit, d)
    # the usual date of a table changed or vanished: its sums would silently move to another date
    for place in lost_dates & dates:
        table = place.rpartition(".")[0]
        for e in entries:
            if e.kind == gm.COLUMN and e.table == table and e.id in new and {gm.OP_SUM, gm.OP_LAST} & {o for o, _ in e.operations}:
                why.setdefault(e.id, DATE)

    out = {place: {"why": w, "open": place in new and w in (TYPE, MEANING, DATE), "stale": stale.get(place, [])}
           for place, w in why.items()}
    out.update({place: {"why": NEW, "open": False, "stale": []} for place in new if place not in old})
    return out


def _item(subject: str, content: Mapping[str, Any]) -> km.KnowledgeItem:
    return km.build_item(item_id=f"layer-change-{km.sha256_hex(subject)[:16]}", kind=KIND, subject=subject, scope={KIND: subject},
                         effective_from=None, effective_to=None, grain=km.Grain(), additivity=None, authority="model_draft",
                         owner="system", trust_level=None, source=km.ItemSource(kind="layer", locator=subject), inputs=(),
                         content=dict(content))


def apply(items: Sequence[km.KnowledgeItem], previous: Any, current: Any, decisions: Sequence[Any], before: Any,
          day: str) -> tuple[list[km.KnowledgeItem], dict[str, int]]:
    """(the items with the change items of this update, the three numbers of the admin's sentence)."""
    found = detect(previous, current, decisions, before)
    held = {i.subject: i for i in items if i.kind == KIND}
    present = _columns(current)
    made = {}
    for place, change in found.items():
        earlier = dict(held[place].content) if place in held else {}
        stale = sorted({tuple(s) for s in (*(earlier.get("stale") or ()), *change["stale"])})
        made[place] = _item(place, {"on": day, "why": change["why"], "stale": [list(s) for s in stale],
                                    "open": place in present and (change["open"] or bool(earlier.get("open")))})
    out = [made.pop(i.subject, i) if i.kind == KIND else i for i in items]
    out.extend(made.values())

    def plan(snapshot: Any) -> set[str]:
        return {am.physical_name(snapshot.dialect, t.schema_name, t.name) for t in snapshot.tables}

    figures = {e.id for e in (before.entries if before is not None else ()) if {gm.OP_SUM, gm.OP_AVG, gm.OP_LAST}
               & {o for o, _ in e.operations}}
    tables = {present[p][0] if p in present else p.rpartition(".")[0] for p in found} | (plan(previous) ^ plan(current))
    waiting = {p for p, c in found.items() if c["stale"] or (c["open"] and p in figures)}
    summary = {"tables": len(tables), "new": sum(c["why"] == NEW for c in found.values()), "waiting": len(waiting)}
    return out, summary


def of(items: Sequence[km.KnowledgeItem]) -> dict[str, dict[str, Any]]:
    """column id -> content of every change that was recorded."""
    return {i.subject: dict(i.content) for i in items if i.kind == KIND and i.owner == "system"}


def hold(confirmations: Sequence[Any], items: Sequence[km.KnowledgeItem]) -> tuple[Any, ...]:
    """The confirmations the answers may use: the stale ones are left out, and a changed column without a standing decision
    counts as "not confirmed and not to be used by itself" (`gm.WAITS`, a decision made up here, never stored). Taking a
    decision back after a change therefore leads to waiting again, never to more than before the decision."""
    changes = of(items)
    stale = {tuple(s) for c in changes.values() for s in c.get("stale") or ()}
    stale |= {(c.kind, c.subject) for c in confirmations if (c.kind, km.sha256_hex(c.subject)) in stale}
    waiting = {place for place, c in changes.items() if c.get("open")}
    out = [replace(c, choice=gm.WAITS)
           if c.kind == gm.Q_MEASURE and c.choice == gm.WITHDRAWN and waiting.intersection(_parts(c)) else c
           for c in confirmations if (c.kind, c.subject) not in stale or c.choice == gm.HIDDEN]
    decided = {c.subject for c in out if c.kind == gm.Q_MEASURE and c.choice != ""}
    out.extend(am.Confirmation(gm.Q_MEASURE, place, gm.WAITS) for place in sorted(waiting - decided))
    return tuple(out)


def resolve(items: Sequence[km.KnowledgeItem], decided: Sequence[Any]) -> list[km.KnowledgeItem]:
    """The change items whose stale choices the admin's new decisions replace, updated."""
    made = {(d.kind, d.subject) for d in decided}
    made |= {(kind, km.sha256_hex(subject)) for kind, subject in made}
    out = []
    for item in items:
        if item.kind != KIND:
            continue
        content = dict(item.content)
        content["stale"] = [s for s in content.get("stale") or () if tuple(s) not in made]
        if content != dict(item.content):
            out.append(_item(item.subject, content))
    return out


def neutral(items: Sequence[km.KnowledgeItem], snapshots: Sequence[Any], hidden: Collection[str],
            decisions: Sequence[Any]) -> list[km.KnowledgeItem]:
    """The items as they may be STORED: a protected column (secret by name, personal by its values, or kept hidden) has no
    entry under its name. All of a table are one entry that counts them; its choices wait under digests of their subjects.
    A named entry an earlier update made is folded in as soon as its column is protected."""
    names = tuple(str(n) for n in hidden)
    sensitive = {f"{plan}.{c.name}" for snapshot in snapshots for plan, _t, c in _columns(snapshot).values() if c.sensitive}
    sensitive |= {f"{table}.{column}" for table, column in am.kept_hidden_columns(decisions)}

    def told(text: str) -> bool:
        return not names or km.redact_hidden(text, names) == text

    def protected(place: str) -> bool:
        table, _, column = place.rpartition(".")
        return place in sensitive or not told(column) or not told(table)

    named = [i for i in items if i.kind == KIND and i.owner == "system" and not i.subject.startswith(_NEUTRAL)
             and protected(i.subject)]
    if not named:
        return list(items)
    folded = {i.item_id for i in named}
    held = {i.subject: dict(i.content) for i in items if i.kind == KIND and i.subject.startswith(_NEUTRAL)}
    made: dict[str, dict[str, Any]] = {}
    for item in named:
        table = item.subject.rpartition(".")[0]
        subject = _NEUTRAL + (table if told(table) else "")
        earlier = made.get(subject) or held.get(subject) or {"on": "", "digests": [], "stale": []}
        stale = {tuple(s) for s in earlier.get("stale") or ()}
        stale |= {(kind, km.sha256_hex(of_)) for kind, of_ in item.content.get("stale") or ()}
        made[subject] = {"on": max(str(earlier["on"]), str(item.content.get("on", ""))), "why": PROTECTED, "open": False,
                         "digests": sorted({*earlier["digests"], km.sha256_hex(item.subject)}),
                         "stale": [list(s) for s in sorted(stale)]}
    entries = {subject: _item(subject, content) for subject, content in made.items()}
    out = [entries.pop(i.subject, i) if i.kind == KIND else i for i in items if i.item_id not in folded]
    return [*out, *entries.values()]


def new_since(items: Sequence[km.KnowledgeItem], hidden: Sequence[str] = ()) -> list[dict[str, Any]]:
    """For the layer page, list changed columns by name only when public. Hidden statuses become one count per table."""
    hidden = tuple(hidden)
    decided = {i.content.get("subject") for i in items if i.owner == "admin" and i.content.get("kind") == gm.Q_MEASURE
               and i.content.get("choice") not in ("", gm.WITHDRAWN, gm.TAKEN)}
    out = []
    protected: dict[str, list[str]] = {}
    for place, change in of(items).items():
        if change["why"] == PROTECTED:
            protected.setdefault(place[len(_NEUTRAL):], []).extend([str(change["on"])] * len(change["digests"]))
            continue
        if not (change["why"] == NEW or change.get("stale") or (change.get("open") and place not in decided)):
            continue
        if hidden and km.redact_hidden(place, hidden) != place:
            protected.setdefault(place.rpartition(".")[0], []).append(str(change["on"]))
            continue
        out.append({"id": place, "on": change["on"], "why": change["why"]})
    out.extend({"id": "", "table": table, "count": len(dates), "on": max(dates), "why": PROTECTED}
               for table, dates in protected.items())
    return sorted(sorted(out, key=lambda e: e["id"]), key=lambda e: e["on"], reverse=True)
