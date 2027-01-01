"""The run directory of the new Build: what the review pages and DECIDE read after the Build has ended.

It holds the journal, the complete copy, the source packages and a small note with the run id. The Build's findings are not
stored a second time: DECIDE plays the Build again from a copy of the journal (no AI is asked) and goes on only when it
asks exactly the questions the admin answered."""
from __future__ import annotations

import collections
import datetime as dt
import json
import logging
import shutil
import sqlite3
import statistics
import tempfile
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from autorag.engine import plausibility, private_codes, scan_answers, total_lines
from autorag.engine.build_contract import Answer, Question
from autorag.engine.build_decide import decide
from autorag.engine.build_facts import CopyFacts
from autorag.engine.build_journal import BuildJournal
from autorag.engine import plain_tables, web_package_adapter
from autorag.engine.build_periods import add_months
from autorag.engine.build_questions import question_states
from autorag.engine.build_prompts import COMMON, KINDS, Instructions, settings
from autorag.engine.build_read import Work
from autorag.engine.build_runner import BuildOutcome, ModelFailure, Stats, build_chain
from autorag.engine.copy_writer import NOT_ONE_MOMENT
from autorag.engine.execution_map import ALL, Block, check_period, text
from autorag.engine.knowledge_model import sha256_hex
from autorag.engine.mapped_reconcile import reconcile
from autorag.engine.mapped_relation import materialize
from autorag.engine.source_package import Envelope

SECTION = "build_route"


class RunError(ValueError):
    """Why the answers cannot become the map; the text is the reason code."""


def file_of(root: Path, svc: Any, key: str) -> Path:
    return Path(root) / str(svc.engine_setting(SECTION, key))


def private_columns(packages: Sequence[Envelope]) -> frozenset[str]:
    return frozenset(c.resource.id for p in packages if p.payload_kind == "TABLE" for c in p.payload.columns
                     if c.privacy != "public")


def load_packages(root: Path, svc: Any) -> tuple[Envelope, ...]:
    path = file_of(root, svc, "packages_file")
    if not path.is_file():
        return ()
    return tuple(Envelope.model_validate_json(line) for line in path.read_text(encoding="utf-8").splitlines() if line)


def key_matches(root: Path, svc: Any) -> bool:
    """False when the copy holds one-way codes and the key that made them is gone or another: no figure is prepared."""
    path = file_of(root, svc, "copy_file")
    if not path.is_file():
        return True
    with closing(sqlite3.connect(path)) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='copy_key'").fetchone() is None:
            return True
        made = db.execute("SELECT fingerprint FROM copy_key").fetchone()
    if made is None:
        return True
    held = private_codes.key()
    return held is not None and private_codes.fingerprint(held) == made[0]


def load_scans(root: Path, svc: Any) -> list[dict[str, Any]]:
    """The cells of scanned tables nobody has confirmed, with their cut-out pictures."""
    path = file_of(root, svc, "scan_file")
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []


def not_one_moment(root: Path, svc: Any) -> bool:
    """A table of the copy was taken although it kept changing: its rows are not from one moment."""
    path = file_of(root, svc, "copy_file")
    if not path.is_file():
        return False
    with closing(sqlite3.connect(path)) as db:
        return db.execute("SELECT 1 FROM copy_tables WHERE consistency_basis=?", (NOT_ONE_MOMENT,)).fetchone() is not None


HELD = "held_columns.json"  # columns an update found new: {column id: "table.column"}, until the admin confirms them


def held_columns(root: Path) -> dict[str, str]:
    path = Path(root) / HELD
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def keep_held(root: Path, held: Mapping[str, str]) -> None:
    (Path(root) / HELD).write_text(json.dumps(dict(held), ensure_ascii=False), encoding="utf-8")


# Written by every Publish: the links and the "leave them unnamed" answers it was made with
PUBLISHED = "published_answers.json"


def _published(root: Path) -> dict[str, Any]:
    path = Path(root) / PUBLISHED
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"answers": {}, "links": {}}


