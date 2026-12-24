"""G4 answer engine: authorize, retrieve / query, verify, recheck, release. Every outcome is audited.

G5 SEAM: the `AnswerEntrypoint` (generation pin, watermarks, freshness) is consumed through the G5 types only; its
implementation is wired after the G5 merge. Refusals carry catalogue ids; admin records name things and types, never values.
The period and the filters a question states are read from the question text itself (the real app passes nothing else).
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import time
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Collection, Iterator, Mapping, Sequence

from autorag.engine import answer_router as ar
from autorag.engine import answer_verifier as av
from autorag.engine import knowledge_resolve as kr
from autorag.engine import language
from autorag.engine import metric_builder as mb
from autorag.engine import metric_guards as mg
from autorag.engine import policy_gate as pg
from autorag.engine import refresh_contract as rc
from autorag.engine import text_route as tr
from autorag.engine.audit import AuditStore
from autorag.engine.config import ConfigService, EngineConfig, get_message
from autorag.engine.egress_guard import EgressGuard
from autorag.engine.knowledge_store import KnowledgeStore
from autorag.engine.sensitive import build_policy
from autorag.engine.sql_connector import ReadOnlySqlConnector, SnapshotUnavailable

MSG_NOTHING_FOUND = "MSG-KNW-01"
MSG_UNKNOWN_WORD = "MSG-SEM-09"  # {words}
MSG_BREAKDOWN = "MSG-SEM-10"
MSG_NO_DATA = "MSG-SEM-15"
_SCOPE, _NO_FILTERS, _ALL_DATES, _DEFAULT_PERIOD = "MSG-SEM-11", "MSG-SEM-12", "MSG-SEM-13", "MSG-SEM-14"
_ROW_LIMITED = "MSG-SEM-16"
_ADMIN_PARAMETER = "MSG-SEM-07-ADMIN"
_ADMIN_TYPE = "MSG-SEM-08-ADMIN"
_HIDDEN_LABEL = "MSG-KRP-HIDDEN-FIELD"
_ADMIN_KEY = "message_id"
# answer labels "<kind>:<table>:<rows>" for rows left out of a period answer, and the columns that count them
_DATE_NOTES = (("missing_dates", "g3_missing_dates"), ("unreadable_dates", "g3_invalid_dates"))
# the sentence of each label kind ({count}, {table}); proposed in config/date_messages.proposal.yaml
_DATE_SENTENCES = {"missing_dates": "MSG-SEM-19", "unreadable_dates": "MSG-SEM-20"}
# refusal ids whose catalogue text takes no field
_PLAIN = frozenset({"MSG-ACC-01", "MSG-ACC-02", "MSG-SEM-01", "MSG-SEM-02", "MSG-SEM-05", "MSG-SEM-07", "MSG-SEM-08", MSG_BREAKDOWN,
                    MSG_NO_DATA})
_RELEASED, _REFUSED, _FAILED = "answer_released", "answer_refused", "answer_failed"
_AUDIT_RULE = "CORE-MIX-01"
_AUDIT_PROTOCOL = "SQLITE"
_ISO_DAY = re.compile(r"(?<![\d-])(\d{4})-(\d{2})-(\d{2})(?![\d-])")
# a year-month ("2026-12") and a bare year ("2026"): not glued to a word, not part of a slash/dot/colon date or a longer number
_YEAR_MONTH = re.compile(r"(?<![\w./:-])(\d{4})-(\d{2})(?![\w/:]|[.-]\d)")
_BARE_YEAR = re.compile(r"(?<![\w./:-])(\d{4})(?![\w/:]|[.-]\d)")
# Q26b: the words that ask for the newest data, and the grouping words, come from the one language file (language.py).


@dataclass(frozen=True)
class Catalogue:
    metrics: tuple[mb.MetricSpec, ...]
    model: mg.Model
    parameters: Mapping[str, object]
    pack_id: str
    pack_version: str
    source_id: str
    dimension_values: tuple[str, ...] = ()  # known member names, so an unapplied filter in a question is noticed
    glossary_terms: tuple[str, ...] = ()  # pack glossary terms and their English synonyms: words the question may use
    hidden_names: tuple[str, ...] = ()
    members: tuple[tuple[str, str], ...] = ()  # (dimension id, member value): a member named in the question is that filter
    # the members ONE principal may see (row rule applied, hidden columns never read); when set it replaces `members`, per answer,
    # so a member list is never shared between users with different rights (answer_factory.list_members)
    member_reader: Callable[[str], tuple[tuple[str, str], ...]] | None = None
    dimension_words: tuple[str, ...] = ()  # pack terms and synonyms (English) that name a dimension: "by team" is a breakdown
    admin_notices: tuple[str, ...] = ()  # admin messages about the measure list (no pack list, an unknown id); written to the audit row


@dataclass(frozen=True)
class Answer:
    kind: str
    text: str = ""
    message_id: str | None = None
    message: str = ""  # the catalogue text shown to the user
    evidence: tuple[str, ...] = ()
    labels: tuple[str, ...] = ()
    admin_record: Mapping[str, str] = field(default_factory=dict)
    admin_message: str = ""  # the catalogue text of the admin record
    filters: tuple[tuple[str, str], ...] | None = None  # set on every released data answer: the filters the query applied
    period: tuple[str, str] | None = None  # the half-open period the query applied (None = all dates)
    period_default: bool = False  # the app chose that period itself (a default), the user did not ask for it
    scope: str = ""  # the catalogue sentence that states them
    refused_words: tuple[str, ...] = ()  # the words MSG-SEM-09 names (already cleaned of hidden names and contact values)
    row_limited: bool = False  # the number counts only the rows this user may see (ACL row rule)


def _date_sentence(kind: str, table: str, count: object) -> str:
    """The catalogue's sentence about left-out rows; "" while the catalogue has none."""
    try:
        return get_message(_DATE_SENTENCES[kind], count=count, table=table)
    except Exception:  # proposed ids (date_messages.proposal.yaml): no text is written in code
        return ""


