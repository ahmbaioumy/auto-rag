"""OWN-28 "ask back": when the app is not sure what is meant it asks ("Do you mean ...?") and answers after the confirmation.

One thin step after the normal answer of `AnswerEngine` (PM ruling 24 Dec: fixed code decides, never the model; difflib only).
- Suggestions are built ONLY from the names THIS user may see now (the visible measure names, the members read with the user's
  rights, the month names). A forbidden name is treated exactly like an invented word (ruling T7).
- Every suggestion is a complete question which the engine itself accepts (dry run: route, rights, period, filters, plan; no number).
- The button only sends that question as a new question: rights, certificate, release check and audit run again, the text is not
  trusted. That the user confirmed it is remembered per conversation here (memory only) and written to the audit.
- An obvious typing mistake (setting `ask_back_obvious_typo`) is answered at once, with the note "I read ... as ..." and "Change".
No operating value stands in this file: they are settings (`answer.*`, topic answers) or texts of the strings file.
"""

from __future__ import annotations

import collections
import dataclasses
import datetime as _dt
import difflib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Sequence

from autorag.engine import answer_router as ar
from autorag.engine import answer_verifier as av
from autorag.engine import language
from autorag.engine import metric_guards as mg
from autorag.engine import policy_gate as pg
from autorag.engine.config import ConfigError, ConfigService, get_message
from autorag.engine.periods import included_days

_QUESTION, _AND, _FOR, _FOR_DIM, _BY = "MSG-SEM-80", "MSG-SEM-81", "MSG-SEM-82", "MSG-SEM-83", "MSG-SEM-84"
_IN_MONTH, _IN_YEAR, _ON_DAY, _BETWEEN = "MSG-SEM-85", "MSG-SEM-86", "MSG-SEM-87", "MSG-SEM-88"
_MEAN, _WHICH, _NOT_APPLIED, _ALL_DATES_PART, _UNKNOWN = "MSG-SEM-70", "MSG-SEM-71", "MSG-SEM-72", "MSG-SEM-76", "MSG-SEM-77"
NOTE_CONFIRMED, NOTE_READ_AS, NOTE_YEAR_TAKEN = "MSG-SEM-73", "MSG-SEM-74", "MSG-SEM-75"
_YES, _NO, _NONE, _CHANGE = "MSG-SEM-90", "MSG-SEM-91", "MSG-SEM-92", "MSG-SEM-93"
# what happened to the period of a question: the newest month offered, an asked period missing, not read, or without data
_NEWEST_TAKEN, _ASKED_FOR, _UNREAD_PERIOD, _NO_DATA_THERE = "MSG-SEM-63", "MSG-SEM-65", "MSG-SEM-68", "MSG-SEM-69"
_SAY_IT = "answer_and_say"
_TOKEN = re.compile(r"[^\W_]+")
_ISO = re.compile(r"(?<![\d-])\d{4}-\d{2}-\d{2}(?![\d-])")
# Technical constant, not an operating value (PM, askback2): a pure FORMAT rule that reads four digits starting 19 or 20 as a year.
_YEAR = r"(?:19|20)\d\d"
# Technical constant (PM, askback2): likeness scores are compared rounded to this many places, so that equal readings tie.
_SCORE_PLACES = 2


@dataclass(frozen=True)
class Choice:
    """One button: `label` is shown, `value` is sent as the new question."""
    label: str
    value: str
    plain: str = ""  # a short line shown first; `label` then stands under it as "How I read it"


@dataclass(frozen=True)
class _Offer:
    """A question the engine accepts, with what it needs to be shown and checked."""
    question: str
    all_dates: bool
    resources: tuple[str, ...]
    period: Any = None


@dataclass(frozen=True)
class _Entry:
    """One name the user may see: `words` as written, `kind` = measure | month | group | member."""
    words: tuple[str, ...]
    kind: str


@dataclass
class _Dialog:
    shown_buttons: tuple[str, ...] = ()  # the questions of the last turn's buttons
    asked: str = ""  # the question they were shown for
    change: tuple[_Offer, ...] = ()  # what the "Change" button of a corrected answer shows
    in_row: int = 0  # questions back in a row
    declined: dict[str, set[str]] = dataclasses.field(default_factory=dict)
    access: object = None  # who the user was (rights version and roles) when the lists above were made


class _Vocabulary:
    """What one user may see now, read once per question."""

    def __init__(self, ask: "AskBack", question: str, principal_id: str) -> None:
        e = ask.engine
        cat = e._catalogue  # noqa: SLF001
        self.specs = e._visible_measures(principal_id, question)  # noqa: SLF001 - rights and visible rows checked
        self.hidden_aliases = {alias.casefold() for s in cat.metrics if s not in self.specs
                               for alias in (*s.aliases, *s.shared_aliases, s.name or "")}
        self.members = ask._members(principal_id) if self.specs else ()  # noqa: SLF001 - nothing to read without a measure
        self.entries: list[_Entry] = []
        self._seen: set[_Entry] = set()
        for spec in self.specs:
            for alias in (*spec.aliases, *spec.shared_aliases):
                self._add(alias, "measure")
        dimensions = {dim for dim, _ in self.members}
        self.group_words: list[str] = []
        for dim in sorted(dimensions):
            for term in (dim.replace("_", " "), *cat.dimension_aliases.get(dim, ())):
                self._add(term, "group")
                self.group_words.append(term)
        for _, value in self.members:
            self._add(value, "member")
        lang = language.load()
        for month in lang.months:
            self._add(month.capitalize(), "month")
        known: set[str] = set()
        for name in vars(lang):
            value = getattr(lang, name)
            if isinstance(value, tuple) and all(isinstance(item, str) for item in value):
                for item in value:
                    known.update(t.casefold() for t in _TOKEN.findall(item))
        for entry in self.entries:
            known.update(word.casefold() for word in entry.words)
        for term in cat.glossary_terms:
            if term.casefold() not in self.hidden_aliases:
                known.update(t.casefold() for t in _TOKEN.findall(term))
        self.known = known

    def _add(self, text: str, kind: str) -> None:
        words = tuple(text.split())
        if words and (entry := _Entry(words, kind)) not in self._seen:
            self._seen.add(entry)
            self.entries.append(entry)


