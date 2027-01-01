"""DECIDE: the admin's answers, and nothing else, become the execution map.

What was answered "yes" is approved; what was not answered, not known or refused stays unapproved, and the checks of the
map then block exactly what depends on it. No AI is asked here."""
from __future__ import annotations

import datetime as dt
import json
from decimal import Context, Decimal, InvalidOperation
from typing import Any, Mapping, Sequence

from autorag.engine import generated_measures as gm
from autorag.engine.metadata_bindings import told
from autorag.engine.build_contract import (
    Answer, CoverageRule, DeliveryPolicy, ExecutionMap, NumericEncoding, PeriodBinding, Question,
)
from autorag.engine.build_findings import padded_codes
from autorag.engine.build_periods import name_period, span as month_span
from autorag.engine.build_questions import question_states
from autorag.engine.build_prompts import texts
from autorag.engine.execution_map import AmountRule, ApprovedMap, LookupColumn, LookupRule, LookupTarget
from autorag.engine.knowledge_model import canonical_json, sha256_hex
from autorag.engine.source_package import (
    Decision, Dependency, Envelope, Evidence, Grain, Presence, Rights, Scalar, TypeSpec, Version,
)
from autorag.engine.topic_group import (
    CanonicalColumn, CodePair, CorrectionRule, GroupCard, IdentityRule, Mapping as ColumnMapping, Member, group_hash,
    validate_group,
)

_EXACT = Context(prec=60)
_NUMBERS = ("int", "decimal", "float64", "bool")


class DecideError(ValueError):
    """An answer that does not belong to the question it was given for."""


def map_hash(execution: ExecutionMap) -> str:
    body = execution.model_dump(mode="json")
    body["hash"] = ""
    return sha256_hex(canonical_json(body))


def verify(approved: ApprovedMap, packages: Sequence[Envelope]) -> None:
    """The map is the one that was decided: both hashes hold and every reference exists in the packages."""
    validate_group(approved.map.group, _of_members(approved.map.group, packages))
    if approved.map.hash != map_hash(approved.map):
        raise DecideError("map_hash_mismatch")


def _of_members(group: GroupCard, packages: Sequence[Envelope]) -> list[Envelope]:
    wanted = {m.table_id for m in group.members}
    return [p for p in packages if p.resource_id in wanted]


def _type(kind: str, places: int = 0) -> TypeSpec:
    exact = kind == "decimal"
    return TypeSpec(kind=kind, native_name=kind, precision=18 if exact else None, scale=min(places, 18) if exact else None,
                    max_length=None, timezone=None, collation=None)


def _plain(number: Decimal) -> str:
    return format(number.normalize(_EXACT), "f")


def _places(number: Decimal) -> int:
    return max(0, -number.normalize(_EXACT).as_tuple().exponent)


class _Answers:
    def __init__(self, questions: Sequence[Question], answers: Mapping[str, Answer]):
        self.questions = tuple(questions)
        by_id = {q.id: q for q in self.questions}
        for key, answer in answers.items():
            question = by_id.get(key)
            if question is None or answer.question_id != key or answer.proposal_hash != question.proposal_hash:
                raise DecideError("answer_for_another_question")
            if answer.choice_id not in {c.id for c in question.choices}:
                raise DecideError("unknown_choice")
            if answer.choice_id == "other" and answer.confirmed_patch_hash != sha256_hex(answer.verbatim):
                raise DecideError("own_words_not_confirmed")
        self.answers = dict(answers)
        self.states = question_states(self.questions, {k: a.choice_id for k, a in self.answers.items()})

    def choice(self, question: Question) -> str | None:
        return self.answers[question.id].choice_id if self.states[question.id] == "answered" else None

    def chosen(self, question: Question):
        picked = self.choice(question)
        return next((c for c in question.choices if c.id == picked), None)

    def own(self, question: Question) -> dict[str, Any]:
        """What the admin typed under "Something else", already read into fields and confirmed."""
        if self.choice(question) != "other":
            return {}
        try:
            value = json.loads(self.answers[question.id].verbatim)
        except ValueError:
            return {}
        return value if isinstance(value, dict) else {}