def _scope(out: Answer) -> str:
    """Every data answer states the filters and the period it used, and says when row permissions limited the number."""
    filters = ", ".join(f"{k} = {v}" for k, v in (out.filters or ())) or get_message(_NO_FILTERS)
    if out.period:
        start, end = (_dt.date.fromisoformat(d) for d in out.period)
        period = f"{start.isoformat()} - {(end - _dt.timedelta(days=1)).isoformat()}"
        if out.period_default:  # never say "all dates" or hide that the app chose the period
            period = get_message(_DEFAULT_PERIOD, period=period)
    else:
        period = get_message(_ALL_DATES)
    sentence = get_message(_SCOPE, filters=filters, period=period)
    said = [sentence, get_message(_ROW_LIMITED)] if out.row_limited else [sentence]
    for label in out.labels:
        kind, _, rest = label.partition(":")
        if kind in _DATE_SENTENCES:
            table, _, count = rest.rpartition(":")
            said.append(_date_sentence(kind, table, count))
    return " ".join(said)


def _fieldless_text(message_id: str) -> str:
    """The catalogue text of an id when it needs no field; "" for an id that is not in the catalogue or needs fields."""
    try:
        text = get_message(message_id)
    except Exception:  # an id outside the catalogue: no text, the id itself is still returned and audited
        return ""
    return "" if "{" in text else text


class _Stop(Exception):
    def __init__(self, answer: Answer) -> None:
        super().__init__(answer.message_id)
        self.answer = answer


class _Items:
    def __init__(self, items: Sequence[Any]) -> None:
        self._items = list(items)

    def read_items(self) -> list[Any]:
        return list(self._items)


@dataclass
class _Call:
    """What one answer call learned along the way and must still audit, whatever the outcome."""

    left_out: int = 0
    members: tuple[tuple[str, str], ...] = ()  # the member values this principal may see, read once per answer
    # the parts of the question that were recognised, by position (parameter values, names, the period, period phrases, members):
    # everything outside them must be a filler word or sign, else the question is refused (the rest rule, `_rest`)
    consumed: list[tuple[int, int]] = field(default_factory=list)
    date_notes: list[str] = field(default_factory=list)  # rows left out for a missing or unreadable date


Draft = Callable[[str, Sequence[av.ClaimRecord], Sequence[tr.Passage]], str]


def _unusable(item: Any) -> bool:
    """BL-G5-14: an item the gate emptied or marked unusable (MSG-PRV-01) is left out of every answer."""
    return getattr(item, "usable", True) is False or bool(getattr(item, "unusable_reason", None))


