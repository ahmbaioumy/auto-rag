"""dialog31/33: the AI leads the chat and asks back. An own way beside the reading of `plan_way` (switch
`answer.dialog_way`, default off).

One turn: rights and protected data are checked first. The model may classify data-free talk; otherwise it reads the
question with this person's part of the layer and writes a plan or a question back. The existing checks and calculator do
the rest. A card and click stand before every figure. What a check cannot account for is asked; the free reply continues
the same question. One deadline from arrival. Profiles (`ai.profile`): weak = the model only without a complete code
reading; strong = the model reads every question and must agree with the code's reading.

Design known from text-to-query over a semantic layer (Snowflake Cortex Analyst, Databricks Genie, Wren AI); ideas only."""
from __future__ import annotations

import collections
import json
import logging
import re
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Mapping, Sequence

from autorag.engine import answer_router as ar
from autorag.engine import ask_back, plan_list, plan_rules, plan_way
from autorag.engine import catalogue as cg
from autorag.engine import generated_measures as gm
from autorag.engine import knowledge_model as km
from autorag.engine import metric_builder as mb
from autorag.engine import question_plan as qp
from autorag.engine import read_words
from autorag.engine import ranking_bindings as rb
from autorag.engine.config import get_message
from autorag.engine.egress_guard import EgressBlockedError

_LOG = logging.getLogger("autorag.dialog_way")
QUERY, ASK_USER = "plan", "ask_user"
_OPTIONAL = ("split", "year", "month", "top", "per")  # only these may be left out of a plan
MSG_NOTHING_FOUND = "MSG-SEM-31"  # the code way found no figure: its reply is of the kind "text", not a refusal
_LATE = "DIALOG-SAY-LATE"
_NUMBER = re.compile(r"\d+")
_YEAR = re.compile(r"(?<!\d)(?:19|20)\d\d(?!\d)")


@dataclass
class _Open:
    """One question that is not settled yet."""

    question: str
    access: Any
    mark: str
    turns: list[tuple[str, str]] = field(default_factory=list)  # (what was asked, what the person replied)
    asked: str = ""
    word: tuple[str, ...] = ()  # the words asked about
    words: list[tuple[str, ...]] = field(default_factory=list)  # per turn: the words that reply was asked about
    explained: list[str] = field(default_factory=list)  # asked about and replied to
    readings: dict[str, str] = field(default_factory=dict)  # one-call meanings held until the person's click
    form: dict[str, Any] | None = None  # the half-read plan
    rejected: list[str] = field(default_factory=list)  # readings the person said no to
    code: list[dict[str, Any]] = field(default_factory=list)  # strong profile: the code's own reading of the question
    numbers: tuple[Any, ...] = ()  # strong profile: the figures the code would have shown at once
    began: float = 0.0  # when the sentence of this turn arrived
    offered: str = ""  # the part of a card asked about ("Do you mean ...?"): a plain yes says it
    date_options: tuple[tuple[str, str], ...] = ()  # plain date name -> visible entry id
    date_selected: bool = False
    options: tuple[str, ...] = ()


class _Stop(Exception):
    """The end of a turn: a question to the person (`ask`) or a real refusal."""

    def __init__(self, message_id: str, *, ask: bool = False, text: str = "", word: Sequence[str] = (),
                 choices: Sequence[str] = (), **fields: str) -> None:
        super().__init__(message_id)
        self.message_id, self.ask, self.text, self.word, self.fields = message_id, ask, text, tuple(word), fields
        self.choices = tuple(choices)