def _restored(root: Path, questions: Sequence[Question], answered: Mapping[str, Any]) -> dict[str, Answer]:
    """A published answer whose question an update asks anew only because something new came (a column of a linked list,
    a new code): it holds for what it held; the question stays open for the admin."""
    held, found = _published(root)["answers"], {}
    for q in questions:
        record = held.get(q.id)
        if q.id not in answered and record and record["choice_id"] in {c.id for c in q.choices}:
            found[q.id] = Answer(decision_ids=(), id=f"published:{q.id}", question_id=q.id, proposal_hash=q.proposal_hash,
                                 selected_ids=None, **{**record, "time": dt.datetime.fromisoformat(record["time"])})
    return found


def _as_published(root: Path, approved: Any, restored: Sequence[Question]) -> Any:
    """A link of a restored answer brings the columns it brought when it was published, never a new one."""
    links, rules = _published(root)["links"], []
    for rule in approved.lookups:
        if not any(q.kind == "relationship" and q.choices[0].effect.values[0].value == rule.target
                   and {v.removeprefix("canon:") for v in rule.vias} & set(q.choices[0].effect.target_ids)
                   for q in restored):
            rules.append(rule)
            continue
        names = links.get(json.dumps([list(rule.vias), rule.target])) or ()
        keep = [n for n, column in enumerate(rule.columns) if column.name in names]
        if keep:
            rules.append(replace(rule, columns=tuple(rule.columns[n] for n in keep), targets=tuple(
                replace(t, value_column_ids=tuple(t.value_column_ids[n] for n in keep)) for t in rule.targets)))
    return replace(approved, lookups=tuple(rules))


def _set_by_admin(svc: Any) -> dict[str, Any]:
    """The Build's settings and instruction texts as they are now; kept with the run, so a replay asks the same."""
    instructions = Instructions(prompt_loader=svc.load_prompt)
    return {"settings": {key: svc.engine_setting("build", key) for key in settings()},
            "prompts": {f"build_{kind}_prompt": instructions.get(kind) for kind in KINDS if kind != COMMON}}


def _record_words(svc: Any) -> frozenset[str]:
    """Words of a column name that say its value numbers or points at something ("id", "no", "ref", "number")."""
    return frozenset(str(w).casefold() for key in ("key_words", "count_number_words", "person_reference_words")
                     for w in svc.engine_setting("generated_measures", key))


def _work(run_id: str, journal: BuildJournal, model: Any, tokenizer: Callable[[str], Any], stopped, stats,
          used: Mapping[str, Any]) -> Work:
    return Work(run_id=run_id, journal=journal, model=model,
                instructions=Instructions(prompt_loader=used["prompts"].__getitem__),
                settings={**settings(used["settings"]), "held_columns": tuple(used.get("held_columns") or ()),
                          "identity_name_words": used.get("identity_name_words")},
                tokenizer=tokenizer, stats=stats, stopped=stopped)


def execute(root: Path, svc: Any, packages: Sequence[Envelope], model: Any, tokenizer: Callable[[str], Any], *,
            run_id: str, stopped: Callable[[], bool] = lambda: False,
            inputs: Mapping[str, Any] | None = None, scan_cells: Sequence[Mapping[str, Any]] = (),
            metadata_entries: Sequence[Any] = ()) -> tuple[BuildOutcome, Stats]:
    """INVENTORY to ASK over the finished copy in `root`, and everything kept that the review needs."""
    root = Path(root)
    packages = tuple(packages)
    counted: dict[str, int] = {}  # the split into calls depends on it, so the replay must count the same

    def tokens(text: str) -> range:
        number = len(tokenizer(text))
        counted[sha256_hex(text)] = number
        return range(number)

    stats = Stats()
    journal = BuildJournal(file_of(root, svc, "journal_file"))
    facts = CopyFacts(file_of(root, svc, "copy_file"), private_columns(packages))
    used = {**_set_by_admin(svc), "held_columns": list((inputs or {}).get("held_columns") or ()),
            "identity_name_words": sorted(_record_words(svc))}
    scan_cells = scan_answers.carry(load_scans(root, svc),
                                    [Question.model_validate_json(payload) for payload, _state in journal.questions()],
                                    journal.answer_records(), scan_cells)
    outcome = build_chain(_work(run_id, journal, model, tokens, stopped, stats, used), packages, facts,
                          scan_cells=scan_cells, metadata_entries=metadata_entries)
    _answer_listed(journal, outcome, metadata_entries)
    # written after the questions: until then the old cells stay beside the old questions
    file_of(root, svc, "scan_file").write_text(json.dumps(scan_cells, ensure_ascii=False), encoding="utf-8")
    file_of(root, svc, "packages_file").write_text(
        "".join(p.model_dump_json() + "\n" for p in packages), encoding="utf-8")
    file_of(root, svc, "run_file").write_text(
        json.dumps({**(inputs or {}), **used, "run_id": run_id, "tokens": counted,
                    "metadata_entries": [entry.model_dump(mode="json") for entry in metadata_entries]},
                   ensure_ascii=False), encoding="utf-8")
    journal.set_figures(_conversion_figures(outcome, facts, svc))
    return outcome, stats


