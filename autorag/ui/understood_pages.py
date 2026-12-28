"""run-layer L4: the routes of the page "This is what I understood". It READS the stored layer through the L1 reader
(`AdminKnowledge._build`, `knowledge_layer.current`) and derives no role, link or name of its own; the admin's words are saved
through the ways that exist (the column choice, the link choice, `knowledge_build.save_confirmations`)."""

from __future__ import annotations

import dataclasses
import functools
import hashlib
import re
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from autorag.engine import column_model
from autorag.engine import answer_model as am
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_build as kb
from autorag.engine import knowledge_layer as kl
from autorag.engine import rates
from autorag.engine import knowledge_model as km
from autorag.engine import knowledge_refresh as kref
from autorag.engine import layer_changes as lc
from autorag.engine import source_review as src_review
from autorag.engine import waiting_count
from autorag.engine import wording
from autorag.engine import pdf_library
from autorag.engine.knowledge_store import StoreRefusedError
from autorag.ui import understood_view
from autorag.ui.admin_pages import AdminContext, _types, done, guard, refused
from autorag.ui.server import _text

PATH = "/admin/understood"
_CHANGED, _REFUSED = "UI-LINKS-CHANGED", "UI-COLUMNS-REFUSED"
_NAME_REFUSED = "UI-UNDERSTOOD-NAME-REFUSED"
_NONE_TICKED = "UI-UNDERSTOOD-NONE-TICKED"
_CAUSES = ("sums", "links", "dates", "tables", "kind")  # money first
_NAMED = ("both", "declared", "name")  # what `generated_measures.role_basis` calls a reading the column name carries


def _limit(service: Any) -> int:
    return int(service.engine_setting("understood", "open_cards"))


def _readable(service: Any) -> Any:
    """A name as a person reads it: the settings' short forms written out ("tax amt" -> "tax amount"), whole words only."""
    pairs = [str(p).casefold().split(":", 1) for p in service.engine_setting("understood", "readable_words") or () if ":" in str(p)]

    def readable(name: str) -> str:
        for short, full in pairs:
            name = re.sub(rf"(?<![\w]){re.escape(short)}(?![\w])", lambda _m, full=full: full, name, flags=re.IGNORECASE)
        return name

    return readable