class _Decisions:
    def __init__(self, given: _Answers, actor: str, at: dt.datetime, locator):
        self.given, self.actor, self.at, self.locator = given, actor, at, locator

    def evidence(self, question: Question) -> tuple[Evidence, ...]:
        return question.evidence or (Evidence(content_id=question.id, content_hash=question.proposal_hash,
                                              locator=self.locator, quote=None),)

    def yes(self, question: Question) -> Decision:
        return Decision(id=f"decision:{question.id}", state="approved", actor_id=self.actor, decided_at=self.at,
                        answer_verbatim=self.given.answers[question.id].verbatim, proposal_hash=question.proposal_hash,
                        evidence=self.evidence(question),
                        dependencies=(Dependency(kind="decision", id=question.id, revision=question.proposal_hash),))

    def alone(self, column_id: str, package: Envelope) -> Decision:
        """A field of a list that stands alone: nothing it could differ from, so nothing was asked."""
        return Decision(id=f"alone:{column_id}", state="approved", actor_id=self.actor, decided_at=self.at,
                        answer_verbatim=None, proposal_hash=sha256_hex(column_id), evidence=(),
                        dependencies=(Dependency(kind="content", id=package.package_id, revision=package.package_hash),))

    def open(self, name: str) -> Decision:
        return Decision(id=f"open:{name}", state="proposed", actor_id=None, decided_at=None, answer_verbatim=None,
                        proposal_hash=sha256_hex(name), evidence=(), dependencies=())


class _Column:
    def __init__(self, private: bool, members: dict):
        self.members = members  # table id -> source column
        self.id = f"canon:{next(iter(members.values())).resource.id}"
        self.name = next(iter(members.values())).resource.name
        self.private = private
        self.factor: dict[str, Decimal] = {t: Decimal(1) for t in members}  # table id -> what its values are times
        self.codes: dict[str, dict[str, str]] = {}  # table id -> {written: meant}
        self.held: set[str] = set()  # tables whose values wait for an answer
        self.yes: list[Question] = []
        self.refused = False
        self.paged = False
        self.marker = False

    def ids(self) -> set[str]:
        return {c.resource.id for c in self.members.values()}

    def tables_of(self, column_ids) -> list[str]:
        return [t for t, c in self.members.items() if c.resource.id in column_ids]


def _columns(topic, given: _Answers) -> list[_Column]:
    """The app's joined columns, split where a rename was not confirmed and joined where one was."""
    order = {m.id: number for number, m in enumerate(topic.members)}
    found = [_Column(c.private, dict(c.members)) for c in topic.canonicals]

    def make(like: _Column, members: dict) -> _Column:
        column = _Column(like.private, {t: members[t] for t in sorted(members, key=order.get)})
        column.yes = list(like.yes)
        return column

    renames = [q for q in given.questions if q.kind == "mapping" and any(
        c.id == "no" and c.effect.values and c.effect.values[0].value == "rename" for c in q.choices)]
    for question in renames:
        no = next(c for c in question.choices if c.id == "no")
        targets = set(no.effect.target_ids)
        extras = {value.value for value in no.effect.values[1:]}
        touched = [c for c in found if c.ids() & targets]
        if not touched:
            continue
        if given.choice(question) == "yes":
            members: dict = {}
            for column in touched:
                members.update(column.members)
            joined = make(touched[0], members)
            joined.yes = list(dict.fromkeys([q for c in touched for q in c.yes] + [question]))
            found = [c for c in found if c not in touched]
            found.append(joined)
            continue
        for column in touched:  # not confirmed: the doubtful names stand alone
            apart = {c.resource.name for c in column.members.values() if not extras or c.resource.id in extras}
            if not apart or (extras and len(apart) == len({c.resource.name for c in column.members.values()})):
                continue
            pieces: dict[str | None, dict] = {}
            for table_id, source in column.members.items():
                pieces.setdefault(source.resource.name if source.resource.name in apart else None, {})[table_id] = source
            found.remove(column)
            found += [make(column, members) for members in pieces.values()]
    return found


def _alone(topic, given: _Answers, findings, columns, held: frozenset[str] = frozenset()) -> set[str]:
    """The fields of a single list that no question is about: they need no answer to be used."""
    if len(topic.members) != 1:
        return set()
    asked: set[str] = set()
    markers: dict[str, set[str]] = {}
    for question in given.questions:
        if any(c.id == "without" for c in question.choices):  # about the wording of a reading, not about using the field
            continue
        for choice in question.choices:
            if choice.effect.kind == "set_codes" or (question.kind in ("mapping", "conflict", "codes")):
                asked.update(choice.effect.target_ids)
            if choice.effect.kind == "set_correction_rule":
                markers.setdefault(choice.id, set()).update(choice.effect.target_ids)
    asked |= markers.get("replace", set()) - markers.get("both", set())  # the field that marks a later line
    changed = {c.id for c in topic.canonicals if c.changes or len(c.names) != 1}
    return {c.id for c in columns if not c.refused and not c.yes and c.id not in findings.code_pages
            and c.id not in changed and not c.ids() & (asked | held)}


