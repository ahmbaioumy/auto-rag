"""Sequential resumable model runner for bounded Build units."""
from __future__ import annotations
import datetime as dt
import hashlib
import json
import re
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Protocol, Sequence

@dataclass(frozen=True)
class RunnerSetting:
    name: str
    default: int
    recommended: int
    allowed_range: str
    topic: str
    help_text: str

MAX_NO_PROGRESS = RunnerSetting("max_no_progress", 2, 2, "positive integer", "build_runner", "Repeated replies that make no continuation progress before the unit is refused.")

class ModelFailure(RuntimeError):
    def __init__(self, reason: str): self.reason = reason; super().__init__(reason)
class Model(Protocol):
    def complete(self, instruction: str, evidence: str, schema: object, limits: object) -> str | "ModelReply": ...
@dataclass(frozen=True)
class ModelReply:
    text: str
    usage: object | None = None
@dataclass(frozen=True)
class UnitPlan:
    id: str
    kind: str
    instruction: str
    evidence: str
    schema: object
    limits: object
@dataclass(frozen=True)
class UnitResult:
    value: object
    calls: int
    continuation: tuple[str, ...]
    usage: tuple[object, ...] = ()

@dataclass(frozen=True)
class Progress:
    total: int
    pending: int
    running: int
    succeeded: int
    blocked: int
    failed: int
    cancelled: int

class HandlerRegistry:
    def __init__(self): self._handlers: dict[str, Callable[..., Any]] = {}
    def register(self, kind: str, handler: Callable[..., Any]) -> None:
        if kind in self._handlers: raise ValueError("handler_already_registered")
        self._handlers[kind] = handler
    def handler(self, kind: str) -> Callable[..., Any]:
        try: return self._handlers[kind]
        except KeyError as exc: raise ModelFailure("unit_handler_missing") from exc

def progress(units: Sequence[object]) -> Progress:
    states = tuple(getattr(unit, "state") for unit in units)
    return Progress(len(states), states.count("pending"), states.count("running"), states.count("succeeded"), states.count("blocked"), states.count("failed"), states.count("cancelled"))

def plan_units(packages: Sequence[object], scope: Sequence[str], run_id: str) -> tuple[object, ...]:
    from autorag.engine.build_contract import WorkUnit
    from autorag.engine.source_package import Envelope, package_hash
    allowed = set(scope)
    units = []
    for package in sorted(packages, key=lambda item: str(getattr(item, "package_id"))):
        if not isinstance(package, Envelope) or package_hash(package) != package.package_hash: raise ValueError("invalid_source_package")
        resource_id = str(getattr(package, "resource_id"))
        if allowed and resource_id not in allowed: continue
        kind = {"TABLE": "READ_TABLE", "TEXT": "READ_TEXT"}.get(str(getattr(package, "payload_kind")))
        if kind is None: continue
        part = getattr(package, "part")
        units.append(WorkUnit(id=f"{getattr(package, 'package_id')}:{kind}:{part.index}", run_id=run_id, kind=kind,
                              input_hash=getattr(package, "package_hash"), dependency_ids=(), subject_ids=(resource_id,),
                              slice_ids=(f"{part.assembly_id}:{part.index}",), state="pending", attempts=0,
                              output_hash=None, error_code=None, started_at=None, finished_at=None))
    return tuple(units)