def collect(knowledge: Any, principal: str, learner: Any = None) -> dict[str, Any] | None:
    """Everything the page shows; None = nothing built."""
    store = knowledge.store
    generation = store.active_generation()
    if generation is None:
        return None
    try:
        build = knowledge._build()  # noqa: SLF001 - the one reader of the stored layer
    except ValueError:
        return None
    if build is None:
        return None
    snapshot = kb.read_structure(store, generation, knowledge.source_id)
    hidden = kb.read_hidden_names(store, generation)
    visible = kb.allowed_tables(snapshot, hidden)
    proposals = {p.subject: p for p in gm.list_proposals(build)}
    with store.reader_for(generation) as reader:
        items = reader.read_items()
    decisions = {(c.kind, c.subject): c for c in kb.confirmations_from_items(items)}
    paths = {f"{am.physical_name(snapshot.dialect, t.schema_name, t.name)}.{c.name}":
             f"{t.schema_name}.{t.name}{kref.COLUMN_PATH_SEPARATOR}{c.name}" for t in snapshot.tables for c in t.columns}
    entries: dict[str, Any] = {}
    protected: dict[str, str] = {}  # column id -> its name, or "" when this admin may not see it (the columns page's rule)
    for e in (*build.entries, *build.layer):
        if e.table not in visible or e.kind == gm.VALUE or (e.column and src_review.redacted(e.column, hidden)):
            continue
        if e.kind == gm.COLUMN:
            p = proposals.get(e.id)
            if p is None or p.kind == gm.P_FEW_VALUES:
                seen = knowledge._may_see(principal, paths.get(e.id, ""))  # noqa: SLF001
                if p is None or not seen:
                    protected[e.id] = e.column if seen else ""
        entries[e.id] = e
    tables = [e for e in entries.values() if e.kind == gm.TABLE]
    unique = {am.physical_name(snapshot.dialect, t.schema_name, t.name) for t in snapshot.tables if t.row_count and any(
        c.distinct_count == t.row_count and c.fill_rate == 1 for c in t.columns)}  # measured: one row is one thing
    asked_columns = knowledge.columns(principal)["tables"]
    whole = gm.Settings.read(knowledge._svc).integer_discount_types  # noqa: SLF001
    measured: dict[str, set[str]] = {"flags": set(), "ids": set()}  # column ids: a true/false mark; a number that only names
    for t in snapshot.tables:
        for c in t.columns:
            key = f"{am.physical_name(snapshot.dialect, t.schema_name, t.name)}.{c.name}"
            if c.share_of_one and gm.base_type(c.type_name) in whole:
                measured["flags"].add(key)
            if t.row_count and c.distinct_count == t.row_count and c.fill_rate == 1 and gm.base_type(c.type_name) in whole:
                measured["ids"].add(key)
    measured["ids"] |= {f"{s.child}.{s.child_column}" for s in build.link_states}
    words = gm.Settings.read(knowledge._svc)  # noqa: SLF001
    judged: dict[str, Any] = {}  # table -> the one table judgement (`table_judgment.judge`)
    growing: set[str] = set()  # column ids whose numbers only ever grow: adding them up over time would be wrong
    mixed: set[str] = set()  # tables that name a currency or a unit
    for t in snapshot.tables:
        name = am.physical_name(snapshot.dialect, t.schema_name, t.name)
        judged[name] = t.table_judgment
        growing |= {f"{name}.{c}" for x in t.table_judgment.get("conflicts", ()) if x.get("code") == "cumulative_candidate"
                    for c in x.get("columns", ())}
        if gm._mixed(t, words):  # noqa: SLF001
            mixed.add(name)
    message = knowledge._svc.get_message  # noqa: SLF001
    for subject in growing & entries.keys():
        if entries[subject].state not in (kl.CONFIRMED, kl.REJECTED):
            entries[subject] = dataclasses.replace(entries[subject], state=kl.DOUBTFUL, evidence=message(
                "LAYER-EV-GROWING", column=entries[subject].column))
    when = lambda raw: pdf_library.date_time_text(raw, message) if raw else ""  # noqa: E731
    data: dict[str, Any] = {
        "documents": [e for e in build.layer if e.kind == gm.DOCUMENT], "when": when,
        # words for a yes/no side or a status value ("column=value"): only of a column this admin may see
        "values": [e for e in build.layer if e.kind == gm.VALUE and e.id.partition("=")[0] in entries
                   and e.id.partition("=")[0] not in protected],
        "generation": generation, "entries": entries, "protected": protected, "proposals": proposals, "unique": unique,
        "judged": judged, "growing": growing, "mixed": mixed,
        **measured, "columns": dict(asked_columns),  # the Confirm data page's own list, for its fold of possibly personal columns
        "new_columns": _new_columns(knowledge, principal, store, generation, snapshot, hidden, paths),
        "decisions": decisions, "tables": tables,
        # columns with a figure the catalogue still refuses without a Yes (the smallest or largest value, say)
        "waits": {f"{s.table}.{s.column}" for s in build.generated if s.state == gm.WAITING},
        "states": {f"link:{s.child}.{s.child_column}>{s.parent}.{s.parent_column}": s for s in build.link_states},
        "links": sum(e.kind == gm.LINK and e.state != kl.REJECTED and not e.unlikely for e in entries.values()),
        "figures": sum(e.kind == gm.FIGURE and e.state != kl.REJECTED for e in entries.values()),
        "limit": _limit(knowledge._svc), "readable": _readable(knowledge._svc),  # noqa: SLF001
        "one": functools.partial(wording.one, **dict(zip(("endings", "irregular"), wording.words(knowledge._svc))))}  # noqa: SLF001
    data["meanings"] = learner.status() if learner is not None else None  # L3: how far the local model is
    data["asked"] = waiting_count.read(store)  # count31: the questions that waited for a Yes, per column
    data["rules_only"] = column_model.by_rules_only(knowledge.source_id, knowledge._svc)  # noqa: SLF001
    data["finds"] = _finds(knowledge, data, hidden, visible)
    data["suggested"] = _suggested(data)
    data["doubts"] = _doubts(data)
    for doubt in data["doubts"]:
        doubt["questions"] = waiting_count.of(data["asked"], [i["subject"] for i in doubt.get("items", (doubt,))])
    data["doubts"].sort(key=lambda d: -d["questions"])  # stable: among equals the order of `_ordered` stays
    seen = lambda subject: knowledge._may_see(principal, paths.get(subject, ""))  # noqa: E731, SLF001
    data["taken"] = _taken(data, hidden, seen)
    data["new"] = _new(data, lc.new_since(items, hidden), visible)
    asked = {i["subject"] for d in data["doubts"] for i in d.get("items", (d,))}
    counted = [e for e in entries.values() if e.id not in protected and e.role != gm.R_PERSONAL and not e.unlikely]
    data["sure"] = sum(e.kind != gm.FIGURE and e.state in (kl.SURE, kl.CONFIRMED) and e.id not in asked for e in counted)
    data["waiting"] = sum(e.kind != gm.FIGURE and e.state == kl.DOUBTFUL and e.id not in asked for e in counted)
    data["learned"] = any(kl.AI in (e.meaning_from, e.row_from) or any(n[1] in (kl.AI, kl.LEARNED) for n in e.names)
                          for e in entries.values())
    return data


