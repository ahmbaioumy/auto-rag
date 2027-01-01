"""The daily update of a published layer: one function, `update_layer`, for "Update now", the daily task and the app's start.

It runs the app's own Build (journalled: what did not change asks the AI nothing), compares the new copy with the copy the
layer was published from, carries the admin's answers over to the questions that mean the same, and publishes one new
generation the way the Publish button does. Anything else leaves the published layer answering as before."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import logging
import os
import shutil
import sqlite3
import uuid
from collections import Counter
from contextlib import closing
from dataclasses import dataclass, field, replace
from decimal import Decimal
from pathlib import Path
from typing import AbstractSet as Set, Any, Callable, Mapping, Sequence

from autorag.engine import build_layer as layer
from autorag.engine import build_run
from autorag.engine import private_codes
from autorag.engine import total_lines
from autorag.engine import web_package_adapter
from autorag.engine.build_contract import Question
from autorag.engine.build_journal import BuildJournal
from autorag.engine.build_questions import question_states
from autorag.engine.build_runner import ModelFailure
from autorag.engine.copy_writer import CopyWriteError
from autorag.engine.model_adapter import CancelToken
from autorag.engine.sensitive import build_policy

_LOG = logging.getLogger(__name__)

# Fixed names inside the app's data folder
BASE = "update_base.sqlite"      # the copy the published layer was made from
BASE_INFO = "update_base.json"   # which columns name a row and which one dates it
STATE = "update_state.json"
PENDING = "publish_pending"      # the baseline of a Publish under way, made the baseline once the layer is the new one
MIRROR, RETAIN = "mirror_source", "retain_history"
DELETED, KEPT = "deleted", "kept"  # the admin's two answers about rows that are gone


class UpdateStopped(Exception):
    """The update ends here; the published layer stays. `key` is a sentence of the strings file."""

    def __init__(self, result: str, key: str = "", **values: Any) -> None:
        self.result, self.key, self.values = result, key, values
        self.asked: dict[str, str] = {}  # table id -> the check value of the comparison the question is about
        super().__init__(key or result)


@dataclass(frozen=True)
class Update:
    result: str                 # published | unchanged | waiting | ready | question | stopped | failed
    key: str = ""               # sentence for the admin
    values: Mapping[str, Any] = field(default_factory=dict)
    tables_read: tuple[str, ...] = ()
    tables_changed: tuple[str, ...] = ()
    built: bool = False
    calls: int = 0


# ---- what is kept ------------------------------------------------------------------------------------------------------

def read_state(data_root: Path) -> dict[str, Any]:
    try:
        return json.loads((Path(data_root) / STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_json(path: Path, value: Any) -> None:
    partial = path.with_suffix(".part")
    partial.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    os.replace(partial, path)


def _save(data_root: Path, **values: Any) -> None:
    state = read_state(data_root)
    state.update(values)
    _write_json(Path(data_root) / STATE, state)


def remember_published(data_root: Path, svc: Any, approved: Sequence[Any], *, store_folder: str = "") -> str:
    """Called by every Publish BEFORE the layer changes: what the next update is compared with is set aside under the
    publication's revision. `keep_published` makes it the baseline; a break-off in between is repaired by
    `recover_published`. Returns the revision."""
    root, pending = Path(data_root), Path(data_root) / PENDING
    shutil.rmtree(pending, ignore_errors=True)
    pending.mkdir(parents=True)
    shutil.copyfile(build_run.file_of(root, svc, "copy_file"), pending / BASE)
    found: dict[str, Any] = {"identity": {}, "date": {}}
    for one in approved:  # one map for each group of like tables
        group, date = one.map.group, one.map.period_binding.canonical_date_column_id
        for member in group.members:
            of = {m.canonical_column_id: m.source_column_id for m in group.mappings if m.table_id == member.table_id}
            keys = [of.get(key) for key in group.identity.canonical_key_ids]
            if keys and all(keys) and group.identity.decision.state == "approved":
                found["identity"][member.table_id] = keys
            if date in of:
                found["date"][member.table_id] = of[date]
    found["confirmed"] = sorted(confirmed_things(approved))
    run_file = build_run.file_of(root, svc, "run_file")  # what the published layer was made of besides the databases
    record = json.loads(run_file.read_text(encoding="utf-8")) if run_file.is_file() else {}
    found.update({key: record[key] for key in ("files", "web", "unread") if key in record})
    _write_json(pending / BASE_INFO, found)
    still_open = _remember_answers(root, pending, svc, approved)
    revision = uuid.uuid4().hex
    # written last: without it the set is incomplete and the layer was not touched
    _write_json(pending / "revision.json", {"revision": revision, "store": store_folder, "open": still_open})
    return revision


def keep_published(data_root: Path) -> None:
    """The set-aside files become the baseline. May be broken off and run again."""
    root, pending = Path(data_root), Path(data_root) / PENDING
    try:
        meta = json.loads((pending / "revision.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    for name in (BASE, BASE_INFO, build_run.PUBLISHED):
        if (pending / name).is_file():
            os.replace(pending / name, root / name)
    state = read_state(root)
    removed = dict(state.get("removed") or {})
    for table, gone in (state.get("removing") or {}).items():
        removed[table] = removed.get(table, 0) + gone
    now = _now()
    if state.get("answer"):  # the admin approved: counted from here on
        removed, state["full"] = {}, {}
    _write_json(root / STATE, {**state, "removed": removed, "removing": {}, "answer": "", "question": None,
                               "consent": {}, "asked": {}, "status": "published", "error": None, "published_at": now,
                               "open_questions": meta["open"], "data_read_at": state.get("read_at") or now})
    shutil.rmtree(pending, ignore_errors=True)


def recover_published(data_root: Path, svc: Any) -> None:
    """After a break-off: the baseline set aside is kept if the layer in use is its revision, else dropped."""
    pending = Path(data_root) / PENDING
    if not pending.is_dir():
        return
    try:
        meta = json.loads((pending / "revision.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        shutil.rmtree(pending, ignore_errors=True)
        return
    from autorag.engine import layer_publish  # late: that module imports this one
    from autorag.engine.knowledge_store import KnowledgeStore, StoreSettings

    settings = StoreSettings.from_config(svc)
    store = KnowledgeStore(replace(settings, store_folder=meta["store"]) if meta["store"] else settings)
    record = layer_publish.served_record(store)
    if record is not None and record.get("revision") == meta["revision"]:
        keep_published(data_root)
    else:
        shutil.rmtree(pending, ignore_errors=True)


def confirmed_things(maps: Sequence[Any]) -> set[str]:
    """Everything the maps use as confirmed, one line each, by id and with what it means. An update that has a question
    open may publish only while every line of the published maps is still there exactly as it was. A "source" line is a
    column of the source a confirmed figure needs."""
    found: list[list[Any]] = []
    for approved in maps:
        group = approved.map.group
        yes = lambda decision: decision.state == "approved"  # noqa: E731
        found += [["column", c.id, c.name, c.type.kind, c.unit, c.meaning] for c in group.columns if yes(c.decision)]
        found += [["mapping", m.id, m.source_column_id, m.scale, m.offset,
                   sorted([p.source.lexical, p.target.lexical] for p in m.codes)]
                  for m in group.mappings if yes(m.decision)]
        found += [["source", m.source_column_id] for m in group.mappings if yes(m.decision)]
        found += [["member", m.table_id, str(m.period_start), str(m.period_end)] for m in group.members if yes(m.decision)]
        found += [["covered", r.member_id, r.column_id, str(r.interval_start)] for r in approved.map.coverage_rules]
        if yes(group.identity.decision):
            found.append(["key", list(group.identity.canonical_key_ids)])
        if yes(group.grain.decision):
            found.append(["line", group.grain.row_kind, list(group.grain.identity_columns), group.grain.period_column_id])
        if yes(group.correction.decision):
            found.append(["repeats", group.correction.mode, list(group.correction.order_column_ids),
                          approved.map.delivery_policy.repeat_action])
        for rule in approved.lookups:
            if yes(rule.decision):
                link = [list(rule.vias), rule.target]
                found += [["link", *link, rule.shared, t.table_id, list(t.keys)] for t in rule.targets]
                found += [["linked", *link, c.name, c.kind] for c in rule.columns]
                found += [["source", i] for t in rule.targets for i in (*t.keys, *t.value_column_ids)]
        found += [["amount", a.id, a.mode, list(a.inputs)] for a in approved.amounts if yes(a.decision)]
    return {json.dumps(line, ensure_ascii=False) for line in found}


def _remember_answers(root: Path, pending: Path, svc: Any, approved: Sequence[Any]) -> int:
    """Keeps what `build_run` restores at a later update; returns how many questions are still open."""
    journal = BuildJournal(build_run.file_of(root, svc, "journal_file"))
    asked = [Question.model_validate_json(p) for p, _s in journal.questions()]
    records, states = journal.answer_records(), question_states(_prerequisites_first(asked), journal.answers())
    held = build_run._published(root)["answers"]  # noqa: SLF001
    answers = {}
    for q in asked:
        record = records.get(q.id)
        if record is None:
            if q.id in held:
                answers[q.id] = held[q.id]
        elif q.kind == "relationship" and record["choice_id"] in ("yes", "apart") \
                or q.kind == "codes" and record["choice_id"] == "leave":
            answers[q.id] = {key: record[key] for key in ("actor_id", "choice_id", "verbatim", "confirmed_patch_hash")}
            answers[q.id]["time"] = record["time"].isoformat()
    links = {json.dumps([list(r.vias), r.target]): [c.name for c in r.columns] for m in approved for r in m.lookups}
    tables = [table for table, _name, role, _why in build_run.used_tables(root, svc) if role != "left"]
    _write_json(pending / build_run.PUBLISHED, {"answers": answers, "links": links, "tables": tables})
    return sum(states[q.id] in ("open", "waiting") for q in asked)


def _holds(root: Path, svc: Any, asked: Sequence[Question], added: Set[str], info: Mapping[str, Any],
           packages: Sequence[Any]) -> bool:
    """Whether the publish has to wait. A column a confirmed figure needs is gone: yes. A question about something new:
    no, as long as everything the published maps used as confirmed is there unchanged. In doubt it waits: a question about
    a further table of a series (new data of a confirmed thing), no record of what was published, maps that cannot be
    made."""
    held = {c.resource.id for p in packages if p.payload_kind == "TABLE" for c in p.payload.columns}
    if any(line[0] == "source" and line[1] not in held for line in map(json.loads, info.get("confirmed", ()))):
        return True
    if not asked:
        return False
    if "confirmed" not in info or any(set(c.effect.target_ids) & added for q in asked for c in q.choices):
        return True
    try:
        maps = build_run.approve_all(root, svc)[2]
    except build_run.RunError:
        return True
    now, before = confirmed_things(maps), set(info["confirmed"])
    months = {p.resource_id for p in packages if p.payload_kind == "TABLE"
              and any(c.resource.id in added for c in p.payload.columns)}
    # a further table counted into a topic changes what its figures are made of
    return not before <= now or any(line[0] == "member" and line[1] not in months
                                    for line in map(json.loads, now - before))


def answer_missing(data_root: Path, choice: str) -> bool:
    """The admin's answer to the question about vanished rows; the next update acts on it. It holds for exactly the
    comparison that was shown: source, table, old version and the rows gone."""
    state = read_state(data_root)
    if choice not in (DELETED, KEPT) or not state.get("question"):
        return False
    consent = {**(state.get("consent") or {}),
               **{table: [check, choice] for table, check in (state.get("asked") or {}).items()}}
    _save(data_root, answer=choice, consent=consent, question=None, status="answered")
    return True


def only_in_layer(data_root: Path, svc: Any) -> list[dict[str, Any]]:
    """The rows the layer holds that the source no longer has (the live way must not ask the source for them)."""
    path = Path(data_root) / BASE
    if not path.is_file():
        return []
    found = []
    with closing(sqlite3.connect(path)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='copy_retained'").fetchone():
            return []
        layout = _layout(db, "main")
        for table_id, name in db.execute("SELECT table_id,source_name FROM copy_tables").fetchall():
            columns = sorted(layout.get(table_id, {}))
            kept = dict(db.execute("SELECT row_ordinal,last_seen FROM copy_retained WHERE table_id=?", (table_id,)))
            if not kept or not columns:
                continue
            for row in db.execute(_select(layout[table_id], columns, "main") +
                                  " WHERE p0.row_ordinal IN (SELECT row_ordinal FROM copy_retained WHERE table_id=?)",
                                  (table_id,)):
                found.append({"table": name, "last_seen": kept[row[0]], "values": dict(zip(columns, row[1:]))})
    return found


def kept_count(data_root: Path) -> int:
    """How many rows the published copy holds that the source no longer has."""
    path = Path(data_root) / BASE
    if not path.is_file():
        return 0
    with closing(sqlite3.connect(path)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='copy_retained'").fetchone():
            return 0
        return int(db.execute("SELECT COUNT(*) FROM copy_retained").fetchone()[0])


def keep_published_rows(data_root: Path, copy: Path, packages: Sequence[Any], svc: Any, *, drop_kept: bool = False,
                        today: dt.date | None = None) -> int:
    """A manual Build follows the update's rule for vanished rows, with its marking; returns how many rows the new copy
    keeps. A table that is no longer part of the Build takes its kept rows with it only when the admin confirmed dropping."""
    root, copy = Path(data_root), Path(copy)
    recover_published(root, svc)
    base = root / BASE
    if not base.is_file():
        return 0
    try:
        info = json.loads((root / BASE_INFO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        info = {}
    read_at = _now()
    _changed, gone = compare_copies(base, copy, _with_declared_keys(info, packages), svc, read_state(root),
                                    today or dt.date.today(), read_at, drop_kept=drop_kept, manual=True)
    with closing(sqlite3.connect(base)) as db:
        full = dict(db.execute("SELECT table_id,rows FROM copy_tables"))
    _save(root, removing=gone, read_at=read_at, full={**full, **(read_state(root).get("full") or {})})
    with closing(sqlite3.connect(copy)) as db:
        return int(db.execute("SELECT COUNT(*) FROM copy_retained").fetchone()[0])


def record_build_question(data_root: Path, stopped: UpdateStopped, read_at: str) -> None:
    if stopped.result == "question":
        values = {"key": stopped.key, "values": dict(stopped.values)}
        _save(Path(data_root), status="question", question=values, error=values, read_at=read_at, answer="",
              asked=stopped.asked)


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


# ---- comparing two copies ------------------------------------------------------------------------------------------------

def _select(held: Mapping[str, tuple], columns: Sequence[str], schema: str) -> str:
    """One table of a copy as (row_ordinal, the columns in the order given)."""
    parts = sorted({place[0] for place in held.values()})
    alias = {name: f"p{number}" for number, name in enumerate(parts)}
    source = f"{schema}.{parts[0]} p0" + "".join(f" JOIN {schema}.{n} {alias[n]} USING(row_ordinal)" for n in parts[1:])
    chosen = ["p0.row_ordinal"] + [f"{alias[held[c][0]]}.{held[c][1]}" if c in held else "NULL" for c in columns]
    return f"SELECT {','.join(chosen)} FROM {source}"


def _value(place: str, column: str, coded: Mapping[str, tuple[str, int]]) -> str:
    """The SQL for one cell; a clear value that has to meet a one-way code is turned into its code first."""
    if column not in coded:
        return place
    kind, scale = coded[column]
    return f"as_code({place},'{kind}',{int(scale or 0)})"


def _text_of(held: Mapping[str, tuple], columns: Sequence[str], coded: Mapping[str, tuple[str, int]]) -> str:
    parts = sorted({place[0] for place in held.values()})
    alias = {name: f"p{number}" for number, name in enumerate(parts)}
    cells = (_value(f"{alias[held[c][0]]}.{held[c][1]}", c, coded) for c in columns)
    return "||'|'||".join(f"quote({cell})" for cell in cells) or "''"


def _fill(db: sqlite3.Connection, name: str, schema: str, held: Mapping[str, tuple], columns: Sequence[str],
          identity: Sequence[str], date: str | None, coded: Mapping[str, tuple[str, int]]) -> None:
    parts = sorted({place[0] for place in held.values()})
    source = f"{schema}.{parts[0]} p0" + "".join(f" JOIN {schema}.{n} p{i} USING(row_ordinal)"
                                                 for i, n in enumerate(parts) if i)
    row = _text_of(held, columns, coded)
    key = _text_of(held, identity, coded) if identity else row
    day = "NULL"
    if date in held:
        day = f"substr(p{parts.index(held[date][0])}.{held[date][1]},1,10)"
    db.execute(f"DROP TABLE IF EXISTS temp.{name}")
    db.execute(f"CREATE TEMP TABLE {name} AS SELECT p0.row_ordinal AS id,{key} AS k,{row} AS r,{day} AS day FROM {source}")
    db.execute(f"CREATE INDEX temp.{name}_k ON {name}(k)")


def _stored(db: sqlite3.Connection, schema: str) -> dict[tuple[str, str], tuple[str, int]]:
    """(table id, column id) -> (how the copy stores the column, its scale)."""
    return {(table_id, column_id): (kind, scale) for table_id, column_id, kind, scale in db.execute(
        f"SELECT table_id,column_id,storage_kind,scale FROM {schema}.copy_layout")}


def _as_code(value: Any, kind: str, scale: int) -> str | None:
    """The one-way code the copy writer would have made of this clear value."""
    if value is None:
        return None
    if kind == "scaled_integer":
        value = Decimal(value).scaleb(-scale)
    elif kind == "decimal_text":
        value = Decimal(value)
    secret = private_codes.key()
    if secret is None:
        raise private_codes.KeyMissing()
    return private_codes.code(secret, value)


def _one(db: sqlite3.Connection, sql: str, *values: Any) -> Any:
    return db.execute(sql, values).fetchone()[0]


def _named(held: Mapping[str, tuple], db: sqlite3.Connection, schema: str, table_id: str,
           names: Sequence[str]) -> list[str]:
    """Column ids for the column names the admin wrote; [] unless every one is there."""
    of = {str(n).casefold(): c for c, n in db.execute(
        f"SELECT column_id,column_name FROM {schema}.copy_layout WHERE table_id=?", (table_id,))}
    found = [of.get(str(name).casefold()) for name in names]
    return found if found and all(c in held for c in found) else []


def _how(svc: Any, source_name: str) -> tuple[str, int, tuple[str, ...]]:
    """(what vanished rows mean for this table, how many days the source keeps, its identity as the admin wrote it)."""
    by_table = {str(k).casefold(): v for k, v in (svc.engine_setting("update", "missing_rows_by_table") or {}).items()}
    own = by_table.get(source_name.casefold()) or by_table.get(source_name.split(".")[-1].casefold()) or {}
    return (str(own.get("mode") or svc.engine_setting("update", "missing_rows")),
            int(own.get("keeps_days") or svc.engine_setting("update", "missing_rows_keeps_days")),
            tuple(own.get("identity") or ()))


def compare_copies(base: Path, new: Path, info: Mapping[str, Any], svc: Any, state: Mapping[str, Any],
                   today: dt.date, read_at: str, *, drop_kept: bool = False, manual: bool = False,
                   seen: dict[str, str] | None = None) -> tuple[list[str], dict[str, int]]:
    """(the tables that changed, {table id: rows that are really gone}). Rows that are kept (history, or the admin's
    "only cleaned up") are written into `new`. UpdateStopped: a table is missing, or the admin has to say something.
    `manual` (the Build button): the admin chose the tables, so one that is left out matters only if it holds kept rows.
    `drop_kept`: the kept rows count as not there. `seen` takes the check value of every table that lost rows."""
    consent = state.get("consent") or {}
    tokens: dict[str, str] = {}
    once = float(svc.engine_setting("update", "removed_percent_once"))
    total = float(svc.engine_setting("update", "removed_percent_total"))
    changed: list[str] = []
    gone: dict[str, int] = {}
    asks: list[dict[str, Any]] = []
    with closing(sqlite3.connect(new)) as db:
        db.execute("ATTACH DATABASE ? AS old", (str(base),))
        db.create_function("as_code", 3, _as_code)
        db.execute("CREATE TABLE IF NOT EXISTS copy_retained(table_id TEXT,row_ordinal INTEGER,last_seen TEXT)")
        was_kept = bool(db.execute("SELECT 1 FROM old.sqlite_master WHERE name='copy_retained'").fetchone())
        old_layout, new_layout = _layout(db, "old"), _layout(db, "main")
        old_stored, new_stored = _stored(db, "old"), _stored(db, "main")
        old_tables = dict(db.execute("SELECT table_id,source_name FROM old.copy_tables"))
        new_tables = dict(db.execute("SELECT table_id,source_name FROM main.copy_tables"))
        missing = [old_tables[t] for t in old_tables if t not in new_tables]
        if manual:
            held = ({r[0] for r in db.execute("SELECT table_id FROM old.copy_retained")} if was_kept and not drop_kept
                    else set())
            missing = [old_tables[t] for t in old_tables if t not in new_tables and t in held]
            if missing:
                raise UpdateStopped("failed", "UI-SOURCE-BUILD-KEPT-TABLE", tables=", ".join(sorted(missing)))
            old_tables = {t: n for t, n in old_tables.items() if t in new_tables}
        if missing:  # never a deletion
            raise UpdateStopped("failed", "UI-UPDATE-TABLE-MISSING", tables=", ".join(sorted(missing)))
        changed += [new_tables[t] for t in new_tables if t not in old_tables]
        for table_id, source_name in old_tables.items():
            held_old, held_new = old_layout.get(table_id, {}), new_layout.get(table_id, {})
            columns = sorted(set(held_old) & set(held_new))
            was = {c: old_stored[table_id, c] for c in columns}
            now = {c: new_stored[table_id, c] for c in columns}
            # a column that is private in one copy only (codes there, values here) is compared code with code
            code_old = {c: was[c] for c in columns if now[c][0] == private_codes.STORAGE != was[c][0]}
            code_new = {c: now[c] for c in columns if was[c][0] == private_codes.STORAGE != now[c][0]}
            layout_changed = set(held_old) != set(held_new) or bool(code_old or code_new)
            if not columns:
                raise UpdateStopped("failed", "UI-UPDATE-TABLE-MISSING", tables=source_name)
            mode, days, written = _how(svc, source_name)
            identity = (_named(held_old, db, "old", table_id, written) if written
                        else list(info.get("identity", {}).get(table_id) or ()))
            identity = identity if all(c in columns for c in identity) else []
            date = info.get("date", {}).get(table_id)
            date = None if date in code_old or date in code_new else date  # a code says no day
            _fill(db, "o", "old", held_old, columns, identity, date, code_old)
            _fill(db, "n", "main", held_new, columns, identity, date, code_new)
            if drop_kept and was_kept:
                db.execute("DELETE FROM temp.o WHERE id IN (SELECT row_ordinal FROM old.copy_retained WHERE table_id=?)",
                           (table_id,))
            before = _one(db, "SELECT COUNT(*) FROM o")
            if not layout_changed and _same_rows(db):
                continue
            if identity:
                db.execute("CREATE TEMP TABLE lost AS SELECT id,day FROM o WHERE k NOT IN (SELECT k FROM n)")
                fewer = _one(db, "SELECT COUNT(*) FROM (SELECT k,COUNT(*) c FROM o GROUP BY k) a JOIN "
                                 "(SELECT k,COUNT(*) c FROM n GROUP BY k) b USING(k) WHERE b.c<a.c")
            else:
                db.execute("CREATE TEMP TABLE lost AS SELECT a.id,a.day FROM (SELECT id,day,r,ROW_NUMBER() OVER "
                           "(PARTITION BY r ORDER BY id) AS place FROM o) a LEFT JOIN (SELECT r,COUNT(*) c FROM n "
                           "GROUP BY r) b USING(r) WHERE a.place>IFNULL(b.c,0)")
                fewer = 0
            keep = "0"
            values: list[Any] = []
            if was_kept and not drop_kept:  # once kept, kept
                keep += " OR id IN (SELECT row_ordinal FROM old.copy_retained WHERE table_id=?)"
                values.append(table_id)
            if mode == RETAIN and identity and days > 0:
                newest = _one(db, "SELECT MAX(day) FROM n")
                last = dt.date.fromisoformat(newest) if newest else today
                keep += " OR day<=?"
                values.append((last - dt.timedelta(days=days - 1)).isoformat())
            db.execute(f"CREATE TEMP TABLE keep AS SELECT id FROM lost WHERE {keep}", values)
            choice, token = "", ""
            if fewer or _one(db, "SELECT COUNT(*) FROM lost WHERE id NOT IN (SELECT id FROM keep)"):
                token = _comparison(db, source_name, table_id, bool(identity))
                held = consent.get(table_id)
                choice = held[1] if held and held[0] == token else ""
                if seen is not None:
                    seen[table_id] = token
            if choice == KEPT:
                db.execute("INSERT INTO temp.keep SELECT id FROM lost WHERE id NOT IN (SELECT id FROM temp.keep)")
            removed = _one(db, "SELECT COUNT(*) FROM lost WHERE id NOT IN (SELECT id FROM keep)")
            _keep_rows(db, table_id, held_old, held_new, was_kept, read_at, code_old, code_new)
            if removed:
                gone[table_id] = removed
            if not choice and (removed or fewer):
                period = "substr(day,1,7)" if date in held_old else "'all'"
                lost_periods = [row[0] for row in db.execute(
                    f"SELECT {period} FROM o WHERE id NOT IN (SELECT id FROM keep) GROUP BY 1 EXCEPT "
                    f"SELECT {period} FROM n GROUP BY 1")]
                full = (state.get("full") or {}).get(table_id) or before
                so_far = (state.get("removed") or {}).get(table_id, 0) + removed
                # a table the admin has answered about reads differently now: asked again, whatever the size
                if (table_id in consent or fewer or lost_periods or removed * 100 > once * before
                        or so_far * 100 > total * full):
                    tokens[table_id] = token
                    asks.append({"table": source_name, "rows": removed or fewer,
                                 "period": ", ".join(str(p) for p in lost_periods if p and p != "all")})
            _fill(db, "n", "main", held_new, columns, identity, date, code_new)  # with the rows that are kept
            if layout_changed or not _same_rows(db):
                changed.append(source_name)
            db.execute("DROP TABLE temp.lost")
            db.execute("DROP TABLE temp.keep")
        db.commit()
    if asks:
        stop = UpdateStopped("question", "UI-UPDATE-QUESTION-ROWS", table=", ".join(a["table"] for a in asks),
                             rows=sum(a["rows"] for a in asks),
                             period=", ".join(sorted({a["period"] for a in asks if a["period"]})) or "-")
        stop.asked = tokens
        raise stop
    return changed, gone


def _comparison(db: sqlite3.Connection, source_name: str, table_id: str, named: bool) -> str:
    """The check value of one comparison: the source and table, the old version (temp.o) and the rows gone from it."""
    found = hashlib.sha256(json.dumps([source_name, table_id]).encode("utf-8"))
    queries = ["SELECT r FROM o ORDER BY r",
               "SELECT r FROM o WHERE id IN (SELECT id FROM lost) AND id NOT IN (SELECT id FROM keep) ORDER BY r"]
    if named:  # a row name that now stands fewer times
        queries.append("SELECT a.k||'#'||(a.c-IFNULL(b.c,0)) FROM (SELECT k,COUNT(*) c FROM o GROUP BY k) a LEFT JOIN "
                       "(SELECT k,COUNT(*) c FROM n GROUP BY k) b USING(k) WHERE IFNULL(b.c,0)<a.c ORDER BY a.k")
    for query in queries:
        found.update(b"\x00part")
        for (line,) in db.execute(query):
            found.update(b"\x00" + str(line).encode("utf-8"))
    return found.hexdigest()


def _same_rows(db: sqlite3.Connection) -> bool:
    """temp.o and temp.n hold the same rows, as often."""
    if _one(db, "SELECT COUNT(*) FROM o") != _one(db, "SELECT COUNT(*) FROM n"):
        return False
    return not _one(db, "SELECT EXISTS(SELECT r,COUNT(*) FROM o GROUP BY r EXCEPT SELECT r,COUNT(*) FROM n GROUP BY r)")


def _layout(db: sqlite3.Connection, schema: str) -> dict[str, dict[str, tuple[str, str]]]:
    found: dict[str, dict[str, tuple[str, str]]] = {}
    for table_id, column_id, physical, short in db.execute(
            f"SELECT table_id,column_id,physical_table,physical_column FROM {schema}.copy_layout"):
        found.setdefault(table_id, {})[column_id] = (physical, short)
    return found


def _keep_rows(db: sqlite3.Connection, table_id: str, held_old: Mapping[str, tuple], held_new: Mapping[str, tuple],
               was_kept: bool, read_at: str, code_old: Mapping[str, tuple[str, int]],
               code_new: Mapping[str, tuple[str, int]]) -> None:
    """The rows of temp.keep are copied from the old copy behind the rows of the new one, with when they were last seen.
    A value that is now private goes in as its code; a code cannot become a value again, so that cell stays empty."""
    count = _one(db, "SELECT COUNT(*) FROM keep")
    if not count:
        return
    parts = sorted({place[0] for place in held_new.values()})
    start = _one(db, f"SELECT IFNULL(MAX(row_ordinal),0) FROM main.{parts[0]}")
    db.execute("CREATE TEMP TABLE moved AS SELECT id,?+ROW_NUMBER() OVER (ORDER BY id) AS new_id FROM keep", (start,))
    old_parts = sorted({place[0] for place in held_old.values()})
    source = "moved m" + "".join(f" JOIN old.{n} p{i} ON p{i}.row_ordinal=m.id" for i, n in enumerate(old_parts))
    for part in parts:
        columns = [(c, short) for c, (physical, short) in held_new.items() if physical == part]
        read = [_value(f"p{old_parts.index(held_old[c][0])}.{held_old[c][1]}", c, code_old)
                if c in held_old and c not in code_new else "NULL" for c, _s in columns]
        db.execute(f"INSERT INTO main.{part}(row_ordinal,{','.join(s for _c, s in columns)}) "
                   f"SELECT m.new_id,{','.join(read)} FROM {source}")
    seen = "?"
    values: list[Any] = [table_id, read_at]
    if was_kept:
        seen = "IFNULL((SELECT last_seen FROM old.copy_retained WHERE table_id=? AND row_ordinal=moved.id),?)"
        values = [table_id, table_id, read_at]
    db.execute(f"INSERT INTO main.copy_retained SELECT ?,new_id,{seen} FROM moved", values)
    db.execute("UPDATE main.copy_tables SET rows=rows+? WHERE table_id=?", (count, table_id))
    db.execute("DROP TABLE temp.moved")


def looks_like_window(copy: Path, info: Mapping[str, Any], most_days: int, today: dt.date) -> int:
    """The number of days when everything read lies evenly within the last `most_days` days up to today, else 0."""
    days: set[str] = set()
    with closing(sqlite3.connect(copy)) as db:
        layout = _layout(db, "main")
        for table_id, date in info.get("date", {}).items():
            if date not in layout.get(table_id, {}):
                continue
            physical, short = layout[table_id][date]
            days.update(str(r[0]) for r in db.execute(f"SELECT DISTINCT substr({short},1,10) FROM {physical}") if r[0])
    try:
        read = sorted(dt.date.fromisoformat(d) for d in days)
    except ValueError:
        return 0
    if not read:
        return 0
    span = (read[-1] - read[0]).days + 1
    inside = (today - read[0]).days < most_days and (today - read[-1]).days <= 2
    return span if inside and span >= 14 and len(read) >= 0.9 * span else 0


# ---- the admin's answers to questions that mean the same -------------------------------------------------------------------

def _meaning(question: Question, aside: Set[str] = frozenset(), data: Set[str] = frozenset()) -> str:
    """What a question decides, without the figures that grow with every day (row counts, the last day read). `aside`:
    ids of tables and columns that only one of the two runs has (a new month, a month that is gone). `data`: the ids of
    all tables and columns; their evidence lines change with every row, so only what documents say is compared."""
    choices = []
    for choice in question.choices:
        values = [value.model_dump(mode="json")["value"] for value in choice.effect.values]
        if choice.effect.kind == "set_codes" or (question.kind == "codes" and choice.id == "other"):
            rows = [tuple(v[:3]) for v in values]  # table, code, meaning
            stay = [r for r in rows if r[0] not in aside]
            known = {r[1:] for r in stay}
            values = sorted({json.dumps(r[1:]) for r in stay} | {json.dumps(r[1:]) for r in rows if r[1:] not in known})
        elif choice.id == "through":
            values = []
        elif question.kind == "mapping" and choice.effect.kind == "set_mapping":  # list entries: table, name, columns
            values = sorted(json.dumps([v[1], sorted(set(v[2:]) - aside)]) if isinstance(v, list) else json.dumps(v)
                            for v in values)
        else:
            values = [[x for x in v if x not in aside] if isinstance(v, list) else v for v in values]
        choices.append([choice.id, choice.effect.kind, sorted(set(choice.effect.target_ids) - aside), values])
    evidence = sorted({str(item.quote) for item in question.evidence if item.content_id not in data | aside})
    return json.dumps([question.kind, choices, evidence], sort_keys=True)


def answered_before(journal: BuildJournal) -> dict[str, tuple[Question, dict]]:
    """question id -> (question, the answer that holds)."""
    asked = {q.id: q for q in (Question.model_validate_json(p) for p, _s in journal.questions())}
    return {key: (asked[key], record) for key, record in journal.answer_records().items() if key in asked}


def table_series(packages: Sequence[Any]) -> dict[str, tuple[str, frozenset[str]]]:
    """table id -> (its series: the source and the name without its numbers, the ids of the table and its columns)."""
    # every file is its own source, so the next month's file belongs to the series of the earlier files
    return {p.resource_id: (f"{'file' if p.extraction_name == 'file_package_adapter' else p.source_id} "
                            f"{re.sub('[0-9]+', '#', p.payload.table.name.casefold())}",
                            frozenset([p.resource_id, *(c.resource.id for c in p.payload.columns)]))
            for p in packages if p.payload_kind == "TABLE"}


def new_columns(old: Sequence[Any], new: Sequence[Any]) -> dict[str, str]:
    """{column id: "table.column"} of the columns a table has now and did not have before (a new table is not meant)."""
    before = {p.resource_id: {c.resource.id for c in p.payload.columns} for p in old if p.payload_kind == "TABLE"}
    return {c.resource.id: f"{p.payload.table.name}.{c.resource.name}" for p in new
            if p.payload_kind == "TABLE" and p.resource_id in before
            for c in p.payload.columns if c.resource.id not in before[p.resource_id]}


def month_changes(old: Sequence[Any], new: Sequence[Any]) -> tuple[frozenset[str], frozenset[str]]:
    """(added, gone) ids. Added counts only a further table of a series that was there (the next month): any other new
    table or column is asked about."""
    before, now = table_series(old), table_series(new)
    series = {name for name, _ids in before.values()}
    everything = frozenset(i for _name, ids in before.values() for i in ids)
    added = frozenset(i for table, (name, ids) in now.items() if table not in before and name in series for i in ids)
    gone = everything - frozenset(i for _name, ids in now.values() for i in ids)
    return added, gone


def _prerequisites_first(asked: Sequence[Question]) -> list[Question]:
    """`question_states` needs what a question depends on before it; the journal keeps the questions in another order."""
    by_id, order = {q.id: q for q in asked}, {}

    def place(question: Question) -> None:
        if question.id not in order:
            for needed in question.dependencies:
                if needed.id in by_id:
                    place(by_id[needed.id])
            order[question.id] = question

    for question in asked:
        place(question)
    return list(order.values())


def carry_answers(journal: BuildJournal, before: Mapping[str, tuple[Question, dict]],
                  added: Set[str] = frozenset(), gone: Set[str] = frozenset(),
                  data: Set[str] = frozenset()) -> list[Question]:
    """Gives the earlier answers to the questions that decide the same; returns what is still open."""
    asked = [Question.model_validate_json(p) for p, _s in journal.questions()]
    held = journal.answer_records()
    then = {key: _meaning(question, gone, data) for key, (question, _record) in before.items()}
    now = {question.id: _meaning(question, added, data) for question in asked}
    once_then, once_now = Counter(then.values()), Counter(now.values())
    by_meaning = {meaning: key for key, meaning in then.items() if once_then[meaning] == 1}
    for question in asked:
        meaning = now[question.id]
        key = question.id if then.get(question.id) == meaning else (
            by_meaning.get(meaning) if once_now[meaning] == 1 else None)  # its id names the tables, so it moved
        if question.id in held or key is None:
            continue
        record = before[key][1]
        selected = record["selected_ids"]
        if selected is not None:  # a ticked entry of a list takes its column of the new month with it
            yes = next(c for c in question.choices if c.id == "yes")
            selected = tuple(i for v in yes.effect.values if v.kind == "string_list"
                             and set(v.value[2:]) & set(selected) for i in v.value[2:])
        journal.submit_answer(question.id, question.proposal_hash, record["actor_id"], record["verbatim"],
                              record["choice_id"], selected=selected,
                              confirmed_hash=record["confirmed_patch_hash"], replace=True)
    states = question_states(_prerequisites_first(asked), journal.answers())
    return [q for q in asked if states[q.id] in ("open", "waiting")]


# ---- the update ------------------------------------------------------------------------------------------------------------

def _file_marks(files: Sequence[Path]) -> list[list[str]]:
    return [[Path(p).name, hashlib.sha256(Path(p).read_bytes()).hexdigest()] for p in files]


def update_layer(data_root: Path, *, svc: Any, sources: Callable[[], Sequence[Any]], adapter: Any,
                 publish: Callable[[str], None], cancelled: Callable[[], bool], files: Sequence[Path] = (),
                 config: Any = None, audit: Any = None, actor: str = "update",
                 today: dt.date | None = None, addresses: Sequence[str] = (), web: Any = None) -> Update:
    """`sources`: () -> the configured sources; `publish`: what the Publish button does. `addresses`: the web addresses
    the admin approved; `web`: their reader, None while web reading is off. Never raises for a source, a Stop or a full
    disk: the result says it, and the published layer goes on answering."""
    root, today = Path(data_root), today or dt.date.today()
    last_status = read_state(root).get("status")
    reads: dict[tuple[str, str], dict[str, str]] = {}  # (kind, id) -> what this run did with that source
    try:
        recover_published(root, svc)
        last_status = read_state(root).get("status")
        _save(root, status="running", last_run_at=_now(), error=None)
        made = _update(root, svc, sources, adapter, publish, cancelled, tuple(map(Path, files)), config, audit, actor,
                       today, last_status, tuple(addresses), web, reads)
    except UpdateStopped as stop:
        if stop.result == "question":
            _save(root, asked=stop.asked, answer="")
        made = Update(stop.result, stop.key, stop.values)
    except ModelFailure as failure:
        made = (Update("stopped", "UI-UPDATE-STOPPED") if cancelled() or failure.reason == "cancelled"
                else Update("failed", "UI-UPDATE-AI-FAILED"))
    except CopyWriteError as failure:
        made = Update("failed", "UI-UPDATE-CHANGED-WHILE-READ" if failure.reason == "source_changed_during_copy"
                      else "UI-UPDATE-COPY-FAILED")
    except OSError:
        made = Update("failed", "UI-UPDATE-DISK")
    except Exception as failure:  # noqa: BLE001 - the update never takes the app down; only the kind is logged
        at = failure.__traceback__
        while at.tb_next is not None:  # the place only: a message can hold a value of the data
            at = at.tb_next
        _LOG.error("update_failed err=%s at=%s:%d", type(failure).__name__,
                   Path(at.tb_frame.f_code.co_filename).name, at.tb_lineno)
        made = Update("stopped" if cancelled() else "failed",
                      "UI-UPDATE-STOPPED" if cancelled() else "UI-UPDATE-FAILED")
    if reads:
        _keep_reads(root, reads)
    if made.result not in ("published", "unchanged"):
        base = root / BASE
        if made.result == "question" and base.is_file():  # the question pages go on with the published data
            shutil.copyfile(base, build_run.file_of(root, svc, "copy_file"))
        _save(root, status=made.result, removing=read_state(root).get("removing") if made.result in
              ("waiting", "ready") or (root / PENDING).is_dir() else {}, error={"key": made.key, "values": dict(made.values)} if made.key else None,
              question=({"key": made.key, "values": dict(made.values)} if made.result == "question" else None))
    return made


def _note(reads: dict, kind: str, ident: str, name: str, result: str, read_at: str = "") -> None:
    reads[kind, ident] = {"kind": kind, "id": ident, "name": name, "result": result, "read_at": read_at}


def _keep_reads(root: Path, reads: Mapping[tuple[str, str], Mapping[str, str]]) -> None:
    """Per source: when it was last read and with what result. A source not read now keeps its last date."""
    before = {(r["kind"], r["id"]): r for r in read_state(root).get("source_reads") or ()}
    _save(root, source_reads=[{**r, "read_at": r["read_at"] or before.get(key, {}).get("read_at", "")}
                              for key, r in reads.items()])


def _file_name(source: Any) -> str:
    """The file a workbook source was made from, else ""."""
    held = getattr(source, "workbook", dict)() or {}
    return Path(str(held.get("original_path") or held.get("file_name") or "")).name


def _workbooks_read(chosen: Mapping[str, Any], reads: dict) -> None:
    """A workbook whose file is missing, locked, damaged or laid out differently still holds its last rows: the update
    must not call that read."""
    bad = []
    for ident, source in chosen.items():
        held = getattr(source, "workbook", dict)() or {}
        if held and str(held.get("status") or "") not in ("", "current", "one_time", "refreshing"):
            bad.append(_file_name(source) or ident)
            _note(reads, "database", ident, _file_name(source), "failed")
    if bad:
        raise UpdateStopped("failed", "UI-UPDATE-FILE-FAILED", file=", ".join(bad))


def _with_declared_keys(info: Mapping[str, Any], packages: Sequence[Any]) -> dict[str, Any]:
    """A table whose row name the approved map does not say: the primary key the source itself declares names it."""
    identity = {p.resource_id: list(key.columns) for p in packages if p.payload_kind == "TABLE"
                for key in p.payload.keys if key.kind == "primary"}
    return {**info, "identity": {**identity, **info.get("identity", {})}}


def _update(root: Path, svc: Any, sources: Callable[[], Sequence[Any]], adapter: Any, publish: Callable[[str], None],
            cancelled: Callable[[], bool], files: tuple[Path, ...], config: Any, audit: Any, actor: str,
            today: dt.date, last_status: str | None, addresses: tuple[str, ...], web: Any, reads: dict) -> Update:
    copy, base = build_run.file_of(root, svc, "copy_file"), root / BASE
    run_file = build_run.file_of(root, svc, "run_file")
    if not run_file.is_file() or not copy.is_file():
        raise UpdateStopped("failed", "UI-UPDATE-NOTHING-PUBLISHED")
    last_run = json.loads(run_file.read_text(encoding="utf-8"))
    if not base.is_file():
        shutil.copyfile(copy, base)
    try:
        info = json.loads((root / BASE_INFO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        info = {}
    config = config if config is not None else svc.load()
    chosen = {s.source_id: s for s in sources()}
    # web pages: the update reads those the published layer holds; another address comes with the next Build
    published_web = info.get("web", last_run.get("web"))
    held_web = any(str(s).startswith("web-") for s in last_run.get("sources") or ())
    if published_web is not None:
        approved = {web_package_adapter.address_key(a): a for a in addresses}
        removed = sorted({page[3] for page in published_web if page[0] not in approved})
        if removed:
            raise UpdateStopped("failed", "UI-UPDATE-WEB-REMOVED", page=", ".join(removed))
        addresses = tuple(approved[k] for k in approved if k in {page[0] for page in published_web})
    elif not held_web:
        addresses = ()
    for ident, source in chosen.items():
        _note(reads, "database", ident, _file_name(source), "not_reached")
    for path in files:
        _note(reads, "file", path.name, path.name, "not_reached")
    policy = build_policy(config, svc)
    for address in addresses:
        _note(reads, "web", web_package_adapter.address_key(address),
              web_package_adapter.shown_address(address, policy), "not_reached")
    lost = sorted(s for s in set(last_run.get("sources") or ()) - set(chosen) if not str(s).startswith("web-"))
    if lost or not (chosen or files or addresses):
        raise UpdateStopped("failed", "UI-UPDATE-SOURCE-FAILED", source=", ".join(lost) or "-")
    marks, unreadable = [], []
    for path in files:  # before anything is read: a file that is gone or held by another program is named
        try:
            marks += _file_marks((path,))
        except OSError:
            unreadable.append(path.name)
            _note(reads, "file", path.name, path.name, "failed")
    if unreadable:
        raise UpdateStopped("failed", "UI-UPDATE-FILE-FAILED", file=", ".join(unreadable))
    for ident, source in chosen.items():
        if cancelled():
            raise UpdateStopped("stopped", "UI-UPDATE-STOPPED")
        try:
            with source.network():
                catalog = source.connect(list(source.catalog_tables))
                try:
                    reachable = catalog.test_connection().ok
                finally:
                    getattr(catalog, "close", lambda: None)()
        except Exception as failure:  # noqa: BLE001
            _LOG.warning("update_source_not_read err=%s", type(failure).__name__)
            reachable = False
        if not reachable:
            _note(reads, "database", ident, _file_name(source), "failed")
            _workbooks_read({ident: source}, reads)
            raise UpdateStopped("failed", "UI-UPDATE-SOURCE-FAILED", source=ident)
    journal = BuildJournal(build_run.file_of(root, svc, "journal_file"))
    before, packages_before = answered_before(journal), build_run.load_packages(root, svc)
    read_at = _now()
    found: dict[str, Any] = {"read": (), "changed": []}
    state = read_state(root)

    published_files = {name: mark for name, mark in info.get("files", last_run.get("files", []))}

    def on_documents(unread: Sequence[str]) -> None:
        damaged = sorted(n for n in unread if ": " not in n and n not in info.get("unread", ()))
        for name in damaged:  # "name: ..." is a page of a scan that could not be read, not a lost file
            _note(reads, "file", name, name, "failed")
        if damaged:
            raise UpdateStopped("failed", "UI-UPDATE-FILE-FAILED", file=", ".join(damaged))

    def note_reads(path: Path, packages: Sequence[Any], changed: Sequence[str]) -> bool:
        """What was read of every source; True: the web pages hold what the published layer holds."""
        with closing(sqlite3.connect(path)) as db:
            tables = dict(db.execute("SELECT table_id,source_name FROM copy_tables"))
        for ident, source in chosen.items():
            revision = hashlib.sha256(ident.encode("utf-8")).hexdigest()  # build_layer marks a source's packages so
            names = {tables.get(p.resource_id) for p in packages
                     if p.payload_kind == "TABLE" and p.rights.revision == revision}
            held = getattr(source, "workbook", dict)() or {}
            result = "once" if held.get("status") == "one_time" else "new" if names & set(changed) else "same"
            _note(reads, "database", ident, _file_name(source), result, read_at)
        for name, mark in marks:
            _note(reads, "file", name, name, "same" if published_files.get(name) == mark else "new", read_at)
        if not addresses:
            return not published_web
        kept = web_package_adapter.load_state(Path(root) / str(svc.engine_setting("web_read", "state_file")))
        now = web_package_adapter.page_marks(kept)
        for address in addresses:
            key = web_package_adapter.address_key(address)
            pages = [p for p in (kept.pages if kept else ()) if p.address == key]
            then = [page[1:3] for page in published_web or () if page[0] == key]
            result = ("off" if web is None else "gone" if any(p.state == "missing" for p in pages)
                      else "failed" if not pages or any(p.state != "read" for p in pages)
                      else "same" if then == [page[1:3] for page in now if page[0] == key] else "new")
            _note(reads, "web", key, web_package_adapter.shown_address(address, policy), result,
                  min((p.read_at for p in pages if p.read_at), default=""))
        return published_web is not None and [p[:3] for p in now] == [list(p[:3]) for p in published_web]

    def after_copy(path: Path, packages: Sequence[Any]) -> None:
        _workbooks_read(chosen, reads)
        with closing(sqlite3.connect(path)) as db:
            found["read"] = tuple(sorted(r[0] for r in db.execute("SELECT source_name FROM copy_tables")))
        most = int(svc.engine_setting("update", "rolling_window_days"))
        if not state.get("window_asked") and state.get("answer") != DELETED:
            _save(root, window_asked=True)
            span = looks_like_window(path, info, most, today)
            if span and svc.engine_setting("update", "missing_rows") != RETAIN:
                stop = UpdateStopped("question", "UI-UPDATE-QUESTION-WINDOW", days=span)
                look = path.with_name(path.name + ".look")  # the comparison the answer will be about
                shutil.copyfile(path, look)
                try:
                    compare_copies(base, look, _with_declared_keys(info, packages), svc, state, today, read_at,
                                   seen=stop.asked)
                except UpdateStopped as asking:
                    if asking.result != "question":
                        raise
                finally:
                    look.unlink(missing_ok=True)
                raise stop
        seen: dict[str, str] = {}
        changed, gone = compare_copies(base, path, _with_declared_keys(info, packages), svc, state, today, read_at,
                                       seen=seen)
        if state.get("answer") and not any(seen.get(t) == check for t, (check, _c) in (state.get("consent") or {}).items()):
            _save(root, answer="")  # the comparison the admin answered is gone: nothing counts as approved
        found["changed"] = changed
        same_web = note_reads(path, packages, changed)
        with closing(sqlite3.connect(base)) as db:
            full = dict(db.execute("SELECT table_id,rows FROM copy_tables"))
        _save(root, removing=gone, read_at=read_at, full={**full, **(state.get("full") or {})})
        same_files = dict(marks) == published_files
        published = last_status not in ("waiting", "ready", "answered")
        if not changed and same_files and same_web and published:
            _save(root, status="unchanged", data_read_at=read_at)
            raise UpdateStopped("unchanged")

    token = CancelToken()
    if cancelled():
        raise UpdateStopped("stopped", "UI-UPDATE-STOPPED")
    try:
        # a source without a snapshot: what the admin accepted for the data in use holds for its updates too
        built = layer.build_layer(list(chosen.values()), svc=svc, config=config, data_root=root, adapter=adapter,
                                  token=token, stopped=cancelled, audit=audit, files=files, after_copy=after_copy,
                                  web=web, addresses=addresses, on_documents=on_documents,
                                  accept_unaligned=build_run.not_one_moment(root, svc))
    except UpdateStopped as stop:
        if stop.result == "unchanged":
            return Update("unchanged", tables_read=found["read"])
        raise
    if built.failed_units:
        raise UpdateStopped("failed", "UI-UPDATE-AI-FAILED")
    packages_now = build_run.load_packages(root, svc)
    held = {**build_run.held_columns(root), **new_columns(packages_before, packages_now)}
    build_run.keep_held(root, held)
    _save(root, held_columns=sorted(held.values()))
    data = frozenset(i for p in (*packages_before, *packages_now) for _name, ids in table_series((p,)).values() for i in ids)
    added, gone = month_changes(packages_before, packages_now)
    open_questions = carry_answers(journal, before, added, gone, data=data)
    common = {"tables_read": found["read"], "tables_changed": tuple(found["changed"]), "built": True,
              "calls": built.calls}
    # a sentence with a count only where there is a question; else a confirmed thing is gone
    waits = Update("waiting", "UI-UPDATE-WAITING" if open_questions else "UI-UPDATE-FAILED",
                   {"count": len(open_questions)} if open_questions else {}, **common)
    if _holds(root, svc, open_questions, added, info, packages_now):
        return waits
    if cancelled():
        raise UpdateStopped("stopped", "UI-UPDATE-STOPPED")
    try:
        build_run.finish(root, svc, actor)
    except build_run.RunError:
        raise UpdateStopped("failed", "UI-UPDATE-COUNTS") from None
    if open_questions:  # a table that could not be prepared takes its confirmed figures with it
        maps = build_run.prepared(build_run.file_of(root, svc, "ready_file"), build_run.approve_all(root, svc)[2])
        if not set(info["confirmed"]) <= confirmed_things(maps):
            # asking the same questions again keeps every answer and takes back what was prepared
            journal.replace_questions((q.id, q.proposal_hash, q.model_dump_json()) for q in (
                Question.model_validate_json(p) for p, _s in journal.questions()))
            return waits
    if svc.engine_setting("update", "publish_by_itself") != "on":
        return Update("ready", "UI-UPDATE-READY", **common)
    if cancelled():
        raise UpdateStopped("stopped", "UI-UPDATE-STOPPED")
    publish(actor)
    return Update("published", **common)


class LayerUpdates:
    """What the app's update service needs while what the chat reads is a published layer."""

    def __init__(self, data_root: Path, *, svc: Any, store: Any, sources: Callable[[], Sequence[Any]],
                 adapter: Callable[[], Any], publish: Callable[[str], None],
                 files: Callable[[], Sequence[Path]] = lambda: (), audit: Any = None,
                 web: Callable[[], tuple[Sequence[str], Any]] = lambda: ((), None)) -> None:
        """`web`: () -> (the web addresses the admin approved, their reader or None while web reading is off)."""
        self.root, self.svc, self.store, self.audit = Path(data_root), svc, store, audit
        self.sources, self.adapter, self.publish, self.files, self.web = sources, adapter, publish, files, web

    def source_id(self) -> str:
        from autorag.engine import layer_publish  # late: that module imports this one

        record = layer_publish.served_record(self.store)
        return str(record["source_id"]) if record else ""

    def has_inputs(self) -> bool:
        """Whether there are files or web pages an update can read (databases are in the settings)."""
        return bool(self.files() or self.web()[0])

    def status(self) -> dict[str, Any]:
        return {**read_state(self.root), "total_rows_open": len(total_lines.open_rows(self.root))}

    def answer(self, choice: str) -> bool:
        return answer_missing(self.root, choice)

    def run(self, cancelled: Callable[[], bool]) -> Update:
        from autorag.engine.build_model_lease import LEASE
        from autorag.engine.knowledge_refresh import source_operation_lock

        adapter = self.adapter()
        if adapter is None:
            made = Update("failed", "UI-UPDATE-NO-MODEL")
            _save(self.root, status="failed", last_run_at=_now(), error={"key": made.key, "values": {}})
            return made
        from autorag.engine.app_sources import server_switched_off

        config = self.svc.load()
        if server_switched_off(config) and any(str(e.get("dialect") or "") == "sql_server"
                                               for e in config.get("sources.sql_connections") or ()):
            made = Update("failed", "UI-SOURCE-SQL-LOCKED")
            _save(self.root, status="failed", last_run_at=_now(), error={"key": made.key, "values": {}})
            return made
        with source_operation_lock(self.store), LEASE.build():
            addresses, web = self.web()
            return update_layer(self.root, svc=self.svc, sources=self.sources, adapter=adapter, publish=self.publish,
                                cancelled=cancelled, files=self.files(), audit=self.audit, addresses=addresses, web=web)