class BuildRunner:
    def __init__(self, model: Model, parse: Callable[[str], Any], validator: Callable[[Any], Any], max_no_progress: int):
        if max_no_progress < 1: raise ValueError("max_no_progress_must_be_positive")
        self.model, self.parse, self.validator = model, parse, validator
        self.max_no_progress = max_no_progress
        self._no_progress: dict[str, int] = {}
        self._cancelled = False
        self.usage: list[object] = []
        self.calls = 0
        self.repairs = 0
    def cancel(self) -> None:
        self._cancelled = True
        cancel = getattr(self.model, "cancel", None)
        if callable(cancel): cancel()
    def _complete(self, unit: UnitPlan) -> str:
        self.calls += 1
        response = self.model.complete(unit.instruction, unit.evidence, unit.schema, unit.limits)
        if self._cancelled: raise ModelFailure("cancelled")  # a reply that arrives after Stop is thrown away
        if isinstance(response, ModelReply) and response.usage is not None: self.usage.append(response.usage)
        return response.text if isinstance(response, ModelReply) else response
    def run(self, unit: UnitPlan, retry_scheduled: bool = False, remaining: tuple[str, ...] = ()) -> UnitResult:
        if self._cancelled: raise ModelFailure("cancelled")
        calls = 0
        while True:
            if self._cancelled: raise ModelFailure("cancelled")
            try:
                text = self._complete(unit)
                calls += 1
            except ModelFailure:
                if not retry_scheduled or self._cancelled: raise
                retry_scheduled = False
                continue
            try:
                value = self.validator(self.parse(text))
                break
            except (ValueError, TypeError, KeyError):
                if calls > 1: raise ModelFailure("malformed_reply_after_repair")
                self.repairs += 1
                repair = UnitPlan(unit.id, unit.kind, unit.instruction + "\nReturn a corrected response matching the schema.", unit.evidence, unit.schema, unit.limits)
                text = self._complete(repair)
                calls += 1
                try: value = self.validator(self.parse(text))
                except (ValueError, TypeError, KeyError) as exc: raise ModelFailure("malformed_reply_after_repair") from exc
                break
        next_remaining = tuple(getattr(value, "remaining", ()))
        if next_remaining and next_remaining == remaining:
            self._no_progress[unit.id] = self._no_progress.get(unit.id, 0) + 1
            if self._no_progress[unit.id] >= self.max_no_progress: raise ModelFailure("MODEL_INCOMPLETE")
        else:
            self._no_progress[unit.id] = 0
        return UnitResult(value, calls, next_remaining, tuple(self.usage))

    def run_remaining(self, first: UnitPlan, make_slice: Callable[[tuple[str, ...]], UnitPlan], retry_scheduled: bool = False) -> tuple[UnitResult, ...]:
        results = []
        plan = first
        remaining: tuple[str, ...] = ()
        while True:
            result = self.run(plan, retry_scheduled=retry_scheduled, remaining=remaining)
            results.append(result)
            remaining = result.continuation
            if not remaining: return tuple(results)
            plan = make_slice(remaining)


class StepTooSlow(ModelFailure):
    """One named step of the Build ran longer than the admin allows: the Build stops and names it."""

    def __init__(self, step: str):
        super().__init__("step_too_slow")
        self.step = step


class StepClock:
    """The upper time of one step. Looked at before every call to the AI and every read of the data, so no step goes on
    without end; `taken` keeps what each step needed."""

    def __init__(self, limit: float, taken: list[tuple[str, float]]):
        self.limit, self.taken = float(limit), taken
        self.step, self.began = "", time.monotonic()

    def begin(self, step: str) -> None:
        self.end()
        self.step, self.began = step, time.monotonic()

    def end(self) -> None:
        if self.step:
            self.check()
            self.taken.append((self.step, round(time.monotonic() - self.began, 1)))
            self.step = ""

    def left(self) -> float:
        return self.limit - (time.monotonic() - self.began)

    def check(self) -> None:
        if self.step and self.left() < 0:
            raise StepTooSlow(self.step)


class _ClockedModel:
    def __init__(self, model: Model, clock: StepClock):
        self.model, self.clock = model, clock

    def complete(self, instruction, evidence, schema, limits):
        self.clock.check()
        if isinstance(limits, dict) and "timeout" in limits:  # no single call waits longer than the step may still take
            limits = {**limits, "timeout": min(limits["timeout"], max(1, int(self.clock.left()) + 1))}
        try:
            return self.model.complete(instruction, evidence, schema, limits)
        finally:
            self.clock.check()

    def __getattr__(self, name):
        return getattr(self.model, name)


class _ClockedFacts:
    """The same facts; every question to the data first looks at the clock."""

    def __init__(self, facts: Any, clock: StepClock):
        self._facts, self._clock = facts, clock

    def __getattr__(self, name):
        value = getattr(self._facts, name)
        if not callable(value):
            return value

        def asked(*args, **kwargs):
            self._clock.check()
            return value(*args, **kwargs)

        return asked


@dataclass
class Stats:
    calls: int = 0
    repairs: int = 0
    failed_units: list[tuple[str, str]] = field(default_factory=list)
    reused_units: int = 0
    seconds: list[float] = field(default_factory=list)  # one entry per call
    usage: list[object] = field(default_factory=list)
    steps: list[tuple[str, float]] = field(default_factory=list)  # (step, seconds)