class DialogWay:
    def __init__(self, engine: Any, way: plan_way.PlanWay) -> None:
        self.engine, self.way = engine, way
        self._open: collections.OrderedDict[tuple[str, str], _Open] = collections.OrderedDict()

    def on(self) -> bool:
        return str(self.way._ai("dialog_way", "dialog_way")) == "on"  # noqa: SLF001 - the admin's choice on the AI page

    def _set(self, key: str) -> Any:
        return self.engine._service.engine_setting("answer", key)  # noqa: SLF001

    def _trace_crash(self, error: Exception) -> None:
        from autorag.engine.ai_path import AiStopped
        if not isinstance(error, AiStopped):
            trace = getattr(self.engine._tls, "bench_trace", None)  # noqa: SLF001
            if isinstance(trace, list):
                trace.append({"stage": "crash", "error": type(error).__name__})

    def profile(self) -> dict[str, Any]:
        """The preset of the admin's profile, with what the admin changed (0 = as the profile says)."""
        from autorag.engine.ai_path import admin_choice  # it imports the engine, which imports this module

        service = self.engine._service  # noqa: SLF001
        out = dict(self._set("dialog_profiles")[str(admin_choice(service, "profile"))])
        for key in ("turn_seconds", "model_seconds", "out_tokens"):
            out[key] = admin_choice(service, key) or out[key]
        return out

    def texts(self, seen: list[dict[str, Any]], planner: Any) -> list[str]:
        """The beginning of every question of the people who may see exactly `seen` (read ahead, one per set of rights).
        None when the list is too long to be the same for every question."""
        if not qp.listed(seen):
            return []
        prompt = self.engine._service.load_prompt("dialog_way_prompt")  # noqa: SLF001
        fitted = plan_list.fit("", seen, planner.count_tokens, int(self._set("dialog_list_tokens")), prompt=prompt)
        if fitted is None or len(fitted[1]) != len(qp.listed(seen)):
            return []
        listing, _, _ = self._compact_ids(seen, fitted[0], {})
        return [self._system(prompt, listing)]

    @staticmethod
    def _system(prompt: str, listing: str) -> str:
        """The unchanging beginning: the same text read ahead and sent with every question, so the server keeps it."""
        return "\n".join((prompt, listing, get_message("w2.chat.classifier")))

    @staticmethod
    def _fits(reply: Any, schema: Mapping[str, Any]) -> bool:
        """`fits_form`; an empty list the form did not offer says nothing and is dropped first."""
        if isinstance(reply, dict):
            offered = {key for branch in schema["anyOf"] for key in branch["properties"]}
            for key in [k for k, v in reply.items() if v == [] and k in ("filters", "unresolved", "read")
                        and k not in offered]:
                del reply[key]
        return fits_form(reply, schema)

    @staticmethod
    def _remap_ids(value: Any, ids: Mapping[str, str], field: str = "") -> Any:
        if isinstance(value, str):
            return ids.get(value, value) if field in {"column", "split", "options", "as"} else value
        if isinstance(value, list):
            return [DialogWay._remap_ids(item, ids, field) for item in value]
        if isinstance(value, dict):
            return {key: DialogWay._remap_ids(item, ids, field if key in ("enum", "items") else key)
                    for key, item in value.items()}
        return value

    @classmethod
    def _compact_ids(cls, seen: Sequence[Mapping[str, Any]], listing: str,
                     schema: Mapping[str, Any]) -> tuple[str, dict[str, Any], dict[str, str]]:
        ids = {item["id"]: str(index) for index, item in enumerate(qp.listed(seen))}
        lines = []  # only where an id stands as an id: a table's id is also its name, which the model must read
        for line in listing.split("\n"):
            parts = line.split(" | ")
            if len(parts) > 1:
                parts[0] = ids.get(parts[0], parts[0])
                for number, part in enumerate(parts[1:], 1):
                    label, _, rest = part.partition(": ")
                    if label in ("date", "belongs to"):
                        parts[number] = f"{label}: " + " ".join(ids.get(i, i) for i in rest.split(" "))
            lines.append(" | ".join(parts))
        listing = "\n".join(lines)
        short_schema = cls._remap_ids(dict(schema), ids)
        return listing, short_schema, ids

    def answer(self, question: str, principal_id: str, conversation_id: str, planner: Any,
               code: Callable[[], Any], *, learn: bool = True) -> tuple[Any, str]:
        """(the reply, who made it: "click" a confirmed card, "code" today's own reply, "ai" this way). `code`: today's reply
        to this sentence with the AI off."""
        began = time.monotonic()
        way = self.way
        key = (principal_id, conversation_id)
        none = question.strip() == get_message("PLAN-SAY-NONE")
        open_state = self._open.get(key)
        if open_state is not None and self._fresh_question(question, principal_id):
            self._open.pop(key, None)
        if not (none and key in self._open):
            confirmed = way.clicked(question, principal_id, conversation_id, learn=learn)
            if confirmed is not None:
                self._open.pop(key, None)
                return confirmed, "click"
        state = self._open.pop(key, None)
        way._pending.pop(key, None)  # noqa: SLF001 - a typed text takes the old buttons away
        profile = self.profile()
        today = None
        if state is None:
            try:
                today = code()
            except Exception as error:
                self._trace_crash(error)
                _LOG.exception("DIALOG unexpected code failure=%s", type(error).__name__)
                raise
            if today is None or not hasattr(today, "message_id") or not hasattr(today, "choices"):
                _LOG.warning("DIALOG invalid code answer type=%s", type(today).__name__)
                return self._said(get_message("DIALOG-SAY-UNCLEAR"), "DIALOG-SAY-UNCLEAR"), "ai"
            if today.message_id in set(self._set("dialog_code_final")):
                way._pending.pop(key, None)  # noqa: SLF001
                return today, "code"
            # A complete code card wins; one that leaves a word out without saying so goes to the one-call reading.
            if today.choices and (today.message_id not in (plan_way.ASK, MSG_NOTHING_FOUND) or
                                  self._complete(today, question, principal_id, key)):
                return today, "code"
            if profile["reads_first"] == "code" and self._complete(today, question, principal_id, key):
                return today, "code"
        try:
            out = self._turn_of(state, question, principal_id, conversation_id, planner, profile, today, began)
        except (AttributeError, IndexError, KeyError, TypeError, ValueError) as error:
            self._trace_crash(error)
            _LOG.exception("DIALOG unexpected turn failure=%s", type(error).__name__)
            self._open.pop(key, None)
            return self._said(get_message("DIALOG-SAY-UNCLEAR"), "DIALOG-SAY-UNCLEAR"), "ai"
        except Exception as error:
            self._trace_crash(error)
            _LOG.exception("DIALOG unexpected turn failure=%s", type(error).__name__)
            raise
        if out is None:  # the code's answer stands: agreed with the model, or the model ran out of time
            return today, "code"
        return out, "ai"

    def _complete(self, today: Any, question: str, principal_id: str, key: tuple[str, str]) -> bool:
        """Today's reply needs no model: a number, or a current card that uses every word of the question or names the one
        it leaves out."""
        if today.message_id is None and not today.choices:
            return True
        pending = self.way._pending.get(key)  # noqa: SLF001
        if today.message_id != plan_way.ASK or pending is None or not pending.shown:
            return False
        e = self.engine
        e._tls.catalogue = None  # noqa: SLF001
        catalogue = e.catalogue_now()
        e._tls.catalogue = catalogue  # noqa: SLF001
        entries = self.way._listing(catalogue, principal_id)  # noqa: SLF001
        e._tls.catalogue = None  # noqa: SLF001
        if pending.access != e._ask_back._access(principal_id) or pending.mark != plan_way._mark(catalogue):  # noqa: SLF001
            return False
        words = qp.words_of_the_app(e._service)  # noqa: SLF001
        asked = plan_way.dated(question, e._wall().date(), first=True)  # noqa: SLF001
        known = {x["id"]: x for x in entries}
        said = (today.message or "").casefold()  # what the card itself names, as "('x' is not used)"
        small = {word.casefold() for word in self._set("dialog_small_words")}  # they add no condition
        return all(word.casefold() in said or word.casefold() in small
                   for form, _ in pending.shown.values()
                   for word in (*plan_way.uncovered_words(asked, form, entries, words),
                                *plan_rules.unexplained_verbs(asked, form, entries),
                                *_other_level(asked, plan_list.filled(form), known, entries)))

    def _turn_of(self, state: _Open | None, question: str, principal_id: str, conversation_id: str, planner: Any,
                 profile: Mapping[str, Any], today: Any, began: float) -> Any:
        from autorag.engine.answer_engine import Answer

        e, way = self.engine, self.way
        key = (principal_id, conversation_id)
        if state is not None and (not isinstance(state, _Open)
                                  or any(not isinstance(rows, list) for rows in
                                         (state.turns, state.words, state.explained, state.rejected, state.code))
                                  or not isinstance(state.date_options, tuple) or not isinstance(state.options, tuple)):
            _LOG.warning("DIALOG invalid open state type=%s", type(state).__name__)
            self._open.pop(key, None)
            return self._said(get_message("DIALOG-SAY-UNCLEAR"), "DIALOG-SAY-UNCLEAR")
        code_forms: list[dict[str, Any]] = []
        numbers: tuple[Any, ...] = ()
        if state is None and profile["reads_first"] == "model":
            pending, direct = way._pending.get(key), way._direct.get(key)  # noqa: SLF001
            if today.message_id == plan_way.ASK and pending is not None \
                    and self._complete(today, question, principal_id, key):
                code_forms = [form for form, _ in pending.shown.values()]
            elif today.message_id is None and not today.choices and direct is not None:
                numbers = direct.numbers
        way._pending.pop(key, None)  # noqa: SLF001
        e._tls.catalogue = None  # noqa: SLF001
        catalogue = e.catalogue_now()
        e._tls.catalogue = catalogue  # noqa: SLF001
        e._tls.ask_members = None  # noqa: SLF001
        access, mark = e._ask_back._access(principal_id), plan_way._mark(catalogue)  # noqa: SLF001
        if state is not None and (state.access, state.mark) != (access, mark):  # nothing of before is carried over
            return e._worded(Answer(ar.REFUSAL, message_id="PLAN-SAY-CHANGED",  # noqa: SLF001
                                    message=get_message("PLAN-SAY-CHANGED")))
        if state is None and str(self._set("dialog_friendly_replies")) == "on" and today is not None \
                and (today.kind == ar.REFUSAL or today.message_id in (plan_way.ASK, MSG_NOTHING_FOUND)) \
                and (not today.choices or not self._complete(today, question, principal_id, key)):
            trace = getattr(e._tls, "bench_trace", None)  # noqa: SLF001
            if isinstance(trace, list):
                trace.append({"stage": "preflight", "check": today.message_id})
            talk = self._talk(question, principal_id, conversation_id, planner, profile, began, catalogue,
                              way._listing(catalogue, principal_id), today.message)
            if talk is not None:
                return talk
        date_reply = False  # a reply that named the date is used up: its words are no part of the question
        if state is None:
            state = _Open(question, access, mark, code=code_forms, numbers=numbers)
        else:
            if state.date_options:
                selected = self._date_from_reply(question, state.date_options)
                if not selected:
                    state.turns.append((state.asked, question))
                    if len(state.turns) + 1 >= int(self._set("dialog_rounds")):
                        self._open.pop(key, None)
                        dates = ", ".join(name for name, _ in state.date_options)
                        return self._said(get_message("DIALOG-SAY-CANNOT", words=dates), "DIALOG-SAY-CANNOT")
                    return self._date_question(state, key, principal_id,
                                               way._listing(catalogue, principal_id))  # noqa: SLF001
                state.form = {**(state.form or {}), "date": selected}
                state.date_selected = date_reply = True
                state.date_options = ()
            if question.strip() == get_message("PLAN-SAY-NONE"):
                state.rejected.append(state.asked)
                state.asked = get_message("DIALOG-SAY-OTHER")
                state.options = ()
                state.offered = ""
                self._keep(key, state)
                return self._said(state.asked, "DIALOG-SAY-OTHER")
            without = get_message("w2.chat.calculate_without", words=", ".join(state.word))
            if state.word and question.strip() == without:
                cut = state.question
                for word in state.word:
                    cut = re.sub(rf"(?<!\w){re.escape(word)}(?!\w)", " ", cut, flags=re.IGNORECASE)
                cut = re.sub(r"\s+(?=[?.!,]|$)", "", re.sub(r"\s{2,}", " ", cut)).strip()
                self._open.pop(key, None)
                card = way.offer(cut, principal_id, conversation_id, state.asked)
                pending = way._pending.get(key)  # noqa: SLF001
                if card is not None and card.choices and pending is not None:
                    note = get_message("PLAN-SAY-NOT-USED", words=e._clean(", ".join(state.word)))  # noqa: SLF001
                    pending = replace(pending, notes={value: note for value in pending.shown})
                    entries = way._listing(e.catalogue_now(), principal_id)  # noqa: SLF001
                    sentences = [f"{sentence} {note}" for _, sentence in pending.shown.values()]
                    return way._card(key, pending, entries, sentences, card.resources, question=cut)
                if card is not None:
                    return card
                catalogue = e.catalogue_now()
                return self._talk_fallback(principal_id, catalogue, way._listing(catalogue, principal_id),
                                           guarded=True)
            answer = question
            selected = question.strip() if question.strip() in state.options else ""
            affirmative = question.strip().casefold().rstrip(".!?") in self._set("dialog_yes_words")
            if state.offered and affirmative:
                selected = state.offered
            if selected and state.word:
                answer = get_message("w2.chat.meaning_reply", words=", ".join(state.word), name=selected)
            if not date_reply:
                state.turns.append((state.asked, answer))
                state.words.append(state.word)
            state.explained += [w for w in state.word if w not in state.explained]
            state.word = ()
            state.options = ()
        state.offered = ""
        state.began = began
        try:
            return self._turn(state, key, principal_id, catalogue, planner, profile)
        except _Stop as stop:
            trace = getattr(e._tls, "bench_trace", None)  # noqa: SLF001
            if isinstance(trace, list):
                trace.append({"stage": "post_check", "check": stop.message_id})
            if stop.message_id == "DIALOG-SAY-AGREED":
                return None
            if stop.message_id == _LATE and today is not None and (today.message_id is None or today.choices):
                if today.choices:  # the code's card was taken away for the model: put back
                    return self._again(question, principal_id, conversation_id)
                return None
            if stop.message_id == _LATE and today is not None:
                return self._talk_fallback(principal_id, catalogue, way._listing(catalogue, principal_id),
                                           reason=today.message)
            if stop.ask and len(state.turns) + 1 >= int(self._set("dialog_rounds")):
                stop = _Stop("DIALOG-SAY-CANNOT", words=", ".join(stop.word) or state.question)
            if stop.message_id == "DIALOG-SAY-UNCLEAR" and stop.ask:
                stop = self._named_word(stop, state.question, principal_id, catalogue)
            if stop.message_id == "PLAN-SAY-WHICH-DATE":
                entries = way._listing(catalogue, principal_id)  # noqa: SLF001
                return self._date_question(state, key, principal_id, entries)
            if stop.message_id == "DIALOG-SAY-OPTIONS" and stop.choices:
                names = stop.choices[:int(way._set("question_plan_choices"))]
                message = get_message("w2.chat.mean_question", options=", ".join(names),
                                      words=", ".join(stop.word))
                state.asked, state.word, state.options = message, stop.word, names
                state.offered = names[0] if len(names) == 1 else ""
                self._keep(key, state)
                way._direct.pop(key, None)  # noqa: SLF001
                way._confirmed.pop(key, None)  # noqa: SLF001
                none = get_message("PLAN-SAY-NONE")
                without = get_message("w2.chat.calculate_without", words=", ".join(stop.word))
                buttons = (*tuple(ask_back.Choice(name, name) for name in names),
                           ask_back.Choice(without, without), ask_back.Choice(none, none))
                return e._hidden_now_pass(Answer(ar.REFUSAL, message_id=stop.message_id, message=message,
                                                 choices=buttons))  # noqa: SLF001
            stop_fields = {k: e._clean(v) for k, v in stop.fields.items()}  # noqa: SLF001
            if stop.word:
                stop_words = stop.word if isinstance(stop.word, str) else ", ".join(stop.word)
                stop_fields.setdefault("word", e._clean(stop_words))  # noqa: SLF001
                stop_fields.setdefault("words", e._clean(stop_words))  # noqa: SLF001
            message = stop.text or get_message(stop.message_id, **stop_fields)  # noqa: SLF001
            if stop.ask:
                state.asked, state.word = message, stop.word
                state.offered = stop.fields.get("part", "")
                self._keep(key, state)
                way._direct.pop(key, None)  # noqa: SLF001 - an answer that was not shown is continued by nobody
                way._confirmed.pop(key, None)  # noqa: SLF001
            _LOG.warning("DIALOG stop=%s ask=%s", stop.message_id, stop.ask)
            return self._said(message, stop.message_id)
        except (AttributeError, IndexError, KeyError, TypeError, ValueError) as error:
            self._trace_crash(error)
            _LOG.exception("DIALOG unexpected input failure=%s", type(error).__name__)
            self._open.pop(key, None)
            return self._said(get_message("DIALOG-SAY-UNCLEAR"), "DIALOG-SAY-UNCLEAR")
        except Exception as error:
            self._trace_crash(error)
            _LOG.exception("DIALOG unexpected input failure=%s", type(error).__name__)
            raise

    def _named_word(self, stop: _Stop, question: str, principal_id: str, catalogue: Any) -> _Stop:
        """"I am not sure" never stands where the word that was not read is known: it is named."""
        entries = self.way._listing(catalogue, principal_id)  # noqa: SLF001
        seen = self.way._for_model(entries)  # noqa: SLF001
        values = [value for _, value in self.way._values(catalogue, entries, question, principal_id)]  # noqa: SLF001
        unread = tuple(read_words.unknown(question, seen, values, qp.words_of_the_app(self.engine._service)))  # noqa: SLF001
        if not unread:
            return stop
        named = ", ".join(unread)
        return _Stop("DIALOG-SAY-WORD", ask=True, word=unread, words=named)

    def _fresh_question(self, question: str, principal_id: str) -> bool:
        """A new complete calculation question starts a fresh reading instead of filling the open slot."""
        e = self.engine
        e._tls.catalogue = None  # noqa: SLF001
        catalogue = e.catalogue_now()
        entries = self.way._listing(catalogue, principal_id)  # noqa: SLF001
        e._tls.catalogue = None  # noqa: SLF001
        return bool(plan_rules.asked_operations(question, entries, qp.words_of_the_app(e._service)))  # noqa: SLF001

    def _talk(self, question: str, principal_id: str, conversation_id: str, planner: Any,
              profile: Mapping[str, Any], began: float,
              catalogue: Any, entries: Sequence[Mapping[str, Any]], reason: str = "") -> Any:
        """Classify talk, app facts, and data in one call; answer only with checked text, app facts, or a checked plan."""
        e = self.engine
        words = qp.words_of_the_app(e._service)  # noqa: SLF001
        first = plan_way.dated(question, e._wall().date(), first=True)  # noqa: SLF001
        values = self.way._values(catalogue, entries, first, principal_id)  # noqa: SLF001
        if planner is None or not callable(getattr(planner, "plan_form", None)):
            return self._talk_fallback(principal_id, catalogue, entries, reason=reason)
        app = get_message("w2.chat.app_name")
        seen = self.way._for_model(entries)  # noqa: SLF001
        if not qp.listed(seen):
            return self._talk_fallback(principal_id, catalogue, entries, guarded=True, reason=reason)
        prompt = e._service.load_prompt("dialog_way_prompt")  # noqa: SLF001
        fitted = plan_list.fit("", seen, planner.count_tokens, int(self._set("dialog_list_tokens")), prompt=prompt)
        if fitted is None:
            return self._talk_fallback(principal_id, catalogue, entries, reason=reason, followup=True)
        listed, shown = fitted
        data_schema = self._schema(seen, shown, values, first, first, True)
        data_question = self._has_data_sign(first, seen, values, words)
        talk = [{"type": "object", "properties": {"action": {"type": "string", "enum": ["talk"]},
                                                     "text": {"type": "string"}},
                 "required": ["action", "text"], "additionalProperties": False}]
        talk.extend({"type": "object", "properties": {"action": {"type": "string", "enum": [action]}},
                     "required": ["action"], "additionalProperties": False}
                    for action in ("capabilities", "date_time", "model"))
        schema = {"anyOf": [*data_schema["anyOf"], *([] if data_question else talk)], "required": ["action"]}
        compact_listing, model_schema, ids = self._compact_ids(seen, listed, schema)
        deadline = began + float(profile["turn_seconds"])
        seconds = min(float(profile["model_seconds"]), deadline - time.monotonic())
        if seconds <= 0:
            return self._talk_fallback(principal_id, catalogue, entries, reason=reason)
        access, mark = e._ask_back._access(principal_id), plan_way._mark(catalogue)  # noqa: SLF001
        from autorag.engine.ai_path import AiStopped  # local import breaks the engine/AI-path import cycle

        try:
            reply = planner.plan_form(get_message("w2.chat.prompt", app=app, question=question), principal_id,
                                      system_prompt=self._system(prompt, compact_listing),
                                      schema=model_schema,
                                      prompt_tokens_before=planner.count_tokens(prompt + "\n" + listed + "\n" +
                                                                               get_message("w2.chat.prompt", app=app,
                                                                                           question=question)),
                                      think=False,
                                      seconds=seconds, max_tokens=int(profile["out_tokens"]),
                                      schema_name="chat_kind", deadline=deadline)
        except (AiStopped, EgressBlockedError):
            raise
        except Exception as error:
            _LOG.warning("DIALOG action=classifier error=%s", type(error).__name__)
            reply = None
        e._tls.catalogue = None  # noqa: SLF001
        catalogue = e.catalogue_now()
        e._tls.catalogue = None  # noqa: SLF001
        if access != e._ask_back._access(principal_id) or mark != plan_way._mark(catalogue):  # noqa: SLF001
            return self._said(get_message("PLAN-SAY-CHANGED"), "PLAN-SAY-CHANGED")
        entries = self.way._listing(catalogue, principal_id)  # noqa: SLF001
        first = plan_way.dated(question, e._wall().date(), first=True)  # noqa: SLF001
        values = self.way._values(catalogue, entries, first, principal_id)  # noqa: SLF001
        if reply is None or time.monotonic() > deadline or not self._fits(reply, model_schema):
            return self._talk_fallback(principal_id, catalogue, entries, reason=reason)
        reply = self._remap_ids(reply, {short: full for full, short in ids.items()})
        action = reply.get("action")
        if action in (QUERY, ASK_USER):
            state = _Open(question, access, mark, began=began)
            try:
                return self._turn(state, (principal_id, conversation_id), principal_id, catalogue, planner, profile,
                                  prefetched=(reply, schema, shown))
            except _Stop as stop:
                if stop.message_id == "PLAN-SAY-WHICH-DATE":
                    return self._date_question(state, (principal_id, conversation_id), principal_id,
                                               self.way._listing(catalogue, principal_id))  # noqa: SLF001
                from autorag.engine.answer_engine import Answer
                if stop.message_id == "DIALOG-SAY-OPTIONS" and stop.choices:
                    names = stop.choices[:int(self.way._set("question_plan_choices"))]  # noqa: SLF001
                    message = get_message("w2.chat.mean_question", options=", ".join(names), words=", ".join(stop.word))
                    none = get_message("PLAN-SAY-NONE")
                    buttons = (*tuple(ask_back.Choice(name, name) for name in names),
                               ask_back.Choice(get_message("w2.chat.calculate_without", words=", ".join(stop.word)),
                                               get_message("w2.chat.calculate_without", words=", ".join(stop.word))),
                               ask_back.Choice(none, none))
                    state.asked, state.word, state.options = message, stop.word, names
                    state.offered = names[0] if len(names) == 1 else ""
                    self._keep((principal_id, conversation_id), state)
                    self.way._direct.pop((principal_id, conversation_id), None)  # noqa: SLF001
                    self.way._confirmed.pop((principal_id, conversation_id), None)  # noqa: SLF001
                    return self.engine._hidden_now_pass(Answer(ar.REFUSAL, message_id=stop.message_id,  # noqa: SLF001
                                                                message=message, choices=buttons))
                fields = {key: self.engine._clean(value) for key, value in stop.fields.items()}  # noqa: SLF001
                message = stop.text or get_message(stop.message_id, **fields)
                if stop.ask:
                    state.asked, state.word = message, stop.word
                    self._keep((principal_id, conversation_id), state)
                    self.way._direct.pop((principal_id, conversation_id), None)  # noqa: SLF001
                    self.way._confirmed.pop((principal_id, conversation_id), None)  # noqa: SLF001
                return self._said(message, stop.message_id)
        if action == "capabilities":
            return self._talk_fallback(principal_id, catalogue, entries, capabilities=True)
        if action == "date_time":
            now = e._wall()  # noqa: SLF001
            return self._said(get_message("w2.chat.date_time", date=now.date().isoformat(),
                                          time=now.strftime("%H:%M")), "W2-CHAT-TALK")
        if action == "model":
            _, name = planner.model_state() if callable(getattr(planner, "model_state", None)) else ("", "")
            message = get_message("w2.chat.model", model=name) if name else get_message("w2.chat.model_unknown")
            return self._said(message, "W2-CHAT-TALK")
        if action != "talk":
            return self._talk_fallback(principal_id, catalogue, entries, reason=reason)
        text = str(reply.get("text", "")).strip()
        sentences = [part for part in re.split(r"(?<=[.!?])\s+", text) if part.strip()]
        visible_values = e._ask_back._members(principal_id)  # noqa: SLF001 - guard against visible stored values
        if not text or len(sentences) > int(self._set("w2_chat_sentences")) or \
                self._talk_leaks(text, entries, visible_values, words):
            return self._talk_fallback(principal_id, catalogue, entries, guarded=True, reason=reason)
        if "?" in question:
            followup = self._talk_fallback(principal_id, catalogue, entries, reason=reason, followup=True)
            return self._said(f"{text} {followup.message}", "W2-CHAT-TALK")
        return self._said(text, "W2-CHAT-TALK")

    def friendly(self, question: str, principal_id: str, runner: Any) -> Any:
        """Talk the app answers by its own words, with no model call (greeting, what can you do, date, name of the AI).
        None: the sentence holds anything else, so it goes the usual way."""
        if str(self._set("dialog_friendly_replies")) != "on":
            return None
        said = lambda text: " ".join(re.findall(r"[\w']+", str(text).casefold().replace("\u2019", "'")))  # noqa: E731
        phrases = sorted(((said(phrase), kind) for kind in ("greeting", "capability", "date", "model")
                          for phrase in self._set(f"friendly_{kind}_phrases")), key=lambda item: -len(item[0]))
        rest, kinds = said(question), set()
        while rest:
            phrase, kind = next(((phrase, kind) for phrase, kind in phrases
                                 if phrase and (rest == phrase or rest.startswith(phrase + " "))), ("", ""))
            if not phrase:
                return None
            kinds.add(kind)
            rest = rest[len(phrase):].strip()
        if not kinds:
            return None
        e = self.engine
        if "date" in kinds:
            now = e._wall()  # noqa: SLF001
            return self._said(get_message("w2.chat.date_time", date=now.date().isoformat(),
                                          time=now.strftime("%H:%M")), "W2-CHAT-TALK")
        if "model" in kinds:
            state = getattr(runner, "model_state", None)
            name = state()[1] if callable(state) else ""
            return self._said(get_message("w2.chat.model", model=name) if name else
                              get_message("w2.chat.model_unknown"), "W2-CHAT-TALK")
        e._tls.planner = e._tls.catalogue = None  # noqa: SLF001
        catalogue = e.catalogue_now()
        e._tls.catalogue, e._tls.ask_members = catalogue, None  # noqa: SLF001
        try:
            return self._talk_fallback(principal_id, catalogue, self.way._listing(catalogue, principal_id),  # noqa: SLF001
                                       capabilities=True)
        finally:
            e._tls.catalogue = None  # noqa: SLF001

    def _has_data_sign(self, question: str, entries: Sequence[Mapping[str, Any]], values: Sequence[tuple[str, str]],
                       words: Mapping[str, Any]) -> bool:
        """A visible layer/value or data operation keeps the classifier on its plan branches."""
        names = [name for entry in entries for name, _ in plan_list.every_name(entry)]
        operations = [word for group in words["operations"].values() for word in group]
        operations += [*words["rank"], *words["time"]]
        followup = self._set("followup")
        followup_words = [word for key in ("markers", "switch", "back_references")
                          for word in followup.get(key, ())] if isinstance(followup, Mapping) else []
        return bool(_NUMBER.search(question) or _YEAR.search(question) or qp._months_named(question)  # noqa: SLF001
                    or plan_way._said(question, names)  # noqa: SLF001
                    or plan_way._said(question, operations) or plan_way._said(question, followup_words)
                    or plan_way._said(question, [v for _, v in values]))

    def _talk_leaks(self, text: str, entries: Sequence[Mapping[str, Any]], values: Sequence[tuple[str, str]],
                    words: Mapping[str, Any]) -> bool:
        if _NUMBER.search(text) or _YEAR.search(text):
            return True
        number_words = [word for number, group in words.get("numbers", {}).items() for word in (number, *group)]
        if any(plan_list.found(text, word) for word in number_words):
            return True
        if any(plan_list.found(text, name) for entry in entries
               for name in (entry["name"], *(alias[0] for alias in entry.get("names", ())))):
            return True
        if any(plan_list.found(text, value) for _, value in values):
            return True
        hidden = self.engine._hidden()  # noqa: SLF001
        return bool(km.find_restricted(text, hidden))

    def _talk_fallback(self, principal_id: str, catalogue: Any, entries: Sequence[Mapping[str, Any]], *,
                       capabilities: bool = False, guarded: bool = False, reason: str = "",
                       followup: bool = False) -> Any:
        from autorag.engine.answer_engine import Answer

        e, way = self.engine, self.way
        words = qp.words_of_the_app(e._service)  # noqa: SLF001
        topics = list(dict.fromkeys(entry["name"] for entry in entries if entry.get("kind") == gm.TABLE))
        examples: list[str] = []
        candidates = []
        tables = {entry["id"]: entry for entry in entries if entry.get("kind") == gm.TABLE}
        for entry in tables.values():
            candidates.append(get_message("w2.chat.examples", table=entry["name"]))
        for entry in entries:
            table = tables.get(entry.get("table"))
            if table is None:
                continue
            if entry.get("role") == gm.R_AMOUNT:
                candidates.append(get_message("w2.chat.example_total", column=entry["name"]))
            if entry.get("role") == gm.R_GROUP:
                candidates.append(get_message("w2.chat.example_group", table=table["name"], column=entry["name"]))
        for example in dict.fromkeys(candidates):
            plans = plan_way.candidates(example, entries, [], words)
            if len(plans) == 1 and way._computes(plans[0][0], principal_id) is None:  # noqa: SLF001
                examples.append(example)
            if len(examples) >= int(self._set("w2_chat_examples")):
                break
        if not examples:
            message = get_message("w2.chat.no_examples") if not entries else get_message("w2.chat.talk_guard",
                                                                                           examples="")
        else:
            shown = "; ".join(examples)
            message = (get_message("w2.chat.if_data", reason=reason, examples=shown) if followup else
                       get_message("w2.chat.capabilities", topics=", ".join(topics), examples=shown) if capabilities else
                       get_message("w2.chat.talk_guard" if guarded else "w2.chat.talk_fallback", examples=shown))
        if reason and not followup:
            message = f"{reason} {message}"
        return e._hidden_now_pass(Answer(ar.REFUSAL, message_id="W2-CHAT-TALK", message=message))  # noqa: SLF001

    def _again(self, question: str, principal_id: str, conversation_id: str) -> Any:
        """The model ran out of time and the code had a card: the card of the code, made again."""
        self.engine._tls.planner = None  # noqa: SLF001
        return self.way.offer(question, principal_id, conversation_id)

    def _keep(self, key: tuple[str, str], state: _Open) -> None:
        self._open[key] = state
        while len(self._open) > int(self.engine._service.engine_setting("app_main", "release_records_max")):  # noqa: SLF001
            self._open.popitem(last=False)

    def _said(self, message: str, message_id: str) -> Any:
        from autorag.engine.answer_engine import Answer

        e = self.engine
        return e._hidden_now_pass(e._worded(Answer(ar.REFUSAL, message_id=message_id, message=message)))  # noqa: SLF001

    # ---- one turn ----------------------------------------------------------------------------------------------------------

    def _turn(self, state: _Open, key: tuple[str, str], principal_id: str, catalogue: Any, planner: Any,
              profile: Mapping[str, Any], prefetched: tuple[Mapping[str, Any], Mapping[str, Any],
                                                           Sequence[Mapping[str, Any]]] | None = None) -> Any:
        e, way = self.engine, self.way
        entries = way._listing(catalogue, principal_id)  # noqa: SLF001
        everything = way._everything(catalogue)  # noqa: SLF001
        words = qp.words_of_the_app(e._service)  # noqa: SLF001
        today = e._wall().date()  # noqa: SLF001
        first = plan_way.dated(state.question, today, first=True)
        chatter = "|".join(re.escape(w) for w in self._set("dialog_reply_words"))
        replies = [re.sub(rf"(?<![\w-])(?:{chatter})(?![\w-])", " ", plan_way.dated(reply, today, first=False),
                          flags=re.IGNORECASE).strip() for _, reply in state.turns]
        meant: dict[str, str] = {}  # saved words of this person (meanings31): word -> entry
        saved = getattr(way, "_saved_words", None)
        if saved is not None:
            first, readings, _ = saved(first, principal_id, catalogue, entries)
            meant = dict(readings[0]) if len(readings) == 1 else {}
        text = " . ".join((first, *replies))
        values: list[tuple[str, str]] = []
        for part in (first, *replies):
            values += [v for v in way._values(catalogue, entries, part, principal_id) if v not in values]  # noqa: SLF001
        spelling: dict[str, str] = {}
        if str(self._set("read_words")) == "on" and prefetched is None:
            for part in (first, *replies):
                e._tls.fits = []  # noqa: SLF001
                _, loose = way._loose(part, principal_id, catalogue, entries, words, values, spelling, "")  # noqa: SLF001
                if loose is not None and len(getattr(e._tls, "fits", ())) <= 1:  # noqa: SLF001
                    values = loose
        for entry in entries:
            entry["said_values"] = tuple(v for c, v in values if c == entry["id"])
        said_values = " ".join(v for _, v in values).casefold()
        for part in (first, *replies):  # the refusals that stay, for the question and for every reply
            if [w for w in plan_way._said(part, words["personal"]) if w not in said_values] \
                    or plan_way.asks_closed_names(part, entries, catalogue.entries, words):
                raise _Stop("PLAN-SAY-PROTECTED")
            cannot = plan_way._cannot(part, words) or rb.cannot(part)
            if cannot:
                raise _Stop(cannot)
        seen = way._for_model(entries)  # noqa: SLF001
        if not qp.listed(seen):
            raise _Stop("PLAN-SAY-PROTECTED")
        note = ""
        calls = 1 if prefetched is not None else int(profile["calls"])
        for attempt in range(calls):  # a failed check: one repair round where the profile has it, else a question back
            try:
                form = self._read(state, principal_id, planner, profile, seen, values, first, replies, meant, note,
                                  prefetched=prefetched)
                return self._card(state, key, principal_id, catalogue, entries, everything, words, values, first,
                                  replies, form, meant, spelling)
            except _Stop as stop:
                if not stop.ask or stop.message_id in (_LATE, "DIALOG-SAY-OPTIONS", "DIALOG-SAY-TWO") \
                        or attempt + 1 >= calls:
                    raise
                note = stop.text or get_message(stop.message_id, **stop.fields)
        raise _Stop("DIALOG-SAY-UNCLEAR", ask=True)

    def _schema(self, seen: Sequence[Mapping[str, Any]], shown: Sequence[Mapping[str, Any]],
                values: Sequence[tuple[str, str]], first: str, text: str, ask: bool) -> dict[str, Any]:
        """One strict form per branch. Filters and unresolved must be written; only `_OPTIONAL` may be left out. A filter can
        only be a stored value the words name, a year or month only one they name, and the operation the one they ask for
        (the same word lists as everywhere); `ask`: a question back is still open (not after the person answered one)."""
        limits = self._set("question_plan_limits")
        unread = plan_way.uncovered_words(text, {}, seen, qp.words_of_the_app(self.engine._service))  # noqa: SLF001
        word = {"type": "string", "maxLength": limits["value_length"]}

        def branch(action: str, optional: Sequence[str] = (), **fields: Any) -> dict[str, Any]:
            fields = {"action": {"type": "string", "enum": [action]}, **fields}
            return {"type": "object", "properties": fields, "required": [f for f in fields if f not in optional],
                    "additionalProperties": False}

        lists = qp.words_of_the_app(self.engine._service)  # noqa: SLF001
        asked: list[str] = []
        for part in reversed(text.split(" . ")):  # the newest sentence that asks for a calculation says which
            asked = plan_rules.asked_operations(part, seen, lists)
            if asked:
                break
        if asked == [gm.ROWS] and not _tables_said(text, seen):
            asked = []  # "how many kilometres": no table is named, so the words do not say that records are counted
        two_steps = bool(set(asked) & {gm.OP_AVG, gm.OP_MIN, gm.OP_MAX})
        left_out = [k for k, said in (("year", _YEAR.search(text)), ("month", qp._months_named(text)))  # noqa: SLF001
                    if not said]
        out, any_operation = [], []
        for plan in plan_list.schema(seen, shown, limits)["anyOf"]:
            fields = plan["properties"]
            if fields["column"]["enum"] == [cg.NONE]:  # "nothing fits" is said with the question-back form
                continue
            tables = {item["table"] for item in seen if item["id"] in fields["column"]["enum"]}
            table_words = {stem for item in seen if item["kind"] == gm.TABLE and item["table"] in tables
                           for name, _ in plan_list.every_name(item) for stem in plan_list.stems(name)}
            read_words = [word for word in unread if not set(plan_list.stems(word)) <= table_words]
            pairs = [(c, v) for c, v in values if c in fields["filters"]["items"]["properties"]["column"]["enum"]] \
                if fields["filters"]["maxItems"] else []
            filters: dict[str, Any] = {"type": "array", "maxItems": 0, "items": word}
            if pairs:
                filters = {"type": "array", "maxItems": min(len(pairs), limits["most_filters"]), "items": {"anyOf": [
                    {"type": "object", "properties": {"column": {"type": "string", "enum": [c]},
                                                      "value": {"type": "string", "enum": [v]}},
                     "required": ["column", "value"], "additionalProperties": False} for c, v in pairs]}}
            read_ids = list(dict.fromkeys((*fields["column"]["enum"], *fields["operation"]["enum"],
                                           *(item["id"] for item in shown), "adds_nothing")))
            ordered = {"operation": fields["operation"], "column": fields["column"]}
            if pairs:  # where the words name a stored value the form must say its filters
                ordered["filters"] = filters
            ordered["unresolved"] = {"type": "array", "maxItems": limits["most_unknown"], "items": word}
            if read_words:
                ordered["read"] = {"type": "array", "minItems": len(read_words), "maxItems": len(read_words),
                                    "items": {"type": "object", "properties": {
                                        "word": {"type": "string", "enum": list(read_words)},
                                        "as": {"type": "string", "enum": read_ids}},
                                        "required": ["word", "as"], "additionalProperties": False}}
            ordered.update({k: fields[k] for k in _OPTIONAL if k not in left_out and (k != "per" or two_steps)})
            optional = (*_OPTIONAL, "unresolved", *([] if pairs else ["filters"]))
            any_operation.append(branch(QUERY, optional=optional, **ordered))
            if not asked:
                continue
            operations = [o for o in fields["operation"]["enum"] if o in asked]
            columns = fields["column"]["enum"]
            if gm.ROWS in asked and gm.DIFFERENT in fields["operation"]["enum"]:
                operations = list(dict.fromkeys((*operations, gm.DIFFERENT)))
            if operations:
                out.append(branch(QUERY, optional=optional, **{
                    **ordered, "operation": {"type": "string", "enum": operations},
                    "column": {"type": "string", "enum": columns}}))
        out = out or any_operation
        options = {"type": "array", "maxItems": int(self._set("question_plan_choices")),
                   "items": {"type": "string", "enum": [x["id"] for x in shown]}}
        if ask:
            out.append(branch(ASK_USER, words=word, options=options))
        return {"anyOf": out, "required": ["action"]}

    def _read(self, state: _Open, principal_id: str, planner: Any, profile: Mapping[str, Any],
              seen: Sequence[Mapping[str, Any]], values: Sequence[tuple[str, str]], first: str, replies: Sequence[str],
              meant: Mapping[str, str], note: str,
              prefetched: tuple[Mapping[str, Any], Mapping[str, Any],
                                Sequence[Mapping[str, Any]]] | None = None) -> dict[str, Any]:
        """The model's plan; its question back, or no usable form, ends the turn."""
        e = self.engine
        prompt = e._service.load_prompt("dialog_way_prompt")  # noqa: SLF001
        said = [f"QUESTION: {first}"]
        if values:
            said.append("STORED VALUES IN THE WORDS: " + "; ".join(f"{c} = '{v}'" for c, v in values))
        if meant:
            said.append("WORDS THIS PERSON USES: " + "; ".join(f"'{w}' = {i}" for w, i in meant.items()))
        if state.form:
            said.append("PLAN SO FAR: " + json.dumps(state.form, ensure_ascii=False, separators=(",", ":")))
        today = e._wall().date()  # noqa: SLF001
        for asked, reply in state.turns:  # as the person wrote it: the chatter words are left out of the checks only
            said += [f"YOU ASKED: {asked}", f"PERSON ANSWERED: {plan_way.dated(reply, today, first=False)}"]
        said += [f"THE PERSON SAID NO TO: {x}" for x in state.rejected]
        if note:
            said.append(f"YOUR LAST FORM WAS NOT ACCEPTED: {note}")
        limit = int(self._set("dialog_list_tokens"))
        if prefetched is None:
            fitted = plan_list.fit("", seen, planner.count_tokens, limit, prompt=prompt)
            if fitted is None:  # over the limit: what the question names does not fit; asked, never cut text
                raise _Stop("PLAN-SAY-TOO-BIG", ask=True)
            listed, shown = fitted
            schema = self._schema(seen, shown, values, first, " ".join((first, *replies)), not state.turns)
            compact_listing, model_schema, ids = self._compact_ids(seen, listed, schema)
        else:
            reply, schema, shown = prefetched
            compact_listing, model_schema, ids = "", schema, {}
        deadline = state.began + float(profile["turn_seconds"])  # one deadline from arrival
        seconds = min(float(profile["model_seconds"]), deadline - time.monotonic())
        if seconds <= 0:
            raise _Stop(_LATE, ask=True)
        if prefetched is None:
            prompt_text = "\n".join(said)
            reply = planner.plan_form(prompt_text, principal_id, system_prompt=self._system(prompt, compact_listing),
                                      schema=model_schema,
                                      prompt_tokens_before=planner.count_tokens(prompt + "\n" + listed + "\n" +
                                                                               prompt_text),
                                      think=False, seconds=seconds, max_tokens=int(profile["out_tokens"]),
                                      schema_name="dialog", deadline=deadline)
        e._tls.catalogue = None  # noqa: SLF001
        current = e.catalogue_now()
        e._tls.catalogue = None  # noqa: SLF001
        if state.access != e._ask_back._access(principal_id) or state.mark != plan_way._mark(current):  # noqa: SLF001
            raise _Stop("PLAN-SAY-CHANGED")
        if reply is None or time.monotonic() > deadline:  # a late reply is thrown away
            raise _Stop(_LATE, ask=True)
        if not self._fits(reply, model_schema):  # a missing field, a wrong type, a column not listed: nothing is filled in
            raise _Stop("DIALOG-SAY-UNCLEAR", ask=True)
        if ids:
            reply = self._remap_ids(reply, {short: full for full, short in ids.items()})
        _LOG.warning("DIALOG action=%s shown=%d", reply["action"], len(shown))
        if reply["action"] == ASK_USER:
            said_all = " ".join((first, *replies))
            words = qp.words_of_the_app(e._service)  # noqa: SLF001
            offered = {x["id"]: x for x in seen}
            raise self._asks({**reply, "options": [i for i in reply.get("options", ()) if i not in offered
                                                   or not plan_way.other_figure(said_all, offered[i], words)]},
                             seen, said_all)
        reply = dict(reply)
        readings = reply.pop("read", [])
        reply.setdefault("filters", [])
        unread = plan_way.uncovered_words(" ".join((first, *replies)), reply, seen,
                                          qp.words_of_the_app(e._service))  # noqa: SLF001
        column = next((item for item in seen if item["id"] == reply.get("column")), None)
        if column:
            table_words = {stem for item in seen if item["kind"] == gm.TABLE and item["table"] == column["table"]
                           for name, _ in plan_list.every_name(item) for stem in plan_list.stems(name)}
            unread = tuple(word for word in unread if not set(plan_list.stems(word)) <= table_words)
        form_ids = {reply.get("column"), reply.get("operation"), reply.get("per"), *reply.get("split", ()),
                    *(item["column"] for item in reply.get("filters", ())),
                    *(item["value"] for item in reply.get("filters", ()))}
        words = qp.words_of_the_app(e._service)  # noqa: SLF001
        all_operations = tuple(w for group in words["operations"].values() for w in group)
        number_words = tuple(w for name, group in words["numbers"].items() for w in (name, *group))

        # "women customers", "active accounts": a word right before the counted thing narrows it and is never dropped
        heads = {stem for item in seen if column and (item["id"] in (column["id"], *reply.get("split", ()))
                                                      or item["kind"] == gm.TABLE and item["table"] == column["table"])
                 for name, _ in plan_list.every_name(item) for stem in plan_list.stems(name)}
        tokens = re.findall(r"\w+", " . ".join((first, *replies)))

        def dangerous_unread(word: str) -> bool:
            if any(a == word and set(plan_list.stems(b)) & heads for a, b in zip(tokens, tokens[1:])):
                return True
            return bool(_NUMBER.search(word) or _YEAR.search(word) or plan_way._cannot(word, words)  # noqa: SLF001
                        or qp._months_named(word) or plan_way._said(word, all_operations)  # noqa: SLF001
                        or plan_way._said(word, number_words)
                        or plan_way._said(word, self._set("condition_words"))
                        or plan_way.dated(word, e._wall().date(), first=False) != word
                        or word and word[0].isupper())

        by_word: dict[str, list[str]] = {}
        for item in readings:
            by_word.setdefault(item["word"], []).append(item["as"])
        for word in unread:
            repeated = None
            identifiers = list(dict.fromkeys(by_word.get(word, ())))
            if not identifiers:
                if dangerous_unread(word):
                    raise _Stop("DIALOG-SAY-WORD", ask=True, word=(word,), words=word)
                identifiers = ["adds_nothing"]
            identifier = next((item for item in identifiers if item in form_ids), identifiers[0])
            if len(identifiers) > 1 and not any(item in form_ids for item in identifiers):
                raise _Stop("DIALOG-SAY-WORD", ask=True, word=(word,), words=word)
            if identifier == "adds_nothing":
                if dangerous_unread(word):
                    raise _Stop("DIALOG-SAY-WORD", ask=True, word=(word,), words=word)
                state.readings[word] = ""
            elif identifier not in form_ids or (repeated := _repeats_table(
                    word, identifier, reply, seen, " ".join((first, *replies)), readings, words)):
                # a second word for a table the sentence already names narrows it: never dropped, asked
                raise self._asks({"words": word, "options": [entry["id"] for entry in seen
                                                             if entry["id"] != (repeated or None)]},
                                 seen, " ".join((first, *replies)), unread=word)
            else:
                state.readings[word] = identifier
        unresolved = [str(w) for w in reply.pop("unresolved", ())]
        reply.pop("action")
        form = plan_list.filled({**reply, "words_not_understood": unresolved})
        form = self._per(form, seen)
        form = plan_rules.completed(" . ".join((first, *replies)), form, seen,
                                    qp.words_of_the_app(e._service))  # noqa: SLF001
        if state.date_selected and state.form and state.form.get("date"):
            form["date"] = state.form["date"]
        return form

    @staticmethod
    def _per(form: dict[str, Any], seen: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """Two steps only where they exist (average, smallest, largest of the totals of a parent thing). Added up for each
        and then summed is the plain sum; anything else is asked."""
        per = form.pop("per", cg.NONE)
        if per == cg.NONE:
            return form
        entry = next((x for x in seen if x["id"] == form["column"]), {})
        if form["operation"] in (gm.OP_AVG, gm.OP_MIN, gm.OP_MAX) and per in entry.get("parents", ()) \
                and entry.get("role") in ("amount", "quantity"):
            return {**form, "per": per}
        if form["operation"] in (gm.OP_SUM, gm.ROWS):
            return form
        raise _Stop("DIALOG-SAY-UNCLEAR", ask=True)

    def _asks(self, reply: Mapping[str, Any], seen: Sequence[Mapping[str, Any]], said: str,
              unread: str = "") -> _Stop:
        """The model's question back, written by code: only words the person said, only entries the person may see."""
        requested = plan_list.found(said, str(reply.get("words", "")))
        values = [value for entry in seen for value in entry.get("said_values", ())]
        unknown = read_words.unknown(said, seen, values, qp.words_of_the_app(self.engine._service))  # noqa: SLF001
        unknown_stems = set(plan_list.stems(" ".join(unknown)))
        unread_words = plan_way.uncovered_words(said, {}, seen, qp.words_of_the_app(self.engine._service))  # noqa: SLF001
        word = unread if unread and plan_list.found(said, unread) else " ".join(
            w for w in unknown if set(plan_list.stems(w)) & set(plan_list.stems(requested))
            and set(plan_list.stems(w)) & unknown_stems)
        if not word:
            word = " ".join(w for w in unread_words if plan_list.found(requested, w) or plan_list.found(w, requested))
        names = list(dict.fromkeys(qp.said_name(i, seen) for i in reply.get("options", ())))
        if not word:
            return _Stop("DIALOG-SAY-UNCLEAR", ask=True)
        if not names:
            return _Stop("DIALOG-SAY-WORD", ask=True, word=(word,), words=word)
        stop = _Stop("DIALOG-SAY-OPTIONS", ask=True, word=(word,), choices=names, words=word,
                     options=", ".join(names))
        if len(names) == 1:  # a plain yes says it
            stop.fields["part"] = names[0]
        return stop

    # ---- the checks and the card ---------------------------------------------------------------------------------------------

    def _card(self, state: _Open, key: tuple[str, str], principal_id: str, catalogue: Any,
              entries: Sequence[Mapping[str, Any]], everything: Sequence[Mapping[str, Any]], words: Mapping[str, Any],
              values: Sequence[tuple[str, str]], first: str, replies: Sequence[str], form: dict[str, Any],
              meant: Mapping[str, str], spelling: Mapping[str, str]) -> Any:
        e, way = self.engine, self.way
        text = " . ".join((first, *replies))
        known = {x["id"]: x for x in entries}
        used = {form.get("column"), form.get("operation"), form.get("per"), *form.get("split", ()),
                *(f["column"] for f in form["filters"]), *(f["value"] for f in form["filters"])}
        explained = [*state.explained, *(word for word, identifier in state.readings.items()
                                         if not identifier or identifier in used),
                     *(w for w, i in meant.items() if i in used)]
        unresolved = [w for w in form.pop("words_not_understood", ())
                      if w and plan_list.found(text, w) and w not in explained]
        state.form = {k: v for k, v in form.items() if v not in ("", 0, [], cg.NONE) and k != "bindings"}
        again = [w for w in unresolved
                 if w.casefold() in {x.casefold() for x in state.explained}]
        if again:  # the person has explained it and it still can not be written: said what, no number
            raise _Stop("DIALOG-SAY-CANNOT", words=", ".join(again))
        if form.get("column") not in known:
            if unresolved:
                raise _Stop("DIALOG-SAY-WORD", ask=True, word=unresolved, words=", ".join(unresolved))
            raise _Stop("DIALOG-SAY-UNCLEAR", ask=True)

        rule = plan_rules.no_substitute(first, everything, entries, words)
        if rule is not None and form["column"] not in rule.allowed:
            if not rule.allowed and rule.why in ("waits", "not_summable"):
                message_id, fields = plan_way._blocked(rule)
                raise _Stop(message_id, **fields)
            raise _Stop("DIALOG-SAY-UNCLEAR", ask=True)
        of_rows = plan_rules.row_value(first, form, everything, words)
        if of_rows is not None:
            word, products = of_rows
            product = next((known[p] for p in products if p in known), None)
            if product is None or form["operation"] not in product["operations"]:
                raise _Stop("PLAN-SAY-NOT-CONFIRMED", word=word.capitalize())
            form = {**form, "column": product["id"]}
        entry = known[form["column"]]
        if entry["role"] == gm.R_AMOUNT and gm.ROWS in plan_rules.asked_operations(first, everything, words) \
                and form["operation"] != gm.ROWS:
            raise _Stop("DIALOG-SAY-UNCLEAR", ask=True)

        # a filter the person did not say is asked about, never counted
        stored = {(c, v.casefold()): v for c, v in values}
        filters = []
        for item in form["filters"]:
            value = str(item["value"]).strip()
            said_value = bool(value and re.search(rf"(?<![\w-]){re.escape(value)}(?![\w-])", text, re.IGNORECASE))
            read_as = any(stored.casefold() == value.casefold()
                          and re.search(rf"(?<![\w-]){re.escape(typed)}(?![\w-])", text, re.IGNORECASE)
                          for typed, stored in spelling.items())
            if not value or not (said_value or read_as):
                raise _Stop("DIALOG-SAY-FILTER", ask=True, column=known.get(item["column"], {}).get("name", "it"),
                            value=value)
            filters.append({**item, "value": stored.get((item["column"], value.casefold()), value)})
        form = {**form, "filters": filters}
        if form["year"] and str(form["year"]) not in text:
            raise _Stop("DIALOG-SAY-PERIOD", ask=True)
        if form["month"] and form["month"] not in qp._months_named(text):  # noqa: SLF001
            raise _Stop("DIALOG-SAY-PERIOD", ask=True)
        if not form["split"]:
            form["top"] = 0

        # FULL COVER: every word of the question and of every reply is a part of the card, and every part was asked for
        left = self._uncovered(state, first, replies, form, entries, words, meant, spelling)
        left += [w for w in unresolved if w not in left and w.casefold() not in
                 {x["value"].casefold() for x in form["filters"]}
                 and not any(plan_list.found(known[i]["name"], w) for i in (form["column"], *form["split"]) if i in known)]
        later = " ".join(replies).casefold()  # a value or number of a reply that the plan drops
        taken = {x["value"].casefold() for x in form["filters"]}
        said = [v for _, v in values if v.casefold() in later and v.casefold() not in taken]
        said += [n for n in _NUMBER.findall(later) if n not in (str(form["year"]), str(form["top"]), str(form["month"]))
                 and not any(n in v for v in taken)]
        left += [w for w in said if w not in left]
        left += [w for w in _other_level(text, form, known, entries) if w not in left]
        left = list(dict.fromkeys(left))
        if left:
            named = ", ".join(left)
            raise _Stop("DIALOG-SAY-WORD", ask=True, word=left, words=named)
        form_ids = {form["column"], form["operation"], form.get("per"), *form["split"],
                    *(item["column"] for item in form["filters"]), *(item["value"] for item in form["filters"])}
        read_as = {word: identifier for word, identifier in state.readings.items()
                   if identifier and identifier in form_ids}
        extra = _not_asked(text, form, known, entries, words, {**meant, **read_as})
        if extra:
            raise _Stop("DIALOG-SAY-EXTRA", ask=True, part=extra)
        if plan_rules.misplaced(first, form, entries, values) or \
                not state.date_selected and plan_rules.date_problem(first, form, entries):
            raise _Stop("DIALOG-SAY-UNCLEAR", ask=True)

        readings = plan_rules.word_used_twice(first, form, entries) or plan_rules.pieces(first, form, entries, words)
        spread, notes = way._placed(catalogue, form, values, known, principal_id, question=text)  # noqa: SLF001
        if len(spread) > 1:
            readings = spread
        elif not spread and notes:
            raise _Stop(notes[0][0], **notes[0][1])
        elif not spread:
            raise _Stop("DIALOG-SAY-UNCLEAR", ask=True)
        elif len(readings) == 1:
            readings = spread
        # the one rule of both ways for what may be offered (detail31)
        readings = [r for r, _ in plan_way.fit(text, [(r, ()) for r in readings], entries, words)]
        if not readings:
            raise _Stop("DIALOG-SAY-UNCLEAR", ask=True)
        self._agrees(state, principal_id, catalogue, entries, readings)
        return self._buttons(state, key, principal_id, catalogue, entries, readings, meant, spelling)

    def _uncovered(self, state: _Open, first: str, replies: Sequence[str], form: Mapping[str, Any],
                   entries: Sequence[Mapping[str, Any]], words: Mapping[str, Any], meant: Mapping[str, str],
                   spelling: Mapping[str, str]) -> list[str]:
        """The words of the question and of the replies that are no part of the card. A word asked about is excused only
        when its reply names the figure or thing it stands for (naming a table is no answer; a condition word never), or the
        person says it does not matter."""
        known = {x["id"]: x for x in entries}
        no_matter = self._set("dialog_no_matter_words")
        conditions = set(plan_list.stems(" ".join(self._set("condition_words"))))
        parts = [name for i in (form["column"], *form["split"], *(f["column"] for f in form["filters"])) if i in known
                 for x in (known[i], *(t for t in entries if t["kind"] == gm.TABLE and t["table"] == known[i]["table"]))
                 for name, state_ in plan_list.every_name(x) if state_ == "sure"]
        parts += [f["value"] for f in form["filters"]]
        form_ids = {form["column"], form["operation"], form.get("per"), *form["split"],
                    *(item["column"] for item in form["filters"]), *(item["value"] for item in form["filters"])}
        covered = [word for word, identifier in state.readings.items() if not identifier or identifier in form_ids]
        waived, resolved = [], []
        for number, (_, reply) in enumerate(state.turns):
            word = state.words[number] if number < len(state.words) else ()
            if plan_way._said(reply, no_matter):
                waived += word
                continue
            resolved += [w for w in word if not set(plan_list.stems(w)) & conditions
                         and _answers(w, reply, replies[number], first, form, known, entries, words)]
        entry = known[form["column"]]
        out: list[str] = []
        for number, part in enumerate((first, *replies)):
            if number and plan_way._said(state.turns[number - 1][1], no_matter):
                continue
            fine = [*waived, *resolved, *covered, *meant, *spelling, *self._set("dialog_small_words"),
                    *plan_way._related(part, form),
                    *plan_rules.explained_verbs(part, form, entries),
                    *plan_way._said(part.casefold(), words["roles"].get(entry["role"], ())),
                    *(found for name in parts if (found := plan_list.found(part, name)))]
            out += plan_way.uncovered_words(part, form, entries, words, fine)
        return list(dict.fromkeys(out))

    def _agrees(self, state: _Open, principal_id: str, catalogue: Any, entries: Sequence[Mapping[str, Any]],
                readings: Sequence[Mapping[str, Any]]) -> None:
        """Strong profile, first turn: matching readings still go through the card and click; another reading is a question
        back, never one of the two."""
        if state.turns or not (state.code or state.numbers):
            return
        e = self.engine
        if state.numbers:
            e._tls.quiet = True  # noqa: SLF001
            try:
                got = [e.calculate(form, principal_id) for form in readings]
            finally:
                e._tls.quiet = False  # noqa: SLF001
                e._tls.catalogue = catalogue  # noqa: SLF001
            if any(g.answer.message_id is None and plan_way._as_numbers([v for _, v in g.rows])
                   == plan_way._as_numbers(state.numbers) for g in got):
                raise _Stop("DIALOG-SAY-AGREED")
        elif any(plan_rules.same_to_read(a, plan_list.filled(b), entries) for a in readings for b in state.code):
            raise _Stop("DIALOG-SAY-AGREED")
        raise _Stop("DIALOG-SAY-TWO", ask=True, reading=qp.sentence(readings[0], entries))

    def _buttons(self, state: _Open, key: tuple[str, str], principal_id: str, catalogue: Any,
                 entries: Sequence[Mapping[str, Any]], readings: Sequence[dict[str, Any]],
                 meant: Mapping[str, str], spelling: Mapping[str, str]) -> Any:
        from autorag.engine.answer_engine import Answer

        e, way = self.engine, self.way
        known = {x["id"]: x for x in entries}
        hidden = e._hidden()  # noqa: SLF001
        shown: dict[str, tuple[dict[str, Any], str]] = {}
        sentences: list[str] = []
        resources: list[str] = []
        for form in readings[: int(self._set("question_plan_choices"))]:
            try:
                plan = cg.read_plan(form)
                prepared = cg.prepare(catalogue, plan, operation_words=plan.operation)
            except cg.Refused as refused:
                if refused.message_id == cg.BAD_FORM:
                    raise _Stop("DIALOG-SAY-UNCLEAR", ask=True) from None
                if refused.message_id == cg.WHICH_DATE:
                    raise _Stop("PLAN-SAY-WHICH-DATE", ask=True, **refused.fields) from None
                fields = dict(refused.fields)
                if "reason" in fields:
                    fields["reason"] = get_message(fields["reason"], **fields)
                raise _Stop(refused.message_id, **fields) from None
            table = known[form["column"]]["table"]
            dates = [x["name"] for x in entries if x["table"] == table and x["role"] == gm.R_DATE]
            if form["year"] and not form.get("date") and len(dates) > 1:
                raise _Stop("PLAN-SAY-WHICH-DATE", ask=True, dates=", ".join(dates))
            e._tls.trial_resources = []  # noqa: SLF001
            sentence = qp.sentence(form, entries)
            value = qp.plan_words(form, entries)
            thing = self._detail(state, form, entries)
            if thing:  # only detail rows fit: the difference is said first
                sentence = get_message("PLAN-SAY-DETAIL-ROWS", thing=thing, sentence=sentence)
            refusal = way._computes(form, principal_id)  # noqa: SLF001
            e._tls.catalogue = catalogue  # noqa: SLF001
            if refusal is not None:  # rights and what can not be calculated: the calculator's own words
                raise _Stop(refusal.message_id, text=refusal.message)
            if km.find_restricted(f"{value} {sentence}", hidden) or e._click_refuses(value, principal_id):  # noqa: SLF001
                raise _Stop("PLAN-SAY-PROTECTED")
            used = [p + (f"/{column}" if column else "") for t, column in prepared.columns
                    for p in mb.table_paths((t,), catalogue.source_id)]
            used += getattr(e._tls, "trial_resources", [])  # noqa: SLF001
            by_date = known[form["column"]]["date"]
            if by_date:
                used += [f"{p}/{by_date}" for p in mb.table_paths((table,), catalogue.source_id)]
            shown[value] = (form, sentence)
            sentences.append(sentence)
            resources += used
        resources = list(dict.fromkeys(resources))
        if state.access != e._ask_back._access(principal_id) or (  # noqa: SLF001
                resources and not e._gate.check(principal_id, tuple(resources)).allowed):  # noqa: SLF001
            raise _Stop("PLAN-SAY-CHANGED")
        way._pending[key] = self._pend(state, shown)  # noqa: SLF001
        while len(way._pending) > int(e._service.engine_setting("app_main", "release_records_max")):  # noqa: SLF001
            way._pending.popitem(last=False)  # noqa: SLF001
        state.asked, state.word = sentences[0], ()
        self._keep(key, state)  # "None of these" or a typed correction continues the same question
        none = get_message("PLAN-SAY-NONE")
        labels, common = qp.buttons({v: form for v, (form, _) in shown.items()}, entries)
        labels = [get_message("PLAN-SAY-DETAIL-ROWS", thing=thing, sentence=label) if thing else label for label, thing
                  in zip(labels, (self._detail(state, form, entries) for form, _ in shown.values()))]
        buttons = tuple(map(ask_back.Choice, labels, shown)) + (ask_back.Choice(none, none),)
        message = get_message("PLAN-SAY-ONE", sentence=sentences[0]) if len(sentences) == 1 else \
            qp.two_lines(get_message(plan_way.ASK), [common] if common else [])
        notes = self._card_notes(state, shown, entries, spelling)
        if notes:
            message = get_message("DIALOG-SAY-CARD-NOTES", sentence=message, notes=" ".join(notes))
        return e._hidden_now_pass(Answer(  # noqa: SLF001
            ar.METRIC, message_id=plan_way.ASK, message=message, choices=buttons, resources=tuple(resources)))

    def _date_question(self, state: _Open, key: tuple[str, str], principal_id: str,
                       entries: Sequence[Mapping[str, Any]]) -> Any:
        from autorag.engine.answer_engine import Answer

        e = self.engine
        form = state.form or {}
        counted = next((x for x in entries if x["id"] == form.get("column")), {})
        tables = (counted.get("table", ""), *counted.get("parents", ()))
        options = tuple((x["name"], x["id"]) for x in entries
                        if x.get("role") == gm.R_DATE and x.get("table") in tables)
        if not options:
            self._open.pop(key, None)
            return self._said(get_message("PLAN-SAY-WHICH-DATE", dates=""), "PLAN-SAY-WHICH-DATE")
        names = tuple(name for name, _ in options)
        message = get_message("PLAN-SAY-WHICH-DATE", dates=", ".join(names))
        state.asked, state.word, state.date_options = message, (), options
        self._keep(key, state)
        labels = tuple(ask_back.Choice(name, name) for name in names)
        return e._hidden_now_pass(Answer(ar.REFUSAL, message_id="PLAN-SAY-WHICH-DATE", message=message,
                                         choices=labels))  # noqa: SLF001

    def _date_from_reply(self, reply: str, options: Sequence[tuple[str, str]]) -> str:
        first = self._set("dialog_first_choice_words")
        if any(plan_list.found(reply, str(phrase)) for phrase in first):
            return options[0][1]
        matches = [identifier for name, identifier in options
                   if plan_list.found(name, reply.strip()) or plan_list.found(reply.strip(), name)]
        return matches[0] if len(matches) == 1 else ""

    def _card_notes(self, state: _Open, shown: Mapping[str, tuple[dict[str, Any], str]],
                    entries: Sequence[Mapping[str, Any]], spelling: Mapping[str, str]) -> list[str]:
        notes: list[str] = []
        full_text = " ".join((state.question, *(reply for _, reply in state.turns)))
        for typed, stored in spelling.items():
            if plan_list.found(full_text, typed):
                notes.append(get_message("DIALOG-SAY-READS-AS", said=typed, stored=stored))
        known = {entry["id"]: entry for entry in entries}
        for word, identifier in state.readings.items():
            used = [form for form, _ in shown.values()
                    if identifier in {form.get("column"), form.get("operation"), form.get("per"), *form.get("split", ()),
                                      *(item["column"] for item in form["filters"]), *(item["value"] for item in form["filters"])}]
            name = next((item["value"] for form in used for item in form["filters"] if item["column"] == identifier), "")
            name = name or (known[identifier]["name"] if identifier in known and used else identifier if used else "")
            notes.append(get_message("DIALOG-SAY-READS-AS", said=word, stored=name)
                         if name else get_message("PLAN-SAY-NOT-USED", words=word))
        for number, (_, reply) in enumerate(state.turns):
            asked = state.words[number] if number < len(state.words) else ()
            if not asked or not any(plan_list.found(reply, phrase) for phrase in self._set("dialog_reply_words")):
                continue
            for form, _ in shown.values():
                used = (form.get("column"), *form.get("split", ()), *(item["column"] for item in form["filters"]))
                targets = [plan_list.found(reply, name) for identifier in used if identifier in known
                           for name, status in plan_list.every_name(known[identifier]) if status == "sure"]
                target = next((name for name in targets if name), "")
                if target:
                    notes.extend(get_message("DIALOG-SAY-MEANS", word=word, name=target) for word in asked
                                 if plan_list.found(reply, word))
        return list(dict.fromkeys(notes))

    def _detail(self, state: _Open, form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]]) -> str:
        said = " . ".join((state.question, *(reply for _, reply in state.turns)))
        return plan_way.detail_rows(said, form, entries, qp.words_of_the_app(self.engine._service))  # noqa: SLF001

    def _pend(self, state: _Open, shown: dict[str, tuple[dict[str, Any], str]]) -> Any:
        """The card's memory. After a reply that added a condition or a period, the reading is not that of the first question
        alone (`follow`: nothing is saved under it). `learnt` (meanings31): the explained words the plan now stands for."""
        asked = state.question.casefold()
        follow = bool(state.turns) and any(
            str(f["value"]).casefold() not in asked for form, _ in shown.values() for f in form["filters"]) \
            or bool(state.turns) and any(form["year"] and str(form["year"]) not in asked for form, _ in shown.values())
        extra: dict[str, Any] = {"follow": bool(follow)}
        if "learnt" in plan_way._Pending.__dataclass_fields__:
            replies = " ".join(reply for _, reply in state.turns)
            extra["learnt"] = {
                value: {**{w: i for w, i in state.readings.items() if i in
                           {form.get("column"), form.get("operation"), form.get("per"), *form.get("split", ()),
                            *(item["column"] for item in form["filters"]),
                            *(item["value"] for item in form["filters"])}},
                        **{w: i for w in state.explained for i in (form["column"], *form["split"])
                           if plan_list.found(replies, " ".join(gm.words_of(i.split(".")[-1])))}}
                for value, (form, _) in shown.items()}
        return plan_way._Pending(shown, state.question, state.access, state.mark, True, **extra)  # noqa: SLF001