LIST_ACTOR = "description-list"


def _answer_listed(journal: BuildJournal, outcome: BuildOutcome, entries: Sequence[Any], actor: str = LIST_ACTOR) -> None:
    """A page of codes whose every meaning the admin's own list states is answered by that: it is not asked again."""
    from autorag.engine.metadata_compare import code_map

    listed = {e.item_id: code_map(e.code_meanings.value or "") for e in entries
              if e.code_meanings.approved and e.code_meanings.value and not e.private}
    answered = journal.answers()
    for question in outcome.questions:
        if question.kind != "codes" or question.id in answered:
            continue
        choices = {c.id: c for c in question.choices}
        right = choices.get("right")
        if right is None or "leave" not in choices:  # a code is unknown, or the meaning changed over time: asked
            continue
        own: dict[str, str] = {}
        for column_id in question.subject_ids:
            own.update(listed.get(column_id, {}))
        if own and all(own.get(v.value[1], "").casefold() == v.value[2].casefold() for v in right.effect.values):
            journal.submit_answer(question.id, question.proposal_hash, actor, right.label, "right")


def apply_descriptions(root: Path, svc: Any, entries: Sequence[Any], model: Any, tokenizer: Callable[[str], Any], *,
                       actor: str) -> int:
    """The admin's list laid over the finished Build: the questions are made again from the journal (what was read is not
    read again) and only what the list settles is gone. Answers to questions that stay are kept. Returns their number."""
    root = Path(root)
    run = json.loads(file_of(root, svc, "run_file").read_text(encoding="utf-8"))
    packages = load_packages(root, svc)
    counted = dict(run["tokens"])

    def tokens(text: str) -> range:
        key = sha256_hex(text)
        if key not in counted:
            counted[key] = len(tokenizer(text))
        return range(counted[key])

    entries = tuple(e for e in entries if not e.private)
    journal = BuildJournal(file_of(root, svc, "journal_file"))
    facts = CopyFacts(file_of(root, svc, "copy_file"), private_columns(packages))
    outcome = build_chain(_work(run["run_id"], journal, model, tokens, lambda: False, Stats(), run), packages, facts,
                          scan_cells=load_scans(root, svc), metadata_entries=entries)
    file_of(root, svc, "run_file").write_text(json.dumps(
        {**run, "tokens": counted, "metadata_entries": [e.model_dump(mode="json") for e in entries]},
        ensure_ascii=False), encoding="utf-8")
    journal.set_figures(_conversion_figures(outcome, facts, svc))
    _answer_listed(journal, outcome, entries, actor)
    return len(outcome.questions)


class _Silent:
    def complete(self, instruction, evidence, schema, limits):
        raise ModelFailure("model_call_failed")