def _line_key(columns: Sequence["_Column"], member_ids: Sequence[str], facts: Any, numbers: bool = True) -> list["_Column"]:
    """The fewest columns that together tell every line of every list apart: days and times, texts and reference numbers
    first, other whole numbers only when those are not enough. Empty when even all of them leave equal lines.
    `numbers` False (a state per day): other whole numbers are the values of the state and never say which line it is."""
    different = getattr(facts, "different", None)
    if different is None:
        return []
    words = getattr(facts, "name_words", frozenset())

    def rank(column: "_Column") -> int | None:
        if not set(member_ids) <= set(column.members):
            return None
        source = column.members[member_ids[0]]
        kind = source.type.kind
        if kind in ("date", "datetime", "time"):
            return 0
        if kind == "int" and words & {w.casefold() for w in gm.words_of(source.resource.name)}:
            return 1
        return 2 if kind == "text" else 3 if kind == "int" else None

    def apart(pool: Sequence["_Column"]) -> bool:
        for member in member_ids:
            found = different(member, [c.members[member].resource.id for c in pool])
            if found is None or found[0] != found[1]:
                return False
        return bool(pool)

    ranked = sorted((c for c in columns if rank(c) is not None), key=rank)
    for pool in ([c for c in ranked if rank(c) < 3], ranked)[:2 if numbers else 1]:
        if apart(pool):
            for column in reversed(list(pool)):
                rest = [c for c in pool if c is not column]
                if apart(rest):
                    pool = rest
            return pool
    return []