def _new_columns(knowledge: Any, principal: str, store: Any, generation: int, snapshot: Any, hidden: Any,
                 paths: dict[str, str]) -> dict[str, tuple[str, str]]:
    """column id -> (table, column) of what an update found and the page may name although it has no entry yet: a column the
    "Confirm data" page offers to this admin by name anyway, or one this admin may see. Never a secret or personal one."""
    review = src_review.read_reviews(store, generation).get(knowledge.source_id) or {}
    offered = set(review.get(src_review.NEW_KEY) or ()) & set(src_review.on_page(review, hidden)[0])
    out = {}
    for t in snapshot.tables:
        for c in t.columns:
            ident = am.physical_name(snapshot.dialect, t.schema_name, t.name) + "." + c.name
            if c.sensitive or src_review.redacted(c.name, hidden):
                continue
            if src_review.path_of(t, c) in offered or knowledge._may_see(principal, paths.get(ident, "")):  # noqa: SLF001
                out[ident] = (t.name, c.name)
    return out


_DECIDED = (gm.Q_MEASURE, am.Q_LINK, kl.Q_ROW, kl.Q_MEANING, am.Q_NAME, am.Q_TIME)


def _taken(data: dict[str, Any], hidden: Any, seen: Any) -> list[dict[str, Any]]:
    """Every decision of the admin that can be taken back. A name is shown only under the rules of the page: not on the hide
    list, and a column that is not listed only to an admin who may see it."""
    links = {s.subject: data["entries"].get(ident) for ident, s in data["states"].items()}
    out = []
    for (kind, subject), c in sorted(data["decisions"].items()):
        if kind not in _DECIDED or c.choice == gm.WITHDRAWN or getattr(c, "by", "") == column_model.BY_AI:  # in "finds"  # "taken back" is not read at all
            continue
        ident = subject.split("|", 1)[0] if kind == am.Q_NAME else subject
        entry = links.get(subject) if kind == am.Q_LINK else data["entries"].get(ident)
        if kind == am.Q_TIME:
            entry = next((t for t in data["tables"] if t.table == subject), None)
        table, _, column = (entry.table, "", entry.column) if entry is not None else ident.rpartition(".")
        listed = ident in data["proposals"] and ident not in data["protected"]  # a kept-hidden column is in no entry
        if (entry is None or ident in data["protected"]) and not (kind == gm.Q_MEASURE and (listed or seen(ident))):
            continue
        if src_review.redacted(column or table, hidden) or (c.name and km.redact_hidden(c.name, hidden) != c.name):
            continue
        out.append({"kind": kind, "subject": subject, "choice": c.choice, "text": c.column if kind == am.Q_TIME else c.name,
                    "table": table, "column": column, "to": entry.to if kind == am.Q_LINK else ""})
    return out


def _new(data: dict[str, Any], found: list[dict[str, Any]], visible: Any) -> list[dict[str, Any]]:
    """The entries of `layer_changes.new_since` the page lists anyway; a column that is gone is told by its table alone."""
    out = []
    for one in found:
        if one["why"] == lc.PROTECTED:
            table = one["table"]
            if table in visible:
                out.append({**one, "table": table, "column": ""})
            continue
        entry = data["entries"].get(one["id"])
        if one["why"] == lc.GONE:
            table = one["id"].rpartition(".")[0]
            if table in visible:
                out.append({**one, "id": "", "table": table, "column": ""})
        elif entry is not None and one["id"] not in data["protected"] and entry.role != gm.R_PERSONAL:
            out.append({**one, "table": entry.table, "column": entry.column})
        elif entry is None and one["why"] == lc.NEW and one["id"] in data.get("new_columns", {}) \
                and one["id"].rpartition(".")[0] in visible:
            table, column = data["new_columns"][one["id"]]
            out.append({**one, "table": table, "column": column})
    return out