def _tables_said(text: str, entries: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """table -> the words of `text` that name it; the longest names first, so "order lines" is not also "order"."""
    names = sorted(((name, x["table"]) for x in entries if x["kind"] == gm.TABLE
                    for name, _ in plan_list.every_name(x)), key=lambda pair: -len(pair[0]))
    out: dict[str, str] = {}
    for name, table in names:
        said = plan_list.found(text, name)
        if said:
            out.setdefault(table, said)
            text = text.replace(said, " | ")
    return out


def _repeats_table(word: str, identifier: str, form: Mapping[str, Any], entries: Sequence[Mapping[str, Any]],
                   text: str, readings: Sequence[Mapping[str, Any]] = (), words: Mapping[str, Any] | None = None) -> str:
    """A reading cannot repeat an id already named by the sentence, its table, or another reading."""
    if any(item.get("word") != word and item.get("as") == identifier for item in readings):
        return identifier
    others = re.sub(rf"(?<!\w){re.escape(word)}(?!\w)", " | ", text, flags=re.IGNORECASE)
    if words and identifier in plan_rules.asked_operations(others, entries, words):
        return identifier
    target = form.get("column") if identifier == gm.ROWS else identifier
    entry = next((x for x in entries if x["id"] == target), None)
    if entry is None:
        return ""
    related = [x for x in entries if x["id"] == target or
               x["kind"] == gm.TABLE and x["table"] == entry["table"]]
    named = any(plan_list.found(others, name) for x in related for name, _ in plan_list.every_name(x))
    return identifier if named else ""


def _own_words(identifier: str, operation: str, known: Mapping[str, Mapping[str, Any]],
               entries: Sequence[Mapping[str, Any]]) -> set[str]:
    """The words of a column's name that say the column: not the words that only name a table ("room" of a room charge).
    Counting different ones, the thing referred to may well be a table ("different customers")."""
    tables = [known[identifier]] if operation == gm.DIFFERENT else [x for x in entries if x["kind"] == gm.TABLE]
    return set(plan_list.stems(" ".join(gm.words_of(identifier.split(".")[-1])))) \
        - {s for x in tables for s in plan_list.stems(" ".join(gm.words_of(x["table"])))}


def _answers(word: str, reply: str, cleaned: str, first: str, form: Mapping[str, Any],
             known: Mapping[str, Mapping[str, Any]], entries: Sequence[Mapping[str, Any]],
             words: Mapping[str, Any]) -> bool:
    """Whether this reply says what the word asked about stands for: the figure or the counted thing of the card, or a
    stored value of one of its filters."""
    again = bool(plan_list.found(reply, word))
    column = known[form["column"]]
    named = any(plan_list.found(cleaned, name) for name, state in plan_list.every_name(column) if state == "sure")
    if column["kind"] == gm.TABLE:  # records are the thing: said as what is counted, or in place of the word
        if named and (not again or plan_way._said(reply.casefold(), words["operations"][gm.ROWS])
                      or re.search(rf"{re.escape(word)}\W+(?:is|are|means?)\b", reply, re.IGNORECASE)):
            return True
    elif named or _own_words(form["column"], form["operation"], known, entries) & set(plan_list.stems(cleaned)):
        return True
    for item in form["filters"]:
        value = str(item["value"])
        if set(plan_list.stems(word)) == set(plan_list.stems(value)):
            return True
        if not again and plan_list.found(reply, value) and not plan_list.found(first, value):
            return True
    return False


def _other_level(text: str, form: Mapping[str, Any], known: Mapping[str, Mapping[str, Any]],
                 entries: Sequence[Mapping[str, Any]]) -> list[str]:
    """The thing counted (order, order line) must be the thing named. A table the words name must be in the card; for an
    average, smallest, largest or a count it must also be the level counted, or narrow or split it."""
    counted = known[form["column"]]["table"]
    per = form.get("per", cg.NONE)
    level = known[per]["table"] if per in known else counted
    single = form["operation"] in (gm.OP_AVG, gm.OP_MIN, gm.OP_MAX)
    # "the average order" is one figure over orders: a list with one line per order does not stand for it
    splits = [i for i in form["split"] if not (single and i in known and known[i]["kind"] == gm.TABLE)]
    beside = {known[i]["table"] for i in (*splits, *(f["column"] for f in form["filters"])) if i in known}
    parents = {known[p]["table"] for x in entries if x["kind"] == gm.TABLE and x["table"] == counted
               for p in x.get("parents", ()) if p in known}
    added = form["operation"] in (gm.OP_SUM, gm.SHARE)  # the same sum at every level above the records
    return [said for table, said in _tables_said(text, entries).items()
            if table != level and table not in beside and not (added and (table in parents or table == counted))]


def _not_asked(text: str, form: Mapping[str, Any], known: Mapping[str, Mapping[str, Any]],
               entries: Sequence[Mapping[str, Any]], words: Mapping[str, Any], meant: Mapping[str, str]) -> str:
    """The first part of the card that no word of the person asks for, as it is called; "" when every part is asked."""
    stems = set(plan_list.stems(text))
    tables = _tables_said(text, entries)
    text_operation = form["operation"]

    def said(identifier: str, table_is_enough: bool = False) -> bool:
        x = known[identifier]
        own = _own_words(identifier, text_operation, known, entries)
        return identifier in meant.values() or bool(own & stems) \
            or any(plan_list.found(text, name) for name, _ in plan_list.every_name(x)) \
            or bool(plan_way._said(text.casefold(), words["roles"].get(x["role"], ()))) \
            or bool({plan_way._stem(w) for w in own} & {plan_way._stem(w) for w in stems}) \
            or table_is_enough and x["table"] in tables

    column = known[form["column"]]
    if column["kind"] == gm.TABLE:
        if column["table"] not in tables and form["column"] not in meant.values():
            return column["name"]
    elif not said(form["column"]):
        return column["name"]
    for i in form["split"]:
        if i in (cg.YEAR, cg.MONTH):
            if not plan_way._said(text.casefold(), words["time"]):
                return i
        elif i in known and not said(i, "name" in {w.casefold() for w in gm.words_of(i.split(".")[-1])}):
            return known[i]["name"]
    if form["top"] and not (_NUMBER.search(text) or plan_way._said(
            text.casefold(), (*words["rank"], *words["rank_by_group"]))):
        return "the first " + str(form["top"])
    operation = form["operation"]
    if operation not in (gm.OP_SUM, gm.ROWS) and not plan_way._said(text.casefold(), words["operations"][operation]):
        return words["operations"][operation][0]
    return ""


def fits_form(reply: Any, schema: Mapping[str, Any]) -> bool:
    """The reply against the forms offered, whoever wrote it (a company server may not force them): one branch, every field it
    must hold, no other field, the right types, only listed values. A cut-off or half reply fits none."""
    def fits(value: Any, spec: Mapping[str, Any]) -> bool:
        if "anyOf" in spec:
            return any(fits(value, s) for s in spec["anyOf"])
        kind = spec.get("type")
        if kind == "object":
            fields = spec["properties"]
            return isinstance(value, Mapping) and set(spec["required"]) <= set(value) <= set(fields) \
                and all(fits(v, fields[k]) for k, v in value.items())
        if kind == "array":
            return isinstance(value, list) and len(value) <= spec.get("maxItems", len(value)) \
                and all(fits(v, spec["items"]) for v in value)
        if kind == "integer":
            ok = isinstance(value, int) and not isinstance(value, bool) \
                and spec.get("minimum", value) <= value <= spec.get("maximum", value)
        else:
            ok = isinstance(value, str) and len(value) <= spec.get("maxLength", len(value))
        return ok and value in spec.get("enum", [value])

    return fits(reply, schema)