def decide(outcome, answers: Mapping[str, Answer], packages: Sequence[Envelope], facts: Any, *, actor: str,
           at: dt.datetime, held: frozenset[str] = frozenset()) -> ApprovedMap:
    """`outcome`: what the Build found and asked; `answers`: question id -> the admin's answer."""
    findings = outcome.findings
    if findings is None or findings.topic is None:
        raise DecideError("nothing_to_decide")
    topic = findings.topic
    given = _Answers(outcome.questions, answers)
    by_table = {p.resource_id: p for p in packages if p.payload_kind == "TABLE"}
    first_package = by_table[topic.members[0].id]
    decisions = _Decisions(given, actor, at, first_package.original_locator)
    member_ids = [m.id for m in topic.members]

    def asked(effect: str, choice: str | None = None):
        return [q for q in given.questions if any(c.effect.kind == effect and (choice is None or c.id == choice)
                                                  for c in q.choices)]

    columns = _columns(topic, given)
    keys = {c for m in topic.members for key in m.package.payload.keys if key.kind == "primary" for c in key.columns}

    def column_of(column_id: str) -> _Column | None:
        return next((c for c in columns if column_id in c.ids()), None)

    # ---- identity, repeated deliveries, corrections
    identity_question = next(iter(asked("set_identity")), None)
    identity = None
    if identity_question is not None:
        identity = column_of(identity_question.subject_ids[0])
        if given.choice(identity_question) == "yes":
            identity.yes.append(identity_question)
    repeat, correction, markers = "keep_all", "none", []
    correction_open: list[Question] = []
    correction_yes: list[Question] = []
    for question in asked("set_duplicate_rule"):
        if given.states[question.id] == "not_needed":  # about a record number the admin refused
            continue
        chosen = given.chosen(question)
        if chosen is None or chosen.id in ("other", "copies"):  # double lines in the source: no figure until removed
            correction_open.append(question)
        else:
            correction_yes.append(question)
            if chosen.id == "one":
                repeat = "collapse_equal_same_identity"
    for question in asked("set_correction_rule"):
        if given.states[question.id] == "not_needed":  # about a record number the admin refused
            continue
        chosen = given.chosen(question)
        if chosen is None or chosen.id == "other":
            correction_open.append(question)
            continue
        correction_yes.append(question)
        if chosen.id != "replace":
            continue
        values = chosen.effect.values[1].value
        marked = [c for c in columns if c.ids() & set(chosen.effect.target_ids) and c is not identity]
        for column in marked:
            column.marker, column.yes = True, [*column.yes, question]
            column.codes = {t: {value: "1" for value in values} for t in column.members}
        if marked:
            correction, repeat = "latest", "collapse_equal_same_identity"
            markers = [c for c in marked]

    # ---- the answers about single columns
    for question in given.questions:
        chosen, state = given.chosen(question), given.states[question.id]
        effects = {c.effect.kind for c in question.choices}
        if "set_unit" in effects:
            offered = next(c for c in question.choices if c.effect.kind == "set_unit")
            column = column_of(offered.effect.target_ids[0])
            later = column.tables_of(set(offered.effect.target_ids))
            factor = None
            if chosen is not None and chosen.id != "other":
                factor = Decimal(chosen.effect.values[0].value)
            elif state == "answered":
                try:
                    factor = Decimal(str(given.own(question).get("factor")))
                except InvalidOperation:
                    factor = None
            if factor is None or not factor.is_finite() or factor <= 0:
                column.held.update(later)
                continue
            for table_id in later:
                column.factor[table_id] = _EXACT.multiply(column.factor[table_id], factor)
            column.yes.append(question)
        elif "set_codes" in effects or ("other" in {c.id for c in question.choices} and question.kind == "codes"):
            offered = next(c for c in question.choices if c.id == "other")
            column = column_of(offered.effect.target_ids[0])
            column.paged = True
            if chosen is None:
                column.held.update(column.members)
                continue
            if chosen.id == "leave":
                column.yes.append(question)
                continue
            own = given.own(question).get("codes", {})
            for entry in offered.effect.values:
                table_id, code, meaning, _count = entry.value
                if table_id not in column.members:
                    continue
                if chosen.id == "other":
                    period = next(m.period for m in topic.members if m.id == table_id)
                    dated = [key for key in own if key.startswith(code + "@") and period and key.rsplit("@", 1)[1] <= period]
                    typed = own[max(dated, key=lambda k: k.rsplit("@", 1)[1])] if dated else own.get(code)
                    meaning = str(typed).strip() if typed else meaning
                if meaning:
                    column.codes.setdefault(table_id, {})[code] = meaning
                else:
                    column.held.add(table_id)
            column.yes.append(question)
        elif question.kind == "conflict" and "set_mapping" in effects:
            yes = next(c for c in question.choices if c.id == "yes")
            column = column_of(yes.effect.target_ids[0])
            if state == "answered" and chosen.id == "yes":
                column.yes.append(question)
            else:  # the odd months stay out until this is decided
                odd = next(c for c in question.choices if c.id == "no").effect.target_ids
                column.held.update(column.tables_of(set(odd)))
                column.yes.append(question) if chosen is not None else None
        elif question.kind == "mapping" and "set_mapping" in effects:
            no = next(c for c in question.choices if c.id == "no")
            if no.effect.values:  # a rename: already applied above
                continue
            kept = given.answers[question.id].selected_ids if question.id in given.answers else None
            listed = set(no.effect.target_ids)
            for column in columns:
                if column.ids() & listed:
                    if state == "answered" and chosen.id in ("yes", "without") and (kept is None or column.ids() & listed <= set(kept)):
                        column.yes.append(question)
                    else:
                        column.refused = True

    # ---- which date, which grain
    date_column = None
    picked = next((q for q in asked("set_period") if given.chosen(q) is not None), None)
    if picked is not None:
        date_column = column_of(given.chosen(picked).effect.target_ids[0])
        date_column.yes.append(picked)
    elif len(findings.date_columns) == 1:
        source = next(c for c in topic.canonicals if c.id == findings.date_columns[0])
        date_column = column_of(next(iter(source.members.values())).resource.id)
    grain_question = next((q for q in asked("set_grain") if set(q.subject_ids) & set(member_ids)), None)
    grain_chosen = given.chosen(grain_question) if grain_question else None
    row_kind = grain_chosen.id if grain_chosen is not None and grain_chosen.id != "other" else "unknown"
    if date_column is not None and row_kind != "unknown" and picked is None:
        date_column.yes.append(grain_question)  # the question named it

    # ---- which tables
    sure = set(member_ids) - set(topic.doubtful)
    members_question = next((q for q in asked("select_members", "yes")
                             if sure <= set(q.choices[0].effect.target_ids)), None)
    members_yes = members_question is not None and given.choice(members_question) == "yes"
    if members_question is None and len(member_ids) == 1 and grain_chosen is not None and grain_chosen.id != "other":
        members_question, members_yes = grain_question, True  # one list on its own: saying what a line is takes it in
    group_blocked, excluded = False, {}
    belongs: dict[str, Question] = {}
    for question in asked("select_members", "belongs"):  # a list that only resembles the others counts after its own yes
        ids = question.choices[0].effect.target_ids
        if given.choice(question) == "belongs":
            belongs.update({t: question for t in ids})
        elif given.choice(question) == "out":
            excluded.update({t: question for t in ids})
    for question in asked("select_members", "out"):
        if any(c.id == "belongs" for c in question.choices):
            continue
        if given.choice(question) == "out":
            excluded.update({t: question for t in question.choices[0].effect.target_ids})
        else:
            group_blocked = True

    twice: set[str] = set()  # a list that may be the same data again stays out of every total until decided
    for question in asked("select_members", "copy"):
        ids = question.choices[0].effect.target_ids
        if given.choice(question) == "copy":
            excluded.update({t: question for t in ids})
        elif given.choice(question) != "both":
            twice.update(ids)

    period_of = {m.id: m.period for m in topic.members}
    for question in asked("set_coverage"):  # the periods the admin decided
        chosen = given.chosen(question)
        if chosen is not None and (chosen.id in ("rows", "names") or chosen.id.startswith("start-")):
            period_of.update(dict(v.value for v in chosen.effect.values))
    for question in asked("select_members"):  # days that overlap are counted once
        chosen = given.chosen(question)
        if chosen is not None and chosen.id in ("shorter", "longer"):
            excluded.update({t: question for t in chosen.effect.target_ids})

    partial: dict[str, dt.date | None | bool] = {}  # table id -> last day; None = complete; False = open
    for question in asked("set_coverage", "through"):
        table_id = question.choices[0].effect.target_ids[0]
        chosen = given.chosen(question)
        if chosen is None:
            partial[table_id] = False
        elif chosen.id == "through":
            partial[table_id] = dt.date.fromisoformat(chosen.effect.values[0].value)
        elif chosen.id == "complete":
            partial[table_id] = None
        else:
            day = given.own(question).get("day")
            partial[table_id] = dt.date.fromisoformat(day) if day else False

    # ---- the columns of the one table
    canonical_columns, encodings, types = [], [], {}
    typed_meanings: dict[str, str] = {}
    for question in given.questions:
        found = given.own(question).get("meanings") if question.kind == "mapping" else None
        if isinstance(found, dict):
            typed_meanings.update({str(k): str(v).strip() for k, v in found.items() if str(v).strip()})
    countable = getattr(facts, "countable", None)  # a private column is kept when the copy holds it as one-way codes
    # no record number to ask about, because the database itself declares one for every list: a line that is one event
    # (the admin's yes) is told apart by it inside its own list, never across lists
    record = []
    refused = identity_question is not None and given.choice(identity_question) == "no"  # not that field: the database's own
    daily = row_kind in ("snapshot", "cumulative")  # a state per day: never added over days, newest = its last date
    if daily or (identity_question is None or refused) and row_kind == "event":
        primaries = [next((k for k in by_table[m].payload.keys if k.kind == "primary"), None) for m in member_ids]
        wanted = {i for k in primaries if k is not None for i in k.columns}
        found = [c for c in columns if c.ids() <= wanted and (not c.private or countable is not None
                                                               and all(countable(i) for i in c.ids()))]
        if all(k is not None and set(k.columns) <= set().union(*(c.ids() for c in found)) for k in primaries):
            record = found
        if not record and not daily and repeat == "collapse_equal_same_identity":  # equal lines are one: the whole line is its number
            record = [c for c in columns if set(member_ids) <= set(c.members)
                      and (not c.private or countable is not None and all(countable(i) for i in c.ids()))]
        if not record:  # no number is declared: the columns that tell the lines apart, together
            record = _line_key(columns, member_ids, facts, numbers=not daily)
    # no number and no such columns: the lines are counted as they are, one each (the admin said one line is one event)
    as_they_are = not record and row_kind == "event" and (identity_question is None or refused) and repeat == "keep_all"
    columns = [c for c in columns if not (c.ids() <= keys and c is not identity and c not in record
                                          and not (daily and c is date_column))
               and (not c.private or countable is not None and all(countable(i) for i in c.ids()))]
    # a field that only lists hold which the admin said are something else is no field of the one table
    out_ids = {q_table for q in asked("select_members", "out") if given.choice(q) == "out"
               for q_table in q.choices[0].effect.target_ids}
    columns = [c for c in columns if set(c.members) - out_ids]
    record = [c for c in record if c in columns]  # the key of a list left out is no key of the one table
    columns.sort(key=lambda c: c.id)
    units = {column_id: found.get("unit") for column_id, found in _claims(outcome).items()}
    meanings = {column_id: found.get("meaning") for column_id, found in _claims(outcome).items()}
    listed = told(outcome.claims)  # the admin's own list: it counts before what was read in another month's column
    confirmed = any(any(c.id == "without" for c in q.choices) and given.choice(q) == "yes" for q in given.questions)
    if not confirmed:  # a reading without evidence goes in only after a yes
        for column_id, (_name, meaning, unit) in findings.unproven.items():
            meanings.update({column_id: None} if meaning else {})
            units.update({column_id: None} if unit else {})
    alone = _alone(topic, given, findings, columns, held)
    for column in columns:
        approved = bool(column.yes) and not column.refused
        sources = list(column.members.values())
        first = sorted(sources, key=lambda c: c.resource.id not in listed)
        other_names = [name.strip() for c in sources for line in listed.get(c.resource.id, {}).get("alias", "").splitlines()
                       for name in line.replace(";", ",").split(",")]
        kind, places = _column_type(column, column is date_column, facts)
        encoding = "decimal_text" if kind == "decimal_text" else "int64_scaled"
        kind = "decimal" if kind == "decimal_text" else kind
        types[column.id] = kind
        unit = next((units.get(c.resource.id) for c in first if units.get(c.resource.id)), None)
        meaning = next((meanings.get(c.resource.id) for c in first if meanings.get(c.resource.id)), None)
        meaning = typed_meanings.get(column.name) or meaning
        canonical_columns.append(CanonicalColumn(
            id=column.id, name=column.name, type=_type(kind, places), meaning=meaning or column.name,
            unit=None if unit == "none" else unit, aliases=tuple(dict.fromkeys(
                [c.resource.name for c in sources[1:] if c.resource.name != column.name]
                + [name for name in other_names if name and name.casefold() != column.name.casefold()])),
            decision=decisions.yes(column.yes[0]) if approved else
            decisions.alone(column.id, first_package) if column.id in alone else decisions.open(column.id)))
        if kind == "decimal":
            encodings.append(NumericEncoding(canonical_column_id=column.id, encoding=encoding, decimal_scale=places,
                                             exact_cast_policy="exact_only", aggregate_implementation="exact"))

    members, mappings, presence, coverage = [], [], [], []
    for table_id in dict.fromkeys([*member_ids, *excluded]):
        package = by_table[table_id]
        inside = table_id not in excluded
        period = period_of.get(table_id)
        span = month_span(period) if period and inside else (None, None)
        said = belongs.get(table_id) if table_id in topic.doubtful else members_question if members_yes else None
        state = "excluded" if not inside else ("approved" if said and period and table_id not in twice else "proposed")  # no days: not counted, named
        decision = (decisions.yes(excluded[table_id]) if not inside else
                    decisions.yes(said) if state == "approved" else decisions.open(table_id))
        members.append(Member(table_id=table_id, source_id=package.source_id, schema_hash=package.payload.schema_hash,
                              content_hash=package.content_fingerprint, period_start=_utc(span[0]),
                              period_end=_utc(span[1]), period_meaning="data of the period" if span[0] else None,
                              state=state, decision=decision))
        for column in columns:
            source = column.members.get(table_id) if inside else None
            where = "excluded" if not inside else "absent" if source is None else (
                "pending" if table_id in column.held else "present")
            presence.append(Presence(table_id=table_id, canonical_column_id=column.id,
                                     source_column_id=source.resource.id if source else None, state=where,
                                     decision_id=decision.id))
            if where != "present":
                continue
            factor = column.factor.get(table_id, Decimal(1))
            codes = column.codes.get(table_id, {})
            kind = types[column.id]
            exact = factor != 1 or bool(codes) or kind != "text" or source.type.kind != "text"
            approval = next(c for c in canonical_columns if c.id == column.id).decision
            mappings.append(ColumnMapping(
                id=f"{table_id}:{column.id}", table_id=table_id, source_column_id=source.resource.id,
                canonical_column_id=column.id, effective_from=None, effective_to=None,
                cast="exact" if exact else "identity", scale=_plain(factor), offset="0",
                codes=tuple(CodePair(source=Scalar(type=_type("text"), lexical=written),
                                     target=Scalar(type=_type("text"), lexical=meant), meaning=meant)
                            for written, meant in sorted(codes.items())),
                unknown_code="block", decision=approval))
            last = partial.get(table_id)
            if span[0] is None or last is False:
                continue  # nobody said how far this month is recorded
            end = span[1] if last is None else last + dt.timedelta(1)
            coverage.append(CoverageRule(member_id=table_id, column_id=column.id, interval_start=_utc(span[0]),
                                         interval_end=_utc(end), state="complete" if last is None else "partial",
                                         reason="decided by the admin", evidence=(), decision_id=decision.id))

    # ---- the group
    identity_yes = identity_question is not None and given.choice(identity_question) == "yes"
    declared = bool(record) and grain_question is not None
    thing = (identity.id,) if identity_yes else ()
    if daily:  # the thing repeats from day to day: no line replaces or collapses another one
        identity_yes, declared, repeat, correction, correction_open = False, False, "keep_all", "none", []
    key_ids = (identity.id,) if identity_yes else tuple(c.id for c in record) if declared else ()
    identity_decision = (decisions.yes(identity_question) if identity_yes else
                         decisions.yes(grain_question) if declared else decisions.open("identity"))
    date_id = date_column.id if date_column is not None else None
    grain_ok = row_kind != "unknown"
    grain_decision = decisions.yes(grain_question) if grain_ok else decisions.open("grain")
    correction_decision = (decisions.open("correction") if correction_open else
                           decisions.yes(correction_yes[-1]) if correction_yes else
                           decisions.yes(identity_question) if identity_yes else
                           decisions.yes(grain_question) if declared or daily or as_they_are else decisions.open("correction"))
    order = tuple(c.id for c in markers) if correction == "latest" and not correction_open else ()
    if not order:
        correction = "none"
    name = _topic_name(topic)
    used = [by_table[m.table_id] for m in members]
    rights = Rights(
        policy_id=used[0].rights.policy_id, revision=sha256_hex(canonical_json(sorted(p.rights.revision for p in used))),
        resource_ids=tuple(m.table_id for m in members), row_scope_id=used[0].rights.row_scope_id,
        allowed_roles=tuple(sorted(set.intersection(*(set(p.rights.allowed_roles) for p in used)))),
        deny_roles=tuple(sorted(set.union(*(set(p.rights.deny_roles) for p in used)))),
        admin_only=any(p.rights.admin_only for p in used) or len({p.rights.row_scope_id for p in used}) > 1)
    group = GroupCard(
        format=Version(major=1, minor=0), id=f"group:{sha256_hex(canonical_json(sorted(member_ids)))[:16]}", revision=1,
        name=name, members=tuple(members), columns=tuple(canonical_columns), mappings=tuple(mappings),
        presence=tuple(presence),
        grain=Grain(state="approved" if grain_ok else "proposed", description=f"one {row_kind} per row",
                    row_kind=row_kind, identity_columns=key_ids, period_column_id=date_id, decision=grain_decision),
        identity=IdentityRule(canonical_key_ids=key_ids, namespace="group" if identity_yes else "table",
                              decision=identity_decision),
        correction=CorrectionRule(mode=correction, order_column_ids=order, table_priority=(), direction="descending",
                                  ties="block", decision=correction_decision),
        links=(), rights=rights,
        dependencies=tuple(Dependency(kind="content", id=p.package_id, revision=p.package_hash) for p in used),
        decision=(decisions.yes(members_question) if members_yes and not group_blocked else decisions.open("group")),
        content_hash=sha256_hex(b""))  # set below, over everything else
    group = group.model_copy(update={"content_hash": group_hash(group)})

    order_ids = set(order)
    parts = dict(
        version=Version(major=1, minor=0), group=group,
        period_binding=PeriodBinding(period_role="event", canonical_date_column_id=date_id or "none", timezone="UTC",
                                     mapping_time_column_id=None, decision_id=grain_decision.id),
        delivery_policy=DeliveryPolicy(
            identity_rule_id=identity_decision.id,
            comparison_column_ids=tuple(c.id for c in columns if c.id not in order_ids), technical_column_ids=order,
            repeat_action=repeat, precedence_keys=order, missing_marker_policy="distinct", null_marker_policy="distinct",
            tie_action="block", decision_ids=(correction_decision.id,)),
        numeric_encodings=tuple(encodings), coverage_rules=tuple(coverage), relationship_rules=())
    execution = ExecutionMap(**parts, hash=sha256_hex(b""))
    execution = execution.model_copy(update={"hash": map_hash(execution)})
    taken = {c.name.casefold() for c in columns}
    lookups = _lookups(findings, given, decisions, columns, topic, by_table, taken)
    taken |= {c.name.casefold() for rule in lookups for c in rule.columns}
    things: list[tuple[str, ...]] = []
    if daily:  # confirmed record number, approved links, the key the database declares; then all of them together
        linked = tuple(dict.fromkeys(v for rule in lookups if rule.decision.state == "approved" for v in rule.vias))
        declared_key = tuple(c.id for c in record if c is not date_column)
        union = tuple(dict.fromkeys((*thing, *linked, *declared_key)))
        things = list(dict.fromkeys(found for found in (thing, linked, declared_key, union) if found))
    made = ApprovedMap(map=execution, lookups=lookups, table_name=name, things=tuple(things),
                       amounts=_amounts(given, decisions, columns, taken),
                       private=frozenset(c.id for c in columns if c.private))
    verify(made, packages)
    return made