def _finds(knowledge: Any, data: Mapping[str, Any], hidden: Any, visible: Any) -> list[dict[str, Any]]:
    """The model's finds the admin has not looked at, one row per table and state (listed only, or closed by the app)."""
    rows: dict[tuple[str, str], dict[str, Any]] = {}
    for subject, item in sorted(column_model.found(knowledge.source_id).items()):
        state, table, column = item.get("state"), item.get("table"), item.get("column")
        if state not in (column_model.SUGGESTED, column_model.CLOSED) or table not in visible \
                or src_review.redacted(column, hidden):
            continue
        held = data["decisions"].get((gm.Q_MEASURE, subject))
        if held is not None and held.choice != gm.WITHDRAWN and (state, held.by) != (column_model.CLOSED, column_model.BY_AI):
            continue  # the admin has said something else about it since
        row = rows.setdefault((table, state), {"table": table, "state": state, "columns": [], "subjects": []})
        row["columns"].append(column)
        row["subjects"].append(subject)
    return list(rows.values())


def _suggested(data: Mapping[str, Any]) -> list[dict[str, str]]:
    """Every word the AI suggests and nobody has answered yet, with exactly what it means: a rate (its whole definition), a
    figure, a date, a table. Nothing of a protected column or of persons."""
    out = []
    for e in data["entries"].values():
        if e.id in data["protected"] or e.role == gm.R_PERSONAL:
            continue
        means = e.meaning if e.kind == gm.RATE else f"{e.table}.{e.column}: {e.meaning}" if e.column else \
            f"{e.table}: {e.meaning}"
        out += [{"subject": e.id, "word": word, "means": means}
                for word, origin, state in e.names if origin in (kl.AI, kl.LEARNED) and state == kl.DOUBTFUL]
    for e in data.get("values", ()):
        means = f"{e.table}.{e.column} = {e.id.partition('=')[2]}"  # the condition the card will show
        out += [{"subject": e.id, "word": word, "means": means}
                for word, origin, state in e.names if origin == kl.AI and state == kl.DOUBTFUL]
    return sorted(out, key=lambda row: (not row["subject"].startswith(rates.PREFIX), row["means"], row["word"]))


def answer_words(knowledge: Any, admin: str, fields: Mapping[str, str]) -> str:
    """One Yes for the ticked words, a No for the unticked ones; only for what was shown and is still suggested."""
    data = collect(knowledge, admin)
    if data is None:
        return _CHANGED
    open_now = {(row["subject"], row["word"]) for row in data["suggested"]}
    records = []
    for key, subject in fields.items():
        word = fields.get("w_" + key[2:], "")
        if key.startswith("s_") and (subject, word) in open_now:
            choice = kl.NAME_USE if fields.get("t_" + key[2:]) == "1" else kl.NAME_REJECT
            records.append(kl.name_decision(subject, word, choice, by=admin))
    return _save(knowledge, records) if records else _CHANGED


def look_at(knowledge: Any, admin: str, table: str, state: str, choice: str) -> str:
    """The one button of a table's row. Closed by the AI: "open" takes the decision back, "keep" makes it the admin's.
    Listed only: "close" hides the columns, "keep" drops them from the list."""
    data = collect(knowledge, admin)
    row = next((r for r in data["finds"] if (r["table"], r["state"]) == (table, state)), None) if data else None
    allowed = {column_model.CLOSED: ("open", "keep"), column_model.SUGGESTED: ("close", "keep")}
    if row is None or choice not in allowed[state]:
        return _CHANGED
    for subject in row["subjects"]:
        if choice == "open":  # closed first, then taken back: never more open in between
            try:
                knowledge.close_column(subject)
                outcome = _save(knowledge, [am.Confirmation(gm.Q_MEASURE, subject, gm.TAKEN, by=admin)])
            except StoreRefusedError as exc:
                outcome = exc.message_id
            after = column_model.OPENED
        elif choice == "close" or state == column_model.CLOSED:
            outcome = knowledge.choose(subject, gm.HIDDEN, by=admin, name="", words=(), time_column="")
            after = column_model.DISMISSED
        else:
            outcome, after = "saved", column_model.DISMISSED
        if outcome != "saved":
            return outcome
        column_model.note(knowledge.source_id, subject, state=after)
    return "saved"


