"""The run directory of the new Build: what the review pages and DECIDE read after the Build has ended.

It holds the journal, the complete copy, the source packages and a small note with the run id. The Build's findings are not
stored a second time: DECIDE plays the Build again from a copy of the journal (no AI is asked) and goes on only when it
asks exactly the questions the admin answered."""
from __future__ import annotations

import datetime as dt
import json
import shutil
import sqlite3
import statistics
import tempfile
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from autorag.engine import plausibility, private_codes, scan_answers
from autorag.engine.build_contract import Answer
from autorag.engine.build_decide import decide
from autorag.engine.build_facts import CopyFacts
from autorag.engine.build_journal import BuildJournal
from autorag.engine.build_prompts import COMMON, KINDS, Instructions, settings
from autorag.engine.build_read import Work
from autorag.engine.build_runner import BuildOutcome, ModelFailure, Stats, build_chain
from autorag.engine.copy_writer import NOT_ONE_MOMENT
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


def _set_by_admin(svc: Any) -> dict[str, Any]:
    """The Build's settings and instruction texts as they are now; kept with the run, so a replay asks the same."""
    instructions = Instructions(prompt_loader=svc.load_prompt)
    return {"settings": {key: svc.engine_setting("build", key) for key in settings()},
            "prompts": {f"build_{kind}_prompt": instructions.get(kind) for kind in KINDS if kind != COMMON}}


def _work(run_id: str, journal: BuildJournal, model: Any, tokenizer: Callable[[str], Any], stopped, stats,
          used: Mapping[str, Any]) -> Work:
    return Work(run_id=run_id, journal=journal, model=model,
                instructions=Instructions(prompt_loader=used["prompts"].__getitem__),
                settings=settings(used["settings"]), tokenizer=tokenizer, stats=stats, stopped=stopped)


def execute(root: Path, svc: Any, packages: Sequence[Envelope], model: Any, tokenizer: Callable[[str], Any], *,
            run_id: str, stopped: Callable[[], bool] = lambda: False,
            inputs: Mapping[str, Any] | None = None, scan_cells: Sequence[Mapping[str, Any]] = ()) -> tuple[BuildOutcome, Stats]:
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
    used = _set_by_admin(svc)
    file_of(root, svc, "scan_file").write_text(json.dumps(list(scan_cells), ensure_ascii=False), encoding="utf-8")
    outcome = build_chain(_work(run_id, journal, model, tokens, stopped, stats, used), packages, facts,
                          scan_cells=scan_cells)
    file_of(root, svc, "packages_file").write_text(
        "".join(p.model_dump_json() + "\n" for p in packages), encoding="utf-8")
    file_of(root, svc, "run_file").write_text(
        json.dumps({**(inputs or {}), **used, "run_id": run_id, "tokens": counted}), encoding="utf-8")
    journal.set_figures(_conversion_figures(outcome, facts, svc))
    return outcome, stats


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
        outcome = build_chain(_work(run["run_id"], BuildJournal(again), _Silent(), tokens, lambda: False, Stats(), run),
                              packages, facts, scan_cells=load_scans(root, svc))
    held = {(q["id"], q["proposal_hash"]) for q in (json.loads(p) for p, _s in BuildJournal(journal_file).questions())}
    if held != {(q.id, q.proposal_hash) for q in outcome.questions}:
        raise RunError("build_changed")
    return outcome


def approve(root: Path, svc: Any) -> tuple[BuildOutcome, tuple[Envelope, ...], Any]:
    """(what the Build found, its packages, the approved map the admin's answers give; the first one of several)."""
    outcome, packages, maps = approve_all(root, svc)
    return outcome, packages, maps[0]


def combined_hash(maps: Sequence[Any]) -> str:
    return maps[0].map.hash if len(maps) == 1 else sha256_hex("|".join(m.map.hash for m in maps).encode("utf-8"))


def approve_all(root: Path, svc: Any) -> tuple[BuildOutcome, tuple[Envelope, ...], tuple[Any, ...]]:
    """(what the Build found, its packages, one approved map for each group of like tables)."""
    root = Path(root)
    if not key_matches(root, svc):
        raise RunError("private_key_changed")
    journal = BuildJournal(file_of(root, svc, "journal_file"))
    outcome = replay(root, svc)
    packages = load_packages(root, svc)
    asked = {q.id for q in outcome.questions}
    answers = {key: Answer(decision_ids=(), **{**record, "verbatim": record["verbatim"] or record["choice_id"]})
               for key, record in journal.answer_records().items() if key in asked}
    facts = CopyFacts(file_of(root, svc, "copy_file"), private_columns(packages))
    # who and when as the answers say it: the same answers give the same map, whenever and by whomever it is read again
    last = max(answers.values(), key=lambda a: a.time, default=None)
    at = last.time if last else dt.datetime.now(dt.timezone.utc)
    by_id = {q.id: q for q in outcome.questions}
    units = [replace(outcome, findings=found, questions=tuple(by_id[i] for i in ids), units=())
             for found, ids in outcome.units] or [outcome]
    maps = tuple(decide(unit, {q.id: answers[q.id] for q in unit.questions if q.id in answers}, packages, facts,
                        actor=last.actor_id if last else "", at=at) for unit in units)
    return outcome, packages, maps


def finish(root: Path, svc: Any, actor: str) -> str:
    """The answers become the execution map and the one table; the journal keeps what stays without figures."""
    root = Path(root)
    journal = BuildJournal(file_of(root, svc, "journal_file"))
    _outcome, _packages, maps = approve_all(root, svc)
    ready = file_of(root, svc, "ready_file")
    shutil.copyfile(file_of(root, svc, "copy_file"), ready)
    unread = scan_answers.apply(ready, load_scans(root, svc), _outcome.questions, journal.answer_records())
    blocks: list[str] = []
    for approved in maps:
        result = materialize(ready, approved, service=svc)
        scan_answers.block(ready, approved, unread, result.readiness, svc)
        blocks += [b.reason for b in result.readiness.blocks]
        if not reconcile(ready, approved, service=svc).ok:
            raise RunError("counts_do_not_match")
    journal.set_ready(combined_hash(maps), tuple(dict.fromkeys(blocks)), actor)
    return combined_hash(maps)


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