def _utc(day: dt.date | None) -> dt.datetime | None:
    return None if day is None else dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc)


def _claims(outcome) -> dict[str, dict[str, str]]:
    found: dict[str, dict[str, str]] = {}
    for claim in outcome.claims:
        if claim.validation == "supported" and claim.value is not None and claim.field in ("unit", "meaning"):
            found.setdefault(claim.subject_ids[0], {})[claim.field] = str(claim.value.value)
    return found


def _column_type(column: _Column, is_date: bool, facts) -> tuple[str, int]:
    """One type for the values of every table after their conversion."""
    if column.private:  # held as codes
        return "text", 0
    if column.marker:
        return "int", 0
    if column.paged:
        return "text", 0
    if is_date:
        return "date", 0
    kinds = {c.type.kind for c in column.members.values()}
    if kinds <= {"date"}:
        return "date", 0
    if not kinds & set(_NUMBERS):
        return "text", 0
    if padded_codes(column.members, facts):
        return "text", 0  # leading zeros are never lost
    if "float64" in kinds:
        return "float64", 0
    places, as_text = 0, False
    for table_id, source in column.members.items():
        factor = column.factor.get(table_id, Decimal(1))
        kept = getattr(facts, "kept_as", None)
        if source.type.kind == "decimal" and source.type.scale is None and kept is not None \
                and (found := kept(table_id, source.resource.id)) is not None:
            # no declared decimal places: what every stored value really has, so that none is rounded or left out
            if found[0] == "float64" and factor == 1:
                return "float64", 0
            as_text = as_text or found[0] != "scaled_integer"
            places = max(places, found[1] + _places(factor))
        elif source.type.kind == "decimal":
            places = max(places, _places(Decimal(1).scaleb(-(source.type.scale or 0)) * factor))
        elif source.type.kind == "text":
            seen = facts.numbers(table_id, source.resource.id) if facts is not None else ()
            places = max([places, *(_places(Decimal(repr(v)) * factor) for v in seen if not float(v).is_integer())])
        else:
            places = max(places, _places(factor))
    if as_text:
        return "decimal_text", places
    return ("decimal", min(places, 9)) if places else ("int", 0)