def take_back(knowledge: Any, admin: str, kind: str, subject: str, generation: str) -> str:
    """Back to the automatic state: the decision is stored as taken back (nothing is deleted); a column the admin had opened
    is closed FIRST, so it is never more open in between."""
    data = collect(knowledge, admin)
    if data is None or generation != str(data["generation"]):
        return _CHANGED
    if not any((d["kind"], d["subject"]) == (kind, subject) for d in data["taken"]):
        return _CHANGED
    try:
        if kind == gm.Q_MEASURE:
            knowledge.close_column(subject)
    except StoreRefusedError as exc:
        return exc.message_id
    record = am.Confirmation(kind, subject, gm.TAKEN, by=admin)
    return _save(knowledge, [record])


def _doubts(data: dict[str, Any]) -> list[dict[str, Any]]:
    """The open questions, from the stored states only, grouped by cause. `yes` / `no`: the change that answer makes."""
    out: list[dict[str, Any]] = []

    def add(cause: str, e: Any, yes: Any, no: Any, **more: Any) -> None:
        out.append({"key": f"{cause}|{e.id}", "cause": cause, "subject": e.id, "yes": yes, "no": no, **more})

    for e in data["entries"].values():
        if e.kind in (gm.COLUMN, gm.PRODUCT):
            p = data["proposals"].get(e.id)
            if p is None or e.id in data["protected"] or e.role == gm.R_PERSONAL or e.state in (kl.CONFIRMED, kl.REJECTED):
                continue
            adding = next((c for op, c in ((gm.OP_SUM, gm.SUM), (gm.OP_LAST, gm.LAST))
                           if op in (*e.click, *e.needs_yes) and c in p.allowed), "")
            if adding and e.id in data["flags"]:
                continue  # a true/false column is never a sum question
            if adding:
                add("sums", e, {"choice": adding}, {"choice": gm.USE if gm.USE in p.allowed else gm.HIDDEN}, adding=adding,
                    click=(gm.OP_SUM if adding == gm.SUM else gm.OP_LAST) in e.click)
            elif e.kind == gm.COLUMN and e.state == kl.DOUBTFUL and e.role == gm.R_DATE:
                add("dates", e, None, None)
            elif e.kind == gm.COLUMN and e.state == kl.DOUBTFUL:
                use = next((c for c in (p.proposal, gm.USE, gm.AVG) if c in p.allowed and c != gm.HIDDEN), "")
                used = bool(e.ready or e.click)  # used in answers already: nothing to decide, unless a figure of it waits
                if use and (not used or e.id in data["waits"]):
                    add("kind", e, {"choice": use}, {"choice": gm.HIDDEN}, in_use=used)
        elif (e.kind == gm.LINK and e.state == kl.DOUBTFUL and not e.unlikely and e.id in data["states"]
              and data["states"][e.id].state != am.L_UNCONFIRMED):  # in use already: "Perhaps" on the card
            state = data["states"][e.id]
            add("links", e, {"choice": am.ACCEPT} if understood_view.may_accept(state) else None, {"choice": am.REJECT},
                )
        elif e.kind == gm.TABLE and e.state == kl.DOUBTFUL and e.table not in data["unique"]:
            add("tables", e, {"row": e.row} if e.row else None, None)
    return _ordered(data, _per_table(data, out))


def _mark(entry: Any, choice: str) -> str:
    """What the admin was shown of one item: a different column, choice or structure since then = another mark."""
    return hashlib.sha256("\n".join((entry.id, choice, entry.fingerprint)).encode()).hexdigest()[:16]


