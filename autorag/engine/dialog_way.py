"""dialog31 (prototype): the AI leads the chat and asks back. An own way beside the reading of `plan_way` (switch
`answer.dialog_way`, default off).

One turn: code cuts the layer by the person's rights and by the question, the model fills ONE strict form (a calculation,
a question to the person, a search of the layer, the stored values of a column; at most `dialog_calls` calls), the existing
checks and the calculator do the rest. Never a number without a card. What a check can not account for is a question to the
person; the reply continues the same question."""
from __future__ import annotations

import collections
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from autorag.engine import answer_router as ar
from autorag.engine import ask_back, language, plan_list, plan_rules, plan_way
from autorag.engine import catalogue as cg
from autorag.engine import knowledge_model as km
from autorag.engine import metric_builder as mb
from autorag.engine import question_plan as qp
from autorag.engine import ranking_bindings as rb
from autorag.engine.config import get_message

_LOG = logging.getLogger("autorag.dialog_way")
QUERY, ASK_USER, SEARCH, LOOKUP = "checked_query", "ask_user", "search_layer", "lookup_values"
_NUMBER = re.compile(r"\d+")


@dataclass
class _Open:
    """One question that is not settled yet. A later saving of meanings reads `word` and the reply that follows it."""

    question: str
    access: Any
    mark: str
    turns: list[tuple[str, str]] = field(default_factory=list)  # (what was asked, what the person replied)
    asked: str = ""
    word: tuple[str, ...] = ()  # the words asked about
    explained: list[str] = field(default_factory=list)  # asked about and replied to
    form: dict[str, Any] | None = None  # the half-read plan


class _Stop(Exception):
    """The end of a turn: a question to the person (`ask`) or a real refusal."""

    def __init__(self, message_id: str, *, ask: bool = False, text: str = "", word: Sequence[str] = (),
                 **fields: str) -> None:
        super().__init__(message_id)
        self.message_id, self.ask, self.text, self.word, self.fields = message_id, ask, text, tuple(word), fields