def _topic_name(topic) -> str:
    member = topic.members[0]
    named = name_period(member.name)
    token = named.matched if named else ""
    name = member.name.casefold().replace(token, "").strip("_-. ") if token else member.name
    if name == member.name.casefold().strip("_-. "):
        name = member.name
    else:  # as it is written, without the period
        place = member.name.casefold().find(name)
        name = member.name[place:place + len(name)] if name and place >= 0 else name
    return name or member.name


def _lookups(findings, given: _Answers, decisions: _Decisions, columns, topic, by_table, taken) -> tuple[LookupRule, ...]:
    rules = []
    by_canonical = {c.id: c for c in topic.canonicals}
    sources = sorted({by_table[m.id].source_id for m in topic.members})
    taken = set(taken)
    for brought in findings.brought:
        ids = [{c.resource.id for c in by_canonical[v].members.values()} for v in brought.vias]
        vias = [next((c for c in columns if c.ids() & found), None) for found in ids]
        source_ids = set().union(*ids)
        question = next((q for q in given.questions if q.kind == "relationship" and any(
            c.effect.kind == "set_relationship" and set(c.effect.target_ids) == source_ids
            and c.effect.values[0].value == brought.target for c in q.choices)), None)
        if None in vias or question is None or given.choice(question) not in ("yes", "apart", "other"):
            continue
        names = list(brought.names)
        if given.choice(question) == "other":
            names = [str(n).strip() for n in given.own(question).get("names", ())]
            if len(names) != len(brought.columns) or len({n.casefold() for n in names}) != len(names) or \
                    any(not n or n.casefold() in taken for n in names):
                continue
        targets, kinds = [], {}
        for source_id in sources:
            table = next((p for p in by_table.values() if p.source_id == source_id
                          and p.payload.table.name == brought.target), None)
            if table is None:
                continue  # the map check says which months have no list
            found = {c.resource.name: c for c in table.payload.columns}
            if any(c not in found for c in (*brought.columns, *brought.keys)):
                continue
            kinds.update({c: found[c].type.kind for c in brought.columns})
            keys = [found[k].resource.id for k in brought.keys]
            targets.append(LookupTarget(source_id, table.resource_id, keys[0],
                                        tuple(found[c].resource.id for c in brought.columns), tuple(keys[1:])))
        if targets:
            if len(sources) < 2:
                shared = "yes"
            else:  # own words say nothing about it: never counted across the databases
                shared = {"yes": "yes", "apart": "no"}.get(given.choice(question), "open")
            taken |= {n.casefold() for n in names}
            rules.append(LookupRule(vias[0].id, tuple(LookupColumn(n, n, kinds[c], n)
                                                      for n, c in zip(names, brought.columns)), tuple(targets),
                                    decisions.yes(question), more_via=tuple(v.id for v in vias[1:]), target=brought.target,
                                    shared=shared))
    return tuple(rules)


def _amounts(given: _Answers, decisions: _Decisions, columns, taken) -> tuple[AmountRule, ...]:
    """Only an answered question makes a column; an open or "I don't know" one leaves the price closed."""
    rules = []
    taken = set(taken)
    for question in given.questions:
        chosen = given.chosen(question) if question.kind == "amount" else None
        if chosen is None or chosen.effect.kind != "set_amount":
            continue
        mode, parts = chosen.effect.values[0].value, chosen.effect.values[1].value
        found = [next((c for c in columns if i in c.ids()), None) if i else None for i in parts]
        price, quantity, discount = found
        if price is None or (mode == "product" and (quantity is None or bool(parts[2]) != (discount is not None))):
            continue
        name = base = texts()["BUILD-M-AMOUNT-NAME"]
        number = 1
        while name.casefold() in taken:
            number += 1
            name = f"{base} {number}"
        taken.add(name.casefold())
        rules.append(AmountRule(f"amount:{price.id}", name, price.id, quantity.id if quantity and mode == "product" else None,
                                discount.id if discount and mode == "product" else None, mode, decisions.yes(question)))
    return tuple(rules)