def _per_table(data: dict[str, Any], doubts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One proposal per table: the figures whose column name says what they are (one Yes, single points under "Change").
    A doubtful figure - nothing says what it holds, or its numbers only ever grow - stays a question of its own. Price times
    quantity joins that Yes, named in the sentence, when nothing else about its columns is open."""
    out: list[dict[str, Any]] = []
    groups: dict[str, dict[str, Any]] = {}

    def named(d: dict[str, Any]) -> bool:
        e = data["entries"][d["subject"]]
        return d["cause"] == "sums" and e.kind == gm.COLUMN and e.id not in data["growing"] \
            and (e.role == gm.R_STOCK or e.basis in _NAMED)

    alone = {d["subject"] for d in doubts if not named(d) and not d.get("in_use")}  # open points of their own

    def joins(d: dict[str, Any]) -> bool:
        e = data["entries"][d["subject"]]
        if d["cause"] != "sums" or e.kind != gm.PRODUCT or e.table in data["mixed"]:  # several currencies: asked by itself
            return False
        return not {f"{e.table}.{c}" for c, _ in e.parts} & (alone | data["growing"])

    for d in sorted(doubts, key=lambda d: data["entries"][d["subject"]].kind == gm.PRODUCT):  # the product is said last
        e = data["entries"][d["subject"]]
        if not (named(d) or joins(d)):
            out.append(d)
            continue
        group = groups.get(e.table)
        if group is None:
            table = next(t for t in data["tables"] if t.table == e.table)
            group = groups[e.table] = {"key": f"sums|{e.table}", "cause": "sums", "subject": table.id, "items": []}
            out.append(group)
        group["items"].append({**d, "mark": _mark(e, d["yes"]["choice"]), "name_only": e.basis == "name"})
    return out


def _ordered(data: dict[str, Any], doubts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """First what blocks the most: the figures that rest on it and the links that need it."""
    entries = data["entries"].values()
    links = [e for e in entries if e.kind == gm.LINK and not e.unlikely]
    figures = [e for e in entries if e.kind == gm.FIGURE]

    def weight(d: dict[str, Any]) -> int:
        subjects = {i["subject"] for i in d.get("items", (d,))}
        found = sum(bool(subjects.intersection(f.depends_on)) for f in figures)
        first = data["entries"][d["subject"]]
        if d["cause"] == "links":
            found += sum(f.table in (first.table, first.to.rsplit(".", 1)[0]) for f in figures)
        tables = {data["entries"][s].table for s in subjects}
        return found + sum(l.table in tables or l.to.rsplit(".", 1)[0] in tables for l in links)

    return sorted(doubts, key=lambda d: (-weight(d), _CAUSES.index(d["cause"])))


def _link(knowledge: Any, state: Any, choice: str) -> str:
    if choice == am.ACCEPT and not state.can_accept:  # already in use: the Yes of "Accept all recommended"
        if state.state != am.L_UNCONFIRMED:
            return _CHANGED
        return _save(knowledge, [am.Confirmation(am.Q_LINK, state.subject, choice)])
    return knowledge.choose_link(km.sha256_hex(state.subject), choice, str(knowledge.store.active_generation()))


def _column(knowledge: Any, data: dict[str, Any], subject: str, choice: str, admin: str) -> str:
    """The columns page's own save; what the admin said before (name, words, date) stays."""
    old = data["decisions"].get((gm.Q_MEASURE, subject))
    return knowledge.choose(subject, choice, by=admin, name=old.name if old else "", words=old.words if old else (),
                            time_column=old.time_column if old else "")


def open_names(knowledge: Any, admin: str, subject: str) -> str:
    """The Yes of one table's name card (`gm.P_NAMES`), saved as on the Confirm data page. Nothing else can be sent here."""
    data = collect(knowledge, admin)
    found = next((e["proposal"] for entries in (data or {}).get("columns", {}).values() for e in entries
                  if e["proposal"].subject == subject and e["proposal"].kind == gm.P_NAMES), None)
    return _CHANGED if found is None else _column(knowledge, data, subject, gm.USE, admin)


def _save(knowledge: Any, records: list[Any]) -> str:
    try:
        if records:
            kb.save_confirmations(knowledge.store, records)
    except StoreRefusedError as exc:
        return exc.message_id
    return "saved"


def answer(knowledge: Any, admin: str, key: str, choice: str, generation: str) -> str:
    """Yes or No on one question of the page: "saved" or why nothing was stored."""
    data = collect(knowledge, admin)
    if data is None or generation != str(data["generation"]):
        return _CHANGED
    doubt = next((d for d in data["doubts"] if d["key"] == key and "items" not in d), None)
    what = doubt.get(choice) if doubt is not None and choice in ("yes", "no") else None
    if what is None:
        return _CHANGED
    subject = doubt["subject"]
    if doubt["cause"] == "links":
        return _link(knowledge, data["states"][subject], what["choice"])
    if doubt["cause"] == "tables":
        return _save(knowledge, [am.Confirmation(kl.Q_ROW, subject, "set", name=what["row"], by=admin)])
    return _column(knowledge, data, subject, what["choice"], admin)


def answer_sums(knowledge: Any, admin: str, fields: dict[str, str]) -> str:
    """"Yes to all ticked" or "None of these" on one table. It counts only for what was shown: an item that is new or other
    since the page was opened is left open and said ("saved+new")."""
    data = collect(knowledge, admin)
    choice = fields.get("choice", "")
    if data is None or choice not in ("yes", "none"):
        return _CHANGED
    group = next((d for d in data["doubts"] if d["key"] == fields.get("key") and "items" in d), None)
    now = {i["subject"]: i for i in group["items"]} if group is not None else {}
    shown = {fields[k]: (fields.get("m_" + k[2:], ""), fields.get("t_" + k[2:]) == "1")
             for k in fields if k.startswith("s_")}
    same = {s for s, (mark, _) in shown.items() if s in now and now[s]["mark"] == mark}
    if not same:
        return _CHANGED
    chosen = [(s, now[s]["yes" if choice == "yes" else "no"]["choice"]) for s in shown
              if s in same and (choice == "none" or shown[s][1])]
    if not chosen:
        return _NONE_TICKED
    for subject, what in chosen:
        outcome = _column(knowledge, data, subject, what, admin)
        if outcome != "saved":
            return outcome
    return "saved" if same == set(shown) == set(now) else "saved+new"


def change(knowledge: Any, admin: str, subject: str, fields: dict[str, str], learner: Any = None) -> str:
    """One change form of the page: only what differs from what was shown is stored."""
    data = collect(knowledge, admin)
    entry = data["entries"].get(subject) if data is not None else None
    if entry is None or fields.get("generation") != str(data["generation"]) or subject in data["protected"]:
        return _CHANGED
    if entry.kind == gm.LINK:
        state, choice = data["states"].get(subject), fields.get("choice", "")
        if state is None or choice not in (am.ACCEPT, am.REJECT):
            return _CHANGED
        return _link(knowledge, state, choice)
    records: list[Any] = []
    for kind, field, origin, shown in ((kl.Q_MEANING, "meaning", entry.meaning_from, entry.meaning),
                                       (kl.Q_ROW, "row", entry.row_from, entry.row)):
        if field in fields and fields[field].strip() != understood_view.said(origin, shown):
            records.append(am.Confirmation(kind, subject, "set", name=fields[field].strip(), by=admin))
    if "names" in fields:
        old = {w.casefold(): w for w in understood_view.words(entry)}
        new = {w.strip().casefold(): w.strip() for w in fields["names"].split(",") if w.strip()}
        gone = [w for k, w in old.items() if k not in new]
        added = [w for k, w in new.items() if k not in old]
        if learner is None:
            records += [kl.name_decision(subject, w, kl.NAME_REJECT, by=admin) for w in gone]
            records += [kl.name_decision(subject, w, kl.NAME_USE, by=admin) for w in added]
        else:  # the layer's own checks: a condition, a value or another entry's name is no name
            for word in gone:
                learner.reject_name(subject, word, by=admin)
            if not all([learner.add_name(subject, word, by=admin) for word in added]):
                return _NAME_REFUSED
    choice, date = fields.get("choice", ""), fields.get("date", "")
    if date and entry.kind == gm.TABLE:
        dates = {e.column for e in data["entries"].values()
                 if e.kind == gm.COLUMN and e.table == entry.table and e.role == gm.R_DATE}
        if date not in dates:
            return _REFUSED
        records.append(am.Confirmation(am.Q_TIME, entry.table, "set", table=entry.table, column=date, by=admin))
    if choice:  # the rules of the columns page decide what is allowed; refused = nothing at all is stored
        proposal = data["proposals"].get(subject)
        if proposal is None or choice not in (*proposal.allowed, gm.HIDDEN):
            return _REFUSED
        outcome = _column(knowledge, data, subject, choice, admin)
        if outcome != "saved":
            return outcome
    return _save(knowledge, records)


def register(app: FastAPI, ctx: AdminContext) -> None:
    def learner() -> Any:
        return getattr(app.state, "layer_learner", None)  # only with a local model

    def body(request: Request, principal: str) -> str:
        data = collect(ctx.knowledge, principal, learner()) if ctx.knowledge is not None else None
        query = request.query_params
        if data is not None:
            data["types"] = _types(ctx)
            call = getattr(app.state, "meanings_call", None)
            data["pairs"] = call("pairs", principal) if call is not None else None
        return understood_view.page(data, lambda key, **values: _text(ctx.config, key, **values),
                                    request.cookies.get("csrf", ""), open_id=query.get("open", ""),
                                    saved=query.get("saved") == "1", learn=query.get("learn") == "1",
                                    newer=query.get("new") == "1", took=query.get("taken") == "1")

    @app.get(PATH)
    async def understood(request: Request) -> Response:
        checked = await guard(ctx, request, post=False)
        if isinstance(checked, Response):
            return checked
        principal, token, _ = checked
        result = ctx.page(await run_in_threadpool(body, request, principal), 200)
        ctx.keep_session(result, token)
        return result

    async def post(request: Request, action: str, run: Any, back: str) -> Response:
        checked = await guard(ctx, request, post=True)
        if isinstance(checked, Response):
            return checked
        admin, token, data = checked
        if ctx.knowledge is None:
            return refused(ctx, request, token, "UI-ADMIN-NO-DATA", 409)
        outcome = await run_in_threadpool(run, admin, data)
        if outcome == "saved+new":
            outcome, back = "saved", back + "&new=1"
        if outcome != "saved":
            return refused(ctx, request, token, "UI-ADMIN-DATA-CHANGED" if outcome.startswith("MSG-") else outcome, 409)
        ctx.auth.audit_admin_action(admin, action, data.get("subject") or data.get("key") or str(ctx.knowledge.source_id))
        return done(ctx, token, back)

    @app.post(PATH + "/answer")
    async def understood_answer(request: Request) -> Response:
        return await post(request, "understood_answer", lambda admin, data: answer(
            ctx.knowledge, admin, data.get("key", ""), data.get("choice", ""), data.get("generation", "")), PATH + "?saved=1")

    @app.post(PATH + "/ai-columns")
    async def understood_ai_columns(request: Request) -> Response:
        return await post(request, "understood_ai_columns", lambda admin, data: look_at(
            ctx.knowledge, admin, data.get("table", ""), data.get("state", ""), data.get("choice", "")), PATH + "?saved=1")

    @app.post(PATH + "/names")
    async def understood_names(request: Request) -> Response:
        return await post(request, "understood_names", lambda admin, data: open_names(
            ctx.knowledge, admin, data.get("subject", "")), PATH + "?saved=1")

    @app.post(PATH + "/sums")
    async def understood_sums(request: Request) -> Response:
        return await post(request, "understood_sums", lambda admin, data: answer_sums(ctx.knowledge, admin, data),
                          PATH + "?saved=1")

    @app.post(PATH + "/words")
    async def understood_words(request: Request) -> Response:
        return await post(request, "understood_words", lambda admin, data: answer_words(ctx.knowledge, admin, data),
                          PATH + "?saved=1")

    @app.post(PATH + "/change")
    async def understood_change(request: Request) -> Response:
        return await post(request, "understood_change", lambda admin, data: change(
            ctx.knowledge, admin, data.get("subject", ""), data, learner()), PATH + "?saved=1")

    @app.post(PATH + "/take-back")
    async def understood_take_back(request: Request) -> Response:
        return await post(request, "understood_take_back", lambda admin, data: take_back(
            ctx.knowledge, admin, data.get("kind", ""), data.get("subject", ""), data.get("generation", "")), PATH + "?saved=1&taken=1")

    def meaning(name: str, *args: Any) -> str:
        call = getattr(app.state, "meanings_call", None)
        return (call(name, *args) if call is not None else None) or "MEAN-GONE"

    @app.post(PATH + "/pair")
    async def understood_pair(request: Request) -> Response:
        return await post(request, "understood_pair", lambda admin, data: meaning(
            "decide_pair", admin, data.get("key", ""), data.get("choice", ""), data.get("wording", "")), PATH + "?saved=1")

    @app.post(PATH + "/share")
    async def understood_share(request: Request) -> Response:
        return await post(request, "understood_share", lambda admin, data: meaning(
            "share", admin, int(data["key"]) if data.get("key", "").isdigit() else 0), PATH + "?saved=1")

    @app.post(PATH + "/unpublish")
    async def understood_unpublish(request: Request) -> Response:
        return await post(request, "understood_unpublish", lambda admin, data: meaning(
            "unpublish", admin, int(data["key"]) if data.get("key", "").isdigit() else 0), PATH + "?saved=1")

    @app.post(PATH + "/learn")
    async def understood_learn(request: Request) -> Response:
        found = learner()

        def start(_admin: str, _data: Any) -> str:
            if found is not None:
                found.learn_now()
            return "saved"

        return await post(request, "understood_learn", start, PATH + ("?saved=1" if found is not None else "?learn=1"))

    @app.post(PATH + "/pause")
    async def understood_pause(request: Request) -> Response:
        found = learner()

        def stop(_admin: str, _data: Any) -> str:
            if found is not None:
                found.pause()
            return "saved"

        return await post(request, "understood_pause", stop, PATH + "?saved=1")