class DialogWay:
    def __init__(self, engine: Any, way: plan_way.PlanWay) -> None:
        self.engine, self.way = engine, way
        self._open: collections.OrderedDict[tuple[str, str], _Open] = collections.OrderedDict()

    def on(self) -> bool:
        return str(self._set("dialog_way")) == "on"

    def _set(self, key: str) -> Any:
        return self.engine._service.engine_setting("answer", key)  # noqa: SLF001

    def take(self, question: str, principal_id: str, conversation_id: str) -> Any:
        """A pressed button: the confirmed answer. None: the text is no button (then `turn`)."""
        key = (principal_id, conversation_id)
        if question.strip() == get_message("PLAN-SAY-NONE") and key in self._open:
            return None
        out = self.way.clicked(question, principal_id, conversation_id)
        if out is not None:
            self._open.pop(key, None)
        return out

    def turn(self, question: str, principal_id: str, conversation_id: str, planner: Any) -> Any:
        from autorag.engine.answer_engine import Answer

        e = self.engine
        key = (principal_id, conversation_id)
        e._tls.catalogue = None  # noqa: SLF001
        catalogue = e.catalogue_now()
        e._tls.catalogue = catalogue  # noqa: SLF001
        e._tls.ask_members = None  # noqa: SLF001
        access, mark = e._ask_back._access(principal_id), plan_way._mark(catalogue)  # noqa: SLF001
        state = self._open.pop(key, None)
        self.way._pending.pop(key, None)  # noqa: SLF001 - a typed text takes the old buttons away
        if state is not None and (state.access, state.mark) != (access, mark):  # nothing of before is carried over
            return e._worded(Answer(ar.REFUSAL, message_id="PLAN-SAY-CHANGED",  # noqa: SLF001
                                    message=get_message("PLAN-SAY-CHANGED")))
        if state is None:
            state = _Open(question, access, mark)
        else:
            if question.strip() == get_message("PLAN-SAY-NONE"):
                state.asked = get_message("DIALOG-SAY-OTHER")
                self._keep(key, state)
                return self._said(state.asked, "DIALOG-SAY-OTHER")
            state.turns.append((state.asked, question))
            state.explained += [w for w in state.word if w not in state.explained]
            state.word = ()
        try:
            return self._turn(state, key, principal_id, catalogue, planner)
        except _Stop as stop:
            if stop.ask and len(state.turns) >= int(self._set("dialog_rounds")):
                stop = _Stop("DIALOG-SAY-CANNOT", words=", ".join(stop.word) or state.question)
            message = stop.text or get_message(stop.message_id,
                                               **{k: e._clean(v) for k, v in stop.fields.items()})  # noqa: SLF001
            if stop.ask:
                state.asked, state.word = message, stop.word
                self._keep(key, state)
            _LOG.warning("DIALOG stop=%s ask=%s", stop.message_id, stop.ask)
            return self._said(message, stop.message_id)

    def _keep(self, key: tuple[str, str], state: _Open) -> None:
        self._open[key] = state
        while len(self._open) > int(self.engine._service.engine_setting("app_main", "release_records_max")):  # noqa: SLF001
            self._open.popitem(last=False)

    def _said(self, message: str, message_id: str) -> Any:
        from autorag.engine.answer_engine import Answer

        e = self.engine
        return e._hidden_now_pass(e._worded(Answer(ar.REFUSAL, message_id=message_id, message=message)))  # noqa: SLF001

    # ---- one turn ----------------------------------------------------------------------------------------------------------

    def _turn(self, state: _Open, key: tuple[str, str], principal_id: str, catalogue: Any, planner: Any) -> Any:
        e, way = self.engine, self.way
        entries = way._listing(catalogue, principal_id)  # noqa: SLF001
        everything = way._everything(catalogue)  # noqa: SLF001
        words = qp.words_of_the_app(e._service)  # noqa: SLF001
        today = e._wall().date()  # noqa: SLF001
        first = plan_way.dated(state.question, today, first=True)
        replies = [plan_way.dated(reply, today, first=False) for _, reply in state.turns]
        text = " . ".join((first, *replies))
        values: list[tuple[str, str]] = []
        for part in (first, *replies):
            values += [v for v in way._values(catalogue, entries, part, principal_id) if v not in values]  # noqa: SLF001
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
        form = self._read(state, principal_id, planner, seen, values, first, replies, words)
        return self._card(state, key, principal_id, catalogue, entries, everything, words, values, first, text, form)

    def _schema(self, seen: Sequence[Mapping[str, Any]], shown: Sequence[Mapping[str, Any]],
                more: bool) -> dict[str, Any]:
        limits = self._set("question_plan_limits")
        word = {"type": "string", "maxLength": limits["value_length"]}

        def branch(action: str, **fields: Any) -> dict[str, Any]:
            fields = {"action": {"type": "string", "enum": [action]}, **fields}
            return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}

        out = []
        for plan in plan_list.schema(seen, shown, limits)["anyOf"]:
            fields = {k: v for k, v in plan["properties"].items() if k != "bindings"}
            out.append(branch(QUERY, **fields, unresolved={"type": "array", "maxItems": limits["most_unknown"],
                                                             "items": word}))
        out.append(branch(ASK_USER, question={"type": "string", "maxLength": int(self._set("dialog_question_letters"))}))
        if more:
            if len(shown) < len(qp.listed(seen)):
                out.append(branch(SEARCH, words=word))
            groups = [x["id"] for x in shown if x["group"] is True and x["kind"] != "table"]
            if groups:
                out.append(branch(LOOKUP, column={"type": "string", "enum": groups}))
        return {"anyOf": out, "required": ["action"]}

    def _read(self, state: _Open, principal_id: str, planner: Any, seen: Sequence[Mapping[str, Any]],
              values: Sequence[tuple[str, str]], first: str, replies: Sequence[str],
              words: Mapping[str, Any]) -> dict[str, Any]:
        """The model's form of a calculation; a question of the model, or no usable form, ends the turn."""
        e = self.engine
        prompt = e._service.load_prompt("dialog_way_prompt")  # noqa: SLF001
        said = [f"QUESTION: {first}"]
        if values:
            said.append("STORED VALUES IN THE WORDS: " + "; ".join(f"{c} = '{v}'" for c, v in values))
        if state.form:
            said.append("PLAN SO FAR: " + json.dumps(state.form, ensure_ascii=False, separators=(",", ":")))
        for (asked, _), reply in zip(state.turns, replies):
            said += [f"YOU ASKED: {asked}", f"PERSON ANSWERED: {reply}"]
        search, extra = " ".join((first, *replies)), []
        calls = int(self._set("dialog_calls"))
        for number in range(calls):
            limit = int(self._set("dialog_list_tokens"))
            fitted = None
            for size in (limit, 2 * limit):
                fitted = plan_list.fit(search, seen, planner.count_tokens, size, values=values, prompt=prompt)
                if fitted is not None:
                    break
            if fitted is None:
                raise _Stop("PLAN-SAY-TOO-BIG", ask=True)
            listed, shown = fitted
            reply = planner.plan_form("\n".join((*said, *extra)), principal_id, system_prompt=prompt + "\n" + listed,
                                      schema=self._schema(seen, shown, number + 1 < calls), think=False,
                                      seconds=float(self._set("dialog_call_seconds")),
                                      max_tokens=int(self._set("dialog_tokens")), schema_name="dialog")
            if reply is None:
                raise _Stop("DIALOG-SAY-LATE", ask=True)
            action = reply.get("action")
            _LOG.warning("DIALOG call=%d action=%s shown=%d", number + 1, action, len(shown))
            if action == SEARCH:
                search = f"{search} {reply.get('words', '')}"
                continue
            if action == LOOKUP:
                extra.append(self._stored(reply.get("column", ""), principal_id))
                continue
            if action == ASK_USER:
                raise self._asks(str(reply.get("question", "")), " ".join((first, *replies)))
            if action == QUERY:
                unresolved = [str(w) for w in reply.pop("unresolved", ())]
                reply.pop("action")
                form = plan_list.filled({**reply, "words_not_understood": unresolved})
                return plan_rules.completed(" . ".join((first, *replies)), form, seen, words)
            break
        raise _Stop("DIALOG-SAY-UNCLEAR", ask=True)

    def _stored(self, column: str, principal_id: str) -> str:
        """The stored values of one column, read with this person's rights."""
        e = self.engine
        names = {d.id: f"{d.table}.{d.column}" for d in e.catalogue_now().model.dimensions}
        hidden = e._hidden()  # noqa: SLF001
        found = [v for dim, v in e._ask_back._members(principal_id)  # noqa: SLF001
                 if names.get(dim, dim) == column and not km.find_restricted(v, hidden)]
        return f"STORED VALUES of {column}: " + ", ".join(found[: int(self._set("dialog_values"))])

    def _asks(self, question: str, said: str) -> _Stop:
        """The model's own question, only when it names no number the person did not say and nothing hidden."""
        e = self.engine
        question = " ".join(question.split())
        if not question or set(_NUMBER.findall(question)) - set(_NUMBER.findall(said)) \
                or km.find_restricted(question, e._hidden()):  # noqa: SLF001
            return _Stop("DIALOG-SAY-UNCLEAR", ask=True)
        return _Stop("DIALOG-SAY-MODEL", ask=True, text=question)

    # ---- the checks and the card ---------------------------------------------------------------------------------------------

    def _card(self, state: _Open, key: tuple[str, str], principal_id: str, catalogue: Any,
              entries: Sequence[Mapping[str, Any]], everything: Sequence[Mapping[str, Any]], words: Mapping[str, Any],
              values: Sequence[tuple[str, str]], first: str, text: str, form: dict[str, Any]) -> Any:
        e, way = self.engine, self.way
        known = {x["id"]: x for x in entries}
        unresolved = [w for w in form.pop("words_not_understood", ())
                      if w and plan_list.found(text, w) and w not in values]
        state.form = {k: v for k, v in form.items() if v not in ("", 0, [], cg.NONE) and k != "bindings"}
        again = [w for w in unresolved if w.casefold() in {x.casefold() for x in state.explained}]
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

        # a filter the person did not say is asked about, never counted
        stored = {(c, v.casefold()): v for c, v in values}
        filters = []
        for item in form["filters"]:
            value = str(item["value"]).strip()
            if not re.search(rf"(?<![\w-]){re.escape(value)}(?![\w-])", text, re.IGNORECASE) or not value:
                raise _Stop("DIALOG-SAY-FILTER", ask=True, column=known.get(item["column"], {}).get("name", "it"),
                            value=value)
            filters.append({**item, "value": stored.get((item["column"], value.casefold()), value)})
        form = {**form, "filters": filters}
        if form["year"] and str(form["year"]) not in text:
            raise _Stop("DIALOG-SAY-PERIOD", ask=True)
        if not form["split"]:
            form["top"] = 0

        # what no part of the plan accounts for: a question, never a figure
        left = [w for w in qp.unused(first, form, entries, words,
                                     (*state.explained, *plan_way._related(first, form),
                                      *plan_rules.explained_verbs(first, form, entries),
                                      *plan_way._said(first.casefold(), words["roles"].get(entry["role"], ()))))
                if w != qp.TWO_QUESTIONS]
        left += [w for w in plan_rules.unexplained_verbs(first, form, entries) if w not in state.explained]
        left += [w for w in unresolved if w not in left and w.casefold() not in
                 {x["value"].casefold() for x in form["filters"]}
                 and not any(plan_list.found(known[i]["name"], w) for i in (form["column"], *form["split"]) if i in known)]
        later = " ".join(text.split(" . ")[1:]).casefold()  # a value or number of a reply that the plan drops
        taken = {x["value"].casefold() for x in form["filters"]}
        said = [v for _, v in values if v.casefold() in later and v.casefold() not in taken]
        said += [n for n in _NUMBER.findall(later) if n not in (str(form["year"]), str(form["top"]), str(form["month"]))
                 and not any(n in v for v in taken)]
        left += [w for w in said if w not in left]
        left = list(dict.fromkeys(left))
        if left:
            raise _Stop("DIALOG-SAY-WORD", ask=True, word=left, words=", ".join(left))
        if plan_rules.misplaced(first, form, entries, values) or plan_rules.date_problem(first, form, entries):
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
        return self._buttons(state, key, principal_id, catalogue, entries, readings)

    def _buttons(self, state: _Open, key: tuple[str, str], principal_id: str, catalogue: Any,
                 entries: Sequence[Mapping[str, Any]], readings: Sequence[dict[str, Any]]) -> Any:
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
                    raise _Stop(refused.message_id, ask=True, **refused.fields) from None
                fields = dict(refused.fields)
                if "reason" in fields:
                    fields["reason"] = get_message(fields["reason"], **fields)
                raise _Stop(refused.message_id, **fields) from None
            table = known[form["column"]]["table"]
            dates = [x["name"] for x in entries if x["table"] == table and x["role"] == "date"]
            if form["year"] and not known[form["column"]]["date"] and len(dates) > 1:
                raise _Stop("PLAN-SAY-WHICH-DATE", ask=True, dates=", ".join(dates))
            e._tls.trial_resources = []  # noqa: SLF001
            sentence = qp.sentence(form, entries)
            value = qp.plan_words(form, entries)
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
        way._pending[key] = plan_way._Pending(shown, state.question, state.access, state.mark, True)  # noqa: SLF001
        while len(way._pending) > int(e._service.engine_setting("app_main", "release_records_max")):  # noqa: SLF001
            way._pending.popitem(last=False)  # noqa: SLF001
        state.asked, state.word = sentences[0], ()
        self._keep(key, state)  # "None of these" or a typed correction continues the same question
        none = get_message("PLAN-SAY-NONE")
        labels, common = qp.buttons({v: form for v, (form, _) in shown.items()}, entries)
        buttons = tuple(map(ask_back.Choice, labels, shown)) + (ask_back.Choice(none, none),)
        message = get_message("PLAN-SAY-ONE", sentence=sentences[0]) if len(sentences) == 1 else \
            qp.two_lines(get_message(plan_way.ASK), [common] if common else [])
        return e._hidden_now_pass(Answer(  # noqa: SLF001
            ar.METRIC, message_id=plan_way.ASK, message=message, choices=buttons, resources=tuple(resources)))