class AnswerEngine:
    def __init__(self, *, gate: pg.PolicyGate, cache: pg.AnswerCache, entrypoint: rc.AnswerEntrypoint, store: KnowledgeStore,
                 connector: ReadOnlySqlConnector, egress: EgressGuard, audit: AuditStore, config: EngineConfig,
                 catalogue: Catalogue, router: ar.RouterSettings | None = None, search_ignore_words: Collection[str] | None = None,
                 today: Callable[[], _dt.date] = _dt.date.today, clock: Callable[[], float] = time.monotonic) -> None:
        self._gate, self._cache, self._entry = gate, cache, entrypoint
        self._store, self._connector, self._egress, self._audit = store, connector, egress, audit
        self._config, self._catalogue = config, catalogue
        self._router = router or ar.RouterSettings.from_config(config)
        self._ignore = tuple(config.get("answer.search_ignore_words") if search_ignore_words is None else search_ignore_words)
        self._today, self._clock = today, clock
        service = ConfigService()
        self._sensitive = build_policy(config, service)
        self._resolve = kr.ResolveSettings.from_config(service)
        self._port = int(service.engine_setting("audit", "sentinel_no_port"))
        language.load()  # start check: a missing or broken language file stops here with a clear message, never an empty list

    # ---- values the catalogue knows ----------------------------------------------------------------------------------------

    def _values(self, call: _Call) -> tuple[str, ...]:
        return tuple(dict.fromkeys([*self._catalogue.dimension_values, *(value for _, value in call.members)]))

    def _hidden_words(self) -> set[str]:
        return {w.casefold() for name in self._catalogue.hidden_names for w in re.split(r"[\W_]+", str(name)) if w}

    def _clean(self, text: str) -> str:
        """A word or name typed by the user, for a refusal text or the audit log: contact values masked, and the whole text replaced
        by the hidden label when it holds a hidden name or any word of one (over-hiding is accepted)."""
        masked = self._sensitive.mask_text(text)
        hidden = self._catalogue.hidden_names
        words = self._hidden_words()
        if any(part.casefold() in words for part in re.split(r"[\W_]+", masked) if part) or (
                hidden and pg.PolicyGate.redact_names(masked, hidden) != masked):
            return get_message(_HIDDEN_LABEL)
        return masked

    def _basis_key(self) -> str:
        """Everything a stored number depends on beside the question and the data: EVERY setting (not a list that could miss one)
        and the answer model, measures and parameters (they hold the admin's choices)."""
        cat = self._catalogue
        basis = json.dumps(self._config.to_dict(), sort_keys=True, default=str) + repr((cat.model, cat.metrics, cat.parameters))
        return hashlib.sha256(basis.encode("utf-8")).hexdigest()

    # ---- entry -------------------------------------------------------------------------------------------------------------

    def answer(self, question: str, principal_id: str, *, period: tuple[_dt.date, _dt.date] | None = None,
               filters: tuple[mg.Filter, ...] = (), draft: Draft | None = None, default_period: bool = False) -> Answer:
        """`default_period`: the period was chosen by the app, not asked for; the answer says so."""
        call = _Call()
        try:
            self._egress.ensure_healthy()
            try:
                out = self._answer(question, principal_id, period, filters, draft, default_period and period is not None, call)
            except _Stop as stop:
                out = stop.answer
            out = self._worded(out)
        except Exception as error:
            self._record_failure(principal_id, error, call)  # a connector, egress or store failure is written down, then still raised
            raise
        self._record(principal_id, out, call)
        return out

    def _nothing_found(self, kind: str, question: str) -> Answer:
        """MSG-KNW-01 names its subject: the question as the user wrote it, cleaned like any user text (contact values masked, hidden
        names replaced) and cut to the refusal text limits of the language file."""
        shown = language.load().show_words([self._clean(question.strip())], lambda text: text)
        return Answer(kind, message_id=MSG_NOTHING_FOUND, message=get_message(MSG_NOTHING_FOUND, subject=shown))

    @staticmethod
    def _worded(out: Answer) -> Answer:
        if not out.message and out.message_id in _PLAIN:
            out = replace(out, message=get_message(out.message_id))
        elif not out.message and out.message_id:  # any other catalogue id (e.g. a G5 freshness id): its text when it needs no field
            out = replace(out, message=_fieldless_text(out.message_id))
        if out.filters is not None:
            out = replace(out, scope=_scope(out))
        if out.admin_record and _ADMIN_KEY in out.admin_record:
            fields = {k: v for k, v in out.admin_record.items() if k != _ADMIN_KEY}
            out = replace(out, admin_message=get_message(out.admin_record[_ADMIN_KEY], **fields))
        return out

    # ---- steps -------------------------------------------------------------------------------------------------------------

    def _route(self, question: str, identifiers: Sequence[str]) -> ar.Route:
        cat = self._catalogue
        route = ar.route(question, metrics=cat.metrics, parameters=cat.parameters, identifiers=identifiers, settings=self._router,
                         dimensions=[d.id for d in cat.model.dimensions])
        if route.kind != ar.REFUSAL:
            return route
        record: dict[str, str] = {}
        if route.refused_name is not None:
            record = {_ADMIN_KEY: _ADMIN_PARAMETER, "parameter_name": self._clean(route.refused_name), "pack_id": cat.pack_id,
                      "pack_version": cat.pack_version}
        raise _Stop(Answer(ar.REFUSAL, message_id=route.message_id, admin_record=record))

    def _answer(self, question: str, principal_id: str, period: tuple[_dt.date, _dt.date] | None,
                filters: tuple[mg.Filter, ...], draft: Draft | None, default_period: bool, call: _Call) -> Answer:
        first = self._route(question, ())  # language and parameter refusals need no read at all
        reader = self._catalogue.member_reader
        call.members = tuple(self._catalogue.members)
        if first.metrics:
            if reader is not None:  # the members THIS principal may see, read per answer (never shared between users)
                call.members = tuple(reader(principal_id))
            period, filters, default_period = self._stated(question, first, period, filters, default_period, call)
        span = (period[0].isoformat(), period[1].isoformat()) if period else None
        applied = {f.dimension: f.value for f in filters}
        # G5 SEAM: authorize first; the handoff carries the principal, the pinned generation and the cache identity. The key also
        # holds period, filters, today's date (a definition can expire overnight), the mask setting and the hidden-name list (an
        # answer made under other privacy settings is never served).
        hidden_key = hashlib.sha256(json.dumps(sorted(self._catalogue.hidden_names), ensure_ascii=False).encode("utf-8")).hexdigest()
        keyed = json.dumps([question, span, applied, default_period, self._today().isoformat(), self._gate.masking(), hidden_key,
                            self._basis_key()], ensure_ascii=False, sort_keys=True)
        handoff = self._entry.prepare(keyed, principal_id)
        with self._store.reader_for(handoff.pin.generation) as reader:
            items = reader.read_items()
        passages, items = self._permitted_passages(items, principal_id, call)
        route = self._route(question, [p.passage_id for p in passages])
        builds = self._plans(route, question, principal_id, period, span, filters, applied, call)
        found = self._passages(route, question, principal_id, passages, items)
        resources = tuple(dict.fromkeys([r for _, built in builds for r in built.resources] + [p.resource for p in found]))
        if not resources or not self._gate.check(principal_id, resources).allowed:
            raise _Stop(Answer(route.kind, message_id=pg.MSG_DENIED) if builds else self._nothing_found(route.kind, question))
        latest = language.load().asks_for_latest(question)
        bypasses = self._config.get("conversation.latest_bypasses_cache")
        if draft is None:
            hit = pg.cached(self._gate, self._cache, handoff, resources, latest=latest, latest_bypasses=bypasses)
            if hit is not None:
                self._recheck(route, handoff)
                self._check_sentences(hit, builds)
                return hit
        stale = self._stale(handoff)
        if stale is not None:
            raise _Stop(Answer(route.kind, message_id=stale))
        scope: dict[str, Any] = {}
        if builds:  # a data answer always states the filters, the period and any row limit the query used
            scope = {"filters": tuple(sorted((k, str(v)) for k, v in applied.items())), "period": span, "period_default": default_period,
                     "row_limited": any(built.row_limited for _, built in builds)}
            if any(pg.lets_no_row(rows) for rows in self._row_rules(builds, principal_id).values()):
                raise _Stop(Answer(route.kind, message_id=pg.MSG_DENIED))  # the row rule lets no row through: never a number, not even 0
        claims = self._claims(builds, span, applied, call)
        noted = {**scope, "labels": tuple(dict.fromkeys(call.date_notes))}  # a "no data" answer says what was left out too
        if builds and (not claims or any(c.raw_value is None or c.raw_value == 0 for c in claims)):
            self._rows_visible(route, builds, principal_id, period, noted)
        if builds and (not claims or any(c.raw_value is None for c in claims)):
            # rows are visible for the period but none is left after the question's filter (SUM/AVG give NULL), or a denominator is
            # zero (NULLIF gives NULL): say so, never a blank, a 0 or a guessed number. A COUNT over no row is 0, and that 0 is right.
            raise _Stop(Answer(route.kind, message_id=MSG_NO_DATA, **noted))
        out = replace(self._verified(route, claims, builds, found, draft, call), **scope)
        self._recheck(route, handoff)
        if draft is not None:  # a model-worded answer is never stored
            latest, bypasses = True, True
        # G5 SEAM: masking. Before release, the shared G5 check refuses (MSG-PRV-01) when any hidden or masked column VALUE is in the
        # text, labels, evidence ids, citations or filenames. Wired with the G5 merge (WO-G4-QA-STAMP "after G5 merge").
        released = pg.release(self._gate, self._cache, handoff, resources, out, latest=latest, latest_bypasses=bypasses)
        self._egress.ensure_healthy()
        if released.message_id is not None:
            raise _Stop(Answer(route.kind, message_id=released.message_id))
        return released.response

    # ---- the period and filters a question states --------------------------------------------------------------------------

    def _stated(self, question: str, first: ar.Route, period: tuple[_dt.date, _dt.date] | None, filters: tuple[mg.Filter, ...],
                default_period: bool, call: _Call) -> tuple[tuple[_dt.date, _dt.date] | None, tuple[mg.Filter, ...], bool]:
        """Read the period and the member filters written in the question; a conflict with what the caller passed, two values of one
        dimension, two periods, a parameter stated twice, or an excluded member is refused (never one of them silently). Every part it
        recognises is recorded by position in `call.consumed` for the rest rule."""
        kind = first.kind
        stated = [name for name, _, _ in first.parameter_spans]
        if len(stated) != len(set(stated)):  # "concurrency 1 and concurrency 2": one value would be dropped silently
            raise _Stop(Answer(kind, message_id=av.MSG_REFUSED))
        spans = [(start, end) for _, start, end in first.parameter_spans]
        spans += language.phrase_spans(question, self._phrases(first, call), spans)
        # a year inside a listed name ("Team 2026") or a parameter value is no period: those parts are blanked before reading it
        found, period_spans = self._period_in(language.blank(question, spans), kind)
        spans += period_spans
        spans += av.period_phrase_spans(language.blank(question, spans))  # "last month", "Q3": qualifiers_ok decides on them
        if found is not None:
            if period is not None and tuple(period) != found:
                raise _Stop(Answer(kind, message_id=av.MSG_REFUSED))
            period, default_period = found, False
        named, member_spans = self._members_in(question, kind, call)
        call.consumed = spans + member_spans
        given = {f.dimension: str(f.value) for f in filters}
        for dimension, value in named.items():
            if dimension in given and given[dimension] != value:
                raise _Stop(Answer(kind, message_id=av.MSG_REFUSED))
        merged = {**given, **named}
        return period, tuple(mg.Filter(d, v) for d, v in merged.items()), default_period

    def _members_in(self, question: str, kind: str, call: _Call) -> tuple[dict[str, str], list[tuple[int, int]]]:
        """(dimension -> the member the question names, where each named member stands). A member written as an assignment of its
        own dimension ("team=Tier1") also consumes the "team=" before it."""
        lang = language.load()
        exclusion = lang.alternatives(self._router.exclusion_words)
        article = lang.alternatives(lang.article_words)
        taken: list[tuple[int, int]] = []
        per_dimension: dict[str, list[str]] = {}
        for dimension, value in sorted(call.members, key=lambda pair: (-len(pair[1]), pair)):
            for match in re.finditer(rf"(?<![\w-]){re.escape(value)}(?![\w-])", question, re.IGNORECASE):
                start, end = match.span()
                if any(start < b and a < end for a, b in taken):
                    continue
                taken.append((start, end))
                assigned = re.search(rf"(?<![\w-]){re.escape(dimension)}\s*=\s*$", question[:start], re.IGNORECASE)
                if assigned:
                    taken.append((assigned.start(), start))
                if re.search(rf"\b(?:{exclusion})\s+(?:(?:{article})\s+)?$", question[:start], re.IGNORECASE):
                    raise _Stop(Answer(kind, message_id=av.MSG_REFUSED))  # "excluding Tier1" is not built in G4
                values = per_dimension.setdefault(dimension, [])
                if value not in values:
                    values.append(value)
        if any(len(values) > 1 for values in per_dimension.values()):
            raise _Stop(Answer(kind, message_id=MSG_BREAKDOWN))  # two groups of one dimension: one group at a time
        return {dimension: values[0] for dimension, values in per_dimension.items()}, taken

    def _period_in(self, text: str, kind: str) -> tuple[tuple[_dt.date, _dt.date] | None, list[tuple[int, int]]]:
        """(the period the question states, where it stands). `text` is the question with the parameters and everything the catalogue
        names already blanked by position (`language.blank`), so a year inside a listed name is no period. Read: ISO day(s), a
        year-month ("2026-12"), a month name with or without a year, a bare year. Slash and dot dates are never read (day and month
        order is ambiguous): their digits stay outside the returned spans, where the rest rule refuses them. None when the question
        states no period."""
        lang = language.load()
        refuse = _Stop(Answer(kind, message_id=av.MSG_REFUSED))
        spans: list[tuple[int, int]] = []

        def left(spans_: Sequence[tuple[int, int]]) -> str:
            return language.blank(text, spans_)

        days = []
        for match in _ISO_DAY.finditer(text):
            try:
                year, month, day = match.groups()
                days.append(_dt.date(int(year), int(month), int(day)))
            except ValueError:
                raise refuse from None
            spans.append(match.span())
        year_months = []
        for match in _YEAR_MONTH.finditer(left(spans)):
            year_months.append((int(match.group(1)), int(match.group(2))))
            spans.append(match.span())
        plain = [m for m in lang.months if m not in lang.months_capitalised_only]
        capital = [m.capitalize() for m in lang.months if m in lang.months_capitalised_only]
        month_re = re.compile(rf"\b((?i:{lang.alternatives(plain)})|{lang.alternatives(capital)})\b(?:\s+(\d{{4}})(?![\d-]))?")
        months = list(month_re.finditer(left(spans)))
        spans += [match.span() for match in months]
        years = list(_BARE_YEAR.finditer(left(spans)))
        spans += [match.span() for match in years]
        if sum(bool(x) for x in (days, year_months, months, years)) > 1 or len(days) > 2 or len(year_months) > 1 or len(months) > 1 \
                or len(years) > 1:
            raise refuse
        try:  # a year outside the calendar ("in 0000", "December 9999", "2026-13") is refused, never a crash
            if days:
                if days[-1] < days[0]:
                    raise refuse
                return (days[0], days[-1] + _dt.timedelta(days=1)), spans
            if year_months:
                return self._month_range(*year_months[0], len(lang.months)), spans
            if months:
                number = lang.months.index(months[0].group(1).casefold()) + 1
                today = self._today()
                year = int(months[0].group(2)) if months[0].group(2) else (today.year if number <= today.month else today.year - 1)
                return self._month_range(year, number, len(lang.months)), spans
            if years:
                year = int(years[0].group(1))
                return (_dt.date(year, 1, 1), _dt.date(year + 1, 1, 1)), spans
        except ValueError:
            raise refuse from None
        return None, spans

    @staticmethod
    def _month_range(year: int, month: int, months_in_year: int) -> tuple[_dt.date, _dt.date]:
        start = _dt.date(year, month, 1)
        return start, (_dt.date(year + 1, 1, 1) if month == months_in_year else _dt.date(year, month + 1, 1))

    # ---- release checks ----------------------------------------------------------------------------------------------------

    def _row_rules(self, builds: Sequence[tuple[mb.MetricSpec, mb.Built]], principal_id: str) -> dict[str, Any]:
        """The principal's row rule for every table the measures read (None: the table has no row rule)."""
        source = self._catalogue.source_id
        tables = dict.fromkeys(table for _, built in builds for table in built.certificate.get("home_facts", ()))
        return {table: self._gate.row_filter(principal_id, f"{source}/{table.replace('.', '/')}") for table in tables}

    def _check_sentences(self, stored: Answer, builds: Sequence[tuple[mb.MetricSpec, mb.Built]]) -> None:
        """A stored number that left rows out is released only while the catalogue can say so, like a fresh one."""
        for label in stored.labels:
            kind, _, rest = label.partition(":")
            if kind not in _DATE_SENTENCES:
                continue
            table, _, count = rest.rpartition(":")
            if _date_sentence(kind, table, count):
                continue
            for spec, built in builds:
                for name, column, strict in built.decision.time_validation_sources:
                    if name == table:
                        raise self._date_refusal(spec, table, column, strict, {kind: count}, int(count))

    def _rows_visible(self, route: ar.Route, builds: Sequence[tuple[mb.MetricSpec, mb.Built]], principal_id: str,
                      period: tuple[_dt.date, _dt.date] | None, scope: Mapping[str, Any]) -> None:
        """Top PM ruling (major 4), run when a value is empty or 0: the rows this principal may see for the asked period, BEFORE the
        question's own filters, are counted on every table the measures read. None visible under a row rule: the access refusal
        (MSG-ACC-01), which never tells whether rows exist. None at all without a row rule: no data (MSG-SEM-15), never 0."""
        for table, rows in self._row_rules(builds, principal_id).items():
            counted = mb.visible_rows(self._catalogue.model, table, period=period, row_filter=rows, dialect=self._connector.dialect)
            found = self._connector.execute_query(counted.sql(self._connector.dialect))
            if not (found and found[0][mg.VALUE_COLUMN]):
                if not pg.lets_every_row(rows):  # a real row rule: never tell whether hidden rows exist
                    raise _Stop(Answer(route.kind, message_id=pg.MSG_DENIED))
                raise _Stop(Answer(route.kind, message_id=MSG_NO_DATA, **scope))


    def _recheck(self, route: ar.Route, handoff: rc.AnswerHandoff) -> None:
        """G5 SEAM: the entrypoint's pre-release recheck. Any change since authorization releases nothing."""
        now, before = self._entry.recheck_before_release(handoff), handoff.authorization
        if not now.allowed or (now.acl_version, now.effective_role_scope) != (before.acl_version, before.effective_role_scope):
            raise _Stop(Answer(route.kind, message_id=pg.MSG_CHANGED))

    @staticmethod
    def _stale(handoff: rc.AnswerHandoff) -> str | None:
        """Freshness decisions are G5's; a refused or missing one stops before any data is read."""
        if not handoff.freshness or any(r.decision is rc.FreshnessDecision.REFUSE for _, r in handoff.freshness):
            return next((r.message_id for _, r in handoff.freshness if r.message_id), pg.MSG_DENIED)
        return None

    def _permitted_passages(self, items: Sequence[Any], principal_id: str, call: _Call) -> tuple[list[tr.Passage], list[Any]]:
        """Saved items with text and an access path, permission filtered before anything looks at their words. Items the gate
        emptied or marked unusable are left out and counted (BL-G5-14); the count is audited, never their names."""
        left_out = [i for i in items if _unusable(i)]
        call.left_out = len(left_out)
        usable = [i for i in items if not _unusable(i) and i.content.get("text") and i.content.get("resource")]
        allowed = set(self._gate.permitted(principal_id, [str(i.content["resource"]) for i in usable], surface=pg.Surface.INDEX))
        kept = [i for i in usable if i.content["resource"] in allowed]
        return [tr.Passage(i.item_id, str(i.content["resource"]), str(i.content["text"])) for i in kept], kept

    def _search_ignore(self) -> tuple[str, ...]:
        """Words that find no passage: the configured ignore list, the router's text cue words and the language file's filler and
        document words."""
        lang = language.load()
        return tuple(dict.fromkeys([*self._ignore, *self._router.text_cue_words, *lang.filler_words, *lang.document_words]))

    def _passages(self, route: ar.Route, question: str, principal_id: str, passages: Sequence[tr.Passage],
                  items: Sequence[Any]) -> list[tr.Passage]:
        if route.kind == ar.METRIC:
            return []
        hidden = self._catalogue.hidden_names
        reader, winners = _Items(items), set()
        for item in items:
            out = kr.resolve(item.subject, dict(item.scope), self._today(), reader, self._resolve)
            if out.status == kr.STATUS_RESOLVED:
                winners.update(out.winner_ids)
            elif re.search(rf"(?<!\w){re.escape(item.subject)}(?!\w)", question, re.IGNORECASE):
                # G5 SEAM: masking. This cleans the resolver wording afterwards; replace with the shared build-from-allowed-fields function.
                words = self._gate.mask_output(kr.render_message(out, hidden_names=hidden), hidden_names=hidden)
                raise _Stop(Answer(route.kind, message_id=out.message_id, message=words))
        current = [p for p in passages if p.passage_id in winners]
        if route.identifiers:
            found = tr.lookup(route.identifiers, current, self._gate, principal_id, hidden_names=hidden)
        else:
            found = tr.search(question, current, self._gate, principal_id, ignore_words=self._search_ignore(),
                              limit=self._config.get("retrieval.final_top_k"), hidden_names=hidden,
                              share=float(self._config.get("retrieval.text_match_share")))
        if not found:
            raise _Stop(self._nothing_found(route.kind, question))
        return found

    def _plans(self, route: ar.Route, question: str, principal_id: str, period: tuple[_dt.date, _dt.date] | None,
               span: tuple[str, str] | None, filters: tuple[mg.Filter, ...],
               applied: Mapping[str, str], call: _Call) -> list[tuple[mb.MetricSpec, mb.Built]]:
        """Plan every asked measure before any data is read. A period or filter the question states but the plan would not
        apply is refused, never silently dropped."""
        if not route.metrics:
            return []
        cat = self._catalogue
        values = self._values(call)
        specs = [m for m in cat.metrics if m.metric_id in route.metrics]
        names = [alias for m in specs for alias in m.aliases]
        # THE rest rule (top PM ruling M2+M4): after recognition every word and sign of the question must have been consumed (a
        # measure, a period, a group, a member, a parameter value, a document id, or a filler word or sign of language.en.yaml).
        # Anything left over is refused here, before any measure query and before any cache read or write.
        rest = self._rest(question, route, call)
        if rest.numbers:
            # a number nothing accounts for ("last 30 days", "top 5", "01/12/2026", "at 9:00"): never a number for another scope
            raise _Stop(Answer(route.kind, message_id=av.MSG_REFUSED))
        if language.load().asks_for_breakdown(question, self._dimension_words()):
            raise _Stop(Answer(route.kind, message_id=MSG_BREAKDOWN))  # grouped answers are not built in G4
        if rest.words:  # a word nothing accounts for may be a filter or change the meaning: never answer as if it were not there
            cleaned = [self._clean(w) for w in rest.words]
            shown = language.load().show_words(cleaned, lambda text: text)
            raise _Stop(Answer(route.kind, message_id=MSG_UNKNOWN_WORD, message=get_message(MSG_UNKNOWN_WORD, words=shown),
                               refused_words=tuple(cleaned)))
        if rest.signs:  # "%", "/", ":", "-", an invisible character ...: refused, never read past
            raise _Stop(Answer(route.kind, message_id=av.MSG_REFUSED))
        if not av.qualifiers_ok(
            question, period=span, filters=tuple(applied.items()), known_values=values, names=names,
        ):
            raise _Stop(Answer(route.kind, message_id=av.MSG_REFUSED))
        if any(str(f.value) not in values for f in filters):
            # a filter on a value the catalogue does not list exactly (or a catalogue that lists none) can not be confirmed: refuse,
            # never answer without it
            raise _Stop(Answer(route.kind, message_id=av.MSG_REFUSED))
        source = cat.source_id
        builds = []
        for spec in sorted(specs, key=lambda m: route.metrics.index(m.metric_id)):
            built = mb.build(
                spec, cat.model, declared=cat.parameters, overrides=route.parameters, period=period, filters=filters,
                dialect=self._connector.dialect,
                source_id=source, row_filter=lambda table: self._gate.row_filter(principal_id, f"{source}/{table.replace('.', '/')}"),
            )
            if not built.decision.allowed:
                # only a refusal with its own admin message carries an admin record; the others are fully told by their message
                record = {_ADMIN_KEY: _ADMIN_TYPE, **dict(built.decision.details)} if built.decision.message_id == mg.MSG_UNKNOWN_TYPE else {}
                message = self._incomplete_text(dict(built.decision.details)) if built.decision.message_id == mg.MSG_INCOMPLETE \
                    else built.decision.message
                raise _Stop(Answer(route.kind, message_id=built.decision.message_id, message=message,
                                   admin_record=record))
            builds.append((spec, built))
        return builds

    def _incomplete_text(self, fields: Mapping[str, str]) -> str:
        """MSG-SEM-03 for the user: the measures' names stand where the catalogue text has table names (table names are technical)."""
        names = {m.metric_id: m.name or m.metric_id for m in self._catalogue.metrics}
        first, second = (names.get(str(fields.get(k)), str(fields.get(k))) for k in ("metric_a", "metric_b"))
        return get_message(mg.MSG_INCOMPLETE, metric_a=first, metric_b=second, table_a=first, table_b=second)

    def _rest(self, question: str, route: ar.Route, call: _Call) -> language.Leftovers:
        """What is left of the question after everything `_stated` recognised (`call.consumed`) and the permitted document ids the
        route names were consumed by position. The known words are the language file's filler, document and latest words only: no
        admin list and no exclusion word ("not", "except", "without" change the meaning) can make a word disappear."""
        spans = list(call.consumed)
        spans += language.phrase_spans(question, route.identifiers, spans)
        lang = language.load()
        return language.rest_of(language.blank(question, spans), words=(*lang.filler_words, *lang.document_words, *lang.latest_words),
                                signs=lang.filler_signs)

    def _dimension_words(self) -> list[str]:
        """The words that name a dimension: its id (also spoken with spaces) and the pack's dimension terms and synonyms."""
        cat = self._catalogue
        spoken = [d.id.replace("_", " ") for d in cat.model.dimensions]
        return [*(d.id for d in cat.model.dimensions), *spoken, *cat.dimension_words]

    def _phrases(self, route: ar.Route, call: _Call) -> list[str]:
        """Everything the catalogue names: measure names and aliases, glossary terms, listed values, dimensions, measures, parameters,
        document ids."""
        cat = self._catalogue
        phrases = [alias for m in cat.metrics for alias in m.aliases] + list(cat.glossary_terms) + list(self._values(call))
        return phrases + [d.id for d in cat.model.dimensions] + [m.id for m in cat.model.measures] + list(cat.parameters) + list(route.identifiers)

    def _claims(self, builds: Sequence[tuple[mb.MetricSpec, mb.Built]], span: tuple[str, str] | None,
                applied: Mapping[str, str], call: _Call) -> list[av.ClaimRecord]:
        claims: list[av.ClaimRecord] = []
        with self._date_state(builds):  # counts of left-out rows and the numbers come from one state of the data
            for spec, built in builds:
                decision = built.decision
                if not decision.counted:
                    self._check_dates(spec, decision, call)
                rows = self._connector.execute_query(decision.sql(self._connector.dialect))
                if decision.counted:  # one statement: the counts came with the number
                    self._judge_dates(spec, decision.time_validation_sources[0], rows, call)
                    grouped = len(decision.columns) > len((mg.VALUE_COLUMN,))
                    rows = [{name: row[name] for name in decision.columns} for row in rows if not grouped or row["g3_inside"]]
                claims += av.bind(rows, metric_id=spec.metric_id, unit=spec.unit, label=spec.name or spec.metric_id, filters=applied,
                                  period=span, certificate_id=built.certificate["certificate_id"])
        return claims

    @contextmanager
    def _date_state(self, builds: Sequence[tuple[mb.MetricSpec, mb.Built]]) -> Iterator[None]:
        """Where counts and numbers need several statements (first / last, two fact tables) they are read from one snapshot; a
        source without snapshot reading is refused rather than locked."""
        counted = [(spec, built.decision.time_validation_sources) for spec, built in builds if built.decision.time_validation_plans]
        if not counted:
            yield
            return
        try:
            with self._connector.snapshot():
                yield
        except SnapshotUnavailable:
            spec, ((table, column, _), *_) = counted[0]
            why = f"{get_message(mg.MSG_WHY_PERIOD)} ({self._clean(f'{table}.{column}')})"
            raise _Stop(Answer(ar.REFUSAL, message_id=mg.MSG_CANNOT_PLAN,
                               message=get_message(mg.MSG_CANNOT_PLAN, metric=spec.metric_id, why=why),
                               admin_record={"table": table, "column": column})) from None

    def _check_dates(self, spec: mb.MetricSpec, decision: mg.Decision, call: _Call) -> None:
        """Rows the user may see whose text date is missing or unreadable are counted and noted on the answer. No number when the
        unreadable share of the filled dates is above the setting, or on any unreadable date for a first / last value."""
        for plan, source, tied in zip(decision.time_validation_plans, decision.time_validation_sources, decision.time_tie_plans,
                                      strict=True):
            if tied is not None:  # two rows of one object at one moment: which of them is first / last cannot be told
                found = self._connector.execute_query(mg.Decision(True, plan=tied, columns=("g3_ties",)).sql(self._connector.dialect))
                if found[0]["g3_ties"]:
                    table, column, strict = source
                    ties = int(found[0]["g3_ties"])
                    raise self._date_refusal(spec, table, column, strict, {"same_moment_rows": str(ties)}, ties)
            guard = mg.Decision(True, plan=plan, columns=tuple(name for _, name in _DATE_NOTES))
            self._judge_dates(spec, source, self._connector.execute_query(guard.sql(self._connector.dialect)), call)

    def _judge_dates(self, spec: mb.MetricSpec, source: tuple[str, str, bool], found: Sequence[Mapping[str, Any]],
                     call: _Call) -> None:
        """`found` has one row per group of the question, the worst unreadable share first."""
        table, column, strict = source
        limit = float(self._config.get("answer.max_unreadable_date_share"))
        totals = [0, 0]
        for group in found:
            missing, unreadable = (int(group[name] or 0) for _, name in _DATE_NOTES)
            filled = int(group["g3_rows"] or 0) - missing
            if unreadable and (strict or unreadable > limit * filled):
                raise self._date_refusal(spec, table, column, strict, {"unreadable_rows": str(unreadable)}, unreadable)
            totals = [totals[0] + missing, totals[1] + unreadable]
        if len(found) >= int(self._config.get("sources.max_rows_per_query")):
            # the groups came worst first, so none is above the share; but the list is cut and what was left out cannot be said in full
            raise self._date_refusal(spec, table, column, strict, {"groups_read": str(len(found))}, len(found))
        for (kind, _), count in zip(_DATE_NOTES, totals):
            if count and not _date_sentence(kind, table, count):  # rows left out that the answer could not say: no number
                raise self._date_refusal(spec, table, column, strict, {kind: str(count)}, count)
            if count:
                call.date_notes.append(f"{kind}:{table}:{count}")

    def _date_refusal(self, spec: mb.MetricSpec, table: str, column: str, strict: bool, left_out: Mapping[str, str], count: int) -> _Stop:
        why = get_message(mg.MSG_WHY_SEMI if strict else mg.MSG_WHY_PERIOD)
        message = get_message(mg.MSG_CANNOT_PLAN, metric=spec.metric_id, why=f"{why} ({self._clean(f'{table}.{column}')}: {count})")
        return _Stop(Answer(ar.REFUSAL, message_id=mg.MSG_CANNOT_PLAN, message=message,
                            admin_record={"table": table, "column": column, **left_out}))

    def _verified(self, route: ar.Route, claims: list[av.ClaimRecord], builds: Sequence[tuple[mb.MetricSpec, mb.Built]],
                  found: Sequence[tr.Passage], draft: Draft | None, call: _Call) -> Answer:
        # G5 SEAM: masking. Text, labels, ids and citations must be built field by field from allowed columns (shared G5 function).
        settings = av.VerifierSettings.from_config(self._config)
        parts = [av.render(claims, settings)] if claims else []
        parts += [f"{p.text} [{p.passage_id}]" for p in found]
        rendered = "\n".join(parts)
        text = draft(rendered, claims, found) if draft else rendered
        outcome = av.verify(
            text, claims, settings=settings, sensitive=self._sensitive, clock=self._clock,
            citations=[av.Citation(p.passage_id, p.text) for p in found], sources={p.passage_id: p.text for p in found},
            restricted_values=self._catalogue.hidden_names, known_values=self._values(call),
        )
        if not outcome.ok:
            raise _Stop(Answer(route.kind, message_id=outcome.message_id))
        labels = tuple(dict.fromkeys([*(note for _, built in builds for note in built.decision.notes), *call.date_notes]))
        evidence = tuple(p.passage_id for p in found) + tuple(c.plan_certificate_id for c in claims)
        return replace(Answer(route.kind), text=text, evidence=evidence, labels=labels)

    def _record(self, principal_id: str, out: Answer, call: _Call) -> None:
        """An audit failure raises, so nothing is returned unrecorded. Names typed by the user were cleaned before they got here."""
        notices = {"admin_notices": list(self._catalogue.admin_notices)} if self._catalogue.admin_notices else {}
        self._write(_REFUSED if out.message_id else _RELEASED,
                    {"principal": principal_id, "route": out.kind, "message_id": out.message_id,
                     "admin_record": dict(out.admin_record), "evidence_count": len(out.evidence), "left_out": call.left_out,
                     "refused_words": [self._clean(w) for w in out.refused_words[: language.load().max_shown]], **notices})

    def _record_failure(self, principal_id: str, error: Exception, call: _Call) -> None:
        """The error TYPE only: its text can carry SQL or values. Nothing was released."""
        self._write(_FAILED, {"principal": principal_id, "error_type": type(error).__name__, "released": False,
                              "left_out": call.left_out})

    def _write(self, kind: str, details: dict[str, object]) -> None:
        self._audit.record_event(
            # an answer is a local engine event written to the local audit store (the same convention as the knowledge store): never a
            # TDS connection of its own (deep-read 25)
            kind=kind, rule_id=_AUDIT_RULE, pid=os.getpid(), protocol=_AUDIT_PROTOCOL,
            remote_ip=str(self._config.get("network.engine_host")), remote_port=self._port, details=details,
        )