def replay(root: Path, svc: Any) -> BuildOutcome:
    """What the Build found, played again from its journal. RunError when it no longer asks the same questions."""
    root = Path(root)
    run = json.loads(file_of(root, svc, "run_file").read_text(encoding="utf-8"))
    packages = load_packages(root, svc)
    counted = run["tokens"]
    characters = int(svc.engine_setting("w2.ai", "chars_per_token_estimate"))

    def tokens(text: str) -> range:
        return range(counted.get(sha256_hex(text), (len(text) + characters - 1) // characters))

    journal_file = file_of(root, svc, "journal_file")
    with tempfile.TemporaryDirectory(dir=root, ignore_cleanup_errors=True) as folder:
        again = Path(folder) / journal_file.name
        shutil.copyfile(journal_file, again)
        facts = CopyFacts(file_of(root, svc, "copy_file"), private_columns(packages))
        from autorag.engine.metadata_contract import MetadataEntry
        metadata_entries = tuple(MetadataEntry.model_validate(item) for item in run.get("metadata_entries", ()))
        outcome = build_chain(_work(run["run_id"], BuildJournal(again), _Silent(), tokens, lambda: False, Stats(), run),
                              packages, facts, scan_cells=load_scans(root, svc), metadata_entries=metadata_entries)
    held = {(q["id"], q["proposal_hash"]) for q in (json.loads(p) for p, _s in BuildJournal(journal_file).questions())}
    if held != {(q.id, q.proposal_hash) for q in outcome.questions}:
        raise RunError("build_changed")
    return outcome


def approve(root: Path, svc: Any) -> tuple[BuildOutcome, tuple[Envelope, ...], Any]:
    """(what the Build found, its packages, the approved map the admin's answers give; the first one of several)."""
    outcome, packages, maps = approve_all(root, svc)
    return outcome, packages, maps[0]


NOTHING = "nothing:"  # the mark of a prepared Build in which no table can be answered


def layer_mark(maps: Sequence[Any], ready: Path, passages: str = "") -> str:
    """What the admin publishes: the maps of the topics, or (no table with a date) the tables as they are, and with them
    the passages of the texts (`passages`: their fingerprint, "" = none). Text alone is published too."""
    said = "+text:" + passages if passages else ""
    if maps:
        return combined_hash(maps) + said
    with closing(sqlite3.connect(f"{Path(ready).resolve().as_uri()}?mode=ro", uri=True)) as db:
        found = plain_tables.chosen(db)
    if found:
        return "plain:" + sha256_hex("|".join(sorted(found)).encode("utf-8")) + said
    return said[1:] or NOTHING


def passages_of(root: Path, svc: Any) -> tuple[int, int, str]:
    """(documents, passages, fingerprint) of the texts the last Build read."""
    return web_package_adapter.passages_held(Path(root) / str(svc.engine_setting("web_read", "passages_file")), svc)


def combined_hash(maps: Sequence[Any]) -> str:
    return maps[0].map.hash if len(maps) == 1 else sha256_hex("|".join(m.map.hash for m in maps).encode("utf-8"))


def approve_all(root: Path, svc: Any) -> tuple[BuildOutcome, tuple[Envelope, ...], tuple[Any, ...]]:
    """(what the Build found, its packages, one approved map for each group of like tables)."""
    return _decide_all(root, svc)[:3]


def _decide_all(root: Path, svc: Any) -> tuple[BuildOutcome, tuple[Envelope, ...], tuple[Any, ...], tuple[Any, ...]]:
    """As `approve_all`, and the tables of the groups no map can be made of: the others go on without them."""
    root = Path(root)
    if not key_matches(root, svc):
        raise RunError("private_key_changed")
    journal = BuildJournal(file_of(root, svc, "journal_file"))
    outcome = replay(root, svc)
    packages = load_packages(root, svc)
    asked = {q.id for q in outcome.questions}
    answers = {key: Answer(decision_ids=(), **{**record, "verbatim": record["verbatim"] or record["choice_id"]})
               for key, record in journal.answer_records().items() if key in asked}
    restored = _restored(root, outcome.questions, answers)
    answers.update(restored)
    facts = CopyFacts(file_of(root, svc, "copy_file"), private_columns(packages))
    # who and when as the answers say it: the same answers give the same map, whenever and by whomever it is read again
    last = max(answers.values(), key=lambda a: a.time, default=None)
    at = last.time if last else dt.datetime.now(dt.timezone.utc)
    facts.name_words = _record_words(svc)
    by_id = {q.id: q for q in outcome.questions}
    units = [replace(outcome, findings=found, questions=tuple(by_id[i] for i in ids), units=())
             for found, ids in outcome.units] or [outcome]
    maps, failed = [], []
    for unit in units:
        if unit.findings is None or unit.findings.topic is None:
            continue  # no table records anything over time: there is no topic, only tables as they are
        try:
            maps.append(decide(unit, {q.id: answers[q.id] for q in unit.questions if q.id in answers}, packages, facts,
                               actor=last.actor_id if last else "", at=at,
                               held=frozenset(held_columns(root))))
        except ValueError as exc:  # readings that do not fit together: this group is named and left out, never an error page
            if len(units) == 1:
                raise RunError("map_not_possible") from exc
            logging.getLogger(__name__).error("group_failed reason=%s", type(exc).__name__)
            topic = unit.findings.topic if unit.findings else None
            failed.append(tuple(m.id for m in topic.members) if topic else ())
    if restored:
        maps = [_as_published(root, m, [q for q in outcome.questions if q.id in restored]) for m in maps]
    return outcome, packages, _named_apart(maps, packages), tuple(failed)


def _named_apart(maps: Sequence[Any], packages: Sequence[Envelope]) -> tuple[Any, ...]:
    """No two one tables of one name (records_2015 and records_2016 with unlike columns are both "records"): each of them
    takes the name of its first list instead, as the source writes it, and a number if two sources write it alike."""
    def named(one: Any) -> str:
        return str(one.table_name or one.map.group.name)

    held = collections.Counter(named(m).casefold() for m in maps)
    own = {p.resource_id: p.payload.table.name for p in packages if p.payload_kind == "TABLE"}
    taken = {name for name, count in held.items() if count == 1}
    result = []
    for one in maps:
        if held[named(one).casefold()] == 1:
            result.append(one)
            continue
        name = base = own.get(one.map.group.members[0].table_id) or named(one)
        number = 1
        while name.casefold() in taken:
            number += 1
            name = f"{base} {number}"
        taken.add(name.casefold())
        result.append(replace(one, table_name=name))
    return tuple(result)


def prepared(ready: Path, maps: Sequence[Any]) -> tuple[Any, ...]:
    """The maps whose table stands in the prepared copy: what Publish takes."""
    with closing(sqlite3.connect(f"{Path(ready).resolve().as_uri()}?mode=ro", uri=True)) as db:
        held = {(group, mark) for group, mark in db.execute("SELECT group_id,map_hash FROM topic_tables")} \
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='topic_tables'").fetchone() else set()
    return tuple(m for m in maps if (m.map.group.id, m.map.hash) in held)


def _unanswerable(readiness: Any, svc: Any) -> str:
    """Why no question about this table can ever be answered ("" = at least one month can): the same check every answer
    passes, tried before Publish."""
    whole = [b.reason for b in readiness.blocks if b.column_id == ALL and b.start is None]
    if whole:
        return " ".join(whole)
    date = readiness.date_column_id
    for first, after in readiness.proven.get(date, ()):
        while first < after:
            upto = min(add_months(first.replace(day=1), 1), after)
            if check_period(readiness, [date], first, upto, service=svc).state == "complete":
                return ""
            first = upto
    reasons = dict.fromkeys(b.reason for b in readiness.blocks)
    return " ".join(list(reasons)[:3]) or text(svc, "no_days")


def _one_plain_list(approved: Any) -> bool:
    """One table on its own whose lines the admin's answers neither replace nor drop: its rows as they are say the same."""
    group = approved.map.group
    return len(group.members) == 1 and group.correction.mode == "none" \
        and approved.map.delivery_policy.repeat_action == "keep_all"


def _used_tables(ready: Path, packages: Sequence[Envelope], maps: Sequence[Any], reasons: Mapping[str, str],
                 svc: Any, copies: frozenset[str] = frozenset(),
                 as_they_are: frozenset[str] = frozenset(), notes: Mapping[str, str] | None = None) -> None:
    """Every table the admin chose ends in exactly one place: used, a list that explains others, or left out with why."""
    member = {m.table_id for one in maps for m in one.map.group.members if m.state == "approved"}
    explains = {t.table_id for one in maps for rule in one.lookups for t in rule.targets}
    grouped = {m.table_id for one in maps for m in one.map.group.members if m.state != "excluded"}
    rows = []
    for package in packages:
        if package.payload_kind != "TABLE":
            continue
        table = package.resource_id
        # every table the admin did not leave out is in the layer; one that is counted in a topic stands there only
        role = "used" if table in member else "listed" if table in as_they_are else \
            "left" if table in reasons or table in copies else \
            "explains" if table in explains else "left" if table in grouped else "listed"
        why = (notes or {}).get(package.payload.table.name, "") if role != "left" \
            else reasons.get(table) or text(svc, "not_taken_in")
        rows.append((table, package.payload.table.name, role, why))
    with closing(sqlite3.connect(ready)) as db, db:
        db.execute("CREATE TABLE build_tables (table_id TEXT,name TEXT,role TEXT,reason TEXT)")
        db.executemany("INSERT INTO build_tables VALUES(?,?,?,?)", rows)


def used_tables(root: Path, svc: Any) -> tuple[tuple[str, str, str, str], ...]:
    """(table id, name, used | explains | left, why it is left out) of the last prepared Build."""
    path = file_of(root, svc, "ready_file")
    if not path.is_file():
        return ()
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='build_tables'").fetchone():
            return ()
        return tuple(db.execute("SELECT table_id,name,role,reason FROM build_tables ORDER BY name").fetchall())


def finish(root: Path, svc: Any, actor: str) -> str:
    """The answers become the execution map and the one table; the journal keeps what stays without figures."""
    root = Path(root)
    journal = BuildJournal(file_of(root, svc, "journal_file"))
    _outcome, packages, maps, failed = _decide_all(root, svc)
    held, records = held_columns(root), journal.answer_records()
    if held:  # the admin said what a held column is: from now on it is a column like the others
        confirmed = {i for q in _outcome.questions if q.kind == "mapping" and q.id in records
                     and records[q.id]["choice_id"] in ("yes", "without")
                     for c in q.choices if c.id == records[q.id]["choice_id"] for i in c.effect.target_ids}
        confirmed |= {i for m in maps for rule in m.lookups for t in rule.targets for i in t.value_column_ids}
        keep_held(root, {i: name for i, name in held.items() if i not in confirmed})
    ready = file_of(root, svc, "ready_file")
    shutil.copyfile(file_of(root, svc, "copy_file"), ready)
    unread = scan_answers.apply(ready, load_scans(root, svc), _outcome.questions, journal.answer_records())
    totals = total_lines.read(root)
    summed, left_rows, doubt = total_lines.remove(
        ready, packages, svc.engine_setting("sources_admin", "excel_total_words"),
        svc.engine_setting("generated_measures", "rate_words"), totals["answers"])
    total_lines.save(root, {"answers": totals["answers"], "doubt": doubt, "left": left_rows})
    undecided = {row["table_id"] for row in doubt}  # their totals give no number until the admin has answered
    names = {p_.resource_id: p_.payload.table.name for p_ in packages if p_.payload_kind == "TABLE"}
    reasons = {table: text(svc, "readings_do_not_fit") for tables in failed for table in tables}
    blocks: list[str] = [text(svc, "list_left_out", name=names.get(t, t), reason=why) for t, why in reasons.items()]
    used, as_they_are = [], set()
    answered = {key: record["choice_id"] for key, record in records.items()}
    states = question_states(_outcome.questions, answered)
    open_ = "open" in states.values()
    known = set(_published(root).get("tables") or ())  # a whole new table that is asked about waits too
    asked = {i for q in _outcome.questions if states[q.id] in ("open", "waiting")
             for c in q.choices for i in c.effect.target_ids}
    waiting = {p.resource_id for p in packages if open_ and known and p.payload_kind == "TABLE"
               and p.resource_id not in known and asked & {p.resource_id, *(c.resource.id for c in p.payload.columns)}}
    reasons.update({table: text(svc, "not_taken_in") for table in waiting})
    for approved in (m for m in maps if not waiting & {member.table_id for member in m.map.group.members}):
        result = materialize(ready, approved, service=svc)
        scan_answers.block(ready, approved, unread, result.readiness, svc)
        checked = reconcile(ready, approved, service=svc)
        if not checked.ok:  # which check failed: counts and names only, no value of the data
            logging.getLogger("autorag.build").warning("topic_counts_do_not_match %s", " | ".join(checked.failures))
        why = _unanswerable(result.readiness, svc) if checked.ok else text(svc, "counts_do_not_match")
        if not why:
            _close(ready, approved, undecided, result.readiness, svc)
            used.append(approved)
            blocks += [b.reason for b in result.readiness.blocks]
            continue
        with closing(sqlite3.connect(ready)) as db, db:
            db.execute("DELETE FROM topic_tables WHERE group_id=?", (approved.map.group.id,))
        if _one_plain_list(approved) and approved.map.group.members[0].table_id not in undecided:  # no topic table, but the list itself is there as the source holds it
            as_they_are.add(approved.map.group.members[0].table_id)
            continue
        for member in approved.map.group.members:
            reasons[member.table_id] = why
            blocks.append(text(svc, "list_left_out", name=names.get(member.table_id, member.table_id), reason=why))
    counted = {member.table_id for one in used for member in one.map.group.members}
    reasons.update({table: text(svc, "total_rows_open") for table in undecided - counted})
    as_they_are -= undecided
    if open_:  # what is new and waits is in no table
        with closing(sqlite3.connect(ready)) as db, db:
            db.executemany("DELETE FROM copy_layout WHERE column_id=?", [(i,) for i in held_columns(root)])
    copies = frozenset(i for q in _outcome.questions for c in q.choices
                       if c.effect.kind == "select_members" and c.id == answered.get(q.id)
                       and c.id in ("copy", "shorter", "longer") for i in c.effect.target_ids)
    notes = {name: text(svc, "total_lines_left", count=count) for name, count in summed.items()}
    _used_tables(ready, packages, used, reasons, svc, copies, frozenset(as_they_are), notes)
    # nothing answerable: the reasons are shown and Publish is not offered ("published" and then no answer cannot be)
    mark = layer_mark(used, ready, passages_of(root, svc)[2])  # no topic table stands: the others are still there
    if mark == NOTHING and maps:
        mark = NOTHING + combined_hash(maps)
    journal.set_ready(mark, tuple(dict.fromkeys(blocks)), actor)
    return mark


def _close(ready: Path, approved: Any, undecided: set, readiness: Any, svc: Any) -> None:
    """A table with a line the admin has not decided about gives no figure for its own period (all, if it has none)."""
    group = approved.map.group
    rows = []
    for member in group.members:
        if member.table_id not in undecided or member.state != "approved":
            continue
        start, after = ((member.period_start.date(), member.period_end.date()) if member.period_start is not None
                        else (None, None))
        rows.append(Block(ALL, start, after, "total_rows_open", text(svc, "total_rows_open")))
    readiness.blocks += rows
    with closing(sqlite3.connect(ready)) as db, db:
        db.executemany("INSERT INTO topic_blocks VALUES(?,?,?,?,?,?)",
                       [(b.column_id, b.start and b.start.isoformat(), b.end and b.end.isoformat(), b.code, b.reason,
                         group.id) for b in rows])


def compare(parts: Sequence[Sequence[Any]], factor: str, facts: CopyFacts, svc: Any) -> dict[str, Any]:
    """`parts`: (table id, column id, place in time, is it converted). The app's one comparison, over every row."""
    def setting(key: str):
        return svc.engine_setting("topic_table", key)

    made = []
    for table_id, column_id, order, converted in parts:
        try:
            values = [float(v) for v in facts.values(table_id, column_id) or () if v is not None]
        except ValueError:
            values = []
        times = float(factor) if converted else 1.0
        made.append(plausibility.Part(table_id, order, [v * times for v in values if v], sum(not v for v in values), times))
    found = plausibility.compare(
        made, least=int(setting("conversion_min_values")), distinct=int(setting("conversion_min_distinct")),
        far_ratio=float(setting("conversion_far_ratio")), better_margin=float(setting("conversion_better_margin")),
        spread_limit=float(setting("conversion_spread_limit")),
        usual_factors=[float(f) for f in setting("conversion_usual_factors")])
    return {"result": found.result, "typical": found.typical, "typical_others": found.typical_others}


def _conversion_figures(outcome: BuildOutcome, facts: CopyFacts, svc: Any) -> dict[str, str]:
    """For every unit question: what each offered factor would give, and one value of the converted month as it is."""
    periods = {m.id: m.period or m.name for g in outcome.groups for m in g.members}
    found: dict[str, str] = {}
    for question in outcome.questions:
        offered = [c for c in question.choices if c.effect.kind == "set_unit"]
        if not offered:
            continue
        later = set(offered[0].effect.target_ids)
        canonical = next(c for g in outcome.groups for c in g.canonicals
                         if later & {column.resource.id for column in c.members.values()})
        parts = sorted(((t, column.resource.id, periods[t], column.resource.id in later)
                        for t, column in canonical.members.items()), key=lambda part: part[2])
        first = next(part for part in parts if part[3])
        try:
            raw = [v for v in (float(x) for x in facts.values(first[0], first[1]) or () if x is not None) if v]
        except ValueError:
            raw = []
        found[question.id] = json.dumps({
            "parts": parts, "period": first[2], "before": statistics.median(raw) if raw else None,
            "by_factor": {c.effect.values[0].value: compare(parts, c.effect.values[0].value, facts, svc)
                          for c in offered}})
    return found