class _Timed:
    def __init__(self, model: Model, stats: Stats): self.model, self.stats = model, stats
    def complete(self, instruction, evidence, schema, limits):
        began = time.monotonic()
        try: return self.model.complete(instruction, evidence, schema, limits)
        finally: self.stats.seconds.append(time.monotonic() - began)


@dataclass(frozen=True)
class Call:
    """One request of a unit, for the items still open."""
    evidence: str
    schema: object
    validate: Callable[[str], Any]  # reply text -> checked reply with `.remaining`; ValueError = malformed


def input_hash(instruction: str, call: Call) -> str:
    body = json.dumps([instruction, call.evidence, call.schema], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def run_unit(journal: Any, run_id: str, unit_id: str, kind: str, model: Model, instruction: str,
             handles: tuple[str, ...], make: Callable[[tuple[str, ...]], Call], limits: object, max_no_progress: int,
             stats: Stats, claims: Callable[[list[Any]], Sequence[tuple[str, str]]] = lambda replies: (),
             stopped: Callable[[], bool] = lambda: False) -> list[dict] | None:
    """One journalled unit with its continuations. Returns the checked replies as data, or None when the unit failed.
    A succeeded unit with the same input is not asked again; a stop leaves it pending."""
    first = make(handles)
    digest = input_hash(instruction, first)
    stored = journal.unit_output(unit_id, digest)
    if stored is not None:
        stats.reused_units += 1
        return json.loads(stored)
    journal.add_unit(unit_id, run_id, kind, digest)
    if stopped(): raise ModelFailure("cancelled")
    journal.mark_running(unit_id)
    runner = BuildRunner(_Timed(model, stats), parse=lambda text: text, validator=lambda value: value,
                         max_no_progress=max_no_progress)
    replies: list[Any] = []
    remaining, call = handles, first
    try:
        while True:
            runner.validator = call.validate
            result = runner.run(UnitPlan(unit_id, kind, instruction, call.evidence, call.schema, limits),
                                retry_scheduled=True, remaining=remaining)
            replies.append(result.value)
            remaining = result.continuation
            if stopped(): raise ModelFailure("cancelled")
            if not remaining: break
            call = make(remaining)
    except ModelFailure as failure:
        if failure.reason in ("cancelled", "step_too_slow"):
            journal.transition_unit(unit_id, "pending", "stopped")
            raise
        stats.failed_units.append((unit_id, failure.reason))
        journal.transition_unit(unit_id, "failed", failure.reason)
        return None
    finally:
        stats.calls += runner.calls
        stats.repairs += runner.repairs
        stats.usage += runner.usage
    data = [reply.model_dump(mode="json") for reply in replies]
    journal.checkpoint_unit(unit_id, run_id, kind, digest, json.dumps(data, ensure_ascii=False), claims=claims(replies))
    return data



@dataclass
class BuildOutcome:
    claims: list
    groups: list
    questions: tuple
    statements: list
    unassigned: tuple
    findings: Any = None
    units: tuple = ()  # several unlike tables: (findings, question ids) of each; empty = the one of `findings`


def supported_claims(claims: Sequence[Any]) -> tuple[dict[str, dict[str, str]], dict[str, tuple[str, ...]]]:
    """Only what passed the checks is carried forward: resource id -> {field: text}, table id -> identity columns."""
    texts: dict[str, dict[str, str]] = {}
    identity: dict[str, tuple[str, ...]] = {}
    for claim in claims:
        if claim.validation != "supported" or claim.value is None: continue
        if claim.field == "identity": identity[claim.subject_ids[0]] = tuple(claim.value.value)
        else: texts.setdefault(claim.subject_ids[0], {})[claim.field] = str(claim.value.value)
    return texts, identity


def register_chain(registry: HandlerRegistry) -> None:
    """READ, CONNECT and ASK. Later steps (MATERIALIZE, CARDS_INDEX, PUBLISH) register themselves the same way."""
    from autorag.engine import build_connect, build_decide, build_questions, build_read
    registry.register("READ_TABLE", build_read.read_table)
    registry.register("READ_TEXT", build_read.read_text)
    registry.register("CONNECT_COLUMNS", build_connect.connect)
    registry.register("CONNECT_TEXT", build_connect.connect_text)
    registry.register("ASK", build_questions.make_questions)
    registry.register("DECIDE", build_decide.decide)


def checked_units(claims: list[Any], groups: Sequence[Any], facts: Any, settings: Any) -> list[Any]:
    """A unit that the values themselves speak against is not taken: after a change seen in the values the earlier unit no
    longer holds, and a typical value too large for the unit of time is asked about."""
    said = {c.subject_ids[0]: str(c.value.value).strip().casefold() for c in claims
            if c.field == "unit" and c.value is not None}
    sizes = {str(k).casefold(): float(v) for k, v in settings["unit_sizes"].items()}
    doubted: set[str] = set()
    for group in groups:
        for canonical in group.canonicals:
            order = list(canonical.members)
            for change in canonical.changes:
                if change.kind != "unit" or change.factor in (None, 1.0):
                    continue
                before = said.get(canonical.members[change.before_table].resource.id)
                for table_id in order[order.index(change.after_table):]:
                    column_id = canonical.members[table_id].resource.id
                    if before and said.get(column_id) == before:
                        doubted.add(column_id)
            for table_id, column in canonical.members.items():
                size = sizes.get(said.get(column.resource.id, ""))
                values = facts.numbers(table_id, column.resource.id) if size and size >= 3600 else ()
                if values and sorted(values)[len(values) // 2] * size > TIME_CEILING_SECONDS:
                    doubted.add(column.resource.id)
    return [c.model_copy(update={"value": None, "unknown_reason": "the values speak against it", "validation": "pending"})
            if c.field == "unit" and c.subject_ids[0] in doubted else c for c in claims]


_SAYS_NOTHING = re.compile(r"[^\W\d_]{0,3}[\W_]?\d+|[^\W\d_]")  # f1, col_3, x: a place, not a word


def no_guessed_names(claims: list[Any], groups: Sequence[Any], facts: Any, said: Sequence[Any], limit: int) -> list[Any]:
    """A field whose names say nothing (f1) and for which there is no other evidence gets no meaning from the AI: no
    comment, no document that names it, no key or link, no value a person can read. It is shown as not understood."""
    from autorag.engine.build_findings import readable
    from autorag.engine.build_texts import mention

    silent: set[str] = set()
    for group in groups:
        payloads = [m.package.payload for m in group.members]
        linked = {c for p in payloads for key in p.keys for c in key.columns}
        linked |= {c for p in payloads for link in p.links for c in link.left_columns}
        for canonical in group.canonicals:
            columns = canonical.members.items()
            if not all(_SAYS_NOTHING.fullmatch(name) for name in canonical.names) or any(
                    c.comment or c.resource.id in linked for _t, c in columns):
                continue
            if any(mention(name, passage.text) is not None if len(name) > 1 else re.search(rf"(?<!\w){re.escape(name)}(?!\w)",
                   passage.text) for name in canonical.names for passage in said):
                continue
            if hasattr(facts, "codes") and any(readable(value) for table_id, c in columns
                                               for value in facts.codes(table_id, c.resource.id, limit) or ()):
                continue
            silent.update(c.resource.id for _t, c in columns)
    return [c.model_copy(update={"value": None, "unknown_reason": "not understood", "validation": "pending"})
            if c.field == "meaning" and c.subject_ids[0] in silent else c for c in claims]


TIME_CEILING_SECONDS = 200 * 3600.0  # one line of a list rarely holds more than 200 hours


def _days_held(tables: Mapping[str, Any], facts: Any) -> dict[str, dict[str, tuple]]:
    """Per list the first and last day of each of its date columns (text that reads as days counts too)."""
    ranged = getattr(facts, "date_range", None)
    found: dict[str, dict[str, tuple]] = {}
    for table_id, package in tables.items() if ranged else ():
        examples = {p.column_id: [item.lexical for item in p.examples] for p in package.payload.profiles}
        for column in package.payload.columns:
            seen = examples.get(column.resource.id, [])
            if column.type.kind in ("date", "datetime") or column.type.kind == "text" and seen and all(
                    _reads_as_day(value) for value in seen):
                held = ranged(table_id, column.resource.id)
                if held:
                    found.setdefault(table_id, {})[column.resource.name.casefold()] = held
    return found


def _reads_as_day(value: str) -> bool:
    try:
        return bool(dt.date.fromisoformat(value[:10]))
    except ValueError:
        return False


def build_chain(work: Any, packages: Sequence[Any], facts: Any = None, *, allowed: frozenset[str] | None = None,
                read_scope: frozenset[str] | None = None, scan_cells: Sequence[Any] = (),
                metadata_entries: Sequence[Any] = ()) -> BuildOutcome:
    """INVENTORY, CANDIDATES, READ, CONNECT, ASK over the permitted packages. Stop raises ModelFailure("cancelled");
    the same call again goes on where it was."""
    from autorag.engine.build_connect import PackageFacts
    from autorag.engine.build_findings import ordered, survey
    from autorag.engine.build_periods import resolve
    from autorag.engine.build_read import VAGUE
    from autorag.engine.build_texts import passages
    from autorag.engine.build_takeover import SHOWN, plan, read_again, taken_claims
    from autorag.engine.group_candidates import candidate_tables_from_packages, dated, left_out, same_days, score_candidates
    from autorag.engine.package_render import tables_of
    from autorag.engine.build_prompts import texts as words

    clock = StepClock(work.settings["step_seconds"], work.stats.steps)
    work = replace(work, model=_ClockedModel(work.model, clock))

    def step(key: str, **values: Any) -> None:
        clock.begin(words()[key].format(**values))

    registry = HandlerRegistry()
    register_chain(registry)
    tables = {p.resource_id: p for p in tables_of(packages, allowed)}
    texts = [p for p in packages if p.payload_kind == "TEXT" and (allowed is None or p.resource_id in allowed)]
    inventory = hashlib.sha256(json.dumps(sorted(p.package_hash for p in (*tables.values(), *texts))).encode("utf-8")).hexdigest()
    work.journal.create_run(work.run_id, inventory)
    work.journal.recover_running()
    facts = _ClockedFacts(facts or PackageFacts(tuple(tables.values())), clock)
    described = candidate_tables_from_packages(tuple(tables.values()))
    apart = same_days(described, _days_held(tables, facts))
    candidates = score_candidates(described, apart=apart)
    # no series of like lists: every list stands for itself, none is pulled into another one
    main, doubtful = left_out(described, candidates.groups, apart=apart) if candidates.groups else ((), ())
    wanted_groups = [(c.member_ids, ()) for c in candidates.groups if not set(c.member_ids) & set(main)
                     and not set(c.member_ids) & set(doubtful)]
    if main and (doubtful or any(set(c.member_ids) & set(main) for c in candidates.groups)):
        wanted_groups.insert(0, ((*main, *doubtful), doubtful))
    held = {i for member_ids, _unsure in wanted_groups for i in member_ids}
    # every other list that records something over time is a group of its own: nothing disappears silently
    wanted_groups += [((t.id,), ()) for t in described if t.id not in held and dated(t)]

    claims: list[Any] = []
    statements: list[Any] = []
    scope = {i: p for i, p in tables.items() if read_scope is None or i in read_scope}
    takes = plan(scope, facts, work.settings) if work.settings["take_over"] and hasattr(facts, "profile") else {}
    retried: dict[str, str] = {}
    for table_id in sorted(scope, key=lambda i: (tables[i].payload.table.name, i)) if not takes else takes:
        take = takes.get(table_id)
        step("BUILD-S-READ-TABLE", name=tables[table_id].payload.table.name)
        if take is None:
            claims += registry.handler("READ_TABLE")(work, tables[table_id])
            continue
        read_again(take, claims, retried)
        if take.read or take.table_level:
            claims += registry.handler("READ_TABLE")(work, tables[table_id], take.read, take.table_level)
        claims += taken_claims(work.run_id, table_id, take, claims, tables)
    differs = {column_id: why for take in takes.values() for column_id, why in take.differs.items() if why in SHOWN}
    for number, package in enumerate(texts, 1):
        step("BUILD-S-READ-TEXT", number=number)
        found_claims, found = registry.handler("READ_TEXT")(work, package)
        claims += found_claims
        statements += found
    from autorag.engine.metadata_bindings import PREFIX, confirmed_claims, told
    if metadata_entries:
        claims.extend(confirmed_claims(metadata_entries, packages))
    meanings, identity = supported_claims(claims)

    groups = []
    for member_ids, unsure in wanted_groups:
        step("BUILD-S-CONNECT")
        group = registry.handler("CONNECT_COLUMNS")(work, tables, member_ids, facts, meanings, identity, differs)
        group = replace(group, doubtful=unsure)
        if statements:
            step("BUILD-S-LINK-TEXT")
            links = registry.handler("CONNECT_TEXT")(work, statements, group, meanings)
            group = replace(group, text_links=links)
        groups.append(group)

    groups, unsure_periods = resolve(groups, facts, float(work.settings["period_share"]),
                                     int(work.settings["partial_gap_days"]))
    step("BUILD-S-CHECK")
    claims = checked_units(claims, groups, facts, work.settings)
    listed = [c for c in claims if c.id.startswith(PREFIX)]  # the admin's own word is no guess
    claims = no_guessed_names([c for c in claims if not c.id.startswith(PREFIX)], groups, facts, passages(texts),
                              int(work.settings["max_codes"])) + listed
    said_by_admin = told(claims)
    meanings, identity = supported_claims(claims)
    over_time = {t.id for t in described if dated(t)}
    activities = [g for g in ordered(groups) if any(m.period or m.id in over_time for m in g.members)]
    def surveyed(unit):
        return survey(unit, meanings, tables, facts if hasattr(facts, "rows") else None, work.settings, statements,
                      passages(texts), [link for group in unit for link in group.text_links], told=said_by_admin)

    # a list that another one points to, or that spells out its codes, explains: it is no activity of its own
    own: list[tuple[Any, Any]] = []
    explaining: set[str] = set()
    # beside a series over time, only a list held once is a topic of its own: further series and the same list of several
    # databases stay as they were (named on the ready page when they are not used)
    if any(g.series for g in activities):
        activities = activities[:1] + [g for g in activities[1:] if len(g.members) == 1]
    for group in activities if len(activities) > 1 else ():
        if own and {m.name for m in group.members} <= explaining:
            continue
        found = surveyed([group])
        own.append((group, found))
        explaining |= set(found.link_targets) | set(found.used_lists)
    several = len(own) > 1
    units: list[tuple[Any, list[Any]]] = []
    questions_by_id: dict[str, Any] = {}
    for unit, findings in [([g], f) for g, f in own] if several else [(groups, surveyed(groups))]:
        inside = {m.id for g in unit for m in g.members}
        findings.vague = tuple(c.subject_ids[0] for c in claims if c.field == "unit" and c.unknown_reason == VAGUE
                              and "unit" not in said_by_admin.get(c.subject_ids[0], {}))
        findings.periods = [u for u in unsure_periods if not several or u.table_id in inside]
        findings.taken = sum(len(take.taken) for table_id, take in takes.items() if not several or table_id in inside)
        step("BUILD-S-ASK")
        asked = registry.handler("ASK")(unit, meanings, work.settings, findings, scan_cells)
        renamed: dict[str, str] = {}
        ids = []
        for question in asked:
            # two groups can ask under one id about different columns (depot_id of shipments, of returns): each keeps its own
            question = question.model_copy(update={"dependencies": tuple(
                d.model_copy(update={"id": renamed.get(d.id, d.id)}) for d in question.dependencies)})
            held = questions_by_id.get(question.id)
            if held is not None and (held.proposal_hash, held.subject_ids, held.dependencies) != \
                    (question.proposal_hash, question.subject_ids, question.dependencies):
                renamed[question.id] = question.id + ":" + hashlib.sha256("|".join(sorted(inside)).encode("utf-8")).hexdigest()[:8]
                question = question.model_copy(update={"id": renamed[question.id]})
            questions_by_id.setdefault(question.id, question)
            ids.append(question.id)
        units.append((findings, ids))
    questions = tuple(questions_by_id.values())
    findings = units[0][0]
    work.journal.replace_questions((q.id, q.proposal_hash, q.model_dump_json()) for q in questions)
    clock.end()
    return BuildOutcome(claims, groups, questions, statements, candidates.unassigned_ids, findings,
                        tuple((f, tuple(ids)) for f, ids in units) if several else ())