def _one_edit(a: str, b: str) -> bool:
    """Exactly one letter missing, extra, wrong, or two neighbours swapped."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        if len(diff) == 1:
            return True
        return len(diff) == 2 and diff[1] == diff[0] + 1 and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]]
    short, long = sorted((a, b), key=len)
    return any(long[:i] + long[i + 1:] == short for i in range(len(long)))


@dataclass(frozen=True)
class _Fix:
    """One unknown typed word and a name it may stand for."""
    start: int
    end: int
    typed: str
    word: str  # the replacement
    read: str  # the name as the user will read it
    score: float
    one_edit: bool
    kind: str
    name_words: int
    phrase: str  # the typed words that stand for the whole name


class AskBack:
    def __init__(self, engine: Any) -> None:
        self.engine = engine
        self._dialogs: collections.OrderedDict[tuple[str, str], _Dialog] = collections.OrderedDict()

    # ---- settings ----------------------------------------------------------------------------------------------------------

    def _set(self, key: str) -> Any:
        return self.engine._service.engine_setting("answer", key)  # noqa: SLF001

    def _max_question_chars(self) -> int:
        service = self.engine._service  # noqa: SLF001
        try:
            return int(service.engine_setting("web", "max_question_chars"))
        except (KeyError, ConfigError):
            path = Path(__file__).resolve().parent.parent / "ui" / "settings.proposal.yaml"
            return int(ConfigService._read_yaml_dict(path, "settings")["web"]["max_question_chars"])  # noqa: SLF001

    def _access(self, principal_id: str) -> object:
        """The access identity an answer handoff carries (roles and rights version; every stored change of rights or row rules
        moves the version). Not readable: a value equal to nothing, so it counts as changed."""
        try:
            now = self.engine._gate.check(principal_id, ())  # noqa: SLF001
            return now.effective_role_scope, now.acl_version
        except Exception:
            return object()

    # ---- entry -------------------------------------------------------------------------------------------------------------

    def forget(self, key: tuple[str, str]) -> None:
        self._dialogs.pop(key, None)

    def respond(self, question: str, principal_id: str, conversation_id: str,
                run: Callable[[str], tuple[Any, Any]]) -> tuple[Any, Any, dict[str, object]]:
        """(the answer to show, what the run learned, extra audit fields). `run` is one full normal answer of the engine."""
        e = self.engine
        key = (principal_id, conversation_id)
        state = self._dialogs.pop(key, None) or _Dialog()
        self._dialogs[key] = state
        while len(self._dialogs) > int(e._service.engine_setting("app_main", "release_records_max")):  # noqa: SLF001
            self._dialogs.popitem(last=False)
        audit: dict[str, object] = {}
        e._tls.ask_members = None  # noqa: SLF001 - never the list read for an earlier question
        word = question.strip().casefold()
        access = self._access(principal_id)
        stale, state.access = bool(state.shown_buttons or state.change) and state.access != access, access
        if stale:  # the lists were made for other rights: gone. A clicked question runs as a new one.
            state.shown_buttons, state.change, state.asked, state.in_row = (), (), "", 0
            if word in (get_message(_CHANGE).casefold(), get_message(_NO).casefold(), get_message(_NONE).casefold()):
                gone = ae_ids().Answer(ar.REFUSAL, message_id=pg.MSG_CHANGED)
                return e._hidden_now_pass(e._worded(gone)), None, {"access_changed": True}  # noqa: SLF001
        if state.shown_buttons and word in (get_message(_NO).casefold(), get_message(_NONE).casefold()):
            state.declined.setdefault(state.asked.casefold(), set()).update(state.shown_buttons)
            out, call = self._list_reply(principal_id, state.asked), None
            state.shown_buttons, state.change, state.in_row = (), (), 0
            return out, call, {"declined_suggestions": True}
        if state.change and word == get_message(_CHANGE).casefold():
            # rights as of now; no dry run here: between answers the engine does not hold the catalogue of the active data
            state.change = tuple(o for o in state.change if e._gate.check(principal_id, o.resources).allowed)  # noqa: SLF001
            if not state.change:
                state.shown_buttons, state.in_row = (), 0
                return self._list_reply(principal_id, state.asked), None, {"change_asked": True}
            out = self._change_reply(state)
            state.shown_buttons = tuple(o.question for o in state.change)
            state.change = ()
            return out, None, {"change_asked": True}
        confirmed = question in state.shown_buttons
        if confirmed:
            audit.update(confirmed_after_ask=True, asked_for=e._clean(state.asked))  # noqa: SLF001
        state.shown_buttons, state.change = (), ()
        e._tls.ask_members = None  # noqa: SLF001
        out, call = run(question)
        e._tls.ask_members = tuple(call.members) if call is not None and call.members else None  # noqa: SLF001
        if confirmed:
            out = self._day_warned(state.asked, question, principal_id, out)
            out = self._noted(out, "confirmed", (("question", e._echo(question)),), NOTE_CONFIRMED)  # noqa: SLF001
        if out.message_id == ae_ids().MSG_SHARED_NAME:  # one name, several figures: the engine gave no number
            shared = self._shared_reply(question, question, principal_id, state, out)
            if shared is not None:
                return shared, call, {**audit, "asked_back": True}
            state.in_row = 0
            return out, call, audit
        if out.choices or getattr(out, "ai_steps", 0):  # ai-wire W2: the AI led (or asked itself): ask back never asks as well
            state.in_row = 0
            return out, call, audit
        text_instead = None
        if out.message_id is None and self._maybe_mistyped(question, out):  # a document quote for a mistyped figure name
            text_instead, out = out, self._list_reply(principal_id, question)
        if out.message_id is None:
            state.in_row = 0
            return self._year_note(question, out), call, audit
        if state.in_row >= int(self._set("ask_back_max_in_row")):  # enough questions back: what can be asked
            state.in_row = 0
            if out.message_id != ae_ids().MSG_NOTHING_FOUND:
                out = self._with_list(out, principal_id, question)
            return out, call, audit
        if confirmed or out.answer_notes or out.admin_record:
            state.in_row = 0
            return out, call, audit
        plan = self._plan(question, principal_id, out, run)
        if text_instead is not None and (plan is None or not plan[2]):  # no mistyped name after all: the quote stands
            return text_instead, call, audit
        if plan is None:
            return out, call, audit
        corrected, vocabulary, fixes, offers, said = plan
        if corrected is not None:  # an obvious typing mistake: answered at once, and said
            second, second_call = run(corrected)
            fix = fixes[0]
            if second.message_id == ae_ids().MSG_SHARED_NAME:  # the correction leads to a name of several figures: asked
                typed, read = e._echo(fix.phrase), e._clean(fix.read)  # noqa: SLF001
                second = self._noted(second, "read_as", (("typed", typed), ("read", read)), NOTE_READ_AS)
                audit.update(original=e._clean(question), reading=e._clean(corrected))  # noqa: SLF001
                shared = self._shared_reply(corrected, question, principal_id, state, second)
                if shared is not None:
                    return shared, second_call, {**audit, "asked_back": True}
                state.in_row = 0
                return second, second_call, audit
            if second.message_id not in (ae_ids().MSG_UNKNOWN_WORD, ae_ids().MSG_NOTHING_FOUND, av.MSG_REFUSED):
                typed, read = e._echo(fix.phrase), e._clean(fix.read)  # noqa: SLF001
                second = self._noted(second, "read_as", (("typed", typed), ("read", read)), NOTE_READ_AS)
                audit.update(original=e._clean(question), reading=e._clean(corrected))  # noqa: SLF001
                state.change = self._other_readings(corrected, principal_id, vocabulary)
                state.asked = question
                state.in_row = 0
                if state.change:
                    second = dataclasses.replace(second, choices=(Choice(get_message(_CHANGE), get_message(_CHANGE)),))
                return self._year_note(corrected, second), second_call, audit
        declined = state.declined.get(question.casefold(), set())
        offers = [o for o in offers if o.question not in declined]
        if not offers:
            if said:  # no button, and why: a period that is not read or has no data is never replaced by another one
                out = e._hidden_now_pass(dataclasses.replace(out, message=f"{out.message} {said}"))  # noqa: SLF001
            if declined and out.message_id != ae_ids().MSG_NOTHING_FOUND:
                out = self._with_list(out, principal_id, question)
            state.in_row = 0
            return out, call, audit
        state.asked, state.shown_buttons, state.in_row = question, tuple(o.question for o in offers), state.in_row + 1
        return self._asking(out, offers, said), call, {**audit, "asked_back": True}

    def _day_warned(self, asked: str, question: str, principal_id: str, out: Any) -> Any:
        """S9 after a click: the question behind the button asked for today's or the latest figure, so a number that stands for
        older days says so at the number. When the newest day can not be read, no number is shown (never an unmarked one)."""
        e, ae, lang = self.engine, ae_ids(), language.load()
        if out.message_id is not None or out.period is None or out.day_notice \
                or not (lang.asks_for_latest(asked) or lang.asks_for_today(asked)):
            return out
        dry, newest = self._dry(question, principal_id), None
        if dry is not None:
            route, _, filters, builds = dry
            newest = e._newest_day(e._probe_groups(route, builds, principal_id, None, filters))  # noqa: SLF001
        if newest is None or newest.status != ae._FOUND or newest.day is None:  # noqa: SLF001
            return e._hidden_now_pass(e._worded(ae.Answer(out.kind, message_id=av.MSG_REFUSED,  # noqa: SLF001
                                                          resources=out.resources)))
        if newest.day >= e._today():  # noqa: SLF001
            return out
        return dataclasses.replace(out, day_notice=get_message(ae.MSG_OLD_DAY, day=ae._shown_value(newest.day.isoformat())))  # noqa: SLF001

    def _maybe_mistyped(self, question: str, out: Any) -> bool:
        """A text answer to a question that names a period and no figure: it may be a figure name with a typing mistake."""
        return out.kind == ar.TEXT and bool(self._period_phrases(question)) \
            and not self.engine._definition_request(question, ar.Route(ar.TEXT))  # noqa: SLF001

    # ---- the reply shapes --------------------------------------------------------------------------------------------------

    def _noted(self, out: Any, kind: str, values: tuple[tuple[str, object], ...], message_id: str) -> Any:
        ae = ae_ids()
        notes = (*out.answer_notes, ae.AnswerNote(kind, values, message_id))
        return dataclasses.replace(out, answer_notes=notes, note_texts=ae.note_sentences(notes))

    def _buttons(self, offers: Sequence[_Offer]) -> tuple[Choice, ...]:
        if len(offers) == 1:
            return (Choice(get_message(_YES), offers[0].question), Choice(get_message(_NO), get_message(_NO)))
        return (*(Choice(o.question, o.question) for o in offers), Choice(get_message(_NONE), get_message(_NONE)))

    def _sentence(self, offers: Sequence[_Offer]) -> str:
        parts: list[str] = []
        if len(offers) == 1:
            mean = get_message(_MEAN, question=offers[0].question)
            if offers[0].all_dates:
                mean = f"{mean} {get_message(_ALL_DATES_PART)}"
            parts.append(mean)
        else:
            parts.append(get_message(_WHICH))
        return " ".join(parts)

    def _asking(self, out: Any, offers: Sequence[_Offer], said: str = "") -> Any:
        """The original refusal (same id, same reason) with the question back and its buttons."""
        message = f"{out.message} {self._sentence(offers)} {said}".strip()
        resources = tuple(dict.fromkeys([*out.resources, *(r for o in offers for r in o.resources)]))
        return self.engine._hidden_now_pass(dataclasses.replace(  # noqa: SLF001
            out, message=message, choices=self._buttons(offers), resources=resources))

    def _list_reply(self, principal_id: str, question: str) -> Any:
        e = self.engine
        return e._hidden_now_pass(e._worded(e._nothing_found(ar.TEXT, question, principal_id)))  # noqa: SLF001

    def _with_list(self, out: Any, principal_id: str, question: str) -> Any:
        listed = self._list_reply(principal_id, question)
        return dataclasses.replace(out, message=f"{out.message} {listed.message}".strip())

    def _change_reply(self, state: _Dialog) -> Any:
        ae = ae_ids()
        resources = tuple(dict.fromkeys(r for o in state.change for r in o.resources))
        return self.engine._hidden_now_pass(ae.Answer(  # noqa: SLF001
            ar.METRIC, message_id=_WHICH, message=get_message(_WHICH),
            choices=self._buttons(state.change), resources=resources))

    # ---- what the user may see ---------------------------------------------------------------------------------------------

    def _members(self, principal_id: str) -> tuple[tuple[str, str], ...]:
        """Members read with this user's rights; never the catalogue's global value lists."""
        e = self.engine
        cat = e._catalogue  # noqa: SLF001
        if cat.member_reader is not None:
            found = getattr(e._tls, "ask_members", None)  # noqa: SLF001 - the live list is read once per answer
            if found is None:
                try:
                    found = e._tls.ask_members = tuple(cat.member_reader(principal_id))  # noqa: SLF001
                except mg.MemberListLimitExceeded:
                    return ()
        else:
            tables = {d.id: d.table for d in cat.model.dimensions}
            found = tuple((dim, value) for dim, value in cat.members
                          if dim in tables and pg.lets_every_row(e._gate.row_filter(  # noqa: SLF001
                              principal_id, f"{cat.source_id}/{tables[dim].replace('.', '/')}")))
        unchanged = e._member_check()  # noqa: SLF001
        return tuple((dim, value) for dim, value in found if value.strip() and unchanged(value))

    # ---- dry run: does the engine itself accept this question? --------------------------------------------------------------

    def _dry(self, question: str, principal_id: str) -> tuple[Any, Any, Any, Any] | None:
        """(route, period, filters, builds) when every check before the data query passes; None otherwise. No number is read."""
        ae, e = ae_ids(), self.engine
        call = ae._Call()  # noqa: SLF001
        try:
            if e._click_refuses(question, principal_id):  # noqa: SLF001 - never a button that answers "protected"
                return None
            route = e._route(question, ())  # noqa: SLF001
            if e._definition_request(question, route) or e._unassigned_second_measure(question, route) or not route.metrics:  # noqa: SLF001
                return None
            e._shared_name_check(route, question, principal_id)  # noqa: SLF001
            call.members = self._members(principal_id) if e._catalogue.member_reader else tuple(e._catalogue.members)  # noqa: SLF001
            e._measure_rights(route, question, principal_id)  # noqa: SLF001
            period, filters, _ = e._stated(question, route, None, (), False, call)  # noqa: SLF001
            if filters or call.group_by:
                e._measure_rights(route, question, principal_id, filters, call.group_by)  # noqa: SLF001
            span = (period[0].isoformat(), period[1].isoformat()) if period else None
            builds = e._plans(route, question, principal_id, period, span, filters,  # noqa: SLF001
                              {f.dimension: f.value for f in filters}, call)
        except ae._Stop:  # noqa: SLF001
            return None
        resources = tuple(dict.fromkeys(r for _, built in builds for r in built.resources))
        if not builds or not e._gate.check(principal_id, resources, surface=pg.Surface.CARD).allowed:  # noqa: SLF001
            return None
        return route, period, filters, builds

    # ---- understanding and wording one question ----------------------------------------------------------------------------

    def _period_phrases(self, question: str) -> list[tuple[int, int]]:
        lang = language.load()
        months = rf"(?i:{lang.alternatives(lang.months)})"
        pattern = re.compile(rf"(?<![\w-])(?:{months}(?:\s+\d{{4}}(?![\d-]))?|{_YEAR}(?![\d-]))")
        spans = [m.span() for m in _ISO.finditer(question)]
        spans += [m.span() for m in pattern.finditer(language.blank(question, spans))]
        return sorted(spans)

    def _understand(self, question: str, principal_id: str, vocabulary: _Vocabulary, *, several_periods: bool = False,
                    why: bool = False) -> tuple[Any, ...] | None:
        """(specs, periods, filters, group dimensions, words not used) of a question, read with the user's visible names only;
        None when the question can not be read. A question with words not used gets no offer (`language.unused_words`)."""
        e, lang = self.engine, language.load()
        specs = vocabulary.specs
        route = ar.route(question, metrics=specs, parameters=e._catalogue.parameters, identifiers=(),  # noqa: SLF001
                         settings=e._router, dimensions=[d.id for d in e._catalogue.model.dimensions])  # noqa: SLF001
        if route.kind not in (ar.METRIC, ar.MIXED) or route.parameter_spans:
            return None
        if lang.asks_for_latest(question) or lang.asks_for_today(question) or lang.asks_for_running_total(question):
            return None
        relative = lang.alternatives((*lang.relative_words, *lang.relative_prefixes, *lang.weekdays))
        if re.search(rf"(?<![\w-])(?:{relative})(?![\w-])", question, re.IGNORECASE):
            return None
        if re.search(rf"(?<![\w-])(?:{lang.alternatives(lang.alternative_words)})(?![\w-])", question, re.IGNORECASE) \
                and not several_periods:
            return None
        chosen = [s for s in specs if s.metric_id in route.metrics]
        spans = language.phrase_spans(question, [a for s in chosen for a in s.aliases])
        ae = ae_ids()
        call = ae._Call()  # noqa: SLF001
        call.members = vocabulary.members
        try:
            named, member_spans = e._members_in(question, route.kind, call, route)  # noqa: SLF001
            group_by, group_spans = e._group_by_in(question)  # noqa: SLF001
            spans += member_spans + group_spans
            phrases = self._period_phrases(language.blank(question, spans))
            periods = []
            if several_periods:
                for start, end in phrases:
                    found, _ = e._period_in(question[start:end], route.kind)  # noqa: SLF001
                    if found is not None:
                        periods.append(found)
            else:
                found, read = e._period_in(language.blank(question, spans), route.kind)  # noqa: SLF001
                periods = [found] if found is not None else []
                spans += read  # the day of "2 December 2026" belongs to the period, not to the left-over numbers
            spans += phrases
        except ae._Stop:  # noqa: SLF001
            return None
        spans += language.phrase_spans(question, e._store_phrases(), spans)  # noqa: SLF001
        rest = language.unused_words(question, used=spans, also=lang.why_question_words if why else (),
                                     documents=route.kind == ar.MIXED)
        if rest.numbers or rest.signs:
            return None
        filters = tuple((dim, value) for dim, value in named.items())
        return chosen, periods, filters, group_by, rest.words

    def _period_words(self, period: tuple[_dt.date, _dt.date]) -> str:
        start, end = period
        months = language.load().months
        if start.day == 1 and end == self.engine._month_range(start.year, start.month, len(months))[1]:  # noqa: SLF001
            return get_message(_IN_MONTH, month=months[start.month - 1].capitalize(), year=start.year)
        if start == _dt.date(start.year, 1, 1) and end == _dt.date(start.year + 1, 1, 1):
            return get_message(_IN_YEAR, year=start.year)
        if end - start == _dt.timedelta(days=1):
            return get_message(_ON_DAY, day=start.day, month=months[start.month - 1].capitalize(), year=start.year)
        first, last = included_days(start.isoformat(), end.isoformat())
        return get_message(_BETWEEN, start=first, end=last)

    def _alias(self, spec: Any, vocabulary: _Vocabulary) -> str | None:
        """A name of this measure that no other visible measure carries (the measure's own name first)."""
        others = {a.casefold() for s in vocabulary.specs if s is not spec for a in (*s.aliases, *s.shared_aliases, s.name or "")}
        ids = {spec.metric_id.casefold(), spec.metric_id.replace("_", " ").casefold()}  # the technical id is offered last
        names = [a for a in ((spec.name,) if spec.name in spec.aliases else ())
                 + tuple(sorted(spec.aliases, key=lambda a: a.casefold() in ids)) if a]
        return next((a for a in names if a.casefold() not in others), None)

    def _offer(self, principal_id: str, vocabulary: _Vocabulary, specs: Sequence[Any], period: Any,
               filters: Sequence[tuple[str, str]], group_by: Sequence[str] = (), unknown: Sequence[str] = ()) -> _Offer | None:
        """The complete question for these parts, only when the engine accepts it exactly so and no word of the typed question is
        left unused (`unknown`)."""
        aliases = [self._alias(s, vocabulary) for s in specs]
        if unknown or not specs or any(a is None for a in aliases):
            return None
        times = collections.Counter(value.casefold() for _, value in vocabulary.members)
        ambiguous = {folded for folded, count in times.items() if count > 1}
        text = ""
        for dim, value in filters:
            text += (get_message(_FOR_DIM, dimension=dim.replace("_", " "), value=value) if value.casefold() in ambiguous
                     else get_message(_FOR, value=value))
        for dim in group_by:
            text += get_message(_BY, dimension=dim.replace("_", " "))
        question = get_message(_QUESTION, measures=get_message(_AND).join(aliases), details=text,
                               period=self._period_words(period) if period else "")
        if len(question) > self._max_question_chars():
            return None
        dry = self._dry(question, principal_id)
        if dry is None:
            return None
        _, found, applied, builds = dry
        if (found or None) != (period or None) or {f.dimension for f in applied} != {d for d, _ in filters}:
            return None
        resources = tuple(dict.fromkeys(r for _, built in builds for r in built.resources))
        return _Offer(question, period is None, resources, period)

    def _newest_month(self, principal_id: str, vocabulary: _Vocabulary, spec: Any) -> Any:
        """The last month this user has data for, or None."""
        e = self.engine
        alias = self._alias(spec, vocabulary)
        if alias is None:
            return None
        dry = self._dry(get_message(_QUESTION, measures=alias, details="", period=""), principal_id)
        if dry is None:
            return None
        route, _, filters, builds = dry
        newest = e._newest_day(e._probe_groups(route, builds, principal_id, None, filters))  # noqa: SLF001
        if newest.status != ae_ids()._FOUND or newest.day is None:  # noqa: SLF001
            return None
        return e._month_range(newest.day.year, newest.day.month, len(language.load().months))  # noqa: SLF001

    # ---- typing mistakes ----------------------------------------------------------------------------------------------------

    def _few_persons(self, vocabulary: _Vocabulary, value: str, principal_id: str) -> bool:
        """`AnswerEngine.few_persons` in every column the value stands in."""
        e = self.engine
        catalogue = getattr(e._tls, "catalogue", None) or e.catalogue_now()  # noqa: SLF001 - an unknown id would pass
        layer = {d.id: f"{d.table}.{d.column}" for d in catalogue.model.dimensions}
        return all(e.few_persons(layer.get(d, d), value, principal_id)
                   for d, held in vocabulary.members if " ".join(held.split()) == value)

    def _fixes(self, question: str, vocabulary: _Vocabulary, principal_id: str = "") -> list[_Fix]:
        """For every unknown word of the question the names it may stand for (a known word is never corrected)."""
        tokens = [(m.group(0), m.start(), m.end()) for m in _TOKEN.finditer(question)]
        threshold = float(self._set("ask_back_similarity"))
        shortest = int(self._set("ask_back_typo_min_letters_to_correct"))  # shorter words are never corrected
        found: dict[tuple[int, str], _Fix] = {}
        for entry in vocabulary.entries:
            size = len(entry.words)
            for first in range(len(tokens) - size + 1):
                window = tokens[first:first + size]
                differ = [i for i in range(size) if window[i][0].casefold() != entry.words[i].casefold()]
                if len(differ) != 1:
                    continue
                typed, start, end = window[differ[0]]
                folded, target = typed.casefold(), entry.words[differ[0]].casefold()
                if folded in vocabulary.known or len(folded) < shortest or any(ch.isdigit() for ch in folded + target):
                    continue
                if {folded, target} & {w.casefold() for w in self._set("condition_words")}:
                    continue  # a condition word is never guessed from or into another word
                edit = _one_edit(folded, target)
                if not edit and (folded.endswith(target) or folded.startswith(target)):
                    continue  # "unpaid" is not a mistyped "paid": the typed word holds the name and says something else
                score = difflib.SequenceMatcher(None, folded, target).ratio()
                if not edit and score < threshold:
                    continue
                read = " ".join(entry.words)
                if entry.kind == "member" and not language.phrase_spans(question, [read]) \
                        and self._few_persons(vocabulary, read, principal_id):
                    continue
                fix = _Fix(start, end, typed, entry.words[differ[0]], read, score, edit, entry.kind, size,
                           question[window[0][1]:window[-1][2]])
                key = (start, fix.word.casefold())
                if key not in found or (found[key].name_words < size):
                    found[key] = fix
        by_word: dict[int, list[_Fix]] = {}
        for fix in found.values():
            by_word.setdefault(fix.start, []).append(fix)
        out: list[_Fix] = []
        for start in sorted(by_word):
            group = by_word[start]
            edits = [f for f in group if f.one_edit]
            best = max(round(f.score, _SCORE_PLACES) for f in group)
            out.extend(sorted(edits or [f for f in group if round(f.score, _SCORE_PLACES) == best], key=lambda f: f.word))
        return out

    def _obvious(self, fixes: Sequence[_Fix], vocabulary: _Vocabulary) -> bool:
        """The PM line of 24 Dec 17:00 / 17:20: all must be true, otherwise ask."""
        if self._set("ask_back_obvious_typo") != _SAY_IT or len(fixes) != 1:
            return False
        fix = fixes[0]
        meaning = {w.casefold() for w in self._set("ask_back_never_correct_words")} | {
            w.casefold() for w in self.engine._router.exclusion_words}  # noqa: SLF001
        if fix.typed.casefold() in meaning or fix.word.casefold() in meaning or not fix.one_edit or fix.kind == "member":
            return False
        least = int(self._set("ask_back_typo_min_letters"))
        if len(fix.typed) < least:
            return False
        return fix.name_words > 1 or len(fix.typed) >= int(self._set("ask_back_typo_min_letters_single_word"))

    @staticmethod
    def _replaced(question: str, fixes: Sequence[_Fix]) -> str:
        for fix in sorted(fixes, key=lambda f: -f.start):
            question = question[:fix.start] + fix.word + question[fix.end:]
        return question

    def _variants(self, question: str, fixes: Sequence[_Fix]) -> list[str]:
        """One corrected question per reading (one reading of each mistyped word at a time), in a fixed order."""
        by_word: dict[int, list[_Fix]] = {}
        for fix in fixes:
            by_word.setdefault(fix.start, []).append(fix)
        chosen: list[list[_Fix]] = [[]]
        for group in by_word.values():
            chosen = [c + [f] for c in chosen for f in group][:int(self._set("ask_back_max_choices")) + 1]
        return list(dict.fromkeys(self._replaced(question, c) for c in chosen if c))

    def _date_variants(self, question: str) -> list[str]:
        """A day written without a year, or a short month name: the complete writing."""
        lang, today = language.load(), self.engine._today()  # noqa: SLF001
        months = lang.alternatives(lang.months)
        day_month = re.search(rf"(?<![\w-])(\d{{1,2}}\s+)({months})(?![\w-])(?!\s*,?\s*\d{{4}})", question, re.IGNORECASE)
        month_day = re.search(rf"(?<![\w-])({months})(\s+\d{{1,2}})(?![\w-])(?!\s*,?\s*\d{{4}})", question, re.IGNORECASE)
        found = day_month or month_day
        out = []
        if found:
            name = found.group(2) if day_month else found.group(1)
            year = today.year if lang.months.index(name.casefold()) + 1 <= today.month else today.year - 1
            out.append(f"{question[:found.end()]} {year}{question[found.end():]}")
        for short in lang.month_abbreviations:
            match = re.search(rf"(?<![\w-]){re.escape(short)}(?![\w-])\.?", question, re.IGNORECASE)
            full = next((m for m in lang.months if m.startswith(short)), None)
            if match and full:
                out.append(question[:match.start()] + full.capitalize() + question[match.end():])
                break
        return out

    # ---- which suggestions for this refusal ---------------------------------------------------------------------------------

    def _plan(self, question: str, principal_id: str, out: Any,
              run: Callable[[str], tuple[Any, Any]]) -> tuple[str | None, Any, list[_Fix], list[_Offer], str] | None:
        """(corrected question to answer at once or None, vocabulary, the correction, offers, what to say about a period or a
        filter); None: the refusal stays as it is."""
        ae = ae_ids()
        ids = (ae.MSG_NOTHING_FOUND, ae.MSG_UNKNOWN_WORD, ae.MSG_BREAKDOWN, ae.MSG_WHY_UNSUPPORTED, ae.MSG_COMPARE_PERIODS,
               av.MSG_REFUSED)
        if out.message_id not in ids or not ar.is_english(question):
            return None
        dates = self._date_variants(question) if out.message_id == av.MSG_REFUSED else []
        if out.message_id == av.MSG_REFUSED and not dates:
            return None
        vocabulary = _Vocabulary(self, question, principal_id)
        if not vocabulary.specs:
            return None
        most = int(self._set("ask_back_max_choices"))
        offers: list[_Offer] = []
        fixes: list[_Fix] = []
        said: list[str] = []
        unused: list[str] = []

        def offer(text: str, periods_apart: bool = False, why: bool = False) -> None:
            before = len(offers)
            collect(text, periods_apart, why)
            changed = self._changed(text, vocabulary, offers[before:])
            if changed:  # a period or value the buttons would not carry: said, and no number behind them
                del offers[before:]
                said.extend(s for s in changed if s not in said)

        def collect(text: str, periods_apart: bool, why: bool) -> None:
            shared = self._shared_offers(text, principal_id, vocabulary, why=why)
            if shared is not None:
                offers.extend(o for o in shared if o.question not in {x.question for x in offers})
                return
            parts = self._understand(text, principal_id, vocabulary, several_periods=periods_apart, why=why)
            if parts is None:
                return
            specs, periods, filters, group_by, unknown = parts
            if periods_apart and len(periods) < 2:
                return
            if periods_apart:  # the word that asks to compare is answered by the refusal itself, never "I don't know" it
                compare = {w.casefold() for w in self._set("ask_back_compare_words")}
                unknown = [w for w in unknown if w.casefold() not in compare]
            unused.extend(w for w in unknown if w not in unused)
            for period in (periods if periods_apart else periods[:1] or [None]):
                found = self._offer(principal_id, vocabulary, specs, period, filters, group_by, unknown)
                if found is not None and found.question not in {o.question for o in offers}:
                    offers.append(found)

        if out.message_id == ae.MSG_WHY_UNSUPPORTED:
            offer(question, why=True)
        elif out.message_id == ae.MSG_COMPARE_PERIODS:
            offer(question, periods_apart=True)
        elif out.message_id == ae.MSG_BREAKDOWN:
            for dim in out.labels:
                for d, value in vocabulary.members:
                    if d == dim and language.may_stand(value, question, question.lower()) and re.search(rf"(?<![\w-]){re.escape(value)}(?![\w-])", question, re.IGNORECASE):
                        offer(re.sub(rf"(?<![\w-]){re.escape(value)}(?![\w-])", f"{dim.replace('_', ' ')} {value}", question,
                                     flags=re.IGNORECASE))
                        break
        elif dates:
            for text in dates:
                offer(text)
        else:
            fixes = self._fixes(question, vocabulary, principal_id)
            if fixes:
                variants = self._variants(question, fixes)
                for text in variants:
                    offer(text)
                if len(variants) == 1 and self._obvious(fixes, vocabulary):
                    if self._shared_offers(variants[0], principal_id, vocabulary) is not None:
                        return variants[0], vocabulary, fixes, offers, ""
                    parts = self._understand(variants[0], principal_id, vocabulary)
                    if parts is not None and not parts[4]:  # nothing else unknown: answer at once
                        return variants[0], vocabulary, fixes, offers, ""
            elif out.message_id == ae.MSG_UNKNOWN_WORD:
                offer(question)
            if not offers and not fixes and self._vague(question):
                offers, reason = self._vague_offers(question, principal_id, vocabulary, run,
                                                    out.message_id == ae.MSG_UNKNOWN_WORD)
                said = [reason] if reason else []
        if unused and not offers and not said and out.message_id != ae.MSG_UNKNOWN_WORD:  # named back, with no number
            said = [self._not_known(unused)]
        if len(offers) > most:  # too many equal readings: never pick some of them; the list of what can be asked instead
            return None, vocabulary, fixes, [], ""
        return (None, vocabulary, fixes, offers, " ".join(said)) if offers or said else None

    def _not_known(self, words: Sequence[str]) -> str:
        shown = language.load().show_words([self.engine._echo(w) for w in words], lambda text: text)  # noqa: SLF001
        return get_message(_UNKNOWN, words=shown)

    def _vague_offers(self, question: str, principal_id: str, vocabulary: _Vocabulary,
                      run: Callable[[str], tuple[Any, Any]], out_names_words: bool) -> tuple[list[_Offer], str]:
        """Buttons for a general question, for the period it names (only the newest month when it names none) and with its
        filter and group; (offers, the sentence that says what happened to the period)."""
        e, ae, lang = self.engine, ae_ids(), language.load()
        plain = language.blank(question, language.phrase_spans(question, [*lang.today_words, *lang.latest_words]))
        unread = e._part_of_period(plain)  # noqa: SLF001
        if unread is None:  # "last month", "Monday": a period that is named and not read; said, never replaced
            relative = lang.alternatives((*lang.relative_words, *lang.relative_prefixes, *lang.weekdays))
            units = lang.alternatives((*lang.relative_units, *lang.weekdays))
            unread = re.search(rf"(?<![\w-])(?:{relative})(?:\s+(?:{units}))?(?![\w-])", plain, re.IGNORECASE)
        short = [w for w in lang.month_abbreviations if w not in lang.months]
        if unread is None and short:
            unread = re.search(rf"(?<![\w-])(?:{lang.alternatives(short)})(?![\w-])", plain, re.IGNORECASE)
        if unread is not None:
            return [], get_message(_UNREAD_PERIOD, words=e._echo(unread[0]))  # noqa: SLF001
        call = ae._Call()  # noqa: SLF001
        call.members = vocabulary.members
        try:
            named, member_spans = e._members_in(question, ar.METRIC, call, ar.Route(ar.METRIC))  # noqa: SLF001
        except ae._Stop:  # noqa: SLF001
            return [], ""
        group_by, group_spans = e._group_by_in(question)  # noqa: SLF001
        blanked = language.blank(question, member_spans + group_spans)
        newest_words = language.phrase_spans(blanked, [*lang.today_words, *lang.latest_words])
        rest_text = language.blank(blanked, newest_words)
        try:
            period, read = e._period_in(rest_text, ar.METRIC)  # noqa: SLF001
        except ae._Stop as stop:  # noqa: SLF001
            typed = " ".join(question[a:b] for a, b in self._period_phrases(question))
            return [], stop.answer.message or get_message(_UNREAD_PERIOD, words=e._echo(typed or question))  # noqa: SLF001
        for start, end in self._period_phrases(rest_text):
            if not any(a <= start and end <= b for a, b in read):  # "may 2026": never read as the whole year
                return [], get_message(_UNREAD_PERIOD, words=e._echo(question[start:end]))  # noqa: SLF001
        rest = language.unused_words(rest_text, used=read,
                                     names=(*self._set("ask_back_vague_phrases"), *e._store_phrases()),  # noqa: SLF001
                                     also=self._set("ask_back_vague_carrier_words"))
        if rest.numbers or rest.signs:
            typed = " ".join((*rest.numbers, *rest.signs))
            return [], get_message(_UNREAD_PERIOD, words=e._echo(typed))  # noqa: SLF001
        if rest.words:
            return [], "" if out_names_words else self._not_known(rest.words)
        filters = tuple((dim, value) for dim, value in named.items())
        offers: list[_Offer] = []
        tried = False
        for spec in vocabulary.specs:
            if len(offers) >= int(self._set("ask_back_max_choices")):
                break
            when = period or self._newest_month(principal_id, vocabulary, spec)
            found = self._offer(principal_id, vocabulary, [spec], when, filters, group_by) if when else None
            if found is None:
                continue
            tried = True
            if period is None or run(found.question)[0].message_id is None:  # a named period: only figures that have data
                offers.append(found)
        if not offers:
            none = period is not None and tried
            return [], get_message(_NO_DATA_THERE, words=self._period_words(period).strip()) if none else ""
        return offers, "" if period else get_message(_NEWEST_TAKEN)

    def _changed(self, question: str, vocabulary: _Vocabulary, offers: Sequence[_Offer]) -> list[str]:
        """The guard of every offer: a period or a listed member of the question that the buttons do not carry, in words."""
        if not offers:
            return []
        e, ae, lang = self.engine, ae_ids(), language.load()
        names = [a for s in vocabulary.specs for a in (*s.aliases, *s.shared_aliases)]
        blanked = language.blank(question, language.phrase_spans(question, names))
        phrases = self._period_phrases(blanked)
        periods, read = [], []
        try:
            found, read = e._period_in(blanked, ar.METRIC)  # noqa: SLF001
            periods = [found] if found else []
        except ae._Stop:  # noqa: SLF001 - several periods: one at a time
            for start, end in phrases:
                try:
                    one, _ = e._period_in(blanked[start:end], ar.METRIC)  # noqa: SLF001
                except ae._Stop:  # noqa: SLF001
                    one = None
                if one is not None:
                    periods.append(one)
                    read.append((start, end))
        buttons = [o.question.casefold() for o in offers]
        missing = [self._period_words(p).strip() for p in periods if p not in {o.period for o in offers}]
        missing += [question[a:b] for a, b in phrases if not any(x <= a and b <= y for x, y in read)
                    and not any(question[a:b].casefold() in text for text in buttons)]
        said = [get_message(_ASKED_FOR, words=e._echo(words)) for words in dict.fromkeys(missing)]  # noqa: SLF001
        dropped = [value for value in dict.fromkeys(v for _, v in vocabulary.members)
                    if language.may_stand(value, blanked, blanked.lower())
                    and re.search(rf"(?<![\w-]){re.escape(value)}(?![\w-])", blanked, re.IGNORECASE)
                    and not all(value.casefold() in text for text in buttons)]
        if dropped:
            shown = lang.show_words([e._echo(v) for v in dropped], lambda text: text)  # noqa: SLF001
            said.append(get_message(_NOT_APPLIED, words=shown))
        return said

    def _vague(self, question: str) -> bool:
        return any(re.search(rf"(?<![\w-]){re.escape(phrase)}(?![\w-])", question, re.IGNORECASE)
                   for phrase in self._set("ask_back_vague_phrases"))

    def _other_readings(self, question: str, principal_id: str, vocabulary: _Vocabulary) -> tuple[_Offer, ...]:
        """What "Change" shows: the same period and filters for the other measures the user may see."""
        parts = self._understand(question, principal_id, vocabulary)
        if parts is None:
            return ()
        specs, periods, filters, group_by, _ = parts
        out: list[_Offer] = []
        for spec in vocabulary.specs:
            if spec not in specs and len(out) < int(self._set("ask_back_max_choices")):
                found = self._offer(principal_id, vocabulary, [spec], periods[0] if periods else None, filters, group_by)
                if found is not None:
                    out.append(found)
        return tuple(out)

    def _shared_offers(self, question: str, principal_id: str, vocabulary: _Vocabulary, *, why: bool = False) -> list[_Offer] | None:
        """None: no shared name in the question. Otherwise one complete question per visible figure carrying it, each with that
        figure's own name in its place; [] when that can not be done for all readings (two shared names, more figures than
        buttons): the engine's refusal stands."""
        found = self.engine._shared_spans(question)  # noqa: SLF001
        if not found:
            return None
        start, end, carriers = found[0]
        specs = [s for s in vocabulary.specs if s in carriers]
        if len(found) > 1 or len(specs) > int(self._set("ask_back_max_choices")):
            return []
        offers: list[_Offer] = []
        for spec in specs:
            alias = self._alias(spec, vocabulary)
            parts = self._understand(question[:start] + alias + question[end:], principal_id, vocabulary, why=why) if alias else None
            if parts is None or spec not in parts[0]:
                continue
            chosen, periods, filters, group_by, unknown = parts
            offer = self._offer(principal_id, vocabulary, chosen, periods[0] if periods else None, filters, group_by, unknown)
            if offer is not None:
                offers.append(offer)
        return offers

    def _shared_reply(self, question: str, asked: str, principal_id: str, state: _Dialog, out: Any) -> Any:
        """The engine's refusal with the figures as choices; None when it stays a plain refusal."""
        if state.in_row >= int(self._set("ask_back_max_in_row")):
            return None
        offers = self._shared_offers(question, principal_id, _Vocabulary(self, question, principal_id)) or []
        offers = [o for o in offers if o.question not in state.declined.get(asked.casefold(), set())]
        if len(offers) < 2:
            return None
        state.asked, state.shown_buttons, state.in_row = asked, tuple(o.question for o in offers), state.in_row + 1
        if self._changed(question, _Vocabulary(self, question, principal_id), offers):
            return None  # a period or value the buttons would not carry: no number behind them
        return self._asking(out, offers)

    # ---- month without a year ------------------------------------------------------------------------------------------------

    def _year_note(self, question: str, out: Any) -> Any:
        """A month named without its year: the year taken stands beside the number."""
        if out.message_id is not None or out.period is None or out.period_default:
            return out
        lang = language.load()
        match = re.search(rf"(?<![\w-])(?:{lang.alternatives(lang.months)})(?![\w-])", question, re.IGNORECASE)
        if not match or re.search(rf"(?<!\d){_YEAR}(?!\d)", question):
            return out
        start = _dt.date.fromisoformat(out.period[0])
        return self._noted(out, "year_taken", (("month", f"{lang.months[start.month - 1].capitalize()} {start.year}"),),
                           NOTE_YEAR_TAKEN)


def ae_ids() -> Any:
    """The answer engine module (imported late: it imports this module)."""
    from autorag.engine import answer_engine

    return answer_engine
